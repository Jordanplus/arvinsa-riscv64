// R[m][g][n] = sum over the inputs k of group g of A[m][k] * W[n][k], all exact in INT32.
#ifndef MATMUL_H
#define MATMUL_H
#include "linux.h"

struct matrix {
  const s8 *w;                                                       // [out][stride], one byte for each weight, also for INT4
  u32 in, out, stride, group, bits;                                  // group: inputs that share a scale; bits: 8, or 4 for the W4 mode of the array
  u64 packed, step;                                                  // the same for the array: where in its memory, and bytes from one DIM outputs to the next
  // no need to clean in `packed`: the first outputs, and of the others the first inputs. npu_pack() lowers them, npu_matmul() takes all for clean
  // after it. So it needs the matrix as npu_pack() had it, with all the outputs and inputs that are packed: with fewer, the rest is forgotten
  u32 old_out, old_in;
};

void npu_open(void);
void npu_weights(u64 bytes, u64 fixed);                              // room for all that is packed; behind the first `fixed` bytes: keys and values
u64 npu_bytes(struct matrix *x);                                     // for `packed`; fills in `step`
void npu_pack(struct matrix *x, u32 out0, u32 outs, u32 in0, u32 ins);  // W -> packed, for these outputs and inputs
void npu_matmul(const s8 *a, u32 rows, struct matrix *x, s32 *r);       // a: [rows][in]
void cpu_matmul(const s8 *a, u32 rows, const struct matrix *x, s32 *r);
extern u64 npu_jobs, npu_commands, npu_in, npu_out;                  // counts: bytes for the last two
#endif
