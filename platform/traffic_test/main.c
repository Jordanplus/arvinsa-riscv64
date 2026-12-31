// Known answers for platform/traffic.c: commands, registers, transfers and cbo.* in every phase and region, with two arrays of 16 x 16.
// The program counts for itself what it does, and writes it to the UART in the format of the plugin; check_traffic.py wants the same lines.
// It never polls: each wait is one wfi for the interrupt of the array, so the numbers of register accesses are known too.
// Hart 0 does it all; hart 1 does some of the cbo.*, a part of them at the same time as hart 0.
#include <stdint.h>

#define NPU(i) (0x11000000ul + 0x10000ul * (i))
#define IRQ(i) (16 + (i))
#define PLIC 0xc000000ul
#define UART ((volatile uint8_t *)0x10000000)
#define EXITER ((volatile uint32_t *)0x100000)
#define NOTHING 0x40000000ul                                         // no memory and no device there
#define R32(a) (*(volatile uint32_t *)(a))
#define csrr(r) ({ uint64_t v_; __asm__ volatile("csrr %0, " #r : "=r"(v_)::"memory"); v_; })
#define csrw(r, v) ({ __asm__ volatile("csrw " #r ", %0" ::"r"((uint64_t)(v)) : "memory"); })
#define fence() ({ __asm__ volatile("fence" ::: "memory"); })
enum { CMD_SP = 0x0, CMD_ACC = 0x4, CMD_PUSH = 0x8, ERROR = 0x10, DIM_ = 0x1000, RESET = 0x1004, IRQ_STATUS = 0x1008, IRQ_ENABLE = 0x100C, IN = 0x1010, OUT = 0x1020, BEATS = 8 };
enum { LOAD = 1, MATMUL = 2, STORE = 3, WLOAD = 4, INT32 = 16, IN_DONE = 1, OUT_DONE = 2, DMA_ERROR = 4, DIM = 16 };
enum { LINE = 64, PAGE = 4096, PHASES = 16, REGIONS = 8, OUTSIDE = REGIONS, ARRAYS = 2, REGS = 0x1100 / 4 };
enum { MANY = 200000 };                                              // cbo.* of each hart at the same time: enough to lose some when the plugin does not count atomically
enum { READ, WRITTEN, INVAL, CLEAN, FLUSH, ZERO, KINDS };

static uint8_t memory[REGIONS][PAGE] __attribute__((aligned(4096))), far[3 * PAGE] __attribute__((aligned(4096)));
static uint64_t table[3][512] __attribute__((aligned(4096)));
static uint64_t moved[PHASES][REGIONS + 1][KINDS], commands[PHASES][ARRAYS][7], registers[PHASES][ARRAYS][REGS][2], relax[PHASES][2];  // what has to come out
static uint32_t phase;
static volatile uint32_t expect_fault;
static uint8_t *volatile ask;                                        // for hart 1
static volatile uint32_t turns = 1;                                  // how often

static void putc_(char c) { UART[0] = c; }
static void puts_(const char *s) { while (*s) putc_(*s++); }
static void number(uint64_t v, unsigned base) {
  char b[24], *p = b + 23;
  *p = 0;
  do *--p = "0123456789abcdef"[v % base]; while (v /= base);
  puts_(p);
}
static void stop(const char *why, uint64_t v) { puts_(why), number(v, 16), putc_('\n'); *EXITER = 0x3333; for (;;) {} }
__attribute__((interrupt("machine"), aligned(4))) static void trap(void) {
  if (!expect_fault) stop("trap at ", csrr(mepc));
  expect_fault = 0;
  csrw(mepc, csrr(mepc) + 4);                                        // the program has no 2-byte instructions
}

// ---------- marks ----------
#define PHASE(n) (({ __asm__ volatile("slti zero, zero, %0" ::"i"(n) : "memory"); }), phase = (n))
#define REGION(p, bytes, n) ({ register uint64_t a0 __asm__("a0") = (uint64_t)(p), a1 __asm__("a1") = (bytes); \
  __asm__ volatile("slti zero, a0, %2" ::"r"(a0), "r"(a1), "i"(n) : "memory"); })

// ---------- what the harts do ----------
static void cbo(int op, uint8_t *p, uint32_t region) {
  if (op == INVAL) __asm__ volatile("cbo.inval (%0)" ::"r"(p) : "memory");
  if (op == CLEAN) __asm__ volatile("cbo.clean (%0)" ::"r"(p) : "memory");
  if (op == FLUSH) __asm__ volatile("cbo.flush (%0)" ::"r"(p) : "memory");
  if (op == ZERO) __asm__ volatile("cbo.zero (%0)" ::"r"(p) : "memory");
  moved[phase][region][op]++;
}
static void set(uint32_t i, uint32_t reg, uint32_t v) { R32(NPU(i) + reg) = v; registers[phase][i][reg / 4][1]++; }
static uint32_t get(uint32_t i, uint32_t reg) { registers[phase][i][reg / 4][0]++; return R32(NPU(i) + reg); }
static void push(uint32_t i, uint32_t sp, uint32_t rows, uint32_t op) {
  set(i, CMD_SP, sp), set(i, CMD_ACC, 0), set(i, CMD_PUSH, rows << 16 | op);
  commands[phase][i][2 * ((op & 3) - 1)]++, commands[phase][i][2 * ((op & 3) - 1) + 1] += rows;
}
static void refused(uint32_t i, uint32_t word) {
  set(i, CMD_PUSH, word), commands[phase][i][6]++;
  if (!get(i, ERROR)) stop("not refused: ", word);
}
static void start(uint32_t i, uint32_t channel, uint64_t p, uint32_t beats) {
  fence();
  set(i, channel, p), set(i, channel + 4, p >> 32), set(i, channel + BEATS, beats);
}
static void finish(uint32_t i, uint32_t want) {
  while (!(csrr(mip) >> 11 & 1)) __asm__ volatile("wfi" ::: "memory");
  if (R32(PLIC + 0x200004) != IRQ(i)) stop("interrupt of another array ", i);
  const uint32_t got = get(i, IRQ_STATUS);
  set(i, IRQ_STATUS, got);
  R32(PLIC + 0x200004) = IRQ(i);
  if (got != want) stop("the array says ", got);
  fence();
}
static void ready(uint32_t i) { set(i, RESET, 1), set(i, IRQ_ENABLE, IN_DONE | OUT_DONE | DMA_ERROR); }
static void reads(uint32_t i, const uint8_t *p, uint32_t beats) { push(i, 0, beats, LOAD), start(i, IN, (uint64_t)p, beats), finish(i, IN_DONE); }
static void writes(uint32_t i, uint8_t *p, uint32_t beats) { push(i, 0, beats, STORE), start(i, OUT, (uint64_t)p, beats), finish(i, OUT_DONE); }

static void each_phase(uint32_t n) {
  uint32_t region = n % REGIONS, other = (n + 3) % REGIONS, i = n % ARRAYS;
  uint8_t *p = memory[region], *q = memory[other];
  for (int op = INVAL; op <= ZERO; op++) for (uint32_t k = 0; k < n + op; k++) cbo(op, p + k % 64 * LINE + n * k % LINE, region);
  for (uint32_t k = 0; k <= n; k++) {                                // hart 1
    ask = q + k * LINE, fence();
    while (ask) {}
    fence(), moved[phase][other][CLEAN]++;
  }
  for (uint32_t k = 0; k < n; k++) __asm__ volatile(".word 0x0100000f"); // pause
  relax[phase][0] += n;
  for (uint32_t k = 0; k < n % 4; k++) __asm__ volatile(".word 0x00d00073, 0x01d00073");  // wrs.nto, wrs.sto
  relax[phase][1] += n % 4 * 2;
  reads(i, p, 2 * DIM + n), moved[phase][region][READ] += (2 * DIM + n) * DIM;
  push(i, DIM << 16 | 0, DIM - n % 3, MATMUL | WLOAD), push(i, DIM, 1 + n, MATMUL);
  writes(i, q, 1 + n), moved[phase][other][WRITTEN] += (1 + n) * DIM;
  push(i, 0, 2, STORE | INT32), start(i, OUT, (uint64_t)p + LINE, 8), finish(i, OUT_DONE), moved[phase][region][WRITTEN] += 8 * DIM;
}

static void of_harts(void) {
  uint8_t *p = memory[4];
  turns = MANY, fence(), ask = p;
  for (uint32_t k = 0; k < MANY; k++) __asm__ volatile("cbo.clean (%0)" ::"r"(p) : "memory");
  while (ask) {}
  fence(), turns = 1, moved[phase][4][CLEAN] += 2 * MANY;
}

static void of_regions(void) {
  uint8_t *p = memory[1];
  // three regions in one transfer, which begins and ends inside a line
  REGION(p + 2 * LINE, 3 * LINE, 6), REGION(p + 5 * LINE, LINE, 0);
  reads(0, p + LINE + 48, 1 + 3 * 4 + 4 + 2);
  moved[phase][1][READ] += 16 + 32, moved[phase][6][READ] += 3 * LINE, moved[phase][0][READ] += LINE;
  cbo(CLEAN, p + LINE + 63, 1), cbo(CLEAN, p + 2 * LINE, 6), cbo(CLEAN, p + 5 * LINE - 1, 6), cbo(CLEAN, p + 5 * LINE, 0), cbo(CLEAN, p + 6 * LINE, 1);
  REGION(p, 0, 7), cbo(CLEAN, p, 1);                                 // nothing is marked
  REGION(memory, sizeof memory, 5);                                  // across pages, over all marks from before
  reads(1, memory[0] + PAGE - 32 * DIM, 600), moved[phase][5][READ] += 600 * DIM;  // more than one access of the DMA
}

// The pages 0 and 1 at V are the pages 2 and 0 of `far`
#define V 0x40000000ul
static uint64_t entry(const void *p, uint32_t bits) { return (uintptr_t)p >> 12 << 10 | bits | 1; }
#define MAPPED(what) ({ __asm__ volatile("csrs mstatus, %0" ::"r"(1ul << 17) : "memory"); what; __asm__ volatile("csrc mstatus, %0" ::"r"(1ul << 17) : "memory"); })
static void of_pages(void) {
  table[0][V >> 30] = entry(table[1], 0), table[1][0] = entry(table[2], 0), table[0][2] = entry((void *)0x80000000ul, 0xC6);
  table[2][0] = entry(far + 2 * PAGE, 0xC6), table[2][1] = entry(far, 0xC6);
  csrw(pmpaddr0, ~0ul), csrw(pmpcfg0, 0x1F), csrw(satp, 8ul << 60 | (uintptr_t)table[0] >> 12);
  csrw(mstatus, (csrr(mstatus) & ~(3ul << 11)) | 1ul << 11);         // with MPRV: as supervisor mode
  __asm__ volatile("sfence.vma" ::: "memory");
  uint8_t *v = (uint8_t *)V;
  MAPPED(REGION(v + PAGE - 2 * LINE, 4 * LINE, 3));                  // the end of the last page of `far` and the start of the first
  MAPPED(cbo(CLEAN, v + PAGE, 3)), MAPPED(cbo(INVAL, v + PAGE - 1, 3)), MAPPED(cbo(FLUSH, v + PAGE + 2 * LINE, 0));
  cbo(CLEAN, far + LINE, 3), cbo(CLEAN, far + 2 * LINE, 0), cbo(CLEAN, far + PAGE, 0), cbo(CLEAN, far + 3 * PAGE - LINE, 3), cbo(CLEAN, far + 3 * PAGE - 3 * LINE, 0);
}

static void of_commands(void) {
  static const uint32_t bad[] = { 1 << 16, LOAD, 2049 << 16 | LOAD, 17 << 16 | MATMUL | WLOAD, 257 << 16 | STORE };  // no command, 0 rows, too many
  for (uint32_t k = 0; k < sizeof bad / sizeof *bad; k++) {
    ready(1), set(1, CMD_SP, 0), set(1, CMD_ACC, 0);
    refused(1, bad[k]);
    refused(1, 1 << 16 | LOAD);                                      // a good one, but the error is still there
  }
  ready(1);
  for (int k = 0; k < 12; k++) push(1, 0, 1, LOAD);
  refused(1, 1 << 16 | LOAD);                                        // the queue is full
  ready(1);
  expect_fault = 1, set(1, DIM_, 5);                                 // read-only
  if (expect_fault) stop("no fault ", 0);
  if (get(1, DIM_) != DIM) stop("DIM ", 0);
  push(0, 0, 4, LOAD), start(0, IN, NOTHING, 4), finish(0, DMA_ERROR), moved[phase][OUTSIDE][READ] += 4 * DIM;
  ready(0);
}

static void line(const char *what, uint64_t a, int64_t b, const uint64_t *v, uint32_t n, uint32_t reg) {
  uint64_t any = 0;
  for (uint32_t i = 0; i < n; i++) any |= v[i];
  if (!any) return;
  puts_(what), putc_(' '), number(a, 10), putc_(' ');
  if (b < 0) puts_("-1"); else number(b, 10);
  if (reg != ~0u) puts_(reg ? " 0x" : " "), number(reg, 16);
  for (uint32_t i = 0; i < n; i++) putc_(' '), number(v[i], 10);
  putc_('\n');
}

void main(uint64_t hart) {
  csrw(mtvec, trap);
  if (hart)
    for (;;) {
      uint8_t *p = ask;
      if (p) { fence(); for (uint32_t k = turns; k; k--) __asm__ volatile("cbo.clean (%0)" ::"r"(p) : "memory"); fence(), ask = 0; }
    }
  for (uint32_t i = 0; i < ARRAYS; i++) R32(PLIC + 4 * IRQ(i)) = 1;
  R32(PLIC + 0x2000) = 1u << IRQ(0) | 1u << IRQ(1), R32(PLIC + 0x200000) = 0;
  csrw(mie, 1 << 11);                                                // no traps: mstatus.MIE stays 0
  ready(0), ready(1);
#define R(n) REGION(memory[n], PAGE, n)
  R(1), R(2), R(3), R(4), R(5), R(6), R(7);                          // region 0 is what nobody has marked
  each_phase(0);
#define P(n) PHASE(n), each_phase(n)
  P(1), P(2), P(3), P(4), P(5), P(6), P(7), P(8), P(9), P(10), P(11), P(12), P(13), P(14), P(15);
  PHASE(1), of_harts();
  PHASE(2), of_regions(), of_commands();                             // back to one that has been there
  PHASE(3), of_pages();
  PHASE(0);
  puts_("KNOWN\n");
  for (uint32_t p = 0; p < PHASES; p++) {
    for (uint32_t i = 0; i < ARRAYS; i++) {
      line("commands", p, i, commands[p][i], 7, ~0u);
      for (uint32_t r = 0; r < REGS; r++) line("register", p, i, registers[p][i][r], 2, 4 * r);
    }
    if (relax[p][0] | relax[p][1]) puts_("relax "), number(p, 10), puts_(" 0 "), number(relax[p][0], 10), putc_(' '), number(relax[p][1], 10), putc_('\n');
    for (uint32_t g = 0; g <= REGIONS; g++) line("memory", p, g < REGIONS ? (int64_t)g : -1, moved[p][g], KINDS, ~0u);
  }
  puts_("DONE\n");
  *EXITER = 0x5555;
  for (;;) {}
}
