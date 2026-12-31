// Entry, M-mode trap handler, and the way into and out of the lower modes. See probe.h for how probes use this.
// Only rv64i + Zicsr: everything else may be missing on the hart under test.

  .section .text.init, "ax"
  .globl _start
_start:
  la    sp, stack_top
  la    t0, hstack_top
  csrw  mscratch, t0
  la    t0, m_trap
  csrw  mtvec, t0
  call  main
1:j     1b

  .text
// Every trap to M-mode is recorded in `last`. Then: inside TRY continue behind it; inside run_at go back to its caller;
// otherwise the probe has failed.
  .balign 4
m_trap:
  csrrw sp, mscratch, sp
  sd    t0, -8(sp)
  sd    t1, -16(sp)
  la    t0, last
  csrr  t1, mcause
  sd    t1, 0(t0)
  csrr  t1, mepc
  sd    t1, 8(t0)
  csrr  t1, mtval
  sd    t1, 16(t0)
  csrr  t1, mstatus
  sd    t1, 24(t0)
  sd    a0, 32(t0)
  ld    t1, resume
  beqz  t1, 1f
  csrw  mepc, t1
  la    t0, resume
  sd    zero, 0(t0)
  ld    t1, -16(sp)
  ld    t0, -8(sp)
  csrrw sp, mscratch, sp
  mret
1:
  la    t0, hstack_top
  csrw  mscratch, t0
  la    t0, ctx
  ld    sp, 0(t0)
  beqz  sp, fatal
  sd    zero, 0(t0)
  ld    ra, 8(t0)
  ld    s0, 16(t0)
  ld    s1, 24(t0)
  ld    s2, 32(t0)
  ld    s3, 40(t0)
  ld    s4, 48(t0)
  ld    s5, 56(t0)
  ld    s6, 64(t0)
  ld    s7, 72(t0)
  ld    s8, 80(t0)
  ld    s9, 88(t0)
  ld    s10, 96(t0)
  ld    s11, 104(t0)
  ld    gp, 112(t0)
  ld    tp, 120(t0)
  ret

fatal:                       // on the handler's stack, main() still needs its own
  la    sp, hstack_top
  call  unexpected_trap

// void run_at(ulong pc, ulong arg, ulong sp, ulong ra): mret to pc; returns when the next trap comes to M-mode.
// mstatus.MPP and MPV are set by the caller.
  .globl run_at
run_at:
  la    t0, ctx
  sd    ra, 8(t0)
  sd    s0, 16(t0)
  sd    s1, 24(t0)
  sd    s2, 32(t0)
  sd    s3, 40(t0)
  sd    s4, 48(t0)
  sd    s5, 56(t0)
  sd    s6, 64(t0)
  sd    s7, 72(t0)
  sd    s8, 80(t0)
  sd    s9, 88(t0)
  sd    s10, 96(t0)
  sd    s11, 104(t0)
  sd    gp, 112(t0)
  sd    tp, 120(t0)
  sd    sp, 0(t0)
  csrw  mepc, a0
  mv    a0, a1
  mv    sp, a2
  mv    ra, a3
  mret

// A function started by run() returns to here.
  .balign 4
  .globl run_exit
run_exit:
  ecall

// For stvec (also vstvec, written as stvec in VS-mode): records the trap in `strap` and leaves through run_exit's twin.
  .balign 4
  .globl s_trap
s_trap:
  la    t0, strap
  csrr  t1, scause
  sd    t1, 0(t0)
  csrr  t1, sepc
  sd    t1, 8(t0)
  csrr  t1, stval
  sd    t1, 16(t0)
  csrr  t1, sstatus
  sd    t1, 24(t0)
  sd    a0, 32(t0)
  .globl s_trap_exit
s_trap_exit:
  ecall

  .section .tohost, "aw"
  .balign 64
  .globl tohost
tohost: .dword 0
  .balign 64
  .globl fromhost
fromhost: .dword 0

  .bss
  .balign 16
  .globl last, strap, resume
last:   .space 40
strap:  .space 40
resume: .space 8
ctx:    .space 128
  .balign 16
  .space 1024
hstack_top:
  .space 16384
stack_top:
  .space 8192
  .globl low_stack_top
low_stack_top:
