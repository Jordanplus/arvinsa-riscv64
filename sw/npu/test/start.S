  .globl _start
_start:
  la    gp, __global_pointer$
  mv    a0, sp
  andi  sp, sp, -16
  call  main
