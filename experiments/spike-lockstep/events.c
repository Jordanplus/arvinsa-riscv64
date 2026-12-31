// QEMU plugin that plays the part of the core under test: it writes one line for every instruction that retires and for every
// trap, with what changed. The format is in README.md. Needs one hart and one instruction per block.
//
// A callback comes before each instruction, so an instruction is written when the next one begins or a trap is taken.
// When a trap comes between two instructions, the CSRs of the moment in between are not known: that R line has "-" for the
// privilege and no CSRs, which are then on the line of the trap.
//
// flip=N:x5: a bug in the core. Before event N the lowest bit of that register changes, and the program goes on with it.
#include <glib.h>
#include <inttypes.h>
#include <qemu-plugin.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

QEMU_PLUGIN_EXPORT int qemu_plugin_version = QEMU_PLUGIN_VERSION;

enum { START = 0x80000000, REGS = 32 * 3 + 64, V = 4 };
#define BEFORE (1u << 0 | 1u << 1 | 1u << 12 | 1u << 20)  // causes of exceptions that come before the instruction starts

typedef struct {
    char name[16];
    struct qemu_plugin_register *handle;
    uint8_t old[16];
    int size;
    bool csr;
} Reg;

static Reg regs[REGS];
static struct qemu_plugin_register *priv, *pc;
static int n_regs, flip_reg = -1;
static bool pending;         // an instruction has begun and is not written yet: this one
static uint64_t pending_pc;
static uint32_t pending_word;
static uint64_t events, flip_at;
static GString *memory;      // its loads and stores
static GByteArray *buf;
static FILE *out;
static char **csrs;
static const char *flip_name = "";

static uint64_t number(struct qemu_plugin_register *r)
{
    uint64_t v = 0;
    g_byte_array_set_size(buf, 0);
    qemu_plugin_read_register(r, buf);
    memcpy(&v, buf->data, MIN(buf->len, 8));
    return v;
}

static uint64_t by_name(const char *name)
{
    for (int i = 0; i < n_regs; i++) {
        if (!strcmp(regs[i].name, name)) {
            return number(regs[i].handle);
        }
    }
    fprintf(stderr, "events: QEMU has no register %s\n", name);
    exit(1);
}

static void changes(bool all, bool with_csrs)
{
    for (int i = 0; i < n_regs; i++) {
        Reg *r = &regs[i];
        if (r->csr && !with_csrs) {
            continue;
        }
        g_byte_array_set_size(buf, 0);
        qemu_plugin_read_register(r->handle, buf);
        if (all || memcmp(r->old, buf->data, buf->len)) {
            r->size = buf->len;
            memcpy(r->old, buf->data, buf->len);
            fprintf(out, " %s=", r->name);
            for (int b = r->size; b--;) {
                fprintf(out, "%02x", r->old[b]);
            }
        }
    }
    fputs(memory->str, out);
    fputc('\n', out);
    g_string_truncate(memory, 0);
    events++;
}

static void retire(uint64_t next, bool known)
{
    fprintf(out, "R %" PRIx64 " %x %" PRIx64, pending_pc, pending_word, next);
    known ? fprintf(out, " %" PRIx64, number(priv)) : fputs(" -", out);
    changes(false, known);
    pending = false;
}

static void begin(unsigned int hart, void *data)
{
    uint64_t here = number(pc);  // qemu_plugin_insn_vaddr() is wrong when a block is used at two addresses of the same page
    if (pending) {
        retire(here, true);
    } else if (!events) {
        if (here != START) {
            return;  // QEMU's boot ROM
        }
        fprintf(out, "S %" PRIx64 " %" PRIx64, here, number(priv));
        changes(true, true);
    }
    if (flip_reg >= 0 && events >= flip_at) {
        number(regs[flip_reg].handle);
        buf->data[0] ^= 1;
        qemu_plugin_write_register(regs[flip_reg].handle, buf);
        flip_reg = -1;
    }
    pending = true;
    pending_pc = here;
    pending_word = (uintptr_t)data;
}

static void trap(unsigned int hart, enum qemu_plugin_discon_type type, uint64_t from, uint64_t to, void *data)
{
    if (!events || type == QEMU_PLUGIN_DISCON_HOSTCALL) {
        return;
    }
    bool interrupt = type == QEMU_PLUGIN_DISCON_INTERRUPT;
    uint64_t now = number(priv), cause = by_name((now & 3) == 3 ? "mcause" : "scause");  // scause is that of the guest in a guest
    if (pending && (interrupt || from != pending_pc || (cause < 32 && BEFORE >> cause & 1))) {
        retire(from, false);
    }
    fprintf(out, "%c %" PRIx64 " %" PRIx64 " %" PRIx64 " %" PRIx64, interrupt ? 'I' : 'T', cause, from, to, now);
    changes(false, true);
    pending = false;
}

static void note(qemu_plugin_meminfo_t info, uint64_t vaddr, int size, uint64_t value)
{
    int here = MIN(size, (int)(4096 - vaddr % 4096));  // the next page may be anywhere
    uint64_t part = here < 8 ? value & ((1ull << 8 * here) - 1) : value;
    g_string_append_printf(memory, " %c:%" PRIx64 ":%" PRIx64 ":%d:%" PRIx64, qemu_plugin_mem_is_store(info) ? 's' : 'l', vaddr,
                           qemu_plugin_hwaddr_phys_addr(qemu_plugin_get_hwaddr(info, vaddr)), here, part);
    if (here < size) {
        note(info, vaddr + here, size - here, value >> 8 * here);
    }
}

static void access(unsigned int hart, qemu_plugin_meminfo_t info, uint64_t vaddr, void *data)
{
    if (!pending || (!qemu_plugin_mem_is_store(info) && (pending_word & 0xf800007f) == 0x1800002f)) {
        return;  // an sc is no load, but QEMU does it with a compare and exchange
    }
    qemu_plugin_mem_value v = qemu_plugin_mem_get_value(info);
    int size = 1 << qemu_plugin_mem_size_shift(info);
    uint64_t low = v.type == QEMU_PLUGIN_MEM_VALUE_U8 ? v.data.u8 : v.type == QEMU_PLUGIN_MEM_VALUE_U16 ? v.data.u16 :
                   v.type == QEMU_PLUGIN_MEM_VALUE_U32 ? v.data.u32 : v.type == QEMU_PLUGIN_MEM_VALUE_U64 ? v.data.u64 : v.data.u128.low;
    note(info, vaddr, MIN(size, 8), low);
    if (size == 16) {
        note(info, vaddr + 8, 8, v.data.u128.high);
    }
}

static void translated(struct qemu_plugin_tb *tb, void *data)
{
    for (size_t i = 0; i < qemu_plugin_tb_n_insns(tb); i++) {
        struct qemu_plugin_insn *insn = qemu_plugin_tb_get_insn(tb, i);
        uint32_t word = 0;
        qemu_plugin_insn_data(insn, &word, sizeof(word));
        qemu_plugin_register_vcpu_insn_exec_cb(insn, begin, QEMU_PLUGIN_CB_RW_REGS, (void *)(uintptr_t)word);
        qemu_plugin_register_vcpu_mem_cb(insn, access, QEMU_PLUGIN_CB_NO_REGS, QEMU_PLUGIN_MEM_RW, NULL);
    }
}

static void init(unsigned int hart, void *data)
{
    GArray *all = qemu_plugin_get_registers();
    int seen[3] = {0};
    for (guint i = 0; i < all->len; i++) {
        qemu_plugin_reg_descriptor *d = &g_array_index(all, qemu_plugin_reg_descriptor, i);
        int kind = strstr(d->feature, ".cpu") ? 0 : strstr(d->feature, ".fpu") ? 1 : strstr(d->feature, ".vector") ? 2 : 3;
        Reg r = {.handle = d->handle, .csr = kind == 3};
        if (!strcmp(d->name, "pc")) {
            pc = d->handle;
            continue;
        } else if (!strcmp(d->name, "priv")) {
            priv = d->handle;
            continue;
        } else if (kind < 3) {
            snprintf(r.name, sizeof(r.name), "%c%d", "xfv"[kind], seen[kind]++);
        } else if (g_strv_contains((const char *const *)csrs, d->name)) {
            snprintf(r.name, sizeof(r.name), "%s", d->name);
        } else {
            continue;
        }
        if (n_regs == REGS) {
            abort();
        }
        if (!strcmp(r.name, flip_name)) {
            flip_reg = n_regs;
        }
        regs[n_regs++] = r;
    }
    for (char **c = csrs; *c; c++) {
        by_name(*c);
    }
    if (n_regs != 96 + (int)g_strv_length(csrs)) {
        abort();
    }
}

static void finish(void *data)
{
    fprintf(out, "E %" PRIu64 "\n", events);
    fclose(out);
}

QEMU_PLUGIN_EXPORT int qemu_plugin_install(qemu_plugin_id_t id, const qemu_info_t *info, int argc, char **argv)
{
    for (int i = 0; i < argc; i++) {
        if (g_str_has_prefix(argv[i], "out=")) {
            out = fopen(argv[i] + 4, "w");
        } else if (g_str_has_prefix(argv[i], "csrs=")) {
            csrs = g_strsplit(argv[i] + 5, ":", 0);
        } else if (g_str_has_prefix(argv[i], "flip=")) {
            char *end;
            flip_at = strtoull(argv[i] + 5, &end, 10);
            flip_name = g_strdup(end + 1);
        } else {
            return -1;
        }
    }
    if (!out || !csrs) {
        return -1;
    }
    buf = g_byte_array_new();
    memory = g_string_new("");
    qemu_plugin_register_vcpu_init_cb(id, init, NULL);
    qemu_plugin_register_vcpu_tb_trans_cb(id, translated, NULL);
    qemu_plugin_register_vcpu_discon_cb(id, QEMU_PLUGIN_DISCON_ALL, trap, NULL);
    qemu_plugin_register_atexit_cb(id, finish, NULL);
    return 0;
}
