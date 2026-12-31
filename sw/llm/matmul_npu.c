// The same product by the array: tiles, commands and jobs for /dev/npu0. Rules of the unit: npu_core_spec.md of open-npu, chapters 9 and 17.
//
// Weights in the memory of the array: for each DIM outputs all their tiles, by input. A tile is DIM rows of DIM bytes and has the
// weights of DIM inputs (INT8), or of 2 DIM: the first half in the low 4 bits, the second in the high ones (W4 mode).
// Scratchpad: A stays in the lower part, tile by tile of DIM inputs; above it two places for up to TILES tiles of
// weights take turns, so that the array can compute with the one while the other is loaded. Every group has its own rows of sums.
#include "matmul.h"
#include "npu.h"

enum { LOAD = 1, MATMUL = 2, STORE = 3, WLOAD = 4, ACCUM = 8, INT32 = 16, W4 = 64, WHI = 128 };
enum { TILES = 8, COMMANDS = 1 << 16, INPUT = 1 << 20, OUTPUT = 4 << 20 };

static int fd;
static u32 D;
static struct { u64 offset; s8 *at; } weights, input, output;
static struct npu_command *c;
static struct npu_piece *in;
u64 npu_jobs, npu_commands, npu_in, npu_out;

#define GET(b, bytes) do { \
    struct npu_alloc a_ = { .size = ((bytes) + PAGE - 1) & -PAGE }; \
    const long e_ = sys(IOCTL, fd, NPU_ALLOC, (long)&a_, 0, 0, 0); \
    if (e_) die("NPU_ALLOC", e_); \
    b.offset = a_.offset, b.at = map(a_.size, SHARED, fd, a_.offset); } while (0)

void npu_open(void) {
  struct npu_info info;
  if ((fd = open_("/dev/npu0", 2)) < 0) die("/dev/npu0", fd);
  const long e = sys(IOCTL, fd, NPU_INFO, (long)&info, 0, 0, 0);
  if (e) die("NPU_INFO", e);
  D = info.dim;
  GET(input, INPUT);
  GET(output, OUTPUT);
  REGION(input.at, INPUT, INPUTS), REGION(output.at, OUTPUT, OUTPUTS);
  c = memory(COMMANDS * sizeof *c), in = memory(COMMANDS * sizeof *in);
}

void npu_weights(u64 bytes, u64 fixed) {
  GET(weights, bytes);
  REGION(weights.at, fixed, WEIGHTS), REGION(weights.at + fixed, bytes - fixed, CACHE);
}

static u32 inputs(const struct matrix *x) { return x->bits == 4 ? 2 * D : D; }   // of one tile
#define UP(a, b) (((a) + (b) - 1) / (b))

u64 npu_bytes(struct matrix *x) {
  x->step = (u64)UP(x->stride, inputs(x)) * D * D;
  return UP(x->out, D) * x->step;
}

void npu_pack(struct matrix *x, u32 out0, u32 outs, u32 in0, u32 ins) {
  if (out0 < x->old_out) x->old_out = out0;
  if (in0 < x->old_in) x->old_in = in0;
  for (u32 n = out0; n < out0 + outs; n++) {
    const s8 *w = x->w + (u64)n * x->stride;
    s8 *to = weights.at + x->packed + n / D * x->step + n % D;
    if (x->bits == 8) for (u32 k = in0; k < in0 + ins; k++) to[(u64)k * D] = w[k];
    else for (u32 k = in0; k < in0 + ins; k++) {
      s8 *b = to + ((u64)(k / (2 * D)) * D + k % D) * D;
      *b = k / D % 2 ? (*b & 0x0F) | w[k] * 16 : (*b & 0xF0) | (w[k] & 0x0F);
    }
  }
}

void npu_matmul(const s8 *a, u32 rows, struct matrix *x, s32 *r) {
  const u32 per = inputs(x), halves = per / D, ka = UP(x->in, D), groups = UP(x->in, x->group), tiles = UP(x->group, per);
  const u32 sp = 128 * D - 2 * TILES * D, columns = UP(x->out, D);
  u32 most = sp / ka < 16 * D ? sp / ka : 16 * D;                    // rows of A that fit at once, and of the accumulator
  if (most > INPUT / (ka * D)) most = INPUT / (ka * D);
  if (!most) die("too many inputs for the scratchpad", x->in);
  if (groups > 1 && x->group % per) die("a tile across two groups", x->group);
  for (u32 m0 = 0; m0 < rows; m0 += most) {
    const u32 m = rows - m0 < most ? rows - m0 : most;
    for (u32 t = 0; t < ka; t++)
      for (u32 i = 0; i < m; i++)
        for (u32 k = 0; k < D; k++) input.at[((u64)t * m + i) * D + k] = t * D + k < x->in ? a[(u64)(m0 + i) * x->in + t * D + k] : 0;
    u32 nc = 0, ni = 0, first = 0;
    c[nc++] = (struct npu_command){ 0, 0, (ka * m) << 16 | LOAD };
    in[ni++] = (struct npu_piece){ input.offset, ka * m, 0 };
    const u32 all = UP(x->in, per), kept = 16 * D / m;               // tiles for DIM outputs; groups whose sums fit into the accumulator
    const u32 room = OUTPUT / (groups * m * 4 * D), longest = all / TILES + 1 + all * halves * UP(m, D) + groups;
    if (!room || longest + 1 > COMMANDS) die("too much for one job", x->in);
    for (u32 n = 0; n < columns; n++) {
      for (u32 t = 0; t < all; t++) {
        const u32 slot = sp + t % (2 * TILES) * D, g = t / tiles, at = g % kept * m;
        if (t % TILES == 0) c[nc++] = (struct npu_command){ slot, 0, (all - t < TILES ? all - t : TILES) * D << 16 | LOAD };
        for (u32 h = 0; h < halves && t * halves + h < ka; h++)
          for (u32 i = 0; i < m; i += D)
            c[nc++] = (struct npu_command){ slot << 16 | ((t * halves + h) * m + i), at + i, (m - i < D ? m - i : D) << 16 | MATMUL | (h || i ? 0 : WLOAD) |
                                            (t % tiles || h ? ACCUM : 0) | (halves == 2 ? W4 : 0) | (h ? WHI : 0) };
        if (t + 1 == all || (t + 1) % (kept * tiles) == 0) c[nc++] = (struct npu_command){ 0, 0, (g % kept + 1) * m << 16 | INT32 | STORE };
      }
      const u32 old = (n + 1) * D <= x->old_out ? ~0u : x->bits == 8 ? x->old_in : x->old_in / per * D;  // rows
      in[ni++] = (struct npu_piece){ weights.offset + x->packed + n * x->step, all * D, old < all * D ? old : all * D };
      if (n + 1 < columns && n + 1 - first < room && nc + longest <= COMMANDS) continue;
      const u32 beats = (n + 1 - first) * groups * m * 4;
      struct npu_piece out = { output.offset, beats, beats };         // nobody writes there but the array
      const struct npu_job job = { (u64)c, (u64)in, (u64)&out, nc, ni, 1, 0 };
      const long e = sys(IOCTL, fd, NPU_RUN, (long)&job, 0, 0, 0);
      if (e) die("NPU_RUN", e);
      npu_jobs++, npu_commands += nc, npu_out += (u64)out.beats * D;
      for (u32 i = 0; i < ni; i++) npu_in += (u64)in[i].beats * D;
      const s32 *from = (s32 *)output.at;
      for (u32 v = first; v <= n; v++)
        for (u32 g = 0; g < groups; g++)
          for (u32 i = 0; i < m; i++, from += D)
            for (u32 k = 0; k < D && v * D + k < x->out; k++) r[((u64)(m0 + i) * groups + g) * x->out + v * D + k] = from[k];
      nc = ni = 0, first = n + 1;
    }
    x->old_out = x->old_in = ~0u;
  }
}
