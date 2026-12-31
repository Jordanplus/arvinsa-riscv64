// Vector and vector crypto. "vector" below is the ISA manual's src/unpriv/vector-common.adoc.
//
// The probes work for every VLEN that the extension allows (VLEN = 32 for Zve32x), hence the large LMUL.
// Expected values: FIPS-180-4, FIPS-197, the GCM specification, examples in the manual, or computed in Python.
#include "probe.h"

#define FAILS(ext, code, out, in) (TRY(ARCH(ext, code), OUT(out), IN(in)) != OK)
#define ST(v) "vse32.v " v ", (%[o])\n addi %[o], %[o], 16\n"  // one row of four words to the result buffer

enum { FFLAGS = 1, FRM = 2, VSTART = 8, VXSAT = 9, VXRM = 10, VCSR = 15, VL = 0xc20, VTYPE = 0xc21, VLENB = 0xc22 };
enum { NX = 1, UF = 2, OF = 4, DZ = 8, NV = 16 };
#define STATUS_FS (3ul << 13)
#define STATUS_VS (3ul << 9)

#define ALIGNED __attribute__((aligned(8)))  // for bytes used as wider elements: a misaligned element may trap

static __attribute__((aligned(64))) u8 result[512];

static u8 *fresh(void)
{
    return __builtin_memset(result, 0xee, sizeof result);
}

static int differ(const void *got, const void *want, ulong n)
{
    const u8 *a = got, *b = want;
    while (n--)
        if (*a++ != *b++)
            return 1;
    return 0;
}

// 0x20 + the number of the first row (16 bytes) of the result that is not as wanted, or 0
static int wrong_row(const void *want, ulong size)
{
    for (ulong i = 0; i < size; i += 16)
        if (differ(result + i, (const u8 *)want + i, 16))
            return 0x20 + (i >> 4);
    return 0;
}

// ---- Zve32x: vector registers with 8, 16 and 32-bit integers ----

static ulong setvl(ulong avl, ulong vtype)  // only where vsetvl is known to work
{
    ulong vl;
    asm volatile(ARCH("zve32x", "vsetvl %0, %1, %2") : "=r"(vl) : "r"(avl), "r"(vtype));
    return vl;
}

#define VT(sew, lmul) (0xc0ul | (sew) << 3 | ((lmul) & 7))  // log2(SEW / 8), log2(LMUL), tail and mask agnostic

// Status and configuration: norm:mstatus_vs_op_off, mstatus_vs_op_initial_clean, mstatus_sd_vs_dirty_op, vlmax, vl_val_list,
// vsetvl_op_rs1_x0_rd_x0, vtype_vta_vma_val, vtype_vill_val, vtype_vill_all_bits, vtype_vill_op, vstart_sz_writable,
// vcsr_vxrm_vxsat_acc (vector)
PROBE(Zve32x)
{
    ulong vlenb, unused;
    csrc(0x300, STATUS_VS);
    if (TRY(ARCH("zve32x", "vsetivli x0, 1, e8, m1, ta, ma"), OUT(), IN()) != ILLEGAL || try_csrr(VLENB, unused) != ILLEGAL)
        return 1;
    csrs(0x300, 1ul << 9);
    if (FAILS("zve32x", "vsetivli x0, 1, e8, m1, ta, ma\n vmv.v.i v8, 1", OUT(), IN()) || try_csrr(VLENB, vlenb) != OK)
        return 2;
    if ((csrr(0x300) & STATUS_VS) != STATUS_VS || !(csrr(0x300) >> 63))
        return 3;
    for (int sew = 0; sew <= 2; sew++)
        for (int lmul = sew - 2; lmul <= 3; lmul++) {  // LMUL >= SEW / ELEN has to be supported
            ulong vlmax = vlenb << (lmul + 2) >> (sew + 2), vt = VT(sew, lmul);
            if (setvl(~0ul, vt) != vlmax || csrr(VL) != vlmax || csrr(VTYPE) != vt)
                return 4;
            ulong some = setvl(vlmax + 1, vt);  // between half of it, rounded up, and VLMAX
            if (some < (vlmax >> 1) + 1 || some > vlmax)
                return 13;
            if (setvl(vlmax, vt) != vlmax || setvl(1, vt) != 1 || setvl(0, vt) != 0 || csrr(VL) != 0)
                return 5;
        }
    // the same SEW / LMUL ratio keeps vl; the bits vta and vma can be 0 as well
    setvl(1, VT(2, 0));
    if (FAILS("zve32x", "vsetvli x0, x0, e16, mf2, tu, mu", OUT(), IN()) || csrr(VL) != 1 || csrr(VTYPE) != (VT(1, -1) & 0x3f))
        return 6;
    // reserved SEW, reserved LMUL, a high bit
    const ulong bad[] = {VT(4, 0), VT(0, 4), 1ul << 62 | VT(0, 0)};
    for (int i = 0; i < 3; i++) {
        setvl(1, VT(0, 0));
        if (setvl(1, bad[i]) != 0 || csrr(VL) != 0 || csrr(VTYPE) != 1ul << 63)
            return 7;
        if (TRY(ARCH("zve32x", "vadd.vv v8, v8, v8"), OUT(), IN()) != ILLEGAL)
            return 8;
    }
    csrw(VSTART, ~0ul);
    if (csrr(VSTART) != (vlenb << 3) - 1)
        return 9;
    setvl(1, VT(0, 0));
    if (csrr(VSTART) != 0)
        return 10;
    csrw(VCSR, 5);
    if (csrr(VXRM) != 2 || csrr(VXSAT) != 1)
        return 11;
    csrw(VXRM, 1);
    csrw(VXSAT, 0);
    return csrr(VCSR) == 2 ? 0 : 12;
}

// Integer and fixed-point arithmetic: vector, sections "Vector Integer Arithmetic Instructions", "Vector Fixed-Point
// Arithmetic Instructions", "Vector Reduction Operations"; norm:vreg_mask_tail_op, vxrm_enc, vxsat_op_acc_sz
PROBE_PART(Zve32x, arith)
{
    static const u32 a[] = {7, 0xfffffff8, 0x80000000, 0xffffffff}, b[] = {3, 3, 0xffffffff, 0};
    static const u32 want[][4] = {
        {0x0000000a, 0xfffffffb, 0x7fffffff, 0xffffffff},  // vadd
        {0x00000015, 0xffffffe8, 0x80000000, 0x00000000},  // vmul
        {0x00000000, 0xffffffff, 0x00000000, 0x00000000},  // vmulh
        {0x00000000, 0x00000002, 0x7fffffff, 0x00000000},  // vmulhu
        {0x00000002, 0xfffffffe, 0x80000000, 0xffffffff},  // vdiv, with overflow and division by zero
        {0x00000001, 0xfffffffe, 0x00000000, 0xffffffff},  // vrem
        {0x00000002, 0x55555552, 0x00000000, 0xffffffff},  // vdivu
        {0x00000000, 0x1fffffff, 0x00000001, 0xffffffff},  // vsrl, the amount modulo 32
        {0x00000015, 0x1fffffe7, 0x80000001, 0xffffffff},  // vmacc: that + a * b
        {0x00000007, 0x00000003, 0xffffffff, 0x00000000},  // vmax
        {0x00000003, 0x00000003, 0x80000000, 0x00000000},  // vmerge(a, b) with the mask b < a, vmsltu
        {0x0000000a, 0xfffffffb, 0x80000000, 0xffffffff},  // vadc with the carries of a + b
        {0x00000008, 0xffffffff, 0x80000001, 0xffffffff},  // vadd.vi 1, element 1 masked off, element 3 in the tail
        {0x00000015, 0x00000000, 0xffffffe8, 0x00000000},  // vwmul of the halfwords
        {0x00000000, 0xffffffff, 0xfffff800, 0xffffffff},  // vnsra by 20 to halfwords, then vsext.vf2
        {0x80000001, 0xffffffff, 0xffffffff, 0xffffffff},  // vredsum, the tail stays
        {0x00020001, 0xffffffff, 0xffffffff, 0xffffffff},  // vwredsumu of the halfwords
    };
    u8 *o = fresh();
    if (FAILS("zve32x",
              "vsetivli x0, 4, e32, m4, tu, mu\n vle32.v v4, (%[a])\n vle32.v v8, (%[b])\n"
              "vadd.vv v12, v4, v8\n" ST("v12")
              "vmul.vv v12, v4, v8\n" ST("v12")
              "vmulh.vv v12, v4, v8\n" ST("v12")
              "vmulhu.vv v12, v4, v8\n" ST("v12")
              "vdiv.vv v12, v4, v8\n" ST("v12")
              "vrem.vv v12, v4, v8\n" ST("v12")
              "vdivu.vv v12, v4, v8\n" ST("v12")
              "vsrl.vv v12, v4, v8\n" ST("v12") "vmacc.vv v12, v4, v8\n" ST("v12") "vmax.vv v12, v4, v8\n" ST("v12")
              "vmsltu.vv v0, v8, v4\n vmerge.vvm v12, v4, v8, v0\n" ST("v12")
              "vmadc.vv v0, v4, v8\n vadc.vvm v12, v4, v8, v0\n" ST("v12")
              "vmv.v.i v0, 13\n vmv.v.i v12, -1\n vsetivli x0, 3, e32, m4, tu, mu\n vadd.vi v12, v4, 1, v0.t\n"
              "vsetivli x0, 4, e32, m4, tu, mu\n" ST("v12")
              "vsetivli x0, 4, e16, m2, tu, mu\n vwmul.vv v12, v4, v8\n" ST("v12")
              "vnsra.wi v16, v4, 20\n vsetivli x0, 4, e32, m4, tu, mu\n vsext.vf2 v12, v16\n" ST("v12")
              "vmv.v.i v12, -1\n vredsum.vs v12, v4, v8\n" ST("v12")
              "vmv.v.i v12, -1\n vsetivli x0, 4, e16, m2, tu, mu\n vwredsumu.vs v12, v4, v8\n" ST("v12"),
              OUT([o] "+&r"(o)), IN([a] "r"(a), [b] "r"(b))))
        return 1;
    int row = wrong_row(want, sizeof want);
    if (row)
        return row;

    static const ALIGNED u8 bytes[] = {1, 2, 0xff, 0xfe, 0, 1, 0, 0xff, 0x28, 0x01, 0xf8, 0x0f, 0xf0, 0x0f, 0x00, 0x10,
                               0x00, 0x80, 0x00, 0x40};
    static const u8 fixed[] = {
        1, 2, 0, 0xff,  0, 2, 0, 0xfe,  0, 1, 0xff, 0xfe,  1, 1, 0xff, 0xff,  // vaadd: (1, 3, -1, -3) / 2, rnu rne rdn rod
        0x7f, 0x7f, 0x7d, 0x7c,                                               // vsadd.vx 126
        0x12, 0xff, 0xff, 0xff,                                               // vnclipu by 4, rdn
        0xff, 0x7f, 0x00, 0x20};                                              // vsmul, halfwords
    const u8 *p = bytes;
    ulong none, some;
    o = fresh();
    if (FAILS("zve32x",
              "vsetivli x0, 4, e8, m1, ta, ma\n vle8.v v4, (%[p])\n addi %[p], %[p], 4\n vle8.v v5, (%[p])\n csrwi vxsat, 0\n"
              ".irp r, 0, 1, 2, 3\n csrwi vxrm, \\r\n vaadd.vv v6, v4, v5\n vse8.v v6, (%[o])\n addi %[o], %[o], 4\n .endr\n"
              "csrr %[none], vxsat\n li t0, 126\n vsadd.vx v6, v4, t0\n vse8.v v6, (%[o])\n csrr %[some], vxsat\n"
              "addi %[p], %[p], 4\n vle16.v v8, (%[p])\n csrwi vxrm, 2\n vnclipu.wi v6, v8, 4\n"
              "addi %[o], %[o], 4\n vse8.v v6, (%[o])\n"
              "vsetivli x0, 2, e16, m1, ta, ma\n addi %[p], %[p], 8\n vle16.v v4, (%[p])\n vsmul.vv v6, v4, v4\n"
              "addi %[o], %[o], 4\n vse16.v v6, (%[o])",
              OUT([o] "+&r"(o), [p] "+&r"(p), [none] "=&r"(none), [some] "=&r"(some)), IN()))
        return 2;
    if (differ(result, fixed, sizeof fixed))
        return 3;
    return none == 0 && some == 1 ? 0 : 4;
}

// Every addressing mode: vector, section "Vector Loads and Stores"; norm:vector_ls_eew_emul,
// vector_ls_seg_wholereg_evl; whole register loads and stores do not depend on vtype (norm:vtype_vill_op, note)
PROBE_PART(Zve32x, memory)
{
    static const u8 index8[] = {12, 0, 8, 4};
    static const unsigned short index16[] = {9, 0, 0x120, 2};
    static const u8 want[] = {
        0, 1, 6, 7, 12, 13, 18, 19,  18, 19, 12, 13, 6, 7, 0, 1,         // vlse16, stride 6 and -6
        12, 13, 14, 15, 0, 1, 2, 3, 8, 9, 10, 11, 4, 5, 6, 7,            // vluxei8, words
        9, 0, 33, 2,  0, 3, 6, 9,  1, 4, 7, 10,  2, 5, 8, 11,            // vloxei16, bytes; vlseg3e8
        0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15,            // vle32 with SEW = 8
        0, 0xee, 0xee, 0xee, 0xee, 3, 0xee, 0xee, 0xee, 0xee, 6, 0xee, 0xee, 0xee, 0xee, 9,  // vsse8, stride 5
        0xee, 0xee, 0xee, 0xee, 4, 5, 6, 7, 0xee, 0xee, 0xee, 0xee, 12, 13, 14, 15,          // vse32, elements 1 and 3
        1, 2, 4, 5, 7, 8, 10, 11, 11, 0xee, 0xee, 0xee, 0xee, 0xee, 0xee, 0xee,              // vsseg2e8; vlm, vsm
        3, 0xee, 0xee, 0xee, 9, 0xee, 0xee, 0xee, 6, 0xee, 0xee, 0xee, 0, 0xee, 0xee, 0xee}; // vsoxei8
    u8 *o = fresh();
    ulong count;
    for (int i = 0; i <= 0x4000; i++) {
        page[i] = i + (i >> 8);
        page2[i] = 0xee;
    }
    if (FAILS("zve32x",
              "vsetivli x0, 4, e16, m2, ta, ma\n li t0, 6\n vlse16.v v4, (%[p]), t0\n vse16.v v4, (%[o])\n"
              "li t0, -6\n addi t1, %[p], 18\n vlse16.v v4, (t1), t0\n addi t1, %[o], 8\n vse16.v v4, (t1)\n"
              "vsetivli x0, 4, e32, m4, ta, ma\n vle8.v v16, (%[i8])\n vluxei8.v v8, (%[p]), v16\n"
              "addi %[o], %[o], 16\n vse32.v v8, (%[o])\n"
              "vsetivli x0, 4, e8, m1, ta, ma\n vle16.v v18, (%[i16])\n vloxei16.v v4, (%[p]), v18\n vlseg3e8.v v5, (%[p])\n"
              ".irp r, 4, 5, 6, 7\n addi t1, %[o], 4 * \\r\n vse8.v v\\r, (t1)\n .endr\n"
              "vle32.v v8, (%[p])\n addi %[o], %[o], 32\n vse32.v v8, (%[o])\n"
              "li t0, 5\n addi t1, %[o], 16\n vsse8.v v5, (t1), t0\n"
              "vmv.v.i v0, 10\n addi t1, %[o], 32\n vse32.v v8, (t1), v0.t\n"
              "addi t1, %[o], 48\n vsseg2e8.v v6, (t1)\n"
              "addi t1, %[p], 11\n vlm.v v1, (t1)\n vcpop.m %[n], v1\n addi t1, %[o], 56\n vsm.v v1, (t1)\n"
              "addi t1, %[o], 64\n vsoxei8.v v5, (t1), v16",
              OUT([o] "+&r"(o), [n] "=&r"(count)), IN([p] "r"(page), [i8] "r"(index8), [i16] "r"(index16))))
        return 1;
    int row = wrong_row(want, sizeof want);
    if (row)
        return row;
    if (count != 3)  // vl = 4 bits of 0b1011
        return 2;
    setvl(1, 1ul << 63);
    if (FAILS("zve32x", "vl2re32.v v8, (%[p])\n vs2r.v v8, (%[q])", OUT(), IN([p] "r"(page), [q] "r"(page2))))
        return 3;
    ulong n = csrr(VLENB) << 1;
    return differ(page2, page, n) || page2[n] != 0xee ? 4 : 0;
}

// Masks and permutations: vector, sections "Vector Mask Instructions", "Vector Integer Permutation Instructions"
PROBE_PART(Zve32x, permute)
{
    static const ALIGNED u8 src[] = {10, 20, 30, 0x80, 3, 3, 0, 1, 2, 0, 1, 0, 0, 0, 3, 0};
    static const u8 want[] = {
        0, 1, 2, 3,        0, 0, 1, 1,         // vid, viota of 0b1010
        0xee, 10, 20, 30,  30, 0x80, 0xee, 0xee,  // vslideup 1, vslidedown 2 with vl = 2
        99, 10, 20, 30,    20, 30, 0x80, 99,   // vslide1up, vslide1down
        0x80, 0x80, 10, 20,  0, 0, 0, 0,       // vrgather.vv, vrgather.vx out of range
        30, 20, 10, 0x80,  20, 0x80, 0xee, 0xee,  // vrgatherei16, vcompress
        10, 0x63, 30, 0x63, 0xee, 0xee, 0xee, 0xee};  // vmerge
    u8 *o = fresh();
    ulong count, first, before, incl, only, x;
#define ST4(v) "vse8.v " v ", (%[o])\n addi %[o], %[o], 4\n"
    if (FAILS("zve32x",
              "vsetivli x0, 4, e8, m1, tu, mu\n vle8.v v4, (%[o])\n vmv1r.v v5, v4\n vmv1r.v v6, v4\n"
              "vle8.v v8, (%[s])\n addi t1, %[s], 4\n vle8.v v9, (t1)\n addi t1, %[s], 8\n vle16.v v10, (t1)\n"
              "vmv.v.i v0, 10\n li t0, 99\n"
              "vid.v v12\n" ST4("v12") "viota.m v12, v0\n" ST4("v12")
              "vslideup.vi v4, v8, 1\n" ST4("v4")
              "vsetivli x0, 2, e8, m1, tu, mu\n vslidedown.vi v5, v8, 2\n vsetivli x0, 4, e8, m1, tu, mu\n" ST4("v5")
              "vslide1up.vx v12, v8, t0\n" ST4("v12") "vslide1down.vx v12, v8, t0\n" ST4("v12")
              "vrgather.vv v12, v8, v9\n" ST4("v12") "li t1, -1\n vrgather.vx v12, v8, t1\n" ST4("v12")
              "vrgatherei16.vv v12, v8, v10\n" ST4("v12") "vcompress.vm v6, v8, v0\n" ST4("v6")
              "vmerge.vxm v12, v8, t0, v0\n" ST4("v12")
              "vcpop.m %[c], v0\n vfirst.m %[f], v0\n"
              "vmsbf.m v12, v0\n vmv.x.s %[b], v12\n vmsif.m v12, v0\n vmv.x.s %[i], v12\n vmsof.m v12, v0\n vmv.x.s %[n], v12\n"
              "vmxor.mm v12, v0, v0\n li t1, 0\n vfirst.m t1, v12\n add %[f], %[f], t1\n"
              "li t1, 0x180\n vmv.s.x v12, t1\n vmv.x.s %[x], v12",
              OUT([o] "+&r"(o), [c] "=&r"(count), [f] "=&r"(first), [b] "=&r"(before), [i] "=&r"(incl), [n] "=&r"(only),
                  [x] "=&r"(x)), IN([s] "r"(src))))
        return 1;
    if (differ(result, want, sizeof want))
        return 2;
    if (count != 2 || first != 0)  // the first set bit is 1, of an empty mask -1
        return 3;
    if ((before & 15) != 1 || (incl & 15) != 3 || (only & 15) != 2)
        return 4;
    return x == ~0x7ful ? 0 : 5;  // vmv.s.x truncates, vmv.x.s extends the sign
}

// Precise traps and restart: norm:epc_vstart_op_V_trap, vstart_op, vstart_update, Zve_precise_traps, vector_ff_op.
// The loads and stores run over the end of the memory, which has to be a power of two in size. mtval may be 0 instead of the
// address (priv/machine.adoc, norm:mtval_op); only Sstvala promises more, and only for stval.
PROBE_PART(Zve32x, trap)
{
    ulong size = 1ul << 22, x;
    while (TRY("ld %[x], 0(%[a])", OUT([x] "=&r"(x)), IN([a] "r"(0x80000000ul + size))) == OK)
        size <<= 1;
    ulong end = 0x80000000ul + size, vt = VT(2, 2);
    const u32 *tail = (const u32 *)(end - 8);
    static const u32 fill[] = {0x11, 0x22, 0x33, 0x44};
    u32 got[4];
    if (FAILS("zve32x", "vsetvl x0, %[n], %[vt]\n vle32.v v8, (%[f])", OUT(), IN([n] "r"(4ul), [vt] "r"(vt), [f] "r"(fill))))
        return 1;
    if (TRY(ARCH("zve32x", "vle32.v v8, (%[a])"), OUT(), IN([a] "r"(tail))) != LOAD_FAULT)
        return 2;
    if ((last.tval && last.tval != end) || (*(volatile u32 *)last.epc & 0x707f) != 0x6007)
        return 3;
    if (csrr(VSTART) != 2 || csrr(VL) != 4 || csrr(VTYPE) != vt)
        return 4;
    // continue at vstart, now with good addresses: elements 0 and 1 are from the first try
    if (FAILS("zve32x", "vle32.v v8, (%[f])\n csrr %[x], vstart\n vse32.v v8, (%[g])", OUT([x] "=&r"(x)),
              IN([f] "r"(fill), [g] "r"(got))) || x != 0)
        return 5;
    if (got[0] != tail[0] || got[1] != tail[1] || got[2] != 0x33 || got[3] != 0x44)
        return 6;
    if (TRY(ARCH("zve32x", "vse32.v v8, (%[a])"), OUT(), IN([a] "r"(tail))) != STORE_FAULT ||
        (last.tval && last.tval != end) || csrr(VSTART) != 2)
        return 7;
    csrw(VSTART, 0);
    // fault-only-first: no trap but a shorter vl, which may be even shorter than necessary
    if (FAILS("zve32x", "vle32ff.v v8, (%[a])", OUT(), IN([a] "r"(tail))) || csrr(VL) == 0 || csrr(VL) > 2)
        return 8;
    setvl(4, vt);
    if (TRY(ARCH("zve32x", "vle32ff.v v8, (%[a])"), OUT(), IN([a] "r"(end))) != LOAD_FAULT || csrr(VL) != 4 || csrr(VSTART) != 0)
        return 9;
    return 0;
}

// ---- Zve64x: 64-bit integers ----

// zve64x.adoc; norm:vtype_lmul_fval (LMUL = 1/8 comes with ELEN = 64), vector_ls_indexed_op with 64-bit offsets
PROBE(Zve64x)
{
    static const ulong a[] = {0x00000001ffffffff, 0x8000000000000005}, b[] = {0x0000000300000001, 0xfffffffffffffffe};
    static const ulong want[][2] = {
        {0x0000000500000000, 0x8000000000000003},  // vadd
        {0xfffffffeffffffff, 0xfffffffffffffff6},  // vmul
        {0x0000000000000000, 0x3ffffffffffffffd},  // vdiv
        {0x00000001ffffffff, 0xffffffffffffffff},  // vrem
        {0x00000000ffffffff, 0xfffffffffffffffe},  // vsra
        {0x00000000ffffffff, 0x0000000000000003},  // vwmulu of the low words
        {0x0000000000000005, 0xffffffffffffff80},  // vsext.vf8
        {0x0000000100000003, 0xffffffffffffffff},  // vwredsumu of two words
        {0x8000000200000005, 0xffffffffffffffff},  // vredsum
        {0x8000000000000005, 0x00000001ffffffff},  // vluxei64, offsets above 4 GiB
        {0x123456789abcdef0, 0x00000001ffffffff},  // vslide1up
        {0x0000000080000000, 0x3fffffff80000000},  // vnsrl by 33 to words, then vzext.vf2 and vsll by 31
    };
    static const ulong offset[] = {(1ul << 32) + 8, 1ul << 32};
    static const u8 bytes[] = {5, 0x80};
    ulong vlenb, x;
    u8 *o = fresh();
    if (try_csrr(VLENB, vlenb) != OK)
        return 1;
    if (setvl(~0ul, VT(3, 0)) != vlenb >> 3 || csrr(VTYPE) != VT(3, 0) || setvl(~0ul, VT(0, -3)) != vlenb >> 3)
        return 2;
#define ST64(v) "vse64.v " v ", (%[o])\n addi %[o], %[o], 16\n"
    if (FAILS("zve64x",
              "vsetivli x0, 2, e64, m2, tu, mu\n vle64.v v4, (%[a])\n vle64.v v6, (%[b])\n"
              "vadd.vv v8, v4, v6\n" ST64("v8") "vmul.vv v8, v4, v6\n" ST64("v8") "vdiv.vv v8, v4, v6\n" ST64("v8")
              "vrem.vv v8, v4, v6\n" ST64("v8") "vsra.vv v8, v4, v6\n" ST64("v8")
              "vsetivli x0, 2, e32, m1, tu, mu\n vwmulu.vv v8, v4, v6\n" ST64("v8")
              "vsetivli x0, 2, e64, m2, tu, mu\n vle8.v v10, (%[bytes])\n vsext.vf8 v8, v10\n" ST64("v8")
              "vmv.v.i v8, -1\n vmv.v.i v10, 3\n vsetivli x0, 2, e32, m1, tu, mu\n vwredsumu.vs v8, v4, v10\n" ST64("v8")
              "vsetivli x0, 2, e64, m2, tu, mu\n vmv.v.i v8, -1\n vmv.v.i v10, 1\n vredsum.vs v8, v4, v10\n" ST64("v8")
              "vle64.v v10, (%[i])\n vluxei64.v v8, (%[far]), v10\n" ST64("v8")
              "vslide1up.vx v8, v4, %[s]\n" ST64("v8")
              "li t0, 33\n vsetivli x0, 2, e32, m1, tu, mu\n vnsrl.wx v10, v6, t0\n vsetivli x0, 2, e64, m2, tu, mu\n"
              "vzext.vf2 v8, v10\n vsll.vi v8, v8, 31\n" ST64("v8")
              "vmv.x.s %[x], v4",
              OUT([o] "+&r"(o), [x] "=&r"(x)),
              IN([a] "r"(a), [b] "r"(b), [bytes] "r"(bytes), [i] "r"(offset), [far] "r"((ulong)a - (1ul << 32)),
                 [s] "r"(0x123456789abcdef0ul))))
        return 3;
    int row = wrong_row(want, sizeof want);
    if (row)
        return row;
    return x == a[0] ? 0 : 4;
}

// ---- floating point ----

// zve32f.adoc; vector, section "Vector Floating-Point Instructions": norm:V_fp_frm, fflags_op_V_fp, mstatus_fs_off_V_fp_ill,
// mstatus_fs_dirty_V_fp, vfredosum_op, vmflt_vmfle_vmfgt_vmfge_sqnan_invalid; the estimates are the examples of the manual
PROBE(Zve32f)
{
    static const u32 in[][4] = {
        {0x3fc00000, 0xc0000000, 0x3f400000, 0x40400000},  // x: 1.5, -2, 0.75, 3
        {0x40400000, 0x40800000, 0xbfc00000, 0xc0000000},  // y: 3, 4, -1.5, -2
        {0x3f801000, 0x4b800000, 0x7fc00000, 0x80000000},  // z: 1 + 2^-11, 2^24, qNaN, -0
        {0x3f800800, 0x3f800000, 0x3f800000, 0x00000000},  // w: 1 + 2^-12, 1, 1, +0
        {0x00718abc, 0x7f765432, 0xff800000, 0x40200000},  // two examples of the manual, -inf, 2.5
        {0x4b800000, 0x3f800000, 0xcb800000, 0x3f800000}}; // 2^24, 1, -2^24, 1
    static const u32 want[][4] = {
        {0x40900000, 0x40000000, 0xbf400000, 0x3f800000},  // x + y
        {0x40900000, 0xc1000000, 0xbf900000, 0xc0c00000},  // x * y
        {0x3f000000, 0xbf000000, 0xbf000000, 0xbfc00000},  // x / y
        {0x3fc00000, 0x40000000, 0x3f400000, 0x40400000},  // sqrt(x * x)
        {0x33800000, 0x00000000, 0x00000000, 0x00000000},  // w0 * w0 - z0 = 2^-24 only when fused
        {0x3f800800, 0x3f800000, 0x3f800000, 0x80000000},  // vfmin(z, w): w0, 1, 1 (not the NaN), -0
        {0x00000040, 0x00000040, 0x00000200, 0x00000008},  // vfclass(z)
        {0x7e900000, 0x00214000, 0x80000000, 0x3ecc0000},  // vfrec7
        {0x5f080000, 0x1f820000, 0x7fc00000, 0x3f210000},  // vfrsqrt7
        {0x00000002, 0xfffffffe, 0x00000001, 0x00000003},  // vfcvt.x.f(x), 1.5 and 0.75 to the nearest (even)
        {0x40e00000, 0xc1000000, 0xcf000000, 0xbf800000},  // vfcvt.f.x of 7, -8, -2^31, -1
    };
    const u32 *i = in[0];
    static const u32 ints[] = {7, 0xfffffff8, 0x80000000, 0xffffffff};
    u8 *o = fresh();
    ulong exact, x, flags;
    if (try_csrw(FRM, 0) != OK)
        return 1;
    csrw(FFLAGS, 0);
    if (FAILS("zve32f",
              "vsetivli x0, 4, e32, m4, tu, mu\n vle32.v v4, (%[i])\n addi %[i], %[i], 16\n vle32.v v8, (%[i])\n"
              "vfadd.vv v12, v4, v8\n" ST("v12") "vfmul.vv v12, v4, v8\n" ST("v12") "vfdiv.vv v12, v4, v8\n" ST("v12")
              "vfmul.vv v12, v4, v4\n vfsqrt.v v12, v12\n" ST("v12") "csrr %[exact], fflags\n"
              "addi %[i], %[i], 16\n vle32.v v16, (%[i])\n addi %[i], %[i], 16\n vle32.v v20, (%[i])\n"
              "vmv.v.i v12, 0\n vsetivli x0, 1, e32, m4, tu, mu\n vmv.v.v v12, v16\n vfmsac.vv v12, v20, v20\n"
              "vsetivli x0, 4, e32, m4, tu, mu\n" ST("v12")
              "vfmin.vv v12, v16, v20\n" ST("v12") "vfclass.v v12, v16\n" ST("v12")
              "addi %[i], %[i], 16\n vle32.v v24, (%[i])\n vfrec7.v v12, v24\n" ST("v12") "vfrsqrt7.v v12, v24\n" ST("v12")
              "vfcvt.x.f.v v12, v4\n" ST("v12") "vle32.v v12, (%[n])\n vfcvt.f.x.v v12, v12\n" ST("v12"),
              OUT([o] "+&r"(o), [i] "+&r"(i), [exact] "=&r"(exact)), IN([n] "r"(ints))))
        return 1;
    int row = wrong_row(want, sizeof want);
    if (row)
        return row;
    if (exact != 0)
        return 2;

    // vfredosum in order: ((2^24 + 1) - 2^24) + 1 = 1 because 2^24 + 1 is rounded down. It sets NX, and vfmv.f.s writes ft0:
    // FS becomes Dirty (the CSR writes above had made it Dirty before)
    csrc(0x300, STATUS_FS);
    csrs(0x300, 1ul << 13);
    if (FAILS("zve32f", "vle32.v v4, (%[i])\n vmv.v.i v8, 0\n vfredosum.vs v12, v4, v8\n vfmv.f.s ft0, v12\n fmv.x.w %[x], ft0",
              OUT([x] "=&r"(x)), IN([i] "r"(in[5]))) || x != 0x3f800000 || (csrr(0x300) & STATUS_FS) != STATUS_FS)
        return 3;
    // 1 + 2^-24 to the nearest and up, inexact; a scalar operand
    csrw(FFLAGS, 0);
    o = fresh();
    if (FAILS("zve32f",
              "vle32.v v4, (%[w])\n lui t0, 0x33800\n fmv.w.x ft0, t0\n"
              "vsetivli x0, 3, e32, m4, tu, mu\n vslidedown.vi v8, v4, 1\n"
              "vsetivli x0, 1, e32, m4, ta, ma\n vfadd.vf v16, v8, ft0\n vse32.v v16, (%[o])\n"
              "csrwi frm, 3\n vfadd.vf v12, v8, ft0\n addi t1, %[o], 4\n vse32.v v12, (t1)\n csrwi frm, 0",
              OUT(), IN([w] "r"(in[3]), [o] "r"(o))) || csrr(FFLAGS) != NX)
        return 4;
    if (((u32 *)result)[0] != 0x3f800000 || ((u32 *)result)[1] != 0x3f800001)
        return 5;
    // 1 / 0 sets DZ, but not in an element that is masked off; z < w is invalid for the NaN, z != w is not
    csrw(FFLAGS, 0);
    if (FAILS("zve32f",
              "vsetivli x0, 4, e32, m4, ta, ma\n vle32.v v4, (%[z])\n vle32.v v8, (%[w])\n vmv.v.i v0, 7\n vmv.v.i v12, 1\n"
              "vfcvt.f.x.v v12, v12\n vfdiv.vv v16, v12, v8, v0.t\n vmfne.vv v20, v4, v8\n csrr %[exact], fflags\n"
              "vmv.x.s %[x], v20\n vfdiv.vv v16, v12, v8\n vmflt.vv v20, v4, v8\n csrr %[f], fflags",
              OUT([exact] "=&r"(exact), [x] "=&r"(x), [f] "=&r"(flags)), IN([z] "r"(in[2]), [w] "r"(in[3]))))
        return 6;
    if (exact != NX || (x & 15) != 7 || flags != (NX | DZ | NV))  // NX: 1 / w0
        return 7;
    csrc(0x300, STATUS_FS);
    return TRY(ARCH("zve32f", "vfadd.vv v12, v4, v8"), OUT(), IN()) == ILLEGAL ? 0 : 8;
}

// Single precision together with 64-bit integers: norm:vfwcvt_op, vfncvt_op (vector). Zve64f adds nothing else to Zve32f and
// Zve64x, so remove.py takes these out.
PROBE(Zve64f)
{
    static const u32 f[] = {0x53800001, 0xbfc00000};  // 2^40 + 2^17, -1.5
    static const ulong x[] = {0x1000001, ~0ul}, y[] = {0x7fffffffffffffff, 0xffffff8000000001};
    static const ulong wide[] = {0x10000020000, ~1ul, 0x10000020000, ~0ul, 0x10000020000, 0};
    static const u32 narrow[] = {0x4b800000, 0xbf800000, 0x4b800000, 0x5f800000, 0x5f000000, 0xd3000000};
    u8 *o = fresh();
    csrw(FRM, 0);
    if (FAILS("zve64f",
              "vsetivli x0, 2, e32, m1, ta, ma\n vle32.v v4, (%[f])\n"
              "vfwcvt.x.f.v v8, v4\n" ST64("v8") "vfwcvt.rtz.x.f.v v8, v4\n" ST64("v8") "vfwcvt.xu.f.v v8, v4\n" ST64("v8")
              "vle64.v v8, (%[x])\n vfncvt.f.x.w v4, v8\n vse32.v v4, (%[o])\n addi %[o], %[o], 8\n"
              "vfncvt.f.xu.w v4, v8\n vse32.v v4, (%[o])\n addi %[o], %[o], 8\n"
              "vle64.v v8, (%[y])\n vfncvt.f.x.w v4, v8\n vse32.v v4, (%[o])",
              OUT([o] "+&r"(o)), IN([f] "r"(f), [x] "r"(x), [y] "r"(y))))
        return 1;
    if (differ(result, wide, sizeof wide))
        return 2;
    return differ(result + sizeof wide, narrow, sizeof narrow) ? 3 : 0;
}

// zve64d.adoc; vector, section "Vector Floating-Point Instructions", with the widening and narrowing forms; norm:vfncvt_op (rod)
PROBE(Zve64d)
{
    static const ulong x[] = {0x3ff8000000000000, 0xc000000000000000}, y[] = {0x4008000000000000, 0x4010000000000000};
    static const ulong z[] = {0x3ff0000002000000, 0x3ff0000004000000};  // 1 + 2^-27, 1 + 2^-26
    static const u32 s[] = {0x4b800001, 0xc0000000};                    // 2^24 + 2, -2
    static const ulong want[][2] = {
        {0x4012000000000000, 0x4000000000000000},  // x + y
        {0x4012000000000000, 0xc020000000000000},  // x * y
        {0x3fe0000000000000, 0xbfe0000000000000},  // x / y
        {0x0000000000000002, 0xfffffffffffffffe},  // vfcvt.x.f(x)
        {0x3c90000000000000, 0},                   // z0 * z0 - z1 = 2^-54 only when fused
        {0x4170000020000000, 0xc000000000000000},  // vfwcvt.f.f(s)
        {0x42f0000040000040, 0x4010000000000000},  // vfwmul(s, s)
        {0x4170000000000000, 0},                   // vfwredosum: 0 + s0 + s1
        {0x3ffc000000000000, 0},                   // vfredosum: 2.25 + x0 + x1
    };
    u8 *o = fresh();
    ulong x0;
    csrw(FRM, 0);
    csrw(FFLAGS, 0);
    if (FAILS("zve64d",
              "vsetivli x0, 2, e64, m2, tu, mu\n vle64.v v4, (%[x])\n vle64.v v6, (%[y])\n"
              "vfadd.vv v8, v4, v6\n" ST64("v8") "vfmul.vv v8, v4, v6\n" ST64("v8") "vfdiv.vv v8, v4, v6\n" ST64("v8")
              "vfcvt.x.f.v v8, v4\n" ST64("v8")
              "vle64.v v10, (%[z])\n vslidedown.vi v12, v10, 1\n vmv.v.i v8, 0\n vsetivli x0, 1, e64, m2, tu, mu\n"
              "vmv.v.v v8, v12\n vfmsac.vv v8, v10, v10\n vsetivli x0, 2, e64, m2, tu, mu\n" ST64("v8")
              "vsetivli x0, 2, e32, m1, tu, mu\n vle32.v v10, (%[s])\n vfwcvt.f.f.v v8, v10\n" ST64("v8")
              "vfwmul.vv v8, v10, v10\n" ST64("v8")
              "vsetivli x0, 2, e64, m2, tu, mu\n vmv.v.i v8, 0\n vmv.v.i v12, 0\n"
              "vsetivli x0, 2, e32, m1, tu, mu\n vfwredosum.vs v8, v10, v12\n" ST64("v8")
              "vsetivli x0, 2, e64, m2, tu, mu\n vmv.v.i v8, 0\n fld ft0, (%[q])\n"
              "vfmv.s.f v12, ft0\n vfredosum.vs v8, v4, v12\n" ST64("v8")
              "vfmv.f.s ft1, v4\n fmv.x.d %[x0], ft1",
              OUT([o] "+&r"(o), [x0] "=&r"(x0)),
              IN([x] "r"(x), [y] "r"(y), [z] "r"(z), [s] "r"(s), [q] "r"(&(ulong){0x4002000000000000}))))
        return 1;
    int row = wrong_row(want, sizeof want);
    if (row)
        return row;
    if (x0 != x[0])
        return 2;
    // 1 + 2^-27 and 1 + 2^-23 + 2^-27 to single precision: to the nearest, up, to odd
    static const ulong d[] = {0x3ff0000002000000, 0x3ff0000022000000};
    static const u32 narrow[] = {0x3f800000, 0x3f800001, 0x3f800001, 0x3f800002, 0x3f800001, 0x3f800001};
    o = fresh();
    if (FAILS("zve64d",
              "vsetivli x0, 2, e32, m1, ta, ma\n vle64.v v10, (%[d])\n vfncvt.f.f.w v8, v10\n vse32.v v8, (%[o])\n"
              "csrwi frm, 3\n vfncvt.f.f.w v8, v10\n addi t1, %[o], 8\n vse32.v v8, (t1)\n csrwi frm, 0\n"
              "vfncvt.rod.f.f.w v8, v10\n addi t1, %[o], 16\n vse32.v v8, (t1)", OUT(), IN([d] "r"(d), [o] "r"(o))))
        return 3;
    return differ(result, narrow, sizeof narrow) || csrr(FFLAGS) != NX ? 4 : 0;
}

// zvfhmin.adoc: vfwcvt.f.f.v and vfncvt.f.f.w with SEW = 16
PROBE(Zvfhmin)
{
    // 1.5, -2, the largest, the smallest subnormal, inf, qNaN, -0, the largest subnormal
    static const unsigned short h[] = {0x3e00, 0xc000, 0x7bff, 0x0001, 0x7c00, 0x7e00, 0x8000, 0x03ff};
    static const u32 s[] = {0x3fc00000, 0xc0000000, 0x477fe000, 0x33800000, 0x7f800000, 0x7fc00000, 0x80000000, 0x387fc000};
    // 1 + 2^-11, 1 + 3 * 2^-11, 65520, 2^-25: ties; to the nearest even and up
    static const u32 tie[] = {0x3f801000, 0x3f803000, 0x477ff000, 0x33000000};
    static const unsigned short even[] = {0x3c00, 0x3c02, 0x7c00, 0x0000}, up[] = {0x3c01, 0x3c02, 0x7c00, 0x0001};
    u8 *o = fresh();
    csrw(FRM, 0);
    csrw(FFLAGS, 0);
    if (FAILS("zvfhmin,+zve32f",
              "vsetivli x0, 8, e16, m4, ta, ma\n vle16.v v4, (%[h])\n vfwcvt.f.f.v v8, v4\n vse32.v v8, (%[o])\n"
              "vfncvt.f.f.w v16, v8\n addi %[o], %[o], 32\n vse16.v v16, (%[o])",
              OUT([o] "+&r"(o)), IN([h] "r"(h))))
        return 1;
    if (differ(result, s, sizeof s))
        return 2;
    if (differ(result + 32, h, sizeof h) || csrr(FFLAGS) != 0)
        return 3;
    o = fresh();
    if (FAILS("zvfhmin,+zve32f",
              "vsetivli x0, 4, e16, m2, ta, ma\n vle32.v v8, (%[t])\n vfncvt.f.f.w v4, v8\n vse16.v v4, (%[o])\n"
              "csrwi frm, 3\n vfncvt.f.f.w v4, v8\n addi %[o], %[o], 8\n vse16.v v4, (%[o])\n csrwi frm, 0",
              OUT([o] "+&r"(o)), IN([t] "r"(tie))))
        return 4;
    if (differ(result, even, 8) || differ(result + 8, up, 8))
        return 5;
    if (csrr(FFLAGS) != (NX | UF | OF))
        return 6;
    csrc(0x300, STATUS_FS);
    return TRY(ARCH("zvfhmin,+zve32f", "vfwcvt.f.f.v v8, v4"), OUT(), IN()) == ILLEGAL ? 0 : 7;
}

// ---- V and the vector lengths ----

// V is Zve64d and Zvl128b, plus the high half of 64-bit products and misa.V: v-st-ext.adoc, norm:misa_v_op, V_instr_int,
// V_instr_fixedpt; zve64x.adoc, norm:Zve64_eew64_nsupport_vmulh, Zve64_eew64_nsupport_vsmul
PROBE(V)
{
    static const ulong a[] = {0x00000001ffffffff, 0x8000000000000005}, b[] = {0x0000000300000001, 0xfffffffffffffffe};
    static const ulong want[][2] = {
        {0x0000000000000005, 0x0000000000000000},  // vmulh
        {0x0000000000000005, 0x8000000000000003},  // vmulhu
        {0x0000000000000005, 0x8000000000000005},  // vmulhsu
        {0x2000000000000000, 0x7fffffffffffffff},  // vsmul: 0.5 * 0.5, -1 * -1
        {0x4012000000000000, 0xc020000000000000},  // vfmul: 1.5 * 3, -2 * 4
    };
    static const ulong q[] = {1ul << 62, 1ul << 63};
    static const ulong x[] = {0x3ff8000000000000, 0xc000000000000000}, y[] = {0x4008000000000000, 0x4010000000000000};
    u8 *o = fresh();
    ulong vl, sat;
    if (csrr(0x301) && !(csrr(0x301) >> ('V' - 'A') & 1))
        return 1;
    // VLEN >= 128: two elements in one register
    if (FAILS("v",
              "csrwi vxsat, 0\n vsetivli %[vl], 2, e64, m1, ta, ma\n vle64.v v4, (%[a])\n vle64.v v5, (%[b])\n"
              "vmulh.vv v6, v4, v5\n" ST64("v6") "vmulhu.vv v6, v4, v5\n" ST64("v6") "vmulhsu.vv v6, v4, v5\n" ST64("v6")
              "vle64.v v4, (%[q])\n vsmul.vv v6, v4, v4\n" ST64("v6") "csrr %[sat], vxsat\n"
              "vle64.v v4, (%[x])\n vle64.v v5, (%[y])\n vfmul.vv v6, v4, v5\n" ST64("v6"),
              OUT([o] "+&r"(o), [vl] "=&r"(vl), [sat] "=&r"(sat)),
              IN([a] "r"(a), [b] "r"(b), [q] "r"(q), [x] "r"(x), [y] "r"(y))))
        return 2;
    if (vl != 2 || sat != 1)
        return 3;
    return wrong_row(want, sizeof want);
}

// Every register really has n bytes: norm:Zvl_min_vlen_tbl, vlenb_acc_op, vlmax (vector)
static int vlen_at_least(ulong n)
{
    static const u8 bytes[] = {1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17};
    ulong vlenb, vl, max;
    u8 *o = fresh();
    if (try_csrr(VLENB, vlenb) != OK || vlenb < n)
        return 1;
    if (FAILS("zve32x",
              "vsetvli %[max], x0, e8, m1, ta, ma\n vsetvli %[vl], %[n], e8, m1, ta, ma\n vle8.v v30, (%[b])\n"
              "addi t1, %[b], 1\n vle8.v v31, (t1)\n vse8.v v30, (%[o])\n add t1, %[o], %[n]\n vse8.v v31, (t1)",
              OUT([max] "=&r"(max), [vl] "=&r"(vl)), IN([n] "r"(n), [b] "r"(bytes), [o] "r"(o))))
        return 2;
    if (max != vlenb || vl != n)
        return 3;
    return differ(result, bytes, n) || differ(result + n, bytes + 1, n) ? 4 : 0;
}

// The Zvl extensions do not bring vector instructions themselves; without any there is no VLEN, and the probes fail.
PROBE(Zvl32b) { return vlen_at_least(4); }
PROBE(Zvl64b) { return vlen_at_least(8); }
PROBE(Zvl128b) { return vlen_at_least(16); }

// ---- bit manipulation and carry-less multiplication ----

static const u32 word[] = {0x01234567, 0x80000001, 0x00f00000, 0x00000000};

// zvbb.adoc: norm:vandn_op, vbrev8-v_op, vrev8-v_op, vrol_op, vror_op (the amount is taken modulo SEW)
PROBE(Zvkb)
{
    static const u32 amount[] = {4, 33, 31, 0};
    static const u32 want[][4] = {
        {0x00004567, 0x00000001, 0x00000000, 0x00000000},  // vandn.vx 0xffff0000
        {0x01234563, 0x80000000, 0x00f00000, 0x00000000},  // vandn.vv amount
        {0x80c4a2e6, 0x01000080, 0x000f0000, 0x00000000},  // vbrev8
        {0x67452301, 0x01000080, 0x0000f000, 0x00000000},  // vrev8
        {0x12345670, 0x00000003, 0x00780000, 0x00000000},  // vrol.vv
        {0x70123456, 0xc0000000, 0x01e00000, 0x00000000},  // vror.vv
        {0x12345670, 0x00000018, 0x0f000000, 0x00000000},  // vrol.vx 36
        {0x091a2b38, 0x0000000c, 0x07800000, 0x00000000},  // vror.vi 29
        {0x23016745, 0x00800100, 0xf0000000, 0x00000000},  // vrev8, halfwords
    };
    u8 *o = fresh();
    if (FAILS("zvkb,+zve32x",
              "vsetivli x0, 4, e32, m4, ta, ma\n vle32.v v4, (%[w])\n vle32.v v8, (%[n])\n"
              "lui t0, 0xffff0\n vandn.vx v12, v4, t0\n" ST("v12") "vandn.vv v12, v4, v8\n" ST("v12")
              "vbrev8.v v12, v4\n" ST("v12") "vrev8.v v12, v4\n" ST("v12")
              "vrol.vv v12, v4, v8\n" ST("v12") "vror.vv v12, v4, v8\n" ST("v12")
              "li t0, 36\n vrol.vx v12, v4, t0\n" ST("v12") "vror.vi v12, v4, 29\n" ST("v12")
              "vsetivli x0, 8, e16, m4, ta, ma\n vrev8.v v12, v4\n vse16.v v12, (%[o])",
              OUT([o] "+&r"(o)), IN([w] "r"(word), [n] "r"(amount))))
        return 1;
    int row = wrong_row(want, sizeof want);
    if (row)
        return row;
    // 64-bit elements, when the hart has them; vror.vi has a 6-bit immediate
    static const ulong x[] = {0x0123456789abcdef, 0x8000000000000001};
    static const ulong want64[] = {0x6789abcdef012345, 0x0000000001800000, 0xefcdab8967452301, 0x0100000000000080};
    if (setvl(2, VT(3, 1)) != 2)
        return 0;
    if (FAILS("zvkb,+zve64x", "vle64.v v4, (%[x])\n vror.vi v8, v4, 40\n vse64.v v8, (%[o])\n vrev8.v v8, v4\n"
              "addi t1, %[o], 16\n vse64.v v8, (t1)", OUT(), IN([x] "r"(x), [o] "r"(result))))
        return 2;
    return differ(result, want64, sizeof want64) ? 3 : 0;
}

// What Zvbb has and Zvkb has not, zvbb.adoc: norm:vbrev-v_op, vclz-v_op_zeroinput, vctz-v_op_zeroinput, vcpop-v_op, vwsll_op
PROBE(Zvbb)
{
    static const unsigned short half[] = {0x8001, 0x00ff, 0x1234, 0xffff}, amount[] = {0, 31, 36, 16};
    static const u32 want[][4] = {
        {0xe6a2c480, 0x80000001, 0x00000f00, 0x00000000},  // vbrev
        {7, 0, 8, 32},                                     // vclz
        {0, 0, 20, 32},                                    // vctz
        {12, 2, 4, 0},                                     // vcpop
        {0x00008001, 0x80000000, 0x00012340, 0xffff0000},  // vwsll.vv, the amount modulo 32
        {0x00020000, 0x01fe0000, 0x24680000, 0xfffe0000},  // vwsll.vi 17
        {0x00040008, 0x000007f8, 0x000091a0, 0x0007fff8},  // vwsll.vx 35
    };
    u8 *o = fresh();
    if (FAILS("zvbb,+zve32x",
              "vsetivli x0, 4, e32, m4, ta, ma\n vle32.v v4, (%[w])\n"
              "vbrev.v v12, v4\n" ST("v12") "vclz.v v12, v4\n" ST("v12")
              "vctz.v v12, v4\n" ST("v12") "vcpop.v v12, v4\n" ST("v12")
              "vsetivli x0, 4, e16, m2, ta, ma\n vle16.v v4, (%[h])\n vle16.v v8, (%[n])\n"
              "vwsll.vv v12, v4, v8\n" ST("v12") "vwsll.vi v12, v4, 17\n" ST("v12")
              "li t0, 35\n vwsll.vx v12, v4, t0\n" ST("v12"),
              OUT([o] "+&r"(o)), IN([w] "r"(word), [h] "r"(half), [n] "r"(amount))))
        return 1;
    return wrong_row(want, sizeof want);
}

// zvbc.adoc: norm:vclmul_op, vclmulh_op
PROBE(Zvbc)
{
    static const ulong a[] = {0x0123456789abcdef, ~0ul}, b[] = {0xfedcba9876543210, ~0ul};
    static const ulong want[][2] = {
        {0x40a0789828c810f0, 0x5555555555555555},  // vclmul.vv
        {0x00e038d8688850b0, 0x5555555555555555},  // vclmulh.vv
        {0x8365cfa89afc5631, 0x8000000000000001},  // vclmul.vx
        {0x0091a2b3c4d5e6f7, 0x7ffffffffffffffe},  // vclmulh.vx
        {0xffffffffffffffff, 0x8000000000000001},  // vclmul.vx, element 0 masked off
    };
    u8 *o = fresh();
    if (FAILS("zvbc,+zve64x",
              "vsetivli x0, 2, e64, m2, ta, mu\n vle64.v v4, (%[a])\n vle64.v v6, (%[b])\n"
              "vclmul.vv v8, v4, v6\n" ST64("v8") "vclmulh.vv v8, v4, v6\n" ST64("v8")
              "vclmul.vx v8, v4, %[k]\n" ST64("v8") "vclmulh.vx v8, v4, %[k]\n" ST64("v8")
              "vmv.v.i v0, 2\n vmv.v.i v8, -1\n vclmul.vx v8, v4, %[k], v0.t\n" ST64("v8"),
              OUT([o] "+&r"(o)), IN([a] "r"(a), [b] "r"(b), [k] "r"(0x8000000000000003ul))))
        return 1;
    return wrong_row(want, sizeof want);
}

// ---- AES, SHA-2, GHASH. The helpers return nonzero when an instruction traps. ----

static const ALIGNED u8 count_up[] = {0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15,
                              16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31};

// AES-128 of two blocks with one key (the .vs forms take only element group 0 of the key). keys: 11 round keys and 16 bytes more.
static int aes128(const void *key, const void *in, void *out, u8 *keys)
{
    return FAILS("zvkned,+zve32x",
                 "vsetivli x0, 8, e32, m8, tu, mu\n vle32.v v8, (%[in])\n vmv.v.i v16, -1\n"
                 "vsetivli x0, 4, e32, m8, tu, mu\n vle32.v v16, (%[key])\n vsetivli x0, 8, e32, m8, tu, mu\n"
                 "vse32.v v16, (%[ks])\n vaesz.vs v8, v16\n"
                 ".irp r, 1, 2, 3, 4, 5, 6, 7, 8, 9\n vaeskf1.vi v16, v16, \\r\n vaesem.vs v8, v16\n"
                 "addi %[ks], %[ks], 16\n vse32.v v16, (%[ks])\n .endr\n"
                 "vaeskf1.vi v16, v16, 10\n vaesef.vs v8, v16\n addi %[ks], %[ks], 16\n vse32.v v16, (%[ks])\n"
                 "vse32.v v8, (%[out])",
                 OUT([ks] "+&r"(keys)), IN([key] "r"(key), [in] "r"(in), [out] "r"(out)));
}

static const ALIGNED u8 aes_plain[] = {0x00, 0x11, 0x22, 0x33, 0x44, 0x55, 0x66, 0x77, 0x88, 0x99, 0xaa, 0xbb, 0xcc, 0xdd, 0xee, 0xff,
                               0x00, 0x01, 0x02, 0x03, 0x04, 0x05, 0x06, 0x07, 0x08, 0x09, 0x0a, 0x0b, 0x0c, 0x0d, 0x0e, 0x0f};

// FIPS-197 appendix C.1 (AES-128) and C.3 (AES-256), both directions;
// zvk.adoc: norm:Zvkned_insns_tbl, veccrypto_vsins_vs2function
PROBE(Zvkned)
{
    static const u8 want128[] = {0x69, 0xc4, 0xe0, 0xd8, 0x6a, 0x7b, 0x04, 0x30, 0xd8, 0xcd, 0xb7, 0x80, 0x70, 0xb4, 0xc5, 0x5a,
                                 0x0a, 0x94, 0x0b, 0xb5, 0x41, 0x6e, 0xf0, 0x45, 0xf1, 0xc3, 0x94, 0x58, 0xc6, 0x53, 0xea, 0x5a};
    static const u8 want256[] = {0x8e, 0xa2, 0xb7, 0xca, 0x51, 0x67, 0x45, 0xbf, 0xea, 0xfc, 0x49, 0x90, 0x4b, 0x49, 0x60, 0x89};
    static ALIGNED u8 keys[14 * 16];  // AES-256 has 15 round keys, the last one is not stored
    ALIGNED u8 text[32];
    if (aes128(count_up, aes_plain, text, keys))
        return 1;
    if (differ(text, want128, 32))
        return 2;
    // back, with .vs on both blocks
    const u8 *k = keys + 160;
    if (FAILS("zvkned,+zve32x",
              "vsetivli x0, 8, e32, m8, ta, ma\n vle32.v v8, (%[t])\n vle32.v v16, (%[k])\n vaesz.vs v8, v16\n"
              ".rept 9\n addi %[k], %[k], -16\n vle32.v v16, (%[k])\n vaesdm.vs v8, v16\n .endr\n"
              "addi %[k], %[k], -16\n vle32.v v16, (%[k])\n vaesdf.vs v8, v16\n vse32.v v8, (%[t])",
              OUT([k] "+&r"(k)), IN([t] "r"(text))))
        return 3;
    if (differ(text, aes_plain, 32))
        return 4;
    // AES-256, one block, .vv; the round keys alternate between v12 and v16
    u8 *ks = keys;
    if (FAILS("zvkned,+zve32x",
              "vsetivli x0, 4, e32, m4, ta, ma\n vle32.v v8, (%[p])\n vle32.v v12, (%[key])\n"
              "addi t1, %[key], 16\n vle32.v v16, (t1)\n"
              "vaesz.vs v8, v12\n vaesem.vv v8, v16\n vse32.v v12, (%[ks])\n addi %[ks], %[ks], 16\n vse32.v v16, (%[ks])\n"
              ".irp r, 2, 4, 6, 8, 10, 12\n"
              "vaeskf2.vi v12, v16, \\r\n vaesem.vv v8, v12\n addi %[ks], %[ks], 16\n vse32.v v12, (%[ks])\n"
              "vaeskf2.vi v16, v12, \\r + 1\n vaesem.vv v8, v16\n addi %[ks], %[ks], 16\n vse32.v v16, (%[ks])\n .endr\n"
              "vaeskf2.vi v12, v16, 14\n vaesef.vv v8, v12\n vse32.v v8, (%[t])",
              OUT([ks] "+&r"(ks)), IN([p] "r"(aes_plain), [key] "r"(count_up), [t] "r"(text))))
        return 5;
    if (differ(text, want256, 16))
        return 6;
    ks = keys + 13 * 16;
    if (FAILS("zvkned,+zve32x",
              "vaesz.vs v8, v12\n"
              ".rept 13\n vle32.v v16, (%[ks])\n vaesdm.vv v8, v16\n addi %[ks], %[ks], -16\n .endr\n"
              "vle32.v v16, (%[ks])\n vaesdf.vv v8, v16\n vse32.v v8, (%[t])", OUT([ks] "+&r"(ks)), IN([t] "r"(text))))
        return 7;
    return differ(text, aes_plain, 16) ? 8 : 0;
}

// FIPS-180-4 sections 4.2.3 and 5.3.5. The constants of SHA-256 are the upper halves of these.
static const ulong sha_k[80] = {
    0x428a2f98d728ae22, 0x7137449123ef65cd, 0xb5c0fbcfec4d3b2f, 0xe9b5dba58189dbbc, 0x3956c25bf348b538,
    0x59f111f1b605d019, 0x923f82a4af194f9b, 0xab1c5ed5da6d8118, 0xd807aa98a3030242, 0x12835b0145706fbe,
    0x243185be4ee4b28c, 0x550c7dc3d5ffb4e2, 0x72be5d74f27b896f, 0x80deb1fe3b1696b1, 0x9bdc06a725c71235,
    0xc19bf174cf692694, 0xe49b69c19ef14ad2, 0xefbe4786384f25e3, 0x0fc19dc68b8cd5b5, 0x240ca1cc77ac9c65,
    0x2de92c6f592b0275, 0x4a7484aa6ea6e483, 0x5cb0a9dcbd41fbd4, 0x76f988da831153b5, 0x983e5152ee66dfab,
    0xa831c66d2db43210, 0xb00327c898fb213f, 0xbf597fc7beef0ee4, 0xc6e00bf33da88fc2, 0xd5a79147930aa725,
    0x06ca6351e003826f, 0x142929670a0e6e70, 0x27b70a8546d22ffc, 0x2e1b21385c26c926, 0x4d2c6dfc5ac42aed,
    0x53380d139d95b3df, 0x650a73548baf63de, 0x766a0abb3c77b2a8, 0x81c2c92e47edaee6, 0x92722c851482353b,
    0xa2bfe8a14cf10364, 0xa81a664bbc423001, 0xc24b8b70d0f89791, 0xc76c51a30654be30, 0xd192e819d6ef5218,
    0xd69906245565a910, 0xf40e35855771202a, 0x106aa07032bbd1b8, 0x19a4c116b8d2d0c8, 0x1e376c085141ab53,
    0x2748774cdf8eeb99, 0x34b0bcb5e19b48a8, 0x391c0cb3c5c95a63, 0x4ed8aa4ae3418acb, 0x5b9cca4f7763e373,
    0x682e6ff3d6b2b8a3, 0x748f82ee5defb2fc, 0x78a5636f43172f60, 0x84c87814a1f0ab72, 0x8cc702081a6439ec,
    0x90befffa23631e28, 0xa4506cebde82bde9, 0xbef9a3f7b2c67915, 0xc67178f2e372532b, 0xca273eceea26619c,
    0xd186b8c721c0c207, 0xeada7dd6cde0eb1e, 0xf57d4f7fee6ed178, 0x06f067aa72176fba, 0x0a637dc5a2c898a6,
    0x113f9804bef90dae, 0x1b710b35131c471b, 0x28db77f523047d84, 0x32caab7b40c72493, 0x3c9ebe0a15c9bebc,
    0x431d67c49c100d4c, 0x4cc5d4becb3e42b6, 0x597f299cfc657e2a, 0x5fcb6fab3ad6faec, 0x6c44198c4a475817};
static const ulong sha_init[8] = {0x6a09e667f3bcc908, 0xbb67ae8584caa73b, 0x3c6ef372fe94f82b, 0xa54ff53a5f1d36f1,
                                  0x510e527fade682d1, 0x9b05688c2b3e6c1f, 0x1f83d9abfb41bd6b, 0x5be0cd19137e2179};
static const u8 sha_order[8] = {5, 4, 1, 0, 7, 6, 3, 2};  // two element groups: f e b a, h g d c

// Four rounds and the next four words of the message schedule (zvk.adoc, vsha2c and vsha2ms). abef: v4, cdgh: v8.
#define SHA_ROUNDS(e, w0, w1, w2, w3) \
    "vle" e ".v v28, (%[k])\n addi %[k], %[k], " e " / 2\n vadd.vv v28, v28, " w0 "\n" \
    "vsha2cl.vv v8, v4, v28\n vsha2ch.vv v4, v8, v28\n" \
    "vmerge.vvm v28, " w2 ", " w1 ", v0\n vsha2ms.vv " w0 ", v28, " w3 "\n"
#define SHA_BLOCK(e, ext) \
    FAILS(ext, "vsetivli x0, 4, e" e ", m4, ta, ma\n vmv.v.i v0, 1\n" \
          "vle" e ".v v4, (%[s])\n addi t1, %[s], " e " / 2\n vle" e ".v v8, (t1)\n" \
          ".irp r, 12, 16, 20, 24\n vle" e ".v v\\r, (%[w])\n addi %[w], %[w], " e " / 2\n .endr\n" \
          "1:" SHA_ROUNDS(e, "v12", "v16", "v20", "v24") SHA_ROUNDS(e, "v16", "v20", "v24", "v12") \
          SHA_ROUNDS(e, "v20", "v24", "v12", "v16") SHA_ROUNDS(e, "v24", "v12", "v16", "v20") \
          "addi %[n], %[n], -1\n bnez %[n], 1b\n" \
          "vle" e ".v v12, (%[s])\n addi t1, %[s], " e " / 2\n vle" e ".v v16, (t1)\n" \
          "vadd.vv v4, v4, v12\n vadd.vv v8, v8, v16\n" \
          "vse" e ".v v4, (%[s])\n vse" e ".v v8, (t1)", \
          OUT([w] "+&r"(w), [k] "+&r"(k), [n] "+&r"(n)), IN([s] "r"(state)))

// The hash of "abc" as eight words
static int sha256_abc(u32 *hash)
{
    u32 block[16] = {0x61626380, [15] = 24}, table[64], state[8], *w = block, *k = table;
    ulong n = 4;
    for (int i = 0; i < 64; i++)
        table[i] = sha_k[i] >> 32;
    for (int i = 0; i < 8; i++)
        state[i] = sha_init[sha_order[i]] >> 32;
    if (SHA_BLOCK("32", "zvknha,+zve32x"))
        return 1;
    for (int i = 0; i < 8; i++)
        hash[sha_order[i]] = state[i];
    return 0;
}

static int sha512_abc(ulong *hash)
{
    ulong block[16] = {0x6162638000000000, [15] = 24}, state[8], n = 5, *w = block;
    const ulong *k = sha_k;
    for (int i = 0; i < 8; i++)
        state[i] = sha_init[sha_order[i]];
    if (SHA_BLOCK("64", "zvknhb,+zve64x"))
        return 1;
    for (int i = 0; i < 8; i++)
        hash[sha_order[i]] = state[i];
    return 0;
}

// SHA-256 with SEW = 32: zvk.adoc, norm:Zvknha_sha256, vsha2chl-vv_op, vsha2ms-vv_op; the digest is from FIPS-180-4
PROBE(Zvknha)
{
    static const u32 want[] = {0xba7816bf, 0x8f01cfea, 0x414140de, 0x5dae2223, 0xb00361a3, 0x96177a9c, 0xb410ff61, 0xf20015ad};
    u32 hash[8];
    if (sha256_abc(hash))
        return 1;
    return differ(hash, want, sizeof want) ? 2 : 0;
}

// The same instructions with SEW = 64 are SHA-512: zvk.adoc, norm:Zvknhb_sha256_sha512
PROBE(Zvknhb)
{
    static const ulong want[] = {0xddaf35a193617aba, 0xcc417349ae204131, 0x12e6fa4e89a97ea2, 0x0a9eeee64b55d39a,
                                 0x2192992a274fc1a8, 0x36ba3c23a3feebbd, 0x454d4423643ce80e, 0x2a9ac94fa54ca49f};
    ulong hash[8];
    if (sha512_abc(hash))
        return 1;
    return differ(hash, want, sizeof want) ? 2 : 0;
}

static int ghash(void *y, const void *h, const void *x)  // y = (y ^ x) * h
{
    return FAILS("zvkg,+zve32x",
                 "vsetivli x0, 4, e32, m4, ta, ma\n vle32.v v4, (%[y])\n vle32.v v8, (%[h])\n vle32.v v12, (%[x])\n"
                 "vghsh.vv v4, v8, v12\n vse32.v v4, (%[y])", OUT(), IN([y] "r"(y), [h] "r"(h), [x] "r"(x)));
}

// Test case 2 of the GCM specification (McGrew, Viega), appendix B; zvk.adoc: norm:vghsh-vv_op, vgmul-vv_op
PROBE(Zvkg)
{
    static const ALIGNED u8 h[] = {0x66, 0xe9, 0x4b, 0xd4, 0xef, 0x8a, 0x2c, 0x3b, 0x88, 0x4c, 0xfa, 0x59, 0xca, 0x34, 0x2b, 0x2e};
    static const ALIGNED u8 c[] = {0x03, 0x88, 0xda, 0xce, 0x60, 0xb6, 0xa3, 0x92, 0xf3, 0x28, 0xc2, 0xb9, 0x71, 0xb2, 0xfe, 0x78};
    static const ALIGNED u8 len[] = {[15] = 128};
    static const u8 y1[] = {0x5e, 0x2e, 0xc7, 0x46, 0x91, 0x70, 0x62, 0x88, 0x2c, 0x85, 0xb0, 0x68, 0x53, 0x53, 0xde, 0xb7};
    static const u8 y2[] = {0xf3, 0x8c, 0xbb, 0x1a, 0xd6, 0x92, 0x23, 0xdc, 0xc3, 0x45, 0x7a, 0xe5, 0xb6, 0xb0, 0xf8, 0x85};
    ALIGNED u8 y[16] = {0};
    if (ghash(y, h, c))
        return 1;
    if (differ(y, y1, 16))
        return 2;
    if (ghash(y, h, len) || differ(y, y2, 16))
        return 3;
    // two element groups: c * h and h * c
    if (FAILS("zvkg,+zve32x",
              "vsetivli x0, 4, e32, m8, tu, mu\n vle32.v v8, (%[c])\n vle32.v v16, (%[h])\n vsetivli x0, 8, e32, m8, tu, mu\n"
              "vmv8r.v v24, v8\n vslideup.vi v8, v16, 4\n vslideup.vi v16, v24, 4\n vgmul.vv v8, v16\n vse32.v v8, (%[o])",
              OUT(), IN([c] "r"(c), [h] "r"(h), [o] "r"(fresh()))))
        return 4;
    return differ(result, y1, 16) || differ(result + 16, y1, 16) ? 5 : 0;
}

// AES-128-GCM of count_up. Key and IV are the first 28 bytes of SHA-512("abc"), so every part of the suite is needed:
// Zvknhb for the hash, Zvkb for the byte order of hash and counter, Zvkned, and for the tag Zvkg.
// The expected values are from OpenSSL (Python's cryptography). 0: good, otherwise the step.
static int suite(int with_tag)
{
    static const u8 want[] = {0x19, 0x5a, 0x48, 0xf2, 0x10, 0x22, 0xd7, 0x5a, 0xbd, 0x58, 0xa4, 0xf5, 0x4f, 0x17, 0xdd, 0x66,
                              0x27, 0x8f, 0x4a, 0xa9, 0xe7, 0x79, 0x54, 0x4b, 0x8d, 0xa1, 0x84, 0xd6, 0x50, 0x2f, 0x55, 0xd1};
    static const u8 want_tag[] = {0x7e, 0x4e, 0x4a, 0x12, 0x78, 0xe8, 0xf7, 0x79, 0x77, 0xd4, 0x20, 0x15, 0x83, 0x83, 0x03, 0x5a};
    static const u32 one_two[] = {0, 0, 0, 1, 0, 0, 0, 2};
    static const ALIGNED u8 lengths[] = {[14] = 1, [15] = 0};  // no associated data, 256 bits of text
    static ALIGNED u8 keys[192];
    ulong hash[8], first[4] = {0}, counter[4], text[4], tag[2] = {0};
    if (sha512_abc(hash))
        return 1;
    if (FAILS("zvkb,+zve64x", "vsetivli x0, 4, e64, m4, ta, ma\n vle64.v v4, (%[h])\n vrev8.v v4, v4\n vse64.v v4, (%[h])",
              OUT(), IN([h] "r"(hash))))
        return 2;
    first[2] = hash[2];                                      // block 0: zero, gives the hash key; block 1: IV, 1
    first[3] = (hash[3] & 0xffffffff) | 1ul << 56;
    if (FAILS("zvkb,+zve32x",
              "vsetivli x0, 4, e32, m8, tu, mu\n vle32.v v8, (%[j])\n vmv8r.v v16, v8\n vsetivli x0, 8, e32, m8, tu, mu\n"
              "vslideup.vi v16, v8, 4\n vle32.v v24, (%[n])\n vrev8.v v16, v16\n vadd.vv v16, v16, v24\n vrev8.v v16, v16\n"
              "vse32.v v16, (%[c])", OUT(), IN([j] "r"(first + 2), [n] "r"(one_two), [c] "r"(counter))))
        return 3;
    if (aes128(hash, first, first, keys) || aes128(hash, counter, text, keys))
        return 4;
    for (int i = 0; i < 4; i++)
        text[i] ^= ((const ulong *)count_up)[i];
    if (differ(text, want, 32))
        return 5;
    if (!with_tag)
        return 0;
    if (ghash(tag, first, text) || ghash(tag, first, text + 2) || ghash(tag, first, lengths))
        return 6;
    tag[0] ^= first[2];
    tag[1] ^= first[3];
    return differ(tag, want_tag, 16) ? 7 : 0;
}

// Names for Zvkned, Zvknhb, Zvkb, Zvkt, and these with Zvkg: zvk.adoc, norm:Zvkn_def, Zvkng_def
PROBE(Zvkn) { return suite(0); }
PROBE(Zvkng) { return suite(1); }

// The least mcycle of 8 runs with all elements of the operands equal to a and b. Every result goes, as 0, into the next
// instruction. Same method as Zkt in scalar.c.
static ulong vector_cycles(ulong (*code)(void), ulong a, ulong b)
{
    ulong min = ~0ul;
    for (int i = 0; i < 8; i++) {
        asm volatile(ARCH("zve32x", "vsetivli x0, 4, e32, m4, ta, ma\n vmv.v.x v8, %0\n vmv.v.x v12, %1\n vmv.v.x v16, %0")
                     :: "r"(a), "r"(b));
        ulong n = code();
        min = n < min ? n : min;
    }
    return min;
}
#define LATENCY(name, ext, insns) static ulong name(void) { ulong n; \
    asm volatile(ARCH(ext, "csrr %0, mcycle\n .rept 4\n .irp i, " insns "\n \\i v16, v8, v12\n vxor.vv v16, v16, v16\n" \
                           "vor.vv v8, v8, v16\n .endr\n .endr\n vmv.x.s t0, v8\n csrr t0, mcycle\n sub %0, t0, %0") \
                 : "=&r"(n) :: "t0"); return n; }
LATENCY(latency_base, "zve32x", "vadd.vv, vsub.vv, vand.vv, vxor.vv, vsll.vv, vsrl.vv, vsra.vv, vmul.vv, vmulh.vv, vmulhu.vv, vmacc.vv")
LATENCY(latency_zvbb, "zvbb,+zve32x", "vandn.vv, vrol.vv, vror.vv")

// A sample of the listed instructions takes the same time for a sample of the data; see Zkt about mcycle. zvk.adoc norm:Zvkt_req
PROBE(Zvkt)
{
    static ulong (*const code[])(void) = {latency_base, latency_zvbb};
    ulong t;
    int have_zvbb = !FAILS("zvbb,+zve32x", "vsetivli x0, 4, e32, m4, ta, ma\n vandn.vv v16, v8, v12", , );
    if (try_csrr(VLENB, t) != OK)
        return 1;
    for (int i = 0; i <= have_zvbb; i++) {
        ulong want = vector_cycles(code[i], 0, 0);
        if (want != vector_cycles(code[i], ~0ul, ~0ul) || want != vector_cycles(code[i], 1ul << 31, 31)
            || want != vector_cycles(code[i], 3, 0x12345678) || want != vector_cycles(code[i], 0x12345678, 1))
            return 2 + i;
    }
    return 0;
}
