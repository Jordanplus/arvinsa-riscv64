// Probes for the scalar unprivileged extensions, U-mode, and the main memory properties.
// The step that a probe reports is the line of the CHECK in this file (the report prints it in hex).
#include "probe.h"

#define CHECK(x) do { if (!(x)) return __LINE__; } while (0)
#define BASE "zicsr"                        // in place of an extension name: the instruction is in rv64i
#define W(x) ((ulong)(long)(int)(x))        // sign-extended word
#define MISA(c) ({ ulong m_ = csrr(0x301); m_ == 0 || (m_ >> ((c) - 'A') & 1); })  // misa may be 0, then it says nothing
#define MSTATUS_FS (3ul << 13)
#define MSTATUS_TW (1ul << 21)

// Integer instructions: executed without a trap, and the result is `want`.
// RRR: rd, rs1, rs2.  RR: rd, rs1 and the rest of the operands as a string (", 5" or "").
#define RRR(ext, insn, a, b, want) ({ ulong r_; \
    TRY(ARCH(ext, insn " %[r], %[x], %[y]"), OUT([r] "=&r"(r_)), IN([x] "r"((ulong)(a)), [y] "r"((ulong)(b)))) == OK \
        && r_ == (ulong)(want); })
#define RR(ext, insn, a, rest, want) ({ ulong r_; \
    TRY(ARCH(ext, insn " %[r], %[x]" rest), OUT([r] "=&r"(r_)), IN([x] "r"((ulong)(a)))) == OK && r_ == (ulong)(want); })

// Any code with one result in %[r] and the inputs %[x], %[y]. RUNC: the same with all of them in x8 to x15.
// .balign adds a C.NOP when compressed code ends in the middle of a word.
#define RUN_(reg, ext, code, a, b, want) ({ ulong r_; \
    TRY(ARCH(ext, code "\n .balign 4"), OUT([r] "=&" reg(r_)), IN([x] reg((ulong)(a)), [y] reg((ulong)(b)))) == OK \
        && r_ == (ulong)(want); })
#define RUN(ext, code, a, b, want) RUN_("r", ext, code, a, b, want)
#define RUNC(ext, code, a, b, want) RUN_("cr", ext, code, a, b, want)

#define EXISTS(ext, code) (TRY(ARCH(ext, code), OUT(), IN()) == OK)

// The result of run(): it worked, or the hart does not have the mode.
static int fine(ulong cause) { return cause == OK || cause == NO_MODE; }
static int gives(ulong cause, ulong want) { return cause == want || cause == NO_MODE; }

static ulong nothing(ulong a) { return a + 1; }
static int have_s(void) { return run(S, nothing, 0) != NO_MODE; }
static int have_amo(void) { return EXISTS("zaamo", "amoor.d x0, x0, (sp)"); }  // writes back what is there

// Turns on Sv39 with the map of map_basic for S-mode; 0 when the hart does not have it. PTEs go into `leaf`, then fence_vma().
static int paging(void)
{
    ulong satp = map_basic();
    return try_csrw(0x180, satp) == OK && csrr(0x180) == satp;
}

// ---- base ----

// RV64I results at the edges, link registers, branches, loads and stores, ECALL and EBREAK; x0 stays 0.
// rv32.adoc norm:x0eq0, jal_op, jalr_op, blt_bltu_op, lh_op; rv64.adoc norm:rv64_w_sex, addiw_op, lwu_op, sll_srl_sra_shamt_rv64i
PROBE(I)
{
    ulong here;
    CHECK(RUN(BASE, "add x0, %[x], %[y]\n mv %[r], x0", 1, 2, 0));
    CHECK(RRR(BASE, "add", ~0ul, 2, 1));
    CHECK(RRR(BASE, "sub", 0, 1, ~0ul));
    CHECK(RRR(BASE, "slt", ~0ul, 0, 1));
    CHECK(RRR(BASE, "sltu", ~0ul, 0, 0));
    CHECK(RR(BASE, "sltiu", 5, ", -1", 1));
    CHECK(RR(BASE, "slti", -5, ", -4", 1));
    CHECK(RRR(BASE, "xor", 0xf0f0, 0xff00, 0x0ff0));
    CHECK(RRR(BASE, "or", 0xf0f0, 0xff00, 0xfff0));
    CHECK(RRR(BASE, "and", 0xf0f0, 0xff00, 0xf000));
    CHECK(RR(BASE, "xori", 0x0f, ", -1", ~0x0ful));
    CHECK(RR(BASE, "ori", 0x0f, ", -2048", -2033));
    CHECK(RR(BASE, "andi", ~0ul, ", -2048", -2048));
    CHECK(RRR(BASE, "sll", 1, 64 + 63, 1ul << 63));
    CHECK(RRR(BASE, "srl", 1ul << 63, 63, 1));
    CHECK(RRR(BASE, "sra", 1ul << 63, 63, ~0ul));
    CHECK(RR(BASE, "slli", 1, ", 63", 1ul << 63));
    CHECK(RR(BASE, "srli", 1ul << 63, ", 63", 1));
    CHECK(RR(BASE, "srai", 1ul << 63, ", 62", -2));
    CHECK(RR(BASE, "addiw", 0x17fffffffull, ", 1", W(0x80000000)));
    CHECK(RRR(BASE, "addw", 0x1ffffffffull, 2, 1));
    CHECK(RRR(BASE, "subw", 0, 1, ~0ul));
    CHECK(RRR(BASE, "sllw", 1, 32 + 31, W(0x80000000)));
    CHECK(RRR(BASE, "srlw", 0xf80000000ull, 31, 1));
    CHECK(RRR(BASE, "sraw", 0x80000000ul, 31, ~0ul));
    CHECK(RR(BASE, "slliw", 0x7f00000001, ", 31", W(0x80000000)));
    CHECK(RR(BASE, "srliw", 0x7f80000000, ", 4", 0x08000000));
    CHECK(RR(BASE, "sraiw", 0x7f80000000, ", 4", W(0xf8000000)));
    CHECK(RUN(BASE, "lui %[r], 0x80000", 0, 0, W(0x80000000)));
    CHECK(RUN(BASE, "auipc %[r], 1\n auipc t0, 0\n sub %[r], %[r], t0", 0, 0, 0x1000 - 4));
    // jal and jalr: the link is the next instruction, and jalr clears bit 0 of the target
    CHECK(RUN(BASE, "jal %[r], 1f\n0: j 2f\n1: la t0, 0b\n sub %[r], %[r], t0\n la t0, 3f + 1\n jalr t0, 0(t0)\n"
                    "2: li %[r], 99\n3: la t1, 2b\n sub t0, t0, t1\n add %[r], %[r], t0", 0, 0, 0));
    CHECK(RUN(BASE, "li %[r], 0\n blt %[x], %[y], 1f\n li %[r], 1\n1: bltu %[y], %[x], 1f\n addi %[r], %[r], 2\n"
                    "1: bge %[y], %[x], 1f\n addi %[r], %[r], 4\n1: bgeu %[x], %[y], 1f\n addi %[r], %[r], 8\n"
                    "1: beq %[x], %[y], 1f\n bne %[x], %[x], 1f\n addi %[r], %[r], 16\n1:", ~0ul, 1, 16));
    *(volatile ulong *)page = 0x8182838485868788;
    CHECK(RUN(BASE, "lb %[r], 1(%[x])", page, 0, W(0xffffff87)));
    CHECK(RUN(BASE, "lbu %[r], 1(%[x])", page, 0, 0x87));
    CHECK(RUN(BASE, "lh %[r], -2(%[x])", page + 4, 0, W(0xffff8586)));
    CHECK(RUN(BASE, "lhu %[r], 2(%[x])", page, 0, 0x8586));
    CHECK(RUN(BASE, "lw %[r], 4(%[x])", page, 0, W(0x81828384)));
    CHECK(RUN(BASE, "lwu %[r], 4(%[x])", page, 0, 0x81828384));
    CHECK(RUN(BASE, "sb %[y], 0(%[x])\n sh %[y], 2(%[x])\n sw %[y], 4(%[x])\n ld %[r], 0(%[x])",
              page, 0x1112131415161718, 0x1516171817188718));
    CHECK(RUN(BASE, "fence rw, rw\n fence.tso\n fence w, r\n li %[r], 7", 0, 0, 7));
    // traps: cause and pc
    CHECK(TRY("la %[h], 1f\n1: ecall", OUT([h] "=&r"(here)), IN()) == ECALL_M && last.epc == here);
    CHECK(TRY("la %[h], 1f\n1: ebreak", OUT([h] "=&r"(here)), IN()) == BREAKPOINT && last.epc == here);
    CHECK(TRY(".4byte 0", OUT(), IN()) == ILLEGAL);
    return 0;
}

static ulong read_mstatus(ulong a) { return a + csrr(0x300); }

// The six CSR instructions on mepc: old value, new value, zero-extended immediate; no write with x0 or uimm 0, which is
// visible on a read-only CSR. zicsr.adoc norm:csrrw_op, csrrs_op, csrrc_op, csrrs_csrrc_rs1_x0, csrrwi_csrrsi_csrrci_ops
PROBE(Zicsr)
{
    ulong a, b, c, d, e, f, g;
    CHECK(TRY("li t0, 0x5550\n csrw mepc, t0\n li t0, 0x0aa0\n csrrs %[a], mepc, t0\n li t0, 0x5000\n csrrc %[b], mepc, t0\n"
              "csrrwi %[c], mepc, 0x14\n csrrsi %[d], mepc, 8\n csrrci %[e], mepc, 0x10\n li t0, 0x1230\n"
              "csrrw %[f], mepc, t0\n csrrw %[g], mepc, x0",
              OUT([a] "=&r"(a), [b] "=&r"(b), [c] "=&r"(c), [d] "=&r"(d), [e] "=&r"(e), [f] "=&r"(f), [g] "=&r"(g)), IN()) == OK);
    CHECK(a == 0x5550);
    CHECK(b == 0x5ff0);
    CHECK(c == 0x0ff0);
    CHECK(d == 0x14);
    CHECK(e == 0x1c);
    CHECK(f == 0x0c);
    CHECK(g == 0x1230);
    CHECK(csrr(0x341) == 0);
    CHECK(TRY("csrrs t0, mhartid, x0\n csrrc t0, mhartid, x0\n csrrsi t0, mhartid, 0\n csrrci t0, mhartid, 0", OUT(), IN()) == OK);
    CHECK(TRY("csrrw t0, mhartid, x0", OUT(), IN()) == ILLEGAL);
    CHECK(TRY("li t1, 0\n csrrs t0, mhartid, t1", OUT(), IN()) == ILLEGAL);
    CHECK(TRY("csrrci t0, mhartid, 1", OUT(), IN()) == ILLEGAL);
    CHECK(gives(run(U, read_mstatus, 0), ILLEGAL));
    return 0;
}

static ulong do_mret(ulong a) { asm volatile("mret"); return a; }
static ulong do_ecall(ulong a) { asm volatile("ecall"); return a; }

// U-mode runs code and data accesses, its ECALL has its own cause and MPP becomes U; machine CSRs and MRET are illegal.
// machine.adoc "Privilege and Global Interrupt-Enable Stack", "Environment Call and Breakpoint", "Trap-Return Instructions"
PROBE(U)
{
    CHECK(MISA('U'));
    *(ulong *)page = 41;
    CHECK(run(U, peek, page) == OK && last.a0 == 41);
    CHECK((last.status >> 11 & 3) == U);
    CHECK(run(U, poke, page) == OK && *(volatile ulong *)page == 0x55);
    // run() takes an ECALL at another place than run_exit for what it is
    CHECK(run(U, do_ecall, 0) == ECALL_U);
    CHECK(run(U, read_mstatus, 0) == ILLEGAL);
    CHECK(run(U, do_mret, 0) == ILLEGAL);
    return 0;
}

// ---- multiply and divide ----

// Low and high halves for every signedness. zmmul.adoc norm:Zmmul_insns; m-st-ext.adoc norm:mul_op, mulh_mulhu_mulhsu_op, mulw_op
PROBE(Zmmul)
{
    CHECK(RRR("zmmul", "mul", 0x123456789abcdef0, 0x10, 0x23456789abcdef00));
    CHECK(RRR("zmmul", "mul", -3, 7, -21));
    CHECK(RRR("zmmul", "mulh", -1, -1, 0));
    CHECK(RRR("zmmul", "mulh", 1ul << 63, 2, -1));
    CHECK(RRR("zmmul", "mulhu", -1, -1, -2));
    CHECK(RRR("zmmul", "mulhsu", -1, -1, -1));
    CHECK(RRR("zmmul", "mulhsu", 2, -1, 1));
    CHECK(RRR("zmmul", "mulw", 0x100010000, 0x7fff8000, W(0x80000000)));
    CHECK(RRR("zmmul", "mulw", 0x7fffffff, 2, -2));
    return 0;
}

// Division and remainder with rounding to zero, by zero and with overflow. m-st-ext.adoc norm:div_divu_op, rem_result_sign,
// divw_divuw_op, div_by_zero, rem_by_zero, signed_div_overflow
PROBE(M)
{
    CHECK(MISA('M'));
    CHECK(RRR("m", "mul", 6, 7, 42));
    CHECK(RRR("m", "div", -7, 2, -3));
    CHECK(RRR("m", "rem", -7, 2, -1));
    CHECK(RRR("m", "rem", 7, -2, 1));
    CHECK(RRR("m", "divu", -7, 2, 0x7ffffffffffffffc));
    CHECK(RRR("m", "remu", -7, 16, 9));
    CHECK(RRR("m", "div", 5, 0, -1));
    CHECK(RRR("m", "divu", 5, 0, -1));
    CHECK(RRR("m", "rem", -5, 0, -5));
    CHECK(RRR("m", "remu", -5, 0, -5));
    CHECK(RRR("m", "div", 1ul << 63, -1, 1ul << 63));
    CHECK(RRR("m", "rem", 1ul << 63, -1, 0));
    CHECK(RRR("m", "divw", 0x1fffffff9, 2, -3));
    CHECK(RRR("m", "divuw", 0xffffffff, 1, -1));
    CHECK(RRR("m", "divw", 0x80000000, -1, W(0x80000000)));
    CHECK(RRR("m", "remw", 0x80000000, -1, 0));
    CHECK(RRR("m", "remw", 0x1fffffff9, 2, -1));
    CHECK(RRR("m", "remuw", 0x80000000, 0, W(0x80000000)));
    return 0;
}

// The least mcycle of 8 runs of the code with these operands. Every result goes, as 0, into the next instruction, so that
// each one has to wait for the one before.
#define CYCLES(ext, insns, a, b) ({ ulong n_, min_ = ~0ul; \
    for (int i_ = 0; i_ < 8; i_++) { \
        ulong x_ = (a); \
        asm volatile(ARCH(ext, "csrr %0, mcycle\n .rept 4\n .irp i, " insns "\n \\i t0, %1, %2\n sub t0, t0, t0\n add %1, %1, t0\n" \
                               ".endr\n .endr\n csrr t0, mcycle\n sub %0, t0, %0") : "=&r"(n_), "+r"(x_) : "r"((ulong)(b)) : "t0"); \
        min_ = n_ < min_ ? n_ : min_; \
    } \
    min_; })
#define SAME_LATENCY(ext, insns) ({ ulong c_ = CYCLES(ext, insns, 0, 0); \
    c_ == CYCLES(ext, insns, ~0ul, ~0ul) && c_ == CYCLES(ext, insns, 1ul << 63, 63) && c_ == CYCLES(ext, insns, 3, 0x123456789abcdef) \
        && c_ == CYCLES(ext, insns, 0x123456789abcdef, 1); })

// The listed instructions take the same time for small, large and negative operands. Two that differ break the promise; that
// none is found does not prove it. Only for the ones that the hart has. The method needs a read of mcycle that waits for the
// instructions before it, which the manual does not promise (zicsr.adoc norm:csr_access_order): check that on our RTL with an
// injected latency before a PASS there counts. zkt.adoc norm:Zkt_impl_must_constant_latency, Zkt_*_insns_tbl
PROBE(Zkt)
{
    CHECK(SAME_LATENCY(BASE, "add, sub, sll, slt, sltu, xor, srl, sra, or, and, addw, subw, sllw, srlw, sraw"));
    if (EXISTS("zmmul", "mul t0, t0, t0"))
        CHECK(SAME_LATENCY("zmmul", "mul, mulh, mulhu, mulhsu, mulw"));
    if (EXISTS("zicond", "czero.eqz t0, t0, t0"))
        CHECK(SAME_LATENCY("zicond", "czero.eqz, czero.nez"));
    if (EXISTS("zbb", "andn t0, t0, t0"))
        CHECK(SAME_LATENCY("zbb", "andn, orn, xnor, rol, ror, rolw, rorw"));
    return 0;
}

// ---- counters ----

static ulong read_cycle(ulong a) { return a + csrr(0xc00); }
static ulong read_time(ulong a) { return a + csrr(0xc01); }
static ulong read_instret(ulong a) { return a + csrr(0xc02); }
static ulong read_hpm3(ulong a) { return a + csrr(0xc03); }

static int counts(ulong (*counter)(ulong))
{
    ulong start = counter(0);
    for (int i = 0; i < 1000000; i++)
        if (counter(0) > start)
            return 1;
    return 0;
}

// Reads of counter n in lower modes trap until mcounteren allows them, in U-mode below S-mode also scounteren. A hart may have
// these bits read-only 0 and leave the counters to the firmware (norm:mcounteren_flds_rdonly0); ours has to have them.
// machine.adoc norm:mcounteren_clr_ill_inst_exc, mcounteren_set_nxt_priv; supervisor.adoc "Counter-Enable (scounteren) Register"
static int counter_access(ulong (*counter)(ulong), int n)
{
    try_csrw(0x306, 0);
    try_csrw(0x106, 0);
    CHECK(gives(run(S, counter, 0), ILLEGAL));
    CHECK(gives(run(U, counter, 0), ILLEGAL));
    try_csrw(0x306, 1ul << n);
    CHECK(fine(run(S, counter, 0)));
    CHECK(gives(run(U, counter, 0), have_s() ? ILLEGAL : OK));
    try_csrw(0x106, 1ul << n);
    CHECK(fine(run(U, counter, 0)));
    return 0;
}

// cycle, time and instret advance, shadow the machine counters, are read-only and can be read in lower modes when enabled.
// zicntr.adoc norm:Zicntr_rdcycle_op, Zicntr_rdtime_op, Zicntr_rdinstret_op; machine.adoc norm:cycle_instret_hpmcounter_op_rdonly
PROBE(Zicntr)
{
    ulong v;
    int bad;
    CHECK(try_csrr(0xc00, v) == OK);
    CHECK(try_csrr(0xc01, v) == OK);
    CHECK(try_csrr(0xc02, v) == OK);
    CHECK(counts(read_cycle));
    CHECK(counts(read_time));
    CHECK(counts(read_instret));
    csrw(0xb00, 1ul << 60);
    CHECK(csrr(0xc00) >> 60 == 1);
    csrw(0xb02, 1ul << 61);
    CHECK(csrr(0xc02) >> 61 == 1);
    CHECK(try_csrw(0xc00, 0) == ILLEGAL);
    CHECK(try_csrw(0xc01, 0) == ILLEGAL);
    CHECK(try_csrw(0xc02, 0) == ILLEGAL);
    if ((bad = counter_access(read_cycle, 0)) || (bad = counter_access(read_time, 1)) || (bad = counter_access(read_instret, 2)))
        return bad;
    return 0;
}

// instret counts retired instructions, one for one. zicntr.adoc norm:Zicntr_rdinstret_op
PROBE_PART(Zicntr, instret)
{
    CHECK(RUN(BASE, "csrr t0, instret\n nop\n nop\n nop\n nop\n nop\n csrr %[r], instret\n sub %[r], %[r], t0", 0, 0, 6));
    CHECK(RUN(BASE, "csrr t0, instret\n li %[r], 100\n1: addi %[r], %[r], -1\n bnez %[r], 1b\n csrr %[r], instret\n"
                    "sub %[r], %[r], t0", 0, 0, 202));
    return 0;
}

// minstret: the write takes the place of the count of the writing instruction: the next one reads the written value.
// zicsr.adoc norm:csrw_order, and "a value written to instret by one instruction will be the value read by the following"
PROBE_PART(Sm, instret_write)
{
    CHECK(RUN(BASE, "csrw minstret, %[x]\n csrr %[r], minstret", 1000, 0, 1000));
    return 0;
}

// Counter 3 is a real one: mhpmcounter3 keeps a written value while no event is selected, and hpmcounter3 shows it.
// The manual also allows a counter that is read-only 0 (machine.adoc norm:mhpmcounter_mhpmevent_rdonly0). Ours needs at least 6
// real ones (Server Platform RVA_060), and this one has to be among them.
// zihpm.adoc norm:hpmcounter_op_sz_mode; machine.adoc norm:mhpmevent_enc, cycle_instret_hpmcounter_op_rdonly
PROBE(Zihpm)
{
    ulong v;
    try_csrw(0x323, 0);
    CHECK(try_csrw(0xb03, 0x12345678) == OK);
    CHECK(try_csrr(0xc03, v) == OK && v == 0x12345678);
    csrw(0xb03, 0x5a5a);
    CHECK(csrr(0xb03) == 0x5a5a && csrr(0xc03) == 0x5a5a);
    CHECK(try_csrw(0xc03, 0) == ILLEGAL);
    return counter_access(read_hpm3, 3);
}

// ---- instruction fetch ----

#define RET 0x8067u
#define LI_A0(n) (0x513u | (u32)(n) << 20)
#define CALL(p) (((ulong (*)(void))(p))())
static void try_fence_i(void) { TRY(ARCH("zifencei", "fence.i"), OUT(), IN()); }

// Code that was just executed is overwritten; after FENCE.I the new code runs. The unused fields of FENCE.I are ignored.
// zifencei.adoc norm:fence-i_op, fence-i_rsv
PROBE(Zifencei)
{
    volatile u32 *code = (u32 *)page;
    code[1] = RET;
    for (int i = 0; i < 100; i++) {
        code[0] = LI_A0(i);
        CHECK(EXISTS("zifencei", "fence.i"));
        CHECK(CALL(page) == (ulong)i);
    }
    code[0] = LI_A0(777);
    CHECK(RUN(BASE, "li t1, 5\n .insn i 0x0f, 1, t1, %[x], 0x123\n mv %[r], t1", 1, 0, 5));
    CHECK(CALL(page) == 777);
    return 0;
}

// Main memory supports instruction fetch, and protection counts only for the bytes of the instruction, not for the rest of
// an aligned fetch block. That the fetch is atomic cannot be seen by one hart.
// ziccif.adoc norm:Ziccif_if_atomicity, Ziccif_pma_application
PROBE(Ziccif)
{
    u32 *code = (u32 *)page2 + 2;
    code[-2] = LI_A0(99);
    code[-1] = RET;
    code[0] = code[1] = RET;
    try_fence_i();
    CHECK(CALL(page2) == 99);
    // PMP entry 0 allows everything up to and including code[0]; skipped without PMP or when its grain is coarser than 4 bytes
    if (try_csrw(0x3a0, 0x0f) != OK || try_csrw(0x3b0, (ulong)(code + 1) >> 2) != OK || csrr(0x3b0) != (ulong)(code + 1) >> 2)
        return 0;
    TRY("sfence.vma", OUT(), IN());
    CHECK(fine(run(U, (ulong (*)(ulong))code, 0)));
    CHECK(gives(run(U, (ulong (*)(ulong))(code + 1), 0), FETCH_FAULT));
    return 0;
}

// ---- conditional, hints, may-be-operations ----

// zicond.adoc norm:czero-eqz_op, czero-nez_op
PROBE(Zicond)
{
    CHECK(RRR("zicond", "czero.eqz", 0x1234, 0, 0));
    CHECK(RRR("zicond", "czero.eqz", 0x1234, 1ul << 63, 0x1234));
    CHECK(RRR("zicond", "czero.nez", 0x1234, 0, 0x1234));
    CHECK(RRR("zicond", "czero.nez", 0x1234, 1ul << 32, 0));
    return 0;
}

static ulong do_pause(ulong a) { asm volatile(ARCH("zihintpause", "pause")); return a; }

// PAUSE is a hint: it ends, changes no register and is allowed in every mode. zihintpause.adoc norm:pause_op, pause_enc_fence
PROBE(Zihintpause)
{
    CHECK(RUN("zihintpause", "mv %[r], %[x]\n pause\n .4byte 0x0100000f", 0x5a, 0, 0x5a));
    CHECK(fine(run(U, do_pause, 0)));
    return 0;
}

// The four hints, also compressed when Zca is there, do not change what the next load or store does, and not x0.
// zihintntl.adoc norm:ntl_target_definition, ntl_compressed_variants
PROBE(Zihintntl)
{
    *(volatile ulong *)page = 0;
#define NTL(ext, hint) RUN(ext, hint "\n sd %[y], 0(%[x])\n" hint "\n ld %[r], 0(%[x])\n add %[r], %[r], x0", page, __LINE__, __LINE__)
    CHECK(NTL("zihintntl", "ntl.p1"));
    CHECK(NTL("zihintntl", "ntl.pall"));
    CHECK(NTL("zihintntl", "ntl.s1"));
    CHECK(NTL("zihintntl", "ntl.all"));
    if (EXISTS("zca", "c.nop\n c.nop")) {
        CHECK(NTL("zihintntl, +zca", "c.ntl.p1\n c.ntl.pall"));
        CHECK(NTL("zihintntl, +zca", "c.ntl.s1\n c.ntl.all"));
    }
    return 0;
}

// All 40 MOPs write 0 (Zicfiss redefines two of them, but not in M-mode). zimop.adoc norm:Zimop_mop-r_op, Zimop_mop-rr_op
PROBE(Zimop)
{
    CHECK(RUN("zimop", "li %[r], 0\n .irp n, 0,1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16,17,18,19,20,21,22,23,24,25,26,27,28,29,30,31\n"
                       "li t0, -1\n mop.r.\\n t0, %[x]\n or %[r], %[r], t0\n .endr", 0x1234, 0, 0));
    CHECK(RUN("zimop", "li %[r], 0\n .irp n, 0,1,2,3,4,5,6,7\n"
                       "li t0, -1\n mop.rr.\\n t0, %[x], %[y]\n or %[r], %[r], t0\n .endr", 0x1234, 0x5678, 0));
    return 0;
}

// Runs each C.MOP.n with a known value in x<n>; the result is 0 when none was changed.
static ulong all_cmops(ulong diff)
{
    asm volatile(ARCH("zcmop", "mv t1, x3\n c.mop.3\n xor t1, t1, x3\n or %0, %0, t1\n"
                               ".irp n, 1,5,7,9,11,13,15\n li x\\n, 1000 + \\n\n c.mop.\\n\n"
                               "addi x\\n, x\\n, -(1000 + \\n)\n or %0, %0, x\\n\n .endr\n .balign 4")
                 : "+r"(diff) :: "t1", "x1", "x5", "x7", "x9", "x11", "x13", "x15");
    return diff;
}

// The eight C.MOPs write no register. zcmop.adoc norm:Zcmop_op, Zcmop_instr_write
PROBE(Zcmop)
{
    CHECK(run(M, all_cmops, 0) == OK && last.a0 == 0);
    return 0;
}

// ---- bit manipulation ----

// zba.adoc norm:Zba_insns_tbl; .uw uses the low word of rs1, zero-extended
PROBE(Zba)
{
    const ulong x = 0xffffffff80000001;
    CHECK(RRR("zba", "sh1add", x, 100, 0xffffffff00000066));
    CHECK(RRR("zba", "sh2add", x, 100, 0xfffffffe00000068));
    CHECK(RRR("zba", "sh3add", x, 100, 0xfffffffc0000006c));
    CHECK(RRR("zba", "add.uw", x, 100, 0x80000065));
    CHECK(RRR("zba", "sh1add.uw", x, 100, 0x100000066));
    CHECK(RRR("zba", "sh2add.uw", x, 100, 0x200000068));
    CHECK(RRR("zba", "sh3add.uw", x, 100, 0x40000006c));
    CHECK(RR("zba", "slli.uw", x, ", 4", 0x800000010));
    return 0;
}

// All instructions of zbb.adoc norm:Zbb_*_insns_tbl; counts of 0 give the width, word forms sign-extend
PROBE(Zbb)
{
    CHECK(RRR("zbb", "andn", 0xff, 0x0f, 0xf0));
    CHECK(RRR("zbb", "orn", 1, ~0xf0ul, 0xf1));
    CHECK(RRR("zbb", "xnor", 0xff, 0x0f, ~0xf0ul));
    CHECK(RR("zbb", "clz", 1, "", 63));
    CHECK(RR("zbb", "clz", 0, "", 64));
    CHECK(RR("zbb", "clzw", 0xffffffff00000001, "", 31));
    CHECK(RR("zbb", "ctz", 1ul << 40, "", 40));
    CHECK(RR("zbb", "ctz", 0, "", 64));
    CHECK(RR("zbb", "ctzw", 1ul << 40, "", 32));
    CHECK(RR("zbb", "cpop", 0xff000000000000ff, "", 16));
    CHECK(RR("zbb", "cpopw", 0xff000000000000ff, "", 8));
    CHECK(RRR("zbb", "max", -1, 1, 1));
    CHECK(RRR("zbb", "maxu", -1, 1, -1));
    CHECK(RRR("zbb", "min", -1, 1, -1));
    CHECK(RRR("zbb", "minu", -1, 1, 1));
    CHECK(RR("zbb", "sext.b", 0x180, "", -128));
    CHECK(RR("zbb", "sext.h", 0x18000, "", -32768));
    CHECK(RR("zbb", "zext.h", 0x18000, "", 0x8000));
    CHECK(RRR("zbb", "rol", 0x8000000000000001, 65, 3));
    CHECK(RRR("zbb", "ror", 0x8000000000000001, 65, 0xc000000000000000));
    CHECK(RR("zbb", "rori", 1, ", 1", 1ul << 63));
    CHECK(RRR("zbb", "rolw", 0x40000000, 33, W(0x80000000)));
    CHECK(RRR("zbb", "rorw", 0xffffffff00000001, 1, W(0x80000000)));
    CHECK(RR("zbb", "roriw", 0xffffffff00000100, ", 8", 1));
    CHECK(RR("zbb", "orc.b", 0x0001800000100200, "", 0x00ffff0000ffff00));
    CHECK(RR("zbb", "rev8", 0x0102030405060708, "", 0x0807060504030201));
    return 0;
}

// zbs.adoc norm:Zbs_insns_tbl; only the low 6 bits of rs2 are the index
PROBE(Zbs)
{
    CHECK(RRR("zbs", "bset", 0, 64 + 63, 1ul << 63));
    CHECK(RR("zbs", "bseti", 1, ", 40", 1ul << 40 | 1));
    CHECK(RRR("zbs", "bclr", ~0ul, 64 + 32, ~(1ul << 32)));
    CHECK(RR("zbs", "bclri", ~0ul, ", 63", ~0ul >> 1));
    CHECK(RRR("zbs", "binv", 5, 0, 4));
    CHECK(RR("zbs", "binvi", 0, ", 50", 1ul << 50));
    CHECK(RRR("zbs", "bext", 1ul << 33, 64 + 33, 1));
    CHECK(RR("zbs", "bexti", ~(1ul << 45), ", 45", 0));
    return 0;
}

// B is Zba, Zbb and Zbs, and misa.B says so. b-st-ext.adoc norm:B_extension_composition; machine.adoc norm:misa_extensions_enc_tbl
PROBE(B)
{
    CHECK(MISA('B'));
    CHECK(RRR("zba", "sh1add", 5, 100, 110));
    CHECK(RRR("zbb", "andn", 0xff, 0x0f, 0xf0));
    CHECK(RRR("zbs", "bset", 0, 5, 32));
    return 0;
}

// ---- atomics ----

#define MEM(a) (*(volatile ulong *)(a))
// An atomic instruction with rd = %[r] and source y on memory that holds `old`: rd is `rd_`, memory becomes `new_`.
#define AMO(ext, insn, old, y_, rd_, new_) ({ MEM(page) = (old); \
    RUN(ext, "mv %[r], x0\n" insn " %[r], %[y], (%[x])", page, y_, rd_) && MEM(page) == (ulong)(new_); })
// The access traps because of its address. The cause may also be an access fault (machine.adoc norm:pma_mag_exc), and then
// mtval may be the part of the access that faulted (norm:mtval_vaddr_wr_misaligned_addr). mtval may always be 0.
#define TRAPS(ext, insn, addr, misaligned, fault) ({ \
    ulong c_ = TRY(ARCH(ext, "li t0, 1\n" insn), OUT(), IN([x] "r"(addr))); \
    (c_ == (misaligned) || c_ == (fault)) && (last.tval == 0 || last.tval - (ulong)(addr) < (c_ == (fault) ? 16ul : 1ul)); })
// Naturally misaligned addresses for the checks above are chosen across this one: no granule is that large (see Zama16b).
#define EDGE (page + 4096)

// Nine operations on words and doublewords: old value (sign-extended) to rd, result to memory, only the bytes of the operand.
// Misaligned ones trap, unless the hart has a misaligned atomicity granule (then see Zama16b:across). zaamo.adoc
// norm:amo_op, amo_operand_size, amo_ops_supported, amo_alignment
PROBE(Zaamo)
{
    const ulong m = 0x1122334480000005;
    CHECK(AMO("zaamo", "amoswap.d", m, 9, m, 9));
    CHECK(AMO("zaamo", "amoadd.d", m, -5, m, 0x1122334480000000));
    CHECK(AMO("zaamo", "amoand.d", m, 0xff, m, 5));
    CHECK(AMO("zaamo", "amoor.d", m, 0xff, m, 0x11223344800000ff));
    CHECK(AMO("zaamo", "amoxor.d", m, -1, m, ~m));
    CHECK(AMO("zaamo", "amomin.d", m, -1, m, -1));
    CHECK(AMO("zaamo", "amomax.d", m, -1, m, m));
    CHECK(AMO("zaamo", "amominu.d", m, -1, m, m));
    CHECK(AMO("zaamo", "amomaxu.d", m, -1, m, -1));
    CHECK(AMO("zaamo", "amoswap.w", m, 0x7700000009, W(m), 0x1122334400000009));
    CHECK(AMO("zaamo", "amoadd.w", m, 0x7780000000, W(m), 0x1122334400000005));
    CHECK(AMO("zaamo", "amoand.w", m, 0xff, W(m), 0x1122334400000005));
    CHECK(AMO("zaamo", "amoor.w", m, 0xff, W(m), 0x11223344800000ff));
    CHECK(AMO("zaamo", "amoxor.w", m, 0x77ffffffff, W(m), 0x112233447ffffffa));
    CHECK(AMO("zaamo", "amomin.w", m, 1, W(m), m));
    CHECK(AMO("zaamo", "amomax.w", m, 1, W(m), 0x1122334400000001));
    CHECK(AMO("zaamo", "amominu.w", m, 0x7700000001, W(m), 0x1122334400000001));
    CHECK(AMO("zaamo", "amomaxu.w", m, 0x7700000001, W(m), m));
    CHECK(AMO("zaamo", "amoadd.d.aqrl", 1, 2, 1, 3));
    MEM(page) = MEM(page + 8) = MEM(page + 16) = 0;
    if (!RUN("zaamo", "amoor.w %[r], x0, (%[x])", page + 1, 0, 0)) {
        CHECK(TRAPS("zaamo", "amoswap.d t0, t0, (%[x])", page + 12, MISALIGNED_STORE, STORE_FAULT));
        CHECK(TRAPS("zaamo", "amoswap.w t0, t0, (%[x])", page + 14, MISALIGNED_STORE, STORE_FAULT));
        CHECK(MEM(page + 8) == 0 && MEM(page + 16) == 0);
    }
    return 0;
}

// A constrained LR/SC loop that adds y to memory and has to get through in 1000 rounds; r is the value of the last LR.
#define LRSC_ADD(w, addr, y_, want) RUN("zalrsc", \
    "li t1, 1000\n1: lr." w " %[r], (%[x])\n add t0, %[r], %[y]\n sc." w " t0, t0, (%[x])\n beqz t0, 2f\n addi t1, t1, -1\n" \
    "bnez t1, 1b\n li %[r], 0x666\n2:", addr, y_, want)

// LR and SC of words and doublewords; an SC ends the reservation, so a second one fails with a nonzero code and does not store.
// zalrsc.adoc norm:lr-w_op, sc-w_success, sc-w_failure, sc_reservation_invalidate, lr_sc_rv64, lr_sc_alignment
PROBE(Zalrsc)
{
    ulong code;
    MEM(page) = 0x1122334480000005;
    CHECK(LRSC_ADD("d", page, 1, 0x1122334480000005) && MEM(page) == 0x1122334480000006);
    CHECK(LRSC_ADD("w", page, 1, W(0x80000006)) && MEM(page) == 0x1122334480000007);
    CHECK(LRSC_ADD("d.aqrl", page, 1, 0x1122334480000007));
    CHECK(TRY(ARCH("zalrsc", "lr.d t0, (%[x])\n sc.d t0, t0, (%[x])\n sc.d %[r], x0, (%[x])"),
              OUT([r] "=&r"(code)), IN([x] "r"(page))) == OK && code != 0);
    CHECK(TRY(ARCH("zalrsc", "lr.w t0, (%[x])\n sc.w t0, t0, (%[x])\n sc.w %[r], x0, (%[x])"),
              OUT([r] "=&r"(code)), IN([x] "r"(page))) == OK && code != 0);
    CHECK(MEM(page) == 0x1122334480000008);
    CHECK(TRAPS("zalrsc", "lr.d t0, (%[x])", page + 4, MISALIGNED_LOAD, LOAD_FAULT));
    CHECK(TRAPS("zalrsc", "lr.w t0, (%[x])", page + 2, MISALIGNED_LOAD, LOAD_FAULT));
    CHECK(TRAPS("zalrsc", "sc.d t0, t0, (%[x])", page + 4, MISALIGNED_STORE, STORE_FAULT));
    return 0;
}

// An SC that has no reservation still needs an address that can be written. zalrsc.adoc norm:sc_retire_permission
PROBE_PART(Zalrsc, no_memory)
{
    CHECK(TRAPS("zalrsc", "sc.w t0, t0, (%[x])", NO_MEMORY, STORE_FAULT, STORE_FAULT));
    CHECK(TRAPS("zalrsc", "sc.d t0, t0, (%[x])", NO_MEMORY, STORE_FAULT, STORE_FAULT));
    return 0;
}

// A is Zaamo and Zalrsc, and misa.A says so. a-st-ext.adoc norm:A_comprises; machine.adoc norm:misa_extensions_enc_tbl
PROBE(A)
{
    CHECK(MISA('A'));
    CHECK(AMO("zaamo", "amoadd.d", 1, 2, 1, 3));
    CHECK(LRSC_ADD("d", page, 1, 3) && MEM(page) == 4);
    return 0;
}

// After an LR at `lr`, an SC at `sc` fails and does not store.
static int sc_fails(u8 *lr, u8 *sc)
{
    ulong code = 0;
    MEM(sc) = 5;
    TRY(ARCH("zalrsc", "lr.d t0, (%[x])\n sc.d %[r], x0, (%[y])"), OUT([r] "=&r"(code)), IN([x] "r"(lr), [y] "r"(sc)));
    return last.cause == OK && code != 0 && MEM(sc) == 5;
}

// The reservation set is an aligned block of at most `size` bytes: an SC outside of the block of the LR fails, on both sides
// and from both ends of the block. That an SC works at all is checked first.
static int reservation_at_most(int size)
{
    u8 *block = page + 1024;
    MEM(block) = 1;
    CHECK(LRSC_ADD("d", block, 1, 1) && MEM(block) == 2);
    CHECK(sc_fails(block, block + size));
    CHECK(sc_fails(block, block - 8));
    CHECK(sc_fails(block + size - 8, block + size));
    CHECK(sc_fails(block + size - 8, block - 8));
    CHECK(sc_fails(block, block + 4096));
    return 0;
}

PROBE(Za64rs) { return reservation_at_most(64); }    // zars.adoc norm:Za64rs_res_set_req
PROBE(Za128rs) { return reservation_at_most(128); }  // zars.adoc norm:Za128rs_res_set_req

static ulong wrs_nto(ulong a) { asm volatile(ARCH("zawrs", "wrs.nto")); return a; }
static ulong wrs_sto(ulong a) { asm volatile(ARCH("zawrs, +zalrsc", "lr.d t0, (%0)\n wrs.sto") :: "r"(a) : "t0"); return a; }

// WRS.STO ends by itself although the reservation is valid; WRS.NTO does not wait without a reservation. Both work in U-mode;
// with mstatus.TW = 1 WRS.NTO may trap there, WRS.STO may not. An enabled pending interrupt ends WRS.NTO with a valid reservation,
// also while mstatus.MIE = 0. zawrs.adoc norm:Zawrs_wrs-nto_stall_exec, Zawrs_all_priv_modes, Zawrs_wrs-sto_stall_duration,
// Zawrs_exec_resume_rules, Zawrs_priv_illegal_instr_excp
PROBE(Zawrs)
{
    CHECK(RUN("zawrs, +zalrsc", "lr.d t0, (%[x])\n li %[r], 3\n wrs.sto", page, 0, 3));
    CHECK(RUN("zawrs, +zalrsc", "sc.d t0, x0, (%[x])\n li %[r], 4\n wrs.nto", page, 0, 4));
    try_csrw(0x304, 2);  // supervisor software interrupt, in M-mode without delegation
    try_csrw(0x344, 2);
    if (csrr(0x304) & csrr(0x344) & 2)
        CHECK(RUN("zawrs, +zalrsc", "lr.d t0, (%[x])\n li %[r], 5\n wrs.nto", page, 0, 5));
    try_csrw(0x344, 0);
    try_csrw(0x304, 0);
    CHECK(fine(run(U, wrs_sto, page)));
    TRY(ARCH("zalrsc", "sc.d t0, x0, (%[x])"), OUT(), IN([x] "r"(page)));
    CHECK(fine(run(U, wrs_nto, 0)));
    csrs(0x300, MSTATUS_TW);
    CHECK(fine(run(U, wrs_sto, page)));
    TRY(ARCH("zalrsc", "sc.d t0, x0, (%[x])"), OUT(), IN([x] "r"(page)));
    ulong c = run(U, wrs_nto, 0);
    CHECK(fine(c) || c == ILLEGAL);
    return 0;
}

// With mstatus.TW = 1 WRS.NTO may trap in U-mode, and stval then has the instruction. sstvala.adoc
// norm:Sstvala_stval_faulting_instruction, zawrs.adoc norm:Zawrs_priv_illegal_instr_excp
PROBE_PART(Zawrs, tval)
{
    CHECK(EXISTS("zawrs", "wrs.nto"));
    if (try_csrw(0x302, 1ul << ILLEGAL) != OK || try_csrw(0x105, s_trap) != OK)
        return 0;  // no S-mode
    csrs(0x300, MSTATUS_TW);
    ulong c = run(U, wrs_nto, 0);
    CHECK(c == OK || (c == S_TRAP && strap.cause == ILLEGAL && strap.tval == 0xd00073));
    return 0;
}

// AMOCAS.W/D/Q: stores only when the old value is equal; .W compares and stores the low words and sign-extends; a pair
// x0 reads as 0 and is not written; misaligned addresses trap.
// zacas.adoc norm:Zacas_rv64_amocas-w_op, -d_op, -q_op, Zacas_rv64_amocas-q_rs2_frst_reg_x0, -q_rd_frst_reg_x0,
// Zacas_amocas_rs1_addr_alignment
#define CAS(ext, insn, old, expect, y_, rd_, new_) ({ MEM(page) = (old); ulong r_ = (ulong)(expect); \
    TRY(ARCH(ext, insn " %[r], %[y], (%[x])"), OUT([r] "+&r"(r_)), IN([x] "r"(page), [y] "r"((ulong)(y_)))) == OK \
        && r_ == (ulong)(rd_) && MEM(page) == (ulong)(new_); })
static int cas_q(ulong e0, ulong e1, ulong want0, ulong want1)
{
    register ulong a2 asm("a2") = e0, a3 asm("a3") = e1, a4 asm("a4") = 7, a5 asm("a5") = 8;
    MEM(page) = 1;
    MEM(page + 8) = 2;
    TRY(ARCH("zacas", "amocas.q a2, a4, (%[x])"), OUT("+r"(a2), "+r"(a3)), IN([x] "r"(page), "r"(a4), "r"(a5)));
    return last.cause == OK && a2 == 1 && a3 == 2 && MEM(page) == want0 && MEM(page + 8) == want1;
}
// {0, 0} becomes {7, 8} with rd = x0, and {0, 0} again with rs2 = x0. x1 is not 0 and no part of either pair.
static ulong cas_x0(ulong a)
{
    asm volatile(ARCH("zacas", "li ra, 5\n li a4, 7\n li a5, 8\n amocas.q x0, a4, (%0)\n amocas.q a4, x0, (%0)\n"
                               "addi ra, ra, -5\n addi a4, a4, -7\n addi a5, a5, -8\n or %0, ra, a4\n or %0, %0, a5")
                 : "+r"(a) :: "ra", "a4", "a5", "memory");
    return a;
}
PROBE(Zacas)
{
    const ulong m = 0x1122334480000005;
    CHECK(CAS("zacas", "amocas.d", m, m, 9, m, 9));
    CHECK(CAS("zacas", "amocas.d", m, 5, 9, m, m));
    CHECK(CAS("zacas", "amocas.w", m, 0x9980000005, 0x9900000009, W(m), 0x1122334400000009));
    CHECK(CAS("zacas", "amocas.w", m, 0x9900000005, 9, W(m), m));
    CHECK(cas_q(1, 2, 7, 8));
    CHECK(cas_q(1, 3, 1, 2));
    CHECK(cas_q(3, 2, 1, 2));
    MEM(page) = MEM(page + 8) = 0;
    CHECK(run(M, cas_x0, page) == OK && last.a0 == 0 && MEM(page) == 0 && MEM(page + 8) == 0);
    CHECK(TRAPS("zacas", "amocas.q x0, x0, (%[x])", EDGE - 8, MISALIGNED_STORE, STORE_FAULT));
    CHECK(TRAPS("zacas", "amocas.d t0, t0, (%[x])", EDGE - 4, MISALIGNED_STORE, STORE_FAULT));
    CHECK(TRAPS("zacas", "amocas.w t0, t0, (%[x])", EDGE - 2, MISALIGNED_STORE, STORE_FAULT));
    return 0;
}

// With rd = x0 the old value is dropped, and x0 is still 0 in the instructions that follow. zacas.adoc; rv32.adoc norm:x0eq0
PROBE_PART(Zacas, x0)
{
    MEM(page) = 0x1234;
    CHECK(RUN("zacas", "amocas.d x0, x0, (%[x])\n mv %[r], x0", page, 0, 0));
    MEM(page + 8) = 0x55;
    CHECK(RUN("zacas", "amocas.q x0, x0, (%[x])\n mv %[r], x0", page, 0, 0));
    return 0;
}

// Byte and halfword AMOs: the old value sign-extended to rd, the other bytes unchanged, the high bits of rs2 ignored;
// AMOCAS.B/H when Zacas is there. zabha.adoc norm:Zabha_rd_sign_extension, Zabha_amocas-bh_ignore_bits, Zabha_rs1_align_addr
PROBE(Zabha)
{
    const ulong m = 0x1122334455667785, h = 0x1122334455668005;
    CHECK(AMO("zabha", "amoswap.b", m, 0x7709, W(0xffffff85), 0x1122334455667709));
    CHECK(AMO("zabha", "amoadd.b", m, 0x80, W(0xffffff85), 0x1122334455667705));
    CHECK(AMO("zabha", "amoand.b", m, 0x0f, W(0xffffff85), 0x1122334455667705));
    CHECK(AMO("zabha", "amoor.b", m, 0x0f, W(0xffffff85), 0x112233445566778f));
    CHECK(AMO("zabha", "amoxor.b", m, 0x7780, W(0xffffff85), 0x1122334455667705));
    CHECK(AMO("zabha", "amomin.b", m, 0x7701, W(0xffffff85), m));
    CHECK(AMO("zabha", "amomax.b", m, 0x7701, W(0xffffff85), 0x1122334455667701));
    CHECK(AMO("zabha", "amominu.b", m, 0x7701, W(0xffffff85), 0x1122334455667701));
    CHECK(AMO("zabha", "amomaxu.b", m, 0x7701, W(0xffffff85), m));
    CHECK(AMO("zabha", "amoswap.h", h, 0x770009, W(0xffff8005), 0x1122334455660009));
    CHECK(AMO("zabha", "amoadd.h", h, 0x8000, W(0xffff8005), 0x1122334455660005));
    CHECK(AMO("zabha", "amoand.h", h, 0x0f, W(0xffff8005), 0x1122334455660005));
    CHECK(AMO("zabha", "amoor.h", h, 0x0f, W(0xffff8005), 0x112233445566800f));
    CHECK(AMO("zabha", "amoxor.h", h, 0x778000, W(0xffff8005), 0x1122334455660005));
    CHECK(AMO("zabha", "amomin.h", h, 0x770001, W(0xffff8005), h));
    CHECK(AMO("zabha", "amomax.h", h, 0x770001, W(0xffff8005), 0x1122334455660001));
    CHECK(AMO("zabha", "amominu.h", h, 0x770001, W(0xffff8005), 0x1122334455660001));
    CHECK(AMO("zabha", "amomaxu.h", h, 0x770001, W(0xffff8005), h));
    CHECK(TRAPS("zabha", "amoadd.h t0, t0, (%[x])", EDGE - 1, MISALIGNED_STORE, STORE_FAULT));
    if (EXISTS("zacas", "li t0, 0\n amocas.d t0, x0, (sp)")) {
        CHECK(CAS("zabha, +zacas", "amocas.b", m, 0x7785, 0x7709, W(0xffffff85), 0x1122334455667709));
        CHECK(CAS("zabha, +zacas", "amocas.b", m, 0x84, 9, W(0xffffff85), m));
        CHECK(CAS("zabha, +zacas", "amocas.h", h, 0x778005, 0x770009, W(0xffff8005), 0x1122334455660009));
        CHECK(CAS("zabha, +zacas", "amocas.h", h, 0x8004, 9, W(0xffff8005), h));
    }
    return 0;
}

// ---- main memory properties ----

// Main memory takes AMOs of the highest class, AMOArithmetic. ziccamoa.adoc norm:Ziccamoa_amo_pma; machine.adoc norm:pma_amo_levels
PROBE(Ziccamoa)
{
    CHECK(AMO("zaamo", "amoswap.w", 1, 2, 1, 2));
    CHECK(AMO("zaamo", "amoand.d", 7, 2, 7, 2));
    CHECK(AMO("zaamo", "amoadd.d", 7, 2, 7, 9));
    CHECK(AMO("zaamo", "amomaxu.d", 7, -1, 7, -1));
    MEM(page2 + 0xfff8) = 1;
    CHECK(RUN("zaamo", "amoadd.d %[r], %[y], (%[x])", page2 + 0xfff8, 5, 1) && MEM(page2 + 0xfff8) == 6);
    return 0;
}

// Main memory takes AMOCAS up to 16 bytes (AMOCASQ). ziccamoc.adoc norm:Ziccamoc_casq_pma
PROBE(Ziccamoc)
{
    CHECK(CAS("zacas", "amocas.w", 1, 1, 2, 1, 2));
    CHECK(CAS("zacas", "amocas.d", 1, 1, 2, 1, 2));
    CHECK(cas_q(1, 2, 7, 8));
    CHECK(cas_q(1, 3, 1, 2));
    return 0;
}

// Every constrained LR/SC loop in main memory succeeds in the end. ziccrse.adoc norm:Ziccrse_rsrv_eventual
PROBE(Ziccrse)
{
    MEM(page) = MEM(page2 + 0xfff8) = 0;
    for (int i = 0; i < 100; i++) {
        CHECK(LRSC_ADD("d", page, 1, i) && MEM(page) == i + 1ul);
        CHECK(LRSC_ADD("w", page2 + 0xfff8, 1, i) && MEM(page2 + 0xfff8) == i + 1ul);
    }
    return 0;
}

// The n bytes at p, put together byte by byte
static ulong bytes(const volatile u8 *p, int n)
{
    ulong v = 0;
    while (n--)
        v = v << 8 | p[n];
    return v;
}
static void pattern(volatile u8 *p, int n)
{
    for (int i = 0; i < n; i++)
        p[i] = i * 8 - i + 0x81;  // different bytes, without a multiply
}

// Load and store of n bytes at p without a trap and with the right bytes. The neighbours are not touched.
#define MISALIGNED(p, n, load, store) ({ \
    pattern((p) - 8, 24); \
    ulong want_ = bytes(p, n), before_ = bytes((p) - 8, 8), after_ = bytes((p) + (n), 8); \
    RUN(BASE, load " %[r], 0(%[x])", p, 0, want_) && RUN(BASE, store " %[y], 0(%[x])\n li %[r], 0", p, 0x1f2e3d4c5b6a7988, 0) && \
        bytes(p, n) == (0x1f2e3d4c5b6a7988 & ~0ul >> (64 - 8 * (n))) && \
        bytes((p) - 8, 8) == before_ && bytes((p) + (n), 8) == after_; })

// Loads and stores at every misaligned address of a cache block, and across a page, also when translation puts the two pages
// far apart. The hart has to do it itself: a platform may emulate them in M-mode, but here is no firmware for that.
// zicclsm.adoc norm:Zicclsm_misaligned_support
PROBE(Zicclsm)
{
    for (u8 *p = page + 4096 - 64; p < page + 4096 + 16; p++) {
        CHECK(MISALIGNED(p, 2, "lhu", "sh"));
        CHECK(MISALIGNED(p, 4, "lwu", "sw"));
        CHECK(MISALIGNED(p, 8, "ld", "sd"));
    }
    if (EXISTS("d", "fmv.d.x ft0, x0")) {
        pattern(page + 4088, 16);
        CHECK(RUN("d", "fld ft0, 0(%[x])\n fsd ft0, 0(%[y])\n ld %[r], 0(%[y])", page + 4091, page + 1, bytes(page + 4091, 8)));
    }
    if (paging()) {
        leaf[0] = PTE(page, RW_AD);
        leaf[1] = PTE(page2, RW_AD);
        fence_vma();
        MEM(page + 4088) = MEM(page2) = ~0ul;
        CHECK(run(S, poke, TEST_VA + 4093) == OK);  // stores 0x55
        CHECK(MEM(page + 4088) == 0x000055ffffffffff && MEM(page2) == 0xffffff0000000000);
        page2[4] = 0x81;
        CHECK(run(S, peek, TEST_VA + 4093) == OK && last.a0 == 0x8100000000000055);
    }
    return 0;
}

// The same for vector accesses, when there are any. The NOTE in zicclsm.adoc includes them.
PROBE_PART(Zicclsm, vector)
{
    if (!EXISTS("zve32x", "vsetivli x0, 4, e32, m8, ta, ma"))
        return 0;
    pattern(page + 4080, 32);
    MEM(page + 8176) = MEM(page + 8184) = MEM(page + 8192) = 0;
    // m8: 4 elements fit whatever VLEN is
    CHECK(TRY(ARCH("zve32x", "vsetivli x0, 4, e32, m8, ta, ma\n vle32.v v8, (%[x])\n vse32.v v8, (%[y])"),
              OUT(), IN([x] "r"(page + 4089), [y] "r"(page + 8191 - 8))) == OK);
    for (int i = 0; i < 16; i++)
        CHECK(page[4089 + i] == page[8191 - 8 + i]);
    return 0;
}

// Misaligned loads, stores and AMOs within 16 aligned bytes do not trap and have the right result. That they are atomic
// cannot be seen by one hart. zama.adoc norm:Zama16b_mag; machine.adoc norm:pma_mag_op_within
PROBE(Zama16b)
{
    u8 *block = page + 64;
    for (int i = 0; i <= 14; i++) {
        CHECK(MISALIGNED(block + i, 2, "lhu", "sh"));
        CHECK(i > 12 || MISALIGNED(block + i, 4, "lwu", "sw"));
        CHECK(i > 8 || MISALIGNED(block + i, 8, "ld", "sd"));
    }
    if (!have_amo())
        return 0;
    for (int i = 0; i <= 12; i++) {
        pattern(block, 16);
        ulong old = bytes(block + i, 4);
        CHECK(RUN("zaamo", "amoadd.w %[r], %[y], (%[x])", block + i, 1, W(old)) && bytes(block + i, 4) == old + 1);
        if (i > 8)
            continue;
        old = bytes(block + i, 8);
        CHECK(RUN("zaamo", "amoadd.d %[r], %[y], (%[x])", block + i, 1, old) && bytes(block + i, 8) == old + 1);
    }
    return 0;
}

// The parts below are about AMOs only: nothing to test when the hart has none.
static int misaligned_amo(void) { MEM(page) = 0; return !have_amo() || RUN("zaamo", "amoor.w %[r], x0, (%[x])", page + 1, 0, 0); }

// An AMO across a page boundary, so in no granule, traps and changes nothing. machine.adoc norm:pma_mag_op_amo
PROBE_PART(Zama16b, across)
{
    CHECK(misaligned_amo());
    if (!have_amo())
        return 0;
    MEM(EDGE - 8) = MEM(EDGE) = 0;
    CHECK(TRAPS("zaamo", "amoswap.w t0, t0, (%[x])", EDGE - 3, MISALIGNED_STORE, STORE_FAULT));
    CHECK(TRAPS("zaamo", "amoswap.d t0, t0, (%[x])", EDGE - 7, MISALIGNED_STORE, STORE_FAULT));
    CHECK(MEM(EDGE - 8) == 0 && MEM(EDGE) == 0);
    return 0;
}

// Misaligned within the granule also for AMOCAS and the halfword AMOs, when they are there: it covers Zacas and Zabha too.
// machine.adoc norm:pma_mag_insts
PROBE_PART(Zama16b, amocas)
{
    CHECK(misaligned_amo());
    if (!EXISTS("zacas", "li t0, 0\n amocas.d t0, x0, (sp)"))
        return 0;
    MEM(page) = MEM(page + 8) = 0;
    CHECK(TRY(ARCH("zacas", "li t0, 0\n li t1, 5\n amocas.w t0, t1, (%[x])"), OUT(), IN([x] "r"(page + 1))) == OK && page[1] == 5);
    CHECK(TRY(ARCH("zacas", "li t0, 0\n li t1, 5\n amocas.d t0, t1, (%[x])"), OUT(), IN([x] "r"(page + 7))) == OK && page[7] == 5);
    return 0;
}

PROBE_PART(Zama16b, zabha)
{
    CHECK(misaligned_amo());
    if (!EXISTS("zabha", "amoor.b x0, x0, (sp)"))
        return 0;
    MEM(page) = 0;
    CHECK(TRY(ARCH("zabha", "li t0, 5\n amoadd.h x0, t0, (%[x])"), OUT(), IN([x] "r"(page + 1))) == OK && page[1] == 5);
    return 0;
}

// ---- cache blocks ----

#define CBO(name, ext, insn) \
    static ulong name(ulong a) { asm volatile(ARCH(ext, insn " (%0)") :: "r"(a) : "memory"); return a; }
CBO(cbo_clean, "zicbom", "cbo.clean")
CBO(cbo_flush, "zicbom", "cbo.flush")
CBO(cbo_inval, "zicbom", "cbo.inval")
CBO(cbo_zero, "zicboz", "cbo.zero")

#define MENVCFG 0x30a
#define SENVCFG 0x10a
#define HENVCFG 0x60a
#define CBIE_FLUSH (1ul << 4)
#define CBIE_INVAL (3ul << 4)
#define CBCFE (1ul << 6)
#define CBZE (1ul << 7)

// Below M-mode the instruction traps until the field is set in menvcfg, for U-mode also in senvcfg, and with V = 1 also in
// henvcfg. Modes that the hart does not have are skipped.
static int gated(ulong (*cbo)(ulong), ulong field)
{
    int has_s = have_s();
    CHECK(gives(run(S, cbo, page), ILLEGAL));
    CHECK(gives(run(U, cbo, page), ILLEGAL));
    CHECK(gives(run(VS, cbo, page), ILLEGAL));
    try_csrw(MENVCFG, field);
    CHECK(fine(run(S, cbo, page)));
    CHECK(gives(run(U, cbo, page), has_s ? ILLEGAL : OK));
    CHECK(gives(run(VS, cbo, page), VIRTUAL_INSN));
    try_csrw(SENVCFG, field);
    CHECK(fine(run(U, cbo, page)));
    CHECK(gives(run(VU, cbo, page), VIRTUAL_INSN));
    try_csrw(HENVCFG, field);
    CHECK(fine(run(VS, cbo, page)));
    CHECK(fine(run(VU, cbo, page)));
    try_csrw(SENVCFG, 0);
    CHECK(gives(run(VU, cbo, page), VIRTUAL_INSN));
    try_csrw(MENVCFG, 0);
    try_csrw(HENVCFG, 0);
    return 0;
}

// The instruction in S-mode under Sv39 on a page with this PTE. The address is not aligned. NO_MODE without S or Sv39.
#define CBO_VA (TEST_VA + 0x45)
static ulong cbo_paged(ulong (*cbo)(ulong), ulong pte)
{
    ulong c = NO_MODE;
    if (paging()) {
        try_csrw(MENVCFG, CBIE_FLUSH | CBCFE | CBZE);
        leaf[0] = pte;
        fence_vma();
        c = run(S, cbo, CBO_VA);
        csrw(0x180, 0);
        fence_vma();
    }
    return c;
}

// The zero bytes in an area of ones, after CBO.ZERO on `at`: exactly one aligned block that contains `at`. Value: its size.
static int zeroed_block(ulong at)
{
    int from, size = 0;
    for (int i = 0; i < 8192; i++)
        page[i] = 0xff;
    if (TRY(ARCH("zicboz", "cbo.zero (%[x])"), OUT(), IN([x] "r"(page + at))) != OK)
        return 0;
    for (from = 0; from < 8192 && page[from]; from++) {}
    while (from + size < 8192 && !page[from + size])
        size++;
    for (int i = from + size; i < 8192; i++)
        if (!page[i])
            return 0;
    int aligned = (size & (size - 1)) == 0 && (from & (size - 1)) == 0;
    return aligned && (int)at >= from && (int)at < from + size ? size : 0;
}

// Zeroes the block that contains the address, which need not be aligned, and the enables for lower modes work.
// cmo.adoc norm:cbo-zero_op, cbo-zero_unaligned, cbo-zero_basedon_xenvcfg_cbze
PROBE(Zicboz)
{
    CHECK(zeroed_block(4096));
    CHECK(zeroed_block(4096 + 1023));
    return gated(cbo_zero, CBZE);
}

// It needs write permission and faults as a store. cmo.adoc norm:cbz_access, cbz_unperm_fault
PROBE_PART(Zicboz, fault)
{
    MEM(page) = MEM(page + 0x40) = 1;
    ulong c = cbo_paged(cbo_zero, PTE(page, RW_AD));
    CHECK(c == NO_MODE || (c == OK && MEM(page + 0x40) == 0));
    CHECK(gives(cbo_paged(cbo_zero, PTE(page, PV | PR | PA | PD)), STORE_PAGE));
    CHECK(gives(cbo_paged(cbo_zero, 0), STORE_PAGE));
    return 0;
}

// The trap value of a fault is rs1, not the start of the block. cmo.adoc norm:fault_excep_csr
PROBE_PART(Zicboz, tval)
{
    CHECK(cbo_paged(cbo_zero, 0) == NO_MODE || last.tval == CBO_VA);
    ulong c = cbo_paged(cbo_zero, PTE(NO_MEMORY, RW_AD));
    CHECK(c == NO_MODE || (c == STORE_FAULT && last.tval == CBO_VA));
    return 0;
}

// Stores survive CLEAN and FLUSH, an INVAL after a FLUSH, and an INVAL that the CSRs turn into a flush; addresses need not be
// aligned; the enables work. With one hart and no other agent the caches themselves cannot be seen.
// cmo.adoc norm:cbo-clean_op, cbo-flush_op, cbo-flush_unaligned, cbo-inval, cbo-clean_cbo-flush
PROBE(Zicbom)
{
    int bad;
    for (ulong i = 0; i < 8; i++)
        MEM(page + i * 8) = i + 100;
    CHECK(RUN("zicbom", "cbo.clean (%[x])\n ld %[r], 0(%[y])", page + 3, page, 100));
    CHECK(RUN("zicbom", "cbo.flush (%[x])\n ld %[r], 8(%[y])", page + 3, page, 101));
    CHECK(RUN("zicbom", "cbo.inval (%[x])\n ld %[r], 16(%[y])", page + 3, page, 102));
    if ((bad = gated(cbo_clean, CBCFE)) || (bad = gated(cbo_flush, CBCFE)) || (bad = gated(cbo_inval, CBIE_INVAL)))
        return bad;
    try_csrw(MENVCFG, CBIE_FLUSH);
    try_csrw(SENVCFG, CBIE_FLUSH);
    MEM(page) = 200;
    CHECK(fine(run(S, cbo_inval, page + 3)) && MEM(page) == 200);
    MEM(page) = 201;
    try_csrw(MENVCFG, CBIE_INVAL);  // for U-mode senvcfg alone asks for the flush
    CHECK(!have_s() || (fine(run(U, cbo_inval, page + 3)) && MEM(page) == 201));
    try_csrw(MENVCFG, CBIE_FLUSH);
    // CBIE and CBCFE are separate enables
    CHECK(gives(run(S, cbo_clean, page), ILLEGAL));
    try_csrw(MENVCFG, CBCFE);
    CHECK(gives(run(S, cbo_inval, page), ILLEGAL));
    return 0;
}

// Read permission is enough, also with D = 0; without any access they fault as a store. cmo.adoc norm:cbm_access,
// cbm_unperm_fault and the NOTE behind it
PROBE_PART(Zicbom, fault)
{
    CHECK(fine(cbo_paged(cbo_clean, PTE(page, PV | PR | PA))));
    CHECK(fine(cbo_paged(cbo_inval, PTE(page, PV | PR | PA))));
    CHECK(gives(cbo_paged(cbo_clean, 0), STORE_PAGE));
    CHECK(gives(cbo_paged(cbo_flush, 0), STORE_PAGE));
    CHECK(gives(cbo_paged(cbo_inval, 0), STORE_PAGE));
    return 0;
}

// The trap value of a fault is rs1, not the start of the block. cmo.adoc norm:fault_excep_csr
PROBE_PART(Zicbom, tval)
{
    CHECK(cbo_paged(cbo_clean, 0) == NO_MODE || last.tval == CBO_VA);
    CHECK(cbo_paged(cbo_flush, 0) == NO_MODE || last.tval == CBO_VA);
    CHECK(cbo_paged(cbo_inval, 0) == NO_MODE || last.tval == CBO_VA);
    return 0;
}

// Where neither a load nor a store is permitted, it is a store access fault. cmo.adoc norm:cbm_unperm_fault
PROBE_PART(Zicbom, no_memory)
{
    static ulong (*const cbo[])(ulong) = {cbo_clean, cbo_flush, cbo_inval};
    for (int i = 0; i < 3; i++) {
        ulong c = cbo_paged(cbo[i], PTE(NO_MEMORY, RW_AD));
        CHECK(c == NO_MODE || (c == STORE_FAULT && last.tval == CBO_VA));
    }
    return TRY(ARCH("zicbom", "cbo.flush (%[x])"), OUT(), IN([x] "r"(NO_MEMORY))) == STORE_FAULT ? 0 : 1;
}

// 0b10 is reserved in the WARL field CBIE. machine.adoc norm:menvcfg_cbie_warl_op, supervisor.adoc norm:senvcfg_cbie,
// hypervisor.adoc "Hypervisor Environment Configuration Register"
PROBE_PART(Zicbom, cbie)
{
    static const ulong legal = 1 << 0 | 1 << 1 | 1 << 3;
    if (try_csrw(MENVCFG, CBIE_INVAL) != OK)
        return 0;  // no U-mode
    CHECK((csrr(MENVCFG) >> 4 & 3) == 3);
#define CBIE_LEGAL(csr) (try_csrw(csr, 2 << 4) != OK || legal >> (csrr(csr) >> 4 & 3) & 1)
    CHECK(CBIE_LEGAL(MENVCFG));
    try_csrw(MENVCFG, CBIE_INVAL);
    CHECK(CBIE_LEGAL(SENVCFG));
    CHECK(CBIE_LEGAL(0x60a));
    return 0;
}

static ulong prefetch(ulong a)
{
    asm volatile(ARCH("zicbop", "prefetch.i 0(%0)\n prefetch.r 32(%0)\n prefetch.w -2048(%0)") :: "r"(a) : "memory");
    return a;
}

// Hints without any effect that a program can see: no trap for any address, no enable needed, memory and registers unchanged.
// cmo.adoc norm:cbp_access, cbp_unperm_noexcep, cbp_unperm_translate
PROBE(Zicbop)
{
    MEM(page + 2048) = 77;
    CHECK(run(M, prefetch, page + 2048) == OK && last.a0 == (ulong)page + 2048 && MEM(page + 2048) == 77);
    CHECK(run(M, prefetch, 5) == OK);
    CHECK(run(M, prefetch, 0x5555555555555555) == OK);
    CHECK(fine(run(U, prefetch, 5)));
    CHECK(gives(cbo_paged(prefetch, 0), OK));
    return 0;
}

// Cache blocks are 64 bytes and aligned. Only CBO.ZERO lets a program see that, so this needs Zicboz.
// zic64b.adoc norm:Zic64b_cache_block_size
PROBE(Zic64b)
{
    CHECK(zeroed_block(4096) == 64);
    CHECK(zeroed_block(4096 + 64 + 63) == 64);
    CHECK(zeroed_block(4096 - 1) == 64);
    return 0;
}

// ---- compressed ----

// Loads and stores relative to sp and the instructions that change sp. The result is 0 when all of them are right.
static ulong c_sp(ulong a)
{
    ulong e;
    asm volatile(ARCH("zca", "mv t0, sp\n mv sp, %1\n li a4, -2\n c.sdsp a4, 504(sp)\n c.swsp a4, 252(sp)\n c.ldsp a5, 504(sp)\n"
                             "sub %0, a5, a4\n c.lwsp a5, 252(sp)\n sub a5, a5, a4\n or %0, %0, a5\n"
                             "c.addi4spn a5, sp, 1020\n addi a5, a5, -1020\n sub a5, a5, sp\n or %0, %0, a5\n"
                             "c.addi16sp sp, -512\n addi a5, sp, 512\n sub a5, a5, %1\n or %0, %0, a5\n mv sp, t0\n .balign 4")
                 : "=&r"(e) : "r"(a) : "t0", "a4", "a5", "memory");
    return e;
}

// C.JALR links to the next halfword; C.JR does not link.
static ulong c_jumps(ulong a)
{
    asm volatile(ARCH("zca", "la t0, 2f\n la t1, 1f\n c.jalr t0\n1: j 3f\n2: sub %0, ra, t1\n la t0, 3f\n li ra, 0\n c.jr t0\n"
                             "li ra, 1\n3: add %0, %0, ra\n .balign 4") : "+r"(a) :: "ra", "t0", "t1");
    return a;
}

// Every C instruction of RV64 without floating point, 32-bit instructions at an odd halfword and across a page, and the
// all-zero illegal one.
// zca.adoc norm:c-*_op, Zca_align16, Zca_illegal
PROBE(Zca)
{
    ulong here;
    CHECK(RUNC("zca", "c.li %[r], -32", 0, 0, -32));
    CHECK(RUNC("zca", "c.lui %[r], 0xfffe0", 0, 0, W(0xfffe0000)));
    CHECK(RUNC("zca", "c.mv %[r], %[x]\n c.addi %[r], -32", 5, 0, -27));
    CHECK(RUNC("zca", "c.mv %[r], %[x]\n c.addiw %[r], 1", 0x17fffffff, 0, W(0x80000000)));
    CHECK(RUNC("zca", "c.mv %[r], %[x]\n c.slli %[r], 63", 3, 0, 1ul << 63));
    CHECK(RUNC("zca", "c.mv %[r], %[x]\n c.srli %[r], 63", -1, 0, 1));
    CHECK(RUNC("zca", "c.mv %[r], %[x]\n c.srai %[r], 63", 1ul << 63, 0, -1));
    CHECK(RUNC("zca", "c.mv %[r], %[x]\n c.andi %[r], -2", 0xff, 0, 0xfe));
    CHECK(RUNC("zca", "c.mv %[r], %[x]\n c.add %[r], %[y]", 5, 6, 11));
    CHECK(RUNC("zca", "c.mv %[r], %[x]\n c.sub %[r], %[y]", 5, 6, -1));
    CHECK(RUNC("zca", "c.mv %[r], %[x]\n c.xor %[r], %[y]", 5, 6, 3));
    CHECK(RUNC("zca", "c.mv %[r], %[x]\n c.or %[r], %[y]", 5, 6, 7));
    CHECK(RUNC("zca", "c.mv %[r], %[x]\n c.and %[r], %[y]", 5, 6, 4));
    CHECK(RUNC("zca", "c.mv %[r], %[x]\n c.addw %[r], %[y]", 0x7fffffff, 1, W(0x80000000)));
    CHECK(RUNC("zca", "c.mv %[r], %[x]\n c.subw %[r], %[y]", 0x100000000, 1, -1));
    CHECK(RUNC("zca", "c.sd %[y], 248(%[x])\n c.ld %[r], 248(%[x])", page, 0x1122334480000005, 0x1122334480000005));
    CHECK(RUNC("zca", "c.sw %[y], 124(%[x])\n c.lw %[r], 124(%[x])", page, 0x1122334480000005, W(0x80000005)));
    CHECK(RUNC("zca", "c.li %[r], 0\n c.beqz %[r], 1f\n c.addi %[r], 1\n1: c.bnez %[r], 2f\n c.addi %[r], 2\n2: c.j 3f\n"
                      "c.addi %[r], 4\n3: c.nop", 0, 0, 2));
    CHECK(run(M, c_sp, page + 1024) == OK && last.a0 == 0);
    CHECK(run(M, c_jumps, 0) == OK && last.a0 == 0);
    CHECK(RUNC("zca", "c.mv %[r], %[x]\n xori %[r], %[r], 0x555\n c.nop", 0xfff, 0, 0xaaa));
    MEM(page2 + 4088) = (ulong)LI_A0(1234) << 48;
    MEM(page2 + 4096) = (ulong)RET << 16 | LI_A0(1234) >> 16;
    try_fence_i();
    CHECK(CALL(page2 + 4094) == 1234);
    CHECK(TRY(ARCH("zca", "la %[h], 1f\n c.nop\n1: c.ebreak\n .balign 4"), OUT([h] "=&r"(here)), IN()) == BREAKPOINT && last.epc == here);
    CHECK(TRY(ARCH("zca", "la %[h], 1f\n c.nop\n1: .2byte 0\n .balign 4"), OUT([h] "=&r"(here)), IN()) == ILLEGAL && last.epc == here);
    return 0;
}

// The instructions without a prerequisite, and those of Zbb, Zba and Zmmul when these are there.
// zcb.adoc norm:Zcb_insns_tbl and the Prerequisites of each instruction
PROBE(Zcb)
{
    MEM(page) = 0x80828384f5868788;
    CHECK(RUNC("zcb", "c.lbu %[r], 3(%[x])", page, 0, 0xf5));
    CHECK(RUNC("zcb", "c.lhu %[r], 2(%[x])", page, 0, 0xf586));
    CHECK(RUNC("zcb", "c.lh %[r], 2(%[x])", page, 0, W(0xfffff586)));
    CHECK(RUNC("zcb", "c.sb %[y], 1(%[x])\n c.sh %[y], 2(%[x])\n ld %[r], 0(%[x])", page, 0x1234, 0x8082838412343488));
    CHECK(RUNC("zcb", "c.mv %[r], %[x]\n c.zext.b %[r]", 0x1fe, 0, 0xfe));
    CHECK(RUNC("zcb", "c.mv %[r], %[x]\n c.not %[r]", 0x1fe, 0, ~0x1feul));
    if (EXISTS("zbb", "sext.b t0, t0")) {
        CHECK(RUNC("zcb, +zbb", "c.mv %[r], %[x]\n c.sext.b %[r]", 0x1fe, 0, -2));
        CHECK(RUNC("zcb, +zbb", "c.mv %[r], %[x]\n c.sext.h %[r]", 0x1fffe, 0, -2));
        CHECK(RUNC("zcb, +zbb", "c.mv %[r], %[x]\n c.zext.h %[r]", 0x1fffe, 0, 0xfffe));
    }
    if (EXISTS("zba", "add.uw t0, t0, t0"))
        CHECK(RUNC("zcb, +zba", "c.mv %[r], %[x]\n c.zext.w %[r]", -2, 0, 0xfffffffe));
    if (EXISTS("zmmul", "mul t0, t0, t0"))
        CHECK(RUNC("zcb, +zmmul", "c.mv %[r], %[x]\n c.mul %[r], %[y]", -3, 7, -21));
    return 0;
}

static ulong c_fsp(ulong a)
{
    asm volatile(ARCH("zcd", "mv t0, sp\n mv sp, %0\n fld ft0, 0(sp)\n c.fsdsp ft0, 504(sp)\n c.fldsp fs11, 504(sp)\n mv sp, t0\n"
                             "fmv.x.d %0, fs11\n .balign 4") : "+r"(a) :: "t0", "memory");
    return a;
}

// Loads and stores of doubles, relative to a register and to sp. zcd.adoc norm:c-fld_op, c-fsd_op, c-fldsp_op, c-fsdsp_op
PROBE(Zcd)
{
    const ulong x = 0x7ff0000000000123;  // a signalling NaN: the bits must not change
    MEM(page) = x;
    CHECK(RUNC("zcd", "c.fld fa0, 0(%[x])\n c.fsd fa0, 248(%[x])\n ld %[r], 248(%[x])", page, 0, x));
    CHECK(run(M, c_fsp, page) == OK && last.a0 == x);
    CHECK(MEM(page + 504) == x);
    return 0;
}

// C is Zca, and Zcd because D is there; misa.C says so. c-st-ext.adoc norm:C_dep_Zca, C_dep_Zcd
PROBE(C)
{
    CHECK(MISA('C'));
    CHECK(RUNC("zca", "c.mv %[r], %[x]\n c.add %[r], %[y]", 5, 6, 11));
    MEM(page) = 0x123456789;
    CHECK(RUNC("zcd", "c.fld fa0, 0(%[x])\n c.fsd fa0, 8(%[x])\n c.ld %[r], 8(%[x])", page, 0, 0x123456789));
    return 0;
}

// ---- floating point ----

enum { NX = 1, UF = 2, OF = 4, DZ = 8, NV = 16 };
#define QNAN_S 0x7fc00000
#define SNAN_S 0x7f800001
#define INF_S 0x7f800000
#define MAX_S 0x7f7fffff
#define QNAN_D 0x7ff8000000000000
#define SNAN_D 0x7ff0000000000001
#define INF_D 0x7ff0000000000000

// The bits a, b, c go to ft0, ft1, ft2; the code writes %[r]; result and exception flags are compared.
#define FPU(ext, mv, code, a, b, c, want, flags) ({ ulong r_, f_; \
    TRY(ARCH(ext, "csrwi fcsr, 0\n" mv " ft0, %[x]\n" mv " ft1, %[y]\n" mv " ft2, %[z]\n" code "\n csrr %[f], fflags"), \
        OUT([r] "=&r"(r_), [f] "=&r"(f_)), IN([x] "r"((ulong)(a)), [y] "r"((ulong)(b)), [z] "r"((ulong)(c)))) == OK \
        && r_ == (ulong)(want) && f_ == (ulong)(flags); })
// S, D: the instruction writes ft3.  SX, DX: it writes %[r].
#define FS_(ext, insn, a, b, c, want, flags) FPU(ext, "fmv.w.x", insn "\n fmv.x.w %[r], ft3", a, b, c, W(want), flags)
#define FD_(ext, insn, a, b, c, want, flags) FPU(ext, "fmv.d.x", insn "\n fmv.x.d %[r], ft3", a, b, c, want, flags)
#define FS(insn, a, b, c, want, flags) FS_("f", insn, a, b, c, want, flags)
#define FSX(insn, a, b, want, flags) FPU("f", "fmv.w.x", insn, a, b, 0, want, flags)
#define FD(insn, a, b, c, want, flags) FD_("d", insn, a, b, c, want, flags)
#define FDX(insn, a, b, want, flags) FPU("d", "fmv.d.x", insn, a, b, 0, want, flags)
static int have_d(void) { return EXISTS("d", "fmv.d.x ft0, x0"); }

// Arithmetic with all rounding modes and flags, fused multiply-add, NaN rules, compares, classes, conversions with saturation,
// loads, moves, and mstatus.FS. f-st-ext.adoc norm:F_rm_field, fflags_enc, fmadd-s_op, fma_nv_flag, fmin-s_fmax-s_*,
// feq-s_quiet, flt-s_fle-s_signaling, fclass_result_enc, fcvt_int_domain_tbl; machine.adoc "Extension Context Status"
PROBE(F)
{
    CHECK(MISA('F'));
    CHECK(FS("fadd.s ft3, ft0, ft1", 0x3f800000, 0x40000000, 0, 0x40400000, 0));
    CHECK(FS("fadd.s ft3, ft0, ft1, rne", 0x3f800000, 0x33800000, 0, 0x3f800000, NX));
    CHECK(FS("fadd.s ft3, ft0, ft1, rtz", 0x3f800000, 0x33800000, 0, 0x3f800000, NX));
    CHECK(FS("fadd.s ft3, ft0, ft1, rdn", 0xbf800000, 0xb3800000, 0, 0xbf800001, NX));
    CHECK(FS("fadd.s ft3, ft0, ft1, rup", 0x3f800000, 0x33800000, 0, 0x3f800001, NX));
    CHECK(FS("fadd.s ft3, ft0, ft1, rmm", 0x3f800000, 0x33800000, 0, 0x3f800001, NX));
    CHECK(FS("csrwi frm, 3\n fadd.s ft3, ft0, ft1, dyn", 0x3f800000, 0x33800000, 0, 0x3f800001, NX));
    CHECK(FS("fsub.s ft3, ft0, ft1", 0x3f800000, 0x3f800000, 0, 0, 0));
    CHECK(FS("fmul.s ft3, ft0, ft1", MAX_S, 0x40000000, 0, INF_S, OF | NX));
    CHECK(FS("fmul.s ft3, ft0, ft1", 0x00800000, 0x00800000, 0, 0, UF | NX));
    CHECK(FS("fmul.s ft3, ft0, ft1", 0x00800000, 0x3f000000, 0, 0x00400000, 0));
    CHECK(FS("fdiv.s ft3, ft0, ft1", 0x3f800000, 0x40400000, 0, 0x3eaaaaab, NX));
    CHECK(FS("fdiv.s ft3, ft0, ft1", 0x3f800000, 0x80000000, 0, 0xff800000, DZ));
    CHECK(FS("fdiv.s ft3, ft0, ft1", 0, 0, 0, QNAN_S, NV));
    CHECK(FS("fsqrt.s ft3, ft0", 0x40000000, 0, 0, 0x3fb504f3, NX));
    CHECK(FS("fsqrt.s ft3, ft0", 0xbf800000, 0, 0, QNAN_S, NV));
    CHECK(FS("fmadd.s ft3, ft0, ft1, ft2", 0x40000000, 0x40400000, 0x3f800000, 0x40e00000, 0));
    CHECK(FS("fnmadd.s ft3, ft0, ft1, ft2", 0x40000000, 0x40400000, 0x3f800000, 0xc0e00000, 0));
    CHECK(FS("fnmsub.s ft3, ft0, ft1, ft2", 0x40000000, 0x40400000, 0x3f800000, 0xc0a00000, 0));
    CHECK(FS("fmsub.s ft3, ft0, ft1, ft2", 0x3f800001, 0x3f800001, 0x3f800002, 0x28800000, 0));  // one rounding only
    CHECK(FS("fmadd.s ft3, ft0, ft1, ft2", INF_S, 0, QNAN_S, QNAN_S, NV));
    CHECK(FS("fsgnj.s ft3, ft0, ft1", 0x3f800000, 0x80000000, 0, 0xbf800000, 0));
    CHECK(FS("fsgnjn.s ft3, ft0, ft1", 0x3f800000, 0x80000000, 0, 0x3f800000, 0));
    CHECK(FS("fsgnjx.s ft3, ft0, ft1", 0xbf800000, 0x80000000, 0, 0x3f800000, 0));
    CHECK(FS("fmin.s ft3, ft0, ft1", 0, 0x80000000, 0, 0x80000000, 0));
    CHECK(FS("fmax.s ft3, ft0, ft1", QNAN_S, 0x3f800000, 0, 0x3f800000, 0));
    CHECK(FS("fmin.s ft3, ft0, ft1", SNAN_S, 0x3f800000, 0, 0x3f800000, NV));
    CHECK(FS("fmax.s ft3, ft0, ft1", 0xffc00000, 0xffc12345, 0, QNAN_S, 0));
    CHECK(FSX("feq.s %[r], ft0, ft1", 0, 0x80000000, 1, 0));
    CHECK(FSX("feq.s %[r], ft0, ft1", QNAN_S, QNAN_S, 0, 0));
    CHECK(FSX("flt.s %[r], ft0, ft1", 0x3f800000, 0x40000000, 1, 0));
    CHECK(FSX("fle.s %[r], ft0, ft1", QNAN_S, 0x40000000, 0, NV));
    CHECK(FSX("fclass.s %[r], ft0", 0xff800000, 0, 1 << 0, 0));
    CHECK(FSX("fclass.s %[r], ft0", 0x80000000, 0, 1 << 3, 0));
    CHECK(FSX("fclass.s %[r], ft0", 0x00000001, 0, 1 << 5, 0));
    CHECK(FSX("fclass.s %[r], ft0", SNAN_S, 0, 1 << 8, 0));
    CHECK(FSX("fclass.s %[r], ft0", QNAN_S, 0, 1 << 9, 0));
    CHECK(FSX("fcvt.w.s %[r], ft0, rtz", 0xbfc00000, 0, -1, NX));
    CHECK(FSX("fcvt.w.s %[r], ft0, rne", 0xbfc00000, 0, -2, NX));
    CHECK(FSX("fcvt.w.s %[r], ft0, rtz", QNAN_S, 0, 0x7fffffff, NV));
    CHECK(FSX("fcvt.wu.s %[r], ft0, rtz", 0xbf800000, 0, 0, NV));
    CHECK(FSX("fcvt.wu.s %[r], ft0, rtz", 0x4f32d05e, 0, W(0xb2d05e00), 0));
    CHECK(FSX("fcvt.l.s %[r], ft0, rtz", 0xff800000, 0, 1ul << 63, NV));
    CHECK(FSX("fcvt.lu.s %[r], ft0, rtz", 0x5f000000, 0, 1ul << 63, 0));
    CHECK(FS("fcvt.s.w ft3, %[x]", -1, 0, 0, 0xbf800000, 0));
    CHECK(FS("fcvt.s.wu ft3, %[x]", -1, 0, 0, 0x4f800000, NX));
    CHECK(FS("fcvt.s.l ft3, %[x]", 1ul << 63, 0, 0, 0xdf000000, 0));
    CHECK(FS("fcvt.s.lu ft3, %[x]", 1ul << 63, 0, 0, 0x5f000000, 0));
    MEM(page) = 0x11223344ff800001;
    CHECK(RUN("f", "flw ft0, 0(%[x])\n fsw ft0, 4(%[x])\n ld %[r], 0(%[x])", page, 0, 0xff800001ff800001));
    // FS: Initial from the reset, Dirty after a write, and off means illegal
    csrc(0x300, 2ul << 13);
    CHECK(EXISTS("f", "fmv.w.x ft0, x0") && (csrr(0x300) & MSTATUS_FS) == MSTATUS_FS && csrr(0x300) >> 63);
    csrc(0x300, MSTATUS_FS);
    CHECK(TRY(ARCH("f", "fadd.s ft0, ft0, ft0"), OUT(), IN()) == ILLEGAL);
    CHECK(TRY("csrr t0, fcsr", OUT(), IN()) == ILLEGAL);
    return 0;
}

// The same for doubles, conversions between the formats, and NaN boxing of singles in the 64-bit registers.
// d-st-ext.adoc norm:D_flen_64, D_computational_instrs, D_compare_instrs, fcvt-s-d_fcvt-d-s_op, fcvt-w-d_fcvt-wu-d_sign_ext,
// fp_nan_boxing, fp_nontransfer_instrs_improper_nan_boxed_input
PROBE(D)
{
    CHECK(MISA('D'));
    CHECK(FD("fadd.d ft3, ft0, ft1, rne", 0x3ff0000000000000, 0x3ca0000000000000, 0, 0x3ff0000000000000, NX));
    CHECK(FD("fadd.d ft3, ft0, ft1, rup", 0x3ff0000000000000, 0x3ca0000000000000, 0, 0x3ff0000000000001, NX));
    CHECK(FD("fsub.d ft3, ft0, ft1", INF_D, INF_D, 0, QNAN_D, NV));
    CHECK(FD("fmul.d ft3, ft0, ft1", 0x4008000000000000, 0xc000000000000000, 0, 0xc018000000000000, 0));
    CHECK(FD("fdiv.d ft3, ft0, ft1", 0x3ff0000000000000, 0x4008000000000000, 0, 0x3fd5555555555555, NX));
    CHECK(FD("fsqrt.d ft3, ft0", 0x4000000000000000, 0, 0, 0x3ff6a09e667f3bcd, NX));
    CHECK(FD("fmadd.d ft3, ft0, ft1, ft2", 0x4000000000000000, 0x4008000000000000, 0x3ff0000000000000, 0x401c000000000000, 0));
    CHECK(FD("fmsub.d ft3, ft0, ft1, ft2", 0x3ff0000000000001, 0x3ff0000000000001, 0x3ff0000000000002, 0x3970000000000000, 0));
    CHECK(FD("fnmadd.d ft3, ft0, ft1, ft2", 0x4000000000000000, 0x4008000000000000, 0x3ff0000000000000, 0xc01c000000000000, 0));
    CHECK(FD("fnmsub.d ft3, ft0, ft1, ft2", 0x4000000000000000, 0x4008000000000000, 0x3ff0000000000000, 0xc014000000000000, 0));
    CHECK(FD("fsgnjx.d ft3, ft0, ft1", 0x3ff0000000000000, 1ul << 63, 0, 0xbff0000000000000, 0));
    CHECK(FD("fmin.d ft3, ft0, ft1", SNAN_D, 0x3ff0000000000000, 0, 0x3ff0000000000000, NV));
    CHECK(FD("fmax.d ft3, ft0, ft1", 1ul << 63, 0, 0, 0, 0));
    CHECK(FDX("feq.d %[r], ft0, ft1", QNAN_D, 0, 0, 0));
    CHECK(FDX("flt.d %[r], ft0, ft1", QNAN_D, 0, 0, NV));
    CHECK(FDX("fle.d %[r], ft0, ft1", 0, 1ul << 63, 1, 0));
    CHECK(FDX("fclass.d %[r], ft0", INF_D, 0, 1 << 7, 0));
    CHECK(FDX("fcvt.w.d %[r], ft0, rtz", 0x41e0000000000000, 0, 0x7fffffff, NV));
    CHECK(FDX("fcvt.wu.d %[r], ft0, rtz", 0x41efffffffe00000, 0, -1, 0));
    CHECK(FDX("fcvt.l.d %[r], ft0, rtz", 0xbff8000000000000, 0, -1, NX));
    CHECK(FDX("fcvt.lu.d %[r], ft0, rtz", 0x43e158e460913d00, 0, 10000000000000000000ul, 0));
    CHECK(FD("fcvt.d.w ft3, %[x]", 0xffffffff, 0, 0, 0xbff0000000000000, 0));
    CHECK(FD("fcvt.d.wu ft3, %[x]", -1, 0, 0, 0x41efffffffe00000, 0));
    CHECK(FD("fcvt.d.l ft3, %[x], rtz", 0x7fffffffffffffff, 0, 0, 0x43dfffffffffffff, NX));
    CHECK(FD("fcvt.d.lu ft3, %[x]", 1ul << 63, 0, 0, 0x43e0000000000000, 0));
    CHECK(FD("fcvt.s.d ft3, ft0", 0x3ff0000004000000, 0, 0, 0xffffffff3f800000, NX));
    CHECK(FD("fcvt.d.s ft3, ft0", 0xffffffff3fc00000, 0, 0, 0x3ff8000000000000, 0));
    CHECK(FD("fcvt.d.s ft3, ft0", 0xffffffff7f800001, 0, 0, QNAN_D, NV));
    // a single in a 64-bit register has ones above it, without them it is a NaN
    CHECK(FD("fadd.s ft3, ft0, ft0", 0x3f800000, 0, 0, 0xffffffff7fc00000, 0));
    CHECK(FD("fadd.s ft3, ft0, ft0", 0xffffffff3f800000, 0, 0, 0xffffffff40000000, 0));
    MEM(page) = 0x7ff0000080000001;
    CHECK(RUN("d", "flw ft0, 0(%[x])\n fmv.x.d %[r], ft0", page, 0, 0xffffffff80000001));
    CHECK(RUN("d", "fld ft0, 0(%[x])\n fsd ft0, 8(%[x])\n ld %[r], 8(%[x])", page, 0, 0x7ff0000080000001));
    return 0;
}

// Conversions with rounding and flags, moves, loads and stores of halves with NaN boxing, and with doubles when D is there.
// zfhmin.adoc norm:Zfhmin; zfh.adoc norm:fsh_flh_op, fcvt-s-h_fcvt-h-s_op, fmv-x-h_op, fmv-h-x_op
PROBE(Zfhmin)
{
#define FH(insn, a, want, flags) FS_("zfhmin", insn, a, 0, 0, want, flags)
    CHECK(FH("fcvt.s.h ft3, ft0", 0xffff3c00, 0x3f800000, 0));
    CHECK(FH("fcvt.s.h ft3, ft0", 0xffff0001, 0x33800000, 0));
    CHECK(FH("fcvt.s.h ft3, ft0", 0xffff7c01, QNAN_S, NV));
    CHECK(FH("fcvt.s.h ft3, ft0", 0x00003c00, QNAN_S, 0));
    CHECK(FH("fcvt.h.s ft3, ft0", 0xc0000000, 0xffffc000, 0));
    CHECK(FH("fcvt.h.s ft3, ft0, rne", 0x3f801000, 0xffff3c00, NX));
    CHECK(FH("fcvt.h.s ft3, ft0, rup", 0x3f801000, 0xffff3c01, NX));
    CHECK(FH("fcvt.h.s ft3, ft0, rne", 0x477ff000, 0xffff7c00, OF | NX));
    CHECK(FH("fcvt.h.s ft3, ft0, rne", 0x33000000, 0xffff0000, UF | NX));
    MEM(page) = 0x1122334455668001;
    CHECK(RUN("zfhmin", "flh ft0, 0(%[x])\n fmv.x.w %[r], ft0", page, 0, W(0xffff8001)));
    CHECK(RUN("zfhmin", "flh ft0, 0(%[x])\n fsh ft0, 2(%[x])\n ld %[r], 0(%[x])", page, 0, 0x1122334480018001));
    CHECK(RUN("zfhmin", "fmv.h.x ft0, %[x]\n fmv.x.h %[r], ft0", 0x18001, 0, W(0xffff8001)));
    if (have_d()) {
        CHECK(FD_("zfhmin, +d", "fcvt.d.h ft3, ft0", 0xffffffffffffc000, 0, 0, 0xc000000000000000, 0));
        CHECK(FD_("zfhmin, +d", "fcvt.h.d ft3, ft0", 0x3ff0020000001000, 0, 0, 0xffffffffffff3c01, NX));  // not through single
    }
    return 0;
}

// The 32 constants of zfa.adoc norm:fli_imm_enc
static const u32 fli_s[32] = {
    0xbf800000, 0x00800000, 0x37800000, 0x38000000, 0x3b800000, 0x3c000000, 0x3d800000, 0x3e000000,
    0x3e800000, 0x3ea00000, 0x3ec00000, 0x3ee00000, 0x3f000000, 0x3f200000, 0x3f400000, 0x3f600000,
    0x3f800000, 0x3fa00000, 0x3fc00000, 0x3fe00000, 0x40000000, 0x40200000, 0x40400000, 0x40800000,
    0x41000000, 0x41800000, 0x43000000, 0x43800000, 0x47000000, 0x47800000, INF_S, QNAN_S,
};

// Constants, minimum/maximum with NaN as the result, round to integer with and without NX, quiet compares; the same for
// doubles and the modular conversion when D is there.
// zfa.adoc norm:fli-s_op, fmaxm-s_fminm-s_op, fround-s_op, froundnx-s_op, fleq-s_fltq-s_op, fcvtmod-w-d_op, fcvtmod-w-d_flags
PROBE(Zfa)
{
#define ZS(insn, a, b, want, flags) FS_("zfa", insn, a, b, 0, want, flags)
#define ZSX(insn, a, b, want, flags) FPU("zfa", "fmv.w.x", insn, a, b, 0, want, flags)
#define ZD(insn, a, b, want, flags) FD_("zfa, +d", insn, a, b, 0, want, flags)
#define ZDX(insn, a, b, want, flags) FPU("zfa, +d", "fmv.d.x", insn, a, b, 0, want, flags)
    CHECK(TRY(ARCH("zfa", ".irp n, 0,1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16,17,18,19,20,21,22,23,24,25,26,27,28,29,30,31\n"
                          ".insn r 0x53, 0, 0x78, x0, x\\n, x1\n fsw ft0, 4 * \\n(%[x])\n .endr"), OUT(), IN([x] "r"(page))) == OK);
    for (int i = 0; i < 32; i++)
        CHECK(((volatile u32 *)page)[i] == fli_s[i]);
    CHECK(ZS("fminm.s ft3, ft0, ft1", QNAN_S, 0x3f800000, QNAN_S, 0));
    CHECK(ZS("fmaxm.s ft3, ft0, ft1", 0x3f800000, SNAN_S, QNAN_S, NV));
    CHECK(ZS("fminm.s ft3, ft0, ft1", 0, 0x80000000, 0x80000000, 0));
    CHECK(ZS("fmaxm.s ft3, ft0, ft1", 0xbf800000, 0x80000000, 0x80000000, 0));
    CHECK(ZS("fround.s ft3, ft0, rne", 0x40200000, 0, 0x40000000, 0));
    CHECK(ZS("fround.s ft3, ft0, rup", 0x40200000, 0, 0x40400000, 0));
    CHECK(ZS("fround.s ft3, ft0, rne", 0xbf000000, 0, 0x80000000, 0));
    CHECK(ZS("fround.s ft3, ft0, rne", 0x7f000000, 0, 0x7f000000, 0));
    CHECK(ZS("fround.s ft3, ft0, rne", SNAN_S, 0, QNAN_S, NV));
    CHECK(ZS("froundnx.s ft3, ft0, rtz", 0x40200000, 0, 0x40000000, NX));
    CHECK(ZS("froundnx.s ft3, ft0, rtz", 0x40400000, 0, 0x40400000, 0));
    CHECK(ZSX("fleq.s %[r], ft0, ft1", 0x3f800000, 0x3f800000, 1, 0));
    CHECK(ZSX("fltq.s %[r], ft0, ft1", 0x3f800000, 0x3f800000, 0, 0));
    CHECK(ZSX("fleq.s %[r], ft0, ft1", QNAN_S, 0x3f800000, 0, 0));
    CHECK(ZSX("fltq.s %[r], ft0, ft1", SNAN_S, 0x3f800000, 0, NV));
    if (have_d()) {
        CHECK(ZD("fli.d ft3, min", 0, 0, 0x0010000000000000, 0));
        CHECK(ZD("fli.d ft3, 0.4375", 0, 0, 0x3fdc000000000000, 0));
        CHECK(ZD("fminm.d ft3, ft0, ft1", QNAN_D, 0, QNAN_D, 0));
        CHECK(ZD("fmaxm.d ft3, ft0, ft1", 1ul << 63, 0, 0, 0));
        CHECK(ZD("fround.d ft3, ft0, rdn", 0xbfe0000000000000, 0, 0xbff0000000000000, 0));
        CHECK(ZD("froundnx.d ft3, ft0, rmm", 0x4004000000000000, 0, 0x4008000000000000, NX));
        CHECK(ZDX("fleq.d %[r], ft0, ft1", QNAN_D, 0, 0, 0));
        CHECK(ZDX("fltq.d %[r], ft0, ft1", 0, 0x3ff0000000000000, 1, 0));
        CHECK(ZDX("fcvtmod.w.d %[r], ft0, rtz", 0x41f0000000500000, 0, 5, NV));            // 2^32 + 5
        CHECK(ZDX("fcvtmod.w.d %[r], ft0, rtz", 0x41e0000000000000, 0, W(0x80000000), NV));  // 2^31
        CHECK(ZDX("fcvtmod.w.d %[r], ft0, rtz", 0xbff8000000000000, 0, -1, NX));
        CHECK(ZDX("fcvtmod.w.d %[r], ft0, rtz", INF_D, 0, 0, NV));
    }
    return 0;
}

// ---- entropy source ----

#define SEED 0x015
#define MSECCFG 0x747
#define USEED (1ul << 8)
#define SSEED (1ul << 9)
static ulong read_seed(ulong a) { asm volatile("csrrw %0, 0x015, x0" : "+r"(a)); return a; }

// Polling gives status ES16 with entropy that changes, or another status with entropy 0; a read without a write is illegal;
// lower modes need mseccfg.SSEED and USEED (a hart may have them read-only 0), and with V = 1 the access never works.
// zk.adoc norm:seed_ro_illegal, seed_entropy_zero_non_es16, seed_exec_mode_control, "Access Control to seed"; machine.adoc norm:mseccfg_sseed_useed_op_tbl
PROBE(Zkr)
{
    ulong v = 0, all_or = 0, all_and = ~0ul;
    int words = 0;
    for (int i = 0; i < 100000 && words < 16; i++) {
        CHECK(TRY("csrrw %[v], 0x015, x0", OUT([v] "=&r"(v)), IN()) == OK);
        CHECK(v >> 32 == 0);
        if (v >> 30 == 2) {
            words++;
            all_or |= v & 0xffff;
            all_and &= v & 0xffff;
        } else {
            CHECK((v & 0xffff) == 0);
        }
    }
    CHECK(words == 16);
    CHECK(all_or != all_and);
    CHECK(TRY("li t0, -1\n csrrs t0, 0x015, t0\n csrrci t0, 0x015, 1\n csrrwi t0, 0x015, 0", OUT(), IN()) == OK);
    CHECK(TRY("csrrs t0, 0x015, x0", OUT(), IN()) == ILLEGAL);
    CHECK(TRY("csrrc t0, 0x015, x0", OUT(), IN()) == ILLEGAL);
    CHECK(TRY("csrrsi t0, 0x015, 0", OUT(), IN()) == ILLEGAL);
    CHECK(TRY("csrrci t0, 0x015, 0", OUT(), IN()) == ILLEGAL);

    CHECK(try_csrw(MSECCFG, 0) == OK);
    CHECK(gives(run(S, read_seed, 0), ILLEGAL));
    CHECK(gives(run(U, read_seed, 0), ILLEGAL));
    CHECK(gives(run(VS, read_seed, 0), ILLEGAL));
    csrw(MSECCFG, USEED);
    CHECK(gives(run(U, read_seed, 0), csrr(MSECCFG) & USEED ? OK : ILLEGAL));
    CHECK(gives(run(S, read_seed, 0), ILLEGAL));
    csrw(MSECCFG, SSEED);
    ulong sseed = csrr(MSECCFG) & SSEED;
    CHECK(gives(run(S, read_seed, 0), sseed ? OK : ILLEGAL));
    CHECK(gives(run(U, read_seed, 0), ILLEGAL));
    CHECK(gives(run(VS, read_seed, 0), sseed ? VIRTUAL_INSN : ILLEGAL));
    CHECK(gives(run(VU, read_seed, 0), sseed ? VIRTUAL_INSN : ILLEGAL));
    return 0;
}
