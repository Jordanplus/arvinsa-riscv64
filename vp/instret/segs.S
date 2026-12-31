// The measured segments. BEGIN and END read minstret; the difference minus 1 (the first read counts itself) is what lies
// between them. The known answers are in check.py; the comment behind each segment says what they add up.
//
// Rules: everything before BEGIN is preparation. main.c resets the CSRs before each segment, and a trap ends the program as long
// as the segment sets no handler. The handlers do not look at the cause: check.py does, in the logs. s9 counts events (traps handled, failed SC) and is printed too. s9-s11 and t6 are reserved.
// One instruction per line. LONG is where `collatz` starts, RETRIES the rounds of `lrsc_retry`.
#include "instret.h"
  .option arch, +zifencei

.macro SEG name, order=1             // order 2: behind the total, for what is not a plain count of minstret
  .pushsection .rodata
9: .asciz "\name"
  .popsection
  .pushsection .probes.\order, "a"   // link.ld of isa_probe sorts these
  .dword 9b, seg_\name, \order
  .popsection
  .balign 4
seg_\name:
.endm

.macro BEGIN counter=minstret
  csrr  s10, \counter
.endm

.macro END counter=minstret
  csrr  s11, \counter
  j     seg_end
.endm

.macro HANDLER label                 // for traps to M-mode
  la    t5, \label
  csrw  mtvec, t5
.endm

.macro LOWER mode, code, end         // the first `mret` in the segment goes to \code in S or U; its last ecall to \end in M
  la    t5, \code
.if \mode == 0
  li    t4, USER_OFFSET
  add   t5, t5, t4
.endif
  csrw  mepc, t5
  li    t5, \mode << 11
  csrs  mstatus, t5
  ld    t5, satp_sv39
  csrw  satp, t5
  sfence.vma
  HANDLER \end
.endm

.macro UNMAP                         // FAULTS pages of S-mode, not the first one
  la    s8, leaf_s + 8
  .set  i, 0
  .rept FAULTS
  ld    t0, i(s8)
  andi  t0, t0, -2
  sd    t0, i(s8)
  .set  i, i + 8
  .endr
.endm

  .text
// void run_seg(void (*seg)(void), ulong result[2])
  .globl run_seg
run_seg:
  la    t0, ctx
  .irp  r, 0,1,2,3,4,5,6,7,8,9,10,11
  sd    s\r, 8*\r(t0)
  .endr
  sd    ra, 96(t0)
  sd    sp, 104(t0)
  sd    a1, 112(t0)
  li    s9, 0
  jr    a0
seg_end:
  la    t0, ctx
  ld    a1, 112(t0)
  sub   s11, s11, s10
  addi  s11, s11, -1
  sd    s11, 0(a1)
  sd    s9, 8(a1)
  .irp  r, 0,1,2,3,4,5,6,7,8,9,10,11
  ld    s\r, 8*\r(t0)
  .endr
  ld    ra, 96(t0)
  ld    sp, 104(t0)
  ret

// ---- trap handlers ----
  .balign 4
h_skip:                              // 5: continue behind the 4-byte instruction
  csrr  t6, mepc
  addi  t6, t6, 4
  csrw  mepc, t6
  addi  s9, s9, 1
  mret
  .balign 4
h_ra:                                // 3: a jump into nowhere, continue behind it
  csrw  mepc, ra
  addi  s9, s9, 1
  mret
  .balign 4
h_map:                               // 9 for a page fault: map the next page of UNMAP, try again. 3 for the ecall at the end
  csrr  t6, mcause
  addi  t6, t6, -9
  beqz  t6, 1f
  ld    t6, 0(s8)
  ori   t6, t6, 1
  sd    t6, 0(s8)
  addi  s8, s8, 8
  addi  s9, s9, 1
  mret
1:END
  .balign 4
h_soft:                              // 3
  csrci mip, 2
  addi  s9, s9, 1
  mret
  .balign 4
h_wake:                              // 4
  csrw  stimecmp, s8
  addi  s9, s9, 1
  nop
  mret
  .balign 4
h_timer:                             // 6, the last time 7
  addi  s9, s9, 1
  csrr  t6, time
  addi  t6, t6, 7
  csrw  stimecmp, t6
  blt   s9, s7, 1f
  csrw  mie, zero
1:mret
  .balign 4
h_syscall:                           // 5, in S-mode: h_skip for traps that are delegated
  csrr  t6, sepc
  addi  t6, t6, 4
  csrw  sepc, t6
  addi  s9, s9, 1
  sret

// ---- integer code ----
SEG straight                         // a block longer than QEMU's largest translation block, over a page boundary
  BEGIN
  .rept STRAIGHT
  addi  a0, a0, 1
  .endr
  END

SEG int_loop                         // 6 per round, 2 more in every second
  li    t0, N
  BEGIN
1:addi  a0, a0, 3
  xor   a1, a0, t0
  andi  a2, t0, 1
  beqz  a2, 2f
  slli  a3, a1, 3
  sub   a3, a3, a0
2:addi  t0, t0, -1
  bnez  t0, 1b
  END

SEG mem                              // 13
  li    t0, N
  la    a0, page
  BEGIN
1:ld    a1, 0(a0)
  lw    a1, 8(a0)
  lwu   a1, 12(a0)
  lh    a1, 16(a0)
  lhu   a1, 18(a0)
  lb    a1, 20(a0)
  lbu   a1, 21(a0)
  sd    a1, 24(a0)
  sw    a1, 32(a0)
  sh    a1, 36(a0)
  sb    a1, 38(a0)
  addi  t0, t0, -1
  bnez  t0, 1b
  END

SEG mem_misaligned                   // 13: inside a line, across a line, across a page
  li    t0, N
  la    a0, page
  li    a2, PAGE
  add   a2, a2, a0
  BEGIN
1:ld    a1, 1(a0)
  lw    a1, 2(a0)
  lh    a1, 1(a0)
  sd    a1, 11(a0)
  sw    a1, 21(a0)
  sh    a1, 27(a0)
  ld    a1, 60(a0)
  sd    a1, 61(a0)
  ld    a1, -4(a2)
  lh    a1, -1(a2)
  sd    a1, -3(a2)
  addi  t0, t0, -1
  bnez  t0, 1b
  END

SEG compressed                       // 12, with 4-byte instructions at 2-byte addresses
  li    a4, N
  la    a0, page
  BEGIN
  .option push
  .option arch, +c
1:c.li  a1, 5
  addi  a2, a1, 100
  c.mv  a3, a1
  c.add a3, a2
  c.slli a3, 2
  c.sd  a3, 0(a0)
  c.ld  a5, 0(a0)
  c.lw  a5, 0(a0)
  sub   a5, a5, a3
  c.nop
  c.addi a4, -1
  c.bnez a4, 1b
  .option pop
  END

SEG muldiv                           // 17, also division by zero and the overflow
  li    t0, N
  li    a0, -7
  li    a1, 3
  li    a2, 1
  slli  a2, a2, 63
  li    a4, -1
  BEGIN
  .option push
  .option arch, +m
1:mul   a3, a0, a1
  mulh  a3, a0, a1
  mulhu a3, a0, a1
  mulhsu a3, a0, a1
  mulw  a3, a0, a1
  div   a3, a0, a1
  divu  a3, a0, a1
  rem   a3, a0, a1
  remu  a3, a0, a1
  divw  a3, a0, a1
  remuw a3, a0, a1
  div   a3, a0, zero
  rem   a3, a0, zero
  div   a3, a2, a4
  rem   a3, a2, a4
  .option pop
  addi  t0, t0, -1
  bnez  t0, 1b
  END

SEG bits                             // 13: bit manipulation, conditional zero, hints, cache blocks, wait on reservation set
  li    t0, N
  la    a0, page
  BEGIN
  .option push
  .option arch, +zba, +zbb, +zbs, +zicond, +zihintpause, +zicbom, +zicbop, +zicboz, +zawrs
1:sh1add a1, t0, t0
  cpop  a2, a1
  rev8  a2, a1
  bext  a3, a2, t0
  czero.eqz a3, a1, a3
  pause
  prefetch.r 0(a0)
  cbo.zero (a0)
  cbo.clean (a0)
  cbo.inval (a0)
  wrs.sto
  .option pop
  addi  t0, t0, -1
  bnez  t0, 1b
  END

SEG fp                               // 16
  li    t0, N
  la    a0, page
  li    a1, 3
  BEGIN
  .option push
  .option arch, +d
1:fcvt.d.l fa0, a1
  fcvt.d.l fa1, t0
  fadd.d fa2, fa0, fa1
  fsub.d fa3, fa2, fa0
  fmul.d fa3, fa3, fa1
  fdiv.d fa4, fa0, fa1
  fsqrt.d fa4, fa4
  fmadd.d fa5, fa0, fa1, fa4
  fsd   fa5, 0(a0)
  fld   fa6, 0(a0)
  fcvt.s.d fa7, fa6
  fdiv.s fa7, fa7, fa7
  feq.d a2, fa5, fa6
  fmv.x.d a3, fa5
  .option pop
  addi  t0, t0, -1
  bnez  t0, 1b
  END

// ---- vector ----
.macro SHAPE sew, lmul
  vsetvli t1, zero, e\sew, \lmul, ta, ma
  vle\sew\().v v8, (a0)
  vadd.vv v16, v8, v8
  vse\sew\().v v16, (a0)
.endm

SEG vector_shapes                    // 4 per shape + 2
  li    t0, N
  la    a0, page
  BEGIN
  .option push
  .option arch, +v
1:
  SHAPE 8, mf8
  SHAPE 8, m1
  SHAPE 8, m8
  SHAPE 16, mf4
  SHAPE 16, m2
  SHAPE 32, mf2
  SHAPE 32, m4
  SHAPE 64, m1
  SHAPE 64, m8
  .option pop
  addi  t0, t0, -1
  bnez  t0, 1b
  END

SEG vector_mem                       // 23: masked, strided, indexed, segment, first fault, whole register; reduction, FP, gather
  li    t0, N
  la    a0, page
  li    a2, 12
  BEGIN
  .option push
  .option arch, +v
1:vsetvli t1, zero, e32, m2, ta, mu
  vid.v v4
  vsll.vi v4, v4, 3
  vmsgtu.vi v0, v4, 9
  vle32.v v8, (a0), v0.t
  vadd.vi v8, v8, 1, v0.t
  vse32.v v8, (a0), v0.t
  vlse32.v v10, (a0), a2
  vsse32.v v10, (a0), a2, v0.t
  vluxei32.v v12, (a0), v4
  vsoxei32.v v12, (a0), v4, v0.t
  vlseg2e32.v v14, (a0)
  vsseg2e32.v v14, (a0), v0.t
  vle32ff.v v16, (a0)
  vl2re32.v v18, (a0)
  vs2r.v v18, (a0)
  vredsum.vs v20, v8, v10
  vfmacc.vv v22, v8, v10, v0.t
  vrgather.vv v24, v8, v4
  vsetvli t1, zero, e8, m1, ta, ma
  .option pop
  addi  t0, t0, -1
  nop
  bnez  t0, 1b
  END

SEG vector_memcpy                    // strips of VLEN bytes: 7 each, the last one is short
  li    t0, COPY
  la    a0, page
  la    a1, page2
  BEGIN
  .option push
  .option arch, +v
1:vsetvli t1, t0, e8, m8, ta, ma
  vle8.v v8, (a0)
  add   a0, a0, t1
  vse8.v v8, (a1)
  add   a1, a1, t1
  sub   t0, t0, t1
  bnez  t0, 1b
  .option pop
  END

SEG vector_restart                   // 1 + 5 per page and the handler, + 3; the store goes on at vstart after the fault
  UNMAP
  LOWER 1, 2f, h_map
  li    t0, FAULTS
  li    a2, PAGE
  li    a0, VA_S - 20                // 64 bytes, element 5 is on the next page
  add   a0, a0, a2
  .option push
  .option arch, +v
  vsetivli t1, 16, e32, m4, ta, ma
  BEGIN
  mret
  .balign 4
2:vse32.v v8, (a0)
  vle32.v v8, (a0)
  add   a0, a0, a2
  addi  t0, t0, -1
  bnez  t0, 2b
  .option pop
  ecall

// ---- atomics ----
SEG amo                              // 13
  li    t0, N
  la    a0, page
  BEGIN
  .option push
  .option arch, +a
1:amoadd.w a1, t0, (a0)
  amoadd.d.aqrl a1, t0, (a0)
  amoswap.w a1, t0, (a0)
  amoswap.d a1, t0, (a0)
  amoand.d a1, t0, (a0)
  amoor.d a1, t0, (a0)
  amoxor.w a1, t0, (a0)
  amomax.d a1, t0, (a0)
  amominu.w a1, t0, (a0)
  fence rw, rw
  fence.tso
  .option pop
  addi  t0, t0, -1
  bnez  t0, 1b
  END

SEG lrsc                             // 7; the pair is never interrupted here
  li    t0, N
  la    a0, page
  BEGIN
  .option push
  .option arch, +a
1:lr.d  a1, (a0)
  addi  a1, a1, 1
  sc.d  a2, a1, (a0)
  add   s9, s9, a2
  .option pop
  addi  t0, t0, -1
  nop
  bnez  t0, 1b
  END

SEG lrsc_retry                       // 7, and 5 for each SC that failed
  lui   t0, %hi(RETRIES)             // not li: 2 instructions for every size
  addi  t0, t0, %lo(RETRIES)
  la    a0, page
  BEGIN
  .option push
  .option arch, +a
1:lr.d  a1, (a0)
  addi  a1, a1, 1
  sc.d  a2, a1, (a0)
  add   s9, s9, a2
  bnez  a2, 1b
  .option pop
  addi  t0, t0, -1
  bnez  t0, 1b
  END

// ---- CSRs, devices, code that changes ----
SEG csr                              // 14
  li    t0, N
  BEGIN
1:csrr  a0, mscratch
  csrw  mscratch, t0
  csrrs a1, mscratch, a0
  csrrc a1, mscratch, a0
  csrrwi a1, fcsr, 5
  csrr  a1, cycle
  csrr  a1, time
  csrr  a1, instret
  csrr  a1, misa
  fence.i
  sfence.vma
  csrsi mstatus, 2
  addi  t0, t0, -1
  bnez  t0, 1b
  END

SEG mmio                             // 6: a load from a device ends QEMU's block in the middle
  li    t0, N
  li    a0, UART
  BEGIN
1:lbu   a1, 5(a0)
  add   a2, a2, a1
  lbu   a1, 5(a0)
  lbu   a1, 5(a0)
  addi  t0, t0, -1
  bnez  t0, 1b
  END

SEG store_to_code                    // 8: data in the page, and the instruction that runs next
  li    t0, N
  la    a0, 2f
  la    a1, 3f
  lw    a2, 0(a0)
  BEGIN
1:sw    a2, 0(a1)
  addi  a3, a3, 1
  sw    a2, 0(a0)
  fence.i
2:addi  a4, a4, 1
  xor   a2, a2, 0
  addi  t0, t0, -1
  bnez  t0, 1b
  END
3:.word 0

// ---- calls ----
SEG calls                            // 4 + the function: 3, which calls one of 1
  li    t0, N
  BEGIN
1:jal   s0, 2f
  jal   ra, leaf0
  addi  t0, t0, -1
  bnez  t0, 1b
  END
  .balign 4
2:mv    s1, s0
  jal   ra, leaf1
  jr    s1

leaf3:nop
leaf2:nop
leaf1:nop
leaf0:ret

SEG recursion                        // 8 per level, 2 at the bottom, 1 for the first call
  li    a0, DEPTH
  BEGIN
  jal   ra, 1f
  END
  .balign 4
1:beqz  a0, 2f
  addi  sp, sp, -16
  sd    ra, 0(sp)
  addi  a0, a0, -1
  jal   ra, 1b
  ld    ra, 0(sp)
  addi  sp, sp, 16
2:ret

SEG indirect                         // 8 + 1 to 4 in turn
  li    t0, N
  la    a0, targets
  BEGIN
1:andi  t1, t0, 3
  slli  t1, t1, 3
  add   t1, t1, a0
  ld    t2, 0(t1)
  jalr  ra, t2
  addi  t0, t0, -1
  nop
  bnez  t0, 1b
  END
  .balign 8
targets:.dword leaf0, leaf1, leaf2, leaf3

// ---- S-mode, U-mode and a guest, with Sv39 ----
.macro WALK base                     // 2 + 3 * (4 + 6 * (TOUCH - 1)): one page after the other; the second ld goes across
  li    a2, PAGE
  li    t1, 3
1:li    a0, \base
  li    t0, TOUCH - 1
2:ld    a1, 0(a0)
  add   a0, a0, a2
  ld    a1, -4(a0)
  sd    a1, 8(a0)
  addi  t0, t0, -1
  bnez  t0, 2b
  addi  t1, t1, -1
  bnez  t1, 1b
.endm

SEG smode                            // the mret, WALK twice, 1 between them
  LOWER 1, 5f, 9f
  BEGIN
  mret
  .balign 4
5:WALK VA_S
  sfence.vma
  WALK VA_S
  ecall
  .balign 4
9:END

SEG umode
  LOWER 0, 5f, 9f
  BEGIN
  mret
  .balign 4
5:WALK VA_U
  csrr  a1, instret
  WALK VA_U
  ecall
  .balign 4
9:END

SEG guest                            // VS-mode
  li    t0, 1
  slli  t0, t0, 39
  csrs  mstatus, t0                  // MPV
  LOWER 1, 5f, 9f
  csrw  satp, zero
  ld    t0, satp_sv39
  csrw  0x280, t0                    // vsatp
  BEGIN
  mret
  .balign 4
5:WALK VA_S
  sfence.vma
  WALK VA_S
  ecall
  .balign 4
9:END

SEG syscall                          // U-mode calls S-mode: 3 + the handler
  li    t0, 1 << 8
  csrw  medeleg, t0
  la    t0, h_syscall
  csrw  stvec, t0
  LOWER 0, 5f, 9f
  li    t0, N
  BEGIN
  mret
  .balign 4
5:ecall
  addi  a0, a0, 1
  addi  t0, t0, -1
  bnez  t0, 5b
  lw    a0, 0(zero)                  // page fault, not delegated
  .balign 4
9:END

// ---- traps ----
.macro TRAPS name, text:vararg       // 2 per round + the handler
SEG \name
  li    t0, N
  li    a0, NOWHERE
  la    a1, page + 1
  HANDLER h_skip
  .option push
  .option arch, +a, +v
  li    t1, -1                       // a reserved vtype, for trap_vill
  vsetvl t1, zero, t1
  BEGIN
1:\text
  addi  t0, t0, -1
  bnez  t0, 1b
  END
  .option pop
.endm

  TRAPS trap_ecall, ecall
  TRAPS trap_ebreak, ebreak
  TRAPS trap_illegal, .word 0xffffffff
  TRAPS trap_csr_missing, csrr a2, 0x8ff
  TRAPS trap_csr_readonly, csrw cycle, zero
  TRAPS trap_load, ld a2, 0(a0)
  TRAPS trap_store, sd a2, 0(a0)
  TRAPS trap_amo, amoadd.d a2, a2, (a0)
  TRAPS trap_lr_misaligned, lr.d a2, (a1)
  TRAPS trap_vill, vadd.vv v0, v0, v0

SEG trap_fetch                       // 3 + the handler: the jump retires, what it goes to does not
  li    t0, N
  li    a0, NOWHERE
  HANDLER h_ra
  BEGIN
1:jalr  ra, a0
  addi  t0, t0, -1
  bnez  t0, 1b
  END

.macro SOFTWARE_CHECKS bit           // on in S-mode, trap to S-mode. The bit of menvcfg stays 0 on a hart without the extension
  li    t0, 1 << 18
  csrw  medeleg, t0
  la    t0, h_syscall
  csrw  stvec, t0
  li    t0, \bit
  csrs  menvcfg, t0
.endm

SEG shadow_stack                     // 1 + (6 + BEHIND) per round. With Zicfiss 4 more: sspopchk does not retire, + the handler
  SOFTWARE_CHECKS 8                  // without SSE there is no ssp, and sspush and sspopchk do nothing
  csrr  t1, menvcfg
  and   t1, t1, t0
  beqz  t1, 1f
  la    t0, page + PAGE              // sspopchk does not pop when it traps, so this goes down by 8 * N
  li    t1, SS_OFFSET
  add   t0, t0, t1
  csrw  0x011, t0                    // ssp
1:LOWER 1, 2f, 9f
  li    t0, N
  BEGIN
  mret
  .balign 64                         // the whole round in one page, so in one block of QEMU
2:li    ra, 1
  .option push
  .option arch, +zicfiss
  sspush ra
  li    ra, 2
  sspopchk ra
  .option pop
  .rept BEHIND
  nop
  .endr
  addi  t0, t0, -1
  bnez  t0, 2b
  ecall
  .balign 4
9:END

SEG landing_pad                      // 1 + (4 + BEHIND) per round. With Zicfilp 4 more, as above
  SOFTWARE_CHECKS 4
  LOWER 1, 2f, 9f
  li    t0, N
  li    t2, 5 << 12
  la    a0, 3f
  BEGIN
  mret
  .balign 64
2:jr    a0
3:auipc zero, 6                      // lpad 6, but t2 has 5
  auipc zero, 0                      // lpad 0 fits everything: after the trap a landing pad is still expected
  .rept BEHIND - 1
  nop
  .endr
  addi  t0, t0, -1
  bnez  t0, 2b
  ecall
  .balign 4
9:END

SEG page_fault                       // 1 + 5 per page and the handler, + 3
  UNMAP
  LOWER 1, 2f, h_map
  li    t0, FAULTS
  li    a2, PAGE
  li    a0, VA_S
  add   a0, a0, a2
  BEGIN
  mret
  .balign 4
2:sd    t0, -4(a0)                   // half of it is on the page before
  ld    a1, 0(a0)
  add   a0, a0, a2
  addi  t0, t0, -1
  bnez  t0, 2b
  ecall

.macro CODE_PAGES at, low, high      // puts a halfword at offset \at and one at 0 of each physical page behind VA_S
  li    t2, PAGE
  la    t1, page
  .rept 16
  li    t0, \high
  sh    t0, 0(t1)
  add   t1, t1, t2
  li    t0, \low
  sh    t0, \at - PAGE(t1)
  .endr
  fence.i
.endm

.macro FETCH
  li    a2, PAGE
  li    t0, FAULTS
  BEGIN
  mret
  .balign 4
2:jalr  ra, a0
  add   a0, a0, a2
  addi  t0, t0, -1
  bnez  t0, 2b
  ecall
.endm

SEG page_fault_fetch                 // 1 + 5 per page and the handler, + 3: calls c.jr ra at the start of an unmapped page
  CODE_PAGES PAGE - 2, 1, 0x8082
  UNMAP
  LOWER 1, 2f, h_map
  li    a0, VA_S + PAGE
  FETCH

SEG page_fault_straddle              // the same + 1: c.nop at the end of a mapped page, then jalr, half of it on the next one
  CODE_PAGES PAGE - 2, 0x8067, 0
  CODE_PAGES PAGE - 4, 1, 0
  UNMAP
  LOWER 1, 2f, h_map
  li    a0, VA_S + PAGE - 4
  FETCH

// ---- interrupts ----
SEG irq_software                     // 3 + the handler
  li    t0, N
  csrwi mie, 2
  csrsi mstatus, 8
  HANDLER h_soft
  BEGIN
1:csrsi mip, 2                       // has to be taken before the next instruction
  addi  t0, t0, -1
  bnez  t0, 1b
  END

SEG irq_timer                        // 2; the interrupts come anywhere, but their number is fixed
  li    t0, SPIN
  li    s7, TICKS
  csrw  stimecmp, zero
  li    t1, 32
  csrw  mie, t1
  HANDLER h_timer
  BEGIN
  csrsi mstatus, 8
1:addi  t0, t0, -1
  bnez  t0, 1b
  END

SEG wfi_pending                      // 3: does not wait
  li    t0, N
  csrwi mie, 2
  csrsi mip, 2
  BEGIN
1:wfi
  addi  t0, t0, -1
  bnez  t0, 1b
  END

SEG wfi_sleep                        // 10: the timer wakes it up after 100 us, there is no trap
  li    t0, N
  li    t1, 32
  csrw  mie, t1
  BEGIN
1:csrr  a0, time
  addi  a0, a0, 1000
  csrw  stimecmp, a0
  wfi
  csrr  a1, mip
  srli  a1, a1, 5
  andi  a1, a1, 1
  add   s9, s9, a1
  addi  t0, t0, -1
  bnez  t0, 1b
  END

SEG wfi_trap                         // 6 + the handler: the same with a trap, which must not come before the wfi
  li    t0, N
  li    t1, 32
  csrw  mie, t1
  li    s8, -1
  csrsi mstatus, 8
  HANDLER h_wake
  BEGIN
1:csrr  a0, time
  addi  a0, a0, 1000
  csrw  stimecmp, a0
  wfi
  addi  t0, t0, -1
  bnez  t0, 1b
  END

// ---- long ----
SEG collatz                          // 5 per even number, 6 per odd one, 4 per start
  lui   s2, %hi(LONG)                // not li: 2 instructions for every size
  addi  s2, s2, %lo(LONG)
  BEGIN
1:mv    a0, s2
2:andi  a1, a0, 1
  beqz  a1, 3f
  slli  a2, a0, 1
  add   a0, a0, a2
  addi  a0, a0, 1
  j     2b
3:srli  a0, a0, 1
  addi  a2, a0, -1
  bnez  a2, 2b
  addi  s2, s2, -1
  addi  a3, s2, -1
  bnez  a3, 1b
  END

SEG compiled                         // what GCC makes of main.c, workload(): no known answer
  BEGIN
  call  workload
  END

// ---- behind the total: writes to the counter, and mcycle ----
SEG minstret_write, 2                // the 3 instructions between a write and the next read, summed up
  li    t0, N
  li    s11, 1
  li    s10, 0
1:csrw  minstret, zero
  nop
  nop
  nop
  csrr  t1, minstret
  add   s11, s11, t1
  addi  t0, t0, -1
  bnez  t0, 1b
  j     seg_end

SEG mcycle_trap, 2                   // 2 + 3 times the handler, in mcycle, which should go up by one per instruction
  li    t0, N
  HANDLER h_skip
  BEGIN mcycle
1:ecall
  ebreak
  .word 0xffffffff
  addi  t0, t0, -1
  bnez  t0, 1b
  END mcycle

SEG mcycle_load, 2                   // 2 + the handler
  li    t0, N
  li    a0, NOWHERE
  HANDLER h_skip
  BEGIN mcycle
1:ld    a2, 0(a0)
  addi  t0, t0, -1
  bnez  t0, 1b
  END mcycle

SEG minstret_inhibit, 2              // 3: the instruction that stops the counter still counts, the one that starts it does not
  li    t0, N
  BEGIN
1:csrsi mcountinhibit, 4
  nop
  nop
  csrci mcountinhibit, 4
  addi  t0, t0, -1
  bnez  t0, 1b
  END

SEG minstret_stop, 2                 // 4: written while it runs, read when it stands: 3 and the one that stops it, summed up
  li    t0, N
  li    s11, 1
  li    s10, 0
1:csrw  minstret, zero
  nop
  nop
  nop
  csrsi mcountinhibit, 4
  csrr  t1, minstret
  csrci mcountinhibit, 4
  add   s11, s11, t1
  addi  t0, t0, -1
  bnez  t0, 1b
  j     seg_end

SEG minstret_start, 2                // 3: written while it stands, read when it runs, summed up
  li    t0, N
  li    s11, 1
  li    s10, 0
1:csrsi mcountinhibit, 4
  csrw  minstret, zero
  nop
  csrci mcountinhibit, 4
  nop
  nop
  nop
  csrr  t1, minstret
  add   s11, s11, t1
  addi  t0, t0, -1
  bnez  t0, 1b
  j     seg_end

  .section .text.init, "ax"
  .globl _start
_start:
  csrr  s0, minstret
  la    sp, stack_top
  mv    a0, s0
  call  main

  .section .tohost, "aw"
  .balign 64
  .globl tohost
tohost: .dword 0
  .balign 64
  .globl fromhost
fromhost: .dword 0

  .bss
  .balign 16
ctx:    .space 128
  .space 16384
stack_top:
