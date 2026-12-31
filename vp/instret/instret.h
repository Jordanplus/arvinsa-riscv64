// Sizes of the segments, also read by check.py for the known answers. It passes LONG and RETRIES when it builds.
#define N 200          // rounds of the short loops
#define STRAIGHT 3000  // instructions in one block
#define COPY 10007     // bytes
#define FAULTS 64      // pages, each faults once
#define TOUCH 512      // pages, more than Spike's TLB has (256), and QEMU's at the start (256 too, it can grow at a flush)
#define BEHIND 10      // instructions between a software check that traps and the end of the loop
#define DEPTH 50       // of a recursion
#define TICKS 10       // timer interrupts
#define SPIN 30000     // rounds of the loop that they interrupt
#define SORT 200       // numbers to sort in the compiled code

#define PAGE 4096
#define VA_S 0x40000000        // 512 pages of 4 KiB for S-mode, and behind them the same for U-mode
#define VA_U 0x40200000
#define USER_OFFSET 0x40000000 // the RAM at 0x80000000 again, for U-mode
#define SS_OFFSET 0x80000000   // the same RAM once more, as shadow stack
#define NOWHERE 0x2000000000   // neither RAM nor a device, no page table entry
#define UART 0x10000000
