// Known answers for platform/coherence.c: every kind of load and store, cbo.* and both directions of the DMA, on lines of their own.
// It writes what has to be reported to the UART: "expect <rule> <address of the line>" for each report, in their order, and at the end
// "total <name> <number>" for the bytes of the DMA and the cbo.* that it has executed. check_coherence.py compares.
// Hart 0 does it all, with one 16 x 16 array; hart 1 makes accesses when it is asked to. Nothing here is about the data.
#include <stdint.h>

#define NPU 0x11000000ul
#define UART ((volatile uint8_t *)0x10000000)
#define EXITER ((volatile uint32_t *)0x100000)
#define R32(a) (*(volatile uint32_t *)(a))
#define csrr(r) ({ uint64_t v_; __asm__ volatile("csrr %0, " #r : "=r"(v_)::"memory"); v_; })
#define csrw(r, v) ({ __asm__ volatile("csrw " #r ", %0" ::"r"((uint64_t)(v)) : "memory"); })
#define fence() ({ __asm__ volatile("fence" ::: "memory"); })
enum { CMD_SP = 0x0, CMD_ACC = 0x4, CMD_PUSH = 0x8, IRQ_STATUS = 0x1008, IN = 0x1010, OUT = 0x1020, BEATS = 8 };
enum { LOAD = 1, MATMUL = 2, STORE = 3, WLOAD = 4, IN_DONE = 1, OUT_DONE = 2, DIM = 16 };
enum { LINE = 64, LINES = 4, ROOM = LINE * LINES, PAGE = 4096 };

static uint8_t memory[1 << 18] __attribute__((aligned(4096))), *next = memory;
static uint64_t table[4][512] __attribute__((aligned(4096)));
static uint64_t cases, dma_in, dma_out, cbos[4];
static void (*volatile ask)(uint8_t *);                              // for hart 1
static uint8_t *volatile ask_at;

static void putc_(char c) { UART[0] = c; }
static void puts_(const char *s) { while (*s) putc_(*s++); }
static void number(uint64_t v, unsigned base) {
  char b[24], *p = b + 23;
  *p = 0;
  do *--p = "0123456789abcdef"[v % base]; while (v /= base);
  puts_(p);
}
__attribute__((interrupt("machine"), aligned(4))) static void trap(void) {
  puts_("trap "), number(csrr(mcause), 16), puts_(" at "), number(csrr(mepc), 16), puts_(" value "), number(csrr(mtval), 16), putc_('\n');
  *EXITER = 0x3333;
  for (;;) {}
}

// ---------- what a hart does ----------
#define ACCESS(name, ...) static void name(uint8_t *p) { __asm__ volatile("mv a0, %0\n" __VA_ARGS__ ::"r"(p) : "a0", "a1", "t0", "t1", "ft0", "v0", "v8", "v9", "v10", "v11", "memory"); }
#define E8 "vsetivli zero, 16, e8, m1, ta, ma\n"
#define E64 "li t0, 64\nvsetivli zero, 4, e64, m2, ta, ma\n"          // 4 elements, 64 bytes from one to the next
#define ODD "vsetivli zero, 1, e8, m1, ta, ma\nvmv.v.i v0, 10\n" E64  // only elements 1 and 3
#define INDEX E64 "vid.v v10\nvsll.vi v10, v10, 6\n"
ACCESS(sb, "sb zero, 0(a0)") ACCESS(sb_last, "sb zero, 63(a0)") ACCESS(sb_next, "sb zero, 64(a0)") ACCESS(sh, "sh zero, 0(a0)") ACCESS(sw, "sw zero, 0(a0)")
ACCESS(sd, "sd zero, 0(a0)") ACCESS(c_sd, "li a1, 0\nc.sd a1, 0(a0)") ACCESS(sd_over, "sd zero, 60(a0)") ACCESS(fsw, "fsw ft0, 0(a0)") ACCESS(fsd, "fsd ft0, 0(a0)")
ACCESS(amoadd, "amoadd.w t0, zero, (a0)") ACCESS(amoswap, "amoswap.d t0, zero, (a0)") ACCESS(sc_d, "lr.d t0, (a0)\nsc.d t0, zero, (a0)") ACCESS(sc_w, "lr.w t0, (a0)\nsc.w t0, zero, (a0)")
ACCESS(sc_fails, "sc.d t0, zero, (a0)")                            // no reservation. The plugin cannot know, and takes it for a store
ACCESS(vse8, E8 "vse8.v v8, (a0)") ACCESS(vsse, E64 "vsse64.v v8, (a0), t0") ACCESS(vsse_odd, ODD "vsse64.v v8, (a0), t0, v0.t")
ACCESS(vsux, INDEX "vsuxei64.v v8, (a0), v10") ACCESS(vs1r, "vs1r.v v8, (a0)") ACCESS(cbo_zero, "addi a0, a0, 69\ncbo.zero (a0)")
ACCESS(lb, "lb t0, 0(a0)") ACCESS(lb_last, "lbu t0, 63(a0)") ACCESS(lb_next, "lbu t0, 64(a0)") ACCESS(lh, "lh t0, 0(a0)") ACCESS(lw, "lw t0, 0(a0)")
ACCESS(ld, "ld t0, 0(a0)") ACCESS(c_ld, "c.ld a1, 0(a0)") ACCESS(ld_over, "ld t0, 60(a0)") ACCESS(flw, "flw ft0, 0(a0)") ACCESS(fld, "fld ft0, 0(a0)") ACCESS(lr, "lr.d t0, (a0)")
ACCESS(vle8, E8 "vle8.v v8, (a0)") ACCESS(vlse, E64 "vlse64.v v8, (a0), t0") ACCESS(vlse_odd, ODD "vlse64.v v8, (a0), t0, v0.t")
ACCESS(vlux, INDEX "vluxei64.v v8, (a0), v10") ACCESS(vl1r, "vl1re8.v v8, (a0)")
ACCESS(nothing, "prefetch.r 0(a0)\nprefetch.w 0(a0)")

enum { INVAL, CLEAN, FLUSH, ZERO };
static void cbo(int op, uint8_t *p) {
  if (op == INVAL) __asm__ volatile("cbo.inval (%0)" ::"r"(p) : "memory");
  if (op == CLEAN) __asm__ volatile("cbo.clean (%0)" ::"r"(p) : "memory");
  if (op == FLUSH) __asm__ volatile("cbo.flush (%0)" ::"r"(p) : "memory");
  cbos[op]++;
}
static void all(int op, uint8_t *p) { for (int i = 0; i < LINES; i++) cbo(op, p + i * LINE); }

// name, what it does, the lines of the four that it touches, and what is reported when it hits a line that is stale
struct access { void (*go)(uint8_t *); uint32_t lines; const char *stale; };
static const char READ[] = "cpu-read-stale", WRITE[] = "cpu-write-stale";
static const struct access stores[] = {
  { sb, 1, WRITE }, { sb_last, 1, WRITE }, { sb_next, 2, WRITE }, { sh, 1, WRITE }, { sw, 1, WRITE }, { sd, 1, WRITE }, { c_sd, 1, WRITE }, { sd_over, 3, WRITE },
  { fsw, 1, WRITE }, { fsd, 1, WRITE }, { amoadd, 1, READ }, { amoswap, 1, READ }, { sc_d, 1, READ }, { sc_w, 1, READ },  // these four read first
  { sc_fails, 1, WRITE },
  { vse8, 1, WRITE }, { vsse, 15, WRITE }, { vsse_odd, 10, WRITE }, { vsux, 15, WRITE }, { vs1r, 1, WRITE }, { cbo_zero, 2, 0 } };  // the whole line is new
static const struct access loads[] = {
  { lb, 1, READ }, { lb_last, 1, READ }, { lb_next, 2, READ }, { lh, 1, READ }, { lw, 1, READ }, { ld, 1, READ }, { c_ld, 1, READ }, { ld_over, 3, READ }, { flw, 1, READ },
  { fld, 1, READ }, { lr, 1, READ }, { vle8, 1, READ }, { vlse, 15, READ }, { vlse_odd, 10, READ }, { vlux, 15, READ }, { vl1r, 1, READ } };
#define EACH(a, list) for (const struct access *a = list; a < list + sizeof list / sizeof *list; a++)

static void on_hart_1(void (*go)(uint8_t *), uint8_t *p) {
  ask_at = p, fence(), ask = go;
  while (ask) {}
  fence();
}

// ---------- what the array does ----------
static void push(uint32_t sp, uint32_t rows, uint32_t op) { R32(NPU + CMD_SP) = sp, R32(NPU + CMD_ACC) = 0, R32(NPU + CMD_PUSH) = rows << 16 | op; }
static void transfer(uint64_t channel, const uint8_t *p, uint32_t beats, uint32_t done) {
  fence();
  R32(NPU + channel) = (uint32_t)(uintptr_t)p, R32(NPU + channel + 4) = (uint32_t)((uintptr_t)p >> 32), R32(NPU + channel + BEATS) = beats;
  while (!(R32(NPU + IRQ_STATUS) & done)) {}
  R32(NPU + IRQ_STATUS) = done;
  fence();
}
static void array_reads(const uint8_t *p, uint32_t beats) { push(0, beats, LOAD), transfer(IN, p, beats, IN_DONE), dma_in += beats * DIM; }
static void array_writes(uint8_t *p, uint32_t beats) { push(0, beats, STORE), transfer(OUT, p, beats, OUT_DONE), dma_out += beats * DIM; }

// ---------- what has to be reported ----------
static void expect(const char *rule, const uint8_t *p, uint32_t lines) {
  for (int i = 0; i < 32; i++)
    if (rule && lines >> i & 1) puts_("expect "), puts_(rule), putc_(' '), number((uintptr_t)p / LINE * LINE + i * LINE, 16), putc_('\n');
}
static uint8_t *fresh(void) {                                        // four lines that nobody owes anything
  uint8_t *p = next;
  next += ROOM, cases++;
  all(FLUSH, p);
  return p;
}
static const char NPU_READ[] = "npu-read-dirty", NPU_WRITE[] = "npu-write-dirty", LOST[] = "inval-dirty";
enum { FOUR = ROOM / DIM };                                          // beats

static void of_stores(void) {
  uint8_t *p;
  EACH(a, stores) {
    p = fresh(), a->go(p), array_reads(p, FOUR), expect(NPU_READ, p, a->lines), array_reads(p, FOUR);
    p = fresh(), a->go(p), all(CLEAN, p), array_reads(p, FOUR), array_writes(p, FOUR), all(INVAL, p);
    p = fresh(), a->go(p), all(FLUSH, p), array_reads(p, FOUR);
    p = fresh(), all(CLEAN, p), a->go(p), array_reads(p, FOUR), expect(NPU_READ, p, a->lines);   // the wrong way round
    p = fresh(), a->go(p), array_writes(p, FOUR), expect(NPU_WRITE, p, a->lines), all(INVAL, p);
    p = fresh(), a->go(p), all(INVAL, p), expect(LOST, p, a->lines), array_reads(p, FOUR);
    p = fresh(), array_writes(p, FOUR), a->go(p), expect(a->stale, p, a->lines), array_reads(p, FOUR), expect(NPU_READ, p, a->lines);
    p = fresh(), on_hart_1(a->go, p), array_reads(p, FOUR), expect(NPU_READ, p, a->lines);
    p = fresh(), on_hart_1(a->go, p), all(CLEAN, p), array_reads(p, FOUR);                       // cbo.* is for the caches of all harts
    cbos[ZERO] += a->go == cbo_zero ? 9 : 0;
  }
}
static void of_loads(void) {
  uint8_t *p;
  EACH(a, loads) {
    p = fresh(), a->go(p), array_reads(p, FOUR);
    p = fresh(), array_writes(p, FOUR), a->go(p), expect(a->stale, p, a->lines), a->go(p);
    p = fresh(), array_writes(p, FOUR), all(INVAL, p), a->go(p);
    p = fresh(), array_writes(p, FOUR), all(FLUSH, p), a->go(p);
    p = fresh(), array_writes(p, FOUR), all(CLEAN, p), a->go(p), expect(a->stale, p, a->lines);  // cleaning leaves the old line there
    p = fresh(), all(INVAL, p), array_writes(p, FOUR), a->go(p), expect(a->stale, p, a->lines);  // too early: a hart may fetch it again at any time
    p = fresh(), array_writes(p, FOUR), on_hart_1(a->go, p), expect(a->stale, p, a->lines);
  }
}
static void of_lines(void) {
  uint8_t *p;
  p = fresh(), sd(p), cbo(CLEAN, p + 63), array_reads(p, FOUR);                                  // any address in the line will do
  p = fresh(), sd(p), cbo(CLEAN, p + 64), array_reads(p, FOUR), expect(NPU_READ, p, 1);          // the next one will not
  p = fresh(), sd(p + 64), cbo(CLEAN, p + 63), array_reads(p, FOUR), expect(NPU_READ, p, 2);
  p = fresh(), sd(p), array_reads(p + 48, 1), expect(NPU_READ, p, 1);                            // other bytes of the same line
  p = fresh(), vsse(p), array_reads(p + 64, 8), expect(NPU_READ, p, 6), array_reads(p, FOUR), expect(NPU_READ, p, 9);
  p = fresh(), vsse(p), array_reads(p + 48, 2), expect(NPU_READ, p, 3), array_writes(p + 112, 2), expect(NPU_WRITE, p, 4);
  p = fresh(), array_writes(p + 64, 1), vlse(p), expect(READ, p, 2);
  p = fresh(), array_writes(p, FOUR), array_reads(p, FOUR);                                      // the memory has what the array wrote
  p = fresh(), array_writes(p, FOUR), cbo_zero(p), cbos[ZERO]++, lb_next(p), lb(p), expect(READ, p, 1);  // line 1 is new, line 0 is not
  p = fresh(), array_writes(p, FOUR), nothing(p), all(INVAL, p), nothing(p), array_reads(p, FOUR);
  p = fresh(), array_writes(p, FOUR), cbo(INVAL, p + LINE), vlse(p), expect(READ, p, 13);
  for (int i = 0; i < 20; i++) fresh();                                                          // more than one access of the DMA to the memory
  p = next - 20 * ROOM, sd(p), sd(p + 4096), array_reads(p, 20 * FOUR), expect(NPU_READ, p, 1), expect(NPU_READ, p + 4096, 1);
}

// Loads and stores of machine mode through a page table: the pages 0 and 1 at V are the pages 2 and 0 of `far`
#define V 0x40000000ul
static uint8_t far[3 * PAGE] __attribute__((aligned(4096)));
static void mapped(int on) {
  if (on) __asm__ volatile("csrs mstatus, %0" ::"r"(1ul << 17) : "memory");
  else __asm__ volatile("csrc mstatus, %0" ::"r"(1ul << 17) : "memory");
}
#define MAPPED(what) (mapped(1), (what), mapped(0))
static uint64_t entry(const void *p, uint32_t bits) { return (uintptr_t)p >> 12 << 10 | bits | 1; }
static void of_pages(void) {
  table[0][V >> 30] = entry(table[1], 0), table[1][0] = entry(table[2], 0);
  table[0][2] = entry((void *)0x80000000ul, 0xC6);                                               // the stack and all else stay where they are
  table[2][0] = entry(far + 2 * PAGE, 0xC6), table[2][1] = entry(far, 0xC6);                     // readable, writable, accessed, dirty
  csrw(pmpaddr0, ~0ul), csrw(pmpcfg0, 0x1F), csrw(satp, 8ul << 60 | (uintptr_t)table[0] >> 12);
  csrw(mstatus, (csrr(mstatus) & ~(3ul << 11)) | 1ul << 11);                                     // with MPRV: as supervisor mode
  fence();
  __asm__ volatile("sfence.vma" ::: "memory");
  uint8_t *v = (uint8_t *)V, *last = far + 3 * PAGE - ROOM;
#define READY() (cases++, all(FLUSH, far), all(FLUSH, last))
  READY(), MAPPED(sd(v + PAGE)), array_reads(far, FOUR), expect(NPU_READ, far, 1);
  READY(), MAPPED(sd(v + PAGE)), MAPPED(cbo(CLEAN, v + PAGE)), array_reads(far, FOUR);
  READY(), MAPPED(sd(v + PAGE)), cbo(CLEAN, far), array_reads(far, FOUR);
  READY(), sd(far), MAPPED(cbo(CLEAN, v + PAGE)), array_reads(far, FOUR);
  READY(), MAPPED(sc_d(v + PAGE)), array_reads(far, FOUR), expect(NPU_READ, far, 1);
  READY(), MAPPED(sd_over(v + PAGE - 64)), array_reads(far, FOUR), expect(NPU_READ, far, 1), array_reads(last, FOUR), expect(NPU_READ, last, 8);  // half in each page
  READY(), array_writes(far, FOUR), array_writes(last, FOUR), MAPPED(ld_over(v + PAGE - 64)), expect(READ, last, 8), expect(READ, far, 1);
  READY(), array_writes(far, FOUR), MAPPED(vlse(v + PAGE - 128)), expect(READ, far, 3);
}

void main(uint64_t hart) {
  csrw(mtvec, trap);
  __asm__ volatile("csrs mstatus, %0" ::"r"(1ul << 13 | 1ul << 9));  // floating point and vectors
  if (hart)
    for (;;) {
      void (*go)(uint8_t *) = ask;
      if (go) fence(), go(ask_at), fence(), ask = 0;
    }
  all(FLUSH, memory);
  push(0, 2 * DIM, LOAD);
  for (int i = 0; i < 2 * DIM * DIM; i += LINE) cbo(FLUSH, memory + i);
  transfer(IN, memory, 2 * DIM, IN_DONE), dma_in += 2 * DIM * DIM;
  push(DIM << 16, DIM, MATMUL | WLOAD);                              // so that there is something to store
  of_stores(), of_loads(), of_lines(), of_pages();
  if (next > memory + sizeof memory) puts_("no room\n");
  static const char *const names[] = { "cbo.inval", "cbo.clean", "cbo.flush", "cbo.zero" };
  puts_("total npu-read-bytes "), number(dma_in, 10), puts_("\ntotal npu-written-bytes "), number(dma_out, 10), putc_('\n');
  for (int i = 0; i < 4; i++) puts_("total "), puts_(names[i]), putc_(' '), number(cbos[i], 10), putc_('\n');
  puts_("cases "), number(cases, 10), puts_("\nDONE\n");
  *EXITER = 0x5555;
  for (;;) {}
}
