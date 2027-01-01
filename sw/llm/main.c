// Qwen3 on the platform: every product of matrices by the array (npu), by the reference (cpu), or by both, compared bit by bit (both).
// All else is the same code in float32: normalization, positions, softmax, scales. The inputs of a product are INT8 with one scale for
// each row, found when they are there; the products come back as INT32. The keys and values of the attention are INT8 as well.
//
// Either the only program of a small Linux: /run has struct run, then the tokens of the prompt, and the model file (convert.py) is the disk.
// Or a process of a whole Linux that answers one request after the other, see serve(). Tokens come and go as numbers; the text is made elsewhere.
#include "matmul.h"

struct run { u32 how, tokens, count, show, batch; };                 // NPU, CPU or BOTH; tokens to generate; tokens of the prompt; how many of the best to show; tokens of the prompt at once
enum { NPU = 1, CPU = 2, BOTH = 3, BATCH = 32, LAYERS = 64, INT8 = 8 };
struct head { u32 magic, hidden, inter, layers, heads, kv, d, vocab, bits, tokens, n; float eps; u64 at[]; };
struct part { struct matrix m; const float *s; };                    // s: [out][group]
struct layer { const float *norm1, *norm2, *qnorm, *knorm; struct part q, k, v, o, gate, up, down; };
struct cache { struct matrix k, v; float *ks, *vs; };                // k: one output for each token; v: one input for each token

static const struct head *h;
static struct part embed;
static const float *norm, *cosine, *sine;
static struct layer layer[LAYERS];
static struct cache *cache;                                          // [layer][kv]
static u32 how, room;
static s32 *sums, *again;
static s8 *bytes;
static float *row_scale;

// ---------- what a C library would have ----------
static long text(char *b, const char *s) { long n = 0; while (s[n]) b[n] = s[n], n++; return n; }
static long digits(char *b, long v) {
  char t[24]; long n = 0, k = 0; u64 u = v < 0 ? -v : v;
  do t[k++] = '0' + u % 10; while (u /= 10);
  if (v < 0) b[n++] = '-';
  while (k) b[n++] = t[--k];
  return n;
}
void say(const char *s, long v) { char b[256]; long n = text(b, s); b[n++] = ' ', n += digits(b + n, v), b[n++] = '\n'; for (long i = 0; i < n;) i += sys(WRITE, 1, (long)b + i, n - i, 0, 0, 0); }
static long slept(void) { long r[18]; sys(GETRUSAGE, 0, (long)r, 0, 0, 0, 0); return r[16]; }  // times that this program gave up the hart to wait
void die(const char *what, long code) {
  say(what, code), say("BROKEN", code);
  if (sys(GETPID, 0, 0, 0, 0, 0, 0) == 1) sys(REBOOT, 0xfee1dead, 672274793, 0x4321FEDC, 0, 0, 0);
  for (;;) sys(EXIT, 1, 0, 0, 0, 0, 0);
}
void *map(u64 size, int flags, int fd, u64 offset) {
  const long p = sys(MMAP, 0, size, 3, flags, fd, offset);
  if (p < 0 && p > -4096) die("mmap", p);
  return (void *)p;
}
void *memory(u64 size) { return map(size, PRIVATE | ANONYMOUS, -1, 0); }
int open_(const char *name, int flags) { return sys(OPENAT, -100, (long)name, flags, 0, 0, 0); }
u64 now(void) { u64 t[2]; sys(CLOCK_GETTIME, 1, (long)t, 0, 0, 0, 0); return t[0] * 1000000000 + t[1]; }
void *memcpy(void *to, const void *from, u64 n) { for (u64 i = 0; i < n; i++) ((u8 *)to)[i] = ((const u8 *)from)[i]; return to; }
void *memset(void *to, int v, u64 n) { for (u64 i = 0; i < n; i++) ((u8 *)to)[i] = v; return to; }
#ifdef __riscv
static float root(float x) { __asm__("fsqrt.s %0, %1" : "=f"(x) : "f"(x)); return x; }
static s32 nearest(float x) { s32 i; __asm__("fcvt.w.s %0, %1, rne" : "=r"(i) : "f"(x)); return i; }
#else                                                                // host/host.c
static float root(float x) { return __builtin_sqrtf(x); }
static s32 nearest(float x) { return __builtin_rintf(x); }
#endif
static float size(float x) { return __builtin_fabsf(x); }
static float expo(float x) {                                         // e^x = 2^i * e^r, |r| <= ln 2 / 2
  if (x < -87) return 0;
  if (x > 88) x = 88;
  const s32 i = nearest(x * 1.44269504f);
  const double r = x - i * 0.6931471805599453;
  const double p = 1 + r * (1 + r * (1. / 2 + r * (1. / 6 + r * (1. / 24 + r * (1. / 120 + r * (1. / 720 + r / 5040))))));
  union { s32 i; float f; } two = { (i + 127) << 23 };
  return p * two.f;
}

// ---------- products ----------
static u32 groups(const struct matrix *m) { return (m->in + m->group - 1) / m->group; }

static const s32 *product(const s8 *a, u32 rows, struct matrix *m) {
  if ((u64)rows * groups(m) * m->out > room) die("product too large", rows);
  if (how & NPU) npu_matmul(a, rows, m, sums);
  if (how & CPU) cpu_matmul(a, rows, m, how == BOTH ? again : sums);
  if (how == BOTH) for (u64 i = 0; i < (u64)rows * groups(m) * m->out; i++) if (sums[i] != again[i]) {
    say("DIFFERENT inputs", m->in), say("DIFFERENT outputs", m->out), say("DIFFERENT at", i), say("DIFFERENT array", sums[i]), die("DIFFERENT reference", again[i]);
  }
  return sums;
}

PART static float quantize(const float *x, u32 n, s8 *q) {                // returns the scale
  float most = 1e-9f * 127;
  for (u32 i = 0; i < n; i++) if (size(x[i]) > most) most = size(x[i]);
  const float s = most / 127;
  for (u32 i = 0; i < n; i++) q[i] = nearest(x[i] / s);
  return s;
}

PART static void linear(const float *x, u32 rows, struct part *p, float *y) {
  const u32 in = p->m.in, out = p->m.out, g = groups(&p->m);
  for (u32 i = 0; i < rows; i++) row_scale[i] = quantize(x + (u64)i * in, in, bytes + (u64)i * in);
  const s32 *r = product(bytes, rows, &p->m);
  for (u32 i = 0; i < rows; i++)
    for (u32 n = 0; n < out; n++) {
      float sum = 0;
      for (u32 k = 0; k < g; k++) sum += r[((u64)i * g + k) * out + n] * p->s[(u64)n * g + k];
      y[(u64)i * out + n] = sum * row_scale[i];
    }
}

// ---------- the model ----------
PART static void rms(const float *x, u32 rows, u32 n, const float *w, float *y) {
  for (u32 i = 0; i < rows; i++, x += n, y += n) {
    float sum = 0;
    for (u32 k = 0; k < n; k++) sum += x[k] * x[k];
    const float s = 1 / root(sum / n + h->eps);
    for (u32 k = 0; k < n; k++) y[k] = x[k] * s * w[k];
  }
}

PART static void rotate(float *x, u32 at) {                               // one head of one token
  const u32 half = h->d / 2;
  const float *c = cosine + (u64)at * half, *s = sine + (u64)at * half;
  for (u32 k = 0; k < half; k++) { const float a = x[k], b = x[k + half]; x[k] = a * c[k] - b * s[k], x[k + half] = b * c[k] + a * s[k]; }
}

PART static void attention(struct layer *l, struct cache *c, const float *x, u32 rows, u32 at, float *y) {
  static float *q, *k, *v, *o, *w;
  const u32 d = h->d, heads = h->heads, kv = h->kv, twins = heads / kv, all = at + rows;
  if (!q) q = memory(BATCH * heads * d * 4), k = memory(BATCH * kv * d * 4), v = memory(BATCH * kv * d * 4), o = memory(BATCH * heads * d * 4), w = memory((u64)h->tokens * 4);
  linear(x, rows, &l->q, q), linear(x, rows, &l->k, k), linear(x, rows, &l->v, v);
  rms(q, rows * heads, d, l->qnorm, q), rms(k, rows * kv, d, l->knorm, k);
  for (u32 i = 0; i < rows; i++) {
    for (u32 j = 0; j < heads; j++) rotate(q + (i * heads + j) * d, at + i);
    for (u32 j = 0; j < kv; j++) rotate(k + (i * kv + j) * d, at + i);
  }
  for (u32 j = 0; j < kv; j++) {
    struct matrix mk = c[j].k, mv = c[j].v;
    for (u32 i = 0; i < rows; i++) {                                 // the new tokens go into the cache
      s8 t[256];
      c[j].ks[at + i] = quantize(k + (i * kv + j) * d, d, (s8 *)mk.w + (u64)(at + i) * d);
      c[j].vs[at + i] = quantize(v + (i * kv + j) * d, d, t);
      for (u32 n = 0; n < d; n++) ((s8 *)mv.w)[(u64)n * mv.stride + at + i] = t[n];
    }
    if (how & NPU) npu_pack(&mk, at, rows, 0, d), npu_pack(&mv, 0, d, at, rows);
    // all heads that share these keys at once
    float *qs = row_scale;
    for (u32 i = 0; i < rows; i++) for (u32 t = 0; t < twins; t++) qs[i * twins + t] = quantize(q + (i * heads + j * twins + t) * d, d, bytes + (i * twins + t) * d);
    mk.out = mv.in = mv.group = all;
    const s32 *r = product(bytes, rows * twins, &mk);
    const float by = 1 / root(d);
    for (u32 i = 0; i < rows * twins; i++) {
      const u32 seen = at + i / twins + 1;
      float most = -1e30f, sum = 0;
      for (u32 n = 0; n < seen; n++) { w[n] = r[(u64)i * all + n] * c[j].ks[n] * qs[i] * by; if (w[n] > most) most = w[n]; }
      for (u32 n = 0; n < seen; n++) sum += w[n] = expo(w[n] - most);
      for (u32 n = 0; n < seen; n++) w[n] *= c[j].vs[n] / sum;       // the scale of each value goes in here: a product can have only one for its inputs
      for (u32 n = seen; n < all; n++) w[n] = 0;
      qs[i] = quantize(w, all, bytes + (u64)i * all);
    }
    r = product(bytes, rows * twins, &mv);
    for (u32 i = 0; i < rows; i++) for (u32 t = 0; t < twins; t++) for (u32 n = 0; n < d; n++) o[(i * heads + j * twins + t) * d + n] = r[(i * twins + t) * d + n] * qs[i * twins + t];
  }
  linear(o, rows, &l->o, y);
}

PART static void feed(struct layer *l, const float *x, u32 rows, float *y) {
  static float *g, *u;
  if (!g) g = memory(BATCH * h->inter * 4), u = memory(BATCH * h->inter * 4);
  linear(x, rows, &l->gate, g), linear(x, rows, &l->up, u);
  for (u32 i = 0; i < rows * h->inter; i++) u[i] *= g[i] / (1 + expo(-g[i]));
  linear(u, rows, &l->down, y);
}

static float *x;                                                     // what the layers have made of the last batch: a row for each token
PART static void forward(const u32 *token, u32 rows, u32 at, float *logits) {  // logits of the last one, or none
  static float *y, *z;
  const u32 n = h->hidden;
  if (!x) x = memory(BATCH * n * 4), y = memory(BATCH * n * 4), z = memory(BATCH * n * 4);
  for (u32 i = 0; i < rows; i++) for (u32 k = 0; k < n; k++) x[i * n + k] = embed.m.w[(u64)token[i] * n + k] * embed.s[token[i]];
  for (u32 l = 0; l < h->layers; l++) {
    rms(x, rows, n, layer[l].norm1, y), attention(&layer[l], cache + l * h->kv, y, rows, at, z);
    for (u32 i = 0; i < rows * n; i++) x[i] += z[i];
    rms(x, rows, n, layer[l].norm2, y), feed(&layer[l], y, rows, z);
    for (u32 i = 0; i < rows * n; i++) x[i] += z[i];
  }
  if (logits) rms(x + (rows - 1) * n, 1, n, norm, y), linear(y, 1, &embed, logits);
}

// ---------- start ----------
static const u64 *next;
static const void *tensor(void) { return (const char *)h + *next++; }
static struct part part(u32 in, u32 out, u32 bits) {
  struct part p = { { tensor(), in, out, in, bits == 4 ? 128 : in, bits, 0, 0, 0, 0 }, 0 };
  p.s = tensor();
  return p;
}

PART static void load(u32 longest) {
  next = h->at;
  embed = part(h->hidden, h->vocab, INT8), norm = tensor(), cosine = tensor(), sine = tensor();
  for (struct layer *l = layer; l < layer + h->layers; l++) {
    const u32 n = h->hidden, qd = h->heads * h->d, kd = h->kv * h->d;
    l->norm1 = tensor(), l->norm2 = tensor(), l->qnorm = tensor(), l->knorm = tensor();
    l->q = part(n, qd, h->bits), l->k = part(n, kd, h->bits), l->v = part(n, kd, h->bits), l->o = part(qd, n, h->bits);
    l->gate = part(n, h->inter, h->bits), l->up = part(n, h->inter, h->bits), l->down = part(h->inter, n, h->bits);
  }
  if (next != h->at + h->n) die("tensors", next - h->at);
  const u32 length = (longest + 127) & -128, caches = h->layers * h->kv;
  cache = memory(caches * sizeof *cache);
  for (struct cache *c = cache; c < cache + caches; c++)
    c->k = (struct matrix){ memory((u64)length * h->d), h->d, length, h->d, h->d, INT8, 0, 0, ~0u, ~0u }, c->v = (struct matrix){ memory((u64)length * h->d), length, h->d, length, length, INT8, 0, 0, ~0u, ~0u },  // new memory is clean, and each step ends with all of it clean again
    c->ks = memory(length * 4), c->vs = memory(length * 4);
  // sums: BATCH rows of the widest layer, two heads for each key, or one row of the head
  const u32 wide = h->bits == 4 ? h->inter / 128 * h->hidden : h->inter;
  room = BATCH * (wide > 2 * length ? wide : 2 * length);
  if (room < h->vocab) room = h->vocab;
  sums = memory((u64)room * 4), again = memory((u64)room * 4), bytes = memory((u64)BATCH * 2 * (h->inter > length ? h->inter : length)), row_scale = memory(BATCH * 2 * 4);
  if (!(how & NPU)) return;
  struct matrix *all[LAYERS * 7 + 1];
  u32 n = 0;
  u64 total = 0;
  all[n++] = &embed.m;
  for (struct layer *l = layer; l < layer + h->layers; l++) for (struct part *p = &l->q; p <= &l->down; p++) all[n++] = &p->m;
  npu_open();                                                        // for DIM, which the sizes depend on
  for (u32 i = 0; i < n; i++) all[i]->packed = total, total += npu_bytes(all[i]);
  const u64 fixed = total;
  for (struct cache *c = cache; c < cache + caches; c++) c->k.packed = total, total += npu_bytes(&c->k), c->v.packed = total, total += npu_bytes(&c->v);
  npu_weights(total, fixed);
  for (u32 i = 0; i < n; i++) npu_pack(all[i], 0, all[i]->out, 0, all[i]->in);
  say("bytes for the array", total);
}

static u32 choose(float *logits, u32 show) {                         // spoils the logits that it shows
  u32 best = 0;
  for (u32 b = 0; b < show || !b; b++) {
    u32 top = 0;
    for (u32 k = 1; k < h->vocab; k++) if (logits[k] > logits[top]) top = k;
    if (!b) best = top;
    if (b < show) say("top", top), say("  logit/10000", nearest(logits[top] * 10000));
    logits[top] = -1e30f;
  }
  return best;
}
static const u64 EMPTY = 0xcbf29ce484222325;
static u64 mix(u64 hash, const void *of, u32 n) {                    // every bit of n words
  const u32 __attribute__((may_alias)) *word = of;
  for (u32 k = 0; k < n; k++) hash = (hash ^ word[k]) * 0x100000001b3;
  return hash;
}

static void stay(void) {                                             // on the hart that Linux gives the interrupts of the arrays: no other has to be woken (D57)
  const u64 first = 1;
  const long s = sys(SCHED_SETAFFINITY, 0, sizeof first, (long)&first, 0, 0, 0);
  if (s) die("affinity", s);
}

// ---------- one request after the other ----------
static int get(void *to, u64 n) {                                    // from the standard input; 0 at its end
  for (u64 i = 0; i < n;) {
    const long k = sys(READ, 0, (long)to + i, n - i, 0, 0, 0);
    if (k < 0 || (!k && i)) die("read", k);
    if (!k) return 0;
    i += k;
  }
  return 1;
}

// The standard input has struct run, whose `tokens` is the longest text of all, and then for each request: how many tokens of the text before stay,
// how many more the prompt has, how many the answer, and these tokens. The answer is known (D46): the model computes and chooses every token of it,
// and goes on with the known one. Hashes: TEXT of all tokens from the first one on, STATES of what the layers have made of them (without the last one),
// HASH of the logits of this answer, CHOSEN of the tokens that the model itself would have taken. Done when the lines are out that end with ANSWERED. Model file: "model" in the working directory.
__attribute__((noreturn)) static void serve(void) {
  struct run run;
  struct { u32 at, prompt, answer; } ask;
  if (!get(&run, sizeof run)) die("no struct run", 0);
  how = run.how;
  if (how & NPU) stay();
  const int file = open_("model", 0);
  h = map(PAGE * 4, PRIVATE, file, 0);
  if (h->magic != 0x334E5751) die("not a model", h->magic);
  h = map(sys(LSEEK, file, 0, 2, 0, 0, 0), PRIVATE, file, 0);
  if (!run.batch || run.batch > BATCH) die("batch", run.batch);
  if (!run.tokens || run.tokens > h->tokens || h->layers > LAYERS || h->d > 256) die("too long", run.tokens);
  load(run.tokens);
  float *logits = memory((u64)h->vocab * 4);
  u32 *text = memory((u64)run.tokens * 4), have = 0;
  u64 states = 0;
  say("READY", run.tokens);
  while (get(&ask, sizeof ask)) {
    const u64 all = (u64)ask.at + ask.prompt + ask.answer;
    if (!ask.prompt || !ask.answer || ask.at > have || all > run.tokens) die("a request that does not fit", all);
    u32 *token = text + ask.at;
    if (!get(token, ((u64)ask.prompt + ask.answer) * 4)) die("no tokens", 0);
    const u64 t = now(), back = npu_out;
    if (!ask.at) states = EMPTY;                                     // else it goes on, like the text
    for (u32 i = 0; i < ask.prompt; i += run.batch) {
      const u32 rows = ask.prompt - i < run.batch ? ask.prompt - i : run.batch;
      forward(token + i, rows, ask.at + i, i + rows == ask.prompt ? logits : 0);
      states = mix(states, x, rows * h->hidden);
    }
    const u64 prompt = now();
    u64 hash = EMPTY, chosen = EMPTY;
    u32 same = 0;
    for (u32 i = 0; i < ask.answer; i++) {
      const u32 *known = token + ask.prompt + i;
      hash = mix(hash, logits, h->vocab);
      const u32 best = choose(logits, 0);
      chosen = mix(chosen, &best, 1), same += best == *known;
      if (i + 1 < ask.answer) forward(known, 1, ask.at + ask.prompt + i, logits), states = mix(states, x, h->hidden);
    }
    have = all - 1;
    say("TEXT", mix(EMPTY, text, all)), say("STATES", states), say("HASH", hash), say("CHOSEN", chosen), say("same", same), say("bytes from the array", npu_out - back);
    say("ms for the prompt", (prompt - t) / 1000000), say("ms for the answer", (now() - prompt) / 1000000), say("ANSWERED", ask.answer);
  }
  sys(EXIT, 0, 0, 0, 0, 0, 0);
  for (;;);
}

void main(void) {
  if (sys(GETPID, 0, 0, 0, 0, 0, 0) != 1) serve();
  sys(MKDIRAT, -100, (long)"/dev", 0755, 0, 0, 0);
  const long e = sys(MOUNT, (long)"d", (long)"/dev", (long)"devtmpfs", 0, 0, 0);
  if (e && e != -16) die("devtmpfs", e);
  const struct run *run = map(1 << 20, PRIVATE, open_("/run", 0), 0);
  const u32 *prompt = (u32 *)(run + 1);
  how = run->how;
  if (how & NPU) { const long m = sys(FINIT_MODULE, open_("/npu.ko", 0), (long)"", 0, 0, 0, 0); if (m) die("npu.ko", m); }
  if (how & NPU) stay();
  const int disk = open_("/dev/vda", 0);
  h = map(PAGE * 4, PRIVATE, disk, 0);
  if (h->magic != 0x334E5751) die("not a model", h->magic);
  h = map(sys(LSEEK, disk, 0, 2, 0, 0, 0), PRIVATE, disk, 0);
  const u32 longest = run->count + run->tokens;
  if (!run->batch || run->batch > BATCH) die("batch", run->batch);
  if (!run->count || longest > h->tokens || h->layers > LAYERS || h->d > 256) die("too long", longest);
  u64 t = now();
  PHASE(LOADING);
  load(longest);
  const long before = slept();
  PHASE(PROMPT);
  say("ms to load", (now() - t) / 1000000), t = now();
  float *logits = memory((u64)h->vocab * 4);
  for (u32 at = 0; at < run->count; at += run->batch) {
    const u32 rows = run->count - at < run->batch ? run->count - at : run->batch;
    forward(prompt + at, rows, at, at + rows == run->count ? logits : 0);
  }
  say("ms for the prompt", (now() - t) / 1000000), t = now();
  for (u32 i = 0; i < run->tokens; i++) {
    PHASE(CHOOSING);
    const u64 hash = mix(EMPTY, logits, h->vocab);
    const u32 best = choose(logits, run->show);
    say("TOKEN", best), say("HASH", hash);
    PHASE(ANSWER);
    if (i + 1 < run->tokens) forward(&best, 1, run->count + i, logits);
  }
  PHASE(0);
  say("ms for the answer", (now() - t) / 1000000);
  say("jobs", npu_jobs), say("commands", npu_commands), say("bytes to the array", npu_in), say("bytes from the array", npu_out);
  say("times it slept", slept() - before), say("DONE", run->tokens);
  sys(REBOOT, 0xfee1dead, 672274793, 0x4321FEDC, 0, 0, 0);
}
