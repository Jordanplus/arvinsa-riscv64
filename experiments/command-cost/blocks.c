// QEMU plugin: how often each block of the kernel and of the firmware runs, by task (the register tp), in the phases PROMPT and ANSWER of sw/llm.
// Argument: out=FILE. The file is written again at every mark of a phase:
//   errors <number>
//   task <slot> <tp>
//   <address> <instructions> <phase> <slot> <runs>     slot TASKS: the firmware
//   end
#pragma clang diagnostic ignored "-Wunused-function"  // of hart.h
#include <inttypes.h>
#include <stdio.h>
#include <unistd.h>
#include "hart.h"

QEMU_PLUGIN_EXPORT int qemu_plugin_version = QEMU_PLUGIN_VERSION;

enum { TASKS = 320, PHASE = 0x02013, PROMPT = 2, ANSWER = 3, PHASES = 5, FIRMWARE = 0x200000 };

struct block {
    struct block *next;
    uint64_t at, insns, runs[2][TASKS + 1];
};

static struct block *all;
static GMutex lock;
static FILE *out;
static int phase;
static uint64_t task[TASKS];

static int slot(unsigned int hart, uint64_t tp)
{
    static struct { uint64_t tp; int i; } last[HARTS];
    for (int i = 0; last[hart].tp != tp; i++) {
        uint64_t old = 0;
        if (i == TASKS) {
            add(&errors, 1);
            return 0;
        }
        if (__atomic_compare_exchange_n(&task[i], &old, tp, false, __ATOMIC_SEQ_CST, __ATOMIC_SEQ_CST) || old == tp) {
            last[hart].tp = tp;
            last[hart].i = i;
        }
    }
    return last[hart].i;
}

static void on_run(unsigned int hart, void *data)
{
    struct block *b = data;
    uint64_t tp;
    int p = __atomic_load_n(&phase, __ATOMIC_RELAXED);
    if (p == PROMPT || p == ANSWER) {
        add(&b->runs[p - PROMPT][b->at >> 63 && value(hart, 4, &tp) ? slot(hart, tp ? tp : 1) : TASKS], 1);
    }
}

static void on_phase(unsigned int hart, void *n)
{
    errors += GPOINTER_TO_INT(n) >= PHASES;
    __atomic_store_n(&phase, GPOINTER_TO_INT(n), __ATOMIC_RELAXED);
    g_mutex_lock(&lock);
    rewind(out);
    errors += ftruncate(fileno(out), 0) != 0;
    fprintf(out, "errors %" PRIu64 "\n", errors);
    for (int i = 0; i < TASKS && task[i]; i++) {
        fprintf(out, "task %d %" PRIx64 "\n", i, task[i]);
    }
    for (struct block *b = all; b; b = b->next) {
        for (int i = 0; i < 2 * (TASKS + 1); i++) {
            if (b->runs[0][i]) {
                fprintf(out, "%" PRIx64 " %" PRIu64 " %d %d %" PRIu64 "\n", b->at, b->insns, PROMPT + i / (TASKS + 1), i % (TASKS + 1), b->runs[0][i]);
            }
        }
    }
    fprintf(out, "end\n");
    fflush(out);
    g_mutex_unlock(&lock);
}

static struct block *block(uint64_t at, uint64_t insns)
{
    struct block *b = g_new0(struct block, 1);
    *b = (struct block){.at = at, .insns = insns};
    g_mutex_lock(&lock);
    b->next = all;
    all = b;
    g_mutex_unlock(&lock);
    return b;
}

static void on_block(struct qemu_plugin_tb *tb, void *data)
{
    uint64_t at = qemu_plugin_tb_vaddr(tb);
    size_t n = qemu_plugin_tb_n_insns(tb);
    // Modules by instruction: with --icount QEMU starts a block again that touches the register of a device in its middle
    bool module = at >> 31 == 0x1fffffffe;
    if (!module && (at >> 63 || at - RAM < FIRMWARE)) {
        qemu_plugin_register_vcpu_tb_exec_cb(tb, on_run, QEMU_PLUGIN_CB_R_REGS, block(at, n));
        return;
    }
    for (size_t i = 0; i < n; i++) {
        struct qemu_plugin_insn *insn = qemu_plugin_tb_get_insn(tb, i);
        uint32_t word = 0;
        qemu_plugin_insn_data(insn, &word, sizeof word);
        if (module) {
            qemu_plugin_register_vcpu_insn_exec_cb(insn, on_run, QEMU_PLUGIN_CB_R_REGS, block(qemu_plugin_insn_vaddr(insn), 1));
        } else if ((word & 0xfffff) == PHASE) {
            qemu_plugin_register_vcpu_insn_exec_cb(insn, on_phase, QEMU_PLUGIN_CB_NO_REGS, GINT_TO_POINTER(word >> 20));
        }
    }
}

static void on_hart(unsigned int hart, void *data) { find_registers(hart); }

QEMU_PLUGIN_EXPORT int qemu_plugin_install(qemu_plugin_id_t id, const qemu_info_t *info, int argc, char **argv)
{
    if (argc != 1 || !g_str_has_prefix(argv[0], "out=") || !(out = fopen(argv[0] + 4, "w"))) {
        fprintf(stderr, "blocks: needs out=FILE\n");
        return -1;
    }
    qemu_plugin_register_vcpu_init_cb(id, on_hart, NULL);
    qemu_plugin_register_vcpu_tb_trans_cb(id, on_block, NULL);
    return 0;
}
