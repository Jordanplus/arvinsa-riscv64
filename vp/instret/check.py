#!/usr/bin/env python3
"""instret: do deterministic programs retire exactly the same number of instructions on QEMU -icount and Spike?

One bare-metal program (segs.S) reads minstret before and after each of its segments. At every level of spec/isa.py:
  qemu-*, spike-*  every segment has its known answer, which known() counts from the source without a simulator
  same-*           both simulators have the same number, also for the compiled segment without a known answer
  total-*          what the whole run has more than the sum of the segments is the same in the full and the short run
  trace-*          the short run, with the logs of both simulators in place of minstret: the same instructions retire in the
                   same order, minstret is their number, and every trap has the cause that the segment is meant to have.
                   The four segments behind the total are only compared with each other there, not with a count
  exceptions       exceptions.toml has the only differences, and each is exactly what it says
  harts, plugin    another program (harts.S), only on QEMU at level server: with 8 harts at work each one's counters, and the
                   counts of a TCG plugin (harts.c), have the known answer for that hart

QEMU's log needs one instruction per block. So trace-* cannot see when QEMU miscounts the rest of a block; the known answers
of the full run can.

Usage: check.py [--exceptions FILE] [--tools DIR] [--elf DIR]
"""
import argparse
import collections
import functools
import hashlib
import importlib.util
import pathlib
import re
import subprocess
import sys
import tempfile
import tomllib
from concurrent.futures import ThreadPoolExecutor

ROOT = pathlib.Path(__file__).resolve().parent.parent.parent
sys.path[:0] = [str(ROOT / "flow"), str(ROOT / "spec")]
import check_spec  # noqa: E402
import isa  # noqa: E402
import status  # noqa: E402

SRC = ROOT / "vp/instret"
_s = importlib.util.spec_from_file_location("isa_probe_check", ROOT / "vp/isa_probe/check.py")  # this file is a check.py too
probe = importlib.util.module_from_spec(_s)
_s.loader.exec_module(probe)
TOOLS, Broken = probe.TOOLS, probe.Broken
SIZES = {"full": dict(LONG=60000, RETRIES=20000), "short": dict(LONG=50, RETRIES=6000)}  # short: for the logs; long enough that some SC fail on Spike
TIMEOUT = 40
HARTS, ROUNDS = 8, 1000
SEGMENTS, LEVELS = 54, 3  # so that none gets lost unnoticed; change them together with the program and spec/isa.py
ANYWHERE = "irq_timer"  # its interrupts come from a clock, so between which instructions depends on the simulator


# mcause; the names are those of Spike's log
IRQ = 1 << 63
CAUSES = {"instruction_access_fault": 1, "illegal_instruction": 2, "breakpoint": 3, "load_address_misaligned": 4, "load_access_fault": 5,
          "store_access_fault": 7, "user_ecall": 8, "supervisor_ecall": 9, "virtual_supervisor_ecall": 10, "machine_ecall": 11,
          "instruction_page_fault": 12, "load_page_fault": 13, "store_page_fault": 15, "software_check": 18}


def constants(size, lv):
    """The numbers in instret.h, and for the formulas CFI: 1 when the level has shadow stacks and landing pads"""
    c = {k: int(v, 0) for k, v in re.findall(r"^#define (\w+) (\w+)", (SRC / "instret.h").read_text(), re.M)} | SIZES[size]
    return c | {"CFI": int({"Zicfiss", "Zicfilp"} <= set(isa.Spec().level(lv)))}


@functools.cache
def collatz(first):
    """What the segment does, in Python: 5 instructions per even number, 6 per odd one, 4 per start."""
    count = 0
    for n in range(2, first + 1):
        count += 4
        while n != 1:
            n, k = (3 * n + 1, 6) if n & 1 else (n >> 1, 5)
            count += k
    return count


def known(c):
    """Segment -> (instructions, events), counted by hand from segs.S. None: not known."""
    N, F = c["N"], c["FAULTS"]
    walk = 2 + 3 * (4 + 6 * (c["TOUCH"] - 1))
    skip = 5  # instructions of the handler h_skip
    k = {
        "straight": c["STRAIGHT"],
        "int_loop": 6 * N + 2 * (N // 2),
        "mem": 13 * N,
        "mem_misaligned": 13 * N,
        "compressed": 12 * N,
        "muldiv": 17 * N,
        "bits": 13 * N,
        "fp": 16 * N,
        "vector_shapes": (9 * 4 + 2) * N,
        "vector_mem": 23 * N,
        "vector_memcpy": 7 * -(-c["COPY"] // 128),  # VLMAX for e8, m8 is VLEN = 128
        "vector_restart": (1 + 5 * F + 9 * F + 3, F),
        "amo": 13 * N,
        "lrsc": 7 * N,
        "lrsc_retry": 7 * c["RETRIES"],
        "csr": 14 * N,
        "mmio": 6 * N,
        "store_to_code": 8 * N,
        "calls": (4 + 3 + 2 + 1) * N,
        "recursion": 1 + 8 * c["DEPTH"] + 2,
        "indirect": 8 * N + (1 + 2 + 3 + 4) * (N // 4),
        "smode": 1 + 2 * walk + 1,
        "umode": 1 + 2 * walk + 1,
        "guest": 1 + 2 * walk + 1,
        "syscall": (1 + 3 * N + 5 * N, N),
        **{f"trap_{x}": ((2 + skip) * N, N) for x in ("ecall", "ebreak", "illegal", "csr_missing", "csr_readonly", "load",
                                                     "store", "amo", "lr_misaligned", "vill")},
        "trap_fetch": ((3 + 3) * N, N),
        "shadow_stack": (1 + (6 + c["BEHIND"] + 4 * c["CFI"]) * N, N * c["CFI"]),
        "landing_pad": (1 + (4 + c["BEHIND"] + 4 * c["CFI"]) * N, N * c["CFI"]),
        "page_fault": (1 + 5 * F + 9 * F + 3, F),
        "page_fault_fetch": (1 + 5 * F + 9 * F + 3, F),
        "page_fault_straddle": (1 + 6 * F + 9 * F + 3, F),
        "irq_software": ((3 + 3) * N, N),
        "irq_timer": (1 + 2 * c["SPIN"] + 6 * c["TICKS"] + 1, c["TICKS"]),
        "wfi_pending": 3 * N,
        "wfi_sleep": (10 * N, N),
        "wfi_trap": ((6 + 4) * N, N),
        "collatz": collatz(c["LONG"]),
        "compiled": None,
        "minstret_write": 3 * N,
        "mcycle_trap": ((2 + 3 * skip) * N, 3 * N),
        "mcycle_load": ((2 + skip) * N, N),
        "minstret_inhibit": 3 * N,
        "minstret_stop": 4 * N,
        "minstret_start": 3 * N,
    }
    return {s: v if isinstance(v, tuple) else (v, 0) for s, v in k.items()}


def causes(c):
    """Segment -> {mcause: number of traps}, with the ecall at the end of code in a lower mode. Not in it: no traps."""
    N, F = c["N"], c["FAULTS"]
    return {
        "vector_restart": {15: F, 9: 1},
        "smode": {9: 1},
        "umode": {8: 1},
        "guest": {10: 1},
        "syscall": {8: N, 13: 1},
        "trap_ecall": {11: N},
        "trap_ebreak": {3: N},
        "trap_illegal": {2: N},
        "trap_csr_missing": {2: N},
        "trap_csr_readonly": {2: N},
        "trap_load": {5: N},
        "trap_store": {7: N},
        "trap_amo": {7: N},
        "trap_lr_misaligned": {4: N},
        "trap_vill": {2: N},
        "trap_fetch": {1: N},
        **dict.fromkeys(("shadow_stack", "landing_pad"), {18: N, 9: 1} if c["CFI"] else {9: 1}),
        "page_fault": {15: F, 9: 1},
        "page_fault_fetch": {12: F, 9: 1},
        "page_fault_straddle": {12: F, 9: 1},
        "irq_software": {IRQ + 1: N},
        "irq_timer": {IRQ + 5: c["TICKS"]},
        "wfi_trap": {IRQ + 5: N},
        "mcycle_trap": {11: N, 3: N, 2: N},
        "mcycle_load": {5: N},
    }


def layout():
    """What the program prints, in order."""
    s = list(known(constants("short", "rva23")))
    i = s.index("minstret_write")
    return [*s[:i], "TOTAL", *s[i:]]


def segments():
    s = [x for x in layout() if x != "TOTAL"]
    bad = [f"{len(s)} segments at {len(isa.LEVELS)} levels, not {SEGMENTS} at {LEVELS}: change the numbers in check.py if that is meant"]
    return bad * ((len(s), len(isa.LEVELS)) != (SEGMENTS, LEVELS)), f"{len(s)} segments at {', '.join(isa.LEVELS)}: {', '.join(s)}"


def build(out, size, tools=TOOLS, src=SRC):
    r = subprocess.run([tools / check_spec.GCC, *probe.CFLAGS, *(f"-D{k}={v}" for k, v in SIZES[size].items()),
                        "-T", probe.SRC / "link.ld", src / "segs.S", src / "main.c", "-o", out], capture_output=True, text=True, timeout=60)
    if r.returncode:
        raise Broken(f"build: {r.stderr[-1500:]}")


def run(cmd):
    """(segment -> (count, events), in order, with TOTAL)"""
    try:
        r = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=TIMEOUT)
    except subprocess.TimeoutExpired as e:
        raise Broken(f"no end after {TIMEOUT} s, last line: {((e.stdout or b'').decode(errors='replace').splitlines() or ['no output'])[-1]}")
    out = r.stdout.replace("\r", "")
    m = re.fullmatch(r"((?:SEG \w+ \w{16} \w{16}\n)+TOTAL \w{16}\n(?:SEG \w+ \w{16} \w{16}\n)+)DONE\n", out)
    if r.returncode or r.stderr.strip() or not m:
        raise Broken(f"exit code {r.returncode}, {out[-200:]!r} {r.stderr[-300:]}")
    got = [x.removeprefix("SEG ").split() + ["0"] for x in m[1].splitlines()]
    names, want = [x[0] for x in got], layout()
    if names != want:
        raise Broken(f"not the segments of known(): {', '.join(sorted(set(names) ^ set(want))) or 'wrong order'}")
    return {x[0]: (int(x[1], 16), int(x[2], 16)) for x in got}


def log(tool, path):
    """(pc of every instruction that retired, positions in that list where one was logged that did not,
    (position, mcause) of every trap, pcs that read minstret)"""
    pcs, dead, traps, reads = [], [], [], set()
    committed = False  # Spike: the line before was a commit

    def trap(cause, epc, logged):
        if logged and pcs[-1] == epc:
            pcs.pop()
            dead.append(len(pcs))
        traps.append((len(pcs), cause))
    with open(path) as f:
        for x in f:
            if tool == "qemu":
                if x.startswith("Trace "):
                    pcs.append(int(x.split("/", 2)[1], 16))
                elif x.startswith("Stopped execution"):  # an interrupt comes first
                    pcs.pop()
                elif m := re.match(r"riscv_cpu_do_interrupt: hart:0, async:(\d), cause:(\w+), epc:0x(\w+),", x):
                    irq = m[1] == "1"
                    trap(int(m[2], 16) | IRQ * irq, int(m[3], 16), not irq)
            elif m := re.match(r"core   0: \d 0x(\w+) \(0x(\w+)\)", x):
                pcs.append(int(m[1], 16))
                if int(m[2], 16) & 0xfffff07f == 0xb0202073:  # csrr rd, minstret
                    reads.add(pcs[-1])
                committed = True
            else:
                if m := re.match(r"core   0: exception (?:trap_(\w+)|interrupt #(\d+)), epc 0x(\w+)", x):
                    trap(CAUSES.get(m[1], m[1]) if m[1] else IRQ + int(m[2]), int(m[3], 16), m[1] and committed)
                committed = False
    return pcs, dead, traps, reads


def traced(tool, cmd, path):
    """run() with a log."""
    if tool == "qemu":
        got = run([*cmd, "-accel", "tcg,one-insn-per-tb=on", "-d", "exec,int,nochain", "-D", path])
    else:
        got = run([cmd[0], "-l", "--log-commits", f"--log={path}", *cmd[1:]])
    return got, log(tool, path)


def load_exceptions(path):
    """((tool, counter, segment) -> entry, what is wrong with the file)"""
    t, bad, out = tomllib.loads(path.read_text()), [], {}
    bad += [f"unknown table {k}" for k in t if k != "exception"]
    names = layout()
    first = set(names[:names.index("TOTAL")])
    allowed = {"minstret": set(names) - {"TOTAL", "compiled"}, "log": first - {"compiled"}, "cause": first}  # behind the total nothing is counted in the logs
    for x in t.get("exception", []):
        who = f"{x.get('tool')} {x.get('counter')} {x.get('segment')}"
        if set(x) - {"events"} != {"tool", "counter", "segment", "extra", "why", "src"} or not all(x.values()):
            bad.append(f"{who}: needs tool, counter, segment, extra, why, src and nothing else")
        elif ("events" in x) != ("events" in x["extra"]):
            bad.append(f"{who}: needs events, the most that they can be, when extra uses them, and only then")
        if x.get("tool") not in ("qemu", "spike") or not set(x.get("segment", [])) <= allowed.get(x.get("counter"), set()):
            bad.append(f"{who}: wrong tool, counter or segment")
        for s in x.get("segment", []):
            if (x.get("tool"), x.get("counter"), s) in out:
                bad.append(f"{x['tool']} {x['counter']} {s} is listed twice")
            out[x.get("tool"), x.get("counter"), s] = x
    return out, bad


def answers(tool, got, exc, c):
    """The segments without an exception against known()."""
    bad, text = [], []
    for s, (n, events) in known(c).items():
        excused = (tool, "minstret", s) in exc
        if n is not None and not excused and got[s] != (n, events):
            bad.append(f"{s}: {got[s][0]} instructions, {got[s][1]} events, known answer {n} and {events}")
        text.append(f"{s:<22} {got[s][0]:>10} {got[s][1]:>6}   {'no known answer' if n is None else f'known {n} {events}'}{', see exceptions' if excused else ''}")
    return bad, "\n".join(["segment                minstret events", *text, f"TOTAL {got['TOTAL'][0]}"])


def same(q, s, exc):
    """QEMU against Spike."""
    excused = {x for (_, counter, x) in exc if counter == "minstret"}
    bad = [f"{x}: qemu {q[x]}, spike {s[x]}" for x in q if x not in excused | {"TOTAL"} and q[x] != s[x]]
    return bad, f"{len(q) - 1 - len(excused)} segments compared, all but {', '.join(sorted(excused))}, see exceptions"


def total(runs):
    """What the whole run has more than its segments. trace() compares the total of the short run with the logs."""
    outside = {who: got["TOTAL"][0] - sum(got[s][0] for s in list(got)[:list(got).index("TOTAL")]) for who, got in runs.items()}
    text = ", ".join(f"{who} {n}" for who, n in outside.items())
    return [f"instructions outside the segments: {text}"] * (len(set(outside.values())) > 1), \
        "\n".join([*(f"{who}: TOTAL {got['TOTAL'][0]}" for who, got in runs.items()), f"outside the segments: {text}"])


def may_loop(exc, tool, s):
    """The number of instructions depends on events that the simulator chooses."""
    return "events" in exc.get((tool, "minstret", s), {}).get("extra", "")


def trace(runs, exc, c):
    """The logs of both simulators against each other, against minstret, known() and causes().
    Also gives (tool, counter) -> segment -> what the log has, for the exceptions."""
    reads = runs["spike"][1][3]
    bad, text, pieces, logged = [], [], {}, {}
    for tool, (got, (pcs, dead, traps, _)) in runs.items():
        names = [x for x in got if x != "TOTAL"]
        first = list(got).index("TOTAL")
        at = [i for i, pc in enumerate(pcs) if pc in reads]
        # _start, BEGIN and END of each segment, total, then the reads of minstret_write, the two of minstret_inhibit, those of the last two segments
        if len(at) != 2 * first + 2 + 3 * c["N"] + 2 or pcs[at[0]] != 0x80000000:
            return [f"{tool}: the log has {len(at)} reads of minstret, not {2 * first + 2 + 3 * c['N'] + 2}"], None, {}
        pieces[tool] = [pcs[a:b] for a, b in zip(at, at[1:])]
        pieces[tool][2 * names.index(ANYWHERE) + 1].sort()
        end = at[2 * first + 1]
        if end - at[0] != got["TOTAL"][0]:
            bad.append(f"{tool}: whole run {end - at[0]} in the log, {got['TOTAL'][0]} in minstret")
        lines, seen = logged[tool, "log"], logged[tool, "cause"] = {}, {}
        for i, s in enumerate(names[:first]):
            a, b = at[2 * i + 1], at[2 * i + 2]
            n, events = known(c)[s]
            lines[s] = sum(a < d <= b for d in dead)
            seen[s] = dict(collections.Counter(cause for p, cause in traps if a < p <= b))
            if b - a - 1 != got[s][0] or not may_loop(exc, tool, s) and (n not in (None, b - a - 1) or got[s][1] != events):
                bad.append(f"{tool}: {s} {b - a - 1} in the log, {got[s][0]} in minstret, {got[s][1]} events, known answer {n} and {events}")
            if lines[s] and (tool, "log", s) not in exc:
                bad.append(f"{tool}: {s} has {lines[s]} lines for instructions that did not retire")
            if seen[s] != causes(c).get(s, {}) and (tool, "cause", s) not in exc:
                bad.append(f"{tool}: {s} has traps {seen[s]}, not {causes(c).get(s, {})}")
        # the last segment ends the log, what traps behind it is main.c's way out
        rest, want = (sum((collections.Counter(x) for x in y), collections.Counter()) for y in
                      ([[cause] for p, cause in traps if end < p <= at[-1]], [causes(c).get(s, {}) for s in names[first:]]))
        if rest != want:
            bad.append(f"{tool}: behind the total there are traps {dict(rest)}, not {dict(want)}")
        text += [f"{tool}: whole run {end - at[0]} in the log, {got['TOTAL'][0]} in minstret; {sum(d < at[-1] for d in dead)} more lines for instructions that did not retire",
                 f"{tool}: traps {', '.join(f'{s} {x}' for s, x in seen.items() if x)}, behind the total {dict(rest)}"]
    # the loops that may run longer are left out
    varies = {2 * i + 1 for i, s in enumerate(names[:first]) for t in runs if may_loop(exc, t, s)}
    q, s = ([p for i, p in enumerate(pieces[t]) if i not in varies] for t in ("qemu", "spike"))
    if q != s:
        i = next((i for i, (a, b) in enumerate(zip(q, s)) if a != b), min(len(q), len(s)))
        bad.append(f"the logs differ in piece {i} (between two reads of minstret), from pc {(q + s)[i][0]:#x} on")
    text += [f"{tool}: {sum(map(len, p))} instructions compared one by one (in {ANYWHERE} sorted), sha256 of the addresses {hashlib.sha256(repr(p).encode()).hexdigest()}"
             for tool, p in (("qemu", q), ("spike", s))]
    return bad, "\n".join(text), logged


def exceptions_true(exc, measured):
    """Every entry in every run, exactly. measured: (tool, level, size, counter) -> segment -> what it has"""
    bad, text = [], []
    for (tool, counter, s), x in exc.items():
        seen, differs = [], False
        for (t, lv, size, k), got in measured.items():
            if (t, k) != (tool, counter):
                continue
            c = constants(size, lv)
            usual, events = causes(c).get(s, {}) if counter == "cause" else 0, None
            n = got[s]
            if counter == "minstret":
                count, events = n
                n = count - known(c)[s][0]
                most = eval(x["events"], {"__builtins__": {}}, c | {"count": count}) if "events" in x else None
                if events != known(c)[s][1] if most is None else events > most:
                    bad.append(f"{tool}-{lv} {size}: {s} has {events} events, not {known(c)[s][1] if most is None else f'at most {most}'}")
            want = eval(x["extra"], {"__builtins__": {}}, c | {"events": events})
            if n != want:
                bad.append(f"{tool}-{lv} {size}: {counter} of {s} is {n}{' too high' * (counter != 'cause')}, not {x['extra']} = {want}")
            differs |= want != usual
            seen.append(f"{lv} {size} {n}")
        if not differs:
            bad.append(f"{tool} {counter} {s} makes no difference")
        text.append(f"{tool} {counter} {s}: {x['extra']} ({', '.join(seen)})")
    return bad, "\n".join(text) or "no exceptions"


def simulate(elf, tools=TOOLS):
    """(tool, level, size) -> what run() or traced() gives, or the exception"""
    def one(job):
        tool, lv, size = job
        cmd = probe.command(tool, isa.Spec(), lv, elf / f"{size}.elf", tools, icount=True)
        try:
            return run(cmd) if size == "full" else traced(tool, cmd, f"{d}/{tool}-{lv}.log")
        except (Broken, OSError) as e:
            return e
    jobs = [(tool, lv, size) for size in SIZES for lv in isa.LEVELS for tool in ("qemu", "spike")]
    with tempfile.TemporaryDirectory() as d, ThreadPoolExecutor(6) as pool:
        return dict(zip(jobs, pool.map(one, jobs)))


def harts(tools=TOOLS, src=SRC):
    """(id, what is wrong, evidence) of harts and plugin. Without env/qemu/0037 the counters of a hart include the other harts;
    without 0038 the plugin counts for the wrong hart, or QEMU stops or hangs."""
    want = {"harts": [[3 * (HARTS - h) * ROUNDS + 2] * 2 for h in range(HARTS)], "plugin": [[2 * (HARTS - h) * ROUNDS] * 2 for h in range(HARTS)]}
    names = {"harts": "minstret, mhpmcounter3, instructions of all harts during the loop of each", "plugin": "inline, callback"}

    def go(cmd):
        try:
            r = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=TIMEOUT)
        except subprocess.TimeoutExpired:
            raise Broken(f"{pathlib.Path(cmd[0]).name}: no end after {TIMEOUT} s")
        if r.returncode or r.stderr.strip():
            raise Broken(f"{pathlib.Path(cmd[0]).name}: exit code {r.returncode}, {r.stdout[-100:]!r} {r.stderr[-800:]}")
        return r.stdout
    with tempfile.TemporaryDirectory() as d:
        for id, w in want.items():
            try:
                go([tools / check_spec.GCC, "-march=rv64ima_zicsr", "-mabi=lp64", "-mcmodel=medany", "-nostdlib", "-static", f"-DHARTS={HARTS}",
                    f"-DROUNDS={ROUNDS}", "-T", probe.SRC / "link.ld", src / "harts.S", "-o", f"{d}/elf"])
                cmd = [*probe.command("qemu", isa.Spec(), "server", f"{d}/elf", tools, icount=True), "-smp", str(HARTS)]
                if id == "harts":
                    text, base = go(cmd), 16
                else:
                    glib = go(["pkg-config", "--cflags", "glib-2.0"]).split()
                    go(["cc", "-shared", "-fPIC", "-O2", "-Wall", "-Werror", *["-Wl,-undefined,dynamic_lookup"] * (sys.platform == "darwin"),
                        f"-I{TOOLS / 'qemu/include'}", *glib, src / "harts.c", "-o", f"{d}/harts.so"])
                    go([*cmd, "-plugin", f"{d}/harts.so,out={d}/counts"])
                    text, base = pathlib.Path(d, "counts").read_text(), 10
                got = [int(x, base) for x in text.split()]
            except (Broken, OSError, ValueError) as e:
                yield id, [str(e)], None
                continue
            width = 4 if id == "harts" else 2
            got = [got[i:i + width] for i in range(0, len(got), width)]
            bad = [f"{len(got)} harts, not {HARTS}"] * (len(got) != HARTS) + [f"hart {h}: {g}, known answer {x}" for h, (g, x) in enumerate(zip(got, w)) if g[:2] != x]
            # Counters of all harts together would look right too if the harts ran one after another. 2: the reads of the counter itself.
            bad += [f"hart {h}: no other hart ran during a loop" for h, (g, x) in enumerate(zip(got, w)) if any(a <= n + 2 for n, a in zip(x, g[2:]))]
            yield id, bad, "\n".join([f"{names[id]}, for each hart", *(f"hart {h}: {g}" for h, g in enumerate(got))])


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--exceptions", type=pathlib.Path, default=SRC / "exceptions.toml")
    ap.add_argument("--tools", type=pathlib.Path, default=TOOLS)
    ap.add_argument("--elf", type=pathlib.Path, help="directory with full.elf and short.elf, for the negative tests")
    a = ap.parse_args()
    items = []
    exc, malformed = load_exceptions(a.exceptions)

    def add(id, bad, evidence):
        items.append(status.item(id, "FAIL" if bad else "PASS", reason="; ".join(bad) or None, evidence=evidence))

    absent = [t for t in (check_spec.GCC, check_spec.QEMU, check_spec.SPIKE) if not (a.tools / t).exists()]
    if absent:
        return status.write("instret", [status.item("tools", "NOT_RUN", reason=f"not installed: {', '.join(absent)}")])
    with tempfile.TemporaryDirectory() as d:
        elf = a.elf or pathlib.Path(d)
        try:
            if not a.elf:
                for size in SIZES:
                    build(elf / f"{size}.elf", size, a.tools)
        except (Broken, OSError, subprocess.TimeoutExpired) as e:
            return status.write("instret", [status.item("build", "FAIL", reason=str(e))])
        results = simulate(elf, a.tools)

    add("segments", *segments())
    measured = {(*k, "minstret"): r[0] if k[2] == "short" else r for k, r in results.items() if not isinstance(r, Exception)}
    complete = len(measured) == len(results)
    for lv in isa.LEVELS:
        full, short = ({t: results[t, lv, size] for t in ("qemu", "spike")} for size in SIZES)
        for t, r in full.items():
            add(f"{t}-{lv}", *(([str(r)], None) if isinstance(r, Exception) else answers(t, r, exc, constants("full", lv))))
        if not any(isinstance(r, Exception) for r in full.values()):
            add(f"same-{lv}", *same(full["qemu"], full["spike"], exc))
        broken = [f"{t}: {r}" for t, r in short.items() if isinstance(r, Exception)]
        if broken:
            add(f"trace-{lv}", broken, None)
            continue
        if not any(isinstance(r, Exception) for r in full.values()):
            add(f"total-{lv}", *total({f"{t} {size}": measured[t, lv, size, "minstret"] for size in SIZES for t in full}))
        bad, text, logged = trace(short, exc, constants("short", lv))
        add(f"trace-{lv}", bad, text)
        complete &= bool(logged)
        measured |= {(t, lv, "short", counter): got for (t, counter), got in logged.items()}
    if malformed:
        add("exceptions", malformed, None)
    elif complete:
        add("exceptions", *exceptions_true(exc, measured))
    for x in harts(a.tools):
        add(*x)
    return status.write("instret", items)


if __name__ == "__main__":
    sys.exit(main())
