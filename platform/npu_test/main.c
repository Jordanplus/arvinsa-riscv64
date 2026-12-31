// Replays the test vectors of the unit (open-npu, npu-core/docs/data-structures.md chapter 4) through the bus: commands are stores,
// data goes in and out by DMA, the end of a transfer comes as an interrupt. Hart i drives array i; all start together.
// check_npu.py packs the vectors to VECTORS and says there which operations it leaves out.
#include <stdint.h>

#define VECTORS 0x84000000ul
#define NPU(u) (0x11000000ul + 0x10000ul * (u))
#define IRQ(u) (16 + (u))
#define UART ((volatile uint8_t *)0x10000000)
#define EXITER ((volatile uint32_t *)0x100000)
#define MTIMECMP(h) (*(volatile uint64_t *)(0x2004000ul + 8 * (h)))
#define PLIC 0xc000000ul
#define R32(a) (*(volatile uint32_t *)(a))
#define NOTHING 0x40000000ul  // no memory and no device there
#define MAX 8
#define SECOND 10000000ul

enum { CMD_SP = 0x0, CMD_ACC = 0x4, CMD_PUSH = 0x8, FREE = 0xC, DIM = 0x1000, RESET = 0x1004, IRQ_STATUS = 0x1008, IRQ_ENABLE = 0x100C, IN = 0x1010, OUT = 0x1020, QUEUE_WAIT = 0x1030, BEATS = 8 };
enum { IN_DONE = 1, OUT_DONE = 2, DMA_ERROR = 4, QUEUE_READY = 8 };

struct op { uint32_t kind_line, addr, data; };
struct test { uint32_t name, ops, count, in, out; };                // offsets from VECTORS
struct unit { uint32_t dim, tests, count; };
struct header { uint32_t units; struct unit unit[MAX]; };
struct result { uint64_t checks; uint32_t bad, line, kind, got, want; };

static struct hart {
  uint64_t id;
  volatile uint64_t done, late, expect_fault, irqs, strange;         // the trap handler writes these
  uint64_t begin, end;                                               // when its cases ran
  uint32_t ran;
  struct result result[256];
} harts[MAX];
static uint8_t out[MAX][1 << 20] __attribute__((aligned(4096)));
static uint8_t source[MAX][1 << 19] __attribute__((aligned(4096)));
static volatile uint32_t arrived, finished;

#define csrr(r) ({ uint64_t v_; __asm__ volatile("csrr %0, " #r : "=r"(v_)::"memory"); v_; })
#define csrw(r, v) __asm__ volatile("csrw " #r ", %0" ::"r"((uint64_t)(v)) : "memory")
#define fence() __asm__ volatile("fence" ::: "memory")

static void putc_(char c) { UART[0] = c; }
static void puts_(const char *s) { while (*s) putc_(*s++); }
static void number(uint64_t v, unsigned base) {
  char b[24], *p = b + 23;
  *p = 0;
  do *--p = "0123456789abcdef"[v % base]; while (v /= base);
  puts_(p);
}

__attribute__((interrupt("machine"), aligned(4))) static void trap(void) {
  struct hart *h = &harts[csrr(mhartid)];
  uint64_t cause = csrr(mcause);
  if (cause == (1ul << 63 | 11)) {
    uint32_t claim = R32(PLIC + 0x200004 + 0x2000 * h->id);
    if (claim == IRQ(h->id)) {
      uint32_t s = R32(NPU(h->id) + IRQ_STATUS);
      R32(NPU(h->id) + IRQ_STATUS) = s;
      h->done |= s;
      h->irqs++;
    } else if (claim) {
      h->strange = claim;
    }
    if (claim) R32(PLIC + 0x200004 + 0x2000 * h->id) = claim;
  } else if (cause == (1ul << 63 | 7)) {
    MTIMECMP(h->id) = ~0ul;
    h->late = 1;
  } else if ((cause == 5 || cause == 7) && h->expect_fault) {
    h->expect_fault = 0;
    csrw(mepc, csrr(mepc) + 4);                                      // the program has no 2-byte instructions
  } else {
    puts_("trap "), number(cause, 16), puts_(" at "), number(csrr(mepc), 16), puts_(" value "), number(csrr(mtval), 16), putc_('\n');
    *EXITER = 0x3333;
    for (;;) {}
  }
}

static void check(struct result *r, uint32_t line, char kind, uint32_t got, uint32_t want) {
  r->checks++;
  if (got == want || r->bad++) return;
  r->line = line, r->kind = kind, r->got = got, r->want = want;
}

// Sleeps until one of the bits has come by interrupt. Returns them, or 0 after 5 seconds; then this hart gives up.
static uint32_t wait_for(struct hart *h, uint32_t bits) {
  uint32_t got;
  MTIMECMP(h->id) = csrr(time) + 5 * SECOND;
  for (;;) {
    __asm__ volatile("csrci mstatus, 8" ::: "memory");
    if ((got = h->done & bits) || h->late) break;
    __asm__ volatile("wfi; csrsi mstatus, 8" ::: "memory");
  }
  h->done &= ~got;
  __asm__ volatile("csrsi mstatus, 8" ::: "memory");
  MTIMECMP(h->id) = ~0ul;
  return got;
}

static int poll(struct hart *h, uint64_t reg, uint32_t want) {
  uint64_t end = csrr(time) + 5 * SECOND;
  while (R32(reg) != want && !h->late) h->late = csrr(time) > end;
  return !h->late;
}

// Goes on when every hart has come here `round` times. All of them give up when one does.
static int together(struct hart *h, uint32_t units, uint32_t round) {
  uint64_t end = csrr(time) + 5 * SECOND;
  __atomic_fetch_add(&arrived, 1, __ATOMIC_SEQ_CST);
  while (arrived < units * round && !h->late) h->late = csrr(time) > end;
  return !h->late;
}

static void transfer(uint64_t channel, const void *p, uint32_t beats) {
  fence();
  R32(channel) = (uint32_t)(uintptr_t)p;
  R32(channel + 4) = (uint32_t)((uintptr_t)p >> 32);
  R32(channel + BEATS) = beats;
}

static void reset(struct hart *h) {
  R32(NPU(h->id) + RESET) = 1;
  R32(NPU(h->id) + IRQ_ENABLE) = IN_DONE | OUT_DONE | DMA_ERROR;
  h->done = 0;
}

#define FAULTS(h, insn, a) ({ (h)->expect_fault = 1; \
  __asm__ volatile(insn " t0, 0(%0)" ::"r"((uint64_t)(a)) : "t0", "memory"); uint32_t f_ = !(h)->expect_fault; (h)->expect_fault = 0; f_; })

static void replay(struct hart *h, struct result *r, const struct test *t, uint32_t dim) {
  const uint64_t npu = NPU(h->id);
  const uint8_t *in = (uint8_t *)VECTORS + t->in, *want = (uint8_t *)VECTORS + t->out;
  const struct op *o = (struct op *)(VECTORS + t->ops);
  uint32_t free = 0, loading = 0;                                    // free: commands that surely fit
  uint64_t beat = 0;
  for (const struct op *end = o + t->count; o < end; o++) {
    const char kind = o->kind_line;
    const uint32_t line = o->kind_line >> 8;
    switch (kind) {
      case 'W': R32(npu + o->addr) = o->data; if (o->addr == CMD_PUSH) free = 0; break;
      case 'B': check(r, line, kind, FAULTS(h, "sb", npu + o->addr), 1); break;
      case 'H': check(r, line, kind, FAULTS(h, "sh", npu + o->addr), 1); break;
      case 'P':
        for (uint64_t end = csrr(time) + 5 * SECOND; !free && !h->late; h->late = !free && csrr(time) > end) free = R32(npu + FREE);
        if (!free) { check(r, line, kind, 0, 1); return; }
        R32(npu + CMD_PUSH) = o->data, free--;
        break;
      case 'R': check(r, line, kind, R32(npu + o->addr), o->data); break;
      case 'Q': if (!poll(h, npu + IN + BEATS, o->data)) { check(r, line, kind, R32(npu + IN + BEATS), o->data); return; } break;
      case 'X': reset(h); free = loading = 0; break;
      case 'I':
        if (loading) { uint32_t s = wait_for(h, IN_DONE | DMA_ERROR); if (s != IN_DONE) { check(r, line, kind, s, IN_DONE); return; } }
        transfer(npu + IN, in, o->data), loading = 1, in += (uint64_t)o->data * dim;
        break;
      case 'O': {
        const uint64_t bytes = (uint64_t)o->data * dim;
        uint8_t *to = out[h->id] + beat % 61 * dim;                  // not always the same place
        for (uint64_t i = 0; i < bytes; i++) to[i] = ~want[i];
        for (uint32_t i = 0; i < dim; i++) to[bytes + i] = 0xA5;
        transfer(npu + OUT, to, o->data);
        uint32_t s = wait_for(h, OUT_DONE | DMA_ERROR);
        if (s != OUT_DONE) { check(r, line, kind, s, OUT_DONE); return; }
        fence();
        for (uint64_t i = 0; i < bytes; i++) check(r, line, kind, to[i], want[i]);
        for (uint32_t i = 0; i < dim; i++) check(r, line, '+', to[bytes + i], 0xA5);
        want += bytes, beat += o->data;
        break;
      }
      default: check(r, line, '?', kind, 0); return;
    }
  }
}

// What the vectors do not reach: the registers of the wrapper itself.
static void registers(struct hart *h, struct result *r, uint32_t dim) {
  const uint64_t npu = NPU(h->id);
  const uint32_t load1 = 1 << 16 | 1, store1 = 1 << 16 | 3;
  uint64_t before;
#define IS(got, want) check(r, __LINE__, 'r', got, want)
  reset(h);
  IS(R32(npu + DIM), dim);
  IS(R32(npu + IRQ_ENABLE), 7), IS(R32(npu + IRQ_STATUS), 0);
  R32(npu + IN) = 0x89ABCDEF, R32(npu + IN + 4) = 0x01234567, R32(npu + OUT) = 0x76543210, R32(npu + OUT + 4) = 0xFEDCBA98;
  IS(R32(npu + IN), 0x89ABCDEF), IS(R32(npu + IN + 4), 0x01234567), IS(R32(npu + OUT), 0x76543210), IS(R32(npu + OUT + 4), 0xFEDCBA98);
  // refused: other sizes, not aligned, not there, read-only, write-only, 0 beats
  IS(FAULTS(h, "ld", npu), 1), IS(FAULTS(h, "lh", npu), 1), IS(FAULTS(h, "sd", npu + IN), 1), IS(FAULTS(h, "lw", npu + 2), 1);
  IS(FAULTS(h, "lw", npu + 0x101C), 1), IS(FAULTS(h, "lw", npu + 0x102C), 1), IS(FAULTS(h, "sw", npu + 0x1FFC), 1);
  IS(FAULTS(h, "sw", npu + DIM), 1), IS(FAULTS(h, "lw", npu + RESET), 1), IS(FAULTS(h, "lw", npu), 0);
  h->expect_fault = 1;
  R32(npu + IN + BEATS) = 0;
  IS(h->expect_fault, 0);
  // no LOAD: the transfer waits, and nobody may touch the channel; reset ends it
  transfer(npu + IN, (void *)VECTORS, 3);
  for (int i = 0; i < 100; i++) IS(R32(npu + IN + BEATS), 3);
  IS(FAULTS(h, "sw", npu + IN), 1), IS(FAULTS(h, "sw", npu + IN + 4), 1), IS(FAULTS(h, "sw", npu + IN + BEATS), 1), IS(R32(npu + IN + BEATS), 3);
  R32(npu + CMD_PUSH) = load1;                                       // room for one of the three
  IS(poll(h, npu + IN + BEATS, 2), 1), IS(R32(npu + IN), (uint32_t)VECTORS + dim), IS(h->done, 0);
  R32(npu + CMD_PUSH) = 0, R32(npu + CMD_PUSH) = load1;              // the first one is no command, so the unit refuses the second
  for (int i = 0; i < 100; i++) IS(R32(npu + IN + BEATS), 2);
  R32(npu + RESET) = 1;
  IS(R32(npu + IN + BEATS), 0), IS(R32(npu + IN), 0), IS(R32(npu + IRQ_ENABLE), 0), IS(R32(npu + FREE), 12);
  // an interrupt that is not enabled stays in IRQ_STATUS, and comes when it is
  before = h->irqs;
  R32(npu + CMD_PUSH) = load1;
  transfer(npu + IN, (void *)VECTORS, 1);
  IS(poll(h, npu + IRQ_STATUS, IN_DONE), 1), IS(h->irqs - before, 0);
  R32(npu + IRQ_STATUS) = OUT_DONE;
  IS(R32(npu + IRQ_STATUS), IN_DONE);
  R32(npu + IRQ_ENABLE) = IN_DONE;
  IS(wait_for(h, 7), IN_DONE), IS(h->irqs - before, 1), IS(R32(npu + IRQ_STATUS), 0);
  // room in the queue: one interrupt when a command goes that makes the number, at once when there is room already
  reset(h);
  R32(npu + IRQ_ENABLE) = 15;
  IS(R32(npu + IRQ_ENABLE), 15), IS(R32(npu + QUEUE_WAIT), 0);
  for (uint32_t v = 0; v <= 13; v += 13) {
    h->expect_fault = 1;
    R32(npu + QUEUE_WAIT) = v;
    IS(h->expect_fault, 0), IS(R32(npu + QUEUE_WAIT), 0);
  }
  for (int i = 0; i < 12; i++) R32(npu + CMD_PUSH) = i ? load1 : 2 << 16 | 1;
  R32(npu + QUEUE_WAIT) = 2;
  IS(R32(npu + FREE), 0), IS(R32(npu + QUEUE_WAIT), 2);
  transfer(npu + IN, (void *)VECTORS, 1);
  IS(wait_for(h, 15), IN_DONE), IS(R32(npu + FREE), 0);
  transfer(npu + IN, (void *)VECTORS, 1);
  IS(wait_for(h, 15), IN_DONE), IS(R32(npu + FREE), 1), IS(R32(npu + QUEUE_WAIT), 2), IS(R32(npu + IRQ_STATUS), 0);
  transfer(npu + IN, (void *)VECTORS, 1);
  IS(wait_for(h, 15), IN_DONE | QUEUE_READY), IS(R32(npu + FREE), 2), IS(R32(npu + QUEUE_WAIT), 0);
  R32(npu + QUEUE_WAIT) = 2;
  IS(wait_for(h, 15), QUEUE_READY), IS(R32(npu + QUEUE_WAIT), 0);
  R32(npu + QUEUE_WAIT) = 12;
  IS(R32(npu + QUEUE_WAIT), 12);
  R32(npu + RESET) = 1;
  IS(R32(npu + QUEUE_WAIT), 0), IS(R32(npu + IRQ_STATUS), 0);
  // nothing at the address, also when only the upper half says so
  for (int i = 0; i < 4; i++) {
    void *p = (void *)(i & 1 ? 1ul << 32 | (uintptr_t)out[h->id] : NOTHING);
    reset(h);
    R32(npu + CMD_PUSH) = i & 2 ? store1 : load1;
    transfer(npu + (i & 2 ? OUT : IN), p, 1);
    IS(wait_for(h, 7), DMA_ERROR), IS(R32(npu + (i & 2 ? OUT : IN) + BEATS), 0), IS(R32(npu + (i & 2 ? OUT : IN)), (uint32_t)(uintptr_t)p);
  }
  // an error in one channel leaves the other alone
  reset(h);
  transfer(npu + IN, (void *)VECTORS, 1);
  R32(npu + CMD_PUSH) = store1;
  transfer(npu + OUT, (void *)NOTHING, 1);
  IS(wait_for(h, 7), DMA_ERROR), IS(R32(npu + IN + BEATS), 1);
  R32(npu + CMD_PUSH) = load1;
  IS(wait_for(h, 7), IN_DONE);
  // two events, one is acknowledged: the interrupt has to come again for the other
  reset(h);
  __asm__ volatile("csrci mstatus, 8" ::: "memory");
  R32(npu + CMD_PUSH) = load1, R32(npu + CMD_PUSH) = store1;
  transfer(npu + IN, (void *)VECTORS, 1);
  transfer(npu + OUT, out[h->id], 1);
  IS(poll(h, npu + IRQ_STATUS, IN_DONE | OUT_DONE), 1);
  for (uint32_t bit = IN_DONE; bit <= OUT_DONE; bit <<= 1) {
    IS(R32(PLIC + 0x200004 + 0x2000 * h->id), IRQ(h->id));
    R32(npu + IRQ_STATUS) = bit;
    R32(PLIC + 0x200004 + 0x2000 * h->id) = IRQ(h->id);
  }
  IS(R32(PLIC + 0x200004 + 0x2000 * h->id), 0);
  __asm__ volatile("csrsi mstatus, 8" ::: "memory");
}

// All arrays have a transfer that waits, then all have results that wait: nothing may get from one to the other. The weight is the
// identity, so the results are the input. Fills the whole scratchpad, for transfers of several bursts.
static void overlap(struct hart *h, struct result *r, uint32_t dim, uint32_t units) {
  const uint64_t npu = NPU(h->id);
  const uint32_t rows = 128 * dim, n = 8 * dim, bytes = n * dim, margin = 4096;
  uint8_t *in = source[h->id], *to = out[h->id];
  for (uint32_t round = 0; round < 4; round++) {
    for (uint32_t i = 0; i < rows * dim; i++) in[i] = i < dim * dim ? i % (dim + 1) == 0 : i * 167 + (i >> 8) * 13 + h->id * 31 + round * 7;
    for (uint32_t i = 0; i < bytes + 2 * margin; i++) to[i] = 0xA5;
    reset(h);
    transfer(npu + IN, in, rows);
    if (!together(h, units, 2 + 3 * round)) { IS(0, 1); return; }
    IS(R32(npu + IN + BEATS), rows);
    R32(npu + CMD_PUSH) = rows << 16 | 1;
    IS(wait_for(h, 7), IN_DONE);
    for (uint32_t i = 0; i < 8; i++) {
      R32(npu + CMD_SP) = dim * (1 + i), R32(npu + CMD_ACC) = dim * i;
      R32(npu + CMD_PUSH) = dim << 16 | (i == 0) << 2 | 2;
    }
    R32(npu + CMD_ACC) = 0, R32(npu + CMD_PUSH) = n << 16 | 3;
    if (!together(h, units, 3 + 3 * round)) { IS(0, 1); return; }
    IS(R32(npu + FREE), 11);                                         // the STORE
    transfer(npu + OUT, to + margin, n);
    IS(wait_for(h, 7), OUT_DONE);
    fence();
    for (uint32_t i = 0; i < bytes + 2 * margin; i++) IS(to[i], i < margin || i >= margin + bytes ? 0xA5 : in[dim * dim + i - margin]);
    if (!together(h, units, 4 + 3 * round)) { IS(0, 1); return; }
  }
}

static void report(uint64_t u, const char *name, const struct result *r) {
  puts_("CASE "), number(u, 10), putc_(' '), puts_(name);
  if (!r->bad) { puts_(" ok "), number(r->checks, 10), putc_('\n'); return; }
  puts_(" bad line "), number(r->line, 10), puts_(" op "), putc_(r->kind), puts_(" got "), number(r->got, 16), puts_(" want ");
  number(r->want, 16), puts_(", "), number(r->bad, 10), puts_(" in all\n");
}

void main(uint64_t id) {
  const struct header *all = (struct header *)VECTORS;
  struct hart *h = &harts[id];
  if (id >= all->units) return;
  const struct unit *u = &all->unit[id];
  const struct test *t = (struct test *)(VECTORS + u->tests);
  h->id = id;
  csrw(mtvec, (uintptr_t)trap);
  MTIMECMP(id) = ~0ul;
  R32(PLIC + 4 * IRQ(id)) = 1;
  R32(PLIC + 0x2000 + 0x100 * id) = 1u << IRQ(id);                   // enabled only for M-mode of this hart
  R32(PLIC + 0x200000 + 0x2000 * id) = 0;
  csrw(mie, 1 << 11 | 1 << 7);
  __asm__ volatile("csrsi mstatus, 8");
  together(h, all->units, 1);
  registers(h, &h->result[0], u->dim);
  overlap(h, &h->result[1], u->dim, all->units);
  h->begin = csrr(time);
  for (; h->ran < u->count && !h->late; h->ran++) replay(h, &h->result[2 + h->ran], &t[h->ran], u->dim);
  h->end = csrr(time);
  __atomic_fetch_add(&finished, 1, __ATOMIC_SEQ_CST);
  if (id) return;
  while (finished < all->units) {}
  uint32_t bad = 0;
  for (uint64_t i = 0; i < all->units; i++) {
    const struct test *x = (struct test *)(VECTORS + all->unit[i].tests);
    for (uint32_t k = 0; k < 2 + harts[i].ran; k++) {
      report(i, k == 0 ? "registers" : k == 1 ? "overlap" : (const char *)VECTORS + x[k - 2].name, &harts[i].result[k]);
      bad |= harts[i].result[k].bad;
    }
    puts_("UNIT "), number(i, 10), puts_(" interrupts "), number(harts[i].irqs, 10), puts_(" strange "), number(harts[i].strange, 10);
    puts_(" from "), number(harts[i].begin, 10), puts_(" to "), number(harts[i].end, 10), putc_('\n');
  }
  puts_("DONE\n");
  *EXITER = bad ? 0x3333 : 0x5555;
}
