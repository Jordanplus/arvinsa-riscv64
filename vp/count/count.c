// QEMU plugin: retired instructions of a Linux guest by phase, hart, cgroup, process, privilege and kind of kernel work.
// The definitions are in docs/workloads.md section 4. Needs one thread for all harts (-icount) and
// env/qemu/0038; without 0039 the harts run loops while they wait for each other, which counts as work.
//
// Inline counters per hart, one for each class of instructions (classes.h), count every instruction. When one of the properties changes, the instructions since the last
// change go to the old combination. The changes:
//   trap            the callback for discontinuities
//   sret, mret      a callback on the instruction; the new privilege is read at the start of the next block
//   other process   "mv tp, a1" in __switch_to(), which is there only once in the kernel; a1 is the next task_struct
//   next interrupt  the read of stopi: with the AIA the kernel works on all pending interrupts in one trap, and picks each there
//   phase           "slti zero, zero, N" in user mode, which does nothing: from here on it is phase N, for all harts
// Name and cgroup of a process are read when it enters the kernel from user mode and before it goes back.
// The output also has the parent of every cgroup that was seen, for programs that make cgroups below their own, and for
// every process its system calls by number and its exceptions by cause.
// With the list of functions.py it also counts the instructions in user mode that are inside these functions.
// If the guest runs virtual machines with KVM, what runs in them belongs to the process and thread of the guest that runs the virtual
// hart, with the privilege 4 (user mode) or 5 (kernel). What their kernels do with processes and interrupts is not looked at.
#include <glib.h>
#include <inttypes.h>
#include <qemu-plugin.h>
#include <stdio.h>
#include <string.h>
#include "classes.h"

QEMU_PLUGIN_EXPORT int qemu_plugin_version = QEMU_PLUGIN_VERSION;

enum { SRET = 0x10200073, MRET = 0x30200073, SWITCH = 0x822e, PHASE = 0x2013 };
enum { GROUPS = 3, COUNTERS = N_CLASSES + GROUPS, PAGE = 4096 };  // GROUPS: of functions; their counters are behind those of the classes
enum { U = 0, S = 1, M = 3, V = 4 };          // the register priv; V more in a virtual machine
enum { SPP = 8, SPV = 7 };                    // bits of sstatus and hstatus: where a trap came from
enum { PLAIN, EXCEPTION, INTERRUPT, TIMER };  // traps that the kernel is in; EXCEPTION is reported as PLAIN
enum { ILLEGAL = 2, ECALL_U = 8, FETCH_PAGE = 12, LOAD_PAGE = 13, STORE_PAGE = 15, SOFTWARE_CHECK = 18, S_TIMER = 5, DEPTH = 32 };
#define STOPI_READ(word) (((word) & 0x7f) == 0x73 && (word) >> 20 == 0xdb0 && ((word) >> 7 & 31))
#define FETCH (1u << 0 | 1u << 1 | 1u << 12 | 1u << 20)  // causes of exceptions that come before the instruction starts

// Where the kernel keeps things, in bytes. They are arguments, which check.py takes from the BTF of the kernel.
static const char *const names[] = {"task_struct.pid", "task_struct.tgid", "task_struct.comm", "task_struct.cgroups",
                                    "css_set.dfl_cgrp", "cgroup.kn", "kernfs_node.id", "kernfs_node.__parent"};
enum { PID, TGID, COMM, CGROUPS, DFL_CGRP, KN, ID, PARENT, OFFSETS };
static uint64_t offset[OFFSETS];

typedef struct {
    uint64_t cgroup;
    int phase, hart, tgid, pid, priv, kind;
    char comm[16];
} Key;  // compared as bytes; it has no padding

typedef struct {
    Key key;
    uint64_t n[COUNTERS], bytes, events;  // bytes: of vector loads and stores; events: system calls in user mode, interrupts in INTERRUPT and TIMER, stops of a virtual machine
} Record;

typedef struct {
    Key key;
    uint64_t last[COUNTERS], bytes, task;
    uint32_t vector;    // the last vector load or store
    int depth;
    char traps[DEPTH];  // the traps that the kernel is in, one inside the other
    int picked;         // the register that the last instruction read stopi into, or 0
    struct qemu_plugin_register *priv, *scause, *mcause, *stval, *mtval, *satp, *sstatus, *hstatus, *vl, *vtype, *vstart, *vlenb, *x[32];
} Hart;

typedef struct {
    uint64_t n[COUNTERS], look, trapping;
} Score;

static Hart harts[64];
// look: read registers at the start of the next block; trapping: class of the last instruction of those that can trap,
// and the counter of its group of functions << 8, or 0
static qemu_plugin_u64 insns[COUNTERS], look, trapping;
static GHashTable *records, *parents, *traps;  // parents: id of a cgroup -> id of the one above, 0 at the root; traps: line -> times
static GHashTable *pages;  // hash of a page of code -> for every two bytes the counter of its group, or 0
static uint64_t pages_seen;
static GByteArray *buf;
static FILE *out;
static uint64_t switch_at, trapped, errors;

static guint hash(gconstpointer key)
{
    guint h = 5381;
    for (size_t i = 0; i < sizeof(Key); i++) {
        h = h * 33 + ((const unsigned char *)key)[i];
    }
    return h;
}

static gboolean equal(gconstpointer a, gconstpointer b)
{
    return !memcmp(a, b, sizeof(Key));
}

static uint64_t reg(struct qemu_plugin_register *r)
{
    uint64_t v = 0;
    g_byte_array_set_size(buf, 0);
    if (qemu_plugin_read_register(r, buf) && buf->len == 8) {
        memcpy(&v, buf->data, 8);
    } else {
        errors++;
    }
    return v;
}

static void mem(uint64_t at, void *to, size_t len)
{
    g_byte_array_set_size(buf, 0);
    if (qemu_plugin_read_memory_vaddr(at, buf, len)) {
        memcpy(to, buf->data, len);
    } else {
        errors++;
    }
}

static Record *record(Hart *h)
{
    Record *r = g_hash_table_lookup(records, &h->key);
    if (!r) {
        r = g_new0(Record, 1);
        r->key = h->key;
        g_hash_table_insert(records, &r->key, r);
    }
    return r;
}

static void flush(Hart *h, int not_retired)  // not_retired: like trapping, for an instruction that was counted, but trapped; or -1
{
    Record *r = NULL;
    trapped += not_retired >= 0;
    for (int c = 0; c < COUNTERS; c++) {
        uint64_t now = qemu_plugin_u64_get(insns[c], h->key.hart), n = now - h->last[c];
        h->last[c] = now;
        if (not_retired >= 0 && (c == (not_retired & 0xff) || (c && c == not_retired >> 8))) {
            errors += !n;
            n -= !!n;
        }
        if (n) {
            r = r ? r : record(h);
            r->n[c] += n;
        }
    }
    if (h->bytes) {
        record(h)->bytes += h->bytes;
        h->bytes = 0;
    }
}

// The bytes that a vector load or store still has to do: with vstart from its start, and after a trap from where it stopped.
// Elements that the mask leaves out are in it, and those that a fault-only-first load gives up.
static uint64_t vector_bytes(Hart *h, uint32_t w)
{
    static const int width[] = {1, 0, 0, 0, 0, 2, 4, 8};
    uint64_t start = reg(h->vstart), end = reg(h->vl), size = width[w >> 12 & 7], fields = (w >> 29) + 1;
    int mode = w >> 26 & 3, unit = w >> 20 & 31;
    if (mode == 0 && unit == 8) {  // whole registers
        end = fields * reg(h->vlenb) / size;
        fields = 1;
    } else if (mode == 0 && unit == 11) {  // a mask
        end = (end + 7) / 8;
    } else if (mode & 1) {  // indexed: width is that of the indices
        size = 1 << (reg(h->vtype) >> 3 & 7);
    }
    return end > start ? (end - start) * size * fields : 0;
}

static void vector(unsigned int hart, void *word)
{
    Hart *h = &harts[hart];
    h->vector = GPOINTER_TO_UINT(word);
    h->bytes += vector_bytes(h, h->vector);
}

static void tally(Hart *h, const char *what, uint64_t number, int more)
{
    char *line = g_strdup_printf("%s %d %" PRIu64 " %d %d %" PRId64 " %d", what, h->key.phase, h->key.cgroup, h->key.tgid, h->key.priv, (int64_t)number, more);
    g_hash_table_replace(traps, line, GSIZE_TO_POINTER(GPOINTER_TO_SIZE(g_hash_table_lookup(traps, line)) + 1));
}

// Is the page there with the right to do this, and only its accessed or dirty bit is missing?
static bool only_marks(Hart *h, int cause)
{
    uint64_t at = reg(h->stval), satp = reg(h->satp), pte = satp & ((1ull << 44) - 1);
    int need = cause == STORE_PAGE ? 1 << 2 : cause == LOAD_PAGE ? 1 << 1 : 1 << 3;
    for (int level = (satp >> 60) - 6; satp >> 60 && level >= 0; level--) {  // Sv39: 8, three levels
        g_byte_array_set_size(buf, 0);
        if (qemu_plugin_read_memory_hwaddr((pte << 12) + (at >> (12 + 9 * level) & 511) * 8, buf, 8) != QEMU_PLUGIN_HWADDR_OPERATION_OK) {
            errors++;
            return false;
        }
        memcpy(&pte, buf->data, 8);
        if (!(pte & 1)) {
            return false;
        }
        if (pte & 0xe) {
            return pte & need && (!(pte & 1 << 6) || (cause == STORE_PAGE && !(pte & 1 << 7)));
        }
        pte = pte >> 10 & ((1ull << 44) - 1);
    }
    return false;
}

static void set_kind(Hart *h)
{
    h->key.kind = PLAIN;
    for (int i = 0; i < h->depth; i++) {
        if (h->traps[i] != EXCEPTION && h->traps[i] > h->key.kind) {
            h->key.kind = h->traps[i];
        }
    }
}

static void above(uint64_t id, uint64_t node)
{
    while (id && !g_hash_table_contains(parents, &id)) {
        uint64_t up = 0;
        mem(node + offset[PARENT], &node, 8);
        if (node) {
            mem(node + offset[ID], &up, 8);
        }
        g_hash_table_insert(parents, g_memdup2(&id, 8), g_memdup2(&up, 8));
        id = up;
    }
}

static void process(Hart *h)
{
    uint64_t p = 0;
    if (!h->task) {
        return;  // before the first switch: the kernel starts
    }
    mem(h->task + offset[PID], &h->key.pid, 4);
    mem(h->task + offset[TGID], &h->key.tgid, 4);
    mem(h->task + offset[COMM], h->key.comm, 16);
    char *end = memchr(h->key.comm, 0, 16);
    if (end) {
        memset(end, 0, h->key.comm + 16 - end);
    }
    mem(h->task + offset[CGROUPS], &p, 8);
    mem(p + offset[DFL_CGRP], &p, 8);
    mem(p + offset[KN], &p, 8);
    mem(p + offset[ID], &h->key.cgroup, 8);
    above(h->key.cgroup, p);
}

static void trap(unsigned int hart, enum qemu_plugin_discon_type type, uint64_t from, uint64_t to, void *data)
{
    Hart *h = &harts[hart];
    if (type == QEMU_PLUGIN_DISCON_HOSTCALL) {
        return;  // semihosting; the instruction does retire
    }
    bool interrupt = type == QEMU_PLUGIN_DISCON_INTERRUPT;
    int before = h->key.priv, now = reg(h->priv);
    uint64_t cause = reg((now & 3) == M ? h->mcause : h->scause) & 0xff;
    int class = -1;  // of the instruction that was counted, but does not retire
    if (!interrupt && !(cause < 32 && FETCH >> cause & 1)) {
        int last = qemu_plugin_u64_get(trapping, hart);
        class = cause == ILLEGAL ? classify(reg((now & 3) == M ? h->mtval : h->stval)) : cause == SOFTWARE_CHECK ? C_alu : last;
        class = class == (last & 0xff) ? last : class;  // with its group of functions, as for the first vector instruction of a process
        if ((class & 0xff) == C_vload || (class & 0xff) == C_vstore) {
            h->bytes -= vector_bytes(h, h->vector);
        }
    }
    flush(h, class);
    if ((now & 3) == S) {  // if the first fetch after an sret faults, no block has begun
        before = h->key.priv = (reg(h->sstatus) >> SPP & 1) | (now & V || reg(h->hstatus) >> SPV & 1 ? V : 0);
    }
    if (!interrupt) {  // also those that the firmware gets first, and gives to the kernel without another trap
        tally(h, "exception", cause, now == S && (cause == FETCH_PAGE || cause == LOAD_PAGE || cause == STORE_PAGE) && only_marks(h, cause));
    }
    if (now == S && before & V) {
        record(h)->events++;  // KVM has started it with an sret, but this trap has none: depth stays 0
    } else if (now == S) {
        if (before == U) {
            h->depth = 0;
            if (!interrupt && cause == ECALL_U) {
                record(h)->events++;
                tally(h, "syscall", reg(h->x[17]), 0);
            }
            process(h);
        }
        if (h->depth == DEPTH) {
            errors++;
        } else {
            h->traps[h->depth++] = !interrupt ? EXCEPTION : cause == S_TIMER ? TIMER : INTERRUPT;
        }
        set_kind(h);
    }
    h->key.priv = now;
}

static void trap_return(unsigned int hart, void *is_sret)
{
    Hart *h = &harts[hart];
    if ((h->key.priv & 3) == U) {
        return;  // it is refused, and trap() comes next
    }
    flush(h, -1);
    if (is_sret && h->key.priv == S) {
        if (h->depth) {
            h->depth--;
        }
        if (!h->depth) {
            process(h);
        }
        set_kind(h);
    }
    qemu_plugin_u64_set(look, hart, 1);
}

static void pick(unsigned int hart, void *rd)
{
    harts[hart].picked = GPOINTER_TO_INT(rd);
    qemu_plugin_u64_set(look, hart, 1);
}

static void next_block(unsigned int hart, void *data)
{
    Hart *h = &harts[hart];
    qemu_plugin_u64_set(look, hart, 0);
    h->key.priv = reg(h->priv);
    if (h->picked) {
        uint64_t interrupt = reg(h->x[h->picked]) >> 16;
        h->picked = 0;
        if (interrupt && h->depth) {  // 0: none is left, and what comes still belongs to the last one
            flush(h, -1);
            h->traps[h->depth - 1] = interrupt == S_TIMER ? TIMER : INTERRUPT;
            set_kind(h);
            int kind = h->key.kind;
            h->key.kind = h->traps[h->depth - 1];
            record(h)->events++;
            h->key.kind = kind;
        }
    }
}

static void switch_to(unsigned int hart, void *at)
{
    Hart *h = &harts[hart];
    if (h->key.priv != S) {
        return;  // the kernel of a virtual machine
    }
    errors += switch_at && switch_at != GPOINTER_TO_SIZE(at);
    switch_at = GPOINTER_TO_SIZE(at);
    flush(h, -1);
    h->task = reg(h->x[11]);
    h->depth = 0;
    set_kind(h);
    process(h);
}

static void phase(unsigned int hart, void *n)
{
    for (int i = 0; i < qemu_plugin_num_vcpus(); i++) {  // the others stand still meanwhile
        flush(&harts[i], -1);
        harts[i].key.phase = GPOINTER_TO_INT(n);
    }
}

// Is the jalr at this address the second half of a far jump, that is, does an auipc to its base register come before it?
static bool far(uint64_t at, uint32_t word, uint32_t before)
{
    if (!before) {  // the block begins with the jalr; at the start of a page that cannot be read, it is taken for indirect
        g_byte_array_set_size(buf, 0);
        if (qemu_plugin_read_memory_vaddr(at - 4, buf, 4)) {
            memcpy(&before, buf->data, 4);
        }
    }
    int base = (word & 3) == 3 ? word >> 15 & 31 : word >> 7 & 31;
    return (before & 0x7f) == 0x17 && (int)(before >> 7 & 31) == base;
}

// For every two bytes of the page at this address the counter of its group of functions, or NULL if none of them is there
static const uint8_t *functions(uint64_t page)
{
    uint64_t hash = 0xcbf29ce484222325;
    g_byte_array_set_size(buf, 0);
    if (!pages || page >> 63 || !qemu_plugin_read_memory_vaddr(page, buf, PAGE)) {
        return NULL;
    }
    for (int i = 0; i < PAGE; i += 8) {
        uint64_t word;
        memcpy(&word, buf->data + i, 8);
        hash = (hash ^ word) * 0x100000001b3;
    }
    uint8_t *map = g_hash_table_lookup(pages, &hash);
    if (map && !map[PAGE / 2]) {
        map[PAGE / 2] = 1;  // seen
        pages_seen++;
    }
    return map;
}

static bool read_functions(const char *path)
{
    unsigned long long hash;
    int first, last, group, n;
    FILE *f = fopen(path, "r");
    pages = g_hash_table_new(g_int64_hash, g_int64_equal);
    while (f && (n = fscanf(f, "%llx %d %d %d", &hash, &first, &last, &group)) == 4 && first >= 0 && last < PAGE && group >= 1 && group <= GROUPS) {
        uint64_t key = hash;
        uint8_t *map = g_hash_table_lookup(pages, &key);
        if (!map) {
            map = g_new0(uint8_t, PAGE / 2 + 1);
            g_hash_table_insert(pages, g_memdup2(&key, 8), map);
        }
        memset(map + first / 2, N_CLASSES + group - 1, last / 2 - first / 2 + 1);
    }
    return f && n == EOF && !fclose(f);
}

static void translated(struct qemu_plugin_tb *tb, void *data)
{
    qemu_plugin_register_vcpu_tb_exec_cond_cb(tb, next_block, QEMU_PLUGIN_CB_R_REGS, QEMU_PLUGIN_COND_NE, look, 0, NULL);
    uint32_t before = 0;
    uint64_t page = 1;
    const uint8_t *map = NULL;
    for (size_t i = 0; i < qemu_plugin_tb_n_insns(tb); i++) {
        struct qemu_plugin_insn *insn = qemu_plugin_tb_get_insn(tb, i);
        uint64_t at = qemu_plugin_insn_vaddr(insn);
        uint32_t word = 0;
        qemu_plugin_insn_data(insn, &word, sizeof(word));
        if (pages && page != at / PAGE * PAGE) {
            page = at / PAGE * PAGE;
            map = functions(page);
        }
        int class = classify(word), group = map ? map[at % PAGE / 2] : 0;
        if ((class == C_indirect || class == C_ret) && far(at, word, before)) {
            class = C_far;
        }
        before = qemu_plugin_insn_size(insn) == 4 ? word : 1;
        // before the callbacks, so that the instruction itself still belongs to the old combination
        qemu_plugin_register_vcpu_insn_exec_inline_per_vcpu(insn, QEMU_PLUGIN_INLINE_ADD_U64, insns[class], 1);
        if (group) {
            qemu_plugin_register_vcpu_insn_exec_inline_per_vcpu(insn, QEMU_PLUGIN_INLINE_ADD_U64, insns[group], 1);
        }
        if (class != C_alu && class != C_muldiv && class != C_branch && class != C_jump && class != C_far && class != C_indirect && class != C_ret) {
            qemu_plugin_register_vcpu_insn_exec_inline_per_vcpu(insn, QEMU_PLUGIN_INLINE_STORE_U64, trapping, class | group << 8);
        }
        if (class == C_vload || class == C_vstore) {
            qemu_plugin_register_vcpu_insn_exec_cb(insn, vector, QEMU_PLUGIN_CB_R_REGS, GUINT_TO_POINTER(word));
        }
        if (word == SRET || word == MRET) {
            qemu_plugin_register_vcpu_insn_exec_cb(insn, trap_return, QEMU_PLUGIN_CB_R_REGS, GINT_TO_POINTER(word == SRET));
        } else if (STOPI_READ(word)) {
            qemu_plugin_register_vcpu_insn_exec_cb(insn, pick, QEMU_PLUGIN_CB_NO_REGS, GINT_TO_POINTER(word >> 7 & 31));
        } else if (word == SWITCH && at >> 63) {
            qemu_plugin_register_vcpu_insn_exec_cb(insn, switch_to, QEMU_PLUGIN_CB_R_REGS, GSIZE_TO_POINTER(at));
        } else if ((word & 0xfffff) == PHASE && qemu_plugin_insn_size(insn) == 4 && !(at >> 63)) {
            qemu_plugin_register_vcpu_insn_exec_cb(insn, phase, QEMU_PLUGIN_CB_NO_REGS, GINT_TO_POINTER(word >> 20));
        }
    }
}

static void init(unsigned int hart, void *data)
{
    static const char *const x[] = {"zero", "ra", "sp", "gp", "tp", "t0", "t1", "t2", "fp", "s1", "a0", "a1", "a2", "a3", "a4", "a5", "a6", "a7",
                                    "s2", "s3", "s4", "s5", "s6", "s7", "s8", "s9", "s10", "s11", "t3", "t4", "t5", "t6"};
    Hart *h = &harts[hart];
    g_autoptr(GArray) regs = qemu_plugin_get_registers();
    for (guint i = 0; i < regs->len; i++) {
        qemu_plugin_reg_descriptor *r = &g_array_index(regs, qemu_plugin_reg_descriptor, i);
        struct { const char *name; struct qemu_plugin_register **to; } more[] = {
            {"priv", &h->priv}, {"scause", &h->scause}, {"mcause", &h->mcause}, {"stval", &h->stval}, {"mtval", &h->mtval}, {"satp", &h->satp}, {"sstatus", &h->sstatus}, {"hstatus", &h->hstatus},
            {"vl", &h->vl}, {"vtype", &h->vtype}, {"vstart", &h->vstart}, {"vlenb", &h->vlenb}};
        struct qemu_plugin_register **to = NULL;
        for (size_t k = 0; k < G_N_ELEMENTS(more); k++) {
            to = strcmp(r->name, more[k].name) ? to : more[k].to;
        }
        for (int k = 0; k < 32; k++) {
            to = strcmp(r->name, x[k]) ? to : &h->x[k];
        }
        if (to) {
            *to = r->handle;
        }
    }
    g_assert(h->priv && h->scause && h->mcause && h->stval && h->mtval && h->satp && h->sstatus && h->hstatus && h->vl && h->vtype && h->vstart && h->vlenb);
    for (int k = 0; k < 32; k++) {
        g_assert(h->x[k]);
    }
    h->key = (Key){.hart = hart, .priv = M, .comm = "(start)"};
}

static void finish(void *data)
{
    uint64_t all = 0;
    GHashTableIter it;
    gpointer id, r;
    for (int i = 0; i < qemu_plugin_num_vcpus(); i++) {
        flush(&harts[i], -1);
        for (int c = 0; c < N_CLASSES; c++) {
            all += harts[i].last[c];
        }
    }
    g_hash_table_iter_init(&it, parents);
    while (g_hash_table_iter_next(&it, &id, &r)) {
        fprintf(out, "cgroup %" PRIu64 " %" PRIu64 "\n", *(uint64_t *)id, *(uint64_t *)r);
    }
    g_hash_table_iter_init(&it, traps);
    while (g_hash_table_iter_next(&it, &id, &r)) {
        fprintf(out, "%s %zu\n", (char *)id, GPOINTER_TO_SIZE(r));
    }
#define X(name) " " #name
    fprintf(out, "classes" CLASSES(X) "\nphase hart cgroup tgid pid priv kind insns events bytes mix inside comm\n");
#undef X
    g_hash_table_iter_init(&it, records);
    while (g_hash_table_iter_next(&it, NULL, &r)) {
        Key *k = &((Record *)r)->key;
        g_autofree char *comm = g_strndup(k->comm, 16), *name = g_strescape(comm, NULL);  // it can have a line feed
        g_autoptr(GString) mix = g_string_new(NULL);
        uint64_t sum = 0;
        for (int c = 0; c < N_CLASSES; c++) {
            g_string_append_printf(mix, c ? ":%" PRIu64 : "%" PRIu64, ((Record *)r)->n[c]);
            sum += ((Record *)r)->n[c];
        }
        for (int c = N_CLASSES; c < COUNTERS; c++) {
            g_string_append_printf(mix, "%c%" PRIu64, c == N_CLASSES ? ' ' : ':', ((Record *)r)->n[c]);
        }
        fprintf(out, "%d %d %" PRIu64 " %d %d %d %d %" PRIu64 " %" PRIu64 " %" PRIu64 " %s %s\n", k->phase, k->hart, k->cgroup, k->tgid, k->pid, k->priv, k->kind,
                sum, ((Record *)r)->events, ((Record *)r)->bytes, mix->str, name);
    }
    fprintf(out, "end executed=%" PRIu64 " trapped=%" PRIu64 " switch_at=%#" PRIx64 " errors=%" PRIu64 " pages=%u seen=%" PRIu64 "\n", all, trapped, switch_at, errors,
            pages ? g_hash_table_size(pages) : 0, pages_seen);
    fclose(out);
}

QEMU_PLUGIN_EXPORT int qemu_plugin_install(qemu_plugin_id_t id, const qemu_info_t *info, int argc, char **argv)
{
    int seen = 0;
    for (int i = 0; i < argc; i++) {
        char *value = strchr(argv[i], '=');
        if (!value) {
            return -1;
        }
        *value++ = 0;
        if (!strcmp(argv[i], "out")) {
            out = fopen(value, "w");
        }
        if (!strcmp(argv[i], "functions") && !read_functions(value)) {
            return -1;
        }
        for (int k = 0; k < OFFSETS; k++) {
            if (!strcmp(argv[i], names[k])) {
                offset[k] = g_ascii_strtoull(value, NULL, 10);
                seen |= 1 << k;
            }
        }
    }
    if (!out || seen != (1 << OFFSETS) - 1 || !info->system_emulation || info->system.max_vcpus > (int)G_N_ELEMENTS(harts)) {
        return -1;
    }
    struct qemu_plugin_scoreboard *score = qemu_plugin_scoreboard_new(sizeof(Score));
    for (int c = 0; c < COUNTERS; c++) {
        insns[c] = (qemu_plugin_u64){score, offsetof(Score, n) + 8 * c};
    }
    trapping = qemu_plugin_scoreboard_u64_in_struct(score, Score, trapping);
    look = qemu_plugin_scoreboard_u64_in_struct(score, Score, look);
    records = g_hash_table_new(hash, equal);
    parents = g_hash_table_new(g_int64_hash, g_int64_equal);
    traps = g_hash_table_new_full(g_str_hash, g_str_equal, g_free, NULL);
    buf = g_byte_array_new();
    qemu_plugin_register_vcpu_init_cb(id, init, NULL);
    qemu_plugin_register_vcpu_tb_trans_cb(id, translated, NULL);
    qemu_plugin_register_vcpu_discon_cb(id, QEMU_PLUGIN_DISCON_ALL, trap, NULL);
    qemu_plugin_register_atexit_cb(id, finish, NULL);
    return 0;
}
