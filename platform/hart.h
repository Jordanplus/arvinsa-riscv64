// What the plugins of this directory (coherence.c, traffic.c) read of a hart: registers, and the physical address that one holds.
#include <glib.h>
#include <qemu-plugin.h>
#include <stdint.h>
#include <string.h>

enum { LINE = 64, PAGE = 4096, HARTS = 256 };
enum { INVAL, CLEAN, FLUSH, ZERO, CBOS };
#define RAM 0x80000000ul

static uint64_t ram;     // bytes
static uint64_t errors;  // what a plugin did not understand: its numbers are not to be used
static struct qemu_plugin_register *x[HARTS][32];

// The counters are changed by several threads
static void add(uint64_t *to, uint64_t n) { __atomic_fetch_add(to, n, __ATOMIC_RELAXED); }

// Which cbo.* this instruction is, or CBOS
static int cbo_kind(uint32_t word)
{
    static const uint32_t cbos[CBOS] = {0x0000200f, 0x0010200f, 0x0020200f, 0x0040200f};
    int op = 0;
    while (op < CBOS && (word & 0xfff07fff) != cbos[op]) {
        op++;
    }
    return op;
}

static bool value(unsigned int hart, int r, uint64_t *v)
{
    g_autoptr(GByteArray) buf = g_byte_array_new();
    *v = 0;
    if (r && (!qemu_plugin_read_register(x[hart][r], buf) || buf->len != 8)) {
        add(&errors, 1);
        return false;
    }
    if (r) {
        memcpy(v, buf->data, 8);
    }
    return true;
}

// The physical address in rs1 of an instruction that is about to start, or 0 when it is not in the RAM. When there is none, that is an error:
// it may be a page fault, but also a pointer with a tag (Ssnpm), which QEMU does not take off here.
static uint64_t operand(unsigned int hart, int rs1)
{
    uint64_t vaddr, addr;
    if (!value(hart, rs1, &vaddr)) {
        return 0;
    }
    if (!qemu_plugin_translate_vaddr(vaddr, &addr)) {
        add(&errors, 1);
        return 0;
    }
    return addr - RAM < ram ? addr : 0;
}

static void find_registers(unsigned int hart)
{
    static const char *const names[] = {"", "ra", "sp", "gp", "tp", "t0", "t1", "t2", "fp", "s1", "a0", "a1", "a2", "a3", "a4", "a5", "a6", "a7",
                                        "s2", "s3", "s4", "s5", "s6", "s7", "s8", "s9", "s10", "s11", "t3", "t4", "t5", "t6"};
    g_autoptr(GArray) regs = qemu_plugin_get_registers();
    for (guint i = 0; i < regs->len; i++) {
        qemu_plugin_reg_descriptor *r = &g_array_index(regs, qemu_plugin_reg_descriptor, i);
        for (int k = 1; k < 32 && hart < HARTS; k++) {
            if (!strcmp(r->name, names[k])) {
                x[hart][k] = r->handle;
            }
        }
    }
    for (int k = 1; k < 32; k++) {
        errors += hart >= HARTS || !x[hart][k];
    }
}
