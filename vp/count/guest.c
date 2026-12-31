// The only program of the small Linux guest of check.py: makes cgroups, lets more processes than harts compete, says what it did.
enum { IOCTL = 29, MKNODAT = 33, MKDIRAT = 34, MOUNT = 40, OPENAT = 56, CLOSE = 57, PIPE2 = 59, READ = 63, WRITE = 64, NEWFSTATAT = 79, EXIT = 93, SETAFFINITY = 122, NANOSLEEP = 101, INIT_MODULE = 105, SYSLOG = 116, REBOOT = 142, PRCTL = 167,
       GETPID = 172, CLONE = 220, MPROTECT = 226, PERF_EVENT_OPEN = 241, WAIT4 = 260 };
#define HERE -100

long work(long rounds, long calls, long pages, char *area, const char *name);
typedef long phase(long rounds, long calls, long pages, char *area);
phase phase1, phase3, phase5, phase7, phase9, phase11, phase13, phase15;
long thread(char *stack, long k);
void mix(long rounds, char *area, char *fresh);
void strange(void);
long run(long vcpu);
extern char vm[], vm_end[], module[], module_end[];
#define MARK(n) asm volatile("slti zero, zero, %0" :: "i"(n) : "memory")  // phase n begins, for all harts

static long sys(long n, long a, long b, long c, long d, long e)
{
  register long a0 asm("a0") = a, a1 asm("a1") = b, a2 asm("a2") = c, a3 asm("a3") = d, a4 asm("a4") = e, a7 asm("a7") = n;
  asm volatile("ecall" : "+r"(a0) : "r"(a1), "r"(a2), "r"(a3), "r"(a4), "r"(a7) : "memory");
  return a0;
}

static void put(const char *s)
{
  long n = 0;
  while (s[n]) n++;
  sys(WRITE, 1, (long)s, n, 0, 0);
}

static void number(long v)
{
  char s[24], *p = s + 23;
  *p = 0;
  do *--p = '0' + v % 10; while (v /= 10);
  put(" "), put(p);
}

static void die(const char *what)
{
  put("BROKEN "), put(what), put("\n");
  sys(REBOOT, 0xfee1dead, 0x28121969, 0x4321fedc, 0, 0);
}

static void set(const char *file, const char *text)
{
  long fd = sys(OPENAT, HERE, (long)file, 1, 0, 0), n = 0;
  while (text[n]) n++;
  if (fd < 0 || sys(WRITE, fd, (long)text, n, 0, 0) != n) die(file);
  sys(CLOSE, fd, 0, 0, 0, 0);
}

static void group(const char *path)
{
  static long st[16];
  if (sys(MKDIRAT, HERE, (long)path, 0755, 0, 0) || sys(NEWFSTATAT, HERE, (long)path, (long)st, 0, 0)) die(path);
  put("CGROUP "), put(path), number(st[1]), put("\n");
}

static void on(long hart)
{
  long mask = 1L << hart;
  if (sys(SETAFFINITY, 0, sizeof mask, (long)&mask, 0, 0)) die("affinity");
}

static char area[1024 * 4096] __attribute__((aligned(4096)));

static void name(const char *s)
{
  sys(PRCTL, 15, (long)s, 0, 0, 0);
}

static void ms(long n)
{
  long t[2] = {0, n * 1000000};
  sys(NANOSLEEP, (long)t, 0, 0, 0, 0);
}

static long finished, question, answer;

static void until(long *p, long v)
{
  while (__atomic_load_n(p, __ATOMIC_SEQ_CST) != v) asm volatile(".word 0x0100000f");  // pause
}

__attribute__((used)) void spinner(long k)
{
  if (k == THREADS) {  // the one that answers
    for (long i = 1; i <= FLUSHES; i++) until(&question, i), __atomic_store_n(&answer, i, __ATOMIC_SEQ_CST);
    sys(EXIT, 0, 0, 0, 0, 0);
  }
  static char names[THREADS][4];
  names[k][0] = 't', names[k][1] = '0', names[k][2] = '0' + k;
  work(ROUNDS + 1000 * k, 10 + k, 1, area + 4096 * (100 + k), names[k]);
  __atomic_fetch_add(&finished, 1, __ATOMIC_SEQ_CST);
  sys(EXIT, 0, 0, 0, 0, 0);
}

// A process with threads on other harts changes the access to a page. The kernel interrupts these harts and waits for their answer.
static void threads(void)
{
  static char stack[THREADS + 1][4096] __attribute__((aligned(16)));
  set("/cg/b/cgroup.procs", "0");
  put("THREADS"), number(sys(GETPID, 0, 0, 0, 0, 0)), put("\n");
  for (long k = 0; k < THREADS; k++) {
    on(k + 1);  // the thread inherits it
    if (thread(stack[k + 1], k) < 0) die("thread");
  }
  on(0);
  ms(1);
  name("flush");
  for (int i = 0; i < FLUSHES; i++) {
    area[0] = 1;
    if (sys(MPROTECT, (long)area, 4096, 1, 0, 0) || sys(MPROTECT, (long)area, 4096, 3, 0, 0)) die("mprotect");
  }
  name("-");
  while (__atomic_load_n(&finished, __ATOMIC_SEQ_CST) < THREADS) ms(1);
  // the same in user mode, with the other instruction that waits: ask a thread on another hart, and wait for its answer
  on(1);
  if (thread(stack[THREADS + 1], THREADS) < 0) die("thread");
  on(0);
  ms(1);
  name("ask");
  for (long i = 1; i <= FLUSHES; i++) __atomic_store_n(&question, i, __ATOMIC_SEQ_CST), until(&answer, i);
  name("-");
}

static long instret(void)
{
  long n;
  asm volatile("rdinstret %0" : "=r"(n) :: "memory");
  return n;
}

// A writer and a reader of 64 KiB on the same hart. First one process does both, and instret says what a write and a read cost.
// Then a child reads: it waits in the kernel, and copies the data after the switch, before it is back in user mode.
static void pass_on(void)
{
  int data[2], ack[2];
  long write = 0, read = 0, a, b, c;
  if (sys(PIPE2, (long)data, 0, 0, 0, 0) || sys(PIPE2, (long)ack, 0, 0, 0, 0)) die("pipe");
  for (int i = -1; i < PASSES; i++) {  // -1: the first time the pipe has no memory yet
    a = instret();
    if (sys(WRITE, data[1], (long)area, 65536, 0, 0) != 65536) die("write");
    b = instret();
    if (sys(READ, data[0], (long)area, 65536, 0, 0) != 65536) die("read");
    c = instret();
    if (i >= 0) write += b - a, read += c - b;
  }
  long pid = sys(CLONE, 17, 0, 0, 0, 0);
  set(pid ? "/cg/a/cgroup.procs" : "/cg/b/cgroup.procs", "0");
  name(pid ? "writer" : "reader");
  for (int i = 0; i < PASSES; i++) {
    if (pid && sys(WRITE, data[1], (long)area, 65536, 0, 0) != 65536) die("write");
    if (sys(READ, pid ? ack[0] : data[0], (long)area, 65536, 0, 0) != (pid ? 1 : 65536)) die("read");
    if (!pid) sys(WRITE, ack[1], (long)area, 1, 0, 0);
  }
  name("-");
  if (!pid) sys(EXIT, 0, 0, 0, 0, 0);
  sys(WAIT4, pid, 0, 0, 0, 0);
  put("PASSES"), number(write), number(read), put("\n");
}

// The pages that phase 15 has written lose their accessed bit, and are read once each.
static void marks(void)
{
  set("/proc/self/clear_refs", "1");
  MARK(21);
  for (long i = 0; i < PAGES; i++) *(volatile char *)(area + 4096 * (100 + i));
  MARK(22);
}

// A virtual machine, while another process of the same hart is in between.
static void machine(void)
{
  if (sys(INIT_MODULE, (long)module, module_end - module, (long)"", 0, 0)) die("kvm.ko");
  sys(MKNODAT, HERE, (long)"/kvm", 020600, 10 << 8 | 232, 0);
  struct { int slot, flags; long at, size, here; } memory = {0, 0, (long)vm, vm_end - vm, (long)vm};
  long pc = (long)vm, set_pc[2] = {0x8030000002000000, (long)&pc};
  long kvm = sys(OPENAT, HERE, (long)"/kvm", 2, 0, 0), m = sys(IOCTL, kvm, 0xae01, 0, 0, 0), cpu = sys(IOCTL, m, 0xae41, 0, 0, 0);
  if (kvm < 0 || m < 0 || cpu < 0 || sys(IOCTL, m, 0x4020ae46, (long)&memory, 0, 0) || sys(IOCTL, cpu, 0x4010aeac, (long)set_pc, 0, 0)) die("kvm");
  int ready[2];
  char c = 0;
  if (sys(PIPE2, (long)ready, 0, 0, 0, 0)) die("pipe");
  long pid = sys(CLONE, 17, 0, 0, 0, 0);
  if (!pid) {
    set("/cg/b/cgroup.procs", "0");  // can take longer than the machine runs
    sys(WRITE, ready[1], (long)&c, 1, 0, 0);
    work(30 * ROUNDS, 1, 1, area, "rival");
    sys(EXIT, 0, 0, 0, 0, 0);
  }
  put("VMM"), number(sys(GETPID, 0, 0, 0, 0, 0)), put("\n");
  sys(READ, ready[0], (long)&c, 1, 0, 0);  // the other process is at work now, with much more to do than it gets done until the machine stops
  name("vmm");
  long n = run(cpu);
  name("-");
  sys(WAIT4, pid, 0, 0, 0, 0);
  put("MACHINE"), number(n), put("\n");
}

// One process alone on a hart, and what the counter instret of the hart says about its phases.
static void alone(void)
{
  set("/cg/a/sub/cgroup.procs", "0");
  // rdinstret needs a permission, and a counter that runs: perf keeps instret stopped unless somebody counts instructions
  static int attr[32] = {0, 128, 1};  // type hardware, size, config instructions; all processes on this hart, all privileges
  set("/proc/sys/kernel/perf_user_access", "2");
  if (sys(PERF_EVENT_OPEN, (long)attr, -1, HART, -1, 0) < 0) die("perf");
  on(HART);
  put("\nALONE"), number(sys(GETPID, 0, 0, 0, 0, 0)), put("\n");
  name("alone");
  // The short ones are over before the next timer interrupt, if they are lucky. The long ones get some: 7 and 13 in user mode, 9 and
  // 11 in the kernel. 15 has page faults.
  put("INSTRET 1"), number(phase1(1, CALLS, 0, 0)), put("\n");
  put("INSTRET 3"), number(phase3(1, CALLS, 0, 0)), put("\n");
  put("INSTRET 5"), number(phase5(1, CALLS, 0, 0)), put("\n");
  put("INSTRET 7"), number(phase7(ROUNDS, CALLS, 0, 0)), put("\n");
  put("INSTRET 9"), number(phase9(1, MORE * CALLS, 0, 0)), put("\n");
  put("INSTRET 11"), number(phase11(1, MORE * CALLS, 0, 0)), put("\n");
  put("INSTRET 13"), number(phase13(ROUNDS, CALLS, 0, 0)), put("\n");
  put("INSTRET 15"), number(phase15(1, 1, PAGES, area + 4096 * 100)), put("\n");
  MARK(17);
  ms(20);
  MARK(18);
  name("-");
  marks();
  pass_on();
  machine();
}

static void child(void (*f)(void), int status)
{
  int st = -1;
  long pid = sys(CLONE, 17, 0, 0, 0, 0);
  if (!pid) f(), sys(EXIT, 0, 0, 0, 0, 0);
  if (sys(WAIT4, pid, (long)&st, 0, 0, 0) != pid || st != status) die("child");
}

static void mixed(void)
{
  static char here[4096] __attribute__((aligned(4096))), fresh[(MIXES + 1) * 4096] __attribute__((aligned(4096)));
  mix(MIXES, here, fresh);
}

static void odd(void)
{
  name("a\nb");
  asm volatile("sret");
}

int main(void)
{
  static char job[] = "w00";
  sys(SYSLOG, 8, 0, 1, 0, 0);  // no kernel message in between
  sys(MKDIRAT, HERE, (long)"/proc", 0555, 0, 0);
  sys(MKDIRAT, HERE, (long)"/cg", 0555, 0, 0);
  if (sys(MOUNT, (long)"proc", (long)"/proc", (long)"proc", 0, 0) || sys(MOUNT, (long)"cg", (long)"/cg", (long)"cgroup2", 0, 0)) die("mount");
  group("/cg/a"), group("/cg/b"), group("/cg/a/sub");
  MARK(20);
  for (int i = 0; i < JOBS; i++) {
    long pid = sys(CLONE, 17, 0, 0, 0, 0);
    if (pid) continue;
    job[1] = '0' + i / 10, job[2] = '0' + i % 10;
    set(i % 3 == 0 ? "/cg/a/cgroup.procs" : i % 3 == 1 ? "/cg/b/cgroup.procs" : "/cg/a/sub/cgroup.procs", "0");
    work(ROUNDS + 1000 * i, 100 + i, 500 + i, area, job);
    set(i % 3 == 1 ? "/cg/a/cgroup.procs" : "/cg/b/cgroup.procs", "0");  // and once more, now in another one
    job[0] = 'x';
    work(ROUNDS / 2 + i, 1 + i, 1, area, job);
    sys(EXIT, 0, 0, 0, 0, 0);
  }
  for (int i = 0; i < JOBS; i++) {
    int st = 1;
    if (sys(WAIT4, -1, (long)&st, 0, 0, 0) < 0 || st) die("job");
  }
  child(threads, 0);
  child(odd, 4);  // killed by SIGILL; the firmware says something without a line feed
  child(strange, 4);
  child(alone, 0);
  child(mixed, 0);
  long fd = sys(OPENAT, HERE, (long)"/proc/interrupts", 0, 0, 0), n = sys(READ, fd, (long)area, sizeof area, 0, 0);  // the timer is in the first part
  MARK(99);  // the interrupts from here on are not in that part
  do sys(WRITE, 1, (long)area, n, 0, 0); while ((n = sys(READ, fd, (long)area, sizeof area, 0, 0)) > 0);
  put("\nDONE\n");
  sys(REBOOT, 0xfee1dead, 0x28121969, 0x4321fedc, 0, 0);
  for (;;) ;
}

asm(".globl _start\n_start: .option push\n .option norelax\n la gp, __global_pointer$\n .option pop\n j main");
