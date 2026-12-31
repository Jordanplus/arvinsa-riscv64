// Hypervisor, state enable, AIA, indirect CSRs, counter delegation, control transfer records, triggers.
// Manual: riscv-isa-manual src/priv/*.adoc and src/debug-trace/Sdtrig.adoc; AIA: riscv-aia src/*.adoc;
// trigger registers: riscv-debug-spec xml/hwbp_registers.xml. Sdext has no probe, see exceptions.toml.
// The step number of a failure is the line in this file (printed in hexadecimal).
#include "probe.h"

#define EXPECT(cond) do { if (!(cond)) return __LINE__; } while (0)
// Run a function that itself returns a step.
#define EXPECT_STEPS(mode, fn, arg) do { EXPECT(run(mode, fn, arg) == OK); if (last.a0) return last.a0; } while (0)
#define BIT(n) (1ul << (n))
#define MAGIC 0x1122334455667788ul
#define WORD(a) (((volatile ulong *)(a))[0])

void *memset(void *d, int c, ulong n);
extern u8 run_exit[], s_trap_exit[];

enum {
    SSTATUS = 0x100, SIE = 0x104, STVEC = 0x105, SENVCFG = 0x10a, SSTATEEN0 = 0x10c, SCOUNTINHIBIT = 0x120, SSCRATCH = 0x140,
    SEPC = 0x141, SCAUSE = 0x142, SIP = 0x144, SCTRCTL = 0x14e, SCTRSTATUS = 0x14f, SISELECT = 0x150, SIREG = 0x151,
    SIREG2 = 0x152, SIREG3 = 0x153, SIREG4 = 0x155, SIREG5 = 0x156, SIREG6 = 0x157, STOPEI = 0x15c, SCTRDEPTH = 0x15f, SATP = 0x180,
    VSSTATUS = 0x200, VSIE = 0x204, VSTVEC = 0x205, VSSCRATCH = 0x240, VSCAUSE = 0x242, VSIP = 0x244, VSCTRCTL = 0x24e,
    VSISELECT = 0x250, VSIREG = 0x251, VSIREG2 = 0x252, VSTOPEI = 0x25c, VSATP = 0x280,
    MSTATUS = 0x300, MISA = 0x301, MEDELEG = 0x302, MIDELEG = 0x303, MIE = 0x304, MCOUNTEREN = 0x306, MVIEN = 0x308, MVIP = 0x309,
    MENVCFG = 0x30a, MSTATEEN0 = 0x30c, MCOUNTINHIBIT = 0x320, MHPMEVENT3 = 0x323, MSCRATCH = 0x340, MIP = 0x344, MTVAL2 = 0x34b,
    MCTRCTL = 0x34e, MISELECT = 0x350, MIREG = 0x351, MTOPEI = 0x35c, PMPCFG0 = 0x3a0, PMPADDR0 = 0x3b0,
    HSTATUS = 0x600, HEDELEG = 0x602, HIDELEG = 0x603, HIE = 0x604, HTIMEDELTA = 0x605, HCOUNTEREN = 0x606, HVIEN = 0x608,
    HENVCFG = 0x60a, HVICTL = 0x609, HSTATEEN0 = 0x60c, HTVAL = 0x643, HIP = 0x644, HVIP = 0x645, HTINST = 0x64a, HGATP = 0x680, FCSR = 0x003, VXRM = 0x00a, VLENB = 0xc22, VSTIMECMP = 0x24d,
    TSELECT = 0x7a0, TDATA1 = 0x7a1, TDATA2 = 0x7a2, TDATA3 = 0x7a3, TINFO = 0x7a4, MCYCLE = 0xb00, MHPMCOUNTER3 = 0xb03,
    TIME = 0xc01, HPMCOUNTER3 = 0xc03, SCOUNTOVF = 0xda0, STOPI = 0xdb0, HGEIP = 0xe12, VSTOPI = 0xeb0, MTOPI = 0xfb0,
};
#define HSTATUS_GVA BIT(6)
#define HSTATUS_SPV BIT(7)
#define HSTATUS_SPVP BIT(8)
#define HSTATUS_HU BIT(9)
#define HSTATUS_VTVM BIT(20)
#define HSTATUS_VTSR BIT(22)
#define SSTATUS_SIE BIT(1)
#define SSTATUS_SPP BIT(8)
#define CDE BIT(60)

#define try_csrs(csr_, bits_) TRY("csrs %[n], %[v]", OUT(), IN([n] "i"(csr_), [v] "r"((ulong)(bits_))))

static int have_h(void)
{
    ulong v;
    return try_csrr(HSTATUS, v) == OK;
}

// Allow the lower modes everything that a state-enable bit controls. No effect without Smstateen.
static void open_stateen(void)
{
    try_csrw(MSTATEEN0, ~0ul); try_csrw(MSTATEEN0 + 1, ~0ul); try_csrw(MSTATEEN0 + 2, ~0ul); try_csrw(MSTATEEN0 + 3, ~0ul);
    try_csrw(HSTATEEN0, ~0ul); try_csrw(HSTATEEN0 + 1, ~0ul); try_csrw(HSTATEEN0 + 2, ~0ul); try_csrw(HSTATEEN0 + 3, ~0ul);
}

// Small functions for run(). READ traps when the CSR may not be read.
#define READ(name, n) static ulong name(ulong a) { (void)a; return csrr(n); }
READ(read_sscratch, SSCRATCH)
READ(read_sip, SIP)
READ(read_sie, SIE)
READ(read_time, TIME)
READ(read_hpmcounter3, HPMCOUNTER3)
READ(read_sstateen0, SSTATEEN0)
READ(read_senvcfg, SENVCFG)
READ(read_siselect, SISELECT)
READ(read_vsiselect, VSISELECT)
READ(read_sireg, SIREG)
READ(read_sireg2, SIREG2)
READ(read_sireg3, SIREG3)
READ(read_sireg4, SIREG4)
READ(read_sireg5, SIREG5)
READ(read_sireg6, SIREG6)
READ(read_vsireg2, VSIREG2)
READ(read_miselect, MISELECT)
READ(read_stopei, STOPEI)
READ(read_stopi, STOPI)
READ(read_scountinhibit, SCOUNTINHIBIT)
READ(read_scountovf, SCOUNTOVF)
READ(read_sctrctl, SCTRCTL)
READ(read_sctrdepth, SCTRDEPTH)
READ(read_mstatus, MSTATUS)  // illegal below M-mode, also in VS-mode

static ulong jump(ulong a)
{
    return ((ulong (*)(void))a)();
}

static ulong wait_for_interrupt_trap(ulong set)  // enables interrupts in S-mode or VS-mode
{
    csrs(SSTATUS, set);
    for (volatile int i = 0; i < 1000; i++) {}
    return 0;
}

// ---- two-stage translation ----
// G-stage tables. The root is 16 KiB: guest physical addresses have two more bits. The RAM is mapped to itself, and GPA(levels)
// is an address that needs the last of these bits; g_leaf maps the 2 MiB from there.
static __attribute__((aligned(4 * PAGE))) ulong g_root[4 * 512];
static __attribute__((aligned(PAGE))) ulong g3[512], g2[512], g_mid[512], g_leaf[512];
#define GPA(levels) (1024ul << (12 + 9 * ((levels) - 1)))

static void fence_all(void)
{
    fence_vma();
    if (have_h())
        asm volatile(ARCH("h", "hfence.gvma\n hfence.vvma"));
}

static ulong map_guest(int levels)  // the hgatp value for Sv39x4 (3), Sv48x4 (4), Sv57x4 (5)
{
    memset(g_root, 0, sizeof g_root);
    memset(g_leaf, 0, PAGE);
    ulong ram = PTE(0x80000000ul, RWX_AD | PU);  // every access of the G-stage counts as user mode
    g_mid[0] = PTE(g_leaf, PV);
    g2[0] = PTE(g_mid, PV);
    g2[2] = ram;
    g3[0] = PTE(g2, PV);
    g_root[1024] = PTE(levels == 3 ? g_mid : levels == 4 ? g2 : g3, PV);
    if (levels == 3)
        g_root[2] = ram;
    else
        g_root[0] = g_root[1024];
    return (ulong)(levels + 5) << 60 | (ulong)g_root >> 12;
}

// ---- H ----
// VS-mode: sscratch is vsscratch; hypervisor and VS CSRs cause a virtual-instruction exception, M-mode CSRs an illegal one.
static ulong vs_csrs(ulong a)
{
    ulong v;
    EXPECT(csrr(SSCRATCH) == a);
    csrw(SSCRATCH, a + 1);
    EXPECT(try_csrr(HSTATUS, v) == VIRTUAL_INSN && (last.tval == *(u32 *)last.epc || last.tval == 0));
    EXPECT(try_csrr(VSSCRATCH, v) == VIRTUAL_INSN);
    EXPECT(TRY(ARCH("h", "hfence.vvma"), OUT(), IN()) == VIRTUAL_INSN);
    EXPECT(try_csrr(MSCRATCH, v) == ILLEGAL);
    return 0;
}

static ulong vs_vtvm_vtsr(ulong expected)
{
    EXPECT(try_csrw(SATP, 0) == expected && TRY("sfence.vma", OUT(), IN()) == expected);
    if (expected != OK)
        EXPECT(TRY("sret", OUT(), IN()) == expected);
    return 0;
}

static ulong vu_insns(ulong a)
{
    EXPECT(TRY("sret", OUT(), IN()) == VIRTUAL_INSN && TRY("sfence.vma", OUT(), IN()) == VIRTUAL_INSN);
    return a;
}

static ulong hs_sret_to_vs(ulong a)
{
    csrs(HSTATUS, HSTATUS_SPV);
    csrs(SSTATUS, SSTATUS_SPP);
    csrw(SEPC, a);
    asm volatile("sret");
    return 0;
}

// Modes, CSR substitution, virtual-instruction exceptions, delegation to HS and VS. hypervisor.adoc norm:H_vscsrs_sub,
// norm:H_virtinst_vu_vs_nonhigh_allowedhs_tvm0, norm:hstatus_vtsr_op, norm:hstatus_vtvm_op, norm:hedeleg_op, norm:hstatus_spv_op,
// norm:H_virtinst_vu_sret_sfence, norm:H_virtinst_vu_vs_hinst, norm:hedeleg_bits_acc_tbl, norm:hideleg_acc.
PROBE(H)
{
    EXPECT(have_h());
    // what can be delegated to VS-mode. Bits 18 and 19: H:hedeleg.
    csrw(HEDELEG, ~0ul);
    csrw(HIDELEG, ~0ul);
    EXPECT((csrr(HEDELEG) & 0xf1bffe) == 0xb1fe && (csrr(HIDELEG) & 0x1666) == 0x444 && (csrr(MIDELEG) & 0x444) == 0x444);
    csrw(HEDELEG, 0);
    csrw(HIDELEG, 0);

    csrw(SSCRATCH, 7);
    csrw(VSSCRATCH, MAGIC);
    EXPECT_STEPS(VS, vs_csrs, MAGIC);
    EXPECT((last.status >> 39 & 1) && (last.status >> 11 & 3) == S);
    EXPECT(csrr(VSSCRATCH) == MAGIC + 1 && csrr(SSCRATCH) == 7);
    EXPECT(run(VU, read_sscratch, 0) == VIRTUAL_INSN);
    EXPECT_STEPS(VU, vu_insns, 0);
    EXPECT(run(U, read_sscratch, 0) == ILLEGAL);

    EXPECT_STEPS(VS, vs_vtvm_vtsr, OK);
    csrs(HSTATUS, HSTATUS_VTVM | HSTATUS_VTSR);
    EXPECT_STEPS(VS, vs_vtvm_vtsr, VIRTUAL_INSN);
    csrw(HSTATUS, 0);

    // the same illegal instruction goes to HS-mode, then to VS-mode
    csrw(MEDELEG, BIT(ILLEGAL));
    csrw(STVEC, s_trap);
    csrw(VSTVEC, s_trap);
    EXPECT(run(VS, read_mstatus, 0) == S_TRAP && strap.cause == ILLEGAL);
    EXPECT(!(last.status >> 39 & 1));  // the ecall in s_trap came from HS-mode
    EXPECT((csrr(HSTATUS) & (HSTATUS_SPV | HSTATUS_SPVP)) == (HSTATUS_SPV | HSTATUS_SPVP));
    csrw(HEDELEG, BIT(ILLEGAL));
    csrw(SCAUSE, 0);
    csrw(HSTATUS, 0);
    EXPECT(run(VS, read_mstatus, 0) == S_TRAP && strap.cause == ILLEGAL);
    EXPECT(last.status >> 39 & 1);
    EXPECT(csrr(VSCAUSE) == ILLEGAL && csrr(SCAUSE) == 0 && !(csrr(HSTATUS) & (HSTATUS_SPV | HSTATUS_SPVP)));

    // sret with hstatus.SPV = 1 enters VS-mode and clears SPV
    EXPECT(run(S, hs_sret_to_vs, run_exit) == OK && (last.status >> 39 & 1) && !(csrr(HSTATUS) & HSTATUS_SPV));

    // htimedelta, when the hart has time (Zicntr)
    ulong t;
    if (try_csrr(TIME, t) == OK) {
        csrw(MCOUNTEREN, 2);
        csrw(HCOUNTEREN, 2);
        csrw(HTIMEDELTA, BIT(50));
        EXPECT(run(VS, read_time, 0) == OK && last.a0 >> 50 == 1 && t >> 50 == 0);
    }
    return 0;
}

// Software-check and hardware-error exceptions can be delegated to VS-mode. norm:hedeleg_bits_acc_tbl
PROBE_PART(H, hedeleg)
{
    ulong want = BIT(18) | BIT(19);
    EXPECT(try_csrw(HEDELEG, ~0ul) == OK && (csrr(HEDELEG) & want) == want);
    return 0;
}

static ulong pend_ssip_read_hvip(ulong a)
{
    csrs(SIP, BIT(1));
    a = csrr(HVIP);
    csrc(SIP, BIT(1));
    return a;
}

// Interrupts of the host do not show in hvip: "Bits of hvip that are not writable are read-only zeros." norm:hvip_sz_op
PROBE_PART(H, hvip)
{
    EXPECT(have_h());
    csrw(MIDELEG, BIT(1));  // HS-mode alone can do it
    EXPECT(run(S, pend_ssip_read_hvip, 0) == OK && last.a0 == 0);
    return 0;
}

// sip and sie in VS-mode are vsip and vsie, whatever mideleg says about the interrupts of the host. hypervisor.adoc "Virtual Supervisor
// Interrupt (vsip and vsie) Registers"
PROBE_PART(H, guest_sip)
{
    EXPECT(have_h());
    csrw(HIDELEG, 0x444);
    csrw(HVIP, 0x444);
    EXPECT(csrr(VSIP) == 0x222);
    EXPECT(run(VS, read_sip, 0) == OK && last.a0 == 0x222);
    csrw(VSIE, 0x222);
    EXPECT(run(VS, read_sie, 0) == OK && last.a0 == 0x222);
    return 0;
}

static ulong write_sie(ulong a) { csrw(SIE, a); return csrr(SIE); }
static ulong write_sip(ulong a) { csrw(SIP, a); return csrr(SIP); }
static ulong flip_sie(ulong a) { csrw(SIE, a); csrc(SIE, 0x444); csrs(SIE, a ? 0 : 0x444); return csrr(SIE); }
static ulong flip_sip(ulong a) { csrw(SIP, a); csrc(SIP, 0x444); csrs(SIP, a ? 0 : 0x444); return csrr(SIP); }

// Bits 2, 6 and 10 of vsie and vsip are reserved; they are not the enables and pending bits that hie and hip have there.
// hypervisor.adoc, figures of vsip and vsie; csrs.adoc norm:Zicsr_wpri_roz
PROBE_PART(H, guest_sie)
{
    EXPECT(have_h());
    csrw(HIDELEG, 0x444);
    EXPECT(run(VS, write_sie, 0x444) == OK && last.a0 == 0 && !(csrr(HIE) & 0x444));
    EXPECT(run(VS, write_sip, 0x444) == OK && last.a0 == 0 && csrr(HVIP) == 0);
    csrw(VSIE, 0x222);
    EXPECT(run(VS, write_sie, 0x222) == OK && last.a0 == 0x222);
    EXPECT(run(VS, flip_sie, 0x222) == OK && last.a0 == 0x222 && run(VS, flip_sie, 0) == OK && last.a0 == 0);
    EXPECT(run(VS, flip_sip, 2) == OK && last.a0 == 2 && run(VS, flip_sip, 0) == OK && last.a0 == 0);
    return 0;
}

// hideleg has no bit that mideleg does not have. norm:mideleg_hroz
PROBE_PART(H, hideleg)
{
    EXPECT(have_h());
    csrw(HIDELEG, ~0ul);
    ulong mvien = 0;
    try_csrr(MVIEN, mvien);  // Smaia adds these, and some of them may be read-only one
    EXPECT(csrr(HIDELEG) & 0x444 && !(csrr(HIDELEG) & ~(csrr(MIDELEG) | mvien)));
    return 0;
}

// Sv39 on Sv39x4, from VS-mode and from M-mode with mstatus.MPRV = MPV = 1. hypervisor.adoc norm:H_vm_twostage,
// norm:hgatp_mode_sv39x4, norm:H_vm_gpapriv, norm:H_guest_page_fault_xtval, norm:mstatus_mprv_hypervisor.
PROBE_PART(H, two_stage)
{
    EXPECT(have_h());
    csrw(HGATP, map_guest(3));
    csrw(VSATP, map_basic());
    leaf[0] = PTE(GPA(3), RW_AD);
    leaf[1] = PTE(GPA(3) + PAGE, RW_AD);
    g_leaf[0] = PTE(page, RWX_AD | PU);
    g_leaf[1] = PTE(page2, PV | PR | PA | PU);
    WORD(page) = MAGIC;
    WORD(page + 8) = 0;
    WORD(page2) = MAGIC + 1;
    fence_all();
    EXPECT(run(VS, peek, TEST_VA) == OK && last.a0 == MAGIC);
    EXPECT(run(VS, poke, TEST_VA + 8) == OK && WORD(page + 8) == 0x55);
    EXPECT(run(VS, peek, TEST_VA + PAGE) == OK && last.a0 == MAGIC + 1);
    ulong v;
    csrw(MSTATUS, 0);
    EXPECT(TRY("csrs mstatus, %[m]\n ld %[v], (%[a])\n csrc mstatus, %[m]", OUT([v] "=&r"(v)),
               IN([m] "r"(BIT(39) | BIT(17) | S << 11), [a] "r"(TEST_VA))) == OK && v == MAGIC);
    // allowed by the VS-stage, not by the G-stage
    EXPECT(run(VS, poke, TEST_VA + PAGE + 8) == GUEST_STORE && last.tval == TEST_VA + PAGE + 8);
    EXPECT(last.status >> 38 & 1);  // GVA
    EXPECT(csrr(MTVAL2) == 0 || csrr(MTVAL2) == (GPA(3) + PAGE + 8) >> 2);
    // not mapped by the VS-stage
    EXPECT(run(VS, peek, TEST_VA + 2 * PAGE) == LOAD_PAGE && csrr(MTVAL2) == 0);
    // the G-stage needs U = 1
    g_leaf[0] = PTE(page, RWX_AD);
    fence_all();
    EXPECT(run(VS, peek, TEST_VA) == GUEST_LOAD && last.tval == TEST_VA);
    return 0;
}

#define HLV(insn, var, a) TRY(ARCH("h", insn " %[v], (%[p])"), OUT([v] "=&r"(var)), IN([p] "r"(a)))
static ulong hs_hlv(ulong va)
{
    ulong v;
    csrs(HSTATUS, HSTATUS_SPVP);  // as in VS-mode
    EXPECT(HLV("hlv.d", v, va) == OK && v == MAGIC);
    EXPECT(HLV("hlv.bu", v, va) == OK && v == 0x88);
    EXPECT(HLV("hlv.b", v, va) == OK && v == -0x78ul);
    EXPECT(TRY(ARCH("h", "hsv.d %[v], (%[p])"), OUT(), IN([v] "r"(MAGIC + 5), [p] "r"(va + 8))) == OK);
    EXPECT(HLV("hlv.wu", v, va + PAGE) == LOAD_PAGE);  // execute-only for the VS-stage
    EXPECT(HLV("hlvx.wu", v, va + PAGE) == OK && v == (u32)(MAGIC + 1));
    csrc(HSTATUS, HSTATUS_SPVP);  // as in VU-mode
    EXPECT(HLV("hlv.d", v, va) == LOAD_PAGE && (last.tval == va || last.tval == 0));
    return 0;
}

static ulong hlv_d(ulong va)
{
    ulong v;
    asm volatile(ARCH("h", "hlv.d %0, (%1)") : "=r"(v) : "r"(va));
    return v;
}

// HLV, HLVX, HSV. hypervisor.adoc norm:hlsv_mode, norm:hlsv_priv, norm:hlsv_op, norm:hlsv_virtinst, norm:hlsv_illegalinst.
PROBE_PART(H, hlv)
{
    EXPECT(have_h());
    csrw(HGATP, map_guest(3));
    csrw(VSATP, map_basic());
    leaf[0] = PTE(GPA(3), RW_AD);
    leaf[1] = PTE(GPA(3) + PAGE, PV | PX | PA);
    leaf[2] = PTE(GPA(3), RW_AD | PU);
    g_leaf[0] = PTE(page, RWX_AD | PU);
    g_leaf[1] = PTE(page2, RWX_AD | PU);
    WORD(page) = MAGIC;
    WORD(page2) = MAGIC + 1;
    fence_all();
    EXPECT_STEPS(S, hs_hlv, TEST_VA);
    EXPECT(WORD(page + 8) == MAGIC + 5);
    EXPECT(run(U, hlv_d, TEST_VA + 2 * PAGE) == ILLEGAL);
    csrs(HSTATUS, HSTATUS_HU);
    EXPECT(run(U, hlv_d, TEST_VA + 2 * PAGE) == OK && last.a0 == MAGIC);
    EXPECT(run(VS, hlv_d, TEST_VA) == VIRTUAL_INSN);
    return 0;
}

// hvip injects a software interrupt: taken in VS-mode as cause 1 when delegated, else in HS-mode as cause 2.
// hypervisor.adoc norm:hvip_sz_op, norm:hideleg_op, norm:hideleg_trans, norm:hip_vssip_vssie_op.
PROBE_PART(H, interrupts)
{
    EXPECT(have_h());
    csrw(STVEC, s_trap);
    csrw(VSTVEC, s_trap);
    csrw(HIDELEG, BIT(2));
    csrw(VSIE, BIT(1));
    EXPECT(run(VS, wait_for_interrupt_trap, SSTATUS_SIE) == OK);  // nothing pending
    csrw(VSSTATUS, 0);
    csrw(HVIP, BIT(2));
    EXPECT(run(VS, wait_for_interrupt_trap, 0) == OK);  // pending, vsstatus.SIE = 0
    EXPECT(run(VS, wait_for_interrupt_trap, SSTATUS_SIE) == S_TRAP && strap.cause == (INTERRUPT | 1));
    EXPECT(last.status >> 39 & 1);
    csrw(HIDELEG, 0);
    csrw(HIE, BIT(2));
    EXPECT(run(VS, wait_for_interrupt_trap, 0) == S_TRAP && strap.cause == (INTERRUPT | 2));
    EXPECT(!(last.status >> 39 & 1));
    csrw(HIE, 0);
    csrw(HVIP, 0);
    return 0;
}

// Which of several pending interrupts is taken first. The bits are for mip in S-mode, for hvip in HS- and VS-mode.
static ulong first_interrupt(int mode, ulong pending)
{
    csrw(MIP, pending & 0x222);
    if (pending & 0x444)
        csrw(HVIP, pending & 0x444);
    ulong r = run(mode, wait_for_interrupt_trap, SSTATUS_SIE) == S_TRAP ? strap.cause & ~INTERRUPT : 0;
    csrw(MIP, 0);
    if (pending & 0x444)
        csrw(HVIP, 0);
    return r;
}

// SEI, SSI, STI. supervisor.adoc norm:sip_sie_priority_bit_order
PROBE_PART(S, priority)
{
    EXPECT(try_csrw(STVEC, s_trap) == OK && try_csrw(MIDELEG, 0x222) == OK);
    csrw(SIE, 0x222);
    EXPECT(first_interrupt(S, 0x222) == 9);
    EXPECT(first_interrupt(S, 0x220) == 9);
    EXPECT(first_interrupt(S, 0x022) == 1);
    EXPECT(first_interrupt(S, 0x020) == 5);
    return 0;
}

// For HS-mode VSEI, VSSI, VSTI; for VS-mode SEI, SSI, STI. norm:hsint_priority
PROBE_PART(H, priority)
{
    EXPECT(have_h());
    csrw(STVEC, s_trap);
    csrw(VSTVEC, s_trap);
    csrw(HIE, 0x444);
    EXPECT(first_interrupt(VS, 0x444) == 10);
    EXPECT(first_interrupt(VS, 0x440) == 10);
    EXPECT(first_interrupt(VS, 0x044) == 2);
    csrw(HIDELEG, 0x444);
    csrw(VSIE, 0x222);
    EXPECT(first_interrupt(VS, 0x444) == 9);
    csrw(VSSTATUS, 0);
    EXPECT(first_interrupt(VS, 0x440) == 9);
    csrw(VSSTATUS, 0);
    EXPECT(first_interrupt(VS, 0x044) == 1);
    return 0;
}

static ulong write_fcsr(ulong a) { csrw(FCSR, a); return 0; }
static ulong write_vxrm(ulong a) { csrw(VXRM, a); return 0; }

// The field at this bit goes from Initial to Dirty in vsstatus and in the HS-level sstatus.
static int makes_dirty(ulong (*fn)(ulong), int bit)
{
    csrw(VSSTATUS, 1ul << bit);
    csrw(MSTATUS, 1ul << bit);
    return run(VS, fn, 1) == OK && (csrr(VSSTATUS) >> bit & 3) == 3 && (last.status >> bit & 3) == 3 && last.status >> 63;
}

// A guest that changes only fcsr or vxrm: the hypervisor has to see it, or it loses the state. norm:vsstatus_fs_op,
// norm:vsstatus_vs_op
PROBE_PART(H, guest_dirty)
{
    ulong v;
    EXPECT(have_h());
    EXPECT(try_csrr(FCSR, v) != OK || makes_dirty(write_fcsr, 13));
    csrw(MSTATUS, BIT(9));
    EXPECT(try_csrr(VLENB, v) != OK || makes_dirty(write_vxrm, 9));
    return 0;
}

// A trap into VS-mode writes vsstatus, vsepc, vscause and vstval, nothing of HS-mode. norm:H_trap_vs_csrwrites
PROBE_PART(H, trap_to_vs)
{
    EXPECT(have_h());
    csrw(MEDELEG, BIT(LOAD_PAGE));
    csrw(HEDELEG, BIT(LOAD_PAGE));
    csrw(VSTVEC, s_trap);
    csrw(VSATP, map_basic());
    fence_all();
    csrw(HSTATUS, HSTATUS_GVA | HSTATUS_SPVP);
    csrw(HTVAL, 0x1234);
    ulong htval = csrr(HTVAL);
    EXPECT(run(VS, peek, TEST_VA) == S_TRAP && strap.cause == LOAD_PAGE && last.status >> 39 & 1);
    EXPECT((csrr(HSTATUS) & (HSTATUS_GVA | HSTATUS_SPV | HSTATUS_SPVP)) == (HSTATUS_GVA | HSTATUS_SPVP));
    EXPECT(csrr(HTVAL) == htval);
    return 0;
}

// htinst is a read/write register, WARL; it holds at least the value that a trap puts there (Shtvala: 0x3000).
// norm:htinst_sz_acc_op
PROBE_PART(H, htinst)
{
    EXPECT(try_csrw(HTINST, 0x3000) == OK && csrr(HTINST) == 0x3000);
    csrw(HTINST, 0);
    EXPECT(csrr(HTINST) == 0);
    return 0;
}

// The pseudoinstruction for a page table entry that cannot be read is a load, also when the guest wanted to store: without
// hardware A/D updates nothing is written. norm:H_trap_xtinst_guestpage_rw
PROBE_PART(H, htinst_store)
{
    EXPECT(have_h());
    csrw(MEDELEG, BIT(GUEST_STORE));
    csrw(STVEC, s_trap);
    csrw(HGATP, map_guest(3));
    csrw(VSATP, map_basic());
    root[TEST_VA >> 30] = PTE(GPA(3) + 5 * PAGE, PV);  // not mapped by the G-stage
    fence_all();
    EXPECT(run(VS, poke, TEST_VA) == S_TRAP && strap.cause == GUEST_STORE);
    EXPECT(csrr(HTINST) == 0x3000);
    return 0;
}

// With hardware A/D updates the access that the G-stage refuses can be a store, also when the guest only wanted to load.
// norm:H_trap_xtinst_guestpage_rw
PROBE_PART(Svadu, htinst)
{
    if (!have_h())
        return 0;
    csrw(MEDELEG, BIT(GUEST_LOAD) | BIT(GUEST_STORE));
    csrw(STVEC, s_trap);
    csrs(MENVCFG, BIT(61));  // ADUE
    csrs(HENVCFG, BIT(61));
    csrw(HGATP, map_guest(3));
    csrw(VSATP, map_basic());
    g_leaf[6] = PTE(leaf, PV | PR | PA | PD | PU);  // the last table of the guest, read-only
    ((ulong *)page2)[(TEST_VA >> 21) & 511] = PTE(GPA(3) + 6 * PAGE, PV);
    root[TEST_VA >> 30] = PTE(page2, PV);
    leaf[0] = PTE(page, PV | PR | PW);
    fence_all();
    EXPECT(run(VS, peek, TEST_VA) == S_TRAP && strap.cause == GUEST_LOAD);
    EXPECT(csrr(HTINST) == 0x3020);
    EXPECT(run(VS, poke, TEST_VA) == S_TRAP && strap.cause == GUEST_STORE);
    EXPECT(csrr(HTINST) == 0x3020);
    leaf[0] = PTE(page, RW_AD);  // nothing to update
    fence_all();
    return run(VS, poke, TEST_VA) == OK ? 0 : 1;
}

// HLVX needs execute permission but faults like a load. norm:hlsv_u_op and the NOTE behind it
PROBE_PART(H, hlvx)
{
    ulong v;
    EXPECT(have_h());
    csrs(HSTATUS, HSTATUS_SPVP);
    csrw(VSATP, map_basic());
    leaf[0] = PTE(page, RW_AD);
    leaf[1] = PTE(page, PV | PX | PA);
    WORD(page) = MAGIC;
    fence_all();
    EXPECT(HLV("hlvx.wu", v, TEST_VA + PAGE) == OK && v == (u32)MAGIC);
    EXPECT(HLV("hlvx.wu", v, TEST_VA) == LOAD_PAGE);
    csrw(VSATP, 0);
    csrw(HGATP, map_guest(3));
    fence_all();
    EXPECT(HLV("hlvx.wu", v, GPA(3)) == GUEST_LOAD);
    return 0;
}

// vsstatus.SUM applies to HLVX as to HLV. norm:hlsv_u_op
PROBE_PART(H, hlvx_sum)
{
    ulong v;
    EXPECT(have_h());
    csrs(HSTATUS, HSTATUS_SPVP);
    csrw(VSATP, map_basic());
    leaf[0] = PTE(page, RWX_AD | PU);
    fence_all();
    EXPECT(HLV("hlvx.wu", v, TEST_VA) == LOAD_PAGE);
    csrs(VSSTATUS, BIT(18));
    fence_all();
    EXPECT(HLV("hlvx.wu", v, TEST_VA) == OK);
    return 0;
}

// PMP entry 0 gives the 64 KiB at p these permissions, entry 1 everything to all other memory
static void protect(u8 *p, ulong permissions)
{
    csrw(PMPADDR0, (ulong)p >> 2 | 0x1fff);
    csrw(PMPADDR0 + 1, ~0ul);
    csrw(PMPCFG0, 0x1f18 | permissions);
    fence_all();
}

// HLVX needs permission to execute and to read from PMP. norm:hlsv_u_op and the NOTE behind it
PROBE_PART(H, hlvx_pmp)
{
    ulong v;
    EXPECT(have_h());
    csrs(HSTATUS, HSTATUS_SPVP);
    protect(page, PX >> 1);
    EXPECT(HLV("hlvx.wu", v, page) == LOAD_FAULT);
    protect(page, (PR | PW) >> 1);
    EXPECT(HLV("hlvx.wu", v, page) == LOAD_FAULT);
    protect(page, (PR | PX) >> 1);
    EXPECT(HLV("hlvx.wu", v, page) == OK);
    return 0;
}

// PMP forbids the G-stage table that is needed to read a page table of the guest: an access fault, not a guest-page fault.
// supervisor.adoc "Virtual Address Translation Process", step 2; norm:mtval2_trapval
PROBE_PART(H, gstage_pmp)
{
    EXPECT(have_h());
    csrw(HGATP, map_guest(3));
    csrw(VSATP, map_basic());
    g_mid[1] = PTE(page2, PV);
    root[TEST_VA >> 30] = PTE(GPA(3) + BIT(21), PV);
    protect(page2, 0);
    EXPECT(run(VS, peek, TEST_VA) == LOAD_FAULT && csrr(MTVAL2) == 0);
    EXPECT(run(VS, poke, TEST_VA) == STORE_FAULT && csrr(MTVAL2) == 0);
    g_mid[1] = PTE(NO_MEMORY, PV);  // the same when there is nothing at that address
    fence_all();
    EXPECT(run(VS, peek, TEST_VA) == LOAD_FAULT && csrr(MTVAL2) == 0);
    return 0;
}

// The same for the update of the A and D bits of the guest: here PMP forbids to set D in the G-stage table.
PROBE_PART(Svadu, gstage_pmp)
{
    if (!have_h())
        return 0;
    csrs(MENVCFG, BIT(61));  // ADUE
    csrs(HENVCFG, BIT(61));
    csrw(HGATP, map_guest(3));
    csrw(VSATP, map_basic());
    ((ulong *)page2)[0] = PTE(leaf, PV | PR | PW | PA | PU);  // the last table of the guest, not dirty
    g_mid[1] = PTE(page2, PV);
    WORD(page2 + PAGE) = PTE(GPA(3) + BIT(21), PV);  // the middle table of the guest
    root[TEST_VA >> 30] = PTE(page2 + PAGE, PV);
    leaf[0] = PTE(page, PV | PR | PW);
    protect(page2, PR >> 1);
    EXPECT(run(VS, poke, TEST_VA) == STORE_FAULT && csrr(MTVAL2) == 0);
    protect(page2, (PR | PW) >> 1);
    EXPECT(run(VS, poke, TEST_VA) == OK);
    return 0;
}

// MXR of HS-mode is for explicit loads, not for reading the page tables of the guest. norm:sstatus_mxr_vm
PROBE_PART(H, mxr_implicit)
{
    EXPECT(have_h());
    csrw(HGATP, map_guest(3));
    csrw(VSATP, map_basic());
    g_leaf[6] = PTE(leaf, PV | PX | PA | PU);  // the last table of the guest, execute-only
    g_leaf[7] = PTE(page, PV | PX | PA | PU);
    WORD(page2) = PTE(GPA(3) + 6 * PAGE, PV);
    root[TEST_VA >> 30] = PTE(page2, PV);
    leaf[0] = PTE(page, RW_AD);
    csrs(SSTATUS, BIT(19));
    fence_all();
    EXPECT(run(VS, peek, TEST_VA) == GUEST_LOAD);
    EXPECT(csrr(MTVAL2) == 0 || csrr(MTVAL2) == (GPA(3) + 6 * PAGE) >> 2);
    csrw(VSATP, 0);
    fence_all();
    EXPECT(run(VS, peek, GPA(3) + 7 * PAGE) == OK);
    return 0;
}

// PMP is about the bytes of an access, not about those behind its first page in physical memory. machine.adoc
// norm:pmp_entry_priority
PROBE_PART(Zicclsm, page_pmp)
{
    csrw(SATP, map_basic());
    leaf[0] = PTE(page, RW_AD);
    leaf[1] = PTE(page2, RW_AD);
    WORD(page + PAGE - 8) = 0x1122334400000000;
    WORD(page2) = 0x55667788;
    csrw(PMPADDR0, (ulong)(page + PAGE) >> 2 | 0x1ff);  // 4 KiB
    csrw(PMPADDR0 + 1, ~0ul);
    csrw(PMPCFG0, 0x1f18);
    fence_vma();
    EXPECT(run(S, peek, TEST_VA + PAGE - 4) == OK && last.a0 == 0x5566778811223344);
    fence_vma();
    EXPECT(run(S, poke, TEST_VA + PAGE - 4) == OK);
    return 0;
}

static ulong cbo_clean(ulong a) { asm volatile(ARCH("zicbom", "cbo.clean (%0)") :: "r"(a) : "memory"); return a; }
static ulong cbo_flush(ulong a) { asm volatile(ARCH("zicbom", "cbo.flush (%0)") :: "r"(a) : "memory"); return a; }
static ulong cbo_inval(ulong a) { asm volatile(ARCH("zicbom", "cbo.inval (%0)") :: "r"(a) : "memory"); return a; }
static ulong (*const cbo[])(ulong) = {cbo_clean, cbo_flush, cbo_inval};

// A page that may be loaded from but not stored to: what refuses the load decides the exception. cmo.adoc norm:cbm_access,
// norm:cbm_unperm_fault; norm:mstatus_gva_op
PROBE_PART(Zicbom, refused)
{
    int h = have_h();
    csrs(MENVCFG, 7 << 4);  // CBCFE, CBIE
    if (h) {
        csrs(HENVCFG, 7 << 4);
        csrw(HGATP, map_guest(3));
        csrw(VSATP, map_basic());
    }
    for (int i = 0; i < 3 && h; i++) {
        leaf[0] = PTE(GPA(3) + 9 * PAGE, PV | PR | PA);  // not mapped by the G-stage
        leaf[1] = PTE(GPA(3) + 9 * PAGE, PV | PR | PW | PA);  // not dirty
        fence_all();
        EXPECT(run(VS, cbo[i], TEST_VA + 8) == GUEST_STORE && last.tval == TEST_VA + 8);
        EXPECT(csrr(MTVAL2) == 0 || csrr(MTVAL2) == (GPA(3) + 9 * PAGE + 8) >> 2);
        EXPECT(run(VS, cbo[i], TEST_VA + PAGE) == GUEST_STORE);
        leaf[0] = 0;
        fence_all();
        EXPECT(run(VS, cbo[i], TEST_VA) == STORE_PAGE);
    }
    csrw(SATP, map_basic());
    leaf[0] = PTE(page, PV | PR | PA);
    protect(page, 0);
    for (int i = 0; i < 3; i++)
        EXPECT(run(S, cbo[i], TEST_VA + 8) == STORE_FAULT && last.tval == TEST_VA + 8);
    if (h) {
        csrw(HGATP, 0);
        csrw(VSATP, 0);
        fence_all();
        for (int i = 0; i < 3; i++)
            EXPECT(run(VS, cbo[i], NO_MEMORY) == STORE_FAULT && (last.status >> 38 & 1) == (last.tval != 0));
    }
    return 0;
}

// A device takes loads, so they are permitted there too, whether it is cacheable or not. cmo.adoc norm:cbm_access
#define DEVICE 0x2000000ul  // the CLINT or its timer
PROBE_PART(Zicbom, device)
{
    ulong v;
    EXPECT(TRY("lw %[v], 0(%[x])", OUT([v] "=r"(v)), IN([x] "r"(DEVICE))) == OK);
    for (int i = 0; i < 3; i++)
        EXPECT(run(M, cbo[i], DEVICE + 8) == OK);
    return 0;
}

// ---- atomics: what forbids the store ----
static ulong amo_w(ulong a) { asm volatile(ARCH("zaamo", "amoadd.w %0, zero, (%0)") : "+r"(a)); return a; }
static ulong amo_d(ulong a) { asm volatile(ARCH("zaamo", "amoor.d %0, zero, (%0)") : "+r"(a)); return a; }
static ulong cas_w(ulong a) { asm volatile(ARCH("zacas", "amocas.w t0, zero, (%0)") : "+r"(a) :: "t0"); return a; }
static ulong cas_d(ulong a) { asm volatile(ARCH("zacas", "amocas.d t0, zero, (%0)") : "+r"(a) :: "t0"); return a; }
static ulong ss_w(ulong a) { asm volatile(ARCH("zicfiss", "ssamoswap.w %0, zero, (%0)") : "+r"(a)); return a; }
static ulong ss_d(ulong a) { asm volatile(ARCH("zicfiss", "ssamoswap.d %0, zero, (%0)") : "+r"(a)); return a; }
static ulong cas_q(ulong a) { asm volatile(ARCH("zacas", "amocas.q t1, zero, (%0)") : "+r"(a) :: "t1", "t2"); return a; }

// The page may not be stored to and what is behind it may not be accessed at all, so the page fault comes first; it is a
// store page fault, as an AMO never raises a load page fault. machine.adoc norm:mcause_exccode_priority_order; supervisor.adoc,
// the NOTE behind norm:cbm_page_fault
static int store_first(ulong (*const amo[])(ulong), int n, ulong refused, ulong allowed)
{
    csrw(SATP, map_basic());
    leaf[0] = PTE(page, refused);
    protect(page, 0);
    for (int i = 0; i < n; i++)
        EXPECT(run(S, amo[i], TEST_VA + 16) == STORE_PAGE && (last.tval == TEST_VA + 16 || last.tval == 0));
    leaf[0] = PTE(page, allowed);
    fence_vma();
    for (int i = 0; i < n; i++)
        EXPECT(run(S, amo[i], TEST_VA + 16) == STORE_FAULT);
    if (!have_h())
        return 0;
    csrw(HGATP, map_guest(3));
    csrw(VSATP, map_basic());
    leaf[0] = PTE(GPA(3) + 9 * PAGE, refused);  // not mapped by the G-stage
    fence_all();
    for (int i = 0; i < n; i++)
        EXPECT(run(VS, amo[i], TEST_VA + 16) == STORE_PAGE);
    leaf[0] = PTE(GPA(3) + 9 * PAGE, allowed);
    fence_all();
    for (int i = 0; i < n; i++)
        EXPECT(run(VS, amo[i], TEST_VA + 16) == GUEST_STORE);
    return 0;
}

PROBE_PART(Zaamo, order) { return store_first((ulong (*const[])(ulong)){amo_w, amo_d}, 2, PV | PR | PA, RW_AD); }
PROBE_PART(Zacas, order) { return store_first((ulong (*const[])(ulong)){cas_w, cas_d, cas_q}, 3, PV | PR | PA, RW_AD); }
PROBE_PART(Zicfiss, order)
{
    csrs(MENVCFG, BIT(3));  // SSE
    if (have_h())
        csrs(HENVCFG, BIT(3));
    return store_first((ulong (*const[])(ulong)){ss_w, ss_d}, 2, PV | PW | PA, PV | PW | PA | PD);  // not dirty
}

// The page changes between LR and SC. What the SC raises is about a store, also if the fence ended the reservation.
static ulong new_leaf;
static ulong lost_page(ulong a)
{
    ulong code, *pte = (ulong *)leaf;
    asm volatile(ARCH("zalrsc", "lr.d t0, (%[a])\n sd %[n], (%[p])\n sfence.vma\n sc.d %[c], t0, (%[a])")
                 : [c] "=&r"(code) : [a] "r"(a), [p] "r"(pte), [n] "r"(new_leaf) : "t0", "memory");
    return code;
}

// zalrsc.adoc norm:sc_retire_permission
PROBE_PART(Zalrsc, lost_page)
{
    csrw(SATP, map_basic());
    for (int i = 0; i < 2; i++) {
        leaf[0] = PTE(page, RW_AD);
        fence_vma();
        new_leaf = i ? PTE(NO_MEMORY, RW_AD) : 0;
        EXPECT(run(S, lost_page, TEST_VA + 16) == (i ? STORE_FAULT : STORE_PAGE) && (last.tval == TEST_VA + 16 || last.tval == 0));
    }
    return 0;
}

// They never go on for a shadow stack page, also not the second time, and that comes before A = 0. cfi.adoc, "Shadow Stack
// Memory Protection"; supervisor.adoc, "Virtual Address Translation Process"
PROBE_PART(Zicfiss, cbo)
{
    csrs(MENVCFG, 7 << 4 | BIT(3));  // CBCFE, CBIE, SSE
    csrw(SATP, map_basic());
    leaf[0] = PTE(page, PV | PW | PA | PD);
    leaf[1] = PTE(page, PV | PW | PD);
    fence_vma();
    for (int i = 0; i < 6; i++)
        EXPECT(run(S, cbo[i / 2], TEST_VA + 8) == STORE_FAULT && last.tval == TEST_VA + 8);
    EXPECT(run(S, cbo_clean, TEST_VA + PAGE) == STORE_FAULT);
    return 0;
}

// HLV follows henvcfg.PBMTE and vsstatus.MXR like a load of the guest; MXR takes effect without a fence.
// norm:henvcfg_pbmte_op, supervisor.adoc norm:sfence_vma_sum_mxr_effect
PROBE_PART(H, hlv_pbmte)
{
    ulong v;
    EXPECT(have_h());
    csrs(HSTATUS, HSTATUS_SPVP);
    csrw(VSATP, map_basic());
    leaf[0] = PTE(page, RW_AD) | BIT(61);  // non-cacheable, idempotent
    WORD(page) = MAGIC;
    try_csrs(MENVCFG, BIT(62));
    try_csrs(HENVCFG, BIT(62));
    fence_all();
    if (csrr(HENVCFG) >> 62 & 1)
        EXPECT(HLV("hlv.d", v, TEST_VA) == OK && v == MAGIC);
    csrc(HENVCFG, BIT(62));
    fence_all();
    EXPECT(HLV("hlv.d", v, TEST_VA) == LOAD_PAGE);
    return 0;
}

PROBE_PART(H, hlv_mxr)
{
    ulong v;
    EXPECT(have_h());
    csrs(HSTATUS, HSTATUS_SPVP);
    csrw(VSATP, map_basic());
    leaf[0] = PTE(page, PV | PX | PA);
    fence_all();
    EXPECT(HLV("hlv.d", v, TEST_VA) == LOAD_PAGE);
    csrs(VSSTATUS, BIT(19));
    EXPECT(HLV("hlv.d", v, TEST_VA) == OK);
    csrc(VSSTATUS, BIT(19));
    EXPECT(HLV("hlv.d", v, TEST_VA) == LOAD_PAGE);
    return 0;
}

static ulong do_ebreak(ulong a)
{
    asm volatile(".option push\n .option norvc\n ebreak\n .option pop");
    return a;
}

// GVA = 1 for a breakpoint that writes an address of the guest to stval. norm:hstatus_gva_op
PROBE_PART(H, gva_ebreak)
{
    EXPECT(have_h());
    csrw(MEDELEG, BIT(BREAKPOINT));
    csrw(STVEC, s_trap);
    EXPECT(run(VS, do_ebreak, 0) == S_TRAP && strap.cause == BREAKPOINT);
    EXPECT(!!(csrr(HSTATUS) & HSTATUS_GVA) == (strap.tval != 0));
    return 0;
}

// Fields without a meaning are read-only zero (csrs.adoc, WPRI), and SD of vsstatus follows FS and VS. norm:vsstatus_sd_xs_op
#define BITS(hi, lo) ((~0ul >> (63 - (hi) + (lo))) << (lo))
PROBE_PART(H, vsstatus)
{
    EXPECT(try_csrw(VSSTATUS, ~0ul) == OK);
    EXPECT(!(csrr(VSSTATUS) & (BIT(0) | BITS(4, 2) | BIT(7) | BITS(12, 11) | BIT(17) | BITS(22, 20) | BITS(31, 25) | BITS(62, 34))));
    csrw(VSSTATUS, 0);
    EXPECT(!(csrr(VSSTATUS) >> 63));
    if (csrr(MISA) >> ('F' - 'A') & 1) {
        csrw(VSSTATUS, 3ul << 13);
        EXPECT(csrr(VSSTATUS) >> 63);
    }
    return 0;
}

PROBE_PART(H, hstatus)
{
    EXPECT(try_csrw(HSTATUS, ~0ul) == OK);
    EXPECT(!(csrr(HSTATUS) & (BITS(4, 0) | BITS(11, 10) | BITS(19, 18) | BIT(23) | BITS(31, 25) | BITS(47, 34) | BITS(63, 50))));
    return 0;
}

// The root of a G-stage table has 16 KiB, so the lowest two bits of its page number read as zeros. norm:hgatp_ppn_op
PROBE_PART(H, hgatp)
{
    EXPECT(try_csrw(HGATP, 8ul << 60 | 0x80003) == OK && csrr(HGATP) == (8ul << 60 | 0x80000));
    return 0;
}

// A write with an unsupported MODE still writes the other fields. norm:hgatp_mode_warl
PROBE_PART(H, hgatp_mode)
{
    EXPECT(try_csrw(HGATP, 8ul << 60 | 0x80000) == OK);
    csrw(HGATP, 15ul << 60 | 0x90000);
    EXPECT(csrr(HGATP) >> 60 != 15 && (csrr(HGATP) & BITS(43, 0)) == 0x90000);
    return 0;
}

static ulong set_then_clear_vstip(ulong a)
{
    csrs(HVIP, a);
    a = csrr(HVIP);
    csrw(HVIP, 0x44);
    csrc(HVIP, 0x40);
    return a << 32 | csrr(HVIP);
}

// hvip.VSTIP and the timer interrupt of vstimecmp are independent. norm:hvip_acc, norm:hip_vstip_acc
PROBE_PART(Sstc, hvip)
{
    if (!have_h())
        return 0;
    csrs(MENVCFG, BIT(63));
    csrs(HENVCFG, BIT(63));
    csrw(VSTIMECMP, 0);
    for (int i = 0; !(csrr(HIP) & 0x40); i++)
        EXPECT(i < 100000);
    ulong c = run(S, set_then_clear_vstip, 0x40);
    csrw(VSTIMECMP, ~0ul);
    EXPECT(c == OK && last.a0 == (0x40ul << 32 | 4));
    return 0;
}

static ulong sc_w(ulong a)
{
    asm volatile(ARCH("zalrsc", "sc.w %0, zero, (%0)") : "+r"(a));
    return a;
}

// A misaligned SC without a reservation writes a guest address to stval or mtval, so GVA = 1. norm:hstatus_gva_op,
// norm:mstatus_gva_op
PROBE_PART(Zalrsc, gva)
{
    if (!have_h())
        return 0;
    ulong c = run(VS, sc_w, page + 1);
    EXPECT(c == MISALIGNED_STORE || c == STORE_FAULT);
    EXPECT((last.status >> 38 & 1) == (last.tval != 0));
    csrw(MEDELEG, BIT(MISALIGNED_STORE) | BIT(STORE_FAULT));
    csrw(STVEC, s_trap);
    EXPECT(run(VS, sc_w, page + 1) == S_TRAP);
    EXPECT(!!(csrr(HSTATUS) & HSTATUS_GVA) == (strap.tval != 0));
    csrw(MEDELEG, 0);
    EXPECT(run(VS, sc_w, NO_MEMORY) == STORE_FAULT && (last.status >> 38 & 1) == (last.tval != 0));
    return 0;
}

// ---- M-mode with H ----
// mstatus.GVA is 0 for a trap that writes no guest address. norm:mstatus_gva_op
PROBE_PART(Sm, gva)
{
    if (!have_h())
        return 0;
    csrw(HGATP, map_guest(3));
    fence_all();
    EXPECT(run(VS, peek, GPA(3)) == GUEST_LOAD && last.status >> 38 & 1);
    EXPECT(run(VS, jump, run_exit) == OK && !(last.status >> 38 & 1));
    return 0;
}

static ulong vs_sret(ulong a)
{
    csrs(SSTATUS, SSTATUS_SPP);
    csrw(SEPC, a);
    asm volatile("sret");
    return 0;
}

static ulong do_wfi(ulong a)
{
    asm volatile("wfi");
    return a;
}

// TSR is for HS-mode only; TW is for all modes, and a virtual-instruction exception needs TW = 0. norm:mstatus_modes,
// norm:H_virtinst_vu_wfi_tw0
PROBE_PART(Sm, tsr_tw)
{
    if (!have_h())
        return 0;
    csrs(MSTATUS, BIT(22));
    EXPECT(run(VS, vs_sret, run_exit) == OK);
    csrw(MSTATUS, BIT(21));
    EXPECT(run(VU, do_wfi, 0) != VIRTUAL_INSN);
    return 0;
}

// VSEIP and VSTIP are read-only in mip as in hip, and hvip.VSTIP is writable also while vstimecmp is in use.
// norm:mip_mie_alias, norm:hvip_acc
PROBE_PART(Sm, vs_pending)
{
    if (!have_h())
        return 0;
    csrs(MIP, 0x440);
    EXPECT(!(csrr(MIP) & 0x440));
    try_csrs(MENVCFG, BIT(63));
    try_csrs(HENVCFG, BIT(63));
    csrw(HVIP, 0x40);
    EXPECT(csrr(HVIP) == 0x40);
    return 0;
}

// ---- the parts of Sha ----
#define EACH_HPM(F) F(3) F(4) F(5) F(6) F(7) F(8) F(9) F(10) F(11) F(12) F(13) F(14) F(15) F(16) F(17) F(18) F(19) F(20) F(21) \
    F(22) F(23) F(24) F(25) F(26) F(27) F(28) F(29) F(30) F(31)

// Every hpmcounter that is not read-only zero has a writable bit in hcounteren, and the bit works. shcounterenw.adoc
// norm:Shcounterenw_hpmcounter_hcounteren, hypervisor.adoc norm:hcounteren_op.
PROBE(Shcounterenw)
{
    EXPECT(have_h());
    int counters = 0;
    ulong v;
    try_csrw(MHPMEVENT3, 0);  // no event: hpmcounter3 keeps its value
#define HCOUNTEREN_BIT(i) \
    try_csrw(MCYCLE + i, 0x5a5); \
    if (try_csrr(MCYCLE + i, v) == OK && v) { \
        counters++; \
        csrw(HCOUNTEREN, BIT(i)); \
        EXPECT(csrr(HCOUNTEREN) == BIT(i)); \
        csrw(HCOUNTEREN, 0); \
        EXPECT(csrr(HCOUNTEREN) == 0); \
    }
    EACH_HPM(HCOUNTEREN_BIT)
    EXPECT(counters);
    if (try_csrr(HPMCOUNTER3, v) == OK && v) {
        csrw(MCOUNTEREN, BIT(3));
        EXPECT(run(VS, read_hpmcounter3, 0) == VIRTUAL_INSN);
        csrw(HCOUNTEREN, BIT(3));
        EXPECT(run(VS, read_hpmcounter3, 0) == OK && last.a0 == v);
    }
    return 0;
}

// run() in VS-mode or VU-mode must end in a trap to VS-mode with this cause and vstval
static int vs_trap(int mode, ulong (*fn)(ulong), ulong arg, ulong cause, ulong tval)
{
    memset((void *)&strap, 0xff, sizeof strap);
    return run(mode, fn, arg) == S_TRAP && last.status >> 39 & 1 && strap.cause == cause && strap.tval == tval;
}

static ulong lr_w(ulong a)
{
    asm volatile(ARCH("zalrsc", "lr.w %0, (%0)") : "+r"(a));
    return a;
}

// The second half of this instruction is c.jr ra. A jump there returns, or is misaligned on a hart without C.
asm(".pushsection .text\n .balign 4\nhalf_ret: .word 0x80820037\n .popsection");
extern u8 half_ret[];

// vstval has the address or the instruction. shvstvala.adoc norm:Shvstvala_vstval_written, sstvala.adoc. Virtual-instruction
// exceptions never go to VS-mode (hedeleg bit 22 is read-only 0). Breakpoints from triggers: see Sdtrig:delegated.
PROBE(Shvstvala)
{
    EXPECT(have_h());
    ulong causes = 0xb0ff;  // 0 to 7, 12, 13, 15
    csrw(MEDELEG, causes);
    csrw(HEDELEG, causes);
    csrw(VSTVEC, s_trap);
    csrw(VSATP, map_basic());
    leaf[1] = PTE(page2, RWX_AD);
    leaf[2] = PTE(page, RWX_AD);
    try_csrw(PMPADDR0, (ulong)page2 >> 2 | 0x1ff);  // the first page of page2 is not accessible
    try_csrw(PMPADDR0 + 1, ~0ul);
    try_csrw(PMPCFG0, 0x1f18);
    fence_all();
    // page faults
    EXPECT(vs_trap(VS, peek, TEST_VA + 0x128, LOAD_PAGE, TEST_VA + 0x128));
    EXPECT(vs_trap(VS, poke, TEST_VA + 0x130, STORE_PAGE, TEST_VA + 0x130));
    EXPECT(vs_trap(VS, jump, TEST_VA + 0x138, FETCH_PAGE, TEST_VA + 0x138));
    EXPECT(run_offset(VU, peek, TEST_VA + 0x140, USER_OFFSET) == S_TRAP);
    EXPECT(strap.cause == LOAD_PAGE && strap.tval == TEST_VA + 0x140);
    // access faults
    EXPECT(vs_trap(VS, peek, TEST_VA + PAGE + 0x128, LOAD_FAULT, TEST_VA + PAGE + 0x128));
    EXPECT(vs_trap(VS, poke, TEST_VA + PAGE + 0x130, STORE_FAULT, TEST_VA + PAGE + 0x130));
    EXPECT(vs_trap(VS, jump, TEST_VA + PAGE + 0x138, FETCH_FAULT, TEST_VA + PAGE + 0x138));
    // misaligned: LR and SC always trap, as misaligned or as access fault; without A they are illegal
    ulong a = TEST_VA + 2 * PAGE + 2;
    if (csrr(MISA) & 1) {
        EXPECT(vs_trap(VS, lr_w, a, MISALIGNED_LOAD, a) || vs_trap(VS, lr_w, a, LOAD_FAULT, a));
        EXPECT(vs_trap(VS, sc_w, a, MISALIGNED_STORE, a) || vs_trap(VS, sc_w, a, STORE_FAULT, a));
    }
    EXPECT(run(VS, jump, half_ret + 2) == OK || vs_trap(VS, jump, (ulong)half_ret + 2, MISALIGNED_FETCH, (ulong)half_ret + 2));
    // illegal instruction
    EXPECT(run(VS, read_mstatus, 0) == S_TRAP && strap.cause == ILLEGAL && strap.tval == *(u32 *)strap.epc);
    return 0;
}

static int hs_guest_fault(ulong (*fn)(ulong), int mode, ulong va, ulong cause, ulong gpa)
{
    csrw(HTVAL, 0);
    return run(mode, fn, va) == S_TRAP && strap.cause == cause && strap.tval == va && csrr(HTVAL) == gpa >> 2 &&
           csrr(HSTATUS) & HSTATUS_GVA;
}

// htval has the guest physical address: load, store, fetch, HLV, vsatp = Bare, and a page table of the guest.
// shtvala.adoc norm:Shtvala_htval_faulting_gpa, hypervisor.adoc norm:htval_trapval, norm:htval_trapval_vstrans,
// norm:hstatus_gva_op, norm:H_trap_xtinst_guestpage.
PROBE(Shtvala)
{
    EXPECT(have_h());
    csrw(MEDELEG, BIT(GUEST_FETCH) | BIT(GUEST_LOAD) | BIT(GUEST_STORE) | BIT(LOAD_PAGE));
    csrw(STVEC, s_trap);
    csrw(HGATP, map_guest(3));
    csrw(VSATP, map_basic());
    leaf[1] = PTE(GPA(3) + 5 * PAGE, RWX_AD);  // not mapped by the G-stage
    fence_all();
    ulong va = TEST_VA + PAGE, gpa = GPA(3) + 5 * PAGE;
    EXPECT(hs_guest_fault(peek, VS, va + 0x128, GUEST_LOAD, gpa + 0x128));
    EXPECT(hs_guest_fault(poke, VS, va + 0x130, GUEST_STORE, gpa + 0x130));
    EXPECT(hs_guest_fault(jump, VS, va + 0x138, GUEST_FETCH, gpa + 0x138));
    csrs(HSTATUS, HSTATUS_SPVP);
    EXPECT(hs_guest_fault(hlv_d, S, va + 0x140, GUEST_LOAD, gpa + 0x140));
    // other traps write zero
    csrw(HTVAL, 1);
    EXPECT(run(VS, peek, TEST_VA) == S_TRAP && strap.cause == LOAD_PAGE && csrr(HTVAL) == 0);
    // the page table of the guest is not mapped: the address of the PTE, and a pseudoinstruction in htinst
    root[TEST_VA >> 30] = PTE(gpa, PV);
    fence_all();
    EXPECT(run(VS, peek, TEST_VA + (3ul << 21)) == S_TRAP && strap.cause == GUEST_LOAD && strap.tval == TEST_VA + (3ul << 21));
    EXPECT(csrr(HTVAL) == (gpa + 3 * 8) >> 2 && csrr(HTINST) == 0x3000);
    csrw(VSATP, 0);
    fence_all();
    EXPECT(hs_guest_fault(peek, VS, gpa + 0x148, GUEST_LOAD, gpa + 0x148));
    return 0;
}

// A trap vector that is 4-byte and not 8-byte aligned. A vectored interrupt 1 would arrive 4 bytes later, at the ecall.
asm(".pushsection .text\n .option push\n .option norvc\n .balign 64\n nop\n vector4: j s_trap\n ecall\n .option pop\n .popsection");
extern u8 vector4[];

// vstvec: mode Direct with any 4-byte aligned base. shvstvecd.adoc norm:Shvstvecd_vstvec_mode_direct,
// norm:Shvstvecd_vstvec_base_aligned_address.
PROBE(Shvstvecd)
{
    EXPECT(have_h());
    for (int i = 2; i < 38; i++) {  // addresses that are valid in Sv39, both halves
        csrw(VSTVEC, BIT(i));
        EXPECT(csrr(VSTVEC) == BIT(i));
        csrw(VSTVEC, ~BIT(i) & ~3ul);
        EXPECT(csrr(VSTVEC) == (~BIT(i) & ~3ul));
    }
    csrw(VSTVEC, vector4);
    csrw(MEDELEG, BIT(ILLEGAL));
    csrw(HEDELEG, BIT(ILLEGAL));
    EXPECT(run(VS, read_mstatus, 0) == S_TRAP && strap.cause == ILLEGAL && last.status >> 39 & 1);
    // Direct also for interrupts
    csrw(HIDELEG, BIT(2));
    csrw(VSIE, BIT(1));
    csrw(HVIP, BIT(2));
    EXPECT(run(VS, wait_for_interrupt_trap, SSTATUS_SIE) == S_TRAP && strap.cause == (INTERRUPT | 1) && last.status >> 39 & 1);
    csrw(HVIP, 0);
    return 0;
}

static int satp_has(int levels)
{
    csrw(SATP, satp_for(levels));
    int yes = csrr(SATP) == satp_for(levels);
    csrw(SATP, 0);
    return yes;
}

// Every mode of satp also works in vsatp. shvsatpa.adoc norm:Shvsatpa_satp_vsatp_modes.
PROBE(Shvsatpa)
{
    EXPECT(have_h());
    map_basic();
    leaf[0] = PTE(page, RW_AD);
    WORD(page) = MAGIC;
    EXPECT(satp_has(3));
    for (int levels = 3; levels <= 5; levels++) {
        if (!satp_has(levels))
            continue;
        csrw(VSATP, satp_for(levels));
        EXPECT(csrr(VSATP) == satp_for(levels));
        fence_all();
        EXPECT(run(VS, peek, TEST_VA) == OK && last.a0 == MAGIC);
        EXPECT(run(VS, peek, TEST_VA + PAGE) == LOAD_PAGE);
    }
    csrw(VSATP, 0);
    fence_all();
    EXPECT(csrr(VSATP) == 0 && run(VS, peek, page) == OK && last.a0 == MAGIC);
    return 0;
}

// For every mode SvNN of satp, hgatp has SvNNx4, with a 16 KiB root; and Bare. shgatpa.adoc
// norm:Shgatpa_satp_hgatp_mode_support, norm:Shgatpa_hgatp_bare_mode, hypervisor.adoc norm:hgatp_root_pt_sz_align,
// norm:hgatp_mode_sv39x4.
PROBE(Shgatpa)
{
    EXPECT(have_h());
    map_basic();
    WORD(page) = MAGIC;
    EXPECT(satp_has(3));
    for (int levels = 3; levels <= 5; levels++) {
        if (!satp_has(levels))
            continue;
        ulong hgatp = map_guest(levels);
        csrw(HGATP, hgatp);
        EXPECT(csrr(HGATP) == hgatp);
        g_leaf[0] = PTE(page, RWX_AD | PU);
        fence_all();
        EXPECT(run(VS, peek, GPA(levels)) == OK && last.a0 == MAGIC);
        EXPECT(run(VS, peek, GPA(levels) + PAGE) == GUEST_LOAD);
        EXPECT(run(VS, peek, GPA(levels) | GPA(levels) << 1) == GUEST_LOAD);  // the bits above must be zero
    }
    csrw(HGATP, 0);
    fence_all();
    EXPECT(csrr(HGATP) == 0 && run(VS, peek, page) == OK && last.a0 == MAGIC);
    return 0;
}

// ---- state enable ----
// Only bit 63 has to be writable. The others are WARL and may be fixed (smstateen.adoc norm:stateen_warl_access), so what they
// control is compared with the bit that reads back.
#define SE0 BIT(63)
#define ENVCFG BIT(62)
#define CSRIND BIT(60)
#define CTR BIT(54)
#define GATE(csr, bit, closed) (csrr(csr) & (bit) ? OK : (closed))

static ulong hs_stateen(ulong h)  // S-mode, with everything enabled by M-mode
{
    ulong v;
    EXPECT(try_csrr(SSTATEEN0, v) == OK && try_csrr(SSTATEEN0 + 1, v) == OK);
    EXPECT(try_csrr(SSTATEEN0 + 2, v) == OK && try_csrr(SSTATEEN0 + 3, v) == OK);
    csrw(SSTATEEN0, ~0ul);
    EXPECT(csrr(SSTATEEN0) >> 32 == 0);
    if (!h)
        return 0;
#define HSTATEEN_BIT63(n) \
    csrw(HSTATEEN0 + n, SE0); \
    EXPECT(csrr(HSTATEEN0 + n) >> 63); \
    csrw(HSTATEEN0 + n, 0); \
    EXPECT(!(csrr(HSTATEEN0 + n) >> 63));
    HSTATEEN_BIT63(0) HSTATEEN_BIT63(1) HSTATEEN_BIT63(2) HSTATEEN_BIT63(3)
    return 0;
}

// sstateen0-3 exist; hstateen0 controls sstateen0 and senvcfg of a guest. smstateen.adoc norm:hstateen_bit_63_writable,
// norm:hstateen0_se0_op, norm:hstateen0_envcfg_op, norm:stateen_illegal_state_access, norm:sstateen_vsmode_access_roz.
PROBE(Ssstateen)
{
    int h = have_h();
    open_stateen();
    EXPECT_STEPS(S, hs_stateen, h);
    EXPECT(run(U, read_sstateen0, 0) == ILLEGAL);
    if (!h)
        return 0;
    csrw(HSTATEEN0, ENVCFG);
    EXPECT(run(VS, read_sstateen0, 0) == VIRTUAL_INSN);
    EXPECT(run(VS, read_senvcfg, 0) == GATE(HSTATEEN0, ENVCFG, VIRTUAL_INSN));
    csrw(HSTATEEN0, SE0);
    EXPECT(run(VS, read_sstateen0, 0) == OK && !(last.a0 & ~csrr(HSTATEEN0)));
    EXPECT(run(VS, read_senvcfg, 0) == GATE(HSTATEEN0, ENVCFG, VIRTUAL_INSN));
    return 0;
}

READ(read_sstateen1, SSTATEEN0 + 1)
READ(read_sstateen2, SSTATEEN0 + 2)
READ(read_sstateen3, SSTATEEN0 + 3)
READ(read_hstateen0, HSTATEEN0)
READ(read_henvcfg, HENVCFG)

// mstateen bit 63 and ENVCFG control what S-mode may access, and hide the same bits of hstateen. smstateen.adoc
// norm:mstateen_bit_63_op, norm:mstateen0_envcfg_op, norm:mstateen_lower_priv_roz, norm:mstateen0_fcsr_roz, norm:stateen_op.
PROBE(Smstateen)
{
    ulong v;
    int h = have_h();
#define MSTATEEN_BIT63(n) \
    EXPECT(try_csrw(MSTATEEN0 + n, 0) == OK && !(csrr(MSTATEEN0 + n) >> 63)); \
    EXPECT(try_csrr(SSTATEEN0 + n, v) == OK); /* no effect on M-mode */ \
    EXPECT(run(S, read_sstateen##n, 0) == ILLEGAL); \
    csrw(MSTATEEN0 + n, SE0); \
    EXPECT(csrr(MSTATEEN0 + n) >> 63); \
    EXPECT(run(S, read_sstateen##n, 0) == OK);
    MSTATEEN_BIT63(0) MSTATEEN_BIT63(1) MSTATEEN_BIT63(2) MSTATEEN_BIT63(3)
    EXPECT(run(S, read_senvcfg, 0) == GATE(MSTATEEN0, ENVCFG, ILLEGAL));
    csrw(MSTATEEN0, ENVCFG);
    EXPECT(run(S, read_senvcfg, 0) == GATE(MSTATEEN0, ENVCFG, ILLEGAL));
    if (h) {
        EXPECT(run(S, read_henvcfg, 0) == GATE(MSTATEEN0, ENVCFG, ILLEGAL) && run(S, read_hstateen0, 0) == ILLEGAL);
        csrw(MSTATEEN0, SE0 | ENVCFG);
        csrw(HSTATEEN0, SE0 | ENVCFG);
        csrw(MSTATEEN0, SE0);
        EXPECT(run(S, read_henvcfg, 0) == GATE(MSTATEEN0, ENVCFG, ILLEGAL));
        EXPECT(run(S, read_hstateen0, 0) == OK && last.a0 >> 63 && !(last.a0 & ~csrr(MSTATEEN0)));
    }
    csrw(MSTATEEN0, 2);
    EXPECT(!(csrr(MISA) >> ('F' - 'A') & 1) || !(csrr(MSTATEEN0) & 2));
    return 0;
}

// Bits of mstateen0 without a meaning on this hart are read-only zero: the reserved ones, and P1P13, which is for hedelegh
// and so only for RV32. smstateen.adoc norm:stateen_reserved_roz, norm:stateen_unimplemented_state_roz.
PROBE_PART(Smstateen, zero_bits)
{
    EXPECT(try_csrw(MSTATEEN0, ~0ul) == OK && csrr(MSTATEEN0) >> 62);
    EXPECT(!(csrr(MSTATEEN0) & (((BIT(54) - 1) & ~7ul) | BIT(61))));
    open_stateen();
    EXPECT(csrr(MSTATEEN0 + 1) == SE0 && csrr(MSTATEEN0 + 2) == SE0 && csrr(MSTATEEN0 + 3) == SE0);
    EXPECT(!(csrr(MSTATEEN0) & BIT(56)));
    return 0;
}

// ---- indirect CSRs ----
static ulong siselect_range(ulong arg)
{
    (void)arg;
    ulong v;
    EXPECT(try_csrw(SISELECT, 0xfff) == OK && try_csrr(SISELECT, v) == OK && v == 0xfff);
    csrw(SISELECT, 0x5a5);
    EXPECT(csrr(SISELECT) == 0x5a5);
    csrw(SISELECT, 0);
    EXPECT(csrr(SISELECT) == 0);
    return 0;
}

// siselect holds 0 to 0xfff, in VS-mode it is vsiselect; VU-mode gets a virtual-instruction exception for all of sireg*, VS-mode
// for vsiselect and vsireg*. smcsrind.adoc norm:siselect_min_range, norm:vsiselect_min_range, norm:Sscsrind_virtual_inst_fault,
// norm:hypervisor_impl_csrs_access_control. Accesses with a reserved select value are UNSPECIFIED.
PROBE(Sscsrind)
{
    open_stateen();
    EXPECT(try_csrw(SISELECT, 0x123) == OK);
    EXPECT(run(U, read_siselect, 0) == ILLEGAL);
    EXPECT_STEPS(S, siselect_range, 0);
    if (!have_h())
        return 0;
    csrw(SISELECT, 0x123);
    csrw(VSISELECT, 0xabc);
    EXPECT(run(VS, read_siselect, 0) == OK && last.a0 == 0xabc);
    EXPECT_STEPS(VS, siselect_range, 0);
    EXPECT(csrr(SISELECT) == 0x123 && csrr(VSISELECT) == 0);
    EXPECT(run(VS, read_vsiselect, 0) == VIRTUAL_INSN);
    EXPECT(run(VS, read_vsireg2, 0) == VIRTUAL_INSN);
    EXPECT(run(VU, read_siselect, 0) == VIRTUAL_INSN);
    EXPECT(run(VU, read_sireg, 0) == VIRTUAL_INSN && run(VU, read_sireg2, 0) == VIRTUAL_INSN);
    EXPECT(run(VU, read_sireg3, 0) == VIRTUAL_INSN && run(VU, read_sireg4, 0) == VIRTUAL_INSN);
    EXPECT(run(VU, read_sireg5, 0) == VIRTUAL_INSN && run(VU, read_sireg6, 0) == VIRTUAL_INSN);
    if (try_csrw(HSTATEEN0, SE0) == OK && !(csrr(HSTATEEN0) & CSRIND)) {
        EXPECT(run(VS, read_siselect, 0) == VIRTUAL_INSN);
        EXPECT(run(VS, read_sireg2, 0) == VIRTUAL_INSN);
    }
    return 0;
}

// miselect exists for M-mode only (it may be read-only zero), and mstateen0 bit 60 closes the supervisor registers.
// smcsrind.adoc norm:Smcsrind_m_csrs_tbl, norm:miselect_warl, norm:Sscsrind_csrs_access_control.
PROBE(Smcsrind)
{
    ulong v;
    open_stateen();
    EXPECT(try_csrw(MISELECT, 0) == OK && try_csrr(MISELECT, v) == OK && v == 0);
    EXPECT(run(S, read_miselect, 0) == ILLEGAL);
    EXPECT(run(S, read_siselect, 0) == OK);
    if (try_csrw(MSTATEEN0, SE0) != OK || csrr(MSTATEEN0) & CSRIND)
        return 0;
    EXPECT(run(S, read_siselect, 0) == ILLEGAL);
    EXPECT(run(S, read_sireg2, 0) == ILLEGAL);
    EXPECT(try_csrr(SISELECT, v) == OK);
    if (have_h()) {
        EXPECT(run(S, read_vsiselect, 0) == ILLEGAL);
        EXPECT(run(VS, read_siselect, 0) == ILLEGAL);
        csrw(MSTATEEN0, SE0 | CSRIND);
        csrw(HSTATEEN0, 0);
        EXPECT(run(S, read_vsiselect, 0) == OK);
        EXPECT(run(VS, read_siselect, 0) == GATE(HSTATEEN0, CSRIND, VIRTUAL_INSN));
    }
    return 0;
}

// The same bit decides which exception VU-mode gets: illegal instruction for 0, virtual instruction for 1.
// smcsrind.adoc norm:Sscsrind_csrs_access_control and the paragraph after it.
PROBE_PART(Smcsrind, vu)
{
    EXPECT(have_h());
    EXPECT(try_csrw(MSTATEEN0, SE0 | CSRIND) == OK && try_csrw(MISELECT, 0) == OK);
    EXPECT(run(VU, read_sireg2, 0) == VIRTUAL_INSN);
    csrw(MSTATEEN0, SE0);
    EXPECT(run(VU, read_sireg2, 0) == ILLEGAL || csrr(MSTATEEN0) & CSRIND);
    return 0;
}

// ---- AIA ----
// The IMSIC pages of hart 0, the same on both simulators: QEMU hw/riscv/virt.c (VIRT_IMSIC_M, VIRT_IMSIC_S), Spike
// riscv/platform.h. The guest files follow the supervisor file. A write of a number to offset 0 makes it pending.
#define MSI_M 0x24000000ul
#define MSI_S 0x28000000ul
#define MSI_G (MSI_S + PAGE)
#define TOP(id) ((ulong)(id) << 16 | (id))
#define VTI BIT(30)

static void send_msi(ulong file, u32 id)
{
    *(volatile u32 *)file = id;
}

// An MSI reaches its file, and a change of the file reaches mip, sip and hgeip, "eventually, but not necessarily immediately".
#define SOON(cond) ({ int tries_ = 1000; while (!(cond) && --tries_) {} tries_; })

// One interrupt file, used from the mode that owns it: enable 5 and 7, receive both, claim 5. 7 stays pending.
// IMSIC.adoc, "Interrupt file" and "CSRs for external interrupts": lower numbers have priority, eithreshold P hides P and up.
#define select_reg(n) csrw(select, n)
static inline __attribute__((always_inline)) ulong imsic_file(const int select, const int reg, const int topei, const int ip,
                                                              const int irq, ulong msi)
{
    ulong v;
    EXPECT(try_csrw(select, 0x72) == OK && try_csrw(reg, 0) == OK);  // eithreshold: no limit
    select_reg(0xc0);  // eie0; interrupt 0 does not exist
    csrw(reg, ~0ul);
    EXPECT(csrr(reg) == ~1ul);
    csrw(reg, BIT(5) | BIT(7));
    select_reg(0x80);  // eip0
    csrw(reg, 0);
    select_reg(0x70);  // eidelivery
    csrw(reg, 1);
    EXPECT(csrr(reg) == 1);
    EXPECT(csrr(topei) == 0 && SOON(!(csrr(ip) >> irq & 1)));
    send_msi(msi, 7);
    send_msi(msi, 5);
    send_msi(msi, 9);  // pending, not enabled
    select_reg(0x80);
    EXPECT(SOON(csrr(reg) == (BIT(5) | BIT(7) | BIT(9))));
    EXPECT(csrr(topei) == TOP(5) && SOON(csrr(ip) >> irq & 1));
    select_reg(0x72);
    csrw(reg, 5);
    EXPECT(csrr(topei) == 0 && SOON(!(csrr(ip) >> irq & 1)));
    csrw(reg, 6);
    EXPECT(csrr(topei) == TOP(5) && SOON(csrr(ip) >> irq & 1));
    csrw(reg, 0);
    select_reg(0x70);
    csrw(reg, 0);
    EXPECT(csrr(topei) == TOP(5) && SOON(!(csrr(ip) >> irq & 1)));
    csrw(reg, 1);
    EXPECT(SOON(csrr(ip) >> irq & 1));
    asm volatile("csrrw %0, %1, zero" : "=r"(v) : "i"(topei));  // claim
    EXPECT(v == TOP(5) && csrr(topei) == TOP(7));
    select_reg(0x80);
    EXPECT(csrr(reg) == (BIT(7) | BIT(9)));
    return 0;
}

static ulong imsic_s(ulong msi)  // for S-mode and VS-mode
{
    return imsic_file(SISELECT, SIREG, STOPEI, SIP, 9, msi);
}


static ulong claim_all(ulong expected)
{
    ulong v;
    asm volatile("csrrw %0, 0x15c, zero" : "=r"(v));
    EXPECT(v == expected && csrr(STOPEI) == 0 && SOON(!(csrr(SIP) >> 9 & 1)));
    csrw(SISELECT, 0x80);
    csrw(SIREG, 0);
    csrw(SISELECT, 0x70);
    csrw(SIREG, 0);
    return 0;
}

// The supervisor interrupt file, stopi, and delivery to S-mode. AIA IMSIC.adoc; MSLevel.adoc "Supervisor top interrupt".
PROBE(Ssaia)
{
    ulong v;
    open_stateen();
    csrw(MIDELEG, BIT(9));
    EXPECT(try_csrr(STOPI, v) == OK && v == 0);
    EXPECT_STEPS(S, imsic_s, MSI_S);
    EXPECT(csrr(STOPI) == 0);  // pending, not enabled
    csrw(SIE, BIT(9));
    EXPECT(csrr(STOPI) >> 16 == 9);
    csrw(STVEC, s_trap);
    EXPECT(run(S, wait_for_interrupt_trap, SSTATUS_SIE) == S_TRAP && strap.cause == (INTERRUPT | 9));
    EXPECT_STEPS(S, claim_all, TOP(7));
    EXPECT(csrr(STOPI) == 0);
    return 0;
}

// The same for a guest: file 1, selected with hstatus.VGEIN, is what VS-mode sees. AIA CSRs.adoc "Hypervisor and VS CSRs",
// IMSIC.adoc, VSLevel.adoc "Virtual interrupts for VS level"; hypervisor.adoc norm:hstatus_vgein_op, norm:hgeip_sz_acc_op.
PROBE_PART(Ssaia, guest)
{
    ulong v;
    open_stateen();
    EXPECT(have_h());
    csrw(MIDELEG, BIT(9));  // must not matter, see H:guest_sip
    csrw(HIDELEG, BIT(10));
    csrw(VSTVEC, s_trap);
    EXPECT(run(VS, read_stopei, 0) == VIRTUAL_INSN);  // VGEIN = 0
    EXPECT(try_csrr(VSTOPEI, v) == ILLEGAL);
    csrw(HSTATUS, 1ul << 12);
    EXPECT((csrr(HSTATUS) >> 12 & 0x3f) == 1);
    EXPECT_STEPS(VS, imsic_s, MSI_G);
    EXPECT(csrr(VSTOPEI) == TOP(7) && csrr(HGEIP) == 2 && csrr(VSTOPI) == 0);
    csrw(VSIE, BIT(9));
    EXPECT(csrr(VSTOPI) >> 16 == 9);
    EXPECT(run(VS, wait_for_interrupt_trap, SSTATUS_SIE) == S_TRAP && strap.cause == (INTERRUPT | 9) && last.status >> 39 & 1);
    EXPECT_STEPS(VS, claim_all, TOP(7));
    EXPECT(SOON(csrr(HGEIP) == 0));

    // hvictl.VTI puts any interrupt into vstopi, and closes sip and sie to the guest
    csrw(HVICTL, VTI | 1 << 16);
    EXPECT(csrr(VSTOPI) == TOP(1) && run(VS, read_sip, 0) == VIRTUAL_INSN);
    csrw(HVICTL, 0);
    EXPECT(csrr(VSTOPI) == 0 && run(VS, read_sip, 0) == OK);
    return 0;
}

// The interrupt in hvictl also traps to VS-mode, with that number as the cause. AIA VSLevel.adoc "Interrupt traps to VS-mode".
static int inject(ulong id)
{
    open_stateen();
    EXPECT(have_h());
    csrw(VSTVEC, s_trap);
    ulong v = VTI | id << 16 | BIT(9);  // DPR
    EXPECT(try_csrw(HVICTL, v) == OK && csrr(HVICTL) == v);
    EXPECT(run(VS, wait_for_interrupt_trap, SSTATUS_SIE) == S_TRAP && strap.cause == (INTERRUPT | id) && last.status >> 39 & 1);
    return 0;
}

PROBE_PART(Ssaia, hvictl) { return inject(13); }
PROBE_PART(Ssaia, hvictl_ssi) { return inject(1); }

static ulong imsic_m(ulong msi)
{
    return imsic_file(MISELECT, MIREG, MTOPEI, MIP, 11, msi);
}

static ulong enable_m_interrupts(ulong a)
{
    csrs(MSTATUS, BIT(3));
    for (volatile int i = 0; i < 1000; i++) {}
    return a;
}

// The machine interrupt file, mtopi, delivery to M-mode; mvip.SEIP; with mvien.SEIP the supervisor file is closed and sip.SEIP
// comes from mvip; mstateen0 bits 58 and 59. AIA IMSIC.adoc; MSLevel.adoc "Machine top interrupt", "Interrupt filtering and
// virtual interrupts"; CSRs.adoc "Access control by the state-enable CSRs".
PROBE(Smaia)
{
    ulong v;
    open_stateen();
    EXPECT(try_csrr(MTOPI, v) == OK && v == 0);
    ulong step = imsic_m(MSI_M);
    if (step)
        return step;
    EXPECT(csrr(MTOPI) == 0);
    csrw(MIE, BIT(11));
    EXPECT(csrr(MTOPI) >> 16 == 11);
    EXPECT(run(M, enable_m_interrupts, 0) == (INTERRUPT | 11));
    csrw(MSTATUS, 0);
    asm volatile("csrrw %0, 0x35c, zero" : "=r"(v));
    EXPECT(v == TOP(7) && csrr(MTOPEI) == 0 && SOON(csrr(MTOPI) == 0));
    csrw(MISELECT, 0x80);
    csrw(MIREG, 0);
    csrw(MISELECT, 0x70);
    csrw(MIREG, 0);

    csrw(MVIP, BIT(9));
    EXPECT(csrr(MIP) >> 9 & 1);
    csrw(MVIP, 0);
    EXPECT(!(csrr(MIP) >> 9 & 1));
    csrw(MVIEN, BIT(9));
    if (csrr(MVIEN) >> 9 & 1) {  // recommended, not required
        EXPECT(run(S, read_stopei, 0) == ILLEGAL);
        EXPECT(run(S, read_sip, 0) == OK && last.a0 == 0);
        csrw(MVIP, BIT(9));
        EXPECT(run(S, read_sip, 0) == OK && last.a0 == BIT(9));
        EXPECT(!(csrr(MIP) >> 9 & 1));
        csrw(MVIP, 0);
        csrw(MVIEN, 0);
    }
    EXPECT(run(S, read_stopei, 0) == OK && run(S, read_stopi, 0) == OK);
    if (try_csrw(MSTATEEN0, SE0 | CSRIND) == OK) {
        EXPECT(run(S, read_stopei, 0) == GATE(MSTATEEN0, BIT(58), ILLEGAL));
        EXPECT(run(S, read_stopi, 0) == GATE(MSTATEEN0, BIT(59), ILLEGAL));
    }
    return 0;
}

// A bit that is zero in mideleg and mvien is read-only zero in hideleg, also when it was set before. AIA MSLevel.adoc
// "Interrupt filtering and virtual interrupts for supervisor level"
PROBE_PART(Smaia, hideleg)
{
    if (!have_h())
        return 0;
    csrw(MVIEN, ~0ul);
    csrw(HIDELEG, ~0ul);
    csrw(MVIEN, 0);
    ulong wrong = csrr(HIDELEG) & ~(csrr(MIDELEG) | csrr(MVIEN));  // bits of mvien may be read-only one
    csrw(MVIEN, ~0ul);
    csrw(HIDELEG, 0);
    csrw(MVIEN, 0);
    EXPECT(wrong == 0);
    return 0;
}

// Priority number 0 is the default order: SSI comes before STI. AIA MSLevel.adoc "Defined major interrupts and default priorities"
PROBE_PART(Smaia, iprio0)
{
    ulong old[8];
    for (int i = 0; i < 8; i++) {
        csrw(MISELECT, 0x30 + 2 * i);
        old[i] = csrr(MIREG);
        csrw(MIREG, 0);
    }
    csrw(MIE, 0x22);
    csrw(MIP, 0x22);
    ulong top = csrr(MTOPI);
    csrw(MIP, 0);
    for (int i = 0; i < 8; i++) {
        csrw(MISELECT, 0x30 + 2 * i);
        csrw(MIREG, old[i]);
    }
    EXPECT(top >> 16 == 1);
    return 0;
}

// ---- counter delegation ----
#define DELEGATED (BIT(0) | BIT(3))  // cycle and hpmcounter3
#define MINH BIT(62)

// Counters 0 and 3 are stopped, so that they keep what is written. Only mcycle has to have 64 bits.
#define HPM_VALUE 0x55667788
static ulong s_counters(ulong arg)
{
    (void)arg;
    ulong v;
    csrw(SCOUNTINHIBIT, ~0ul);
    EXPECT(csrr(SCOUNTINHIBIT) == DELEGATED);
    csrw(SISELECT, 0x40);
    EXPECT(try_csrw(SIREG, MAGIC) == OK && csrr(SIREG) == MAGIC);
    EXPECT(try_csrr(SIREG3, v) == ILLEGAL && try_csrr(SIREG4, v) == ILLEGAL);
    EXPECT(try_csrr(SIREG5, v) == ILLEGAL && try_csrr(SIREG6, v) == ILLEGAL);
    csrw(SISELECT, 0x43);
    EXPECT(try_csrw(SIREG, HPM_VALUE) == OK && csrr(SIREG) == HPM_VALUE);
    csrw(SIREG2, ~0ul);
    csrw(SISELECT, 0x41);
    EXPECT(try_csrr(SIREG, v) == ILLEGAL);
    csrw(SISELECT, 0x44);  // not delegated
    EXPECT(try_csrr(SIREG, v) == ILLEGAL && try_csrr(SIREG2, v) == ILLEGAL);
    return 0;
}

// S-mode owns two counters: value, event, inhibit bit. The state behind them needs Zicntr and Zihpm. smcdeleg.adoc
// norm:Smcdeleg_delegated_access, norm:Smcdeleg_hpm_state_map_tbl, norm:Ssccfg_illegal_*, norm:Ssccfg_scountinhibit_*.
PROBE(Ssccfg)
{
    open_stateen();
    csrw(MCOUNTEREN, DELEGATED);
    EXPECT(try_csrw(MENVCFG, CDE) == OK && csrr(MENVCFG) == CDE);
    csrw(MHPMEVENT3, 0);
    EXPECT_STEPS(S, s_counters, 0);
    EXPECT(csrr(MCOUNTINHIBIT) == DELEGATED);
    EXPECT(csrr(MCYCLE) == MAGIC && csrr(MHPMCOUNTER3) == HPM_VALUE);
    // the event register too: with Sscofpmf, OF was set from S-mode. MINH is hidden from S-mode.
    ulong v;
    if (try_csrr(SCOUNTOVF, v) == OK) {
        EXPECT(!(csrr(MHPMEVENT3) & MINH) && csrr(MHPMEVENT3) >> 63);
        csrw(MHPMEVENT3, csrr(MHPMEVENT3) | MINH);
        csrw(SISELECT, 0x43);
        EXPECT(csrr(SIREG2) == (csrr(MHPMEVENT3) & ~MINH));
    }
    csrw(MCOUNTINHIBIT, 0);
    csrw(MHPMEVENT3, 0);
    if (have_h()) {
        EXPECT(run(VS, read_scountinhibit, 0) == VIRTUAL_INSN);
        EXPECT(try_csrr(SCOUNTOVF, v) != OK || run(VS, read_scountovf, 0) == VIRTUAL_INSN);
        csrw(VSISELECT, 0x40);
        EXPECT(try_csrr(VSIREG, v) == ILLEGAL && try_csrr(VSIREG2, v) == ILLEGAL);
    }
    return 0;
}

// The counters stay closed for a guest, with the right exception. smcdeleg.adoc norm:Ssccfg_hyp_vs_access_sireg_conditional.
PROBE_PART(Ssccfg, guest)
{
    open_stateen();
    EXPECT(have_h());
    csrw(MCOUNTEREN, DELEGATED);
    EXPECT(try_csrw(VSISELECT, 0x40) == OK);
    csrw(MENVCFG, CDE);
    EXPECT(run(VS, read_sireg, 0) == VIRTUAL_INSN);
    EXPECT(run(VS, read_sireg2, 0) == VIRTUAL_INSN);
    csrw(MENVCFG, 0);
    EXPECT(run(VS, read_sireg, 0) == ILLEGAL);
    EXPECT(run(VS, read_sireg2, 0) == ILLEGAL);
    return 0;
}

// With Sscofpmf, Ssaia and H: a hypervisor can send a counter overflow interrupt to a guest.
// smcdeleg.adoc norm:Ssccfg_lcofi_hvip_hvien.
PROBE_PART(Ssccfg, lcofi)
{
    ulong v;
    open_stateen();
    EXPECT(try_csrw(MENVCFG, CDE) == OK && csrr(MENVCFG) == CDE);
    csrw(MIDELEG, BIT(13));  // must not matter, see H:guest_sip
    EXPECT(try_csrw(HVIEN, BIT(13)) == OK && try_csrr(HVIEN, v) == OK && v == BIT(13));
    csrw(HVIP, BIT(13));
    EXPECT(csrr(HVIP) & BIT(13));
    EXPECT(run(VS, read_sip, 0) == OK && last.a0 == BIT(13));
    csrw(HVIP, 0);
    EXPECT(run(VS, read_sip, 0) == OK && last.a0 == 0);
    csrw(HVIEN, 0);
    return 0;
}

// menvcfg.CDE and mcounteren decide what is delegated. smcdeleg.adoc norm:Smcdeleg_cde_en, norm:Ssccfg_illegal_sireg_cde0,
// norm:Ssccfg_illegal_sireg_not_delegated, norm:Ssccfg_illegal_scountinhibit_cde0, norm:Ssccfg_scountinhibit_nondelegated_ro.
PROBE(Smcdeleg)
{
    ulong v;
    open_stateen();
    csrw(MCOUNTEREN, 1);
    EXPECT(try_csrw(MENVCFG, CDE) == OK && csrr(MENVCFG) == CDE);
    EXPECT(try_csrw(SISELECT, 0x40) == OK);
    EXPECT(run(S, read_scountinhibit, 0) == OK && last.a0 == 0);
    EXPECT(run(S, read_sireg, 0) == OK);
    EXPECT(try_csrr(SIREG, v) == OK);  // M-mode too
    csrw(MCOUNTINHIBIT, 5);  // instret is not delegated
    EXPECT(run(S, read_scountinhibit, 0) == OK && last.a0 == 1);
    csrw(SCOUNTINHIBIT, 0);
    EXPECT(!(csrr(MCOUNTINHIBIT) & 1));
    csrw(MCOUNTINHIBIT, 0);
    csrw(MCOUNTEREN, 4);
    EXPECT(run(S, read_sireg, 0) == ILLEGAL);
    csrw(MCOUNTEREN, 1);
    csrw(MENVCFG, 0);
    EXPECT(run(S, read_sireg, 0) == ILLEGAL && run(S, read_scountinhibit, 0) == ILLEGAL);
    EXPECT(try_csrr(SIREG, v) == ILLEGAL && try_csrr(SCOUNTINHIBIT, v) == ILLEGAL);
    return 0;
}

// scountinhibit is a masked alias: a write to it leaves the inhibit bits of M-mode's own counters alone. smcdeleg.adoc
// norm:Ssccfg_scountinhibit_exists, norm:Ssccfg_scountinhibit_nondelegated_ro.
PROBE_PART(Smcdeleg, masked)
{
    open_stateen();
    csrw(MCOUNTEREN, 1);
    EXPECT(try_csrw(MENVCFG, CDE) == OK && csrr(MENVCFG) == CDE);
    csrw(MCOUNTINHIBIT, 5);
    EXPECT(try_csrw(SCOUNTINHIBIT, 0) == OK);
    ulong v = csrr(MCOUNTINHIBIT);
    csrw(MCOUNTINHIBIT, 0);
    EXPECT(v == 4);
    return 0;
}

// With Sscofpmf and Smaia: M-mode can send a counter overflow interrupt to S-mode. smcdeleg.adoc norm:Ssccfg_lcofi_mvip_mvien.
PROBE_PART(Smcdeleg, lcofi)
{
    ulong v;
    open_stateen();
    EXPECT(try_csrw(MENVCFG, CDE) == OK && csrr(MENVCFG) == CDE);
    EXPECT(try_csrw(MVIEN, BIT(13)) == OK && try_csrr(MVIEN, v) == OK && v == BIT(13));
    csrw(MVIP, BIT(13));
    EXPECT(csrr(MVIP) & BIT(13));
    EXPECT(run(S, read_sip, 0) == OK && last.a0 == BIT(13));
    csrw(MVIP, 0);
    EXPECT(run(S, read_sip, 0) == OK && last.a0 == 0);
    csrw(MVIEN, 0);
    return 0;
}

// ---- control transfer records ----
// void name(ulong on): clear the records, switch recording on, four transfers and a branch that is not taken, switch it off.
#define TRANSFERS(name, ctrctl) \
    asm(".pushsection .text\n .option push\n .option norvc\n .option arch, +ssctr\n .balign 4\n" \
        #name ": csrw " #ctrctl ", zero\n sctrclr\n csrw " #ctrctl ", a0\n" \
        #name "_src: j 1f\n nop\n" \
        "1: beq zero, zero, 2f\n nop\n" \
        "2: bne zero, zero, 1b\n" \
        " jal t0, 4f\n" \
        "3: csrw " #ctrctl ", zero\n ret\n" \
        "4: jr t0\n" \
        " .option pop\n .popsection"); \
    ulong name(ulong on); \
    extern u8 name##_src[]
TRANSFERS(ctr_s, 0x14e);
TRANSFERS(ctr_m, 0x34e);

static int ctr_entry(ulong i, ulong src, ulong dst, ulong type)
{
    csrw(SISELECT, 0x200 + i);
    ulong t = csrr(SIREG3) & 15;  // TYPE is optional
    return csrr(SIREG) == (src | 1) && (csrr(SIREG2) & ~1ul) == dst && (t == 0 || t == type);
}

static ulong ctr_check(ulong s)  // s: the first transfer; the newest record is entry 0
{
    EXPECT(ctr_entry(0, s + 32, s + 24, 13));  // return
    EXPECT(ctr_entry(1, s + 20, s + 32, 9));   // direct call
    EXPECT(ctr_entry(2, s + 8, s + 16, 5));    // taken branch
    EXPECT(ctr_entry(3, s, s + 8, 11));        // direct jump
    csrw(SISELECT, 0x204);
    EXPECT(csrr(SIREG) == 0 && csrr(SIREG2) == 0 && csrr(SIREG3) == 0);
    EXPECT((csrr(SCTRSTATUS) & 0xff) == 4);
    return 0;
}

static ulong s_ctr(ulong arg)
{
    (void)arg;
    csrw(SCTRCTL, 0x204);  // M and MTE are not visible here
    EXPECT(csrr(SCTRCTL) == 0);
    ulong depth = csrr(SCTRDEPTH);
    EXPECT(depth <= 4);
    csrw(SCTRSTATUS, 0);
    ctr_s(BIT(1));
    ulong step = ctr_check((ulong)ctr_s_src);
    if (step)
        return step;
    csrw(SISELECT, 0x200 + (16ul << depth));  // behind the last entry
    if (depth < 4) {
        csrw(SIREG, ~0ul);
        EXPECT(csrr(SIREG) == 0);
    }
    csrw(SCTRSTATUS, BIT(31));  // FROZEN
    ctr_s(BIT(1));
    csrw(SISELECT, 0x200);
    EXPECT(csrr(SIREG) == 0 && csrr(SCTRSTATUS) == BIT(31));
    csrw(SCTRSTATUS, 0);
    ctr_s(BIT(0));  // recording only in U-mode
    EXPECT(csrr(SIREG) == 0 && csrr(SCTRSTATUS) == 0);
    return 0;
}

static ulong sctrclr(ulong a)
{
    asm volatile(ARCH("ssctr", "sctrclr"));
    return a;
}

static ulong s_break(ulong ctrl)
{
    csrw(SCTRCTL, ctrl);
    asm volatile("ebreak");
    return 0;
}

// Source, target and type of four transfers in S-mode; FROZEN, also set by a breakpoint; depth, SCTRCLR, hstateen0.CTR.
// smctr.adoc norm:ctr_behavior, norm:ctr_stack, norm:ctrsource_op, norm:ctrtarget_op, norm:ctrdata_type,
// norm:sctrstatus_frozen_inhibit, norm:ctr_freeze_bp, norm:sctrclr_acc, norm:sctrdepth_mode, norm:hstateen_ctr.
PROBE(Ssctr)
{
    ulong v;
    open_stateen();
    EXPECT(try_csrr(SCTRCTL, v) == OK);
    EXPECT_STEPS(S, s_ctr, 0);
    EXPECT(run(U, sctrclr, 0) == ILLEGAL);
    EXPECT(run(S, s_break, BIT(1)) == BREAKPOINT && csrr(SCTRSTATUS) >> 31 == 0);
    EXPECT(run(S, s_break, BIT(1) | BIT(11)) == BREAKPOINT && csrr(SCTRSTATUS) >> 31 == 1);
    csrw(SCTRCTL, 0);
    csrw(SCTRSTATUS, 0);
    if (have_h()) {
        csrw(VSCTRCTL, 1);
        EXPECT(run(VS, read_sctrctl, 0) == OK && last.a0 == 1);
        csrw(VSCTRCTL, 0);
        EXPECT(run(VS, read_sctrdepth, 0) == VIRTUAL_INSN);
        EXPECT(run(VU, sctrclr, 0) == VIRTUAL_INSN);
        if (try_csrw(HSTATEEN0, SE0 | CSRIND) == OK && !(csrr(HSTATEEN0) & CTR))
            EXPECT(run(VS, read_sctrctl, 0) == VIRTUAL_INSN && run(VS, sctrclr, 0) == VIRTUAL_INSN);
    }
    return 0;
}

// mctrctl: recording in M-mode, external traps, sctrctl as its subset, and mstateen0.CTR. smctr.adoc norm:mctrctl_impl,
// norm:mctrctl_mode_op, norm:Ssctr_sctrctl_acc, norm:exttrap_requirements, norm:exttrap_ctrtarget0, norm:mstateen_ctr0.
PROBE(Smctr)
{
    ulong v;
    open_stateen();
    EXPECT(try_csrw(MCTRCTL, 0) == OK);
    csrw(SCTRSTATUS, 0);
    ctr_m(BIT(2));
    ulong step = ctr_check((ulong)ctr_m_src);
    if (step)
        return step;
    csrw(SCTRSTATUS, BIT(31));
    csrw(MCTRCTL, 7 | BIT(9) | BIT(11) | BIT(12));
    v = csrr(MCTRCTL);
    csrw(MCTRCTL, 0);
    EXPECT((v & ~(BIT(9) | BIT(12))) == (7 | BIT(11)));  // MTE is optional, LCOFIFRZ comes with Sscofpmf
    ulong overflow;
    EXPECT(v & BIT(12) || try_csrr(SCOUNTOVF, overflow) != OK);
    csrw(MCTRCTL, 4 | (v & BIT(9)) | BIT(11));
    EXPECT(csrr(SCTRCTL) == BIT(11));
    csrw(SCTRCTL, 0);
    EXPECT(csrr(MCTRCTL) == (4 | (v & BIT(9))));
    if (v & BIT(9)) {  // the ecall at the end of run(), from S-mode (recorded) to M-mode (not)
        csrw(MCTRCTL, BIT(1) | BIT(9));
        csrw(SCTRSTATUS, 0);
        EXPECT(run(S, sctrclr, 0) == OK);
        csrw(MCTRCTL, 0);
        EXPECT(ctr_entry(0, (ulong)run_exit, 0, 1));
    }
    csrw(MCTRCTL, 0);
    if (try_csrw(MSTATEEN0, SE0 | CSRIND) == OK) {
        csrw(SISELECT, 0x200);
        EXPECT((run(S, read_sctrctl, 0) == ILLEGAL && run(S, sctrclr, 0) == ILLEGAL) || csrr(MSTATEEN0) & CTR);
        csrw(MSTATEEN0, SE0 | CSRIND | CTR);
        EXPECT(run(S, read_sctrctl, 0) == OK && run(S, sctrclr, 0) == OK && run(S, read_sireg, 0) == OK);
    }
    return 0;
}

// mstateen0.CTR = 0 also closes the entry registers behind sireg*. smctr.adoc norm:mstateen_ctr0_except_indirect_access.
PROBE_PART(Smctr, entry_access)
{
    EXPECT(try_csrw(MCTRCTL, 0) == OK && try_csrw(MSTATEEN0, SE0 | CSRIND | CTR) == OK);
    csrw(SISELECT, 0x200);
    EXPECT(run(S, read_sireg, 0) == OK);
    csrw(MSTATEEN0, SE0 | CSRIND);
    EXPECT(run(S, read_sireg, 0) == ILLEGAL || csrr(MSTATEEN0) & CTR);
    return 0;
}

// ---- triggers ----
#define MCONTROL6 (6ul << 60)
#define ICOUNT(n) (3ul << 60 | (n) << 10)
#define ITRIGGER (4ul << 60)
#define ETRIGGER (5ul << 60)
enum { T_LOAD = 1, T_STORE = 2, T_EXECUTE = 4, T_U = 1 << 3, T_S = 1 << 4, T_VU = 1 << 23, T_VS = 1 << 24 };

// Give this configuration to the first trigger from number i on that can hold it. The value is its number + 1, or 0: a hart may
// have different triggers, in any order. The sequence is that of Sdtrig.adoc, "Trigger Module Registers", with a write of an
// mcontrol6 trigger that matches nothing after the 0, because QEMU ignores the 0 (see Sdtrig:write0).
static ulong arm(ulong i, ulong tdata1, ulong tdata2, ulong tdata3)
{
    ulong v;
    for (; i < 64 && try_csrw(TSELECT, i) == OK && csrr(TSELECT) == i; i++) {
        csrw(TDATA1, 0);
        csrw(TDATA1, MCONTROL6);
        try_csrw(TDATA2, tdata2);
        try_csrw(TDATA3, tdata3);
        csrw(TDATA1, tdata1);
        if (csrr(TDATA1) == tdata1 && (tdata1 >> 60 == 3 || csrr(TDATA2) == tdata2) && try_csrr(TDATA3, v) == OK && v == tdata3)
            return i + 1;
        csrw(TDATA1, 0);
        csrw(TDATA1, MCONTROL6);
    }
    return 0;
}

static void disarm(void)
{
    ulong cause = last.cause;  // for the message of a failed probe
    for (ulong i = 0; (i = arm(i, MCONTROL6, 0, 0));) {}
    last.cause = cause;
}

// Every part leaves the triggers disabled, also when it fails.
#define TRIGGER_PROBE(probe, body) static int body(void); probe { int r = body(); disarm(); return r; } static int body(void)

asm(".pushsection .text\n .option push\n .option norvc\n .balign 4\n"
    "target: addi a0, a0, 1\n addi a0, a0, 1\n addi a0, a0, 1\n addi a0, a0, 1\n ret\n"
    ".option pop\n .popsection");
ulong target(ulong a);  // a + 4
#define TARGET ((ulong)target)

// The breakpoint comes before the instruction at a (suggested) or right after it. hwbp_registers.xml, mcontrol6.hit1.
static int at(ulong epc, ulong a)
{
    return epc == a || epc == a + 4;
}

READ(read_tselect, TSELECT)

// An execute trigger in U-mode: fires only in the enabled mode, only at its address; epc is the next instruction to execute.
// Sdtrig.adoc norm:Sdtrig_num_trigs_ge1, norm:Sdtrig_action_breakpoint_xepc; hwbp_registers.xml, tinfo and mcontrol6.
TRIGGER_PROBE(PROBE(Sdtrig), sdtrig_execute)
{
    ulong v;
    EXPECT(arm(0, MCONTROL6 | T_U | T_EXECUTE, TARGET + 4, 0));
    EXPECT(try_csrr(TINFO, v) == OK && (v >> 6 & 1) && (v >> 24 & 0xff) >= 1);
    EXPECT(run(U, target, 1) == BREAKPOINT && at(last.epc, TARGET + 4) && last.a0 == 1 + ((last.epc - TARGET) >> 2));
    EXPECT(last.tval == TARGET + 4 || last.tval == 0);
    EXPECT(run(S, target, 1) == OK && last.a0 == 5);
    EXPECT(arm(0, MCONTROL6 | T_U | T_EXECUTE, TARGET + 64, 0));
    EXPECT(run(U, target, 1) == OK && last.a0 == 5);
    EXPECT(run(S, read_tselect, 0) == ILLEGAL);
    return 0;
}

// Load and store address match, each for its own kind of access. hwbp_registers.xml, mcontrol6.
TRIGGER_PROBE(PROBE_PART(Sdtrig, load_store), sdtrig_load_store)
{
    ulong a = (ulong)page + 64;
    EXPECT(arm(0, MCONTROL6 | T_U | T_LOAD, a, 0));
    EXPECT(run(U, peek, a) == BREAKPOINT && (last.tval == a || last.tval == 0));
    EXPECT(run(U, poke, a) == OK && run(U, peek, a + 8) == OK && run(S, peek, a) == OK);
    EXPECT(arm(0, MCONTROL6 | T_U | T_STORE, a, 0));
    EXPECT(run(U, poke, a) == BREAKPOINT && (last.tval == a || last.tval == 0));
    EXPECT(run(U, peek, a) == OK && run(U, poke, a + 8) == OK && run(S, poke, a) == OK);
    return 0;
}

static ulong cbo_zero(ulong a)
{
    asm volatile(ARCH("zicboz", "cbo.zero (%0)") :: "r"(a) : "memory");
    return a;
}

// A cache-block instruction matches as a store to its block, before the page fault. Sdtrig.adoc norm:Sdtrig_cache_compare
// and the table of priorities. That section also allows to compare rs1 alone; this probe asks for more than the manual, because
// both tools compare the block and a hart that compares rs1 alone would hide a trigger that was lost.
TRIGGER_PROBE(PROBE_PART(Sdtrig, cbo), sdtrig_cbo)
{
    csrs(MENVCFG, 15 << 4);  // CBZE, CBCFE, CBIE
    csrw(SATP, map_basic());
    fence_vma();
    EXPECT(arm(0, MCONTROL6 | T_S | T_LOAD, TEST_VA + 64, 0));
    EXPECT(run(S, cbo_clean, TEST_VA + 64) == STORE_PAGE);
    EXPECT(arm(0, MCONTROL6 | T_S | T_STORE, TEST_VA + 64, 0));
    EXPECT(run(S, cbo_clean, TEST_VA + 64 + 9) == BREAKPOINT);
    EXPECT(run(S, cbo_zero, TEST_VA + 64 + 9) == BREAKPOINT);
    EXPECT(run(S, cbo_zero, TEST_VA + 9) == STORE_PAGE);
    return 0;
}

// Four execute and four load/store triggers at the same time (Server Platform SEE_020).
TRIGGER_PROBE(PROBE_PART(Sdtrig, eight), sdtrig_eight)
{
    for (ulong i = 0, n = 0; i < 4; i++) {
        EXPECT((n = arm(n, MCONTROL6 | T_U | T_EXECUTE, TARGET + 4 * i, 0)));
        EXPECT((n = arm(n, MCONTROL6 | T_U | T_LOAD | T_STORE, (ulong)page + 64 * i, 0)));
    }
    for (ulong i = 0; i < 4; i++) {
        EXPECT(run(U, (ulong (*)(ulong))(TARGET + 4 * i), 0) == BREAKPOINT && at(last.epc, TARGET + 4 * i));
        EXPECT(run(U, peek, (ulong)page + 64 * i) == BREAKPOINT);
        EXPECT(run(U, poke, (ulong)page + 64 * i) == BREAKPOINT);
        EXPECT(run(U, peek, (ulong)page + 64 * i + 32) == OK);
    }
    return 0;
}

// Writing 0 to tdata1 disables the trigger. Sdtrig.adoc norm:tdata1_write0_tdata_any.
TRIGGER_PROBE(PROBE_PART(Sdtrig, write0), sdtrig_write0)
{
    EXPECT(arm(0, MCONTROL6 | T_U | T_EXECUTE, TARGET, 0));
    csrw(TDATA1, 0);
    EXPECT(run(U, target, 0) == OK);
    return 0;
}

// tdata1 never holds action 1, enter Debug Mode, without dmode, and dmode is only writable from Debug Mode. No mode is enabled
// here, so it cannot fire. Sdtrig.adoc norm:Sdtrig_action_debug_mode_dmode; hwbp_registers.xml, tdata1.dmode.
TRIGGER_PROBE(PROBE_PART(Sdtrig, action1), sdtrig_action1)
{
    EXPECT(arm(0, MCONTROL6 | T_U | T_EXECUTE, TARGET, 0));
    csrw(TDATA1, MCONTROL6 | BIT(59) | BIT(12) | T_EXECUTE);
    EXPECT(!(csrr(TDATA1) & BIT(59)));
    csrw(TDATA1, MCONTROL6 | BIT(12) | T_EXECUTE);
    EXPECT(!(csrr(TDATA1) & BIT(59)) && (csrr(TDATA1) >> 12 & 15) != 1);
    return 0;
}

// Privilege mode filter for U, S, VU and VS (Server Platform SEE_020). hwbp_registers.xml, mcontrol6.
TRIGGER_PROBE(PROBE_PART(Sdtrig, modes), sdtrig_modes)
{
    static const struct { int mode; u32 bit; } modes[] = {{U, T_U}, {S, T_S}, {VU, T_VU}, {VS, T_VS}};
    int n = have_h() ? 4 : 2;
    for (int i = 0; i < n; i++) {
        EXPECT(arm(0, MCONTROL6 | modes[i].bit | T_EXECUTE, TARGET, 0));
        for (int j = 0; j < n; j++)
            EXPECT(run(modes[j].mode, target, 0) == (i == j ? BREAKPOINT : OK));
    }
    return 0;
}

// The breakpoint delegated to S-mode and to VS-mode, with the address in stval and vstval. The triggers work there only while
// SIE = 1. Sdtrig.adoc, "Native Triggers"; sstvala.adoc norm:Sstvala_stval_faulting_vaddr, norm:Shvstvala_vstval_written.
static ulong target_with_interrupts(ulong a)
{
    csrs(SSTATUS, SSTATUS_SIE);
    return target(a);
}

TRIGGER_PROBE(PROBE_PART(Sdtrig, delegated), sdtrig_delegated)
{
    ulong v;
    EXPECT(try_csrr(SSTATUS, v) == OK);
    int h = have_h();
    csrw(MEDELEG, BIT(BREAKPOINT));
    csrw(STVEC, s_trap);
    EXPECT(arm(0, MCONTROL6 | T_S | (h ? T_VS : 0) | T_EXECUTE, TARGET, 0));
    EXPECT(run(S, target_with_interrupts, 0) == S_TRAP && strap.cause == BREAKPOINT);
    EXPECT(at(strap.epc, TARGET) && strap.tval == TARGET);
    if (!h)
        return 0;
    csrw(VSTVEC, s_trap);
    csrw(HEDELEG, BIT(BREAKPOINT));
    EXPECT(run(VS, target_with_interrupts, 0) == S_TRAP && strap.cause == BREAKPOINT && last.status >> 39 & 1);
    EXPECT(at(strap.epc, TARGET) && strap.tval == TARGET);
    return 0;
}

// icount = 1, a single step: fires after one instruction in U-mode, with tval = 0. hwbp_registers.xml, icount.
TRIGGER_PROBE(PROBE_PART(Sdtrig, icount), sdtrig_icount)
{
    EXPECT(arm(0, ICOUNT(1ul) | BIT(6), 0, 0));
    EXPECT(run(U, target, 0) == BREAKPOINT && last.epc == TARGET + 4 && last.a0 == 1 && last.tval == 0);
    return 0;
}

// The count goes down to 0 and stays there, also from 3 (a hart may support only 1, but then has to say so).
// hwbp_registers.xml, icount: "When count is greater than 1 ...", "When count is 0 it stays at 0".
TRIGGER_PROBE(PROBE_PART(Sdtrig, icount_down), sdtrig_icount_down)
{
    if (arm(0, ICOUNT(3ul) | BIT(6), 0, 0))
        EXPECT(run(U, target, 0) == BREAKPOINT && last.epc == TARGET + 12);
    else
        EXPECT(arm(0, ICOUNT(1ul) | BIT(6), 0, 0) && run(U, target, 0) == BREAKPOINT);
    EXPECT(run(U, target, 0) == OK);
    return 0;
}

// An interrupt taken from U-mode to S-mode: the breakpoint comes before the first instruction of the handler.
// hwbp_registers.xml, itrigger.
TRIGGER_PROBE(PROBE_PART(Sdtrig, itrigger), sdtrig_itrigger)
{
    EXPECT(arm(0, ITRIGGER | BIT(6), BIT(1), 0));
    csrw(STVEC, s_trap);
    csrw(MIDELEG, BIT(1));
    csrw(MIE, BIT(1));
    csrw(MIP, BIT(1));
    EXPECT(run(U, target, 0) == BREAKPOINT && last.epc == (ulong)s_trap && last.tval == 0 && csrr(SCAUSE) == (INTERRUPT | 1));
    EXPECT(arm(0, ITRIGGER | BIT(6), BIT(5), 0));  // another interrupt
    EXPECT(run(U, target, 0) == S_TRAP);
    csrw(MIP, 0);
    return 0;
}

// The same for an exception. hwbp_registers.xml, etrigger.
TRIGGER_PROBE(PROBE_PART(Sdtrig, etrigger), sdtrig_etrigger)
{
    EXPECT(arm(0, ETRIGGER | BIT(6), BIT(ILLEGAL), 0));
    csrw(STVEC, s_trap);
    csrw(MEDELEG, BIT(ILLEGAL));
    EXPECT(run(U, read_mstatus, 0) == BREAKPOINT && last.epc == (ulong)s_trap && last.tval == 0 && csrr(SCAUSE) == ILLEGAL);
    EXPECT(arm(0, ETRIGGER | BIT(6), BIT(LOAD_PAGE), 0));  // another exception
    EXPECT(run(U, read_mstatus, 0) == S_TRAP);
    return 0;
}

// Filter on the ASID: textra64.sselect = 2 (Server Platform SEE_020). For a hart with 3 or more bits of ASID.
TRIGGER_PROBE(PROBE_PART(Sdtrig, sselect), sdtrig_sselect)
{
    ulong satp = map_basic();
    EXPECT(arm(0, MCONTROL6 | T_S | T_EXECUTE, TARGET, 5 << 2 | 2));
    csrw(SATP, satp | 5ul << 44);
    fence_all();
    EXPECT(run(S, target, 0) == BREAKPOINT);
    csrw(SATP, satp | 4ul << 44);
    fence_all();
    EXPECT(run(S, target, 0) == OK);
    return 0;
}

// Filter on the VMID: textra64.mhselect = 2 or 6 is bit 0 of the VMID, mhvalue the bits above (Server Platform SEE_020).
// For a hart with 3 or more bits of VMID.
TRIGGER_PROBE(PROBE_PART(Sdtrig, mhselect), sdtrig_mhselect)
{
    EXPECT(have_h());
    ulong hgatp = map_guest(3);
    for (ulong vmid = 4; vmid <= 5; vmid++) {
        EXPECT(arm(0, MCONTROL6 | T_VS | T_EXECUTE, TARGET, (vmid >> 1) << 51 | (2 | (vmid & 1) << 2) << 48));
        csrw(HGATP, hgatp | vmid << 44);
        fence_all();
        EXPECT(run(VS, target, 0) == BREAKPOINT);
        csrw(HGATP, hgatp | (vmid ^ 1) << 44);
        fence_all();
        EXPECT(run(VS, target, 0) == OK);
    }
    return 0;
}

// ---- Sha ----
// Nothing but the sum of its parts. sha.adoc norm:Sha_dep.
PROBE(Sha)
{
    int (*const parts[])(void) = {probe_H, probe_H_two_stage, probe_H_hlv, probe_H_interrupts, probe_Ssstateen, probe_Shcounterenw,
                                  probe_Shvstvala, probe_Shtvala, probe_Shvstvecd, probe_Shvsatpa, probe_Shgatpa};
    for (ulong i = 0; i < sizeof parts / sizeof parts[0]; i++) {
        reset_state();
        int step = parts[i]();
        if (step)
            return step;
    }
    return 0;
}
