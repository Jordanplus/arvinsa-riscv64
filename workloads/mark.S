# markN does nothing but tell the counting plugin that phase N begins (vp/count/count.c); N comes from the command line of the compiler
.globl _start
_start:
  slti zero, zero, N
  li a7, 93  # exit
  li a0, 0
  ecall
