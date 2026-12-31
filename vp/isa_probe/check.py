#!/usr/bin/env python3
"""isa-probe: do the extensions of spec/isa.toml really work on QEMU and Spike?

One bare-metal program (probe.h) runs on both simulators with the settings of every level. For every extension the result
has to be: works when the level has it, does not work when it has not. Differences are listed in exceptions.toml.
The reference for RVA23S64 is UDB's list, not isa.toml, so an extension that is missing in isa.toml is noticed.

"Does not work" means that the probe fails. That an extension which is off is really absent, also when its probe needs a
second one, is for spec/check_spec.py, which looks at what the tools announce.

Usage: check.py [--spec FILE] [--exceptions FILE] [--src DIR] [--tools DIR] [--elf FILE]
"""
import argparse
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

SRC = ROOT / "vp/isa_probe"
TOOLS = ROOT / ".tools"
KINDS = {"lacks", "extra", "always-on", "untestable"}
# these need counters that count instructions or cycles exactly, see measure(); Zacas:x0 is a fault that only -icount shows
EXACT = ("Zicntr:instret", "Sm:instret_write", "Zkt", "Zvkt", "Zacas:x0")
PROBES = 206  # so that none gets lost unnoticed; change it together with the program
CFLAGS = ("-march=rv64i_zicsr -mabi=lp64 -mcmodel=medany -mno-relax -O1 -Wall -Wextra -Werror -ffreestanding "
          "-fno-tree-loop-distribute-patterns -nostdlib -static -Wl,--no-warn-rwx-segments").split()


class Broken(Exception):
    """The program could not be built, or did not run to its end."""


def build(out, src=SRC, tools=TOOLS):
    r = subprocess.run([tools / check_spec.GCC, *CFLAGS, "-T", src / "link.ld", *sorted(src.glob("*.S")),
                        *sorted(src.glob("*.c")), "-o", out], capture_output=True, text=True, timeout=60)
    if r.returncode:
        raise Broken(f"build: {r.stderr[-1500:]}")
    return out


def command(tool, spec, level, elf, tools=TOOLS, icount=False):
    if tool == "spike":
        return [tools / check_spec.SPIKE, *spec.spike(level), elf]
    # without this machine option QEMU has the AIA CSRs but no IMSIC behind them
    names = spec.level(level)
    machine = "virt" + ",aia=aplic-imsic" * ("Ssaia" in names) + ",aia-guests=1" * ("Ssaia" in names and "H" in names)
    cpu = spec.qemu(level) + ",sdtrig=false,debug=false,num-triggers=0" * icount
    return [tools / check_spec.QEMU, *["-icount", "shift=0"] * icount, "-M", machine, "-cpu", cpu, "-display", "none",
            "-serial", "stdio", "-bios", "none", "-kernel", elf]


def run(cmd, timeout=10):
    """(probe name -> (works, line), whole output)"""
    try:
        r = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as e:
        out = (e.stdout or b"").decode(errors="replace")
        raise Broken(f"no end after {timeout} s, last line: {(out.splitlines() or ['no output'])[-1]}")
    out = r.stdout.replace("\r", "")
    lines = re.findall(r"^PROBE (\S+) (works|fails at step \w+, last cause \w+)$", out, re.M)
    # QEMU says this on a hart without paging, which only remove.py makes; any other warning may be an option that it ignores
    warnings = [x for x in r.stderr.splitlines() if x.strip() and "No satp mode set. Defaulting to" not in x]
    others = [x for x in out.splitlines() if x.strip() and not re.match(r"PROBE \S+ (works|fails at step \w+, last cause \w+)$", x)]
    if r.returncode or others != ["DONE"] or warnings or not out.endswith("DONE\n"):
        raise Broken(f"exit code {r.returncode}, {others[:2]} {r.stderr[-300:]}")
    if len(lines) != len({n for n, _ in lines}):
        raise Broken("a probe ran twice")
    return {n: (s == "works", s) for n, s in lines}, out


def measure(tool, spec, level, elf, tools=TOOLS):
    """What run() gives. QEMU's cycle and instret are the time of the host unless -icount is on, so the probes in EXACT come
    from a second run with it. That one has no triggers: with -icount QEMU 11.2.0 hangs when an icount trigger is armed, and
    crashes on a mode change when num-triggers is not 0 but debug is off (tcg/debug.c, riscv_itrigger_update_count)."""
    got, out = run(command(tool, spec, level, elf, tools))
    if tool == "qemu":
        exact, _ = run(command(tool, spec, level, elf, tools, icount=True))
        odd = [p for p in sorted(got.keys() | exact) if p not in EXACT and base(p) != "Sdtrig" and got.get(p, "")[:1] != exact.get(p, "")[:1]]
        if odd:
            raise Broken(f"not the same with -icount: {', '.join(odd)}")
        for p in set(EXACT) & set(got):
            out = out.replace(f"PROBE {p} {got[p][1]}\n", f"PROBE {p} {exact[p][1]} (second run, with -icount; {got[p][1]} without)\n")
            got[p] = exact[p]
    return got, out


def base(probe):
    return probe.split(":")[0]


def load_exceptions(path):
    t = tomllib.loads(path.read_text())
    return t.get("exception", []) + [{"what": f"unknown table {k}"} for k in t if k != "exception"]  # refused by coverage()


def exc(exceptions, tool, what):
    return {p for x in exceptions if x["tool"] in (tool, "any") and x["what"] == what for p in x["probe"]}


def has(spec, lv):
    """Sm has only parts, for what M-mode alone can reach."""
    return set(spec.level(lv)) | mandatory() | {"Sm"}


def mandatory():
    """UDB's RVA23S64 without Sm, which is M-mode itself."""
    t = (ROOT / "spec/ref/udb-RVA23S64.yaml").read_text()
    block = re.search(r"^mandatory_extensions:\n((?:[- ] .*\n)+)", t, re.M)[1]
    return set(re.findall(r"- name: (\w+)\n", block)) - {"Sm"}


def coverage(spec, exceptions, probes):
    """Every extension has a probe or a reason why it cannot have one."""
    bad, listed = [], []
    for x in exceptions:
        who = f"exception {x.get('tool')}/{x.get('what')}"
        if x.get("what") not in KINDS or not x.get("probe") or x.get("tool") not in (("any",) if x.get("what") == "untestable" else ("qemu", "spike")):
            bad.append(f"{who}: wrong tool, kind or empty list")
        bad += [f"{who}: no {k}" for k in ("why", "src") if not x.get(k, "").strip()]
        bad += [f"{who}: unknown key {k}" for k in sorted(set(x) - {"tool", "what", "probe", "why", "src"})]
        listed += [(x.get("tool"), x.get("what"), p) for p in x.get("probe", [])]
        if x.get("what") != "untestable":
            bad += [f"{who}: no probe {p}" for p in x.get("probe", []) if p not in probes]
    bad += [f"{' '.join(x)} is listed twice" for x in sorted({x for x in listed if listed.count(x) > 1})]
    if bad:  # the rest needs well-formed entries
        return bad, None
    untestable, have = exc(exceptions, "any", "untestable"), {base(p) for p in probes if ":" not in p}
    every = set(spec.ext) | mandatory()
    bad += [f"{n} is required by RVA23S64, but not in level rva23" for n in sorted(mandatory() - set(spec.level("rva23")))]
    bad += [f"{n} is required by RVA23S64, so it cannot be untestable" for n in sorted(mandatory() & untestable)]
    bad += [f"{len(probes)} probes, not {PROBES}: change PROBES in check.py if that is meant"] * (len(probes) != PROBES)
    bad += [f"{n} has no probe" for n in sorted(every - have - untestable)]
    bad += [f"{n} has a probe but is called untestable" for n in sorted(have & untestable)]
    bad += [f"{n} is probed or untestable, but not in the spec" for n in sorted(({base(p) for p in probes} | untestable) - every - {"Sm"})]
    return bad, f"{len(have)} extensions with a probe, {len(probes)} probes\nuntestable: {', '.join(sorted(untestable))}"


def level(spec, exceptions, tool, lv, result):
    """Works exactly when the level has it."""
    got, out = result
    on = has(spec, lv)
    bad = [f"{p} {line}" for p, (works, line) in got.items() if base(p) in on and not works and p not in exc(exceptions, tool, "lacks")]
    bad += [f"{p} works, but is not in this level" for p, (works, _) in got.items() if base(p) not in on and works and p not in exc(exceptions, tool, "extra")]
    return bad, out


def required(results):
    """P0 exit criterion 3: no exceptions for what RVA23S64 requires."""
    must = mandatory()
    bad = [f"{tool}-{lv}: {p} {line}" for (tool, lv), (got, _) in results.items() for p, (works, line) in got.items() if base(p) in must and not works]
    return bad, "\n".join(f"{tool}-{lv}: {sum(base(p) in must for p in got)} probes of RVA23S64 extensions work" for (tool, lv), (got, _) in results.items())


def exceptions_true(spec, exceptions, results):
    """An entry has to be true in every level concerned, or it could hide something in one of them."""
    bad = []
    for tool in ("qemu", "spike"):
        mine = {lv: got for (t, lv), (got, _) in results.items() if t == tool}
        for p in sorted(exc(exceptions, tool, "lacks")):
            works = [got[p][0] for lv, got in mine.items() if base(p) in has(spec, lv)]
            if any(works) or not works:
                bad.append(f"{tool} does not lack {p}")
        for p in sorted(exc(exceptions, tool, "extra")):
            works = [got[p][0] for lv, got in mine.items() if base(p) not in has(spec, lv)]
            if not all(works) or not works:
                bad.append(f"{tool} has no extra {p}")
    nowhere = sorted(p for p in exc(exceptions, "qemu", "lacks") & exc(exceptions, "spike", "lacks"))
    return bad, f"probes that work on neither tool: {', '.join(nowhere) or 'none'}\n" + "\n".join(f"{x['tool']} {x['what']}: {', '.join(x['probe'])}: {x['why']}" for x in exceptions)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--spec", type=pathlib.Path, default=ROOT / "spec/isa.toml")
    ap.add_argument("--exceptions", type=pathlib.Path, default=SRC / "exceptions.toml")
    ap.add_argument("--src", type=pathlib.Path, default=SRC)
    ap.add_argument("--tools", type=pathlib.Path, default=TOOLS)
    ap.add_argument("--elf", type=pathlib.Path, help="a program that is already built, for the negative tests")
    a = ap.parse_args()
    spec, exceptions, items = isa.Spec(a.spec), load_exceptions(a.exceptions), []
    combos = [(tool, lv) for tool in ("qemu", "spike") for lv in isa.LEVELS]

    def add(id, result):
        bad, ev = result
        items.append(status.item(id, "FAIL" if bad else "PASS", reason="; ".join(bad) or None, evidence=ev))

    absent = [t for t in (check_spec.GCC, check_spec.QEMU, check_spec.SPIKE) if not (a.tools / t).exists()]
    if absent:
        return status.write("isa-probe", [status.item("tools", "NOT_RUN", reason=f"not installed: {', '.join(absent)}")])
    results = {}
    with tempfile.TemporaryDirectory() as d:
        try:
            elf = a.elf or build(pathlib.Path(d) / "probe.elf", a.src, a.tools)
        except (Broken, OSError, subprocess.TimeoutExpired) as e:
            return status.write("isa-probe", [status.item("build", "FAIL", reason=str(e))])

        def one(c):
            try:
                return measure(c[0], spec, c[1], elf, a.tools)
            except (Broken, OSError) as e:
                return e
        with ThreadPoolExecutor(6) as pool:
            for c, r in zip(combos, pool.map(one, combos)):
                if isinstance(r, Exception):
                    items.append(status.item(f"{c[0]}-{c[1]}", "FAIL", reason=str(r)))
                else:
                    results[c] = r
    if results:
        cov = coverage(spec, exceptions, set().union(*(got for got, _ in results.values())))
        add("coverage", cov)
        if cov[1]:  # else the exception list is malformed
            for c, r in results.items():
                add(f"{c[0]}-{c[1]}", level(spec, exceptions, *c, r))
    if len(results) == len(combos):
        every, common = (f(*(set(got) for got, _ in results.values())) for f in (set.union, set.intersection))
        add("same-probes", ([f"{p} is missing in one of the runs" for p in sorted(every - common)], f"in all {len(combos)} runs: {', '.join(sorted(common))}"))
        add("rva23-required", required(results))
        if cov[1]:
            add("exceptions", exceptions_true(spec, exceptions, results))
    return status.write("isa-probe", items)


if __name__ == "__main__":
    sys.exit(main())
