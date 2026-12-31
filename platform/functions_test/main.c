// Known answers for the functions that count.c tells apart: the first program of Linux calls one function for every group, each with another
// number of instructions, and one that is in no group. check_traffic.py wants 3 times 2 * TURNS(n) + 1 in group n.
#define TURNS(n) (1000 * (n) + 7)
#define F(n) __attribute__((naked, noinline)) static void part##n(__attribute__((unused)) long turns) { __asm__("1: addi a0, a0, -1\n bnez a0, 1b\n ret"); }
F(1) F(2) F(3) F(4) F(5) F(6) F(7) F(8) F(9) F(10) F(11) F(12) F(13)
#define CALL(n) part##n(TURNS(n))

__attribute__((noreturn)) void _start(void) {
  for (int i = 0; i < 3; i++) CALL(1), CALL(2), CALL(3), CALL(4), CALL(5), CALL(6), CALL(7), CALL(8), CALL(9), CALL(10), CALL(11), CALL(12), CALL(13);
  register long a0 __asm__("a0") = 0xfee1dead, a1 __asm__("a1") = 672274793, a2 __asm__("a2") = 0x4321FEDC, a7 __asm__("a7") = 142;
  __asm__ volatile("ecall" ::"r"(a0), "r"(a1), "r"(a2), "r"(a7));     // reboot: power off
  for (;;) {}
}
