// The class of an RV64 instruction. mix.py compares classify() with the mnemonics of objdump.
#include <stdint.h>

#define CLASSES(X) \
    X(alu) X(muldiv) X(load) X(store) X(fload) X(fstore) X(fp) X(branch) X(jump) X(far) X(indirect) X(ret) \
    X(lr) X(sc) X(amo) X(cas) X(csr) X(fence) X(sfence) X(cbo) X(system) X(vset) X(vload) X(vstore) X(vcrypto) X(vector)
// far       jalr after an auipc to its base register: the target is fixed; only count.c can tell it from indirect
// ret       jalr from ra or t0 that writes neither: the same rule as for a return address stack
// sfence    sfence.vma, sinval.vma and the same for guests; the two fences of Svinval are in fence
// system    ecall, ebreak, sret, mret, wfi, wrs
// vcrypto   all of OP-VE, which is Zvkg, Zvkned, Zvknh, Zvks; and vclmul, vclmulh. Zvkb is in vector
#define X(name) C_##name,
enum { CLASSES(X) N_CLASSES };
#undef X

static int classify32(uint32_t w)
{
    int f3 = w >> 12 & 7, f7 = w >> 25, rd = w >> 7 & 31, rs1 = w >> 15 & 31;
    switch (w & 0x7f) {
    case 0x03: return C_load;
    case 0x07: return f3 >= 1 && f3 <= 4 ? C_fload : C_vload;
    case 0x0f: return f3 == 2 ? C_cbo : C_fence;
    case 0x23: return C_store;
    case 0x27: return f3 >= 1 && f3 <= 4 ? C_fstore : C_vstore;
    case 0x2f: return w >> 27 == 2 ? C_lr : w >> 27 == 3 ? C_sc : w >> 27 == 5 ? C_cas : C_amo;
    case 0x33: case 0x3b: return f7 == 1 ? C_muldiv : C_alu;
    case 0x43: case 0x47: case 0x4b: case 0x4f: case 0x53: return C_fp;
    case 0x57: return f3 == 7 ? C_vset : (w >> 27) == 6 && (f3 == 2 || f3 == 6) ? C_vcrypto : C_vector;
    case 0x63: return C_branch;
    case 0x67: return (rs1 == 1 || rs1 == 5) && rd != 1 && rd != 5 ? C_ret : C_indirect;
    case 0x6f: return C_jump;
    case 0x73:
        if (f3 == 4) {  // hlv and hsv, or may-be-operations
            return w >> 31 || f7 >> 3 != 6 ? C_alu : f7 & 1 ? C_store : C_load;
        }
        if (f3) {
            return C_csr;
        }
        return f7 == 0x0c ? C_fence : f7 == 0x09 || f7 == 0x0b || f7 == 0x11 || f7 == 0x13 || f7 == 0x31 || f7 == 0x33 ? C_sfence : C_system;
    case 0x77: return C_vcrypto;
    default: return C_alu;
    }
}

static int classify16(uint32_t w)
{
    int rs1 = w >> 7 & 31, rs2 = w >> 2 & 31;
    switch ((w & 3) << 3 | (w >> 13 & 7)) {
    case 001: case 021: return C_fload;
    case 002: case 003: case 022: case 023: return C_load;
    case 004: return w >> 11 & 1 ? C_store : C_load;  // Zcb
    case 005: case 025: return C_fstore;
    case 006: case 007: case 026: case 027: return C_store;
    case 014: return (w & 0xfc60) == 0x9c40 ? C_muldiv : C_alu;  // c.mul
    case 015: return C_jump;
    case 016: case 017: return C_branch;
    case 024: return rs2 ? C_alu : !rs1 ? C_system : !(w >> 12 & 1) && (rs1 == 1 || rs1 == 5) ? C_ret : C_indirect;
    default: return C_alu;
    }
}

static int classify(uint32_t w)
{
    return (w & 3) == 3 ? classify32(w) : classify16(w & 0xffff);
}
