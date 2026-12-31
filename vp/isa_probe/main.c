#include "probe.h"

extern const struct probe probes_start[], probes_end[];
extern volatile ulong tohost;
extern u8 low_stack_top[], run_exit[], s_trap_exit[];
void run_at(ulong pc, ulong arg, ulong sp, ulong ra);

__attribute__((aligned(PAGE))) ulong root[512], leaf[512], root4[512], root5[512];
static __attribute__((aligned(PAGE))) ulong mid[512];
__attribute__((aligned(0x10000))) u8 page[0x10000], page2[0x10000];

#define UART ((volatile u8 *)0x10000000)  // 16550, the same on QEMU virt and Spike

void print(const char *s)
{
    for (; *s; s++) {
        while (!(UART[5] & 0x20)) {}
        UART[0] = *s;
    }
}

void print_hex(ulong v)
{
    char b[17];
    for (int i = 0; i < 16; i++) {
        b[i] = "0123456789abcdef"[v >> 60];
        v <<= 4;
    }
    b[16] = 0;
    print(b);
}

static __attribute__((noreturn)) void finish(void)
{
    tohost = 1;                                                     // ends Spike, plain memory on QEMU
    TRY("sw %[v], 0(%[a])", OUT(), IN([v] "r"(0x5555), [a] "r"(0x100000)));  // ends QEMU, access fault on Spike
    for (;;) {}
}

static void *abandon[5];
static volatile int in_probe;

void unexpected_trap(void)
{
    if (in_probe)
        __builtin_longjmp(abandon, 1);
    print("ERROR trap outside TRY and run, cause ");
    print_hex(last.cause);
    print(" epc ");
    print_hex(last.epc);
    print(" tval ");
    print_hex(last.tval);
    print("\n");
    finish();
}

void *memset(void *d, int c, ulong n)
{
    for (volatile u8 *p = d; n--; p++)
        *p = c;
    return d;
}

void *memcpy(void *d, const void *s, ulong n)
{
    volatile u8 *p = d;
    for (const u8 *q = s; n--;)
        *p++ = *q++;
    return d;
}

#define MPP (3ul << 11)
#define MPV (1ul << 39)
#define MSTATUS_RESET ((1ul << 13) | (1ul << 9))  // FS and VS initial

void reset_state(void)
{
    csrw(0x300, MSTATUS_RESET);
#define ZERO(n) try_csrw(n, 0)
    ZERO(0x302); ZERO(0x303); ZERO(0x304); ZERO(0x344);              // medeleg mideleg mie mip
    ZERO(0x306); ZERO(0x320);                                        // mcounteren mcountinhibit
    ZERO(0x30c); ZERO(0x30d); ZERO(0x30e); ZERO(0x30f);              // mstateen0-3
    ZERO(0x747);                                                     // mseccfg
    ZERO(0x180); ZERO(0x106); ZERO(0x10a); ZERO(0x100);              // satp scounteren senvcfg sstatus
    ZERO(0x10c);                                                     // sstateen0
    ZERO(0x600); ZERO(0x602); ZERO(0x603); ZERO(0x604); ZERO(0x606); // hstatus hedeleg hideleg hie hcounteren
    ZERO(0x60a); ZERO(0x680); ZERO(0x645); ZERO(0x605); ZERO(0x60c); // henvcfg hgatp hvip htimedelta hstateen0
    ZERO(0x30a);                                                     // menvcfg, after senvcfg: QEMU keeps senvcfg.SSE else
    ZERO(0x280); ZERO(0x200); ZERO(0x204);                           // vsatp vsstatus vsie
    ZERO(0x308); ZERO(0x309); ZERO(0x608); ZERO(0x609);              // mvien mvip hvien hvictl
    try_csrw(0x14d, ~0ul);                                           // stimecmp, vstimecmp: never
    try_csrw(0x24d, ~0ul);
    csrw(0x300, MSTATUS_RESET);
    try_csrw(0x3b0, ~0ul);                                           // PMP entry 0: all memory, RWX
    try_csrw(0x3a0, 0x1f);
    TRY("sfence.vma", OUT(), IN());
    TRY(ARCH("h", "hfence.gvma\n hfence.vvma"), OUT(), IN());
    memset((void *)&strap, 0, sizeof strap);
}

ulong run_offset(int mode, ulong (*fn)(ulong), ulong arg, ulong offset)
{
    ulong want = (ulong)(mode & 3) << 11 | (mode & 4 ? MPV : 0);
    csrc(0x300, MPP | MPV | (1ul << 41));  // and MPELP
    csrs(0x300, want);
    if ((csrr(0x300) & (MPP | MPV)) != want)
        return NO_MODE;
    run_at((ulong)fn + offset, arg, (ulong)low_stack_top + offset, (ulong)run_exit + offset);
    if (last.cause >= ECALL_U && last.cause <= ECALL_M) {
        if (last.epc == (ulong)run_exit + offset)
            last.cause = OK;
        else if (last.epc == (ulong)s_trap_exit)
            last.cause = S_TRAP;
    }
    return last.cause;
}

ulong map_basic(void)
{
    memset(root, 0, PAGE);
    memset(mid, 0, PAGE);
    memset(leaf, 0, PAGE);
    memset(root4, 0, PAGE);
    memset(root5, 0, PAGE);
    root[2] = PTE(0x80000000ul, RWX_AD);        // 1 GiB pages
    root[3] = PTE(0x80000000ul, RWX_AD | PU);
    root[TEST_VA >> 30] = PTE(mid, PV);
    mid[0] = PTE(leaf, PV);
    root4[0] = PTE(root, PV);
    root5[0] = PTE(root4, PV);
    return satp_for(3);
}

ulong satp_for(int levels)
{
    return levels == 3 ? 8ul << 60 | (ulong)root >> 12
         : levels == 4 ? 9ul << 60 | (ulong)root4 >> 12
                       : 10ul << 60 | (ulong)root5 >> 12;
}

void fence_vma(void)
{
    asm volatile("sfence.vma" ::: "memory");
}

ulong peek(ulong a)
{
    return *(volatile ulong *)a;
}

ulong poke(ulong a)
{
    return *(volatile ulong *)a = 0x55;
}

int main(void)
{
    for (const struct probe *volatile p = probes_start; p < probes_end; p++) {
        print("PROBE ");
        print(p->name);  // before it runs, so that a hang has a name
        reset_state();
        ulong r;
        in_probe = 1;
        if (__builtin_setjmp(abandon))
            r = last.epc ? last.epc : OK;  // a trap outside TRY and run: the step is the address of the instruction, 0 would say "works"
        else
            r = p->fn();
        in_probe = 0;
        csrw(0x300, MSTATUS_RESET);
        print(r ? " fails at step " : " works");
        if (r) {
            print_hex(r);
            print(", last cause ");
            print_hex(last.cause);
        }
        print("\n");
    }
    print("DONE\n");
    finish();
}
