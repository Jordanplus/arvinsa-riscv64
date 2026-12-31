#!/usr/bin/env python3
"""spec-check: is spec/isa.toml consistent, complete, and what the tools really take and announce?

The generated settings all come from one file, so comparing them with each other proves nothing. The references are
UDB's RVA23S64 list, QEMU's own CPU models, and what QEMU, GCC and Spike report for the generated settings.
What a tool announces is a claim; behaviour is tested by isa-probe (P0-8).

Usage: check_spec.py [--spec FILE] [--doc FILE] [--tools DIR]
"""
import argparse
import json
import pathlib
import re
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "flow"), str(ROOT / "spec")]
import isa  # noqa: E402
import status  # noqa: E402

TOOLS = ROOT / ".tools"
QEMU, SPIKE, GCC = "qemu/bin/qemu-system-riscv64", "spike/bin/spike", "riscv64-elf-gcc/bin/riscv64-elf-gcc"
# kinds of exceptions that are checked for each tool
KINDS = {"qemu": {"missing", "no-switch", "not-announced", "extra", "forced-off"},
         "spike": {"missing", "no-switch", "extra"}, "gcc": {"no-switch", "extra"}}
HART = {"xlen", "priv", "vlen", "elen", "cache_block", "triggers"}
# how Spike, the GCC driver and the assembler say that they do not know a name
UNKNOWN = re.compile("unsupported extension: |is unsupported standard |must be more than 1 letter|"
                     "unknown prefixed ISA extension")
MMU = ("Sv39", "Sv48", "Sv57")
# QEMU properties that are not extensions; a wrong one does not show in the device tree. The number of HPM counters
# (pmu-mask) is left out: it is not in isa.toml, and QEMU's two models differ in it.
HART_PROPERTIES = ("mmu", "pmp", "num-pmp-regions", "pmp-granularity", "priv_spec", "vext_spec", "vlen", "elen",
                   "cbom_blocksize", "cbop_blocksize", "cboz_blocksize", "num-triggers")


class Refused(Exception):
    """The tool did not take the setting, or warned about it."""


def sh(cmd, text=""):
    """Run a program, given as a path below TOOLS or as a name in PATH."""
    exe = TOOLS / cmd[0] if "/" in cmd[0] else cmd[0]
    r = subprocess.run([exe, *cmd[1:]], input=text, capture_output=True, text=True, timeout=30)
    err = "\n".join(x for x in r.stderr.splitlines() if "dtb dumped to" not in x).strip()
    if r.returncode or err:
        raise Refused(f"{pathlib.Path(cmd[0]).name}: {err[-300:] or 'no message'} (exit code {r.returncode})")
    return r.stdout


def mmu(dts):
    """Every Sv mode up to the announced one."""
    m = re.search(r'mmu-type = "riscv,(\w+)"', dts)
    top = m[1].capitalize() if m else None
    return set(MMU[:MMU.index(top) + 1]) if top in MMU else set()


def qemu_announces(cpu):
    """Both lists of the device tree; they are not always the same."""
    with tempfile.TemporaryDirectory() as d:
        sh([QEMU, "-M", f"virt,dumpdtb={d}/t.dtb", "-cpu", cpu, "-display", "none"])
        dts = sh(["dtc", "-q", "-I", "dtb", "-O", "dts", f"{d}/t.dtb"])
    letters, *rest = re.search(r'riscv,isa = "rv64(\w+)"', dts)[1].split("_")
    return set(re.findall(r'"(\w+)"', re.search(r"riscv,isa-extensions = (.*);", dts)[1])) | {*letters, *rest} | mmu(dts), dts


def qmp(cpu, commands):
    """Answers of QEMU's control interface; None for an error."""
    ask = [("qmp_capabilities", {}), *commands, ("quit", {})]
    out = sh([QEMU, "-M", "virt", "-cpu", cpu, "-display", "none", "-S", "-bios", "none", "-qmp", "stdio"],
             "".join(json.dumps({"execute": c, "arguments": a}) + "\n" for c, a in ask))
    answers = [r.get("return") for r in map(json.loads, out.splitlines()) if "return" in r or "error" in r]
    return answers[1:-1]


def qemu_properties(cpu):
    """What QEMU really set, not only what it announces. The extensions themselves are compared elsewhere."""
    return dict(zip(HART_PROPERTIES, qmp(cpu, [("qom-get", {"path": "/machine/soc0/harts[0]", "property": n})
                                               for n in HART_PROPERTIES]), strict=True))


def qemu_options():
    """Every property of the CPU. `-device rv64i-riscv-cpu,help` leaves out the extensions."""
    names = {p["name"] for p in qmp("rva23s64", [("device-list-properties", {"typename": "rv64i-riscv-cpu"})])[0]}
    if "zba" not in names:
        raise Refused("QEMU's list of CPU properties has no extensions")
    return names


def spike_announces(args):
    dts = sh([SPIKE, *args, "--dump-dts", "/dev/null"])
    return mmu(dts), dts


def compile_nothing(march, abi):
    """Through the assembler too: it has its own list of names."""
    sh([GCC, f"-march={march}", f"-mabi={abi}", "-c", "-x", "c", "/dev/null", "-o", "/dev/null"])


def gcc_announces(march):
    compile_nothing(march, "lp64d")
    out = sh([GCC, f"-march={march}", "-mabi=lp64d", "-dM", "-E", "-x", "c", "/dev/null"])
    return {n for n, v in re.findall(r"^#define __riscv_([a-z0-9]+) (\d+)$", out, re.M) if int(v) >= 1000}, out


def takes(tool, name, options):
    """Does the tool have an option for this extension?"""
    n = name.lower()
    if tool == "qemu":
        return n in options
    try:
        if tool == "spike":
            sh([SPIKE, f"--isa=rv64i_{n}", "--dump-dts", "/dev/null"])
        else:
            compile_nothing(f"rv64i_{n}", "lp64")
        return True
    except Refused as e:
        if not UNKNOWN.search(str(e)):  # refused for another reason
            raise
        return False


def names(xs):
    return ", ".join(sorted(xs))


def diff(got, want):
    """Differences in words; empty when equal."""
    return ([f"not in the spec: {names(got - want)}"] * bool(got - want)
            + [f"missing: {names(want - got)}"] * bool(want - got))


def structure(s):
    bad = []
    count = [n for lv in isa.LEVELS for n in s.by_level[lv]]
    bad += [f"{n} is listed twice" for n in {n for n in count if count.count(n) > 1}]
    bad += [f"unknown or missing hart parameter {k}" for k in sorted(set(s.hart) ^ HART)]
    for n, e in s.ext.items():
        bad += [f"{n}: unknown key {k}" for k in set(e) - {"level", "implies", "mmode"}]
        # mmode takes a name out of the comparisons with the standards, so it is for machine-level names only
        bad += [f"{n} has mmode but is not an Sm name"] * ("mmode" in e and not n.startswith("Sm"))
        below = set(s.level(e["level"]))
        for i in e.get("implies", []) + ([e["mmode"]] if "mmode" in e else []):
            if i not in below:
                bad.append(f"{n} ({e['level']}) needs {i}, which is not in that level")
    for x in s.exceptions:
        who = f"exception {x.get('tool')}/{x.get('what')}"
        if x.get("what") not in KINDS.get(x.get("tool"), ()) or not x.get("ext"):
            bad.append(f"{who}: wrong tool, kind or empty list")
        extra = set(x) - {"tool", "what", "ext", "why", "src"} - ({"option"} if x.get("what") == "forced-off" else set())
        bad += [f"{who}: unknown key {k}" for k in sorted(extra)]
        bad += [f"{who}: no {k}" for k in ("why", "src") if not x.get(k, "").strip()]
        bad += [f"{who}: {n} is not in the spec" for n in x.get("ext", []) if n not in s.ext and x.get("what") != "extra"]
    for tool in KINDS:
        bad += [f"exception {tool}: {n} is both missing and no-switch"
                for n in sorted(s.exc(tool, "missing") & s.exc(tool, "no-switch"))]
    bad += [f"exception qemu/forced-off: {n} is in every level" for n in s.forced_off() if n in s.level("rva23")]
    return bad, f"{len(s.ext)} extensions, {len(s.exceptions)} exceptions"


def profile(s):
    """Level rva23 without our machine-level additions == UDB's RVA23S64, which also lists Sm (M-mode itself)."""
    t = (ROOT / "spec/ref/udb-RVA23S64.yaml").read_text()
    block = re.search(r"^mandatory_extensions:\n((?:[- ] .*\n)+)", t, re.M)[1]
    udb = dict(re.findall(r"- name: (\w+)\n  version: (.*)\n", block))
    ours = {n for n in s.level("rva23") if "mmode" not in s.ext[n]}
    bad = diff(ours, set(udb) - {"Sm"})
    if udb["S"] != f"~> {s.hart['priv']}.0":
        bad.append(f"priv is {s.hart['priv']}, UDB has S {udb['S']}")
    if s.hart["cache_block"] != 64 or s.hart["vlen"] < 128:
        bad.append("cache_block and vlen break Zic64b or Zvl128b")
    return bad, f"isa.toml: {names(ours)}\n\nUDB:\n{block}"


def level(s, tool, lv):
    announce = {"qemu": qemu_announces, "spike": spike_announces, "gcc": gcc_announces}[tool]
    setting = getattr(s, tool)(lv)
    got, raw = announce(setting)
    canon = {n.lower(): n for n in s.ext}
    got = {canon.get(g.lower(), g) for g in got}
    want = set(s.level(lv)) - s.exc(tool, "missing", "not-announced")
    if tool == "spike":  # only the translation mode is announced independently of our string
        want &= set(MMU)
    if tool == "gcc":
        want -= s.exc(tool, "no-switch")
    return diff(got - (s.exc(tool, "extra") - want), want), got, f"{setting}\n\n{raw}"


def models(s):
    """QEMU's own models of the two standards: the same extensions as our level, apart from our machine-level additions,
    and the same HART_PROPERTIES."""
    bad, ev = [], ""
    known = {n.lower() for n in s.exc("qemu", "extra", "forced-off")}
    silent = s.exc("qemu", "not-announced")
    for cpu, lv in (("rva23s64", "rva23"), ("riscv-server-ref", "server")):
        got = {g.lower() for g in qemu_announces(cpu)[0]}
        lack = got - {n.lower() for n in s.level(lv)} - known
        more = {n.lower() for n in s.level(lv) if "mmode" not in s.ext[n] and n not in silent} - got
        bad += [f"{cpu} has {names(lack)}, level {lv} does not"] * bool(lack)
        bad += [f"level {lv} has {names(more)}, {cpu} does not"] * bool(more)
        ours = qemu_properties(s.qemu(lv))
        theirs = qemu_properties(cpu) | {"pmp": True}  # the models have no PMP, a real core does
        bad += [f"{k} is {ours[k]}, {cpu} has {v}" for k, v in theirs.items() if ours[k] != v or v is None]
        ev += f"{cpu}: {names(got)}\nexpected: {theirs}\nours:     {ours}\n"
    return bad, ev


def exceptions(s, tool, announced):
    """An exception that is no longer true has to go."""
    bad, options = [], qemu_options() if tool == "qemu" else None
    absent, every = s.exc(tool, "missing", "no-switch"), set().union(*announced)
    bad += [f"{n} has an option now" for n in sorted(absent) if takes(tool, n, options)]
    bad += [f"{n} is announced now" for n in sorted(s.exc(tool, "missing", "not-announced") & every)]
    bad += [f"{n} is not an extra any more" for n in sorted(s.exc(tool, "extra"))
            if not any(n in a and n not in s.level(lv) for a, lv in zip(announced, isa.LEVELS))]
    if tool == "qemu":
        for n, option in s.forced_off().items():
            on = [o for o in s.qemu("rva23").split(",") if o != f"{option}=false"]
            if n.lower() not in qemu_announces(",".join(on))[0]:
                bad.append(f"{n} does not turn itself on any more")
    ev = [f"{x['what']}: {', '.join(x['ext'])}: {x['why']}" for x in s.exceptions if x["tool"] == tool]
    if options:
        ev.append(f"options of the tool: {names(options)}")
    return bad, "\n".join(ev)


def document(s, doc):
    """The candidates that nothing else pulls in are the rows of the table in section 6 of the ISA document."""
    sec = re.search(r"^## 6\..*?(?=^## 7\.)", doc, re.M | re.S)[0]
    rows = [r.split("|")[1] for r in sec.splitlines() if re.match(r"\| Z|\| S", r)]
    doc_names = {n.strip() for r in rows for n in re.sub(r"（.*?）", "", r).split("、")}
    cand = {n: e for n, e in s.by_level["candidate"].items() if "mmode" not in e}
    pulled = {i for n, e in cand.items() for i in e.get("implies", [])}
    # Zacas is a row of its own although Ziccamoc needs it, so pulled-in names may, but need not, be rows
    roots = set(cand) - pulled
    return ([f"in the document only: {names(doc_names - set(cand))}"] * bool(doc_names - set(cand))
            + [f"in isa.toml only: {names(roots - doc_names)}"] * bool(roots - doc_names)), "\n".join(rows)


def main():
    global TOOLS
    ap = argparse.ArgumentParser()
    ap.add_argument("--spec", type=pathlib.Path, default=ROOT / "spec/isa.toml")
    ap.add_argument("--doc", type=pathlib.Path, default=ROOT / "docs/arch/isa-extensions.md")
    ap.add_argument("--tools", type=pathlib.Path, default=TOOLS)
    a = ap.parse_args()
    TOOLS = a.tools.resolve()
    s, items = isa.Spec(a.spec), []

    def add(id, f, *args, tool=None):
        if tool and not (TOOLS / tool).exists():
            items.append(status.item(id, "NOT_RUN", reason=f"not installed: {tool}"))
            return None
        try:
            bad, *more, ev = f(*args)
        except (Refused, OSError, subprocess.TimeoutExpired, ValueError) as e:  # or the tool is broken
            bad, more, ev = [str(e)], [None], None
        items.append(status.item(id, "FAIL" if bad else "PASS", reason="; ".join(bad) or None, evidence=ev))
        return more[0] if more else None

    add("structure", structure, s)
    add("rva23-profile", profile, s)
    add("document", document, s, a.doc.read_text())
    add("qemu-models", models, s, tool=QEMU)
    for tool, exe in (("qemu", QEMU), ("spike", SPIKE), ("gcc", GCC)):
        announced = [add(f"{tool}-{lv}", level, s, tool, lv, tool=exe) for lv in isa.LEVELS]
        if None not in announced:
            add(f"{tool}-exceptions", exceptions, s, tool, announced, tool=exe)
        else:
            items.append(status.item(f"{tool}-exceptions", "NOT_RUN", reason=f"{tool} did not take every level"))
    return status.write("spec-check", items)


if __name__ == "__main__":
    sys.exit(main())
