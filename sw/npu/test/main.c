// The test of the driver: the only program of a small Linux. Loads npu.ko, then one process for each array replays the test vectors
// of the unit (open-npu) through /dev/npuN, all at the same time. check_driver.py has made jobs of the vectors and put them into
// /jobs; the expected bytes are the same that the bare-metal program compares with (platform/npu_test).
#include "npu.h"

typedef __u8 u8;
typedef __u32 u32;
typedef __u64 u64;

struct test { u32 name, segments, count; };                          // offsets from the start of the file
struct segment { u32 jobs, count, in, out; };                        // from open() to close(); bytes of memory for the two streams
struct job { u32 commands, n_commands, in, n_in, out, n_out, data, want; };
struct unit { u32 dim, tests, count; };
struct header { u32 units; struct unit unit[8]; };
struct result { u64 checks; u32 bad, where; long got, want; };
struct report { u64 begin, end; u32 ran; struct result result[256]; };

enum { IOCTL = 29, MKDIRAT = 34, MOUNT = 40, OPENAT = 56, CLOSE = 57, LSEEK = 62, READ = 63, WRITE = 64, EXIT = 93, CLOCK_GETTIME = 113,
       REBOOT = 142, MUNMAP = 215, CLONE = 220, MMAP = 222, WAIT4 = 260, FINIT_MODULE = 273 };
enum { ENOMEM = 12, EFAULT = 14, EBUSY = 16, EINVAL = 22, ENOTTY = 25 };
#define PAGE 4096ul

static long sys(long n, long a, long b, long c, long d, long e, long f) {
  register long a0 __asm__("a0") = a, a1 __asm__("a1") = b, a2 __asm__("a2") = c, a3 __asm__("a3") = d, a4 __asm__("a4") = e, a5 __asm__("a5") = f, a7 __asm__("a7") = n;
  __asm__ volatile("ecall" : "+r"(a0) : "r"(a1), "r"(a2), "r"(a3), "r"(a4), "r"(a5), "r"(a7) : "memory");
  return a0;
}
#define ioctl(fd, cmd, p) sys(IOCTL, fd, cmd, (long)(p), 0, 0, 0)
#define open(name) sys(OPENAT, -100, (long)(name), 2, 0, 0, 0)
#define close(fd) sys(CLOSE, fd, 0, 0, 0, 0, 0)
#define map(size, flags, fd, offset) sys(MMAP, 0, size, 3, flags, fd, offset)   // readable and writable
enum { SHARED = 1, PRIVATE = 2, ANONYMOUS = 0x20 };

static char line[1 << 16];
static u32 used;
static void flush(void) { for (u32 i = 0; i < used;) i += sys(WRITE, 1, (long)line + i, used - i, 0, 0, 0); used = 0; }
static void puts_(const char *s) { while (*s) line[used++] = *s++; }
static void number(long v) {
  char b[24], *p = b + 23;
  u64 u = v < 0 ? -v : v;
  *p = 0;
  do *--p = '0' + u % 10; while (u /= 10);
  if (v < 0) *--p = '-';
  puts_(p);
}
static void die(const char *what, long code) {
  puts_("broken: "), puts_(what), puts_(" "), number(code), puts_("\n"), flush();
  sys(REBOOT, 0xfee1dead, 672274793, 0x4321FEDC, 0, 0, 0);
  sys(EXIT, 1, 0, 0, 0, 0, 0);
}
static u64 now(void) { u64 t[2]; sys(CLOCK_GETTIME, 1, (long)t, 0, 0, 0, 0); return t[0] * 1000000000 + t[1]; }
void *memcpy(void *to, const void *from, unsigned long n) { for (unsigned long i = 0; i < n; i++) ((u8 *)to)[i] = ((const u8 *)from)[i]; return to; }
void *memset(void *to, int v, unsigned long n) { for (unsigned long i = 0; i < n; i++) ((u8 *)to)[i] = v; return to; }

static void check(struct result *r, u32 where, long got, long want) {
  r->checks++;
  if (got == want || r->bad++) return;
  r->where = where, r->got = got, r->want = want;
}

struct memory { u64 offset; u8 *at; u64 size; };
static struct memory get(int fd, u64 size) {
  struct npu_alloc a = { .size = (size + (size == 0) + PAGE - 1) & -PAGE };
  long e = ioctl(fd, NPU_ALLOC, &a);
  if (e) die("NPU_ALLOC", e);
  struct memory m = { a.offset, (u8 *)map(a.size, SHARED, fd, a.offset), a.size };
  if ((long)m.at < 0 && (long)m.at > -4096) die("mmap", (long)m.at);
  return m;
}

static const char *file;
static int replay(const char *dev, struct result *r, const struct test *t, u32 dim) {
  const struct segment *s = (struct segment *)(file + t->segments);
  u32 n = 0;                                                         // counts the jobs, to say where it went wrong
  for (const struct segment *end = s + t->count; s < end; s++) {
    long fd = open(dev);
    if (fd < 0) { check(r, n, fd, 0); return -1; }
    struct memory in = get(fd, s->in), out = get(fd, s->out);
    const struct job *j = (struct job *)(file + s->jobs);
    for (const struct job *last = j + s->count; j < last; j++, n++) {
      struct npu_piece *pi = (struct npu_piece *)(file + j->in), *po = (struct npu_piece *)(file + j->out);  // the file is a private copy
      const u8 *data = (u8 *)file + j->data, *want = (u8 *)file + j->want;
      for (u32 i = 0; i < j->n_in; i++) {
        memcpy(in.at + pi[i].offset, data, (u64)pi[i].beats * dim);
        data += (u64)pi[i].beats * dim, pi[i].offset += in.offset;
      }
      for (u32 i = 0; i < j->n_out; i++) {
        const u64 bytes = (u64)po[i].beats * dim;
        u8 *to = out.at + po[i].offset;
        for (u64 k = 0; k < bytes; k++) to[k] = ~want[k];
        for (u32 k = 0; k < dim; k++) to[bytes + k] = 0xA5;
        want += bytes, po[i].offset += out.offset;
      }
      const struct npu_job job = { (u64)(file + j->commands), (u64)pi, (u64)po, j->n_commands, j->n_in, j->n_out, 0 };
      long e = ioctl(fd, NPU_RUN, &job);
      if (e) { check(r, n, e, 0); return -1; }                       // nothing that follows would say more
      want = (u8 *)file + j->want;
      for (u32 i = 0; i < j->n_out; i++) {
        const u64 bytes = (u64)po[i].beats * dim;
        const u8 *to = out.at + (po[i].offset - out.offset);
        for (u64 k = 0; k < bytes; k++) check(r, n, to[k], want[k]);
        for (u32 k = 0; k < dim; k++) check(r, n, to[bytes + k], 0xA5);
        want += bytes;
      }
    }
    sys(MUNMAP, (long)in.at, in.size, 0, 0, 0, 0), sys(MUNMAP, (long)out.at, out.size, 0, 0, 0, 0);
    close(fd);
  }
  return 0;
}

// What the vectors do not reach: what the driver refuses, and that the array still works after it.
static void driver(const char *dev, struct result *r, u32 dim, long trouble) {
#define IS(got, want) check(r, __LINE__, got, want)
#define RUN(j) ioctl(fd, NPU_RUN, &(j))
  enum { LOAD = 1, MATMUL = 2, WLOAD = 4, ACCUM = 8, STORE = 3 };
  const u32 sp = 128 * dim, acc = 16 * dim;
  int fd = open(dev);
  IS(fd >= 0, 1);
  IS(open(dev), -EBUSY);
  struct npu_info info;
  IS(ioctl(fd, NPU_INFO, &info), 0), IS(info.dim, dim), IS(info.sp_rows, sp), IS(info.acc_rows, acc);
  IS(ioctl(fd, _IO('N', 3), 0), -ENOTTY), IS(ioctl(fd, NPU_INFO, 8), -EFAULT);
  struct npu_alloc none = { 0, 0 }, huge = { 1ul << 40, 0 };
  IS(ioctl(fd, NPU_ALLOC, &none), -EINVAL), IS(ioctl(fd, NPU_ALLOC, &huge), -EINVAL);
  huge.size = 1ul << 31;                                             // more than there is
  IS(ioctl(fd, NPU_ALLOC, &huge), -ENOMEM);
  struct memory a = get(fd, (sp + 2 * dim) * dim), b = get(fd, (acc + dim) * dim);  // room for what is refused below
  IS(map(PAGE, PRIVATE, fd, a.offset), -EINVAL);
  IS(map(a.size + PAGE, SHARED, fd, a.offset), -EINVAL), IS(map(PAGE, SHARED, fd, b.offset + b.size), -EINVAL);
  u32 dirty = 0;
  for (u64 i = 0; i < a.size; i++) dirty |= a.at[i];
  for (u64 i = 0; i < b.size; i++) dirty |= b.at[i];
  IS(dirty, 0);                                                      // nothing of the one before

  // identity times numbers
  for (u32 i = 0; i < dim; i++) for (u32 k = 0; k < dim; k++) a.at[i * dim + k] = i == k, a.at[(dim + i) * dim + k] = i * 7 + k * 13 + 1;
  struct npu_command c[4] = { { 0, 0, (2 * dim) << 16 | LOAD }, { dim, 0, dim << 16 | WLOAD | MATMUL }, { 0, 0, dim << 16 | STORE } };
  struct npu_piece in[2] = { { a.offset, 2 * dim, 0 } }, out[2] = { { b.offset, dim, 0 } };
  const struct npu_job good = { (u64)c, (u64)in, (u64)out, 3, 1, 1, 0 };
  const struct npu_job store = { (u64)(c + 2), 0, (u64)out, 1, 0, 1, 0 };
  const struct npu_command keep = c[1], keep2 = c[2];
  const struct npu_piece in0 = in[0], out0 = out[0];
#define WITH(change) ({ struct npu_job j = good; change; long e_ = RUN(j); c[1] = keep, c[2] = keep2, in[0] = in0, out[0] = out0; e_; })
  // not one of them may reach the array
  IS(WITH(c[1].push &= ~WLOAD), -EINVAL);                            // no weights yet
  IS(WITH(c[1].sp = 2 * dim), -EINVAL), IS(WITH(c[1].sp = dim | (dim + 1) << 16), -EINVAL);  // rows that nobody has written
  IS(WITH(c[1].push |= ACCUM), -EINVAL), IS(WITH(c[2].acc = 1), -EINVAL);
  IS(WITH(j.n_commands = 0), -EINVAL), IS(WITH(j.commands = 8), -EFAULT), IS(WITH(j.in = 8), -EFAULT), IS(WITH(j.out = 8), -EFAULT);
  IS(WITH(in[0].beats--), -EINVAL), IS(WITH(in[0].beats++), -EINVAL), IS(WITH(out[0].beats--), -EINVAL), IS(WITH(out[0].beats++), -EINVAL);
  IS(WITH(in[0].kept = 2 * dim + 1), -EINVAL), IS(WITH(out[0].kept = dim + 1), -EINVAL), IS(WITH(in[0].beats = 0), -EINVAL), IS(WITH(j.n_in = 0), -EINVAL), IS(WITH(j.n_out = 0), -EINVAL);
  IS(WITH(out[0].offset = a.offset + a.size - dim), -EINVAL);        // from one buffer into the next
  IS(WITH(out[0].offset = b.offset + b.size), -EINVAL), IS(WITH(out[0].offset = ~0ul - dim), -EINVAL);
  IS(WITH(c[1].push &= ~WLOAD), -EINVAL), IS(RUN(store), -EINVAL);   // what was refused has left no weights and no rows
  for (u32 i = 0; i < dim * dim; i++) dirty |= b.at[i];
  IS(dirty, 0);
  if (trouble) IS(RUN(good), trouble), IS(WITH(c[1].push &= ~WLOAD), -EINVAL), IS(RUN(store), -EINVAL);
  if (trouble) for (u32 i = 0; i < dim * dim; i++) (void)*(volatile u8 *)&b.at[i];  // anything may be there, but no old cache line: platform-coherence
  IS(RUN(good), 0);
  for (u32 i = 0; i < dim * dim; i++) IS(b.at[i], (u8)(i / dim * 7 + i % dim * 13 + 1));
  // now every row that these jobs read is written and there are weights, so that only one thing is wrong with each
  static const u32 bad[] = { 1 << 16, LOAD, MATMUL | WLOAD, STORE };  // no command, and 0 rows
  for (u32 i = 0; i < sizeof bad / sizeof *bad; i++) IS(WITH(c[1].push = bad[i]), -EINVAL);
  IS(WITH((c[1].sp = 0, c[1].push = (dim + 1) << 16 | WLOAD | MATMUL)), -EINVAL);
  IS(WITH(c[1].sp = sp - dim + 1), -EINVAL), IS(WITH(c[1].sp = (sp - dim + 1) << 16), -EINVAL), IS(WITH(c[1].acc = acc - dim + 1), -EINVAL);
  IS(WITH((c[1].sp = 1, c[1].push = sp << 16 | LOAD, in[0].beats += sp)), -EINVAL);
  IS(WITH((c[1].acc = 1, c[1].push = acc << 16 | STORE, out[0].beats += acc)), -EINVAL);
  IS(WITH(c[1].push &= ~WLOAD), 0), IS(WITH(c[1].push |= ACCUM), 0), IS(RUN(store), 0);  // now it has
  IS(WITH((in[0].kept = 2 * dim, out[0].kept = dim)), 0);            // nothing written since the last job: nothing to clean
  for (u32 i = dim * dim; i < 2 * dim * dim; i++) *(volatile u8 *)&a.at[i] += 1;
  IS(WITH(in[0].kept = dim), 0);                                     // only the second half is written
  for (u32 i = 0; i < dim * dim; i++) IS(b.at[i], (u8)(i / dim * 7 + i % dim * 13 + 2));
  for (u32 i = dim * dim / 2; i < dim * dim; i++) *(volatile u8 *)&b.at[i] = 0;
  IS(WITH((in[0].kept = 2 * dim, out[0].kept = dim / 2)), 0);        // the same for the output: its old second half must not come back
  for (u32 i = 0; i < dim * dim; i++) IS(b.at[i], (u8)(i / dim * 7 + i % dim * 13 + 2));
  // a new user finds an array and memory without anything of the old one
  sys(MUNMAP, (long)a.at, a.size, 0, 0, 0, 0), close(fd);
  IS(open(dev), -EBUSY);                                             // the memory is still mapped
  sys(MUNMAP, (long)b.at, b.size, 0, 0, 0, 0);
  fd = open(dev);
  IS(fd >= 0, 1);
  const u64 at = b.offset;
  a = get(fd, a.size), b = get(fd, b.size);
  IS(a.offset, 0), IS(b.offset, at);                                 // so that the same job can be given again
  for (u64 i = 0; i < a.size; i++) dirty |= a.at[i];
  for (u64 i = 0; i < b.size; i++) dirty |= b.at[i];
  IS(dirty, 0);
  IS(RUN(store), -EINVAL), IS(WITH(c[1].push &= ~WLOAD), -EINVAL);
  IS(WITH((in[0].kept = 2 * dim, out[0].kept = dim)), 0), IS(RUN(good), 0);  // new memory is clean, whoever had it before
  sys(MUNMAP, (long)a.at, a.size, 0, 0, 0, 0), sys(MUNMAP, (long)b.at, b.size, 0, 0, 0, 0), close(fd);
}

static void copy_out(const char *name) {
  long fd = sys(OPENAT, -100, (long)name, 0, 0, 0, 0), n;
  while ((n = sys(READ, fd, (long)line, sizeof line, 0, 0, 0)) > 0) used = n, flush();
  close(fd);
}

void main(long *stack) {                                              // argc, argv: what is behind "--" for the kernel
  long trouble = 0;                                                  // what the first job has to end with, as a positive number
  if (stack[0] > 1) for (const char *s = (char *)stack[2]; *s >= '0' && *s <= '9'; s++) trouble = trouble * 10 + *s - '0';
  sys(MKDIRAT, -100, (long)"/dev", 0755, 0, 0, 0), sys(MKDIRAT, -100, (long)"/proc", 0755, 0, 0, 0);
  long e = sys(MOUNT, (long)"d", (long)"/dev", (long)"devtmpfs", 0, 0, 0);
  if (e && e != -EBUSY) die("devtmpfs", e);
  if ((e = sys(MOUNT, (long)"p", (long)"/proc", (long)"proc", 0, 0, 0))) die("proc", e);
  long fd = sys(OPENAT, -100, (long)"/npu.ko", 0, 0, 0, 0);
  if ((e = sys(FINIT_MODULE, fd, (long)"", 0, 0, 0, 0))) die("npu.ko", e);
  close(fd);
  fd = sys(OPENAT, -100, (long)"/jobs", 0, 0, 0, 0);
  const long size = sys(LSEEK, fd, 0, 2, 0, 0, 0);
  file = (char *)map(size, PRIVATE, fd, 0);
  if ((long)file < 0 && (long)file > -4096) die("jobs", (long)file);
  const struct header *all = (struct header *)file;
  const u32 units = all->units;
  struct report *reports = (struct report *)map(units * sizeof *reports, SHARED | ANONYMOUS, -1, 0);
  char dev[] = "/dev/npu0";
  for (u32 u = 0; u < units; u++) {
    long pid = sys(CLONE, 17, 0, 0, 0, 0, 0);
    if (pid < 0) die("clone", pid);
    if (pid) continue;
    struct report *p = &reports[u];
    const struct unit *n = &all->unit[u];
    dev[8] = '0' + u;
    driver(dev, &p->result[0], n->dim, -trouble);
    p->begin = now();
    for (int bad = 0; p->ran < n->count && !bad; p->ran++) bad = replay(dev, &p->result[1 + p->ran], (struct test *)(file + n->tests) + p->ran, n->dim);
    p->end = now();
    sys(EXIT, 0, 0, 0, 0, 0, 0);
  }
  for (u32 u = 0; u < units; u++) sys(WAIT4, -1, 0, 0, 0, 0, 0);
  for (u32 u = 0; u < units; u++) {
    const struct test *t = (struct test *)(file + all->unit[u].tests);
    for (u32 i = 0; i <= reports[u].ran; i++) {
      const struct result *r = &reports[u].result[i];
      puts_("CASE "), number(u), puts_(" "), puts_(i ? file + t[i - 1].name : "driver");
      if (r->bad) puts_(i ? " bad job " : " bad line "), number(r->where), puts_(" got "), number(r->got), puts_(" want "), number(r->want), puts_(", "), number(r->bad), puts_(" in all\n");
      else puts_(" ok "), number(r->checks), puts_("\n");
      flush();
    }
    puts_("UNIT "), number(u), puts_(" from "), number(reports[u].begin), puts_(" to "), number(reports[u].end), puts_("\n"), flush();
  }
  copy_out("/proc/interrupts");
  puts_("DONE\n"), flush();
  sys(REBOOT, 0xfee1dead, 672274793, 0x4321FEDC, 0, 0, 0);
}
