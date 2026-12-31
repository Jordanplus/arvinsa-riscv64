# What the program of `make instret` does not do, but the rules of lockstep.cc are about. check.py finds the lines by the labels.
  .option arch, +v, +zicbom, +sstc, +h

  .macro PAGED insn:vararg           # as S-mode sees memory: 0x40000000 is there, 0x40001000 is not
  li t0, 0x1000
  csrc mstatus, t0
  li t0, 0x20800                     # MPRV, MPP = S
  csrs mstatus, t0
  TRAPS \insn
  li t0, 0x20000
  csrc mstatus, t0
  .endm
  .macro TRAPS insn:vararg
  la s11, 77f
  \insn
77:
  .endm
  .macro FS state
  li t0, 0x6000
  csrc mstatus, t0
  li t0, \state << 13
  csrs mstatus, t0
  .endm

  .section .text.init
  .globl _start
_start:
  li t0, -1                          # not a CSR instruction: the first instruction counts in minstret too
  csrw pmpaddr0, t0
  li t0, 0x1f
  csrw pmpcfg0, t0
  la t0, handler
  csrw mtvec, t0
  li t0, 0x2200
  csrs mstatus, t0
  la s0, data

# FS
  FS 1
  li t0, 0x6000
fs_on: csrs mstatus, t0
  li t1, 1
  fcvt.d.l f0, t1
  li t1, 3
  fcvt.d.l f1, t1
  fdiv.d f2, f0, f1
  csrw fflags, zero
  FS 1
flags: fdiv.d f2, f0, f1             # the same value, but inexact is new
  FS 1
  la t0, 1f                          # changes nothing, and a fetch fault follows
  lw t1, 0(t0)
  li t0, 0x87fffffc
  sw t1, 0(t0)
  fence.i
  la s11, 2f
  jr t0
  .balign 4
1: fcvt.l.d t2, f2
2:

# Counters and interrupts
  csrr t1, cycle
  csrw mcycle, zero
  csrr t1, cycle
  csrw stimecmp, zero
  li t0, 0x20
  csrw mie, t0
  la s11, 1f
  csrsi mstatus, 8
no_stce: nop                         # stimecmp does nothing before menvcfg.STCE is on
  csrci mstatus, 8
1:
  li t0, -1
  csrw stimecmp, t0
  li t1, 1 << 63
  csrs menvcfg, t1
  li t0, 0x220                       # timer and external
  csrw mie, t0
  la s11, 1f
  csrsi mstatus, 8
never: nop
  csrr t0, time
  addi t0, t0, 3
soon: csrw stimecmp, t0
0: j 0b
1:
now: csrr t1, time
  li t0, 0x200
  csrs mip, t0
seip: csrr t1, mip
  csrc mip, t0
  li t0, 0x222
  csrw mideleg, t0
  csrsi mip, 2
sip: csrr t1, sip
  csrci mip, 2
  csrw medeleg, zero
medeleg: csrr t1, medeleg

# Atomics and vectors
  li a2, 7
  lr.d a1, (s0)
sc: sc.d a2, a1, (s0)
  li a2, 5
  vsetivli t1, 4, e32, m1, ta, ma
  li x16, 4
strided: vlse32.v v8, (s0), x16      # rs2 = 16, as in a fault-only-first load
  fld f3, 16(s0)                     # imm = 16, the same
  li a0, 0x90000004                  # nothing is here
amo: TRAPS amoadd.w a1, a1, (a0)
  addi a0, a0, -1
lw: TRAPS lw t1, 0(a0)                 # t1: not compressed

# Devices
  li a0, 0x2000000
  TRAPS cbo.clean 0(a0)
  li a0, 0x10000000
  li a1, 0x5a
uart: sb a1, 7(a0)
  TRAPS lbu a1, 8(a0)                # behind the UART

# Accesses over the end of a page, and what is in mtinst
  la t0, root
  la t1, mid
  la t2, leaf
  la t3, page
  srli a1, t1, 12
  slli a1, a1, 10
  ori a1, a1, 1
  sd a1, 8(t0)
  srli a1, t2, 12
  slli a1, a1, 10
  ori a1, a1, 1
  sd a1, 0(t1)
  srli a1, t3, 12
  slli a1, a1, 10
  ori a1, a1, 0xcf
  sd a1, 0(t2)
  srli a1, t0, 12
  li t1, 8 << 60
  or a1, a1, t1
  csrw satp, a1
  sfence.vma
  li a1, 0x1122334455667788
  li s1, 0x40000ff6
  mv a0, s1
  mv s2, sp
  mv sp, s1
  PAGED sd: sd a1, 8(s1)
  li t0, 0xffe
  add t0, t0, t3
  sh zero, 0(t0)
  PAGED ld a1, 8(s1)
  PAGED fsd f2, 8(s1)
  PAGED fld f2, 8(s1)
  PAGED c.lw a1, 8(a0)
  PAGED c.ld a1, 8(a0)
  PAGED c.fld f8, 8(a0)
  PAGED c.sw a1, 8(a0)
  PAGED c.fsd f8, 8(a0)
  PAGED c.lwsp a1, 8(sp)
  PAGED c.ldsp a1, 8(sp)
  PAGED c.fldsp f8, 8(sp)
  PAGED c.swsp a1, 8(sp)
  PAGED c.sdsp a1, 8(sp)
  PAGED c.fsdsp f8, 8(sp)
  PAGED c_sd: c.sd a1, 8(a0)
  li t0, 0xffe
  add t0, t0, t3
back: lhu t1, 0(t0)                  # the first part, which QEMU has not stored
  vsetivli t1, 2, e64, m1, ta, ma
  addi a0, s1, 0
  PAGED vse64.v v8, (a0)             # the first element is stored, the second is over the end
  vsetivli t1, 8, e8, m1, ta, mu
  vmv.v.i v0, -1
  li a0, 0x40001000
  PAGED masked: vle8.v v8, (a0), v0.t
  mv sp, s2

  li t0, 0x100000
  li t1, 0x5555
  sw t1, 0(t0)
1: j 1b

  .balign 4
handler:
  csrw mie, zero
  csrw vstart, zero
  jr s11

  .balign 64
data: .dword 1, 2, 3, 4
  .section .tohost, "aw"
  .globl tohost
tohost: .dword 0
  .bss
  .balign 4096
root: .space 4096
mid: .space 4096
leaf: .space 4096
page: .space 8192
