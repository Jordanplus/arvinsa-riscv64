// The work whose instructions are known. work(rounds, calls, pages, area, name) as a macro would hide the count, so:
//   prctl(PR_SET_NAME, name); 3 * rounds + 4 * calls + 4 * pages + 1 instructions; prctl(PR_SET_NAME, "-")
// All instructions between the two ecall run in user mode under that name: FIXED + 3 * rounds + 4 * calls + 4 * pages.
// An ecall traps and does not retire; the store to a fresh page faults and runs again, but retires once.
  .option norvc
  .globl work
  .type work, @function    // without a size, for the item inside
work:                       // a0 rounds, a1 calls, a2 pages (each at least 1), a3 area, a4 name
  mv    t0, a0
  mv    t1, a1
  mv    t2, a2
  mv    t3, a3
  li    a0, 15
  mv    a1, a4
  li    a7, 167
  ecall
1:addi  t0, t0, -1          // from here
  nop
  bnez  t0, 1b
2:li    a7, 173             // getppid
  ecall
  nop
  addi  t1, t1, -1
  bnez  t1, 2b
  li    t4, 4096
3:sd    t2, (t3)
  add   t3, t3, t4
  addi  t2, t2, -1
  bnez  t2, 3b
  li    a0, 15
  la    a1, none
  li    a7, 167             // to here: li, li, la (2), li
  ecall
  ret

// thread(top of its stack, k): a thread of this process that runs spinner(k), which does not return
  .globl thread
  .type thread, @function
thread:
  mv    a5, a1
  mv    a1, a0
  li    a0, 0x50f00         // CLONE_VM, FS, FILES, SIGHAND, THREAD, SYSVSEM
  li    a2, 0
  li    a3, 0
  li    a4, 0
  li    a7, 220
  ecall
  bnez  a0, 1f
  mv    a0, a5
  call  spinner
1:ret

// phaseN(rounds, calls, pages, area): alone in phase N, 2 * rounds + 3 * calls + 4 * pages + 4 instructions in user mode, with
// calls times getppid and a store to each of the pages (0 or more). Returns
// what the counter instret of the hart says, and adds the two instructions that it cannot see: the first rdinstret and the last slti.
  .macro PHASE n, next
  .globl phase\n
phase\n:
  mv    t1, a1
  li    t5, 4096
  slti  zero, zero, \n
  rdinstret t3              // the first of the phase
1:addi  a0, a0, -1
  bnez  a0, 1b
2:li    a7, 173
  ecall
  addi  t1, t1, -1
  bnez  t1, 2b
  beqz  a2, 4f
3:sd    a7, (a3)
  add   a3, a3, t5
  addi  a2, a2, -1
  bnez  a2, 3b
4:rdinstret t4
  slti  zero, zero, \next   // the last of the phase
  sub   a0, t4, t3
  addi  a0, a0, 2
  ret
  .endm
  PHASE 1, 2
  PHASE 3, 4
  PHASE 5, 6
  PHASE 7, 8
  PHASE 9, 10
  PHASE 11, 12
  PHASE 13, 14
  PHASE 15, 16

// mix(rounds, area, fresh): rounds times the same instructions of many classes; MIX in check.py says how many. area has 4 KiB, and
// at fresh every round finds a page that nobody touched: a store of 16 bytes begins 8 bytes before its end, where it faults twice.
  .globl mix
  .balign 4096
  .space 4000               // so it is on two pages, for the item inside
  .type mix, @function
mix:
  .option push
  .option arch, +f, +d, +v, +zicbop, +zicboz, +zba, +zbb, +zihintpause
  .option norelax
  mv    t0, a0
  mv    t1, a1
  mv    t2, a2
  mv    t6, ra
  li    a0, 15              // as in work(): the name comes and goes with these two calls
  la    a1, mixing
  li    a7, 167
  ecall
1:
  mul   a3, t0, t0          // muldiv 2
  divu  a3, a3, t0
  ld    a4, (t1)            // load 1
  lbu   a4, 3(t1)           // load 2
  sd    a4, 8(t1)           // store 1
  sb    a4, 16(t1)          // store 2
  fld   fa0, 24(t1)         // fload
  fadd.d fa0, fa0, fa0      // fp
  fsd   fa0, 32(t1)         // fstore
2:lr.d  a4, (t1)            // lr; nobody else writes there
  sc.d  a5, a4, (t1)        // sc
  bnez  a5, 2b              // branch 1
  amoadd.d a5, zero, (t1)   // amo 1
  amoswap.w a5, zero, (t1)  // amo 2
  csrr  a5, fflags          // csr
  fence rw, rw              // fence 1
  pause                     // fence 2
  addi  a3, t1, 2047        // alu 1
  addi  a3, a3, 1           // alu 2
  cbo.zero (a3)             // cbo
  jal   ra, 6f              // jump 1; ret 1
3:auipc ra, %pcrel_hi(6f)   // alu 3, far 1, ret 2
  jalr  ra, %pcrel_lo(3b)(ra)
4:auipc a4, %pcrel_hi(7f)   // alu 4, 5: a5 is not the register of the auipc before, so this is indirect 1
  addi  a5, a4, %pcrel_lo(4b)
  jalr  ra, (a5)            // ret 3
  j     far_jump            // jump 2; alu 6, far 2 are there
6:ret
7:ret
back:
  la    a4, 9f              // alu 7, 8
  sd    a4, 40(t1)
  ld    a4, 40(t1)          // load 3
  auipc a3, 0               // alu 9: before the jump, but for another register
  jr    a4                  // indirect 2
9:vsetivli zero, 16, e8, m1, ta, ma   // vset 1
  vle8.v v1, (t1)           // vload 1: 16
  vadd.vv v2, v1, v1        // vector 1
  li    a5, 4088            // alu 10, 11
  add   a5, t2, a5
  vse8.v v1, (a5)           // vstore 1: 16, on two pages
  li    a4, 4096            // alu 12, 13
  add   t2, t2, a4
  li    a4, 8               // alu 14
  vsetivli zero, 5, e64, m4, ta, ma   // vset 2
  vlse64.v v8, (t1), a4     // vload 2: 40
  vlseg2e64.v v16, (t1)     // vload 3: 80; of m4 two fields are v16 to v23
  vs2r.v v8, (t1)           // vstore 2: 32
  vlm.v v3, (t1)            // vload 4: 1
  vid.v v24                 // vector 2
  vluxei64.v v12, (t1), v24 // vload 5: 40
  vs1r.v v8, (t1)           // vstore 3: 16
  sh1add a5, a4, a4         // alu 15, 16
  prefetch.r (t1)
  addi  t0, t0, -1          // alu 17
  bnez  t0, 1b              // branch 2
  mv    ra, t6
  li    a0, 15
  la    a1, none
  li    a7, 167
  ecall
  ret
  .option pop
// The two halves of a far jump are on two pages, so QEMU begins a new block between them.
  .balign 4096
  .space 4092
  .type far_jump, @function
far_jump:
  auipc a4, %pcrel_hi(back)
  jalr  zero, %pcrel_lo(far_jump)(a4)

// run(vcpu): starts the virtual machine, alone in phase 23. Returns the same as phaseN(), or -1 if KVM_RUN fails
  .globl run
  .type run, @function
run:
  slti  zero, zero, 23
  rdinstret t3
  li    a7, 29              // ioctl
  li    a1, 0xae80          // KVM_RUN
  li    a2, 0
  ecall
  rdinstret t4
  slti  zero, zero, 24
  sub   a1, t4, t3
  addi  a1, a1, 2
  bnez  a0, 1f
  mv    a0, a1
  ret
1:li    a0, -1
  ret

// The virtual machine. Its physical addresses are those of this program. The kernel runs at them + s0, and starts user mode TURNS times
// with a timer interrupt pending; user mode ends with an ecall, and the kernel calls KVM. At the end it calls the program that runs it.
// VM in check.py says how many instructions these are. The page has to be writable for KVM.
  .data
  .balign 4096
  .globl vm, vm_end, module, module_end
vm:                         // 16
  la    t0, root
  srli  t1, t0, 12
  li    t2, 8               // Sv39
  slli  t2, t2, 60
  or    t1, t1, t2
  li    s0, -1
  slli  s0, s0, 31
  la    t3, vm_trap
  or    t3, t3, s0
  csrw  stvec, t3
  li    s1, TURNS
  li    s2, 0x9f            // the first entry of the page table, not accessed yet
  sfence.vma
  csrw  satp, t1            // now this page belongs to user mode: the next fetch faults, and goes on in vm_trap
  .balign 4
vm_trap:                    // interrupt 3, others 5
  .option push
  .option arch, +c
  c.mv  tp, a1              // as in __switch_to()
  .option pop
  csrr  t0, scause
  bltz  t0, 2f
  li    t1, 8               // ecall in user mode
  bne   t0, t1, 1f
  li    a7, 0x10            // 4: sbi_get_spec_version(), which KVM answers
  li    a6, 0
  ecall
  addi  s1, s1, -1
  beqz  s1, 3f
1:la    t1, root            // 14; the first time this leaves the entry as it is, and the first fetch in user mode faults
  sd    s2, (t1)
  li    s2, 0xdf
  li    t1, 32              // the timer interrupt
  csrw  sie, t1
  csrw  0x14d, zero         // stimecmp
  la    t1, vm_user
  xor   t1, t1, s0
  csrw  sepc, t1
  li    t1, 0x100           // SPP
  csrc  sstatus, t1
  sret
2:csrr  t1, 0xdb0           // 4: stopi
  li    t1, -1
  csrw  0x14d, t1
  sret
3:lui   a7, 0x8000          // 2: an extension that KVM leaves to the program
  li    a6, 0
  ecall
vm_user:                    // 1 + 2 * 4096 + 1
  lui   a2, 1
1:addi  a2, a2, -1
  bnez  a2, 1b
  bnez  a3, 2f
  li    a3, 1               // only the first time, 1 more: KVM makes an illegal instruction of the sret, and the kernel starts again
  sret
2:ecall
  .balign 4096
root:                       // of the page table: twice the same GiB, for user mode and for the kernel
  .dword 0x9f
  .zero 509 * 8
  .dword 0xcf, 0
vm_end:
module:
  .incbin "kvm.ko"
module_end:
  .text

// strange(): a load, and then an instruction that does not exist, which kills the process
  .globl strange
  .type strange, @function
strange:
  li    a0, 15
  la    a1, unknown
  li    a7, 167
  ecall
  ld    a0, (sp)
  .word 0x0000000b
unknown: .asciz "strange"
none: .asciz "-"
mixing: .asciz "mix"
