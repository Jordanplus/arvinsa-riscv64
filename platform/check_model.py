#!/usr/bin/env python3
"""platform-llm: Qwen3-0.6B on the qbox platform under Linux (sw/llm), its products of matrices by the NPU array.

int8, int4: the whole model, once with the array and once with the reference on the CPU, which is another program for the products and the
same one for the rest (D50). Every token and every bit of all logits must be equal.
layer-*: only the first layer and the head. Every product is computed by both and compared when it is there, with a prompt that is longer
than a tile, a batch and the array; and with 16 x 16, where the matrices have to be cut in more places.
batch: two layers, the prompt 32 tokens at once and then one at a time. No token may know the ones after it, so every bit must be equal.
The file of convert.py is compared with the published weights before it is used, by code that shares nothing with convert.py.

What both ways share, the floating point, is compared with sw/llm/reference.py on the host. After one layer the logits are equal to
four digits, except where a value falls on the other side of a rounding: so half of the steps must be CLOSE, and none further than NEAR.
After 28 layers these differences have grown (the simulation differs as much from itself in float64): half of the steps must be within MIDDLE,
all within FAR. The right program has 0.7 to 1.1 and up to 2.4; without the attention or the MLP of one layer, int8 or int4 is beyond a limit.

That the array does all products is checked by the bytes that it sent back: stored() has their number from the shapes of the model.

Not a measure of time or of how good the answers are.

Usage: check_model.py [--only ITEM...] [--llm DIR] [--driver DIR] [--machine FILE] [--modules DIR]
"""
import argparse
import json
import pathlib
import re
import shutil
import statistics
import struct
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / d) for d in ("flow", "spec", "vp/boot", "platform", "sw/npu")]
import boot  # noqa: E402
import check_driver  # noqa: E402
import check_npu  # noqa: E402
import kmod as module  # noqa: E402
import status  # noqa: E402

LLM, MODEL = ROOT / "sw/llm", ROOT / ".tools/qwen3"
SHORT = "To list every file in a directory together with its size, sorted from the largest to the smallest, a shell user can run the command `"
LONG = SHORT + ("ls -lS`. The option -l asks for the long format, with one file on each line, its permissions, its owner and its size in bytes; the option -S sorts "
                "by size, and -r turns the order around, so that the largest file is the last line on the screen. Directories are listed with the size of their "
                "own entry, not with the size of what they contain; for that there is another command, du, which walks through the tree and adds up the blocks. "
                "To see only the ten largest files below the current directory, one can")
NPU, CPU, BOTH = 1, 2, 3
SHOW, BATCH = 8, 32
# bits, layers, DIM, prompt, tokens to generate, runs: (way, tokens of the prompt at once)
ITEMS = {"int8": (8, None, 64, SHORT, 16, ((NPU, BATCH), (CPU, BATCH))), "int4": (4, None, 64, SHORT, 16, ((NPU, BATCH), (CPU, BATCH))),
         "batch": (8, 2, 64, SHORT, 4, ((NPU, BATCH), (NPU, 1))),
         "layer-int8-64": (8, 1, 64, LONG, 8, ((BOTH, BATCH),)), "layer-int4-64": (4, 1, 64, LONG, 8, ((BOTH, BATCH),)),
         "layer-int8-16": (8, 1, 16, SHORT, 2, ((BOTH, BATCH),)), "layer-int4-16": (4, 1, 16, SHORT, 2, ((BOTH, BATCH),))}
CLOSE, NEAR, MIDDLE, FAR = 0.001, 1.0, 1.25, 3.0
TIMEOUT = 600
CFLAGS = ("-march=rv64gc -mabi=lp64d -mcmodel=medany -O3 -Wall -Wextra -Werror -ffreestanding -fno-math-errno -fno-tree-loop-distribute-patterns -nostdlib -static "
          "-D__EXPORTED_HEADERS__ -Wl,--no-warn-rwx-segments,-z,separate-code").split()  # separate-code: no data in the pages of functions.py


def program(out, src, driver):
    tree = module.headers()
    r = subprocess.run([module.GCC, *CFLAGS, f"-I{driver}", *(f"-I{tree / d}" for d in ("include/uapi", "arch/riscv/include/uapi", "arch/riscv/include/generated/uapi")),
                        src / "start.S", *sorted(src.glob("*.c")), "-o", out, "-lgcc"], capture_output=True, text=True)
    if r.returncode:
        raise check_npu.Broken(f"build: {r.stderr[-1500:]}")
    return out


def weights(disk, bits):
    """What is wrong with a file of convert.py, by the published weights: every number, the scales and the order that main.c reads"""
    import numpy as np
    from safetensors import safe_open
    raw, c = np.memmap(disk, np.uint8, "r"), json.loads((MODEL / "config.json").read_text())
    hidden, inter, layers, heads, kv, d, vocab, its, tokens, n = (int(x) for x in raw[4:44].view(np.uint32))
    at = iter(raw[48:48 + 8 * n].view(np.uint64).tolist())
    bad = [] if its == bits else [f"{its} bits"]

    def take(kind, *shape):
        a = next(at)
        return raw[a:a + int(np.prod(shape)) * np.dtype(kind).itemsize].view(kind).reshape(shape)

    def matrix(name, outs, ins, bits):
        group = 128 if bits == 4 else ins
        x = f.get_tensor(name).float().numpy()
        if x.shape != (outs, ins):
            return bad.append(f"{name}: {x.shape} in the model")
        x, q, s = x.reshape(outs, -1, group), take(np.int8, outs, ins).reshape(outs, -1, group), take(np.float32, outs, ins // group)[..., None]
        most = 2 ** (bits - 1) - 1
        e = np.abs(q * s - x)
        if q.min() < -most - 1 or q.max() > most or (e > s * .5001)[(q > -most - 1) & (q < most)].any():
            bad.append(f"{name}: a weight is not the nearest one")
        plain = np.abs(x).max(-1, keepdims=True) / most          # the scale that reaches the largest weight; another one must not be worse
        if ((e ** 2).sum(-1) > ((np.rint(x / plain) * plain - x) ** 2).sum(-1) * 1.001 + 1e-12).any():
            bad.append(f"{name}: a scale is worse than the plain one")

    def vector(name, size):
        if not np.array_equal(take(np.float32, size), f.get_tensor(name).float().numpy()):
            bad.append(f"{name}: not equal")
    with safe_open(MODEL / "model.safetensors", "pt") as f:
        matrix("model.embed_tokens.weight", vocab, hidden, 8)
        vector("model.norm.weight", hidden)
        angle = np.outer(np.arange(tokens), float(c["rope_theta"]) ** -(np.arange(d // 2) * 2 / d))
        for f_, name in (np.cos, "cos"), (np.sin, "sin"):
            if np.abs(take(np.float32, tokens, d // 2) - f_(angle)).max() > 1e-6:
                bad.append(f"{name}: not that of the position")
        for i in range(layers):
            for name, size in ("input_layernorm", hidden), ("post_attention_layernorm", hidden), ("self_attn.q_norm", d), ("self_attn.k_norm", d):
                vector(f"model.layers.{i}.{name}.weight", size)
            for name, outs, ins in (("self_attn.q_proj", heads * d, hidden), ("self_attn.k_proj", kv * d, hidden), ("self_attn.v_proj", kv * d, hidden),
                                    ("self_attn.o_proj", hidden, heads * d), ("mlp.gate_proj", inter, hidden), ("mlp.up_proj", inter, hidden), ("mlp.down_proj", hidden, inter)):
                matrix(f"model.layers.{i}.{name}.weight", outs, ins, bits)
    return bad


def talk(way, batch, name, disk, files, prompt, more):
    """The console of one run"""
    _, layers, dim, _, count, _ = ITEMS[name]
    with tempfile.TemporaryDirectory() as d:
        ramdisk = pathlib.Path(d) / "initrd"
        ramdisk.write_bytes(check_driver.cpio({**files, "run": struct.pack(f"<5I{len(prompt)}I", way, count, len(prompt), SHOW, batch, *prompt)}))
        ram, cma = (3072, 1200) if layers is None else (2048, 512)
        return boot.talk([sys.executable, ROOT / "platform/linux.py", "--npu", str(dim), "--ram", str(ram), "--disk", disk, "--initrd", ramdisk,
                          "--append", f"console=ttyS0 loglevel=5 panic=-1 cma={cma}M", *more], [], TIMEOUT)


def stored(name, prompt, batch):
    """The bytes that the array sends back when it does every product: INT32, whole columns of the array, one sum for each group of inputs"""
    bits, layers, dim, _, count, _ = ITEMS[name]
    c = json.loads((MODEL / "config.json").read_text())
    n, inter, heads, kv, d = (c[k] for k in ("hidden_size", "intermediate_size", "num_attention_heads", "num_key_value_heads", "head_dim"))
    up = lambda x: -(-x // dim) * dim  # noqa: E731
    one = sum(up(outs) * (ins // 128 if bits == 4 else 1)
              for outs, ins in ((heads * d, n), (kv * d, n), (kv * d, n), (n, heads * d), (inter, n), (inter, n), (n, inter)))
    passes = [(at, min(batch, prompt - at)) for at in range(0, prompt, batch)] + [(prompt + i, 1) for i in range(count - 1)]
    return 4 * ((layers or c["num_hidden_layers"]) * sum(rows * (one + heads * (up(at + rows) + up(d))) for at, rows in passes) + count * up(c["vocab_size"]))


def result(way, count, back, text):
    """(problems, tokens, hashes, [[(token, logit)] for each step])"""
    find = lambda x: re.findall(x, text, re.M)  # noqa: E731
    tokens, hashes = [int(x) for x in find(r"^TOKEN (\d+)$")], find(r"^HASH (-?\d+)$")
    top = [(int(a), int(b) / 1e4) for a, b in find(r"^top (\d+)\n  logit/10000 (-?\d+)$")]
    bad = [" ".join(x.split()) for x in find(r"^DIFFERENT .*$")] + find(r"^(.*)\nBROKEN ")
    kernel = find(r"^\[ *\d+\.\d+\] (?!cpu\d+: rdtime lacks|reboot: |npu: loading out-of-tree module taints kernel|hrtimer: interrupt took \d+ ns)(.*)$")
    bad += [f"kernel: {x}" for x in kernel]
    sent = [int(x) for x in find(r"^bytes from the array (\d+)$")]
    if f"\nDONE {count}\n" not in text or not len(tokens) == len(hashes) == count or len(top) != count * SHOW or len(sent) != 1:
        bad.append("it did not run to the end")
    elif sent[0] != (back if way & NPU else 0):
        bad.append(f"{sent[0]} bytes from the array, not {back if way & NPU else 0}")
    return bad, tokens, hashes, [top[i:i + SHOW] for i in range(0, len(top), SHOW)]


def compare(name, prompt, tokens, top, llm):
    """(problems, evidence): the floating point against the simulation on the host"""
    bits, layers, *_ = ITEMS[name]
    r = subprocess.run([sys.executable, llm / "reference.py", MODEL, "--bits", str(bits), *(["--layers", str(layers)] if layers else [])], capture_output=True, text=True,
                       input=json.dumps({"tokens": prompt + tokens[:-1], "ask": [[t for t, _ in x] for x in top]}))
    if r.returncode:
        raise check_npu.Broken(f"reference.py: {r.stderr[-800:]}")
    x = json.loads(r.stdout)
    # a token that only the simulation has among the best: its logit here is not above the last one shown
    far = {k: [max([abs(a - b) for a, (_, b) in zip(mine, its)] + [b - its[-1][1] for t, b in best if t not in dict(its)])
               for mine, best, its in zip(x[k]["logits"], x[k]["best"], top)] for k in x}
    says = [f"largest difference to the {k} model at each step: {' '.join(f'{v:.4f}' for v in far[k])}; best tokens {[b[0][0] for b in x[k]['best']]}" for k in x]
    d = far["quantized"]
    bad = []
    if statistics.median_high(d) > (CLOSE if layers == 1 else MIDDLE):
        bad.append(f"the logits are not those of the simulation: half of the steps differ by more than {statistics.median_high(d):.4f}")
    if max(d) > (NEAR if layers == 1 else FAR):
        bad.append(f"the logits are far from the simulation: {max(d):.2f}")
    return bad, "\n".join(says)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only", nargs="*", choices=ITEMS)
    ap.add_argument("--llm", type=pathlib.Path, default=LLM)
    ap.add_argument("--driver", type=pathlib.Path, default=module.SRC)
    ap.add_argument("--machine")
    ap.add_argument("--modules")
    a = ap.parse_args()
    a.llm, a.driver, only = a.llm.resolve(), a.driver.resolve(), a.only or list(ITEMS)
    absent = [p for p in (".tools/qbox/COMMIT", ".tools/image/RELEASE", ".tools/qwen3/REVISION", "build/platform/rv_npu.dylib", *module.NEEDS) if not (ROOT / p).exists()]
    for x in ("numpy", "torch", "transformers", "tokenizers", "safetensors"):
        if subprocess.run([sys.executable, "-c", f"import {x}"], capture_output=True).returncode:
            absent.append(f"{x} for this Python")
    if absent:
        return status.write("platform-llm", [status.item("tools", "NOT_RUN", reason=f"missing: {', '.join(map(str, absent))}")])
    from tokenizers import Tokenizer
    prompts = {n: Tokenizer.from_file(str(MODEL / "tokenizer.json")).encode(ITEMS[n][3], add_special_tokens=False).ids for n in only}
    more = [x for k in ("machine", "modules") if getattr(a, k) for x in (f"--{k}", getattr(a, k))]
    (ROOT / "build").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ROOT / "build") as d, ThreadPoolExecutor(4) as pool, ThreadPoolExecutor(3) as judges:
        work = pathlib.Path(d)
        disk = {k: work / f"int{k[0]}-{k[1]}.bin" for k in {ITEMS[n][:2] for n in only}}
        try:
            files = {"init": program(work / "init", a.llm, a.driver).read_bytes(), "npu.ko": module.module(a.driver, work / "module").read_bytes()}
            for (bits, layers), f in disk.items():
                r = subprocess.run([sys.executable, a.llm / "convert.py", MODEL, f, "--bits", str(bits), *(["--layers", str(layers)] if layers else [])], capture_output=True, text=True)
                if r.returncode:
                    raise check_npu.Broken(f"convert.py: {r.stderr[-800:]}")
        except (check_npu.Broken, module.Broken) as e:
            return status.write("platform-llm", [status.item("build", "FAIL", reason=str(e))])
        runs = {(n, w): pool.submit(talk, *w, n, disk[ITEMS[n][:2]], files, prompts[n], more) for n in only for w in ITEMS[n][5]}
        wrong = {k: judges.submit(weights, f, k[0]) for k, f in disk.items()}

        def one(name):
            _, _, _, _, count, ways = ITEMS[name]
            bad, log, got = [f"convert.py: {x}" for x in wrong[ITEMS[name][:2]].result()], [], []
            try:
                for w in ways:
                    log.append(runs[name, w].result())
                    b, *x = result(w[0], count, stored(name, len(prompts[name]), w[1]), log[-1])
                    bad += b
                    got.append(x)
                if len({len(x[0]) for x in got}) == 1 and any(x != got[0] for x in got):
                    i = next(i for i in range(count) if any((x[0][i], x[1][i]) != (got[0][0][i], got[0][1][i]) for x in got))
                    bad.append(f"the two runs differ from token {i} on: {got[0][0][i]} and {got[1][0][i]}")
                if not bad:
                    b, says = compare(name, prompts[name], got[0][0], got[0][2], a.llm)
                    bad += b
                    log.append(says)
            except (check_npu.Broken, boot.Broken) as e:
                text = e.args[1] if len(e.args) > 1 else ""
                bad += [*re.findall(r"Kernel panic.*", text)[:1], e.args[0]]
                log.append(text)
            return status.item(name, "FAIL" if bad else "PASS", reason="; ".join(bad[:8]) + f" ({len(bad)} in all)" * (len(bad) > 8) or None, evidence="\n".join(log))
        items = list(judges.map(one, only))
    return status.write("platform-llm", items)


if __name__ == "__main__":
    sys.exit(main())
