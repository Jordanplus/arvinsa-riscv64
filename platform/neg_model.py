#!/usr/bin/env python3
"""Negative tests of platform-llm: break the converter, the runtime, the reference, the driver or the array in one place; the item must
FAIL for the reason that is named."""
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "platform")]
import build  # noqa: E402
from neg_npu import changed  # noqa: E402

OUT = ROOT / "build/neg/platform-llm"
L8, L4, S8, S4 = "layer-int8-64", "layer-int4-64", "layer-int8-16", "layer-int4-16"
DIFFERENT = r"DIFFERENT inputs \d+; .*"
SIMULATION = r"the logits are (not those of|far from) the simulation.*"
RUNS = r"the two runs differ from token \d+ on: .*"
CONVERTER = r"convert\.py: .*"


def llm(name):
    def change(d, *pairs):
        shutil.copytree(ROOT / "sw/llm", d / "src", ignore=shutil.ignore_patterns("__pycache__"))
        for old, new in zip(pairs[::2], pairs[1::2]):
            changed(d / "src" / name, d / "src" / name, old, new)
        return ["--llm", d / "src"]
    return change


def driver(d, old, new):
    shutil.copytree(ROOT / "sw/npu/driver", d / "src")
    changed(d / "src/npu.c", d / "src/npu.c", old, new)
    return ["--driver", d / "src"]


def module(d, old, new):
    shutil.copy(ROOT / "build/platform/rv_hart.dylib", d)
    build.build("rv_npu", src=changed(ROOT / "platform/rv_npu.cc", d / "rv_npu.cc", old, new), out=d)
    return ["--modules", d]


array, cpu, model, converter = llm("matmul_npu.c"), llm("matmul_cpu.c"), llm("main.c"), llm("convert.py")
CASES = [  # name, item, what to break, how, the reason
    # the four of the plan: tiles, scales, WHI, ACCUM
    ("a tile of A is one row off", S8, array, ("((t * halves + h) * m + i), at + i,", "((t * halves + h) * m + (i ? i - 1 : i)), at + i,"), DIFFERENT),
    ("the scales of the groups are mixed up", L4, model, ("p->s[(u64)n * g + k];", "p->s[(u64)n * g + (g - 1 - k)];"), SIMULATION),
    ("WHI is never set", L4, array, ("(h ? WHI : 0)", "0"), DIFFERENT),
    ("the first tile of a sum adds too", L8, array, ("(t % tiles || h ? ACCUM : 0)", "(t || h || n ? ACCUM : 0)"), DIFFERENT),

    ("no tile adds", L8, array, ("(t % tiles || h ? ACCUM : 0)", "0"), DIFFERENT),
    ("a group adds to the one before", L4, array, ("(t % tiles || h ? ACCUM : 0)", "(t % (2 * tiles) || h ? ACCUM : 0)"), DIFFERENT + r"|NPU_RUN -22; .*"),
    ("INT4 weights without the W4 mode", L4, array, ("(halves == 2 ? W4 : 0)", "0"), DIFFERENT),
    ("every tile uses the weights of the first", L8, array, ("(h || i ? 0 : WLOAD)", "(h || i || t ? 0 : WLOAD)"), DIFFERENT),
    ("the two halves of a byte change places", L4, array, ("k / D % 2 ?", "!(k / D % 2) ?"), DIFFERENT),
    ("the last inputs of a tile are not packed", S8, array, ("for (u32 k = in0; k < in0 + ins; k++) to[(u64)k * D] = w[k];", "for (u32 k = in0; k < in0 + ins; k++) to[(u64)k * D] = k % D == D - 1 ? 0 : w[k];"), DIFFERENT),
    ("the weights start one tile late", S4, array, ("weights.offset + x->packed + n * x->step", "weights.offset + x->packed + n * x->step + D * D"), DIFFERENT),
    ("the weights are loaded over the end of A", S8, array, ("sp + t % (2 * TILES) * D, g", "sp - 8 * D + t % (2 * TILES) * D, g"), DIFFERENT),
    ("the rows after the first part of A are read again", S8, array, ("a[(u64)(m0 + i) * x->in", "a[(u64)i * x->in"), DIFFERENT),
    ("a job forgets where its outputs begin", S8, array, ("for (u32 v = first; v <= n; v++)", "for (u32 v = 0; v <= n - first; v++)"), DIFFERENT),
    ("the reference leaves out an input", L8, cpu, ("k < end; k++", "k < end - 1; k++"), DIFFERENT),
    ("a new value does not reach the packed cache", L8, model, (", npu_pack(&mv, 0, d, at, rows);", ";"), DIFFERENT),
    ("a new key does not reach the packed cache", L8, model, ("npu_pack(&mk, at, rows, 0, d), ", ""), DIFFERENT),

    ("the head has the scale of another token", L8, model, ("y[(u64)i * out + n] = sum * row_scale[i];", "y[(u64)i * out + n] = sum * row_scale[i] * (out > 100000 && n % 2 ? 1.01f : 1);"), SIMULATION),
    ("the positions start at 1", L8, model, ("rotate(q + (i * heads + j) * d, at + i);", "rotate(q + (i * heads + j) * d, at + i + 1);"), SIMULATION),
    ("a token sees the next one", "batch", model, ("const u32 seen = at + i / twins + 1;", "const u32 seen = at + i / twins + 1 < all ? at + i / twins + 2 : all;"), RUNS),
    ("the scale of the values is left out", L8, model, ("w[n] *= c[j].vs[n] / sum;", "w[n] *= c[j].vs[0] / sum;"), SIMULATION),
    ("softmax without the root of d", L8, model, ("const float by = 1 / root(d);", "const float by = 1 / root(d + 2);"), SIMULATION),
    ("rounding down", L8, model, ("fcvt.w.s %0, %1, rne", "fcvt.w.s %0, %1, rdn"), SIMULATION),
    ("e^x is a little wrong", L8, model, ("1. / 6 + r", "1. / 7 + r"), SIMULATION),
    ("the converter forgets a scale", L4, converter, ("best = [np.where(better, a, b) for a, b in zip((q, s, e), best)]", "best = [np.where(better, a, b) for a, b in zip((q, best[1], e), best)]"), CONVERTER),
    ("the converter changes two tensors", L8, converter, ('"mlp.gate_proj", "mlp.up_proj"', '"mlp.up_proj", "mlp.gate_proj"'), CONVERTER),
    ("one layer of 28 has the norm of another", "int8", model, ("rms(x, rows, n, layer[l].norm2, y)", "rms(x, rows, n, layer[l == 20 ? 2 : l].norm2, y)"), SIMULATION),
    ("one layer of 28 leaves out its MLP", "int8", model, ("x[i] += z[i];\n  }", "x[i] += l == 14 ? 0 : z[i];\n  }"), SIMULATION),
    ("only the last steps are wrong", L8, model, ("rotate(q + (i * heads + j) * d, at + i);", "rotate(q + (i * heads + j) * d, at + i + (at + i > 149));"), SIMULATION),
    ("some logits are too low", L8, model, ("linear(y, 1, &embed, logits);", "linear(y, 1, &embed, logits), logits[7199] = 0;"), SIMULATION),
    ("the table of the positions starts again at 160", L8, converter, ("np.arange(tokens)[:, None]", "(np.arange(tokens) % 160)[:, None]"), CONVERTER),

    ("the array and the reference see different inputs in the whole model", "int8", model, ("const s32 *r = product(bytes, rows, &p->m);", "if (how == CPU && at_layer == 27) bytes[5]++;\n  const s32 *r = product(bytes, rows, &p->m);",
                                                                                         "static float *row_scale;\n", "static float *row_scale;\nstatic u32 at_layer;\n",
                                                                                         "    rms(x, rows, n, layer[l].norm1, y),", "    at_layer = l;\n    rms(x, rows, n, layer[l].norm1, y),"),
     RUNS),
    ("the run with the array does not use it", "int8", model, ("how = run->how;", "how = CPU;"), r"0 bytes from the array, not \d+.*"),
    ("only the first product is by the array", "int8", model, ("if (how & NPU) npu_matmul(a, rows, m, sums);", "if (how == NPU && npu_jobs) cpu_matmul(a, rows, m, sums); else if (how & NPU) npu_matmul(a, rows, m, sums);"),
     r"[1-9]\d* bytes from the array, not \d+.*"),
    ("the program stops early", L8, model, ("i < run->tokens; i++", "i + 1 < run->tokens; i++"), r"it did not run to the end.*"),
    ("the driver swaps the pieces of a job", L8, driver, ("p->offset = b->dma + (p->offset - b->offset);", "p->offset = b->dma;"), DIFFERENT),
    ("the array never says that there is room", L8, module, ("m_irq_status |= QUEUE_READY;", ""), r"NPU_RUN -110; .*"),
]


def run(name, only, args):
    d = OUT / name
    d.mkdir(parents=True, exist_ok=True)
    subprocess.run([sys.executable, ROOT / "flow/status.py", "run", "platform-llm", "--", sys.executable, ROOT / "platform/check_model.py", "--only", *only, *args],
                   capture_output=True, env={**os.environ, "STATUS_DIR": str(d.relative_to(ROOT))})
    return {x["id"]: (x["status"], x["reason"] or "") for x in json.loads((d / "platform-llm.json").read_text())["items"]}


def one(x):
    i, (_, item, change, how, _) = x
    d = OUT / f"{i:02}"
    d.mkdir(parents=True)
    got = run(d.name, [item], change(d, *how))
    return got.get(item) or got.get("build") or ("", str(got))


def main():
    pick = [c for c in CASES if not sys.argv[1:] or any(w in c[0] for w in sys.argv[1:])]  # words of names, to try a few
    shutil.rmtree(OUT, ignore_errors=True)
    base = run("base", sorted({c[1] for c in pick}), [])
    if {s for s, _ in base.values()} != {"PASS"}:
        print(f"baseline is not PASS: {base}")
        return 1
    failed = 0
    with ThreadPoolExecutor(4) as pool:
        for (name, *_, words), (st, why) in zip(pick, pool.map(one, enumerate(pick))):
            ok = st == "FAIL" and re.fullmatch(words, why, re.S) is not None
            failed += not ok
            print(f"  {'PASS' if ok else 'FAIL'}  {name}: {why[:130 if ok else 600]}", flush=True)
    print(f"neg-platform-llm: {len(pick) - failed}/{len(pick)} PASS" + f", {len(CASES) - len(pick)} not run" * (len(pick) != len(CASES)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
