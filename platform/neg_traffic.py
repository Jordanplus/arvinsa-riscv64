#!/usr/bin/env python3
"""Negative tests of platform-traffic: break the plugin, the array, the driver, the runtime or the program of `known` in one place; the item
must FAIL for the reason that is named. In the cases of the driver and the runtime the results of the array stay right.

Usage: neg_traffic.py [WORD...]   only the cases with one of these words in the name"""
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

OUT = ROOT / "build/neg/platform-traffic"
KNOWN, PARTS, ONE, L8, L4 = "known", "functions", "one-16", "llm-int8-64", "llm-int4-64"
driver, program = copy("--driver", "sw/npu/driver", "npu.c"), copy("--known", "platform/traffic_test", "main.c")
array, model = copy("--llm", "sw/llm", "matmul_npu.c"), copy("--llm", "sw/llm", "main.c")


def plugin(d, old, new):
    return ["--plugin", build.plugin("traffic", src=changed(ROOT / "platform/traffic.c", d / "traffic.c", old, new), out=d)]


def shared(d, old, new):
    """What both plugins of this directory use"""
    changed(ROOT / "platform/hart.h", d / "hart.h", old, new)
    return ["--plugin", build.plugin("traffic", src=pathlib.Path(shutil.copy(ROOT / "platform/traffic.c", d)), out=d)]  # finds the hart.h next to it first


def counter(d, old, new):
    shutil.copytree(ROOT / "vp/count", d / "count")
    changed(ROOT / "vp/count/count.c", d / "count/count.c", old, new)
    return ["--count", d / "count"]


def parts(d, old, new):
    return ["--functions", changed(ROOT / "platform/functions_test/main.c", d / "main.c", old, new)]


def unit(d, old, new):
    shutil.copy(ROOT / "build/platform/rv_hart.dylib", d)
    build.build("rv_npu", src=changed(ROOT / "platform/rv_npu.cc", d / "rv_npu.cc", old, new), out=d)
    return ["--modules", d]


def line(what):
    """Lines of this kind differ, and no others"""
    return rf"('{what} [^']*' is (not expected|missing)(; )?)+( \(\d+ in all\))?"


END = r"the plugin did not get to its end, or is not sure: .*"
POLL = r"polling: {} was read \d+ times, more than \d+.*"
SLEPT = r"polling: the program slept \d+ times, for \d+ interrupts"
OWN = r"polling: the driver waits with \d+ pause or wrs\.\*"
POLITE = SLEPT + "; " + OWN
WAIT = "left = wait_event_killable_timeout(npu->wait, atomic_read(&npu->events), PATIENCE);"
CASES = [  # name, item, what to break, how, the reason
    # one error in each of the four numbers: the acceptance test of E2-4
    ("the plugin counts a command twice", KNOWN, plugin, ("add(&commands[now()][i][2 * (op - LOAD)], 1);", "add(&commands[now()][i][2 * (op - LOAD)], 2);"), line("commands")),
    ("the plugin counts accesses of the DMA, not bytes", KNOWN, plugin, ("[write ? WRITTEN : READ], next - addr);", "[write ? WRITTEN : READ], 1);"), line("memory")),
    ("the plugin misses cbo.clean", KNOWN, plugin, ("if (op < CBOS) {", "if (op < CBOS && op != CLEAN) {"), line("memory")),
    ("the plugin misses the registers that are read", KNOWN, plugin, ("[reg / 4][write], 1);", "[reg / 4][write], write);"), line("register")),

    ("reads and writes change places", KNOWN, plugin, ("[write ? WRITTEN : READ]", "[write ? READ : WRITTEN]"), line("memory")),
    ("rows are not counted", KNOWN, plugin, ("v >> 16);", "v >> 17);"), line("commands")),
    ("a refused command counts as taken", KNOWN, plugin, ("if (done && op >= LOAD", "if (op >= LOAD"), line("commands")),
    ("the second array counts for the first", KNOWN, plugin, ("int i = n ? atoi(n + 1) : ARRAYS;", "int i = n ? 0 : ARRAYS;"), line("(commands|register)")),
    ("a transfer belongs to the region of its first byte", KNOWN, plugin, ("next = MIN(end, addr / LINE * LINE + LINE);", "next = end;"), line("memory")),
    ("what is outside the RAM is not seen", KNOWN, plugin, ("    for (uint64_t end = addr + size, next;", "    if (addr - RAM >= ram) {\n        return;\n    }\n    for (uint64_t end = addr + size, next;"), line("memory")),
    ("a mark ends with the first page", KNOWN, plugin, ("at < end; at = next) {\n        next = MIN(end, at", "at < end; at = end) {\n        next = MIN(end, at"), line("memory")),
    ("a mark takes the page behind for the next one", KNOWN, plugin, ("        if (qemu_plugin_translate_vaddr(at, &addr) &&", "        if (qemu_plugin_translate_vaddr(end - size, &addr) && (addr += at - (end - size)) &&"), END + "|" + line("memory")),
    ("a mark is one line too long", KNOWN, plugin, ("(next - at) / LINE);", "(next - at) / LINE + 1);"), line("memory")),
    ("the last mark does not replace the one before", KNOWN, plugin, ("            memset(region + (addr - RAM) / LINE, GPOINTER_TO_INT(n)", "            if (!region[(addr - RAM) / LINE]) memset(region + (addr - RAM) / LINE, GPOINTER_TO_INT(n)"), line("memory")),
    ("the plugin misses the marks of phases", KNOWN, plugin, ("PHASE = 0x02013", "PHASE = 0x02014"), line("(commands|register|memory)")),
    ("the plugin misses the marks of regions", KNOWN, plugin, ("REGION = 0x52013", "REGION = 0x52014"), line("memory")),
    ("the plugin watches hart 0 only", KNOWN, plugin, ("    if (addr) {\n        add(&memory", "    if (addr && !hart) {\n        add(&memory"), line("memory")),
    ("cbo.inval and cbo.flush change places", KNOWN, plugin, ("[CBO + (GPOINTER_TO_INT(what) & 7)]", "[CBO + ((GPOINTER_TO_INT(what) & 7) == CLEAN || (GPOINTER_TO_INT(what) & 7) == ZERO ? GPOINTER_TO_INT(what) & 7 : 2 - (GPOINTER_TO_INT(what) & 7))]"), line("memory")),
    ("two harts lose some of what they count at the same time", KNOWN, shared, ("__atomic_fetch_add(to, n, __ATOMIC_RELAXED);", "*(volatile uint64_t *)to += n;"), line("memory")),
    ("the plugin misses pause", KNOWN, plugin, ("PAUSE = 0x0100000f", "PAUSE = 0x0200000f"), line("relax")),
    ("the plugin misses wrs.sto", KNOWN, plugin, ("WRS_STO = 0x01d00073", "WRS_STO = 0x01d00074"), line("relax")),
    ("a mark is on a page that is not mapped", KNOWN, program, ("  MAPPED(cbo(CLEAN, v + PAGE, 3)),", "  MAPPED(REGION(v + 2 * PAGE, LINE, 3)), MAPPED(cbo(CLEAN, v + PAGE, 3)),"), END),
    ("a cbo.clean is on a page that is not mapped", KNOWN, program, ("  cbo(CLEAN, far + LINE, 3), cbo(CLEAN, far + 2 * LINE, 0),", "  expect_fault = 1, MAPPED(({ __asm__ volatile(\"cbo.clean (%0)\" ::\"r\"(v + 2 * PAGE) : \"memory\"); }));\n  cbo(CLEAN, far + LINE, 3), cbo(CLEAN, far + 2 * LINE, 0),"), END),
    ("the plugin did not understand something", KNOWN, plugin, ("    region = g_malloc0", "    errors = 1;\n    region = g_malloc0"), END),
    ("the plugin loses its last line", KNOWN, plugin, ('"\\nend\\n", errors);', '"\\n", errors);'), END),

    ("the array does not say what a hart writes", KNOWN, unit, ("if (rv_npu_told) rv_npu_told(name(), t.is_write()", "if (rv_npu_told && !t.is_write()) rv_npu_told(name(), t.is_write()"), line("(commands|register)")),
    ("the array says that it takes every command", KNOWN, unit, ("|| m_taken));", "|| true));"), line("commands")),
    ("the array tells of a part of each transfer", KNOWN, unit, ("addr, data.size());\n        dma", "addr, p_dim);\n        dma"), line("memory")),
    ("the array does not tell of its transfers", KNOWN, unit, ("if (rv_npu_watch) rv_npu_watch(name()", "if (false) rv_npu_watch(name()"), line("memory")),
    ("the array has no place for the plugin", KNOWN, unit, ("void (*rv_npu_told)(const char* array, bool write, uint32_t reg, uint32_t value, bool done) = nullptr;",
                                                            "void (*rv_npu_other)(const char* array, bool write, uint32_t reg, uint32_t value, bool done) = nullptr;\n#define rv_npu_told rv_npu_other"), END),

    ("the driver reads STATUS until there is room", ONE, driver, (WAIT, "while (sent < n && !atomic_read(&npu->events) && !readl(npu->regs + STATUS));\n		" + WAIT), POLL.format("STATUS")),
    ("the driver reads STATUS until there is room, politely", L8, driver, (WAIT, "while (sent < n && !atomic_read(&npu->events) && !readl(npu->regs + STATUS)) cpu_relax();\n		" + WAIT), POLITE),
    ("the driver reads IRQ_STATUS until something has happened", ONE, driver, (WAIT, "while (!atomic_read(&npu->events) && !readl(npu->regs + IRQ_STATUS)) cpu_relax();\n		" + WAIT), POLL.format("IRQ_STATUS")),
    ("the driver reads how much is left", ONE, driver, (WAIT, "while (sent == n && !atomic_read(&npu->events) && readl(npu->regs + OUT + BEATS)) cpu_relax();\n		" + WAIT), OWN + r"; polling: registers were read that the driver has no use for: .*"),
    ("the driver waits in a loop without the registers", L8, driver, (WAIT, "while (!atomic_read(&npu->events)) barrier();\n		" + WAIT), r"(polling: \d+ instructions of the kernel in (prompt|answer), more than \d+; )+" + SLEPT),
    ("the driver does the same politely", L8, driver, (WAIT, "while (!atomic_read(&npu->events)) cpu_relax();\n		" + WAIT), POLITE),
    ("the driver does so only at the end of a job", L8, driver, (WAIT, "while (sent == n && !atomic_read(&npu->events)) cpu_relax();\n		" + WAIT), POLITE),
    ("the driver does so with udelay()", L8, driver, (WAIT, "while (sent == n && !atomic_read(&npu->events)) udelay(1);\n		" + WAIT, "#include <linux/bitmap.h>\n", "#include <linux/bitmap.h>\n#include <linux/delay.h>\n"), SLEPT),
    ("the driver does so politely, without a model", ONE, driver, (WAIT, "while (!atomic_read(&npu->events)) cpu_relax();\n		" + WAIT), OWN),
    ("the driver looks for events itself", ONE, driver, (WAIT, "disable_irq(npu->irq);\n		while (!atomic_read(&npu->events)) { u32 e = readl(npu->regs + IRQ_STATUS); writel(e, npu->regs + IRQ_STATUS); atomic_or(e, &npu->events); }\n		enable_irq(npu->irq);\n		" + WAIT), r"polling: IRQ_STATUS was written \d+ times for \d+ events"),
    ("the driver cleans the inputs twice", ONE, driver, ("		npu_sync(npu, &in, true);\n", "		npu_sync(npu, &in, true);\n		npu_sync(npu, &in, true);\n"), r"all cbo\.clean: \d+, not \d+"),
    ("the driver does not invalidate the outputs", ONE, driver, ("		npu_sync(npu, &out, false);\n", ""), r"all cbo\.inval: 0, not \d+"),

    ("the driver takes no notice of `kept`", ONE, driver, ("kept = (size_t)s->piece[i].kept * npu->dim;", "kept = 0;"), r"all cbo\.clean: \d+, not \d+"),
    ("the driver does not clean new memory", L8, driver, ("	dma_sync_single_for_device(npu->dev, b->dma, b->size, DMA_TO_DEVICE);\n", ""), r"loading, other cbo\.clean: 0, not \d+"),
    ("the runtime never says that the weights are clean", L8, array, ("    x->old_out = x->old_in = ~0u;\n", ""), r"prompt, weights cbo\.clean: \d+, not \d+; answer, weights cbo\.clean: \d+, not 0; .*"),
    ("the runtime says that the weights are clean before they are", L8, array, ("const u32 old = (n + 1)", "const u32 old = 1 ? ~0u : (n + 1)"), r"prompt, weights cbo\.clean: 0, not \d+; prompt, keys and values cbo\.clean: 0, not \d+; answer, keys and values cbo\.clean: 0, not \d+"),
    ("the runtime takes the cache for clean", L8, model, ("    mk.out = mv.in = mv.group = all;\n", "    mk.out = mv.in = mv.group = all, mk.old_out = ~0u;\n"), r"(prompt, keys and values cbo\.clean: \d+, not \d+; )?answer, keys and values cbo\.clean: \d+, not \d+"),
    ("the runtime has all values cleaned", L8, array, ("x->old_in = in0;", "x->old_in = 0;"), r"prompt, keys and values cbo\.clean: \d+, not \d+; answer, keys and values cbo\.clean: \d+, not \d+"),
    ("the runtime has the outputs cleaned", L8, array, ("beats, beats };", "beats, 0 };"), r"prompt, outputs cbo\.clean: \d+, not 0; answer, outputs cbo\.clean: \d+, not 0"),
    ("the runtime writes the weights again", L8, model, ("  linear(x, rows, &l->gate, g),", "  if (how & NPU) npu_pack(&l->gate.m, 0, l->gate.m.out, 0, l->gate.m.in);\n  linear(x, rows, &l->gate, g),"), r"prompt, weights cbo\.clean: \d+, not \d+; answer, weights cbo\.clean: \d+, not 0.*"),
    ("the runtime loads the weights twice", L8, array, ("        if (t % TILES == 0) c[nc++] = (struct npu_command){ slot, 0, (all - t < TILES ? all - t : TILES) * D << 16 | LOAD };",
                                                         "        if (t % TILES == 0) for (int twice = 0; twice < 2; twice++) c[nc++] = (struct npu_command){ slot, 0, (all - t < TILES ? all - t : TILES) * D << 16 | LOAD };",
                                                         "      in[ni++] = (struct npu_piece){ weights.offset + x->packed + n * x->step, all * D, old < all * D ? old : all * D };\n",
                                                         "      for (u32 t = 0; t < all; t += TILES) for (int twice = 0; twice < 2; twice++) in[ni++] = (struct npu_piece){ weights.offset + x->packed + n * x->step + (u64)t * D * D, (all - t < TILES ? all - t : TILES) * D, old == ~0u ? (all - t < TILES ? all - t : TILES) * D : 0 };\n",
                                                         "longest = all / TILES + 1 +", "longest = 2 * (all / TILES + 1) +"),
     r"prompt LOAD: \(\d+, \d+\), not \(\d+, \d+\); prompt, weights cbo\.clean: \d+, not \d+; prompt, weights read: \d+, not \d+; .*"),
    ("the runtime takes the cache for weights", L4, array, ("REGION(weights.at + fixed, bytes - fixed, CACHE);", "REGION(weights.at + fixed, bytes - fixed, WEIGHTS);"), r"prompt, weights cbo\.clean: .*"),
    ("the runtime stays on another hart than the interrupts", L8, model, ("const u64 first = 1;", "const u64 first = 2;"), r"wrong hart: \d+ instructions of the firmware in prompt, for \d+ interrupts; wrong hart: \d+ .* in answer, for \d+ interrupts"),
    ("the runtime does not say when the prompt is over", L4, model, ("    PHASE(ANSWER);\n", ""), r"answer LOAD: 0, not .*"),
    ("the functions are not those that run", L4, model, ("PART static float quantize(", "static inline __attribute__((always_inline)) float quantize("), r"no function for .*|functions: .*"),

    ("count.c takes some groups for another", PARTS, counter, ("N_CLASSES + group - 1, last", "N_CLASSES + (group > 3 ? 3 : group) - 1, last"), r"group 3: \d+, known answer 18045; group 4: 0, known .*"),
    ("the function of a group does more", PARTS, parts, ("CALL(12), CALL(13)", "CALL(12), CALL(12), CALL(13)"), r"group 12: 144090, known answer 72045"),
    ("the program leaves something out", KNOWN, program, ("  PHASE(3), of_pages();\n", "  PHASE(3), (void)of_pages;\n"), r"\d+ lines are expected, not 246"),
    ("the program expects something else", KNOWN, program, ("moved[phase][6][READ] += 3 * LINE", "moved[phase][6][READ] += 4 * LINE"), line("memory")),
]


def run(d, items, args):
    d.mkdir(parents=True, exist_ok=True)
    subprocess.run([sys.executable, ROOT / "flow/status.py", "run", "platform-traffic", "--", sys.executable, ROOT / "platform/check_traffic.py", "--only", *items, *args, "--vectors", OUT / "vectors"],
                   capture_output=True, env={**os.environ, "STATUS_DIR": str(d.relative_to(ROOT))})
    return {x["id"]: (x["status"], x["reason"] or "") for x in json.loads((d / "platform-traffic.json").read_text())["items"]}


def one(x):
    i, (_, item, change, how, _) = x
    d = OUT / f"{i:02}"
    d.mkdir(parents=True)
    got = run(d, [item], change(d, *how))
    return got.get(item) or got.get("build") or ("", str(got))


def main():
    pick = [c for c in CASES if not sys.argv[1:] or any(w in c[0] for w in sys.argv[1:])]
    shutil.rmtree(OUT, ignore_errors=True)
    check_npu.make_vectors(OUT / "vectors")
    base = run(OUT / "base", [KNOWN, PARTS, ONE, L8, L4], [])
    if {s for s, _ in base.values()} != {"PASS"}:
        print(f"baseline is not PASS: {base}")
        return 1
    failed = 0
    with ThreadPoolExecutor(6) as pool:
        for (name, *_, words), (st, why) in zip(pick, pool.map(one, enumerate(pick))):
            ok = st == "FAIL" and re.fullmatch(words, why, re.S) is not None
            failed += not ok
            print(f"  {'PASS' if ok else 'FAIL'}  {name}: {why[:110 if ok else 600] or st}", flush=True)
    print(f"neg-platform-traffic: {len(pick) - failed}/{len(pick)} PASS" + f", {len(CASES) - len(pick)} not run" * (len(pick) != len(CASES)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
