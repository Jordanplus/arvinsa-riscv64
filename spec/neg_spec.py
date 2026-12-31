#!/usr/bin/env python3
"""Negative tests of spec-check: break spec/isa.toml, the document or a tool in one place, and the named item must
turn FAIL and say why."""
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

from check_spec import GCC, QEMU, SPIKE
from isa import ROOT, Spec

OUT = "build/neg/spec"
# extensions whose removal spec-check cannot see
UNSEEN = {"Smctr": "QEMU does not announce it when only ssctr is given, Spike and GCC do not know it"}
SPEC = (ROOT / "spec/isa.toml").read_text()
DOC = (ROOT / "docs/arch/isa-extensions.md").read_text()


def run(n, spec, doc, tools):
    d = ROOT / OUT / str(n)
    d.mkdir(parents=True)
    (d / "isa.toml").write_text(spec)
    (d / "doc.md").write_text(doc)
    subprocess.run([sys.executable, str(ROOT / "flow/status.py"), "run", "spec-check", "--", sys.executable,
                    str(ROOT / "spec/check_spec.py"), "--spec", str(d / "isa.toml"), "--doc", str(d / "doc.md"),
                    "--tools", str(tools)], capture_output=True, env={**os.environ, "STATUS_DIR": f"{OUT}/{n}"})
    return {i["id"]: (i["status"], i["reason"] or "") for i in json.loads((d / "spec-check.json").read_text())["items"]}


def broken(tool, script, mode=0o755):
    """A copy of .tools (links) in which one program is replaced by a shell script; $REAL is the program."""
    d = pathlib.Path(tempfile.mkdtemp(dir=ROOT / OUT, prefix="tools-"))
    for t in (ROOT / ".tools").iterdir():
        if t.name != tool.split("/")[0]:
            (d / t.name).symlink_to(t)
    if script:
        (d / tool).parent.mkdir(parents=True)
        (d / tool).write_text(f"#!/bin/sh\nREAL={ROOT / '.tools' / tool}\n{script}\n")
        (d / tool).chmod(mode)
    return d


def drop(name):
    """The spec without this extension and its machine-level part: lines, implies and exception lists."""
    s = SPEC
    for n in [name] + [n for n, e in Spec().ext.items() if e.get("mmode") == name]:
        s = drop_one(s, n)
    return s


def drop_one(s, name):
    s = re.sub(rf"(?m)^{name} = .*\n", "", s)
    s = re.sub(rf'"{name}", |, "{name}"(?=[\],])', "", s)
    s = re.sub(rf'implies = \["{name}"\]', "implies = []", s)
    return re.sub(rf'\n\[\[exception\]\]\n(?:.*\n){{2}}ext = \["{name}"\]\n(?:\w.*\n)+', "", s)


def sub(old, new):
    assert SPEC.count(old) == 1, (old, SPEC.count(old))
    return SPEC.replace(old, new)


def drop_line(s, name, last=False):
    """Without the first (or last) line that defines this name; for moving it to another level."""
    lines = s.splitlines(True)
    at = [i for i, x in enumerate(lines) if x.startswith(f"{name} = ")]
    del lines[at[-1 if last else 0]]
    return "".join(lines)


def case(name, item=None, text="", spec=SPEC, doc=DOC, tools=ROOT / ".tools", state="FAIL"):
    """item: which item must turn red, None for any; text: what its reason must contain."""
    assert (spec, doc, tools) != (SPEC, DOC, ROOT / ".tools"), f"{name}: nothing is broken"
    return name, item, text, state, (spec, doc, tools)


def cases():
    s = Spec()
    # P0 exit criterion 3: every single extension must be missed when it goes.
    for n, e in s.ext.items():
        if n in UNSEEN:
            yield case(f"known gap: {n} removed: {UNSEEN[n]}", spec=drop_one(SPEC, n), state="UNSEEN")
        elif "mmode" in e:
            yield case(f"{e['level']}: {n} removed", spec=drop_one(SPEC, n))
        else:
            yield case(f"{e['level']}: {n} removed", "rva23-profile" if e["level"] == "rva23" else None, spec=drop(n))
    # every exception is needed, and has to say why
    blocks = re.findall(r"\n\[\[exception\]\]\n(?:\w.*\n)+", SPEC)
    assert len(blocks) == len(s.exceptions)
    for b in blocks:
        tool, what = re.search(r'tool = "(.*)"\nwhat = "(.*)"', b).groups()
        name = f"exception {tool}/{what} {re.search(r'ext = (.{0,30})', b)[1]}"
        yield case(f"{name}: removed", spec=SPEC.replace(b, "\n"))
        for key in ("why", "src"):
            yield case(f"{name}: no {key}", "structure", f"no {key}", SPEC.replace(b, re.sub(rf'{key} = ".*"', f'{key} = ""', b)))

    def exc(tool, what, *ext, more=""):
        return SPEC + f'\n[[exception]]\ntool = "{tool}"\nwhat = "{what}"\next = {json.dumps(ext)}\nwhy = "x"\nsrc = "x"\n{more}'
    yield case("exception: qemu lacks Zicond, but it does not", "qemu-exceptions", "Zicond has an option", exc("qemu", "missing", "Zicond"))
    yield case("exception: qemu has no switch for Zba, but it does", "qemu-exceptions", "Zba has an option", exc("qemu", "no-switch", "Zba"))
    yield case("exception: spike lacks Zba, but it does not", "spike-exceptions", "Zba has an option", exc("spike", "missing", "Zba"))
    yield case("exception: gcc refuses V alone for another reason", "gcc-exceptions", "requires the 'M'", exc("gcc", "no-switch", "V"))
    yield case("exception: Zba not announced, but it is", "qemu-exceptions", "Zba is announced", exc("qemu", "not-announced", "Zba"))
    yield case("exception: an extra that is not there", "qemu-exceptions", "Zicfilp is not an extra", exc("qemu", "extra", "Zicfilp"))
    yield case("exception: forced-off, but never on", "qemu-exceptions", "Zkr does not turn itself on", exc("qemu", "forced-off", "Zkr"))
    yield case("exception: forced-off, but in every level", "structure", "Zba is in every level", exc("qemu", "forced-off", "Zba"))
    yield case("exception: a kind that is not checked for the tool", "structure", "wrong tool, kind", exc("spike", "not-announced", "Zba"))
    yield case("exception: unknown tool", "structure", "wrong tool, kind", exc("sail", "missing", "Zba"))
    yield case("exception: empty list", "structure", "empty list", exc("spike", "missing"))
    yield case("exception: unknown key", "structure", "unknown key expires", exc("spike", "missing", "Zba", more='expires = "x"\n'))
    yield case("exception: not an extension of the spec", "structure", "Zfoo is not in the spec", exc("spike", "missing", "Zfoo"))
    yield case("exception: missing and no-switch at once", "structure", "both missing and no-switch", exc("spike", "missing", "Sv39"))

    def ext(level, line):
        return sub(f"[ext.{level}]\n", f"[ext.{level}]\n{line}\n")
    yield case("rva23: one too many", "rva23-profile", "not in the spec: Zbc", ext("rva23", "Zbc = {}"))
    yield case("server: one too many", "qemu-models", "level server has zbc", ext("server", "Zbc = {}"))
    yield case("server: one too many that QEMU does not know", "qemu-models", "level server has ssqosid",
               drop_line(ext("server", 'Ssqosid = { implies = ["S"] }'), "Ssqosid", last=True))
    yield case("candidate: one too many", "document", "in isa.toml only: Zbc", ext("candidate", "Zbc = {}"))
    yield case("candidate: a name no tool knows", "qemu-candidate", "znosuch", ext("candidate", "Znosuch = {}"))
    yield case("candidate moved to rva23", "rva23-profile", "Zama16b", ext("rva23", "Zama16b = {}").replace("Zama16b = {}\nSspm", "Sspm"))
    yield case("rva23: Zawrs moved up", "rva23-profile", "Zawrs", drop_line(ext("server", "Zawrs = {}"), "Zawrs"))
    yield case("rva23: QEMU's model has more", "qemu-models", "rva23s64 has zawrs", drop_line(ext("server", "Zawrs = {}"), "Zawrs"))
    yield case("listed twice", "structure", "Zba is listed twice", ext("candidate", "Zba = {}"))
    yield case("mmode on a name that is not machine-level", "structure", "Zbc has mmode", ext("rva23", 'Zbc = { mmode = "Zicond" }'))
    yield case("mmode for something in a higher level", "structure", "Smstateen (rva23) needs Zkr", sub('mmode = "Ssstateen"', 'mmode = "Zkr"'))
    yield case("implies a higher level", "structure", "Zicond (rva23) needs Zkr", sub("Zicond = {}\n", 'Zicond = { implies = ["Zkr"] }\n'))
    yield case("misspelt key", "structure", "unknown key implise", sub("Zvbc = { implies", "Zvbc = { implise"))
    yield case("unknown hart parameter", "structure", "parameter vlne", sub("xlen = 64\n", "xlen = 64\nvlne = 128\n"))
    yield case("wrong privileged version", "rva23-profile", "priv is 1.12", sub('priv = "1.13"', 'priv = "1.12"'))
    yield case("vlen too small for V", "rva23-profile", "vlen", sub("vlen = 128 ", "vlen = 64 "))
    yield case("wrong cache block", "rva23-profile", "cache_block", sub("cache_block = 64", "cache_block = 32"))
    yield case("hart setting not as in rva23s64", "qemu-models", "rva23s64 has 128", sub("vlen = 128 ", "vlen = 256 "))
    yield case("hart setting not as in riscv-server-ref", "qemu-models", "riscv-server-ref has 11", sub("triggers = 11", "triggers = 4"))

    yield case("candidate only in the document", "document", "in the document only: Zfoo", doc=DOC.replace("| Svvptc | 選配", "| Svvptc、Zfoo | 選配"))
    yield case("section 6 of the document gone", "checker-ran", doc=DOC.replace("## 6. ", "## 6 "))

    yield case("tool: warns", "spike-rva23", "warning: x", tools=broken(SPIKE, 'echo "warning: x" >&2; exec $REAL "$@"'))
    yield case("tool: fails without a message", "gcc-rva23", "exit code 3", tools=broken(GCC, '$REAL "$@"; exit 3'))
    yield case("tool: does not start", "spike-rva23", "Permission denied", tools=broken(SPIKE, "exit", mode=0o644))
    yield case("tool: talks nonsense", "qemu-models", "", tools=broken(QEMU, 'echo nonsense; exec $REAL "$@"'))
    yield case("tool: not installed", "gcc-rva23", "not installed", tools=broken(GCC, None), state="NOT_RUN")
    yield case("tool: not installed, exceptions", "gcc-exceptions", "did not take", tools=broken(GCC, None), state="NOT_RUN")
    yield case("tool: QEMU lists no extensions", "qemu-exceptions", "has no extensions",
               tools=broken(QEMU, """$REAL "$@" | sed 's/"name": "zba"/"name": "zbx"/'"""))
    yield case("tool: QEMU has no such property", "qemu-models", "has None",
               tools=broken(QEMU, """case "$*" in *-qmp*) sed 's/"num-triggers"/"nosuch"/' | $REAL "$@";; *) exec $REAL "$@";; esac"""))


def main():
    shutil.rmtree(ROOT / OUT, ignore_errors=True)
    base = run("base", SPEC, DOC, ROOT / ".tools")
    if {v for v, _ in base.values()} != {"PASS"}:
        print(f"baseline is not usable: { {k: v for k, v in base.items() if v[0] != 'PASS'} }")
        return 1
    todo = list(cases())
    with ThreadPoolExecutor(6) as pool:
        got = list(pool.map(lambda c: run(c[0], *c[1][4]), enumerate(todo)))
    failed = 0
    for (name, item, text, state, _), g in zip(todo, got):
        red = [k for k, (v, _) in g.items() if v != "PASS"]
        hits = [g[k] for k in ([item] if item else red) if k in g]
        ok = any(v == state and text in reason for v, reason in hits)
        # a crash is only accepted where it is the expected answer
        ok = ok and ("checker-ran" not in red or item == "checker-ran")
        if state == "UNSEEN":  # still true?
            ok = not red
        failed += not ok
        print(f"  {'PASS' if ok else 'FAIL'}  {name:<62} {', '.join(red) or 'nothing turned FAIL'}")
        if not ok:
            print(f"        wanted {item or 'any item'} {state} {text!r}, got {hits}")
    print(f"neg-spec: {len(todo) - failed}/{len(todo)} PASS")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
