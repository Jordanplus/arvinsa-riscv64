// QEMU plugin: would this software also be right if the harts had caches that the NPU arrays do not see? (docs/arch/coherence.md)
// The platform has no caches, so software that forgets cbo.* gets the right data here. This one remembers for every line of the RAM
//   DIRTY   a hart has written it since it was last cleaned: the memory may still have the old bytes
//   STALE   an array has written it since it was last invalidated: a cache may still have the old bytes
// and reports what could go wrong with some cache, not what would with a certain one:
//   npu-read-dirty    an array reads a line that is DIRTY: it may get the old bytes
//   npu-write-dirty   an array writes a line that is DIRTY: the cache may write the old line over it later
//   cpu-read-stale    a hart reads a line that is STALE: it may get the old bytes
//   cpu-write-stale   a hart writes a part of a line that is STALE: the rest of the line may go back to the memory with the old bytes
//   inval-dirty       cbo.inval on a line that is DIRTY: what the hart has written may be lost
// After a report the line counts as repaired, so that one mistake is one report for a line.
//
// The harts tell it by callbacks for loads, stores and cbo.*, the arrays by rv_npu_watch (rv_npu.cc). Not seen: the fetch of
// instructions, the walks through page tables, and the devices of QEMU (the disk), which count as coherent. A fence that is missing is not seen.
// A cbo.* counts when it starts, also when it traps then because the mode may not use it. So does an sc, also when it fails: with a
// callback for its access, QEMU takes the RAM for a device there, and with env/qbox/0113 that is an access fault.
// Every page counts as cached: memory that is mapped as not cached (Svpbmt, dma_alloc_coherent) gives false reports.
//
// Arguments: out=FILE ram=BYTES. The file: a line for each report, up to MOST: rule, address of the line, who (an array, or a hart
// and its pc, without it for cbo.* and sc); then "total <name> <number>"; then "end". What QEMU and qbox say on stderr goes to FILE.stderr: in the middle of a line of
// the console it would make that unreadable, and qemu_plugin_get_hwaddr() does say something in every run.
#include <dlfcn.h>
#include <inttypes.h>
#include <stdio.h>
#include "hart.h"

QEMU_PLUGIN_EXPORT int qemu_plugin_version = QEMU_PLUGIN_VERSION;

enum { MOST = 1000 };
enum { DIRTY = 1, STALE = 2 };

typedef void Watch(const char *array, bool write, uint64_t addr, uint64_t size);

static uint8_t *lines;
static FILE *out;
static GMutex lock;  // for out and reports
static uint64_t reports, read_bytes, written_bytes, cbo[CBOS], cleaned, invalidated;

static void report(const char *rule, uint64_t line, const char *who, int hart, uint64_t pc)
{
    g_mutex_lock(&lock);
    if (reports++ < MOST) {
        fprintf(out, "%s %" PRIx64 " ", rule, RAM + line * LINE);
        if (who) {
            fprintf(out, "%s\n", who);
        } else if (pc) {
            fprintf(out, "hart %d pc %" PRIx64 "\n", hart, pc);
        } else {
            fprintf(out, "hart %d\n", hart);
        }
    }
    g_mutex_unlock(&lock);
}

// Sets and clears bits of a line, and returns what it was
static uint8_t change(uint64_t line, uint8_t clear, uint8_t set)
{
    uint8_t old = __atomic_load_n(&lines[line], __ATOMIC_RELAXED);
    while ((uint8_t)((old & ~clear) | set) != old &&
           !__atomic_compare_exchange_n(&lines[line], &old, (uint8_t)((old & ~clear) | set), false, __ATOMIC_SEQ_CST, __ATOMIC_RELAXED)) {
    }
    return old;
}

static void touch(int hart, uint64_t addr, uint64_t size, bool store, uint64_t pc)
{
    if (addr - RAM >= ram) {
        return;
    }
    for (uint64_t l = (addr - RAM) / LINE; l <= (addr - RAM + size - 1) / LINE; l++) {
        if (change(l, STALE, store ? DIRTY : 0) & STALE) {
            report(store ? "cpu-write-stale" : "cpu-read-stale", l, NULL, hart, pc);
        }
    }
}

static void on_memory(unsigned int hart, qemu_plugin_meminfo_t info, uint64_t vaddr, void *pc)
{
    // It asks the TLB. When the access itself has emptied that (the first one to a part of the RAM does), it complains and gives nothing
    struct qemu_plugin_hwaddr *hw = qemu_plugin_get_hwaddr(info, vaddr);
    uint64_t size = 1ull << qemu_plugin_mem_size_shift(info), first = MIN(size, PAGE - vaddr % PAGE), addr;
    bool store = qemu_plugin_mem_is_store(info), known = true;
    if (hw) {
        addr = qemu_plugin_hwaddr_phys_addr(hw);
    } else {
        known = qemu_plugin_translate_vaddr(vaddr, &addr);
    }
    if (known) {
        touch(hart, addr, first, store, (uint64_t)pc);
    }
    if (first < size) {  // the rest is in another page
        known = known && qemu_plugin_translate_vaddr(vaddr + first, &addr);
        if (known) {
            touch(hart, addr, size - first, store, (uint64_t)pc);
        }
    }
    add(&errors, !known);
}

static void on_sc(unsigned int hart, void *rs1)
{
    uint64_t addr = operand(hart, GPOINTER_TO_INT(rs1));
    if (addr) {
        touch(hart, addr, 1, true, 0);
    }
}

static void on_cbo(unsigned int hart, void *what)
{
    int op = GPOINTER_TO_INT(what) & 7;
    uint64_t addr = operand(hart, GPOINTER_TO_INT(what) >> 3);
    if (!addr) {
        return;
    }
    uint64_t l = (addr - RAM) / LINE;
    uint8_t old = change(l, op == CLEAN ? DIRTY : DIRTY | STALE, op == ZERO ? DIRTY : 0);
    add(&cbo[op], 1);
    if (op == INVAL && old & DIRTY) {
        report("inval-dirty", l, NULL, hart, 0);
    }
    add(&cleaned, (op == CLEAN || op == FLUSH) && old & DIRTY);
    add(&invalidated, (op == INVAL || op == FLUSH) && old & STALE);
}

static void finish(void)
{
    static bool done;  // every array calls it
    g_mutex_lock(&lock);
    if (done) {
        g_mutex_unlock(&lock);
        return;
    }
    done = true;
    const struct { const char *name; uint64_t n; } totals[] = {
        {"reports", reports}, {"errors", errors}, {"npu-read-bytes", read_bytes}, {"npu-written-bytes", written_bytes}, {"cbo.inval", cbo[INVAL]},
        {"cbo.clean", cbo[CLEAN]}, {"cbo.flush", cbo[FLUSH]}, {"cbo.zero", cbo[ZERO]}, {"dirty-lines-cleaned", cleaned}, {"stale-lines-invalidated", invalidated}};
    for (size_t i = 0; i < G_N_ELEMENTS(totals); i++) {
        fprintf(out, "total %s %" PRIu64 "\n", totals[i].name, totals[i].n);
    }
    fprintf(out, "end\n");
    fclose(out);
    out = fopen("/dev/null", "w");  // the harts may still run
    g_mutex_unlock(&lock);
}

// Before an array reads or writes the memory; array is NULL when the simulation has stopped. The end of the process would be too late for the
// results: on its way there qbox crashes about once in 400 runs.
static void on_dma(const char *array, bool write, uint64_t addr, uint64_t size)
{
    if (!array) {
        finish();
        return;
    }
    if (addr - RAM >= ram || size > ram - (addr - RAM)) {
        return;
    }
    add(write ? &written_bytes : &read_bytes, size);
    for (uint64_t l = (addr - RAM) / LINE; l <= (addr - RAM + size - 1) / LINE; l++) {
        if (change(l, DIRTY, write ? STALE : 0) & DIRTY) {
            report(write ? "npu-write-dirty" : "npu-read-dirty", l, array, 0, 0);
        }
    }
}

static void on_block(struct qemu_plugin_tb *tb, void *data)
{
    for (size_t i = 0; i < qemu_plugin_tb_n_insns(tb); i++) {
        struct qemu_plugin_insn *insn = qemu_plugin_tb_get_insn(tb, i);
        uint32_t word = 0;
        qemu_plugin_insn_data(insn, &word, sizeof word);
        int op = cbo_kind(word), rs1 = word >> 15 & 31;
        if (op < CBOS) {
            qemu_plugin_register_vcpu_insn_exec_cb(insn, on_cbo, QEMU_PLUGIN_CB_R_REGS, GINT_TO_POINTER(op | rs1 << 3));
        } else if ((word & 0xf800607f) == 0x1800202f) {
            qemu_plugin_register_vcpu_insn_exec_cb(insn, on_sc, QEMU_PLUGIN_CB_R_REGS, GINT_TO_POINTER(rs1));
        } else {
            qemu_plugin_register_vcpu_mem_cb(insn, on_memory, QEMU_PLUGIN_CB_NO_REGS, QEMU_PLUGIN_MEM_RW, (void *)qemu_plugin_insn_vaddr(insn));
        }
    }
}

static void on_hart(unsigned int hart, void *data)
{
    find_registers(hart);
    Watch **watch = dlsym(RTLD_DEFAULT, "rv_npu_watch");  // the module is there before the harts
    if (watch) {  // without it the results never come
        *watch = on_dma;
    }
}

QEMU_PLUGIN_EXPORT int qemu_plugin_install(qemu_plugin_id_t id, const qemu_info_t *info, int argc, char **argv)
{
    for (int i = 0; i < argc; i++) {
        if (g_str_has_prefix(argv[i], "out=")) {
            g_autofree char *messages = g_strconcat(argv[i] + 4, ".stderr", NULL);
            out = fopen(argv[i] + 4, "w");
            if (!freopen(messages, "w", stderr)) {
                return -1;
            }
        } else if (g_str_has_prefix(argv[i], "ram=")) {
            ram = g_ascii_strtoull(argv[i] + 4, NULL, 0);
        }
    }
    if (!out || !ram) {
        fprintf(stderr, "coherence: needs out=FILE,ram=BYTES\n");
        return -1;
    }
    lines = g_malloc0(ram / LINE);
    qemu_plugin_register_vcpu_init_cb(id, on_hart, NULL);
    qemu_plugin_register_vcpu_tb_trans_cb(id, on_block, NULL);
    return 0;
}
