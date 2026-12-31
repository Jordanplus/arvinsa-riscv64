#!/usr/bin/env python3
"""Negative tests of platform-coherence: break the driver, the plugin, the array or the program of `rules` in one place; the item must FAIL for
the reason that is named. In the cases of the driver the results of the array stay right: nothing but the reports may be wrong.

One change of the driver must PASS: without npu_sync() of the inputs after a job. The array only reads them, so no cache can be wrong."""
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
import check_npu  # noqa: E402
from neg_driver import copy  # noqa: E402
from neg_npu import changed  # noqa: E402

OUT = ROOT / "build/neg/platform-coherence"
ONE, FOUR, RULES, L8 = "one-16", "four-16", "rules", "llm-int8-16"
driver, program, user = copy("--driver", "sw/npu/driver", "npu.c"), copy("--rules", "platform/coherence_test", "main.c"), copy("--test", "sw/npu/test", "main.c")
runtime = copy("--llm", "sw/llm", "matmul_npu.c")


def modules(d):
    for m in ("rv_hart", "rv_npu", "coherence"):
        shutil.copy(ROOT / f"build/platform/{m}.dylib", d)
    return ["--modules", d]


def plugin(d, old, new):
    more = modules(d)
    (d / "coherence.dylib").unlink()
    build.plugin(src=changed(ROOT / "platform/coherence.c", d / "coherence.c", old, new), out=d)
    return more


def shared(d, old, new):
    """The same for what the plugins share"""
    more = modules(d)
    (d / "coherence.dylib").unlink()
    changed(ROOT / "platform/hart.h", d / "hart.h", old, new)
    build.plugin(src=shutil.copy(ROOT / "platform/coherence.c", d), out=d)  # finds the hart.h next to it first
    return more


def array(d, old, new):
    more = modules(d)
    (d / "rv_npu.dylib").unlink()
    build.build("rv_npu", src=changed(ROOT / "platform/rv_npu.cc", d / "rv_npu.cc", old, new), out=d)
    return more


def only(*rules):
    """These reports and nothing else is wrong"""
    names = ", ".join(rf"'{r}': \d+" for r in rules)
    return rf"\d+ reports; of the first \d+: \{{{names}\}}, first {rules[0]} \w+ .*(?<!all\))"


def differs(got, want):
    return rf"report \d+ is {got}, not {want}; \d+ reports, not \d+(; .*)?"


def rule(name):
    return rf"\('{name}', '\w+'\)"


ANY = r"(None|\('[\w-]+', '\w+'\))"
BEFORE = "		npu_sync(npu, &in, true);\n		npu_sync(npu, &out, true);\n		ret = npu_execute(npu, c, job->n_commands, &in, &out);\n"
RUN = BEFORE.splitlines(keepends=True)
AFTER = "		npu_sync(npu, &in, false);\n		npu_sync(npu, &out, false);\n"
SIZE = "const size_t size = (size_t)s->piece[i].beats * npu->dim,"
KEPT = "kept = (size_t)s->piece[i].kept * npu->dim;"
CLEAN = "  IS(WITH((in[0].kept = 2 * dim, out[0].kept = dim)), 0);            // nothing written since"
NEW = "	dma_sync_single_for_device(npu->dev, b->dma, b->size, DMA_TO_DEVICE);\n"
HOOK = "if (rv_npu_watch) rv_npu_watch(name()"
CASES = [  # name, item, what to break, how, the reason; None: it has to PASS
    ("the driver does not clean the inputs", ONE, driver, (BEFORE, RUN[1] + RUN[2]), only("npu-read-dirty")),
    ("the driver does not clean the outputs", ONE, driver, (BEFORE, RUN[0] + RUN[2]), only("npu-write-dirty")),
    ("the driver does not invalidate the outputs", ONE, driver, (AFTER, AFTER.splitlines(keepends=True)[0]), only("cpu-read-stale")),
    ("the driver does nothing about inputs after the job", ONE, driver, (AFTER, AFTER.splitlines(keepends=True)[1]), None),
    ("the driver cleans the inputs after the job", ONE, driver, (BEFORE, RUN[1] + RUN[2] + RUN[0]), only("npu-read-dirty")),
    ("the driver invalidates the outputs before the job", ONE, driver, (BEFORE, RUN[0] + RUN[1] + "		npu_sync(npu, &out, false);\n" + RUN[2], AFTER, ""), only("cpu-read-stale")),
    ("the driver takes care of the first piece only", ONE, driver, ("	for (i = 0; i < s->count; i++) {\n		const size_t size", "	for (i = 0; i < min(s->count, 1u); i++) {\n		const size_t size"),
     r"\d+ reports; of the first \d+: \{('(npu-read-dirty|npu-write-dirty|cpu-read-stale)': \d+(, )?){3}\}, first .*(?<!all\))"),
    ("the driver leaves out the last row of a piece", ONE, driver, (SIZE, SIZE.replace("npu->dim,", "npu->dim - npu->dim,")), r"\d+ reports; of the first \d+: .*(?<!all\))"),
    ("the driver has the wrong direction for the outputs", ONE, driver, (".done = OUT_DONE, .dir = DMA_FROM_DEVICE", ".done = OUT_DONE, .dir = DMA_TO_DEVICE"), only("cpu-read-stale")),
    ("Linux takes the array for coherent", ONE, driver, ("	npu->dim = readl(npu->regs + DIM);", "	dev->dma_coherent = true;\n	npu->dim = readl(npu->regs + DIM);"),
     r"\d+ reports; of the first \d+: .*(?<!all\))"),

    ("the program keeps what it has written", ONE, user, ("  IS(RUN(good), 0);\n  for", "  IS(WITH(in[0].kept = 2 * dim), 0);\n  for"), r"\d+ reports; of the first \d+: \{'npu-read-dirty': \d+\}, first .*"),
    ("the program keeps one line too many", ONE, user, ("IS(WITH(in[0].kept = dim), 0);", "IS(WITH(in[0].kept = dim + 4), 0);"), r"1 reports; of the first 1: \{'npu-read-dirty': 1\}, first .*"),
    ("the program keeps an output that it has written", ONE, user, (CLEAN, "  *(volatile u8 *)b.at = 1;\n" + CLEAN), r"1 reports; of the first 1: \{'npu-write-dirty': 1\}, first .*"),
    ("the driver keeps one line too many", ONE, driver, (KEPT, KEPT.replace(";", " + 64;")), r"\d+ reports; of the first \d+: \{'npu-read-dirty': \d+, 'npu-write-dirty': \d+\}, first .*"),
    ("the driver cleans only as much as is kept", ONE, driver, ("offset + kept, size - kept, s->dir", "offset, size - kept, s->dir"), r"6 reports; of the first 6: \{'npu-read-dirty': 4, 'npu-write-dirty': 2\}, first .*"),
    ("the driver cleans no output of which something is kept", ONE, driver, ("if (for_device && kept < size)", "if (for_device && kept < size && (s->dir == DMA_TO_DEVICE || !kept))"), r"2 reports; of the first 2: \{'npu-write-dirty': 2\}, first .*"),
    ("the runtime keeps one output too many", L8, runtime, ("(n + 1) * D <= x->old_out ?", "(n + 1) * D <= x->old_out + 1 ?"), r"\d+ reports; of the first \d+: \{'npu-read-dirty': \d+\}, first .*"),
    ("the runtime does not say that there are new keys", L8, runtime, ("  if (out0 < x->old_out) x->old_out = out0;\n", ""), r"\d+ reports; of the first \d+: \{'npu-read-dirty': \d+\}, first .*"),
    ("the runtime does not say that there are new values", L8, runtime, ("  if (in0 < x->old_in) x->old_in = in0;\n", ""), r"\d+ reports; of the first \d+: \{'npu-read-dirty': \d+\}, first .*"),
    ("the runtime writes weights and does not say so", L8, runtime, ("  const u32 per = inputs(x), halves", "  if (x->old_out) *(volatile s8 *)(weights.at + x->packed) = weights.at[x->packed];\n  const u32 per = inputs(x), halves"), r"\d+ reports; of the first \d+: \{'npu-read-dirty': \d+\}, first .*"),
    ("the runtime writes into its outputs", L8, runtime, ("      nc = ni = 0, first = n + 1;\n", "      nc = ni = 0, first = n + 1, *(volatile s8 *)output.at = 0;\n"), r"\d+ reports; of the first \d+: \{'npu-write-dirty': \d+\}, first .*"),
    ("the driver does not clean new memory", ONE, driver, (NEW, ""), r"12 reports; of the first 12: \{'npu-read-dirty': 8, 'npu-write-dirty': 4\}, first .*"),
    ("the driver cleans the first page of new memory", ONE, driver, (NEW, NEW.replace("b->size", "PAGE_SIZE")), r"dirty-lines-cleaned: \d+, not \d+"),
    ("the driver forgets the outputs of a job that was killed", "killed", driver, ("		npu_sync(npu, &out, false);\n", "		if (!ret)\n			npu_sync(npu, &out, false);\n"), only("cpu-read-stale")),
    ("the plugin watches two harts only", FOUR, plugin, ("    if (addr - RAM >= ram) {\n        return;\n    }\n    for", "    if (addr - RAM >= ram || hart > 1) {\n        return;\n    }\n    for"),
     r"dirty-lines-cleaned: \d+, not \d+(; stale-lines-invalidated: .*)?"),
    ("the plugin watches the harts below 4 GiB only", FOUR, plugin, ("    if (addr - RAM >= ram) {\n        return;\n    }\n    for", "    if (addr >> 32 || addr - RAM >= ram) {\n        return;\n    }\n    for"),
     r"dirty-lines-cleaned: \d+, not \d+(; stale-lines-invalidated: .*)?"),
    ("the plugin misses cbo.inval", ONE, shared, ("{0x0000200f,", "{0xffffffff,"), only("cpu-read-stale")),
    ("the array does not tell the plugin", ONE, array, (HOOK, "if (false) rv_npu_watch(name()"), r"npu-read-bytes: 0, not \d+; npu-written-bytes: 0, not \d+; stale-lines-invalidated: \d+, not \d+"),
    ("the array tells the plugin a part", ONE, array, ("addr, data.size());\n        dma", "addr, p_dim);\n        dma"), r"npu-read-bytes: \d+, not \d+; npu-written-bytes: \d+, not \d+; stale-lines-invalidated: \d+, not \d+"),
    ("the array does not say that it is over", RULES, array, ("rv_npu_watch(nullptr, false, 0, 0);", "{}"), r"the plugin did not get to its end: .*"),
    ("the array has no place for the plugin", RULES, array, ("(*rv_npu_watch)(const char* array, bool write, uint64_t addr, uint64_t size) = nullptr;\n}",
                                                              "(*rv_npu_other)(const char* array, bool write, uint64_t addr, uint64_t size) = nullptr;\n}\n#define rv_npu_watch rv_npu_other"), r"the plugin did not get to its end: .*"),

    ("the plugin misses that an array reads a dirty line", RULES, plugin, ("if (change(l, DIRTY, write ? STALE : 0) & DIRTY)", "if (change(l, DIRTY, write ? STALE : 0) & DIRTY && write)"), differs(ANY, rule("npu-read-dirty"))),
    ("the plugin misses that an array writes a dirty line", RULES, plugin, ("if (change(l, DIRTY, write ? STALE : 0) & DIRTY)", "if (change(l, DIRTY, write ? STALE : 0) & DIRTY && !write)"), differs(ANY, rule("npu-write-dirty"))),
    ("the plugin misses that a hart reads a stale line", RULES, plugin, ("if (change(l, STALE, store ? DIRTY : 0) & STALE)", "if (change(l, STALE, store ? DIRTY : 0) & STALE && store)"), differs(ANY, rule("cpu-read-stale"))),
    ("the plugin misses that a hart writes a stale line", RULES, plugin, ("if (change(l, STALE, store ? DIRTY : 0) & STALE)", "if (change(l, STALE, store ? DIRTY : 0) & STALE && !store)"), differs(ANY, rule("cpu-write-stale"))),
    ("the plugin misses that cbo.inval loses something", RULES, plugin, ("if (op == INVAL && old & DIRTY)", "if (0)"), differs(ANY, rule("inval-dirty"))),
    ("the plugin takes no notice of sc", RULES, plugin, ("    if (addr) {\n        touch(hart, addr, 1, true, 0);", "    if (0) {\n        touch(hart, addr, 1, true, 0);"), differs(ANY, ANY)),
    ("the plugin asks for the access of sc", RULES, plugin, ("== 0x1800202f)", "== 0x1800202e)"), r"the program did not get to its end: .*trap 7 at .*"),
    ("the plugin misses cbo.zero", RULES, shared, ("0x0040200f}", "0xffffffff}"), r"report .*cbo\.zero: 0, not \d+"),
    ("cbo.zero leaves a line stale", RULES, plugin, ("op == CLEAN ? DIRTY : DIRTY | STALE", "op == CLEAN || op == ZERO ? DIRTY : DIRTY | STALE"), differs(ANY, ANY)),
    ("cbo.clean invalidates too", RULES, plugin, ("op == CLEAN ? DIRTY : DIRTY | STALE", "DIRTY | STALE"), differs(ANY, rule("cpu-read-stale"))),
    ("cbo.flush does not invalidate", RULES, plugin, ("op == CLEAN ? DIRTY : DIRTY | STALE", "op == CLEAN || op == FLUSH ? DIRTY : DIRTY | STALE"), differs(rule("cpu-(read|write)-stale"), ANY)),
    ("the plugin sees only the first line of an access", RULES, plugin, ("l <= (addr - RAM + size - 1) / LINE; l++) {\n        if (change(l, STALE", "l <= (addr - RAM) / LINE; l++) {\n        if (change(l, STALE"), differs(ANY, ANY)),
    ("the plugin sees one byte too many", RULES, plugin, ("l <= (addr - RAM + size - 1) / LINE; l++) {\n        if (change(l, STALE", "l <= (addr - RAM + size) / LINE; l++) {\n        if (change(l, STALE"), differs(ANY, ANY)),
    ("the plugin sees only the first line of a DMA", RULES, plugin, ("l <= (addr - RAM + size - 1) / LINE; l++) {\n        if (change(l, DIRTY", "l <= (addr - RAM) / LINE; l++) {\n        if (change(l, DIRTY"), differs(ANY, ANY)),
    ("the plugin forgets the second page of an access", RULES, plugin, ("touch(hart, addr, size - first, store, (uint64_t)pc);", ";"), differs(ANY, ANY)),
    ("the second page is taken for the one behind the first", RULES, plugin, ("touch(hart, addr, size - first, store, (uint64_t)pc);", "touch(hart, qemu_plugin_hwaddr_phys_addr(hw) + first, size - first, store, (uint64_t)pc);"), differs(ANY, ANY)),
    ("the plugin takes virtual addresses for physical ones", RULES, plugin, ("addr = qemu_plugin_hwaddr_phys_addr(hw);", "addr = vaddr;"), differs(ANY, ANY)),
    ("the plugin watches hart 0 only", RULES, plugin, ("    if (known) {\n        touch(hart, addr, first", "    if (known && !hart) {\n        touch(hart, addr, first"), differs(ANY, ANY)),
    ("the plugin reports a line again and again", RULES, plugin, ("if (change(l, STALE, store ? DIRTY : 0) & STALE)", "if (change(l, 0, store ? DIRTY : 0) & STALE)"), differs(ANY, ANY)),
    ("the plugin loses its last line", RULES, plugin, ('fprintf(out, "end\\n");', ""), r"the plugin did not get to its end: .*"),
    ("the plugin complains", RULES, plugin, ("    lines = g_malloc0", '    fprintf(stderr, "something\\n");\n    lines = g_malloc0'), r"stderr: \['something'\]"),

    ("the program leaves out a kind of store", RULES, program, ("  { fsw, 1, WRITE }, ", "  "), r"build: .*fsw.*"),
    ("the program leaves out a case", RULES, program, ("  READY(), sd(far), MAPPED(cbo(CLEAN, v + PAGE)), array_reads(far, FOUR);\n", ""), r"the program is another one: .*"),
    ("the program expects something else", RULES, program, ("{ sd_over, 3, WRITE }", "{ sd_over, 1, WRITE }"), differs(rule("npu-read-dirty"), ANY)),
]


def run(d, items, args):
    d.mkdir(parents=True, exist_ok=True)
    subprocess.run([sys.executable, ROOT / "flow/status.py", "run", "platform-coherence", "--", sys.executable, ROOT / "platform/check_coherence.py", "--only", *items, *args, "--vectors", OUT / "vectors"],
                   capture_output=True, env={**os.environ, "STATUS_DIR": str(d.relative_to(ROOT))})
    return {x["id"]: (x["status"], x["reason"] or "") for x in json.loads((d / "platform-coherence.json").read_text())["items"]}


def one(x):
    i, (_, item, change, how, _) = x
    d = OUT / f"{i:02}"
    d.mkdir(parents=True)
    got = run(d, [item], change(d, *how))
    return got.get(item) or got.get("build") or ("", str(got))


def main():
    pick = [c for c in CASES if not sys.argv[1:] or any(w in c[0] for w in sys.argv[1:])]  # words of names, to try a few
    shutil.rmtree(OUT, ignore_errors=True)
    check_npu.make_vectors(OUT / "vectors")
    base = run(OUT / "base", [ONE, FOUR, "killed", RULES, L8], [])
    if {s for s, _ in base.values()} != {"PASS"}:
        print(f"baseline is not PASS: {base}")
        return 1
    failed = 0
    with ThreadPoolExecutor(4) as pool:
        for (name, *_, words), (st, why) in zip(pick, pool.map(one, enumerate(pick))):
            ok = st == "PASS" if words is None else st == "FAIL" and re.fullmatch(words, why, re.S) is not None
            failed += not ok
            print(f"  {'PASS' if ok else 'FAIL'}  {name}: {why[:110 if ok else 600] or st}", flush=True)
    print(f"neg-platform-coherence: {len(pick) - failed}/{len(pick)} PASS" + f", {len(CASES) - len(pick)} not run" * (len(pick) != len(CASES)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
