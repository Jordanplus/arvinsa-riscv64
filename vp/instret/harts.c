// QEMU plugin: how often does each hart run "addi t0, t0, -1"? Counted inline and in a callback that is told the hart.
#include <qemu-plugin.h>
#include <stdio.h>
#include <string.h>

QEMU_PLUGIN_EXPORT int qemu_plugin_version = QEMU_PLUGIN_VERSION;
static qemu_plugin_u64 inlined, called;
static FILE *out;

static void count(unsigned int hart, void *data)
{
    qemu_plugin_u64_add(called, hart, 1);
}

static void translated(struct qemu_plugin_tb *tb, void *data)
{
    for (size_t i = 0; i < qemu_plugin_tb_n_insns(tb); i++) {
        struct qemu_plugin_insn *insn = qemu_plugin_tb_get_insn(tb, i);
        uint32_t word = 0;
        qemu_plugin_insn_data(insn, &word, sizeof(word));
        if (word == 0xfff28293) {
            qemu_plugin_register_vcpu_insn_exec_inline_per_vcpu(insn, QEMU_PLUGIN_INLINE_ADD_U64, inlined, 1);
            qemu_plugin_register_vcpu_insn_exec_cb(insn, count, QEMU_PLUGIN_CB_NO_REGS, NULL);
        }
    }
}

static void finish(void *data)
{
    for (int i = 0; i < qemu_plugin_num_vcpus(); i++) {
        fprintf(out, "%llu %llu\n", (unsigned long long)qemu_plugin_u64_get(inlined, i), (unsigned long long)qemu_plugin_u64_get(called, i));
    }
    fclose(out);
}

QEMU_PLUGIN_EXPORT int qemu_plugin_install(qemu_plugin_id_t id, const qemu_info_t *info, int argc, char **argv)
{
    if (argc != 1 || strncmp(argv[0], "out=", 4) || !(out = fopen(argv[0] + 4, "w"))) {
        return -1;
    }
    inlined = qemu_plugin_scoreboard_u64(qemu_plugin_scoreboard_new(sizeof(uint64_t)));
    called = qemu_plugin_scoreboard_u64(qemu_plugin_scoreboard_new(sizeof(uint64_t)));
    qemu_plugin_register_vcpu_tb_trans_cb(id, translated, NULL);
    qemu_plugin_register_atexit_cb(id, finish, NULL);
    return 0;
}
