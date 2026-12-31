// QEMU plugin: what goes on between the harts, the NPU arrays and the memory, by phase and by what the memory is for.
//   commands   that the arrays have taken, by kind, and their rows; those they have refused
//   registers  of the arrays that the harts read and wrote: software that polls is seen here
//   relax      instructions with which a hart that waits in a loop gives way: pause, and wrs.nto or wrs.sto. cpu_relax() of Linux has one
//   memory     bytes that the arrays read and wrote, and cbo.* of the harts, each for one line of 64 bytes
// The software marks with instructions that do nothing else, in user mode or on bare metal:
//   slti zero, zero, N   from here on it is phase N, for all harts; count.c takes the same mark
//   slti zero, a0, N     the a1 bytes at a0 are region N, whole lines, until they are marked again. The numbers mean what the software wants
// Without marks all is phase 0, region 0. A line "memory" with region -1 is what lies outside the RAM.
//
// These are numbers of events, not a measure of time. A cbo.* counts when it starts, also when it traps then: because the mode may not
// use it, or with a page fault, and then again when it is repeated.
// The access of a DMA that ends in an error counts too. Loads and stores of the harts are not counted: that needs a model of the caches (E3).
//
// Arguments: out=FILE ram=BYTES. The file, only lines that are not all 0:
//   commands <phase> <array> <LOADs> <their rows> <MATMULs> <rows> <STOREs> <rows> <refused>
//   register <phase> <array> <offset> <reads> <writes>
//   relax <phase> <where> <pause> <wrs.*>    where: 0 programs and firmware, 1 modules of Linux, 2 the rest of Linux; needs nokaslr
//   memory <phase> <region> <bytes read> <bytes written> <cbo.inval> <cbo.clean> <cbo.flush> <cbo.zero>
//   errors <number>
//   end
#include <dlfcn.h>
#include <inttypes.h>
#include <stdio.h>
#include "hart.h"

QEMU_PLUGIN_EXPORT int qemu_plugin_version = QEMU_PLUGIN_VERSION;

enum { PHASES = 16, REGIONS = 8, ARRAYS = 80, REGS = 0x1100 / 4 };  // REGIONS stands for outside the RAM
enum { PAUSE = 0x0100000f, WRS_NTO = 0x00d00073, WRS_STO = 0x01d00073 };
enum { PHASE = 0x02013, REGION = 0x52013, CMD_PUSH = 8 };
enum { READ, WRITTEN, CBO, MEMORY = CBO + CBOS };
enum { LOAD = 1, STORE = 3, REFUSED = 6, COMMANDS };
enum { LOW, MODULES, KERNEL, PLACES };  // the kernel is linked to the last 2 GB, modules are in the 2 GB before

typedef void Watch(const char *array, bool write, uint64_t addr, uint64_t size);
typedef void Told(const char *array, bool write, uint32_t reg, uint32_t value, bool done);

static uint8_t *region;  // of each line
static int phase;
static FILE *out;
static uint64_t memory[PHASES][REGIONS + 1][MEMORY], commands[PHASES][ARRAYS][COMMANDS], registers[PHASES][ARRAYS][REGS][2], relax[PHASES][PLACES][2];

static int now(void) { return __atomic_load_n(&phase, __ATOMIC_RELAXED); }

static void on_phase(unsigned int hart, void *n)
{
    if (GPOINTER_TO_INT(n) >= PHASES) {
        add(&errors, 1);
    } else {
        __atomic_store_n(&phase, GPOINTER_TO_INT(n), __ATOMIC_RELAXED);
    }
}

static void on_region(unsigned int hart, void *n)
{
    uint64_t at, size, addr;
    if (!value(hart, 10, &at) || !value(hart, 11, &size) || at % LINE || size % LINE || GPOINTER_TO_INT(n) >= REGIONS) {
        add(&errors, 1);
        return;
    }
    for (uint64_t end = at + size, next; at < end; at = next) {
        next = MIN(end, at / PAGE * PAGE + PAGE);
        if (qemu_plugin_translate_vaddr(at, &addr) && addr - RAM < ram) {
            memset(region + (addr - RAM) / LINE, GPOINTER_TO_INT(n), (next - at) / LINE);
        } else {
            add(&errors, 1);
        }
    }
}

static void on_cbo(unsigned int hart, void *what)
{
    uint64_t addr = operand(hart, GPOINTER_TO_INT(what) >> 3);
    if (addr) {
        add(&memory[now()][region[(addr - RAM) / LINE]][CBO + (GPOINTER_TO_INT(what) & 7)], 1);
    }
}

static void on_relax(unsigned int hart, void *wrs)  // and where, times 2
 { add(&relax[now()][GPOINTER_TO_INT(wrs) >> 1][GPOINTER_TO_INT(wrs) & 1], 1); }

static int number(const char *array)  // "platform.npu_3"
{
    const char *n = strrchr(array, '_');
    int i = n ? atoi(n + 1) : ARRAYS;
    add(&errors, i >= ARRAYS);
    return i < ARRAYS ? i : 0;
}

static void on_register(const char *array, bool write, uint32_t reg, uint32_t v, bool done)
{
    int i = number(array);
    if (write && reg == CMD_PUSH) {
        int op = v & 3;
        if (done && op >= LOAD && op <= STORE) {
            add(&commands[now()][i][2 * (op - LOAD)], 1);
            add(&commands[now()][i][2 * (op - LOAD) + 1], v >> 16);
        } else {
            add(&commands[now()][i][REFUSED], 1);
        }
    }
    if (reg / 4 < REGS) {  // there is nothing above, so an access there is an error of the bus
        add(&registers[now()][i][reg / 4][write], 1);
    }
}

static void finish(void)
{
    static int done;  // every array calls it
    if (__atomic_exchange_n(&done, 1, __ATOMIC_SEQ_CST)) {
        return;
    }
#define ANY(list) ({ uint64_t any_ = 0; for (size_t k_ = 0; k_ < G_N_ELEMENTS(list); k_++) any_ |= (list)[k_]; any_; })
#define PRINT(list) ({ for (size_t k_ = 0; k_ < G_N_ELEMENTS(list); k_++) fprintf(out, " %" PRIu64, (list)[k_]); fprintf(out, "\n"); })
    for (int p = 0; p < PHASES; p++) {
        for (int i = 0; i < ARRAYS; i++) {
            if (ANY(commands[p][i])) {
                fprintf(out, "commands %d %d", p, i);
                PRINT(commands[p][i]);
            }
            for (int r = 0; r < REGS; r++) {
                if (ANY(registers[p][i][r])) {
                    fprintf(out, "register %d %d %#x", p, i, 4 * r);
                    PRINT(registers[p][i][r]);
                }
            }
        }
        for (int w = 0; w < PLACES; w++) {
            if (ANY(relax[p][w])) {
                fprintf(out, "relax %d %d", p, w);
                PRINT(relax[p][w]);
            }
        }
        for (int g = 0; g <= REGIONS; g++) {
            if (ANY(memory[p][g])) {
                fprintf(out, "memory %d %d", p, g < REGIONS ? g : -1);
                PRINT(memory[p][g]);
            }
        }
    }
    fprintf(out, "errors %" PRIu64 "\nend\n", errors);
    fclose(out);
}

// array is NULL when the simulation has stopped. The end of the process would be too late: on its way there qbox crashes now and then
static void on_dma(const char *array, bool write, uint64_t addr, uint64_t size)
{
    if (!array) {
        finish();
        return;
    }
    for (uint64_t end = addr + size, next; addr < end; addr = next) {
        next = MIN(end, addr / LINE * LINE + LINE);
        add(&memory[now()][addr - RAM < ram ? region[(addr - RAM) / LINE] : REGIONS][write ? WRITTEN : READ], next - addr);
    }
}

static void on_block(struct qemu_plugin_tb *tb, void *data)
{
    for (size_t i = 0; i < qemu_plugin_tb_n_insns(tb); i++) {
        struct qemu_plugin_insn *insn = qemu_plugin_tb_get_insn(tb, i);
        uint32_t word = 0;
        qemu_plugin_insn_data(insn, &word, sizeof word);
        int op = cbo_kind(word);
        void *n = GINT_TO_POINTER(word >> 20);
        if (op < CBOS) {
            qemu_plugin_register_vcpu_insn_exec_cb(insn, on_cbo, QEMU_PLUGIN_CB_R_REGS, GINT_TO_POINTER(op | (word >> 15 & 31) << 3));
        } else if (word == PAUSE || word == WRS_NTO || word == WRS_STO) {
            uint64_t top = qemu_plugin_insn_vaddr(insn) >> 31;
            int where = top == 0x1ffffffff ? KERNEL : top == 0x1fffffffe ? MODULES : LOW;
            qemu_plugin_register_vcpu_insn_exec_cb(insn, on_relax, QEMU_PLUGIN_CB_NO_REGS, GINT_TO_POINTER(where << 1 | (word != PAUSE)));
        } else if ((word & 0xfffff) == PHASE && !(qemu_plugin_insn_vaddr(insn) >> 63)) {
            qemu_plugin_register_vcpu_insn_exec_cb(insn, on_phase, QEMU_PLUGIN_CB_NO_REGS, n);
        } else if ((word & 0xfffff) == REGION && !(qemu_plugin_insn_vaddr(insn) >> 63)) {
            qemu_plugin_register_vcpu_insn_exec_cb(insn, on_region, QEMU_PLUGIN_CB_R_REGS, n);
        }
    }
}

static void on_hart(unsigned int hart, void *data)
{
    find_registers(hart);
    Watch **watch = dlsym(RTLD_DEFAULT, "rv_npu_watch");  // the module is there before the harts
    Told **told = dlsym(RTLD_DEFAULT, "rv_npu_told");
    if (watch && told) {  // without them the results never come
        *watch = on_dma;
        *told = on_register;
    }
}

QEMU_PLUGIN_EXPORT int qemu_plugin_install(qemu_plugin_id_t id, const qemu_info_t *info, int argc, char **argv)
{
    for (int i = 0; i < argc; i++) {
        if (g_str_has_prefix(argv[i], "out=")) {
            out = fopen(argv[i] + 4, "w");
        } else if (g_str_has_prefix(argv[i], "ram=")) {
            ram = g_ascii_strtoull(argv[i] + 4, NULL, 0);
        }
    }
    if (!out || !ram) {
        fprintf(stderr, "traffic: needs out=FILE,ram=BYTES\n");
        return -1;
    }
    region = g_malloc0(ram / LINE);
    qemu_plugin_register_vcpu_init_cb(id, on_hart, NULL);
    qemu_plugin_register_vcpu_tb_trans_cb(id, on_block, NULL);
    return 0;
}
