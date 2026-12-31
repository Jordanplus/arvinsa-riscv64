// The first and only process of the small boots of boot.py: prints /proc/cpuinfo and the kernel log, and powers off.
// Built for rv64i, so that it still runs when an extension is taken out of the hart; Ubuntu's own programs need all of RVA23.
#define MKDIRAT 34
#define MOUNT 40
#define OPENAT 56
#define READ 63
#define WRITE 64
#define SYSLOG 116
#define REBOOT 142
#define AT_FDCWD -100

static long sys(long n, long a, long b, long c, long d, long e)
{
  register long a0 asm("a0") = a, a1 asm("a1") = b, a2 asm("a2") = c, a3 asm("a3") = d, a4 asm("a4") = e, a7 asm("a7") = n;
  asm volatile("ecall" : "+r"(a0) : "r"(a1), "r"(a2), "r"(a3), "r"(a4), "r"(a7) : "memory");
  return a0;
}

void _start(void)
{
  static char buf[1 << 20];
  long fd, n;
  sys(SYSLOG, 8, 0, 1, 0, 0);  // console level 1: no kernel message may come in between
  sys(MKDIRAT, AT_FDCWD, (long)"/proc", 0555, 0, 0);
  sys(MOUNT, (long)"proc", (long)"/proc", (long)"proc", 0, 0);
  fd = sys(OPENAT, AT_FDCWD, (long)"/proc/cpuinfo", 0, 0, 0);
  while ((n = sys(READ, fd, (long)buf, sizeof buf, 0, 0)) > 0)
    sys(WRITE, 1, (long)buf, n, 0, 0);
  n = sys(SYSLOG, 3, (long)buf, sizeof buf, 0, 0);  // the whole log
  sys(WRITE, 1, (long)buf, n, 0, 0);
  sys(WRITE, 1, (long)"DONE\n", 5, 0, 0);
  sys(REBOOT, 0xfee1dead, 0x28121969, 0x4321fedc, 0, 0);  // power off
  for (;;) ;
}
