// Runs the segments of segs.S and prints one line for each. Nothing is printed before the last one is done, so that the whole
// run up to there is the same on every simulator.
#include "instret.h"
typedef unsigned long ulong;
typedef unsigned char u8;

struct seg { const char *name; void (*fn)(void); ulong order; };
extern const struct seg probes_start[], probes_end[];  // names from link.ld
extern volatile ulong tohost;
void run_seg(void (*fn)(void), ulong result[2]);

#define csrr(n) ({ ulong v_; asm volatile("csrr %0, %1" : "=r"(v_) : "i"(n) : "memory"); v_; })
#define csrw(n, v) asm volatile("csrw %0, %1" :: "i"(n), "r"((ulong)(v)) : "memory")

__attribute__((aligned(PAGE))) ulong root[512], mid[512], leaf_s[512], leaf_u[512];
__attribute__((aligned(PAGE))) u8 page[16 * PAGE], page2[16 * PAGE];
ulong satp_sv39;

static void print(const char *s)
{
    for (volatile u8 *uart = (u8 *)UART; *s; s++) {
        while (!(uart[5] & 0x20)) {}
        uart[0] = *s;
    }
}

static void print_hex(ulong v)
{
    char b[18] = " ";
    for (int i = 0; i < 16; i++, v <<= 4)
        b[i + 1] = "0123456789abcdef"[v >> 60];
    b[17] = 0;
    print(b);
}

static __attribute__((noreturn)) void finish(void)
{
    csrw(0x305, (ulong)&&stop & ~3ul);
    tohost = 1;                            // ends Spike, plain memory on QEMU
    *(volatile unsigned *)0x100000 = 0x5555;  // ends QEMU, access fault on Spike
stop:
    for (;;) {}
}

static __attribute__((noreturn, aligned(4))) void fatal(void)
{
    print("ERROR unexpected trap: mcause, mepc, mtval");
    print_hex(csrr(0x342));
    print_hex(csrr(0x341));
    print_hex(csrr(0x343));
    print("\n");
    finish();
}

static void reset(void)
{
    csrw(0x300, 1ul << 13 | 1ul << 9);     // mstatus: FS and VS initial, no interrupts
    csrw(0x304, 0); csrw(0x344, 0);        // mie mip
    csrw(0x302, 0); csrw(0x303, 0);        // medeleg mideleg
    csrw(0x30a, 1ul << 63 | 0xf0);         // menvcfg: STCE, cache block instructions
    csrw(0x14d, ~0ul);                     // stimecmp
    csrw(0x180, 0); csrw(0x280, 0); csrw(0x680, 0);  // satp vsatp hgatp
    csrw(0x320, 0);                        // mcountinhibit
    csrw(0x305, fatal);
}

static void setup(void)
{
    csrw(0x3b0, ~0ul); csrw(0x3a0, 0x1f);  // PMP: all memory, RWX
    csrw(0x306, 7); csrw(0x106, 7);        // mcounteren scounteren: cycle, time, instret
#define PTE(pa, flags) ((ulong)(pa) >> 12 << 10 | 0xcf | (flags))  // V, R, W, X, A, D
    root[2] = PTE(0x80000000ul, 0);
    root[3] = PTE(0x80000000ul, 0x10);     // U
    root[4] = 0x80000000ul >> 12 << 10 | 0xc5;  // V, W, A, D: shadow stack
    root[VA_S >> 30] = (ulong)mid >> 12 << 10 | 1;
    mid[0] = (ulong)leaf_s >> 12 << 10 | 1;
    mid[1] = (ulong)leaf_u >> 12 << 10 | 1;
    for (int i = 0; i < 512; i++) {
        leaf_s[i] = PTE(page + (i & 15) * PAGE, 0);
        leaf_u[i] = PTE(page + (i & 15) * PAGE, 0x10);
    }
    satp_sv39 = 8ul << 60 | (ulong)root >> 12;
}

// Ordinary compiled code, with everything that the compiler may use: sorting, hashing, a matrix product.
__attribute__((target("arch=rv64gcv_zba_zbb_zbs"), optimize("O3"))) ulong workload(void)
{
    static unsigned a[SORT];
    static float x[24][24], y[24][24], z[24][24];
    ulong h = 1469598103934665603ul;
    unsigned v = 1;
    for (int i = 0; i < SORT; i++)
        a[i] = v = v * 1103515245u + 12345u;
    for (int i = 1; i < SORT; i++) {
        unsigned t = a[i];
        int j = i;
        for (; j && a[j - 1] > t; j--)
            a[j] = a[j - 1];
        a[j] = t;
    }
    for (int i = 0; i < SORT; i++)
        h = (h ^ a[i]) * 1099511628211ul;
    for (int i = 0; i < 24; i++)
        for (int j = 0; j < 24; j++)
            x[i][j] = i + j, y[i][j] = i - j, z[i][j] = 0;
    for (int i = 0; i < 24; i++)
        for (int k = 0; k < 24; k++)
            for (int j = 0; j < 24; j++)
                z[i][j] += x[i][k] * y[k][j];
    return h + (ulong)z[7][7];
}

void main(ulong start)
{
    static ulong result[64][2];
    ulong total = 0;
    const struct seg *s;
    setup();
    for (s = probes_start; s < probes_end; s++) {
        reset();
        if (!total && s->order == 2)
            total = csrr(0xb02) - start;
        run_seg(s->fn, result[s - probes_start]);
    }
    reset();
    for (s = probes_start; s < probes_end; s++) {
        if (total && s->order == 2) {
            print("TOTAL");
            print_hex(total);
            print("\n");
            total = 0;
        }
        print("SEG ");
        print(s->name);
        print_hex(result[s - probes_start][0]);
        print_hex(result[s - probes_start][1]);
        print("\n");
    }
    print("DONE\n");
    finish();
}
