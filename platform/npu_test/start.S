// Entry of every hart: a stack of 16 KiB each, then main(hart).
  .section .text.init, "ax"
  .globl _start
_start:
  csrr  a0, mhartid
  la    sp, stacks
  slli  t0, a0, 14
  add   sp, sp, t0
  li    t0, 16384
  add   sp, sp, t0
  call  main
1:wfi
  j     1b

  .bss
  .balign 16
stacks: .space 16384 * 8
