// Probes of the supervisor-level extensions. Manual: riscv-isa-manual, src/priv/*.adoc unless another place is given.
// Where an extension has a hypervisor half (henvcfg, G-stage) it is tested too when misa says that H is there.
#include "probe.h"

#define BIT(n) (1ul << (n))
enum { SSTATUS = 0x100, SIE = 0x104, STVEC = 0x105, SCOUNTEREN = 0x106, SENVCFG = 0x10a, SSCRATCH = 0x140, SEPC = 0x141,
       SCAUSE = 0x142, SIP = 0x144, STIMECMP = 0x14d, SATP = 0x180, SRMCFG = 0x181, SCOUNTOVF = 0xda0, SSP = 0x011,
       MSTATUS = 0x300, MISA = 0x301, MEDELEG = 0x302, MIDELEG = 0x303, MCOUNTEREN = 0x306, MENVCFG = 0x30a,
       MSTATEEN0 = 0x30c, MIP = 0x344, MTVAL = 0x343, MTVAL2 = 0x34b, MSECCFG = 0x747,
       MHPMEVENT3 = 0x323, MHPMCOUNTER3 = 0xb03, TSELECT = 0x7a0, TDATA1, TDATA2,
       VSSTATUS = 0x200, VSTVEC = 0x205, VSTIMECMP = 0x24d, VSATP = 0x280, HSTATUS = 0x600, HEDELEG = 0x602,
       HTIMEDELTA = 0x605, HCOUNTEREN = 0x606, HIP = 0x644, HENVCFG = 0x60a, HGATP = 0x680 };
// mstatus and sstatus
#define ST_SIE BIT(1)
#define ST_SPIE BIT(5)
#define ST_SPP BIT(8)
#define ST_MPP_U 0ul
#define ST_MPP_S (1ul << 11)
#define ST_MPP (3ul << 11)
#define ST_MPRV BIT(17)
#define ST_SUM BIT(18)
#define ST_MXR BIT(19)
#define ST_TVM BIT(20)
#define ST_TSR BIT(22)
#define ST_SPELP BIT(23)
#define ST_SDT BIT(24)
#define ST_UXL (3ul << 32)
#define ST_MPELP BIT(41)
// menvcfg, henvcfg, senvcfg
#define ENV_LPE BIT(2)
#define ENV_SSE BIT(3)
#define ENV_PMM (3ul << 32)
#define ENV_DTE BIT(59)
#define ENV_ADUE BIT(61)
#define ENV_PBMTE BIT(62)
#define ENV_STCE BIT(63)

#define HAS_C (csrr(MISA) >> 2 & 1)
#define HAS_H (csrr(MISA) >> 7 & 1)
// A physical address without memory: access fault. Not higher, because sepc and stval need not hold an invalid address
// (supervisor.adoc: sepc_acc_invalid_addr, stval_acc), and this one is valid in Sv39 too.
#define NOWHERE BIT(33)

typedef ulong (*func)(ulong);
// Does the field hold this value? The rest of the register is kept. False when the CSR is missing.
#define FIELD(csr, mask, v) ({ ulong r_ = 0; \
    try_csrr(csr, r_) == OK && try_csrw(csr, (r_ & ~(ulong)(mask)) | (ulong)(v)) == OK && (csrr(csr) & (mask)) == (ulong)(v); })
// A function made of one instruction, given as a number
#define INSN(w) ({ static const u32 c_[] __attribute__((aligned(8))) = {(w), 0x8067}; (func)(ulong)c_; })
#define CSRR_A0(n) ((u32)(n) << 20 | 0x2573)
#define CSRR(n) INSN(CSRR_A0(n))

static ulong nop(ulong x)
{
    return x;
}

static void hfence(void)
{
    asm volatile(ARCH("h", "hfence.vvma\n hfence.gvma") ::: "memory");
}

static void fence(void)
{
    fence_vma();
    if (HAS_H)
        hfence();
}

// Sv39 on for this mode (satp or vsatp). False when the hart does not have it.
static int paging(int mode)
{
    ulong satp = map_basic();
    if (mode & 4) {
        csrw(VSATP, satp);
        hfence();
        return csrr(VSATP) == satp;
    }
    if (try_csrw(SATP, satp) != OK || csrr(SATP) != satp)
        return 0;
    fence();
    return 1;
}

static ulong map(int i, ulong pte)
{
    leaf[i] = pte;
    fence();
    return TEST_VA + i * PAGE;
}

// The page of a function in our program, for a fetch through leaf[i]
static ulong map_code(int i, func f, ulong flags)
{
    return map(i, PTE(f, flags)) + ((ulong)f & (PAGE - 1));
}

// run() with paging on: user code runs through the user alias
static ulong run_va(int mode, func f, ulong arg)
{
    return run_offset(mode, f, arg, (mode & 3) == U ? USER_OFFSET : 0);
}

// The field of the xenvcfg that controls this mode
static int env(int mode, ulong mask, ulong v)
{
    return (mode & 3) == U ? FIELD(SENVCFG, mask, v) : mode == S ? FIELD(MENVCFG, mask, v) : FIELD(HENVCFG, mask, v);
}

// G-stage translation (Sv39x4, table in page2): one 1 GiB page for the RAM, g[2], and TEST_VA through leaf. After paging().
static ulong *map_guest(ulong flags)
{
    ulong *g = (ulong *)page2;
    __builtin_memset(g, 0, 4 * PAGE);
    g[2] = PTE(0x80000000ul, flags);
    g[TEST_VA >> 30] = root[TEST_VA >> 30];
    csrw(HGATP, 8ul << 60 | (ulong)g >> 12);
    hfence();
    return g;
}

// False without S-mode
static int delegate(ulong exceptions)
{
    return try_csrw(MEDELEG, exceptions) == OK && try_csrw(STVEC, s_trap) == OK;
}

// sret with these bits set in sstatus and SPP as given there; then ecall
static ulong do_sret(ulong bits)
{
    asm volatile("la t0, 1f\n csrw sepc, t0\n li t0, 0x100\n csrc sstatus, t0\n csrs sstatus, %0\n sret\n .balign 4\n1: ecall"
                 :: "r"(bits) : "t0");
    return 0;
}

// Raise and take supervisor software interrupt; arg: sstatus.SIE
static ulong raise_ssip(ulong sie)
{
    csrc(SSTATUS, ST_SIE);
    csrs(SIE, 2);
    csrs(SIP, 2);
    csrs(SSTATUS, sie);
    asm volatile("nop\n nop");
    return csrr(SIP);
}

// S-mode: CSRs, traps into it by medeleg and mideleg, sret, and TSR. (TVM exists only with paging: see Sv39.)
// supervisor.adoc: sstatus_spp, sstatus_sie, sstatus_spie, stvec, sscratch, sepc, scause, sip_sie; machine.adoc: mstatus_tsr_op
PROBE(S)
{
    static ulong word;
    word = 0x5eed;
    if (run(S, peek, &word) != OK || last.a0 != 0x5eed || (last.status & ST_MPP) != ST_MPP_S)
        return 1;
    if (run(S, CSRR(MSTATUS), 0) != ILLEGAL || run(U, CSRR(SSTATUS), 0) != ILLEGAL)
        return 2;
    if (!FIELD(SSCRATCH, ~0ul, 0x123456789abcdef0) || !FIELD(SSCRATCH, ~0ul, ~0x123456789abcdef0))
        return 3;
    delegate(BIT(ILLEGAL));
    csrs(MSTATUS, ST_SIE);
    if (run(U, CSRR(SSTATUS), 0) != S_TRAP || strap.cause != ILLEGAL || *(u32 *)strap.epc != CSRR_A0(SSTATUS))
        return 4;
    if ((strap.status & (ST_SPP | ST_SPIE | ST_SIE)) != ST_SPIE)
        return 5;
    csrc(MSTATUS, ST_SIE | ST_SPIE);
    if (run(S, CSRR(MSTATUS), 0) != S_TRAP || strap.cause != ILLEGAL || (strap.status & (ST_SPP | ST_SPIE | ST_SIE)) != ST_SPP)
        return 6;
    csrw(SCAUSE, 0);
    if (TRY(".word 0", OUT(), IN()) != ILLEGAL || csrr(SCAUSE) != 0)  // a trap from M-mode never goes to S-mode
        return 7;
    if (run(S, do_sret, 0) != ECALL_U)
        return 8;
    for (ulong spie = 0; spie <= ST_SPIE; spie += ST_SPIE) {  // sret: SIE = SPIE, SPIE = 1, SPP = 0
        csrc(MSTATUS, ST_SPIE | ST_SIE);
        if (run(S, do_sret, ST_SPP | spie) != ECALL_S || (last.status & (ST_SPP | ST_SPIE | ST_SIE)) != (ST_SPIE | (spie ? ST_SIE : 0)))
            return 8;
    }
    csrw(MIDELEG, 2);
    if (run(S, raise_ssip, 0) != OK || !(last.a0 & 2))
        return 9;
    if (run(S, raise_ssip, ST_SIE) != S_TRAP || strap.cause != (INTERRUPT | 1) || (strap.status & (ST_SPIE | ST_SIE)) != ST_SPIE)
        return 10;
    csrc(MSTATUS, ST_SIE);  // does not matter in U-mode
    if (run(U, nop, 0) != S_TRAP || strap.cause != (INTERRUPT | 1) || (strap.status & ST_SPP))
        return 11;
    csrw(SIP, 0);
    csrs(MSTATUS, ST_TSR);
    return run(S, do_sret, 0) == S_TRAP && strap.cause == ILLEGAL && *(u32 *)strap.epc == 0x10200073 ? 0 : 12;
}

// satp.MODE holds Bare, and then addresses are physical and only PMP protects. supervisor.adoc: svbare_satp_mode_bare
PROBE(Svbare)
{
    *(ulong *)page = 0xba5e;
    if (paging(S) && run_va(U, peek, (ulong)page) != LOAD_PAGE)  // with Sv39 this is a supervisor page
        return 1;
    if (try_csrw(SATP, 0) != OK || csrr(SATP) != 0)
        return 2;
    if (run(U, peek, page) != OK || last.a0 != 0xba5e)
        return 3;
    return run(S, peek, page) == OK && last.a0 == 0xba5e ? 0 : 4;
}

// Translation, permissions, U and SUM, MXR, superpages, address and PTE checks.
// supervisor.adoc: sv39 (Sv39_va_signext, Sv39_pte_future_rsv, Sv39_page_sizes, Sv39_superpage_align_fault), sv32algorithm,
// satp_mode_op_unsupported; machine.adoc: mstatus_tvm_op
PROBE(Sv39)
{
    if (!paging(S))
        return 1;
    ulong off = 0x128, *cell = (ulong *)(page + off), va = map(3, PTE(page, RW_AD)) + off;
    *cell = 0x1234;
    if (run(S, peek, va) != OK || last.a0 != 0x1234 || run(S, poke, va) != OK || *cell != 0x55)
        return 2;
    map(3, 0);
    if (run(S, peek, va) != LOAD_PAGE || last.tval != va || run(S, poke, va) != STORE_PAGE || last.tval != va ||
        run(S, (func)va, 0) != FETCH_PAGE || last.tval != va)
        return 3;
    // R, W, X
    map(3, PTE(page, PV | PR | PA | PD));
    if (run(S, peek, va) != OK || run(S, poke, va) != STORE_PAGE)
        return 4;
    ulong code = map_code(4, nop, PV | PX | PA);
    if (run(S, (func)code, 77) != OK || last.a0 != 77 || run(S, peek, code & ~7ul) != LOAD_PAGE)
        return 5;
    csrs(MSTATUS, ST_MXR);
    if (run(S, peek, code & ~7ul) != OK)
        return 6;
    csrc(MSTATUS, ST_MXR);
    map_code(4, nop, PV | PR | PA);
    if (run(S, (func)code, 0) != FETCH_PAGE)
        return 7;
    map(3, PTE(page, PV | PW | PX | PA | PD));
    if (run(S, peek, va) != LOAD_PAGE)
        return 8;
    // U
    if (run_va(U, peek, map(3, PTE(page, RW_AD)) + off) != LOAD_PAGE)
        return 9;
    map(3, PTE(page, RW_AD | PU));
    if (run_va(U, peek, va) != OK || last.a0 != 0x55 || run(S, peek, va) != LOAD_PAGE)
        return 10;
    csrs(MSTATUS, ST_SUM);
    if (run(S, peek, va) != OK || run(S, (func)map_code(4, nop, RWX_AD | PU), 0) != FETCH_PAGE)
        return 11;
    csrc(MSTATUS, ST_SUM);
    // 2 MiB page in the table above leaf, and one that is not aligned
    ulong *mid = (ulong *)(root[TEST_VA >> 30] >> 10 << 12), big = 0x200000;
    mid[1] = PTE((ulong)page & -big, RW_AD);
    fence();
    if (run(S, peek, TEST_VA + big + ((ulong)cell & (big - 1))) != OK || last.a0 != 0x55)
        return 12;
    mid[1] = PTE(((ulong)page & -big) + PAGE, RW_AD);
    fence();
    if (run(S, peek, TEST_VA + big) != LOAD_PAGE)
        return 13;
    // bits 63 to 39 are copies of bit 38
    root[511] = root[2];
    map(3, PTE(page, RW_AD));
    if (run(S, peek, (ulong)cell - 0x80000000ul - 0x40000000ul) != OK || last.a0 != 0x55)
        return 14;
    if (run(S, peek, va | BIT(39)) != LOAD_PAGE || run(S, peek, va | BIT(63)) != LOAD_PAGE)
        return 15;
    // a reserved bit, a table PTE in the last level, and reserved bits in a table PTE
    map(3, PTE(page, RW_AD) | BIT(54));
    if (run(S, peek, va) != LOAD_PAGE)
        return 16;
    map(3, PTE(page, PV));
    if (run(S, peek, va) != LOAD_PAGE)
        return 16;
    for (int i = 0; i < 3; i++) {
        mid[0] = PTE(leaf, PV) | (i == 1 ? BIT(54) : i == 2 ? PU : 0);
        map(3, PTE(page, RW_AD));
        if (run(S, peek, va) != (i ? LOAD_PAGE : OK))
            return 17;
    }
    ulong satp = csrr(SATP);
    csrw(SATP, 12ul << 60 | 1);  // a reserved mode: the whole write has no effect
    if (csrr(SATP) != satp || run(S, CSRR(SATP), 0) != OK || last.a0 != satp)
        return 18;
    csrs(MSTATUS, ST_TVM);
    return run(S, CSRR(SATP), 0) == ILLEGAL && run(S, INSN(0x12000073), 0) == ILLEGAL ? 0 : 19;  // sfence.vma
}

// A fourth level, 48-bit addresses, 512 GiB pages. supervisor.adoc: sv48 (Sv48_va_signext, Sv48_levels, Sv48_page_sizes, Sv48_superpage_align_fault)
PROBE(Sv48)
{
    if (!paging(S))
        return 1;
    ulong satp = satp_for(4), va = 5ul << 39 | TEST_VA | 3 * PAGE | 0x40;
    csrw(SATP, satp);
    if (csrr(SATP) != satp)
        return 2;
    *(ulong *)(page + 0x40) = 0x4848;
    root4[5] = root4[256 + 5] = root4[511] = PTE(root, PV);
    root4[6] = PTE(0, RW_AD);
    root4[7] = PTE(1ul << 30, RW_AD);
    map(3, PTE(page, RW_AD));
    if (run(S, peek, va) != OK || last.a0 != 0x4848)
        return 3;
    if (run(S, peek, -1ul << 39 | (va & (BIT(39) - 1))) != OK || last.a0 != 0x4848)
        return 4;
    if (run(S, peek, 6ul << 39 | (ulong)(page + 0x40)) != OK || last.a0 != 0x4848)
        return 5;
    if (run(S, peek, 7ul << 39 | (ulong)(page + 0x40)) != LOAD_PAGE)
        return 6;
    if (run(S, peek, va | BIT(48)) != LOAD_PAGE || run(S, peek, va | BIT(47)) != LOAD_PAGE || run(S, peek, -BIT(47) | va) != OK)
        return 7;
    root4[5] = 0;
    fence();
    return run(S, peek, va) == LOAD_PAGE ? 0 : 8;
}

// Page fault when A is clear, or D for a store; the PTE stays as it is. With H also the G-stage.
// supervisor.adoc: Svade_access_ad_bit_clear
// With Svadu the same holds while menvcfg.ADUE is 0 (its reset value here). svadu.adoc: Svadu_disabled_hw_update_falls_back_to_Svade
PROBE(Svade)
{
    if (!paging(S))
        return 1;
    ulong pte = PTE(page, PV | PR | PW), va = map(3, pte);
    if (run(S, peek, va) != LOAD_PAGE || last.tval != va || run(S, poke, va) != STORE_PAGE || leaf[3] != pte)
        return 2;
    pte |= PA;
    map(3, pte);
    if (run(S, peek, va) != OK || run(S, poke, va) != STORE_PAGE || last.tval != va || leaf[3] != pte)
        return 3;
    map(3, pte | PD);
    if (run(S, poke, va) != OK)
        return 4;
    ulong code = map_code(4, nop, PV | PR | PX);
    if (run(S, (func)code, 0) != FETCH_PAGE || last.tval != code)
        return 5;
    map_code(4, nop, PV | PR | PX | PA);
    if (run(S, (func)code, 0) != OK)
        return 6;
    if (!HAS_H)
        return 0;
    csrw(SATP, 0);
    map_guest(RWX_AD | PU);
    pte = PTE(page, PV | PR | PW | PU);
    map(3, pte);
    if (run(VS, peek, va) != GUEST_LOAD || run(VS, poke, va) != GUEST_STORE || leaf[3] != pte)
        return 7;
    map(3, pte | PA);
    return run(VS, peek, va) == OK && run(VS, poke, va) == GUEST_STORE && leaf[3] == (pte | PA) ? 0 : 8;
}

static int hardware_ad(int mode)
{
    if (!paging(mode))
        return 1;
    if (!env(mode, ENV_ADUE, ENV_ADUE))
        return 2;
    ulong pte = PTE(page, PV | PR | PW), va = map(3, pte);
    if (run(mode, peek, va) != OK || leaf[3] != (pte | PA))
        return 3;
    if (run(mode, poke, va) != OK || leaf[3] != (pte | PA | PD))
        return 4;
    map(3, pte);
    if (run(mode, poke, va) != OK || leaf[3] != (pte | PA | PD))
        return 5;
    pte = PTE(page, PV | PR);
    map(3, pte);
    if (run(mode, poke, va) != STORE_PAGE || (leaf[3] | PA) != (pte | PA))
        return 6;
    ulong code = map_code(4, nop, PV | PX);
    if (run(mode, (func)code, 0) != OK || (leaf[4] & (PA | PD)) != PA)
        return 7;
    env(mode, ENV_ADUE, 0);
    map(3, PTE(page, PV | PR | PW));
    if (run(mode, peek, va) != LOAD_PAGE || (leaf[3] & PA))
        return 8;
    return 0;
}

// menvcfg.ADUE = 1: the hart sets A, and D for a store, and only those. With H also the G-stage, and henvcfg.ADUE for the VS-stage.
// svadu.adoc; supervisor.adoc: translation, sv32algorithm step 9; machine.adoc: menvcfg_adue_op, menvcfg_adue_henvcfg_adue_rdonly0
PROBE(Svadu)
{
    int r = hardware_ad(S);
    if (r || !HAS_H)
        return r;
    if (env(VS, ENV_ADUE, ENV_ADUE))
        return 10;  // menvcfg.ADUE is 0 now
    csrs(MENVCFG, ENV_ADUE);
    if ((r = hardware_ad(VS)))
        return 20 + r;
    csrw(VSATP, 0);
    map_guest(RWX_AD | PU);
    ulong pte = PTE(page, PV | PR | PW | PU), va = map(3, pte);
    if (run(VS, peek, va) != OK || leaf[3] != (pte | PA))
        return 30;
    return run(VS, poke, va) == OK && leaf[3] == (pte | PA | PD) ? 0 : 31;
}

// Needed between accesses to one address with different cacheability. Without Zicbom it traps, and that is all we can do.
// svpbmt.adoc: Svpbmt_cacheable_aliasing_fence_flush_fence_required
static void flush(void *a)
{
    TRY(ARCH("zicbom", "fence iorw, iorw\n cbo.flush (%[a])\n fence iorw, iorw"), OUT(), IN([a] "r"(a)));
}

static int memory_types(int mode)
{
    if (!paging(mode))
        return 1;
    if (!env(mode, ENV_PBMTE, 0) || !env(mode, ENV_PBMTE, ENV_PBMTE))
        return 2;
    ulong va = TEST_VA + 3 * PAGE;
    for (ulong type = 1; type <= 2; type++) {
        *(ulong *)page = 0x9b00 + type;
        flush(page);
        map(3, PTE(page, RW_AD) | type << 61);
        if (run(mode, peek, va) != OK || last.a0 != 0x9b00 + type || run(mode, poke, va) != OK)
            return 2 + type;
        flush(page);
        if (*(ulong *)page != 0x55)
            return 2 + type;
    }
    map(3, PTE(page, RW_AD) | 3ul << 61);
    if (run(mode, peek, va) != LOAD_PAGE)
        return 5;
    map(3, PTE(page, RW_AD));
    ulong table = root[TEST_VA >> 30];
    root[TEST_VA >> 30] = table | 1ul << 61;
    fence();
    if (run(mode, peek, va) != LOAD_PAGE)
        return 6;
    root[TEST_VA >> 30] = table;
    map(3, PTE(page, RW_AD) | 1ul << 61);
    env(mode, ENV_PBMTE, 0);
    fence();
    return run(mode, peek, va) == LOAD_PAGE ? 0 : 7;
}

// PBMT values 1 (NC) and 2 (IO) are accepted while PBMTE is 1, 3 and any value in a table PTE are not. Whether an access is
// really uncached cannot be seen by one hart. svpbmt.adoc: Svpbmt_enc_tbl, Svpbmt_leaf_pte_pbmt_reserved_3_fault,
// Svpbmt_nonleaf_pte_pbmt_must_be_zero, Svpbmt_hgatp_stage_override_rule; machine.adoc: menvcfg_pbmte_op
PROBE(Svpbmt)
{
    int r = memory_types(S);
    if (r || !HAS_H)
        return r;
    csrs(MENVCFG, ENV_PBMTE);
    if ((r = memory_types(VS)))
        return 20 + r;
    csrw(VSATP, 0);
    map_guest(RWX_AD | PU);
    *(ulong *)page = 0x9b9b;
    flush(page);
    ulong va = map(3, PTE(page, RW_AD | PU) | 1ul << 61);
    if (run(VS, peek, va) != OK || last.a0 != 0x9b9b)
        return 30;
    csrc(MENVCFG, ENV_PBMTE);
    fence();
    return run(VS, peek, va) == GUEST_LOAD ? 0 : 31;
}

static ulong hlv(ulong a)
{
    asm volatile(ARCH("h", "hlv.d %0, (%0)") : "+r"(a) :: "memory");
    return a;
}

// HLV.D in M-mode: the value, or the cause of the trap
static ulong try_hlv(ulong a)
{
    ulong v, c = TRY(ARCH("h", "hlv.d %[v], (%[a])"), OUT([v] "=&r"(v)), IN([a] "r"(a)));
    return c == OK ? v : c;
}

// Load, change the PTE to page2, invalidate, load again, all without leaving S-mode
#define SWAP_PAGE(name, insn) \
static ulong name(ulong va) \
{ \
    ulong first = peek(va); \
    leaf[(va - TEST_VA) / PAGE] = PTE(page2, RW_AD); \
    asm volatile(ARCH("svinval", "sfence.w.inval\n" insn "\n sfence.inval.ir") :: "r"(va), "r"(0ul) : "memory"); \
    return first << 8 | peek(va); \
}
SWAP_PAGE(swap_all, "sinval.vma x0, x0")
SWAP_PAGE(swap_va, "sinval.vma %0, x0")
SWAP_PAGE(swap_asid, "sinval.vma x0, %1")
SWAP_PAGE(swap_va_asid, "sinval.vma %0, %1")

// The sequence works like SFENCE.VMA; who may execute the parts. svinval.adoc: Svinval_sequence_*, Svinval_illegal_instruction_u_mode,
// Svinval_illegal_instruction_tvm, Svinval_sfence_w_inval_*, Svinval_virtual_instruction_*
PROBE(Svinval)
{
    static const func swap[] = {swap_all, swap_va, swap_asid, swap_va_asid};
    func sinval = INSN(0x16000073), w_inval = INSN(0x18000073), inval_ir = INSN(0x18100073);
    func hinval_vvma = INSN(0x26000073), hinval_gvma = INSN(0x66000073);
    if (run(S, sinval, 0) != OK)
        return 1;
    int sv39 = paging(S);
    *(ulong *)page = 0x11;
    *(ulong *)page2 = 0x22;
    for (int i = 0; i < 4 && sv39; i++)
        if (run(S, swap[i], map(3, PTE(page, RW_AD))) != OK || last.a0 != 0x1122)
            return 2 + i;
    csrw(SATP, 0);
    if (run(U, sinval, 0) != ILLEGAL || run(U, w_inval, 0) != ILLEGAL || run(U, inval_ir, 0) != ILLEGAL)
        return 6;
    csrs(MSTATUS, ST_TVM);  // read-only 0 without paging
    if (sv39 && (run(S, sinval, 0) != ILLEGAL || run(S, w_inval, 0) != OK || run(S, inval_ir, 0) != OK))
        return 7;
    if (!HAS_H)
        return 0;
    if (run(S, hinval_gvma, 0) != ILLEGAL || run(S, hinval_vvma, 0) != OK)
        return 8;
    csrc(MSTATUS, ST_TVM);
    if (run(S, hinval_gvma, 0) != OK || run(U, hinval_gvma, 0) != ILLEGAL || run(U, hinval_vvma, 0) != ILLEGAL)
        return 9;
    if (run(VS, hinval_gvma, 0) != VIRTUAL_INSN || run(VS, hinval_vvma, 0) != VIRTUAL_INSN || run(VU, sinval, 0) != VIRTUAL_INSN ||
        run(VU, w_inval, 0) != VIRTUAL_INSN || run(VU, inval_ir, 0) != VIRTUAL_INSN)
        return 10;
    if (run(VS, sinval, 0) != OK)
        return 11;
    csrs(HSTATUS, BIT(20));  // VTVM
    if (run(VS, sinval, 0) != VIRTUAL_INSN || run(VS, w_inval, 0) != OK || run(VS, inval_ir, 0) != OK)
        return 12;
    // Effect on the VS-stage and on the G-stage. With HLV from M-mode: a change of V alone empties the TLB of QEMU.
    csrw(HSTATUS, BIT(8));  // SPVP: as if in VS-mode
    for (int g = 0; g < 2; g++) {
        paging(VS);
        if (g) {
            csrw(VSATP, 0);
            map_guest(RWX_AD | PU);
        }
        *(ulong *)page = 0x111;
        *(ulong *)(page + PAGE) = 0x222;
        ulong va = map(3, PTE(page, RW_AD | (g ? PU : 0)));
        if (try_hlv(va) != 0x111)
            return 13 + g;
        leaf[3] = PTE(page + PAGE, RW_AD | (g ? PU : 0));
        if (g)
            asm volatile(ARCH("svinval", ".option arch, +h\n sfence.w.inval\n hinval.gvma x0, x0\n sfence.inval.ir") ::: "memory");
        else
            asm volatile(ARCH("svinval", ".option arch, +h\n sfence.w.inval\n hinval.vvma x0, x0\n sfence.inval.ir") ::: "memory");
        if (try_hlv(va) != 0x222)
            return 15 + g;
    }
    return 0;
}

// 64 KiB from one PTE that is repeated 16 times; the other encodings are reserved. svnapot.adoc: Svnapot_enc_tbl,
// Svnapot_valid_encoding_ppn_subst, Svnapot_reserved_encoding_fault, Svnapot_hyp_gstage
PROBE(Svnapot)
{
#define NAPOT(size) (PTE(page + (size) / 2, RW_AD) | BIT(63))
    if (!paging(S))
        return 1;
    for (int i = 0; i < 16; i++) {
        *(ulong *)(page + i * PAGE) = 0x6400 + i;
        leaf[16 + i] = NAPOT(0x10000);
    }
    fence();
    for (int i = 0; i < 16; i++)
        if (run(S, peek, TEST_VA + (16 + i) * PAGE) != OK || last.a0 != 0x6400ul + i)
            return 2;
    if (run(S, poke, TEST_VA + 21 * PAGE) != OK || *(ulong *)(page + 5 * PAGE) != 0x55)
        return 3;
    ulong va = map(3, NAPOT(0x8000));
    if (run(S, peek, va) != LOAD_PAGE)
        return 4;
    map(3, PTE(page, RW_AD) | BIT(63));
    if (run(S, peek, va) != LOAD_PAGE)
        return 5;
    ulong *mid = (ulong *)(root[TEST_VA >> 30] >> 10 << 12);
    mid[1] = PTE(0x80000000ul, RW_AD) | BIT(63);  // not in a 2 MiB page, whatever the PPN
    fence();
    if (run(S, peek, TEST_VA + 0x200000) != LOAD_PAGE)
        return 6;
    if (!HAS_H)
        return 0;
    csrw(SATP, 0);
    map_guest(RWX_AD | PU);
    for (int i = 0; i < 16; i++)
        leaf[16 + i] |= PU;
    fence();
    return run(VS, peek, TEST_VA + 25 * PAGE) == OK && last.a0 == 0x6409 ? 0 : 7;
}

// A PTE that becomes valid is seen without any fence after a bounded time. svvptc.adoc: Svvptc_explicit_stores_update_valid_bit
// A hart that never keeps invalid PTEs, like both simulators, cannot do otherwise.
PROBE(Svvptc)
{
    if (!paging(S))
        return 1;
    ulong va = map(3, 0), table = root[TEST_VA >> 30];
    *(ulong *)page = 0x7e7c;
    for (int level = 0; level < 2; level++) {
        if (run(S, peek, va) != LOAD_PAGE)
            return 2;
        if (level == 0)
            leaf[3] = PTE(page, RW_AD);
        else
            root[TEST_VA >> 30] = table;
        int tries = 100000;
        while (run(S, peek, va) != OK)
            if (!--tries)
                return 3 + level;
        if (last.a0 != 0x7e7c)
            return 5;
        root[TEST_VA >> 30] = 0;
        fence();
    }
    return 0;
}

// PTE bits 60 and 59 are ignored, in leaf and table PTEs and in the G-stage; without the extension they are reserved.
// svrsw60t59b.adoc: Svrsw60t59b_reserved_bits_60_59, Svrsw60t59b_H_g_stage_reserved_bits
PROBE(Svrsw60t59b)
{
    if (!paging(S))
        return 1;
    *(ulong *)page = 0x6059;
    for (ulong bits = 1; bits < 4; bits++) {
        ulong pte = PTE(page, RW_AD) | bits << 59;
        if (run(S, peek, map(3, pte)) != OK || last.a0 != 0x6059 || leaf[3] != pte)
            return 2;
    }
    root[TEST_VA >> 30] |= 3ul << 59;
    fence();
    if (run(S, peek, TEST_VA + 3 * PAGE) != OK)
        return 3;
    if (!HAS_H)
        return 0;
    ulong *g = map_guest(RWX_AD | PU);
    g[2] |= 3ul << 59;
    hfence();
    return run(VS, peek, page) == OK && last.a0 == 0x6059 ? 0 : 4;
}

// Page tables work wherever they are in main memory, and the walk sees what was just stored. ssccptr.adoc: Ssccptr_memory_pte_reads
PROBE(Ssccptr)
{
    if (!paging(S))
        return 1;
    *(ulong *)page = 0xcc;
    for (int at = 0; at <= 13; at++) {
        ulong *t = (ulong *)(page2 + at * PAGE);
        __builtin_memset(t, 0, 3 * PAGE);
        t[2] = PTE(0x80000000ul, RWX_AD);
        t[TEST_VA >> 30] = PTE(t + 512, PV);
        t[512] = PTE(t + 1024, PV);
        t[1024 + at] = PTE(page, RW_AD);
        csrw(SATP, 8ul << 60 | (ulong)t >> 12);
        fence();
        if (run(S, peek, TEST_VA + at * PAGE) != OK || last.a0 != 0xcc)
            return 2;
        t[1024 + at] = 0;
        fence();
        if (run(S, peek, TEST_VA + at * PAGE) != LOAD_PAGE)
            return 3;
    }
    return 0;
}

// csrr a0, hpmcounter<n>; ret, for n = 0 to 31
extern const u32 read_counter[][2];
asm(".pushsection .text\n .balign 8\nread_counter:\n .set n, 0\n .rept 32\n .word 0xc0002573 | n << 20, 0x8067\n .set n, n + 1\n .endr\n .popsection");

// Every hpmcounter that is not read-only zero can be opened to U-mode in scounteren, and only there.
// sscounterenw.adoc: Sscounterenw_hpmcounter_scounteren; supervisor.adoc: scounteren_op
PROBE(Sscounterenw)
{
    ulong there = 0;
#define X(n) if (try_csrw(0xb00 + n, ~0ul) == OK) { there |= (ulong)(csrr(0xb00 + n) != 0) << n; csrw(0xb00 + n, 0); }
    X(3) X(4) X(5) X(6) X(7) X(8) X(9) X(10) X(11) X(12) X(13) X(14) X(15) X(16) X(17) X(18) X(19) X(20) X(21) X(22)
    X(23) X(24) X(25) X(26) X(27) X(28) X(29) X(30) X(31)
#undef X
    if (!there)
        return 1;  // nothing to see
    if (try_csrw(SCOUNTEREN, there) != OK || (csrr(SCOUNTEREN) & there) != there)
        return 2;
    csrw(MCOUNTEREN, ~0ul);
    for (int n = 3; n < 32; n++) {
        if (!(there >> n & 1))
            continue;
        csrw(SCOUNTEREN, BIT(n));
        if (run(U, (func)read_counter[n], 0) != OK)
            return 3;
        csrw(SCOUNTEREN, there & ~BIT(n));
        if (run(U, (func)read_counter[n], 0) != ILLEGAL)
            return 4;
    }
    return 0;
}

static ulong store_misaligned(ulong a)
{
    asm volatile("sd zero, 0(%0)" :: "r"(a) : "memory");
    return 0;
}

static ulong load_reserved(ulong a)
{
    asm volatile(ARCH("zalrsc", "lr.d %0, (%0)") : "+r"(a) :: "memory");
    return a;
}

static ulong atomic_add(ulong a)
{
    asm volatile(ARCH("zaamo", "amoadd.d %0, zero, (%0)") : "+r"(a) :: "memory");
    return a;
}

static ulong trapped(ulong result, ulong cause, ulong tval)
{
    return result == S_TRAP && strap.cause == cause && strap.tval == tval;
}

// stval for every cause of the text that one hart can produce, from S- and U-mode. sstvala.adoc: Sstvala_stval_faulting_vaddr,
// Sstvala_stval_faulting_instruction; supervisor.adoc: stval_op_load_store_fault, stval_faulting_address_variable_instr
// Left out: a misaligned fetch, which exists only without C. (misa.C must not be cleared to get one: in Spike any write
// to misa turns on Zfh, Zcmp and more for the rest of the run, misa_csr_t::unlogged_write.)
PROBE(Sstvala)
{
    if (!delegate(0x40b0ff))
        return 1;
    if (!trapped(run(S, peek, NOWHERE), LOAD_FAULT, NOWHERE) || !trapped(run(S, poke, NOWHERE), STORE_FAULT, NOWHERE) ||
        !trapped(run(S, (func)NOWHERE, 0), FETCH_FAULT, NOWHERE) || !trapped(run(U, CSRR(SATP), 0), ILLEGAL, CSRR_A0(SATP)))
        return 1;
    int sv39 = paging(S);
    for (int mode = U; mode <= S && sv39; mode++) {
        ulong u = mode == U ? PU : 0, step = mode * 20;
        ulong va = map(3, 0) + 0x120;
        if (!trapped(run_va(mode, peek, va), LOAD_PAGE, va) || !trapped(run_va(mode, poke, va), STORE_PAGE, va) ||
            !trapped(run_va(mode, (func)(va - (mode == U ? USER_OFFSET : 0)), 0), FETCH_PAGE, va))
            return step + 2;
        map(3, PTE(NOWHERE, RWX_AD | u));
        if (!trapped(run_va(mode, peek, va), LOAD_FAULT, va) || !trapped(run_va(mode, poke, va), STORE_FAULT, va) ||
            !trapped(run_va(mode, (func)(va - (mode == U ? USER_OFFSET : 0)), 0), FETCH_FAULT, va))
            return step + 3;
        // misaligned across 16 bytes: LR traps, as address-misaligned or access fault; AMO may be done by a hart that supports it
        map(3, PTE(page, RWX_AD | u));
        va += 12;
        ulong r = run_va(mode, load_reserved, va);
        if (r != S_TRAP || (strap.cause != ILLEGAL &&
            ((strap.cause != MISALIGNED_LOAD && strap.cause != LOAD_FAULT) || strap.tval != va)))
            return step + 4;
        r = run_va(mode, atomic_add, va);
        if (r != OK && (r != S_TRAP || (strap.cause != ILLEGAL &&
            ((strap.cause != MISALIGNED_STORE && strap.cause != STORE_FAULT) || strap.tval != va))))
            return step + 5;
        // the second half on a page that is not there
        va = map(4, 0);
        r = run_va(mode, peek, va - 4);
        if (!trapped(r, LOAD_PAGE, va) && !trapped(r, MISALIGNED_LOAD, va - 4))
            return step + 6;
        r = run_va(mode, store_misaligned, va - 4);
        if (!trapped(r, STORE_PAGE, va) && !trapped(r, MISALIGNED_STORE, va - 4))
            return step + 7;
        if (HAS_C) {
            *(unsigned short *)(page + PAGE - 2) = 0x0013;  // half a nop
            TRY(ARCH("zifencei", "fence.i"), OUT(), IN());
            r = run_va(mode, (func)(va - 2 - (mode == U ? USER_OFFSET : 0)), 0);
            if (!trapped(r, FETCH_PAGE, va) || strap.epc != va - 2)
                return step + 8;
            if (!trapped(run_va(mode, INSN(0x8002), 0), ILLEGAL, 0x8002))  // c.jr x0, reserved
                return step + 9;
        }
        if (!trapped(run_va(mode, CSRR(MSTATUS), 0), ILLEGAL, CSRR_A0(MSTATUS)))
            return step + 10;
        if (run_va(mode, INSN(0x00100073), 0) != S_TRAP || strap.cause != BREAKPOINT || (strap.tval && strap.tval != strap.epc))
            return step + 11;
    }
    csrw(SATP, 0);
    if (HAS_H && !trapped(run(VS, CSRR(HSTATUS), 0), VIRTUAL_INSN, CSRR_A0(HSTATUS)))
        return 40;
    // address breakpoints, when there is a trigger of type mcontrol6. U-mode, because S-mode with SIE = 0 may ignore it.
    static const struct { ulong bit; func f; } hit[] = {{1, peek}, {2, poke}, {4, nop}};
    if (try_csrw(TSELECT, 0) != OK)
        return 0;
    for (int i = 0; i < 3; i++) {
        ulong a = hit[i].bit == 4 ? (ulong)nop : (ulong)page + 0x80;
        if (try_csrw(TDATA1, 0) != OK || try_csrw(TDATA2, a) != OK || try_csrw(TDATA1, 6ul << 60 | 8 | hit[i].bit) != OK ||
            csrr(TDATA1) >> 60 != 6)
            return 0;
        ulong r = run(U, hit[i].f, a);
        csrw(TDATA1, 6ul << 60);  // off; QEMU ignores a write of 0 (tdata_csr_write), and the trigger would hit later probes
        if (!trapped(r, BREAKPOINT, a))
            return 41 + i;
    }
    return 0;
}

// 32 vectors, one instruction each, that tell which one was used
extern const u32 vectors[];
static volatile ulong vector_used;
asm(".pushsection .text\n .balign 128\nvectors:\n .rept 32\n jal t0, 1f\n .endr\n"
    "1: la t1, vector_used\n sd t0, 0(t1)\n j s_trap\n .popsection");

// Direct mode with any four-byte-aligned base; exceptions and interrupts go to the base.
// sstvecd.adoc: Sstvecd_stvec_mode_direct, Sstvecd_stvec_base_aligned_address; supervisor.adoc: stvec_mode_enc
PROBE(Sstvecd)
{
    if (run(S, nop, 0) != OK)
        return 1;
    csrw(MEDELEG, BIT(ILLEGAL));
    csrw(MIDELEG, 2);
    for (int i = 0; i < 16; i++) {
        if (!FIELD(STVEC, ~0ul, &vectors[i]))
            return 2;
        if (run(U, CSRR(SSTATUS), 0) != S_TRAP || vector_used != (ulong)&vectors[i + 1])
            return 3;
        if (run(S, raise_ssip, ST_SIE) != S_TRAP || strap.cause != (INTERRUPT | 1) || vector_used != (ulong)&vectors[i + 1])
            return 4;
    }
    if (paging(S)) {  // all of these are valid virtual addresses
        for (int i = 2; i < 38; i++)
            if (!FIELD(STVEC, ~0ul, BIT(i)) || !FIELD(STVEC, ~0ul, -BIT(i)))
                return 5;
    }
    return 0;
}

static ulong shift_40(ulong x)
{
    asm volatile("slli %0, %0, 40\n addi %0, %0, 1" : "+r"(x));
    return x;
}

// sstatus.UXL holds 2 and U-mode has 64-bit registers and addresses. ssu64xl.adoc: Ssu64xl_uxl_sstatus; supervisor.adoc: sstatus_uxl
PROBE(Ssu64xl)
{
    if (!FIELD(SSTATUS, ST_UXL, 2ul << 32))
        return 1;
    if (run(U, shift_40, 3) != OK || last.a0 != (3ul << 40 | 1))
        return 2;
    return run(U, peek, page) == OK && run(U, peek, NOWHERE | (ulong)page) == LOAD_FAULT ? 0 : 3;  // bits above 31 matter
}

// A PMP entry has to match all bytes of an access, also when it is in the middle of it. machine.adoc norm:pmp_full_match_required
PROBE_PART(Sm, pmp_inside)
{
    csrw(0x3b0, (ulong)(page + 4) >> 2);
    csrw(0x3b1, ~0ul);
    csrw(0x3a0, 0x1f10);  // four bytes without permissions, everything else is allowed
    ulong c = run(S, peek, page + 1);
    return c == NO_MODE || c == LOAD_FAULT || c == MISALIGNED_LOAD ? 0 : 1;
}

static ulong write_stimecmp(ulong v)
{
    csrw(STIMECMP, v);
    return csrr(STIMECMP);
}

// STI at once, with SIE set
static ulong timer_interrupt(ulong v)
{
    csrc(SSTATUS, ST_SIE);
    csrs(SIE, BIT(5));
    csrw(STIMECMP, v);
    csrs(SSTATUS, ST_SIE);
    for (int i = 0; i < 100000; i++)
        asm volatile("nop");
    return 0;
}

// The bit in mip gets this value, not necessarily at once
static int mip_becomes(int bit, ulong v)
{
    for (int i = 0; i < 1000000; i++)
        if ((csrr(MIP) >> bit & 1) == v)
            return 1;
    return 0;
}

// stimecmp makes STIP; menvcfg.STCE and mcounteren.TM open it to S-mode. supervisor.adoc: stimecmp (mip_sip_stip_op), sip_stip_sie_stie;
// machine.adoc: menvcfg_stce_*, mcounteren_tm_clr, mip_stip_stimecmp_acc; hypervisor.adoc: hip_vstip_op, henvcfg_stce_zero_op
PROBE(Sstc)
{
    if (!FIELD(MENVCFG, ENV_STCE, ENV_STCE))
        return 1;
    csrw(STIMECMP, ~0ul);
    if (!mip_becomes(5, 0))
        return 2;
    csrw(STIMECMP, 0);
    if (!mip_becomes(5, 1))
        return 3;
    csrc(MIP, BIT(5));
    if (!(csrr(MIP) & BIT(5)))
        return 4;
    if (run(S, write_stimecmp, 9) != ILLEGAL)
        return 5;
    csrw(MCOUNTEREN, 2);
    if (run(S, write_stimecmp, -9ul) != OK || last.a0 != -9ul || !mip_becomes(5, 0) || run(U, write_stimecmp, 9) != ILLEGAL)
        return 6;
    csrw(MIDELEG, BIT(5));
    csrw(STVEC, s_trap);
    if (run(S, timer_interrupt, ~0ul) != OK)
        return 7;
    if (run(S, timer_interrupt, 0) != S_TRAP || strap.cause != (INTERRUPT | 5))
        return 8;
    ulong now;
    if (try_csrr(0xc01, now) == OK) {  // a moment in the future; not earlier than that
        ulong then = now + 1000;
        csrw(STIMECMP, then);
        while (!(csrr(MIP) & BIT(5)))
            if (csrr(0xc01) > then + 10000000)
                return 9;
        if (csrr(0xc01) < then)
            return 10;
    }
    csrc(MENVCFG, ENV_STCE);
    if (run(S, write_stimecmp, 0) != ILLEGAL)
        return 11;
    csrs(MIP, BIT(5));  // writable again
    if (!mip_becomes(5, 1))
        return 12;
    csrc(MIP, BIT(5));
    if (!mip_becomes(5, 0))
        return 13;
    if (!HAS_H)
        return 0;
    if (env(VS, ENV_STCE, ENV_STCE))
        return 14;  // read-only zero while it is 0 in menvcfg
    csrs(MENVCFG, ENV_STCE);
    csrw(STIMECMP, ~0ul);
    csrw(HCOUNTEREN, 2);
    if (run(VS, write_stimecmp, 0) != VIRTUAL_INSN)
        return 15;
    if (!env(VS, ENV_STCE, ENV_STCE))
        return 16;
    if (run(VS, write_stimecmp, 0) != OK || csrr(VSTIMECMP) != 0 || csrr(STIMECMP) != ~0ul || !mip_becomes(6, 1) || !(csrr(HIP) & BIT(6)))
        return 17;
    if (run(VS, write_stimecmp, 3ul << 62) != OK || !mip_becomes(6, 0))
        return 18;
    csrw(HTIMEDELTA, 3ul << 62);  // the comparison is with time + htimedelta
    if (!mip_becomes(6, 1))
        return 19;
    csrw(HTIMEDELTA, 0);
    return mip_becomes(6, 0) ? 0 : 20;
}

static ulong lcofi(ulong sie)
{
    csrc(SSTATUS, ST_SIE);
    csrs(SIE, BIT(13));
    csrs(SIP, BIT(13));
    csrs(SSTATUS, sie);
    asm volatile("nop\n nop");
    ulong r = csrr(SIP);
    csrc(SIP, BIT(13));
    return r & ~csrr(SIP);
}

// Counter 3 with event 1. Which event that is belongs to the implementation: cycles in QEMU, "slt x0" in Spike.
static ulong busy(ulong n)
{
    while (n--)
        asm volatile("slt x0, x0, x0");
    return 0;
}

static ulong counted(int mode, ulong inhibit)
{
    csrw(MHPMEVENT3, inhibit | 1);  // first, and read the counter before it changes: Sm:event_switch
    csrw(MHPMCOUNTER3, 0);
    if (mode == M)
        busy(10000);
    else
        run(mode, busy, 10000);
    return csrr(MHPMCOUNTER3);
}

#define OF BIT(63)
#define MINH BIT(62)
#define SINH BIT(61)
#define UINH BIT(60)
#define VSINH BIT(59)
#define VUINH BIT(58)

static int count_overflow(void)
{
    ulong all = MINH | SINH | UINH | (HAS_H ? VSINH | VUINH : 0);
    if (!FIELD(MHPMEVENT3, OF | all, OF | all) || !FIELD(MHPMEVENT3, OF | all, OF))
        return 1;
    if (csrr(SCOUNTOVF) != 8 || try_csrw(SCOUNTOVF, 0) != ILLEGAL)
        return 2;
    if (run(S, CSRR(SCOUNTOVF), 0) != OK || last.a0 != 0 || run(U, CSRR(SCOUNTOVF), 0) != ILLEGAL)
        return 3;
    csrw(MCOUNTEREN, 8);
    if (run(S, CSRR(SCOUNTOVF), 0) != OK || last.a0 != 8)
        return 4;
    if (HAS_H) {
        if (run(VS, CSRR(SCOUNTOVF), 0) != OK || last.a0 != 0)
            return 5;
        csrw(HCOUNTEREN, 8);
        if (run(VS, CSRR(SCOUNTOVF), 0) != OK || last.a0 != 8)
            return 6;
    }
    csrw(MHPMEVENT3, 0);
    if (csrr(SCOUNTOVF) != 0)
        return 7;
    // the interrupt, number 13, delegated; LCOFIP is writable in sip
    csrw(MIDELEG, BIT(13));
    csrw(STVEC, s_trap);
    if (run(S, lcofi, 0) != OK || last.a0 != BIT(13))
        return 8;
    if (run(S, lcofi, ST_SIE) != S_TRAP || strap.cause != (INTERRUPT | 13))
        return 9;
    csrc(MIP, BIT(13));
    // filters
    if (!counted(M, 0) || !counted(S, MINH) || !counted(U, MINH | SINH))
        return 10;
    if (counted(M, MINH) || counted(S, MINH | SINH) || counted(U, MINH | UINH))
        return 11;
    if (HAS_H && (!counted(VS, all & ~VSINH) || !counted(VU, all & ~VUINH) || counted(VS, MINH | VSINH) || counted(VU, MINH | VUINH)))
        return 12;
    // overflow sets OF and LCOFIP, but no interrupt while OF is set
    csrw(MHPMCOUNTER3, ~0ul);
    csrw(MHPMEVENT3, 1);
    for (int i = 0; !(csrr(MHPMEVENT3) & OF); i++) {
        if (i == 100000)
            return 13;
        busy(100);
    }
    if (!mip_becomes(13, 1) || csrr(SCOUNTOVF) != 8)
        return 14;
    csrc(MIP, BIT(13));
    csrw(MHPMCOUNTER3, ~0ul);
    busy(100000);
    if (csrr(MHPMCOUNTER3) > BIT(32) || (csrr(MIP) & BIT(13)))  // it has wrapped
        return 15;
    return 0;
}

// Overflow bits, scountovf, mode filters, interrupt 13. sscofpmf.adoc: mhpmevent_inh_op, mhpmevent_of_op, count_overflow_interrupt,
// scountovf_smode_read_access, scountovf_vsmode_read_access, lcofip_op; supervisor.adoc: sip_sie_Sscofpmf
PROBE(Sscofpmf)
{
    if (try_csrw(MHPMEVENT3, 0) != OK)
        return 20;
    ulong v;
    if (try_csrr(SCOUNTOVF, v) != OK)
        return 21;
    int r = count_overflow();
    csrw(MHPMEVENT3, 0);  // not reset between probes
    csrw(MHPMCOUNTER3, 0);
    return r;
}

// A counter keeps its value when its event changes to "no event". Where event 1 counts nothing this cannot fail.
// machine.adoc: mhpmevent_enc
PROBE_PART(Sm, event_switch)
{
    if (try_csrw(MHPMEVENT3, 1) != OK)
        return 0;
    csrw(MHPMCOUNTER3, 0);
    busy(1000);
    ulong before = csrr(MHPMCOUNTER3);
    csrw(MHPMEVENT3, 0);
    int kept = csrr(MHPMCOUNTER3) >= before;
    csrw(MHPMCOUNTER3, 0);  // not reset between probes
    return kept ? 0 : 1;
}

// PMLEN 7 for this mode: the upper 7 bits of the addresses of loads and stores do not matter
static int masking(int mode)
{
    ulong tag = 0x2aul << 57, u = (mode & 3) == U ? PU : 0, in = (mode & 3) == U ? USER_OFFSET : 0;
    ulong *cell = (ulong *)(page + 0x48);
    if (!env(mode, ENV_PMM, 0))
        return 1;
    // physical addresses: zeros instead of the 7 bits
    *cell = 0x7a6;
    if (run(mode, peek, (ulong)cell | tag) != LOAD_FAULT)
        return 2;
    if (!env(mode, ENV_PMM, 2ul << 32))
        return 3;
    if (run(mode, peek, (ulong)cell | tag) != OK || last.a0 != 0x7a6 || run(mode, poke, (ulong)cell | tag) != OK || *cell != 0x55)
        return 4;
    if (run(mode, peek, (ulong)cell | BIT(56)) != LOAD_FAULT)  // bit 56 still matters
        return 5;
    // virtual addresses: copies of bit 56
    if (!paging(mode))
        return 0;  // no Sv39
    ulong va = map(3, PTE(page, RW_AD | u)) + 0x48, high = -BIT(38) | va;
    root[256 + (TEST_VA >> 30)] = root[TEST_VA >> 30];
    fence();
    if (run_va(mode, peek, va | tag) != OK || last.a0 != 0x55 || run_va(mode, peek, high) != OK)
        return 7;
    if (run_va(mode, peek, high ^ tag) != OK || last.a0 != 0x55)
        return 8;
    if (run_va(mode, peek, va | BIT(56)) != LOAD_PAGE)
        return 9;
    if (mode == VS)
        csrs(VSSTATUS, ST_MXR);
    else
        csrs(MSTATUS, ST_MXR);
    if (run_va(mode, peek, va | tag) != LOAD_PAGE || run_va(mode, peek, va) != OK)
        return 10;
    if (mode == VS)
        csrc(VSSTATUS, ST_MXR);
    else
        csrc(MSTATUS, ST_MXR);
    ulong code = map_code(4, nop, RWX_AD | u) - in;
    if (run_va(mode, (func)code, 0) != OK || run_va(mode, (func)(code | tag), 0) != FETCH_PAGE)
        return 11;
    map(3, 0);
    if (run_va(mode, poke, va | tag) != STORE_PAGE || last.tval != va)  // xtval gets the transformed address
        return 12;
    map(3, PTE(page, RW_AD | u));
    env(mode, ENV_PMM, 0);
    return run_va(mode, peek, va | tag) == LOAD_PAGE ? 0 : 13;
}

// Load by M-mode with MPRV, as if in the mode given
static ulong peek_mprv(ulong mpp, ulong a)
{
    ulong r = 0;
    csrc(MSTATUS, ST_MPP);
    ulong c = TRY("csrs mstatus, %[m]\n ld %[r], 0(%[a])\n csrc mstatus, %[p]", OUT([r] "=&r"(r)),
                  IN([m] "r"(mpp | ST_MPRV), [p] "r"(ST_MPRV), [a] "r"(a)));
    csrc(MSTATUS, ST_MPRV);
    return c == OK ? r : c;
}

// U-mode, controlled by senvcfg.PMM: with S-mode that is Ssnpm. zpm.adoc: section Pointer Masking Extensions (Supm),
// pm_ignore_va, pm_ignore_pa, pm_not_apply_implicit, pm_mxr_exception, pm_csr_hw_apply; rva23.adoc: PMLEN 0 and 7
PROBE(Supm)
{
    return masking(U);
}

// The same, for U-mode only and also with MPRV; with H for VU-mode, for VS-mode by henvcfg.PMM, and for HLV (in U-mode by
// hstatus.HUPMM).
// zpm.adoc: ssnpm_definition, pm_per_mode_control, pm_mprv_spvp; supervisor.adoc: senvcfg_pmm_ssnpm; hypervisor.adoc: hstatus_hupmm_*
PROBE(Ssnpm)
{
    int r = masking(U);
    if (r)
        return r;
    ulong tagged = (ulong)page | 0x15ul << 57;
    csrw(SATP, 0);
    *(ulong *)page = 0x7a7;
    csrw(SENVCFG, 2ul << 32);
    if (run(U, peek, tagged) != OK || run(S, peek, tagged) != LOAD_FAULT)
        return 20;
    if (peek_mprv(ST_MPP_U, tagged) != 0x7a7 || peek_mprv(ST_MPP_S, tagged) != LOAD_FAULT)
        return 21;
    if (!HAS_H)
        return 0;
    if (run(VU, peek, tagged) != OK || last.a0 != 0x7a7 || run(VS, peek, tagged) != LOAD_FAULT)
        return 22;
    csrw(HSTATUS, BIT(9));  // HU; SPVP = 0
    if (run(U, hlv, tagged) != LOAD_FAULT)
        return 23;
    csrw(SENVCFG, 0);
    csrw(HSTATUS, BIT(9) | 2ul << 48);  // HUPMM
    if (run(U, hlv, tagged) != OK || last.a0 != 0x7a7)
        return 24;
    csrw(HSTATUS, 0);
    if ((r = masking(VS)))
        return 30 + r;
    csrw(VSATP, 0);
    csrw(HENVCFG, 2ul << 32);
    csrs(HSTATUS, BIT(8));  // SPVP: as if in VS-mode
    if (try_hlv(tagged) != 0x7a7)
        return 50;
    csrc(HSTATUS, BIT(8));
    return try_hlv(tagged) == LOAD_FAULT ? 0 : 51;
}

// sstatus.MXR acts on VS-mode as well, so it turns masking off there too. zpm.adoc: pm_mxr_exception; hypervisor.adoc: sstatus_mxr_vm
PROBE_PART(Ssnpm, mxr_of_hs)
{
    if (!HAS_H)
        return masking(U);  // nothing more to test
    ulong tagged = (ulong)page | 0x15ul << 57;
    if (!env(VS, ENV_PMM, 2ul << 32) || run(VS, peek, tagged) != OK)
        return 20;
    csrs(MSTATUS, ST_MXR);
    return run(VS, peek, tagged) == LOAD_FAULT ? 0 : 21;
}

static ulong load_with_own_satp(ulong a)
{
    csrw(SATP, csrr(SSCRATCH));
    fence_vma();
    return peek(a);
}

static ulong load_without_mxr(ulong a)
{
    csrc(SSTATUS, ST_MXR);
    return peek(a);
}

// In VS-mode the satp and MXR that the guest has written itself count, at once. zpm.adoc: pm_ignore_va, pm_mxr_exception
PROBE_PART(Ssnpm, guest_state)
{
    if (!HAS_H)
        return masking(U);  // nothing more to test
    if (!env(VS, ENV_PMM, 2ul << 32))
        return 1;
    *(ulong *)page = 0x7a9;
    ulong tag = 0x15ul << 57;
    csrw(VSSTATUS, ST_MXR);
    if (run(VS, load_without_mxr, (ulong)page | tag) != OK || last.a0 != 0x7a9)
        return 2;
    if (!paging(VS))
        return 0;  // no Sv39
    ulong high = -BIT(38) | map(0, PTE(page, RW_AD));  // with satp = Bare this would be zero-extended
    root[256 + (TEST_VA >> 30)] = root[TEST_VA >> 30];
    csrw(0x240, csrr(VSATP));
    csrw(VSATP, 0);
    fence();
    return run(VS, load_with_own_satp, high ^ tag) == OK && last.a0 == 0x7a9 ? 0 : 3;
}

// S-mode pointer masking exists; menvcfg.PMM is the facility here. zpm.adoc: section Pointer Masking Extensions (Sspm); rva23.adoc: Sspm
PROBE(Sspm)
{
    return masking(S);
}

// menvcfg.PMM is for S-mode only. zpm.adoc: smnpm_definition; machine.adoc: menvcfg_pmm_op
PROBE(Smnpm)
{
    int r = masking(S);
    if (r)
        return r;
    ulong tagged = (ulong)page | 0x15ul << 57;
    csrw(SATP, 0);
    *(ulong *)page = 0x7a8;
    csrw(MENVCFG, 2ul << 32);
    if (run(S, peek, tagged) != OK || run(U, peek, tagged) != LOAD_FAULT)
        return 20;
    if (peek_mprv(ST_MPP_S, tagged) != 0x7a8 || peek_mprv(ST_MPP_U, tagged) != LOAD_FAULT)
        return 21;
    return 0;
}

// Not used by any extension of the manual, nor by the P extension as Spike has it. 32 bits: major opcode 0x6b, then unused funct3 or
// funct7 of LOAD, STORE, JALR, MISC-MEM, SYSTEM, OP-IMM, OP, OP-32, AMO (two), OP-FP, OP-VE, and all ones.
// 16 bits: zero, C.ADDI4SPN 0, C.JR x0, C.LWSP x0, C.LDSP x0, C.ADDIW x0, C.ADDI16SP 0, and the last of the Zcb group.
static const u32 reserved[][2] __attribute__((aligned(8))) = {
#define X(w) {w, 0x8067}
    X(0x0000006b), X(0x00057503), X(0x00a57023), X(0x00051567), X(0x0000700f), X(0x7ff00073), X(0xfc051513), X(0xfea57533),
    X(0xfea5453b), X(0xf8a5352f), X(0x00a5752f), X(0xfe050553), X(0xfc007077), X(0xffffffff),
    X(0x0000), X(0x0004), X(0x8002), X(0x4002), X(0x6002), X(0x2001), X(0x6101), X(0x9c79),
// CSRs that are not allocated, one in each standard range for U, S and H, and one read-only range written
#define R(n) X(CSRR_A0(n))
    R(0x0c0), R(0x4c0), R(0xc40), R(0xca0), R(0x1c0), R(0x540), R(0x5a0), R(0x940), R(0x9a0), R(0xd40), R(0xd80), R(0x2c0),
    R(0x640), R(0x6a0), R(0xa40), R(0xaa0), R(0xe40), R(0xe80), X(0x0c051073), X(0x1c051073), X(0xd4051073),
#undef R
#undef X
};

// Only a sample: no program can try all reserved encodings, and each new extension takes some of them. Every one has to end in the
// S-mode trap handler as illegal instruction, from S- and U-mode. ssstrict.adoc: Ssstrict_unimplemented_opcodes_csr_exception
// The first half of the text, that no non-conforming extension is present, cannot be tested.
PROBE(Ssstrict)
{
    if (!delegate(BIT(ILLEGAL)))
        return 1;
    for (ulong i = 0; i < sizeof reserved / sizeof *reserved; i++)
        for (int mode = U; mode <= S; mode++)
            if (run(mode, (func)reserved[i], page) != S_TRAP || strap.cause != ILLEGAL || strap.epc != (ulong)reserved[i])
                return 0x100 * (mode + 1) + i;
    return 0;
}

static ulong set_sdt_sie(ulong x)
{
    csrw(SSTATUS, ST_SDT | ST_SIE);
    csrs(SSTATUS, ST_SIE);  // no effect either while SDT = 1
    x = csrr(SSTATUS);
    csrw(SSTATUS, ST_SIE);
    return x << 32 | (u32)csrr(SSTATUS);
}

// A trap while SDT is set
static ulong trap_in_trap(ulong x)
{
    csrs(SSTATUS, ST_SDT);
    asm volatile("csrr %0, mstatus" : "=r"(x));
    return x;
}

static int double_trap(int mode)
{
    if (!env(mode, ENV_DTE, 0) || run(mode, set_sdt_sie, 0) != OK || (last.a0 >> 32 & (ST_SDT | ST_SIE)) != ST_SIE)
        return 1;
    if (run(mode, trap_in_trap, 0) != S_TRAP || (strap.status & ST_SDT))
        return 2;
    // SDT = 1 clears SIE and keeps it 0
    if (!env(mode, ENV_DTE, ENV_DTE) || run(mode, set_sdt_sie, 0) != OK || (last.a0 >> 32 & (ST_SDT | ST_SIE)) != ST_SDT ||
        (last.a0 & (ST_SDT | ST_SIE)) != ST_SIE)
        return 3;
    // the first trap sets SDT, the second one is unexpected
    if (run(mode, CSRR(MSTATUS), 0) != S_TRAP || strap.cause != ILLEGAL || !(strap.status & ST_SDT))
        return 4;
    if (run(mode, trap_in_trap, 0) != DOUBLE_TRAP || csrr(MTVAL2) != ILLEGAL || (*(u32 *)last.epc & ~0xf80u) != (CSRR_A0(MSTATUS) & ~0xf80u))
        return 5;
    return 0;
}

// A trap to S-mode while sstatus.SDT is 1 goes to M-mode as cause 16. supervisor.adoc: supv-double-trap (sstatus_sdt_*);
// machine.adoc: menvcfg_dte_sdt_rdonly0; hypervisor.adoc: vsstatus_sdt_op, henvcfg_dte_op
// Not tested: MRET to U-mode clears SDT, as both simulators do. The manual says so only for harts with Smdbltrp (sstatus_sdt_clr_mret_sret).
PROBE(Ssdbltrp)
{
    if (!delegate(BIT(ILLEGAL)))
        return 10;
    int r = double_trap(S);
    if (r)
        return r;
    if ((last.status & ST_MPP) != ST_MPP_S)
        return 6;
    csrs(SSTATUS, ST_SDT);
    if (run(S, CSRR(SSTATUS), 0) != OK || !(last.a0 & ST_SDT))
        return 7;
    if (run(S, do_sret, ST_SPP) != ECALL_S || (last.status & ST_SDT))
        return 8;
    if (!HAS_H)
        return 0;
    csrw(HEDELEG, BIT(ILLEGAL));
    csrw(VSTVEC, s_trap);
    r = double_trap(VS);
    return r ? 20 + r : 0;
}

// srmcfg holds RCID and MCID and nothing else, and who may use it. What the IDs do is outside the hart.
// ssqosid.adoc: Ssqosid_srmcfg_register_size, srmcfg_enc_img, and the text on mstateen0.SRMCFG and V = 1
PROBE(Ssqosid)
{
    if (!FIELD(SRMCFG, ~0ul, 0) || !FIELD(SRMCFG, ~0ul, 1) || !FIELD(SRMCFG, ~0ul, 1ul << 16))
        return 1;
    csrw(SRMCFG, ~0ul);
    if (csrr(SRMCFG) & ~0x0fff0ffful)
        return 2;
    csrw(SRMCFG, 0x10001);
    ulong v;
    if (try_csrr(MSTATEEN0, v) == OK) {
        if (run(S, CSRR(SRMCFG), 0) != ILLEGAL || (HAS_H && run(VS, CSRR(SRMCFG), 0) != ILLEGAL))
            return 3;
        csrw(MSTATEEN0, BIT(55));
    }
    if (run(S, CSRR(SRMCFG), 0) != OK || last.a0 != 0x10001 || run(U, CSRR(SRMCFG), 0) != ILLEGAL)
        return 4;
    return HAS_H && run(VS, CSRR(SRMCFG), 0) != VIRTUAL_INSN ? 5 : 0;
}

// Indirect jumps to a0 with label 0x12345 in x7: by a0, also as c.jr (needs a landing pad), and by x7 (does not).
// In assembly, because the compiler may use such a jump itself.
ulong jump_a0(ulong), cjump_a0(ulong), jump_t2(ulong);
asm(".pushsection .text\n .balign 4\njump_a0:\n lui t2, 0x12345\n jr a0\n"
    "cjump_a0:\n lui t2, 0x12345\n .half 0x8502, 1\njump_t2:\n mv t2, a0\n jr t2\n .popsection");
void run_at(ulong pc, ulong arg, ulong sp, ulong ra);
extern u8 low_stack_top[], run_exit[];

static int no_landing_pad(ulong result, func target)
{
    return result == SOFTWARE_CHECK && last.tval == 2 && last.epc == (ulong)target && (last.status & ST_MPELP);
}

// Without S-mode menvcfg.LPE is for U-mode
static int landing_pads(int mode)
{
    func plain = INSN(0x13), other = INSN(0x12346017);
    int no_s = run(S, nop, 0) == NO_MODE;
#define SET_LPE(v) (no_s ? FIELD(MENVCFG, ENV_LPE, v) : env(mode, ENV_LPE, v))
    if (!SET_LPE(0) || run(mode, jump_a0, plain) != OK || run(mode, jump_a0, other) != OK)
        return 1;
    if (!SET_LPE(ENV_LPE))
        return 2;
    if (!no_landing_pad(run(mode, jump_a0, plain), plain))
        return 3;
    if (run(mode, jump_a0, INSN(0x17)) != OK || run(mode, jump_a0, INSN(0x12345017)) != OK || (last.status & ST_MPELP))
        return 4;
    if (!no_landing_pad(run(mode, jump_a0, other), other))
        return 5;
    if (run(mode, jump_t2, plain) != OK || run(mode, other, 0) != OK)
        return 6;
    // priority: above illegal instruction, below a fetch fault, which then saves ELP
    func illegal = INSN(0);
    if (!no_landing_pad(run(mode, jump_a0, illegal), illegal))
        return 7;
    if (run(mode, jump_a0, NOWHERE) != FETCH_FAULT || !(last.status & ST_MPELP))
        return 8;
    if (HAS_C) {
        static const u32 odd[] = {0x00170001, 0x80670000, 0};  // lpad 0 at + 2
        func f = (func)((ulong)odd + 2);
        if (run(mode, f, 0) != OK || !no_landing_pad(run(mode, jump_a0, f), f))
            return 9;
        if (!no_landing_pad(run(mode, cjump_a0, plain), plain) || run(mode, cjump_a0, INSN(0x12345017)) != OK)
            return 10;
    }
    return 0;
}

// Call it from M-mode with mseccfg.MLPE = 1. With an own trap handler, which goes on without MRET: that would bring ELP back.
static ulong call_with_mlpe(func f)
{
    ulong cause = OK, old;
    asm volatile("la t0, 1f\n csrrw %[old], mtvec, t0\n li t0, 0x400\n csrs 0x747, t0\n jalr ra, 0(%[f])\n j 2f\n"
                 " .balign 4\n1: csrr %[c], mcause\n2: li t0, 0x400\n csrc 0x747, t0\n csrw mtvec, %[old]"
                 : [c] "+&r"(cause), [old] "=&r"(old) : [f] "r"(f) : "ra", "t0", "t2", "memory");  // not by t2
    return cause;
}

// Indirect jumps have to reach a landing pad, per mode; xPELP over traps and returns. unpriv/cfi.adoc: Zicfilp_indirect_branch_lpad,
// Zicfilp_lpad_label, Zicfilp_lpad_*_exception; cfi.adoc: Zicfilp_xlpe_smode_tbl, Zicfilp_xlpe_no_smode_tbl, lpad_sw_exception, Zicfilp_pelp_trap*
PROBE(Zicfilp)
{
    int r;
    if (!FIELD(MSECCFG, BIT(10), BIT(10)) || !FIELD(MSECCFG, BIT(10), 0))
        return 10;
    csrc(MSTATUS, ST_MPELP);
    if (call_with_mlpe(INSN(0x13)) != SOFTWARE_CHECK || csrr(MTVAL) != 2 || !(csrr(MSTATUS) & ST_MPELP) || call_with_mlpe(INSN(0x17)) != OK)
        return 16;
    if (run(U, nop, 0) == NO_MODE)
        return 0;
    if ((r = landing_pads(U)))
        return 20 + r;
    if (run(S, nop, 0) == NO_MODE)
        return 0;
    if ((r = landing_pads(S)))
        return 40 + r;
    if (HAS_H && (r = landing_pads(VS)))
        return 60 + r;
    if (run(S, do_sret, ST_SPP) != ECALL_S || run(S, do_sret, ST_SPP | ST_SPELP) != SOFTWARE_CHECK)
        return 11;
    if (run(S, do_sret, ST_SPELP) != SOFTWARE_CHECK)
        return 12;
    csrw(SENVCFG, 0);
    if (run(S, do_sret, ST_SPELP) != ECALL_U)
        return 13;
    csrc(MSTATUS, ST_MPP);
    csrs(MSTATUS, ST_MPP_S | ST_MPELP);
    run_at((ulong)nop, 0, (ulong)low_stack_top, (ulong)run_exit);
    if (!no_landing_pad(last.cause, nop))
        return 14;
    delegate(BIT(SOFTWARE_CHECK));
    if (run(S, jump_a0, nop) != S_TRAP || strap.cause != SOFTWARE_CHECK || strap.tval != 2 || !(strap.status & ST_SPELP))
        return 15;
    return 0;
}

// A trap from VS-mode to HS-mode keeps ELP in sstatus.SPELP and leaves vsstatus.SPELP to the guest. cfi.adoc
// norm:Zicfilp_pelp_trap, hypervisor.adoc norm:vsstatus_spelp_op
PROBE_PART(Zicfilp, guest)
{
    ulong v;
    if (!HAS_H)
        return 0;
    if (!FIELD(MENVCFG, ENV_LPE, ENV_LPE))
        return 1;
    csrs(HENVCFG, ENV_LPE);
    delegate(BIT(ECALL_VS));
    csrs(VSSTATUS, ST_SPELP);
    if (run(VS, nop, 0) != S_TRAP || strap.cause != ECALL_VS || (strap.status & ST_SPELP))
        return 2;
    return try_csrr(VSSTATUS, v) == OK && (v & ST_SPELP) ? 0 : 3;
}

// Shadow stack instructions with x5 = v; the value is ssp afterwards, as SSRDP sees it
static ulong ss_push(ulong v)
{
    asm volatile("mv t0, %0\n" ARCH("zicfiss", "sspush x5\n ssrdp %0") : "+r"(v) :: "t0", "memory");
    return v;
}

static ulong ss_pop(ulong v)
{
    asm volatile("mv t0, %0\n" ARCH("zicfiss", "sspopchk x5\n ssrdp %0") : "+r"(v) :: "t0", "memory");
    return v;
}

static ulong ss_push_pop_ra(ulong x)
{
    asm volatile(ARCH("zicfiss", "sspush x1\n ssrdp %0\n sspopchk x1") : "=r"(x) :: "memory");
    return x;
}

static ulong ss_push_pop_c(ulong x)
{
    asm volatile("mv t0, ra\n" ARCH("zicfiss, +zcmop", "c.sspush x1\n c.nop\n ssrdp %0\n c.sspopchk x5\n c.nop") : "=r"(x) :: "t0", "memory");
    return x;
}

static ulong ss_swap(ulong a)
{
    asm volatile(ARCH("zicfiss", "ssamoswap.d %0, %1, (%0)") : "+&r"(a) : "r"(0x1122334455667788) : "memory");
    return a;
}

static ulong ss_swap_w(ulong a)
{
    asm volatile(ARCH("zicfiss", "ssamoswap.w %0, %1, (%0)") : "+&r"(a) : "r"(0x99aabbccul) : "memory");
    return a;
}

#define SS_PAGE (PV | PW | PA | PD)
#define SS_TOP (TEST_VA + 5 * PAGE + 0x100)

// Shadow stack on for this mode, with a page in page2; ssp at SS_TOP, 8 bytes above the cell
static int shadow_stack_on(int mode)
{
    ulong v;
    if (!paging(mode) || try_csrr(MENVCFG, v) != OK || !FIELD(MENVCFG, ENV_SSE, ENV_SSE) || !env(mode, ENV_SSE, ENV_SSE))
        return 0;
    map(5, PTE(page2, SS_PAGE | (mode == U ? PU : 0)));
    return try_csrw(SSP, SS_TOP) == OK && csrr(SSP) == SS_TOP;
}

static int shadow_stack(int mode)
{
    ulong u = mode == U ? PU : 0, a = SS_TOP - 8;
    volatile ulong *cell = (ulong *)(page2 + 0xf8);
    if (!shadow_stack_on(mode))
        return 1;
    *cell = 0;
    if (run_va(mode, ss_push, 0x1234567890) != OK || last.a0 != a || *cell != 0x1234567890 || csrr(SSP) != a)
        return 2;
    if (run_va(mode, ss_pop, 0x1234567891) != SOFTWARE_CHECK || last.tval != 3 || csrr(SSP) != a)
        return 3;
    if (run_va(mode, ss_pop, 0x1234567890) != OK || last.a0 != SS_TOP || csrr(SSP) != SS_TOP)
        return 4;
    int zcmop = TRY(".half 0x6081, 0x6081", OUT(), IN()) == OK;  // c.mop.1, in M-mode only that
    for (int i = 0; i <= zcmop; i++) {
        *cell = 0;
        if (run_va(mode, i ? ss_push_pop_c : ss_push_pop_ra, 0) != OK || last.a0 != a || csrr(SSP) != SS_TOP ||
            *cell != (ulong)run_exit + (mode == U ? USER_OFFSET : 0))
            return 5;
    }
    *cell = 0xfedcba98;
    if (run_va(mode, ss_swap_w, a) != OK || last.a0 != 0xfffffffffedcba98 || *cell != 0x99aabbcc)
        return 6;
    if (run_va(mode, ss_swap, a) != OK || last.a0 != 0x99aabbcc || *cell != 0x1122334455667788)
        return 7;
    if (run_va(mode, peek, a) != OK || last.a0 != 0x1122334455667788)
        return 8;
    if (run_va(mode, poke, a) != STORE_FAULT || last.tval != a || *cell != 0x1122334455667788)
        return 9;
    if (run_va(mode, (func)(a - (mode == U ? USER_OFFSET : 0)), 0) != FETCH_FAULT)
        return 10;
    map(5, PTE(page2, PV | PR | PA | PD | u));
    if (run_va(mode, ss_push, 0) != STORE_PAGE || last.tval != a || run_va(mode, ss_swap, a) != STORE_PAGE || csrr(SSP) != SS_TOP)
        return 11;
    map(5, 0);
    csrw(SSP, a);
    if (run_va(mode, ss_pop, 0) != STORE_PAGE || last.tval != a)
        return 12;
    // off: SSPUSH, SSPOPCHK and SSRDP are may-be-operations, the rest traps
    map(5, PTE(page2, SS_PAGE | u));
    env(mode, ENV_SSE, 0);
    fence();
    ulong refused = mode == VS ? VIRTUAL_INSN : ILLEGAL;
    if (run_va(mode, ss_push, 1) != OK || last.a0 != 0 || run_va(mode, ss_pop, 1) != OK || last.a0 != 0 || csrr(SSP) != a)
        return 13;
    if (run_va(mode, CSRR(SSP), 0) != refused || run_va(mode, ss_swap, a) != refused || *cell != 0x1122334455667788)
        return 14;
    if (mode != U && run(mode, peek, a) != LOAD_PAGE)  // then the page type does not exist
        return 15;
    return 0;
}

// Shadow stack of U-, S- and VS-mode. unpriv/cfi.adoc: ss_push, sspopchk_*, sspop_*, ssrdp_read, rv64_ssamoswap-w_op, ssamoswap_*;
// cfi.adoc: Zicfiss_ssp_csr, Zicfiss_xsse_smode_tbl, ss_page_enc, Zicfiss_c-*_enc, ssmp_*, satp_mode_bare
PROBE(Zicfiss)
{
    int r = shadow_stack(S);
    if (r)
        return r;
    if (TRY(ARCH("zicfiss", "ssamoswap.d zero, zero, (%[a])"), OUT(), IN([a] "r"(page2))) != STORE_FAULT)
        return 18;
    if ((r = shadow_stack(U)))
        return 20 + r;
    return HAS_H && (r = shadow_stack(VS)) ? 40 + r : 0;
}

// Shadow stack instructions on an ordinary read-write page: store access fault. cfi.adoc: ssmp_ss_page_illegal_access
PROBE_PART(Zicfiss, ordinary_page)
{
    if (!shadow_stack_on(S))
        return 1;
    map(5, PTE(page2, RW_AD));
    if (run(S, ss_push, 0) != STORE_FAULT || last.tval != SS_TOP - 8 || csrr(SSP) != SS_TOP)
        return 2;
    return run(S, ss_swap, SS_TOP) == STORE_FAULT ? 0 : 3;
}

// Shadow stack instructions without translation: store access fault. cfi.adoc: satp_mode_bare
PROBE_PART(Zicfiss, bare)
{
    if (!shadow_stack_on(S))
        return 1;
    csrw(SENVCFG, ENV_SSE);
    csrw(SATP, 0);
    fence();
    csrw(SSP, page2 + 0x100);
    if (run(S, ss_push, 1) != STORE_FAULT || run(S, ss_swap, page2) != STORE_FAULT)
        return 2;
    return run(U, ss_push, 1) == STORE_FAULT && run(U, ss_swap, page2) == STORE_FAULT ? 0 : 3;
}

// The page type depends on menvcfg.SSE only, so U-mode can load from such a page with senvcfg.SSE = 0. cfi.adoc: ssmp_menvcfg_sse, ssmp_ss_load
PROBE_PART(Zicfiss, load_with_sse_off)
{
    if (!shadow_stack_on(U))
        return 1;
    *(ulong *)page2 = 0x55aa;
    env(U, ENV_SSE, 0);
    fence();
    return run_va(U, peek, TEST_VA + 5 * PAGE) == OK && last.a0 == 0x55aa ? 0 : 2;
}

// While menvcfg.SSE is 0, SSE is read-only zero in senvcfg and henvcfg, also when it was 1 before. machine.adoc: menvcfg_sse_rdonly0
PROBE_PART(Zicfiss, sse_rdonly0)
{
    if (!FIELD(MENVCFG, ENV_SSE, ENV_SSE) || !FIELD(SENVCFG, ENV_SSE, ENV_SSE) || (HAS_H && !FIELD(HENVCFG, ENV_SSE, ENV_SSE)))
        return 1;
    csrc(MENVCFG, ENV_SSE);
    int bad = (csrr(SENVCFG) & ENV_SSE) || FIELD(SENVCFG, ENV_SSE, ENV_SSE) ? 2
            : HAS_H && ((csrr(HENVCFG) & ENV_SSE) || FIELD(HENVCFG, ENV_SSE, ENV_SSE)) ? 3 : 0;
    csrs(MENVCFG, ENV_SSE);  // else QEMU cannot clear senvcfg.SSE any more
    csrc(SENVCFG, ENV_SSE);
    return bad;
}

// Bits 1:0 of ssp are read-only zero; bit 2 may be, and else a push there does not go through. unpriv/cfi.adoc: ssp_field_1_0; cfi.adoc: ssp_xlen_aligned
PROBE_PART(Zicfiss, ssp_low_bits)
{
    if (!shadow_stack_on(S))
        return 1;
    csrw(SSP, SS_TOP | 3);
    if (csrr(SSP) != SS_TOP)
        return 2;
    csrw(SSP, SS_TOP + 4);
    return csrr(SSP) == SS_TOP || run(S, ss_push, 0) == STORE_FAULT ? 0 : 3;
}
