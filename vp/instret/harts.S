// Every hart runs a loop of its own length at the same time and counts its instructions in two ways; hart 0 prints them all.
// Around each loop mcycle, which under -icount counts the instructions of all harts, shows that others ran in between.
// wfi has an interrupt pending, so it goes on at once, but QEMU runs the other harts first.
#define UART 0x10000000
  .option norvc
  .globl _start
_start:
  csrr  s0, mhartid
  la    s1, result
  slli  t0, s0, 5
  add   s1, s1, t0
  li    s2, HARTS
  sub   s2, s2, s0
  li    t0, ROUNDS
  mul   s2, s2, t0             // rounds of this hart: (HARTS - hart) * ROUNDS
  csrwi mie, 2
  csrsi mip, 2                 // SSIP; mstatus.MIE stays 0

  .macro WAY n, csr            // 3 instructions per round + li + the first csrr
  csrr  a2, mcycle
  csrr  a0, \csr
  mv    t0, s2
1:wfi
  addi  t0, t0, -1             // harts.c counts this one
  bnez  t0, 1b
  csrr  a1, \csr
  csrr  a3, mcycle
  sub   a1, a1, a0
  sd    a1, 8*\n(s1)
  sub   a3, a3, a2
  sd    a3, 8*\n+16(s1)
  .endm
  WAY   0, minstret            // target/riscv/tcg/csr.c in QEMU
  li    t1, 1 << 60 | 2        // UINH, do not count U-mode, which there is none of; the instructions event of QEMU
  csrw  mhpmevent3, t1
  WAY   1, mhpmcounter3        // target/riscv/tcg/pmu.c, and what perf in Linux uses

  la    t0, done
  li    t1, 1
  amoadd.d.aqrl zero, t1, (t0)
  beqz  s0, 2f
  csrwi mie, 0
1:wfi
  j     1b
2:li    t2, HARTS
1:ld    t1, (t0)
  bne   t1, t2, 1b

  li    s4, UART
  la    s1, result
  li    s5, 4 * HARTS
1:ld    a0, (s1)
  li    s6, 60
2:srl   a1, a0, s6
  andi  a1, a1, 15
  la    a2, digits
  add   a2, a2, a1
  lbu   a2, (a2)
  sb    a2, (s4)
  addi  s6, s6, -4
  bgez  s6, 2b
  li    a2, '\n'
  sb    a2, (s4)
  addi  s1, s1, 8
  addi  s5, s5, -1
  bnez  s5, 1b
  li    t0, 0x100000
  li    t1, 0x5555
  sw    t1, (t0)
1:j     1b

digits: .ascii "0123456789abcdef"
  .bss
  .balign 64
result: .space 32 * HARTS
done:   .space 8
