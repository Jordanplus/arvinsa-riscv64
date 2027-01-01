// For the reference of platform/check_agent.py: main.c as a program of this Mac, without an array. The calls of Linux that serve() makes, by the
// numbers of linux.h. The float32 is bit by bit that of the platform only if the compiler joins the same products and sums (fused): GCC does, Clang does not.
#include <errno.h>
#include <fcntl.h>
#include <stdlib.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>
#include "../matmul.h"
#undef PRIVATE

long sys(long n, long a, long b, long c, long d, long e, long f) {
  long r = -1;
  switch (n) {
    case OPENAT: r = open((const char *)b, O_RDONLY); break;
    case LSEEK: r = lseek(a, b, c); break;
    case READ: r = read(a, (void *)b, c); break;
    case WRITE: r = write(a, (const void *)b, c); break;
    case GETPID: r = getpid(); break;
    case MMAP: r = (long)mmap(0, b, PROT_READ | PROT_WRITE, MAP_PRIVATE | (d & ANONYMOUS ? MAP_ANON : 0), e, f); break;
    case CLOCK_GETTIME: { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); ((long *)b)[0] = t.tv_sec, ((long *)b)[1] = t.tv_nsec; return 0; }
    case EXIT: exit(a);
    default: errno = ENOSYS;
  }
  return r == -1 ? -errno : r;
}

u64 npu_jobs, npu_commands, npu_in, npu_out;
static void none(void) { die("no array here", 0); }
void npu_open(void) { none(); }
void npu_weights(u64 bytes, u64 fixed) { (void)bytes, (void)fixed, none(); }
u64 npu_bytes(struct matrix *x) { (void)x, none(); return 0; }
void npu_pack(struct matrix *x, u32 out0, u32 outs, u32 in0, u32 ins) { (void)x, (void)out0, (void)outs, (void)in0, (void)ins, none(); }
void npu_matmul(const s8 *a, u32 rows, struct matrix *x, s32 *r) { (void)a, (void)rows, (void)x, (void)r, none(); }
