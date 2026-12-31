#!/usr/bin/env python3
"""platform-traffic: are the numbers of the plugin traffic.c right (commands of the arrays, bytes of their DMA, cbo.*, accesses to their
registers), and those of vp/count/count.c for a system that uses the arrays?

known, known-icount   a bare-metal program (traffic_test/) does all of that in every phase and region, with two arrays, and says what has to come out: every line must be equal
functions             a program for Linux (functions_test/) that calls one function of known length for each group of count.c
one-*, two-*, ...     the machines and jobs of platform-driver, under --icount with both plugins. The results must be right by the rules of
                      platform-driver, and the commands, their rows, the bytes and the cbo.* are those that follow from the jobs
llm-*                 the first layer and the head of Qwen3-0.6B (sw/llm), the same way: commands, bytes and cbo.* of the prompt and of the
                      answer, for inputs, outputs, weights and the cache of keys and values, are those that follow from the shapes of the matrices
whole-*               all layers. Slow, so only with --only; --json keeps the numbers

In all runs of Linux also:
  - the two plugins, which share only how an instruction is recognized, have seen the same number of cbo.*;
  - the driver does not poll the registers: not more interrupts are taken than it has asked for, and IRQ_STATUS and STATUS are not read more
    often than these, the commands and the waits explain. Under --icount a loop that waits runs until the simulator lets the array work,
    which is some 100,000 instructions;
  - no module of Linux, and the driver is the only one, waits with pause or wrs.*, which are in cpu_relax(). The kernel itself does so for its
    locks, a number of times that depends on what else the host does, so this is only written down;
  - llm-* also see a loop that reads only the memory. Without cpu_relax() the kernel needs more instructions for the program than MOST allows.
    With it the hart gives way, in QEMU too, so there are few instructions, but the program sleeps less often than SLEPT of the interrupts,
    also when the cpu_relax() is in a function of the kernel, as in udelay();
  - in llm-* the program runs on the hart that takes the interrupts of the array (D57): otherwise the kernel asks the firmware to wake another
    one, and the firmware needs more than WAKE instructions for an interrupt.
That count.c gives instructions to the right process is for platform-count, which runs the same copy of it.

Not a measure of time.

Usage: check_traffic.py [--only ITEM...] [--json FILE] [--vectors DIR] [--modules DIR] [--plugin FILE] [--driver DIR] [--llm DIR] [--known DIR] [--functions FILE] [--count DIR]
"""
import argparse
import collections
import json
import pathlib
import re
import struct
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / d) for d in ("flow", "spec", "vp/boot", "vp/count", "platform", "sw/npu")]
import boot  # noqa: E402
import btf  # noqa: E402
import check as count  # noqa: E402  the one in vp/count
import check_coherence  # noqa: E402
import check_count  # noqa: E402
import check_driver  # noqa: E402
import check_model  # noqa: E402
import check_npu  # noqa: E402
import functions  # noqa: E402
import kmod as module  # noqa: E402
import share  # noqa: E402
import status  # noqa: E402

KNOWN = ROOT / "platform/traffic_test"
FUNCTIONS = ROOT / "platform/functions_test/main.c"
GROUPS = 12  # of count.c, see PORT in check_count.py
CFLAGS = ("-march=rv64ima_zicsr_zicbom_zicboz -mabi=lp64 -mcmodel=medany -mno-relax -O2 -Wall -Wextra -Werror -ffreestanding "
          "-fno-tree-loop-distribute-patterns -nostdlib -static -Wl,--no-warn-rwx-segments").split()
LINES = 246  # that the program expects; change it together with traffic_test/main.c
DRIVER = "one-4", "one-16", "one-64", "two-64", "four-16", "mixed"
# bits, layers, DIM, prompt, tokens to generate
LLM = {"llm-int8-64": (8, 1, 64, check_model.LONG, 4), "llm-int4-64": (4, 1, 64, check_model.LONG, 4), "llm-int8-16": (8, 1, 16, check_model.SHORT, 3),
       "llm-int4-16": (4, 1, 16, check_model.SHORT, 3), "whole-int8": (8, None, 64, check_model.LONG, 9), "whole-int4": (4, None, 64, check_model.LONG, 9)}
ITEMS = ["known", "known-icount", "functions", *DRIVER, *(n for n in LLM if n[0] == "l")]
KINDS = "LOAD", "MATMUL", "STORE"
MEMORY = "read", "written", "cbo.inval", "cbo.clean", "cbo.flush", "cbo.zero"
REGIONS = {0: "other", 1: "inputs", 2: "outputs", 3: "weights", 4: "keys and values", -1: "outside"}  # of sw/llm/linux.h
PHASES = {0: "before and after", 1: "loading", 2: "prompt", 3: "answer", 4: "choosing"}
CMD_SP, CMD_ACC, CMD_PUSH, STATUS, IRQ_STATUS, IN_BEATS, OUT_BEATS, QUEUE_WAIT = 0, 4, 8, 0xC, 0x1008, 0x1018, 0x1028, 0x1030
# The functions of the program that are counted on their own; what is left of it is "rest"
PARTS = {n: rf"{n}(\.\w+)*" for n in ("npu_matmul", "npu_pack", "quantize", "linear", "attention", "rms", "rotate", "feed", "forward", "load", "main")}
# Instructions of the kernel for a command (with its part of the interrupts) and for a cache line that is cleaned or invalidated. On 2026-12-31
# the right driver needed between 84 % and 97 % of what this gives, in both phases of all items llm-* and whole-*; one run differs from the next by up to 0.4 %
MOST = 540, 5.5
PLACES = "programs and firmware", "modules", "kernel"  # of the lines relax
REFILL = 6  # of sw/npu/driver/npu.c: that many entries of the queue are free when it goes on
NEW = "cbo.flush", "cbo.zero"  # by the kernel, for new memory; not known, so not compared where no region is marked
SDTRIG = "sdtrig=false,debug=false,num-triggers=0"
WAKE = 100  # instructions of the firmware for an interrupt. Seen on 2026-12-31: at most 6 with the program on the hart of the interrupts (D57), 1,670 on another, which has to be woken
SLEPT = 0.98  # of the interrupts have to wake the program. Seen on 2026-12-31: 98.9 % to 99.7 %
TIMEOUT = 300  # for a run that hangs; without other load the longest needs some 30 s

Traffic = collections.namedtuple("Traffic", "commands registers memory relax")


def read(out):
    """Traffic: {(phase, array): {kind: (commands, rows), "refused": n}}, {(phase, array, register): (reads, writes)}, {(phase, region): {what: n}}, {(phase, place): pause and wrs.*}"""
    text = out.read_text() if out.exists() else ""
    if not text.endswith("\nerrors 0\nend\n"):
        raise check_npu.Broken(f"the plugin did not get to its end, or is not sure: {text[-200:]!r}")
    t = Traffic({}, {}, {}, {})
    for line in text.splitlines()[:-2]:
        kind, phase, *rest = line.split()
        a, *n = (int(x, 0) for x in rest)
        if kind == "commands":
            t.commands[int(phase), a] = {**{k: (n[2 * i], n[2 * i + 1]) for i, k in enumerate(KINDS)}, "refused": n[6]}
        elif kind == "relax":
            t.relax[int(phase), PLACES[a]] = sum(n)
        elif kind == "register":
            t.registers[int(phase), a, n[0]] = n[1], n[2]
        else:
            t.memory[int(phase), a] = dict(zip(MEMORY, n, strict=True))
    return t


def known(work, src, modules, plugin, icount):
    """(problems, evidence)"""
    name = "known-icount" if icount else "known"
    elf, out = work / f"{name}.elf", work / f"{name}.txt"
    r = subprocess.run([ROOT / ".tools" / check_npu.check_spec.GCC, *CFLAGS, "-T", ROOT / "vp/isa_probe/link.ld", check_npu.SRC / "start.S", src / "main.c", "-o", elf],
                       capture_output=True, text=True)
    if r.returncode:
        raise check_npu.Broken(f"build: {r.stderr[-1500:]}")
    r = subprocess.run([sys.executable, ROOT / "platform/run.py", *["--icount"] * icount, "--harts", "2", "--npu", "16,16", "--modules", modules, "--qemu=-plugin",
                        f"--qemu={plugin},out={out},ram={128 << 20}", elf], capture_output=True, text=True, timeout=TIMEOUT)
    text, done, _ = r.stdout.partition("\nDONE\n")  # what comes after it is the access fault of linux.py's --qemu
    if r.returncode or not done:
        raise check_npu.Broken(f"the program did not get to its end: exit code {r.returncode}, {text[-300:]!r}")
    read(out)
    want, got = text.partition("KNOWN\n")[2].splitlines(), out.read_text().splitlines()[:-2]
    bad = [f"{len(want)} lines are expected, not {LINES}"] * (len(want) != LINES)
    bad += [f"{x!r} is not expected" for x in (collections.Counter(got) - collections.Counter(want))] + [f"{x!r} is missing" for x in (collections.Counter(want) - collections.Counter(got))]
    return bad, "\n".join(got)


def of_functions(work, src, modules, plugins):
    """(problems, evidence)"""
    elf, parts = work / "functions.elf", work / "functions.functions"
    r = subprocess.run([module.GCC, *check_model.CFLAGS, src, "-o", elf], capture_output=True, text=True)
    if r.returncode:
        raise check_npu.Broken(f"build: {r.stderr[-1500:]}")
    lines, _ = functions.listed([f"part{g}" for g in range(1, GROUPS + 1)], [f"part{g}" for g in range(1, GROUPS + 1)], [(elf, elf)])
    parts.write_text("".join(lines))
    _, _, rows, (end, defects) = linux(work, "functions", (16,), {"init": elf.read_bytes()}, modules, plugins, 1024, "", parts=parts)
    got = [sum(r.inside[g] for r in rows if r.priv == share.U) for g in range(GROUPS)]
    want = [3 * (2 * (1000 * g + 7) + 1) for g in range(1, GROUPS + 1)]
    bad = [f"group {g}: {a}, known answer {w}" for g, (a, w) in enumerate(zip(got, want), 1) if a != w]
    return bad + defects + ["the kernel is in the functions"] * any(any(r.inside) for r in rows if r.priv != share.U), f"{got}\n{end}"


def linux(work, name, dims, files, modules, plugins, ram, append, more=(), parts=None, timeout=TIMEOUT):
    """(console, Traffic, rows of count.c, [end, what defects() finds])"""
    traffic, lib, offsets = plugins
    ramdisk, out = work / f"{name}.initrd", work / name
    ramdisk.write_bytes(check_driver.cpio(files))
    args = count.arguments(lib, f"{out}.count", offsets, parts)[2:]  # without -icount
    text = boot.talk([sys.executable, ROOT / "platform/linux.py", "--level", "server", "--harts", "8", "--icount", "--more", SDTRIG, "--modules", modules, "--npu", ",".join(map(str, dims)),
                      "--ram", str(ram), *more, *(f"--qemu={x}" for x in ["-seed", "1", *args, "-plugin", f"{traffic},out={out}.txt,ram={ram << 20}"]), "--initrd", ramdisk,
                      "--append", f"console=ttyS0 loglevel=5 panic=-1 nokaslr randomize_kstack_offset=off {append}"], [], timeout)
    rows, *rest = share.read(f"{out}.count")
    return text, read(pathlib.Path(f"{out}.txt")), rows, [rest[-1], share.defects(rows, *rest)]


def both(t, rows, defects, jobs):
    """(problems, evidence) by the rules for all runs of Linux. jobs: that the driver gets done"""
    bad = [f"count.c: {x}" for x in defects]
    seen, executed = sum(n for m in t.memory.values() for k, n in m.items() if k.startswith("cbo")), sum(r.mix["cbo"] for r in rows)
    if seen != executed:
        bad.append(f"traffic.c has seen {seen} cbo.*, count.c {executed}")
    n = collections.Counter()
    for (_, _, reg), (reads, writes) in t.registers.items():
        n[reg, "r"] += reads
        n[reg, "w"] += writes
    commands = sum(k[x][0] for k in t.commands.values() for x in KINDS)
    for reg in (CMD_SP, CMD_ACC, CMD_PUSH):
        bad += [f"register {reg:#x} was written {n[reg, 'w']} times for {commands} commands"] * (n[reg, "w"] != commands)
    asked = n[QUEUE_WAIT, "w"] + n[IN_BEATS, "w"] + n[OUT_BEATS, "w"]  # each brings one event, and events can share an interrupt
    bad += [f"polling: IRQ_STATUS was written {n[IRQ_STATUS, 'w']} times for {asked} events"] * (n[IRQ_STATUS, "w"] > asked)
    # an event that comes between reading and clearing brings an interrupt that finds nothing: 1 in 7,000 seen
    most = n[IRQ_STATUS, "w"] * 101 // 100 + 10, commands // REFILL + 3 * n[QUEUE_WAIT, "w"] + 2 * jobs
    bad += [f"polling: {name} was read {n[reg, 'r']} times, more than {m}" for name, reg, m in zip(("IRQ_STATUS", "STATUS"), (IRQ_STATUS, STATUS), most) if n[reg, "r"] > m]
    own = sum(x for (_, place), x in t.relax.items() if place == "modules")
    bad += [f"polling: the driver waits with {own} pause or wrs.*"] * bool(own)
    others = {f"{r:#x}": n[r, "r"] for r in (IN_BEATS, OUT_BEATS, QUEUE_WAIT) if n[r, "r"]}
    bad += [f"polling: registers were read that the driver has no use for: {others}"] * bool(others)
    return bad, f"{jobs} jobs, {commands} commands, {n[QUEUE_WAIT, 'w']} waits for the queue, {n[STATUS, 'r']} reads of STATUS, {n[IRQ_STATUS, 'r']} interrupts"


def differ(what, got, want):
    return [f"{what} {k}: {got.get(k, 0)}, not {want.get(k, 0)}" for k in sorted({*got, *want}, key=str) if got.get(k, 0) != want.get(k, 0)]


def of_jobs(image):
    """([{kind: (commands, rows)} of every array], jobs, [lines that are cleaned, that are invalidated]), from the file /jobs (the structures are in
    sw/npu/test/main.c), and with the nine jobs that driver() there gets done: two of them clean nothing, one cleans the
    second half of its input and its output, and one the second half of its output. A line that two pieces share counts twice: the driver cleans it for each"""
    def table(form, at, n):
        return struct.iter_unpack(form, image[at:at + n * struct.calcsize(form)])
    all_, done, lines = [], 0, [0, 0]
    for dim, tests, n_tests in table("<III", 4, struct.unpack_from("<I", image)[0]):
        n, rows = collections.Counter({"LOAD": 8, "MATMUL": 8, "STORE": 9}), collections.Counter({"LOAD": 16 * dim, "MATMUL": 8 * dim, "STORE": 9 * dim})
        for _, segments, n_segments in table("<III", tests, n_tests):
            for jobs, n_jobs, _, _ in table("<4I", segments, n_segments):
                for commands, n_commands, pi, ni, po, no, *_ in table("<8I", jobs, n_jobs):
                    done += 1
                    ins, outs = (sum((offset + beats * dim - 1) // 64 - offset // 64 + 1 for offset, beats, _ in table("<QII", at, count_)) for at, count_ in ((pi, ni), (po, no)))
                    lines = [lines[0] + ins + outs, lines[1] + outs]
                    for _, _, push in table("<III", commands, n_commands):
                        n[KINDS[(push & 3) - 1]] += 1
                        rows[KINDS[(push & 3) - 1]] += push >> 16
        done += 9
        two, one = -(-2 * dim * dim // 64), -(-dim * dim // 64)       # lines of the input and of the output
        lines = [lines[0] + 4 * two + two - dim * dim // 64 + 6 * one + one - dim * dim // 2 // 64, lines[1] + 9 * one]
        all_.append({k: (n[k], rows[k]) for k in KINDS})
    return all_, done, lines


def driver(name, vectors, files, work, modules, plugins):
    dims, ram = check_driver.ITEMS[name][0], check_driver.RAM.get(name, 1024)
    result = []

    def talk(cmd, steps, timeout):  # in place of the machine of check_driver.py
        text, *more = linux(work, name, dims, files | {"jobs": image}, modules, plugins, ram, "")
        result.extend(more)
        return text
    image, names, *_ = check_driver.pack(vectors, dims)
    bad, log = check_driver.check(dims, vectors, files, [], 0, None, talk)
    t, rows, (end, defects) = result
    want, jobs, (cleaned, invalidated) = of_jobs(image)
    for i, w in enumerate(want):
        bad += differ(f"array {i}", t.commands.get((0, i), {}), w)
    (read_, _), (written, _) = check_coherence.moved(vectors, dims, names, 0)
    got = t.memory.get((0, 0), {})
    bad += differ("all", {k: v for k, v in got.items() if k not in NEW}, {"read": read_, "written": written, "cbo.clean": cleaned + check_coherence.allocated(image), "cbo.inval": invalidated})
    bad += [f"marks that nobody has set: {k}" for k in t.memory if k != (0, 0)]
    more, says = both(t, rows, defects, jobs)
    return bad + more, "\n".join([log, says, str(t), str(end)])


ALL = 1 << 32, 1 << 32


def product(n, rows, ins, outs, group, bits, dim, what, old):
    """Adds to {region: {what: n}} and {kind: [commands, rows]} what one product needs: R[rows][ins/group][outs] = A[rows][ins] * W[outs][ins].
    From the description in sw/llm/matmul_npu.c, npu_core_spec.md and the sizes there. old: these first outputs and,
    for the others, these first inputs of W are as they were in the last product with it; the rest is cleaned, once"""
    commands, memory = n
    up = lambda a, b: -(-a // b)  # noqa: E731
    slices, tiles, sums, columns = up(ins, dim), up(ins, 2 * dim if bits == 4 else dim), up(ins, group), up(outs, dim)
    fit = min(112 * dim // slices, 16 * dim, (1 << 20) // (slices * dim))
    while rows > 0:
        m = min(rows, fit)
        rows -= m
        kept = 16 * dim // m
        for kind, c, r in (("LOAD", 1 + columns * up(tiles, 8), slices * m + columns * tiles * dim), ("MATMUL", columns * slices * up(m, dim), columns * slices * m),
                           ("STORE", columns * up(sums, kept), columns * sums * m)):
            commands[kind][0] += c
            commands[kind][1] += r
        a, w, r = slices * m * dim, columns * tiles * dim * dim, columns * sums * m * dim * 4
        memory["inputs"].update({"read": a, "cbo.clean": up(a, 64)})
        dirty = [tiles * dim - min(old[1] if bits == 8 else old[1] // (2 * dim) * dim, tiles * dim) if (c + 1) * dim > old[0] else 0 for c in range(columns)]  # the last rows of each piece
        memory[what].update({"read": w, "cbo.clean": sum(up(x * dim, 64) for x in dirty)})
        old = ALL
        memory["outputs"].update({"written": r, "cbo.inval": r // 64})


def of_shapes(bits, layers, dim, prompt, tokens):
    """{phase: (commands, memory)} for the model. Weights are written before the prompt and never again; every step adds its tokens to the keys and
    values. Nobody but the array writes outputs"""
    c = json.loads((check_model.MODEL / "config.json").read_text())
    n, inter, heads, kv, d = (c[k] for k in ("hidden_size", "intermediate_size", "num_attention_heads", "num_key_value_heads", "head_dim"))
    batch = check_model.BATCH
    want = {p: (collections.defaultdict(lambda: [0, 0]), collections.defaultdict(collections.Counter)) for p in (2, 3)}
    for phase, at, rows, head in [(2, at, min(batch, prompt - at), at + batch >= prompt) for at in range(0, prompt, batch)] + [(3, prompt + i, 1, True) for i in range(tokens - 1)]:
        for _ in range(layers or c["num_hidden_layers"]):
            for ins, outs in ((n, heads * d), (n, kv * d), (n, kv * d), (heads * d, n), (n, inter), (n, inter), (inter, n)):
                product(want[phase], rows, ins, outs, 128 if bits == 4 else ins, bits, dim, "weights", ALL if at else (0, 0))
            for _ in range(kv):
                product(want[phase], rows * heads // kv, d, at + rows, d, 8, dim, "keys and values", (at, 0))      # a token is an output of the keys
                product(want[phase], rows * heads // kv, at + rows, d, at + rows, 8, dim, "keys and values", (0, at))  # and an input of the values
        if head:
            product(want[phase], 1, n, c["vocab_size"], n, 8, dim, "weights", (0, 0) if phase == 2 else ALL)
    # what the driver cleans when the program gets its memory: inputs, outputs, and weights together with keys and values, as sw/llm/main.c lays them out
    up = lambda a, b: -(-a // b)  # noqa: E731
    size = lambda ins, outs, bits: up(outs, dim) * up(ins, 2 * dim if bits == 4 else dim) * dim * dim  # noqa: E731
    length = up(prompt + tokens, 128) * 128
    layer = sum(size(i, o, bits) for i, o in ((n, heads * d), (n, kv * d), (n, kv * d), (heads * d, n), (n, inter), (n, inter), (inter, n))) + kv * (size(d, length, 8) + size(length, d, 8))
    all_ = size(n, c["vocab_size"], 8) + (layers or c["num_hidden_layers"]) * layer
    want[1] = {}, {"other": {"cbo.clean": ((1 << 20) + (4 << 20) + up(all_, 4096) * 4096) // 64}}
    return want


def by_phase(rows):
    """{phase: {who: instructions}}: the program by its functions, the kernel for it, and all else"""
    got = collections.defaultdict(collections.Counter)
    for r in rows:
        x = got[PHASES[r.phase]]
        if r.priv == share.M:
            x["firmware"] += r.insns
        elif r.kind == share.TIMER:
            x["timer interrupts"] += r.insns
        elif r.priv == share.U:
            for part, n in zip(PARTS, r.inside):
                x[f"program: {part}"] += n
            x["program: rest"] += r.insns - sum(r.inside)
        else:
            x["kernel: idle" if not r.pid else "kernel: for the program" if r.pid == 1 else "kernel: other threads"] += r.insns
    return {p: dict(x) for p, x in sorted(got.items())}


def llm(name, disk, files, elf, prompt, work, modules, plugins, numbers):
    bits, layers, dim, _, tokens = LLM[name]
    run = struct.pack(f"<5I{len(prompt)}I", check_model.NPU, tokens, len(prompt), 0, check_model.BATCH, *prompt)
    try:
        lines, _ = functions.listed(list(PARTS.values()), list(PARTS.values()), [(elf, elf)])
    except ValueError as e:  # it is part of another function
        raise check_npu.Broken(str(e)) from e
    parts = work / f"{name}.functions"
    parts.write_text("".join(lines))
    ram, cma, timeout = (3072, 1200, 900) if layers is None else (2048, 512, TIMEOUT)
    text, t, rows, (end, defects) = linux(work, name, (dim,), {**files, "run": run}, modules, plugins, ram, f"cma={cma}M", ["--disk", disk], parts, timeout)
    bad = [" ".join(x.split()) for x in re.findall(r"^(.*)\nBROKEN ", text, re.M)] + [f"it did not run to the end: {text[-200:]!r}"] * (f"\nDONE {tokens}\n" not in text)
    said = {k: int(v) for k, v in re.findall(r"^(jobs|commands|bytes to the array|bytes from the array|times it slept) (\d+)$", text, re.M)}
    want = of_shapes(bits, layers, dim, len(prompt), tokens)
    for phase in PHASES:
        commands, memory = want.get(phase, ({}, {}))
        bad += differ(PHASES[phase], {k: v for k, v in t.commands.get((phase, 0), {}).items() if v not in ((0, 0), 0)}, {k: tuple(v) for k, v in commands.items()})
        for region, what in REGIONS.items():
            got = {k: v for k, v in t.memory.get((phase, region), {}).items() if region or k not in NEW}
            bad += differ(f"{PHASES[phase]}, {what}", got, memory.get(what, {}))
    pages, begun = len({x.split()[0] for x in lines}), len({x.split()[0] for x in lines if x.split()[1] != "0"})  # a page with only the end of a function may never run
    if not (end["pages"] == pages and begun <= end["seen"] <= pages):
        bad.append(f"functions: {end['seen']} of {end['pages']} pages were seen, in {begun} of {pages} a function begins")
    more, says = both(t, rows, defects, said.get("jobs", 0))
    for phase, (commands, memory) in want.items():
        if phase == 1:
            continue  # in the others the program does nothing else that takes the kernel long
        n = sum(c for c, _ in commands.values()), sum(x["cbo.clean"] + x["cbo.inval"] for x in memory.values())
        kernel, most = by_phase(rows).get(PHASES[phase], {}).get("kernel: for the program", 0), int(sum(a * b for a, b in zip(n, MOST)))
        says += f"\n{PHASES[phase]}: {kernel} instructions of the kernel, at most {most}"
        bad += [f"polling: {kernel} instructions of the kernel in {PHASES[phase]}, more than {most}"] * (kernel > most)
        firmware, n = by_phase(rows).get(PHASES[phase], {}).get("firmware", 0), t.registers.get((phase, 0, IRQ_STATUS), (0, 0))[0]
        says += f"\n{PHASES[phase]}: {firmware} instructions of the firmware, {n} interrupts"
        bad += [f"wrong hart: {firmware} instructions of the firmware in {PHASES[phase]}, for {n} interrupts"] * (firmware > WAKE * n)
    slept, interrupts = said.get("times it slept", 0), sum(r for (_, _, reg), (r, _) in t.registers.items() if reg == IRQ_STATUS)
    says += f"\npause and wrs.* by phase and place: {t.relax}\nthe program slept {slept} times, {interrupts} interrupts"
    bad += [f"polling: the program slept {slept} times, for {interrupts} interrupts"] * (slept < SLEPT * interrupts)
    numbers[name] = {"bits": bits, "layers": layers or "all", "DIM": dim, "tokens of the prompt": len(prompt), "tokens of the answer": tokens, "jobs": said.get("jobs"), "times it slept": slept,
                     "commands": {PHASES[p]: x for (p, _), x in t.commands.items()}, "memory": {f"{PHASES[p]}, {REGIONS[r]}": x for (p, r), x in t.memory.items()},
                     "registers": {f"{PHASES[p]}, {r:#x}": x for (p, _, r), x in t.registers.items()}, "instructions": by_phase(rows)}
    return bad + more, "\n".join([text, says, json.dumps(numbers[name], indent=1), str(end)])


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only", nargs="*", choices=[*ITEMS, *(n for n in LLM if n not in ITEMS)])
    ap.add_argument("--json", type=pathlib.Path)
    ap.add_argument("--vectors", type=pathlib.Path)
    ap.add_argument("--modules", type=pathlib.Path, default=ROOT / "build/platform")
    ap.add_argument("--plugin", type=pathlib.Path, default=ROOT / "build/platform/traffic.dylib")
    ap.add_argument("--driver", type=pathlib.Path, default=module.SRC)
    ap.add_argument("--llm", type=pathlib.Path, default=check_model.LLM)
    ap.add_argument("--known", type=pathlib.Path, default=KNOWN)
    ap.add_argument("--functions", type=pathlib.Path, default=FUNCTIONS)
    ap.add_argument("--count", type=pathlib.Path, default=count.SRC)
    a = ap.parse_args()
    only, modules = a.only or ITEMS, a.modules.resolve()
    models = [n for n in only if n in LLM]
    absent = [p for p in (".tools/qbox/COMMIT", ".tools/image/RELEASE", *[".tools/qwen3/REVISION"] * bool(models), "build/platform/rv_npu.dylib", "build/platform/traffic.dylib",
                          check_npu.CASES.relative_to(ROOT), *module.NEEDS) if not (ROOT / p).exists()]
    for x in ("numpy", *["torch", "tokenizers", "safetensors"] * bool(models)):
        if subprocess.run([sys.executable, "-c", f"import {x}"], capture_output=True).returncode:
            absent.append(f"{x} for this Python")
    if absent:
        return status.write("platform-traffic", [status.item("tools", "NOT_RUN", reason=f"missing: {', '.join(map(str, absent))}")])
    numbers = {}
    with tempfile.TemporaryDirectory(dir=ROOT / "build") as d, ThreadPoolExecutor(6) as pool:  # each runs on one core
        work = pathlib.Path(d)
        try:
            image = boot.IMAGE / "Image"
            plugins = a.plugin.resolve(), count.plugin(work / "count.dylib", check_count.ported(a.count, work / "src"), check_count.INCLUDE), btf.offsets(image.read_bytes(), count.FIELDS)
            ko = module.module(a.driver.resolve(), work / "module").read_bytes() if only != ["known"] else b""
            files = {"npu.ko": ko, "init": check_driver.program(work / "test", driver=a.driver.resolve()).read_bytes()}
            if not a.vectors and {*only} & {*DRIVER}:
                check_npu.make_vectors(work)
            if models:
                from tokenizers import Tokenizer
                tokenizer = Tokenizer.from_file(str(check_model.MODEL / "tokenizer.json"))
                elf = check_model.program(work / "llm", a.llm.resolve(), a.driver.resolve())
                disks = {LLM[n][:2]: work / f"int{LLM[n][0]}-{LLM[n][1]}.bin" for n in models}
                for (bits, layers), f in disks.items():
                    r = subprocess.run([sys.executable, a.llm / "convert.py", check_model.MODEL, f, "--bits", str(bits), *(["--layers", str(layers)] if layers else [])], capture_output=True, text=True)
                    if r.returncode:
                        raise check_npu.Broken(f"convert.py: {r.stderr[-800:]}")
        except (check_npu.Broken, module.Broken, boot.Broken) as e:
            return status.write("platform-traffic", [status.item("build", "FAIL", reason=str(e.args[0]))])

        def one(name):
            try:
                if name in DRIVER:
                    bad, log = driver(name, a.vectors or work, files, work, modules, plugins)
                elif name in LLM:
                    prompt = tokenizer.encode(LLM[name][3], add_special_tokens=False).ids
                    bad, log = llm(name, disks[LLM[name][:2]], {"npu.ko": ko, "init": elf.read_bytes()}, elf, prompt, work, modules, plugins, numbers)
                elif name == "functions":
                    bad, log = of_functions(work, a.functions, modules, plugins)
                else:
                    bad, log = known(work, a.known, modules, plugins[0], name == "known-icount")
            except subprocess.TimeoutExpired as e:
                bad, log = [f"no end after {e.timeout:.0f} s"], ""
            except (check_npu.Broken, boot.Broken, share.Void) as e:
                log = str(e.args[1]) if len(e.args) > 1 else ""
                bad = [*re.findall(r"Kernel panic.*", log)[:1], str(e.args[0])]
            return status.item(name, "FAIL" if bad else "PASS", reason="; ".join(bad[:8]) + f" ({len(bad)} in all)" * (len(bad) > 8) or None, evidence=log)
        items = list(pool.map(one, only))
    if a.json:
        a.json.write_text(json.dumps(numbers, indent=1) + "\n")
    return status.write("platform-traffic", items)


if __name__ == "__main__":
    sys.exit(main())
