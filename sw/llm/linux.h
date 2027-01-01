// What the runtime needs of Linux, without a C library: the toolchain is the one for bare metal.
#ifndef LINUX_H
#define LINUX_H
typedef signed char s8;
typedef unsigned char u8;
typedef int s32;
typedef unsigned u32;
typedef unsigned long u64;

#ifdef __riscv
static inline long sys(long n, long a, long b, long c, long d, long e, long f) {
  register long a0 __asm__("a0") = a, a1 __asm__("a1") = b, a2 __asm__("a2") = c, a3 __asm__("a3") = d, a4 __asm__("a4") = e, a5 __asm__("a5") = f, a7 __asm__("a7") = n;
  __asm__ volatile("ecall" : "+r"(a0) : "r"(a1), "r"(a2), "r"(a3), "r"(a4), "r"(a5), "r"(a7) : "memory");
  return a0;
}
#else  // host/host.c
long sys(long n, long a, long b, long c, long d, long e, long f);
#endif
enum { IOCTL = 29, MKDIRAT = 34, MOUNT = 40, OPENAT = 56, LSEEK = 62, READ = 63, WRITE = 64, EXIT = 93, CLOCK_GETTIME = 113, SCHED_SETAFFINITY = 122, REBOOT = 142, GETRUSAGE = 165, GETPID = 172, MMAP = 222, FINIT_MODULE = 273 };
enum { SHARED = 1, PRIVATE = 2, ANONYMOUS = 0x20 };
#define PAGE 4096ul

// Marks for the plugins that count (platform/traffic.c, vp/count/count.c). The instructions do nothing.
#ifdef __riscv
#define PHASE(n) ({ __asm__ volatile("slti zero, zero, %0" ::"i"(n) : "memory"); })             // from here on
#define REGION(p, bytes, n) ({ register u64 a0 __asm__("a0") = (u64)(p), a1 __asm__("a1") = (bytes); \
  __asm__ volatile("slti zero, a0, %2" ::"r"(a0), "r"(a1), "i"(n) : "memory"); })               // what this memory is for
#else
#define PHASE(n) ((void)0)
#define REGION(p, bytes, n) ((void)0)
#endif
enum { LOADING = 1, PROMPT = 2, ANSWER = 3, CHOOSING = 4 };          // phases; 0: before and after
enum { INPUTS = 1, OUTPUTS = 2, WEIGHTS = 3, CACHE = 4 };            // regions; the cache is that of the keys and values
#define PART __attribute__((noinline))                               // a function that is counted on its own

void say(const char *text, long number);                             // "text number\n" on the console
__attribute__((noreturn)) void die(const char *what, long code);
void *map(u64 size, int flags, int fd, u64 offset);                  // for reading and writing; ends the program when it fails
void *memory(u64 size);                                              // of zeros
int open_(const char *name, int flags);
u64 now(void);                                                       // ns
#endif
