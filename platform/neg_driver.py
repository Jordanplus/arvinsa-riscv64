#!/usr/bin/env python3
"""Negative tests of platform-driver: break the data, the driver, the machine or the test program in one place; the item must FAIL for
the reason that is named."""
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
import check_driver  # noqa: E402
import check_npu  # noqa: E402
from neg_npu import changed, flip  # noqa: E402

OUT = ROOT / "build/neg/platform-driver"
ONE, FOUR, RECOVER = "one-16", "four-16", "timeout"
LINE = r"array \d driver: bad line \d+ got {} want {}, .*"
JOB = r"array \d \w+: bad job \d+ got {} want {}, .*"


def data(d, name, edit):
    shutil.copytree(OUT / "vectors/d16", d / "vectors/d16")
    edit(d / "vectors/d16" / name)
    return ["--vectors", d / "vectors"]


def copy(option, src, name):
    def change(d, *pairs):
        shutil.copytree(ROOT / src, d / "src")
        for old, new in zip(pairs[::2], pairs[1::2]):
            changed(d / "src" / name, d / "src" / name, old, new)
        return [option, d / "src"]
    return change


driver, program = copy("--driver", "sw/npu/driver", "npu.c"), copy("--test", "sw/npu/test", "main.c")


def lua(d, old, new):
    return ["--machine", changed(ROOT / "platform/machine.lua", d / "machine.lua", old, new)]


def module(d, old, new):
    shutil.copy(ROOT / "build/platform/rv_hart.dylib", d)
    build.build("rv_npu", src=changed(ROOT / "platform/rv_npu.cc", d / "rv_npu.cc", old, new), out=d)
    return ["--modules", d]


def rule(old, new="0"):
    """The driver without one of the rules for commands"""
    return driver, (old, new)


WAIT = "wait_event_killable_timeout(npu->wait, atomic_read(&npu->events), PATIENCE)"
PANIC = "Kernel panic - .*"
REFUSED = LINE.format("(0|-5|-110)", "-22")  # the driver took it, and the array may have refused it
CASES = [  # name, machine, what to break, how, the reason
    ("a wrong byte in what is expected", ONE, data, ("gemmini_int8_q16_B.out.bin", flip(-1)), JOB.format(r"\d+", r"\d+")),
    ("a wrong byte in the input", ONE, data, ("hand.in.bin", flip(0)), JOB.format(r"\d+", r"\d+")),
    ("a vector is missing", ONE, data, ("random_00.txt", pathlib.Path.unlink), r"DIM 16: left out .*"),

    ("the driver pushes without looking for room", ONE, driver, ("room = readl(npu->regs + STATUS);", "room = QUEUE;"), JOB.format("-(5|110)", "0")),
    ("the driver does not ask for room", ONE, driver, ("writel(REFILL, npu->regs + QUEUE_WAIT);", ";"), JOB.format("-110", "0")),
    ("the driver does not wait for the DMA", ONE, driver, ("	return s->busy;\n", "	return false;\n"), PANIC),  # a channel that is still busy answers with a bus error
    ("the driver starts a piece before the last is done", ONE, driver, ("if (!s->busy && s->next", "if (s->next"), PANIC),
    ("the driver polls", ONE, driver, (WAIT, "({ u32 e; while (!(e = readl(npu->regs + IRQ_STATUS))) cpu_relax(); writel(e, npu->regs + IRQ_STATUS); atomic_or(e, &npu->events); 1; })",
                                       "writel(IN_DONE | OUT_DONE | DMA_ERROR | QUEUE_READY, npu->regs + IRQ_ENABLE);", "writel(0, npu->regs + IRQ_ENABLE);"), r"interrupts: \[.*"),
    ("the driver does not clear the interrupt", ONE, driver, ("	writel(events, npu->regs + IRQ_STATUS);\n", ""), PANIC),
    ("the driver uses the offset for the address", ONE, driver, ("p->offset = b->dma + (p->offset - b->offset);", "p->offset = b->dma;"), JOB.format(r"-?\d+", r"\d+")),
    ("mmap gives the start of another piece", ONE, driver, ("	vma->vm_pgoff -= b->offset >> PAGE_SHIFT;\n", "	vma->vm_pgoff = 0;\n	b = list_first_entry(&npu->buffers, struct npu_buffer, list);\n"), r"broken: mmap .*"),
    ("the driver complains", ONE, driver, ("	npu_reset(npu);\n	return 0;", "	npu_reset(npu);\n	WARN_ON_ONCE(1);\n	return 0;"), r"kernel: .*"),
    ("the driver uses a symbol that is not there", ONE, driver, ("	npu_reset(npu);\n	return 0;", "	{ extern void nowhere(void); nowhere(); }\n	npu_reset(npu);\n	return 0;"), r"modpost: .*nowhere.*"),

    ("no reset after a timeout", RECOVER, driver, ("		if (ret)\n			npu_reset(npu);\n", ""), r".*bad line \d+ got .*|Kernel panic - .*"),
    ("no reset after a kill", "killed", driver, ("		if (ret)\n			npu_reset(npu);\n", ""), r".*bad line \d+ got .*|Kernel panic - .*"),
    ("no reset after a DMA error", "dma-error", driver, ("		if (ret)\n			npu_reset(npu);\n", ""), r".*bad line \d+ got .*|Kernel panic - .*"),
    ("the reset does not reach the array", RECOVER, driver, ("	writel(1, npu->regs + RESET);\n	readl", "	readl"), r".*bad (job|line) \d+ got .*|Kernel panic - .*"),
    ("the driver ignores a DMA error", "dma-error", driver, ("if (events & DMA_ERROR)", "if (0)"), r".*bad line \d+ got -110 want -5, .*"),
    ("the driver leaves out the high half of an address", FOUR, driver, ("writel(upper_32_bits(p->offset), channel", "writel(0, channel"), JOB.format("-?\\d+", "\\d+") + "|" + LINE.format("-5", "0")),

    ("two programs can open an array", ONE, driver, ("if (test_and_set_bit(0, &npu->open))", "if (0)"), LINE.format(r"\d+", "-16")),
    ("the memory stays after the close", ONE, driver, ("	npu->next = 0;\n", ""), LINE.format("0", "1") + "|" + LINE.format(r"\d+", "0")),
    ("the next one gets the weights of the last", ONE, driver, ("	memset(&npu->now, 0, sizeof(npu->now));\n", ""), LINE.format("(0|-110)", "-22")),
    ("a refused job counts as done", ONE, driver, ("	if (!ret) {\n		npu->now = npu->after;\n", "	npu->now = npu->after;\n	if (!ret) {\n"), LINE.format("(0|-110)", "-22")),
    ("a rule is missing: rows of a LOAD", ONE, *rule("			if (sp + rows > sp_rows)", "			if (0)"), REFUSED),
    ("a rule is missing: rows of a MATMUL", ONE, *rule("rows > npu->dim || ", ""), REFUSED),
    ("a rule is missing: scratchpad of a MATMUL", ONE, *rule("if (!npu_written(a->sp, sp_rows, sp, rows))", "if (0)"), REFUSED),
    ("a rule is missing: accumulator of a MATMUL", ONE, *rule(" || acc + rows > acc_rows)", ")"), REFUSED),
    ("a rule is missing: place of the weights", ONE, *rule("if (!npu_written(a->sp, sp_rows, w, npu->dim))", "if (w > 0xFFFF)"), REFUSED),
    ("a rule is missing: adding to rows that nobody has written", ONE, *rule("(c->push & BIT(3)) && ", "0 && "), LINE.format("0", "-22")),
    ("a rule is missing: rows that nobody has written", ONE, *rule(" && find_next_zero_bit(map, first + rows, first) >= first + rows", ""), LINE.format("0", "-22")),
    ("a rule is missing: no weights", ONE, *rule("if (!a->weights)", "if (0)"), REFUSED),
    ("a rule is missing: rows of a STORE", ONE, *rule("			if (!npu_written(a->acc, acc_rows, acc, rows))\n				return -EINVAL;\n			*out", "			*out"), LINE.format("(0|-110)", "-22")),
    ("a rule is missing: no rows", ONE, *rule("		if (!rows)", "		if (0)"), REFUSED),
    ("a rule is missing: no such command", ONE, *rule("		default:\n			return -EINVAL;", "		default:\n			break;"), REFUSED),
    ("a rule is missing: more kept than there is", ONE, *rule("p->kept > p->beats", "0"), LINE.format("0", "-22")),
    ("a rule is missing: more kept than there is, of an output", ONE, *rule("p->kept > p->beats", "(p->kept > p->beats && s->dir == DMA_TO_DEVICE)"), LINE.format("0", "-22")),
    ("a rule is missing: too few beats", ONE, *rule("return beats ? -EINVAL : 0;", "return 0;"), LINE.format("-?\\d+", "-22")),
    ("a rule is missing: beyond the memory", ONE, *rule("offset - b->offset <= b->size - size", "1"), LINE.format("-?\\d+", "-22")),

    ("the machine never says that there is room", ONE, module, ("m_irq_status |= QUEUE_READY;", ""), JOB.format("-110", "0")),
    ("the arrays have each other's interrupt", FOUR, lua, ('"&plic_0.irq_in_" .. 16 + arrays', '"&plic_0.irq_in_" .. 19 - arrays'), JOB.format("-110", "0") + "|" + LINE.format("-110", "0")),

    ("the program does not look at the margin", ONE, program, ("        for (u32 k = 0; k < dim; k++) check(r, n, to[bytes + k], 0xA5);\n", ""), r"array 0 \w+: ok \d+, not ok \d+.*"),
    ("the program leaves out a test", ONE, program, ("p->ran < n->count &&", "p->ran + 1 < n->count &&"), r"array 0 \w+: None, not ok \d+.*"),
    ("one array after the other", FOUR, program, ("    if (pid) continue;\n", "    if (pid) { sys(WAIT4, -1, 0, 0, 0, 0, 0); continue; }\n"), r"the arrays did not all run at the same time to the end"),
]


def run(name, only, args):
    d = OUT / name
    d.mkdir(parents=True, exist_ok=True)
    more = [] if "--vectors" in args else ["--vectors", OUT / "vectors"]
    subprocess.run([sys.executable, ROOT / "flow/status.py", "run", "platform-driver", "--", sys.executable, ROOT / "platform/check_driver.py", "--only", *only, *args, *more],
                   capture_output=True, env={**os.environ, "STATUS_DIR": str(d.relative_to(ROOT))})
    return {x["id"]: (x["status"], x["reason"] or "") for x in json.loads((d / "platform-driver.json").read_text())["items"]}


def one(x):
    i, (name, item, change, how, _) = x
    d = OUT / f"{i:02}"
    d.mkdir(parents=True)
    got = run(d.name, [item], change(d, *how))
    return got.get(item) or got.get("build") or ("", str(got))


def main():
    pick = [c for c in CASES if not sys.argv[1:] or any(w in c[0] for w in sys.argv[1:])]  # words of names, to try a few
    shutil.rmtree(OUT, ignore_errors=True)
    check_npu.make_vectors(OUT / "vectors")
    base = run("base", [ONE, FOUR, *check_driver.RECOVER], [])
    if {s for s, _ in base.values()} != {"PASS"}:
        print(f"baseline is not PASS: {base}")
        return 1
    failed = 0
    with ThreadPoolExecutor(5) as pool:
        for (name, *_, words), (st, why) in zip(pick, pool.map(one, enumerate(pick))):
            ok = st == "FAIL" and re.fullmatch(words, why, re.S) is not None
            failed += not ok
            print(f"  {'PASS' if ok else 'FAIL'}  {name}: {why[:110 if ok else 600]}", flush=True)
    print(f"neg-platform-driver: {len(pick) - failed}/{len(pick)} PASS" + f", {len(CASES) - len(pick)} not run" * (len(pick) != len(CASES)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
