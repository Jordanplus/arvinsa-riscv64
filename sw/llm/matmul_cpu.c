// The reference: straight from the definition, without tiles, from weights that nobody has packed.
#include "matmul.h"

void cpu_matmul(const s8 *a, u32 rows, const struct matrix *x, s32 *r) {
  const u32 groups = (x->in + x->group - 1) / x->group;
  for (u32 m = 0; m < rows; m++)
    for (u32 g = 0; g < groups; g++)
      for (u32 n = 0; n < x->out; n++) {
        const u32 begin = g * x->group, end = begin + x->group < x->in ? begin + x->group : x->in;
        const s8 *p = a + (u64)m * x->in, *w = x->w + (u64)n * x->stride;
        s32 sum = 0;
        for (u32 k = begin; k < end; k++) sum += p[k] * w[k];
        r[((u64)m * groups + g) * x->out + n] = sum;
      }
}
