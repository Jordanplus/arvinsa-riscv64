#!/usr/bin/env python3
"""Negative tests of isa-probe: break the spec, the exception list, a tool or the program in one place, and the named item
must turn FAIL and say why. That the probes themselves can fail is shown by remove.py, except for those that it names."""
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

import check
from check_spec import GCC, QEMU, SPIKE

import neg_spec  # its helpers to break isa.toml and the tools

ROOT, OUT = check.ROOT, "build/neg/isa-probe"
neg_spec.OUT = OUT
SPEC, EXC = neg_spec.SPEC, (check.SRC / "exceptions.toml").read_text()
ITEMS = {"coverage", "same-probes", "rva23-required", "exceptions", *(f"{t}-{lv}" for t in ("qemu", "spike") for lv in check.isa.LEVELS)}


def run(n, **inputs):
    d = ROOT / OUT / str(n)
    d.mkdir(parents=True)
    args = {"elf": ROOT / OUT / "probe.elf", **inputs}
    for name in ("spec", "exceptions"):
        if name in args:
            (d / f"{name}.toml").write_text(args[name])
            args[name] = d / f"{name}.toml"
    if args["elf"] is None:
        del args["elf"]
    subprocess.run([sys.executable, str(ROOT / "flow/status.py"), "run", "isa-probe", "--", sys.executable,
                    str(check.SRC / "check.py"), *(str(x) for k, v in args.items() for x in (f"--{k}", v))],
                   capture_output=True, env={**os.environ, "STATUS_DIR": f"{OUT}/{n}"})
    return {i["id"]: (i["status"], i["reason"] or "") for i in json.loads((d / "isa-probe.json").read_text())["items"]}


def recorder():
    """Tools that run a simulator once for each set of options and then repeat what it said: a changed exception list does not
    change what the simulators do."""
    d = ROOT / OUT / "recorder"
    (d / GCC).parent.mkdir(parents=True)
    (d / GCC).symlink_to(check.TOOLS / GCC)
    for tool in (QEMU, SPIKE):
        (d / tool).parent.mkdir(parents=True)
        (d / tool).write_text(f"""#!/bin/sh
f={d / tool}-$(printf '%s\\n' "$@" | cksum | tr ' ' -)
[ -f $f.rc ] || {{ {check.TOOLS / tool} "$@" >$f.out 2>$f.err; echo $? >$f.rc; }}
cat $f.out; cat $f.err >&2; exit $(cat $f.rc)
""")
        (d / tool).chmod(0o755)
    return d


def program(change):
    """A copy of the program's source, changed."""
    d = pathlib.Path(neg_spec.tempfile.mkdtemp(dir=ROOT / OUT, prefix="src-"))
    for f in check.SRC.iterdir():
        if f.suffix in (".c", ".h", ".S", ".ld"):
            shutil.copy(f, d)
    change(d)
    return d


def cases():
    """name, item, text in its reason, status, inputs"""
    must = check.mandatory()
    for n, e in check.isa.Spec().ext.items():  # P0 exit criterion 3
        if n == "U":  # neither simulator starts then
            yield "spec: U removed", "qemu-rva23", "S extension without U", "FAIL", dict(spec=neg_spec.drop(n))
            continue
        yield f"spec: {n} removed", "coverage", f"{n} is " + ("required by RVA23S64, but not in level rva23" if n in must else "probed or untestable, but not in the spec"), \
            "FAIL", dict(spec=neg_spec.drop_one(SPEC, n) if "mmode" in e else neg_spec.drop(n))
    yield "spec: one too many", "coverage", "Zbc has no probe", "FAIL", dict(spec=neg_spec.sub("[ext.candidate]\n", "[ext.candidate]\nZbc = {}\n"))

    for b in re.findall(r"\n\[\[exception\]\]\n(?:\w.*\n)+", EXC):
        what = " ".join(re.findall(r'^(?:tool|what) = "(.*)"', b, re.M)) + " " + re.search(r"probe = (.{0,40})", b)[1]
        if 'what = "always-on"' not in b:  # those are for remove.py
            yield f"exceptions: {what}: removed", None, "", "FAIL", dict(exceptions=EXC.replace(b, "\n"))
        for k in ("why", "src"):
            yield f"exceptions: {what}: no {k}", "coverage", f"no {k}", "FAIL", dict(exceptions=EXC.replace(b, re.sub(rf'{k} = ".*"', f'{k} = ""', b)))

    def exc(tool, what, *probe, more=""):
        return dict(exceptions=EXC + f'\n[[exception]]\ntool = "{tool}"\nwhat = "{what}"\nprobe = {json.dumps(probe)}\nwhy = "x"\nsrc = "x"\n{more}')
    yield "exceptions: qemu lacks Zba, but it does not", "exceptions", "qemu does not lack Zba", "FAIL", exc("qemu", "lacks", "Zba")
    yield "exceptions: spike has an extra Zvkg, but it does not", "exceptions", "spike has no extra Zvkg", "FAIL", exc("spike", "extra", "Zvkg")
    yield "exceptions: Zba untestable, but it has a probe", "coverage", "Zba has a probe but is called untestable", "FAIL", exc("any", "untestable", "Zba")
    yield "exceptions: a name that is no probe", "coverage", "no probe Zfoo", "FAIL", exc("qemu", "lacks", "Zfoo")
    yield "exceptions: unknown kind", "coverage", "wrong tool, kind", "FAIL", exc("qemu", "broken", "Zba")
    yield "exceptions: untestable on one tool only", "coverage", "wrong tool, kind", "FAIL", exc("qemu", "untestable", "Zba")
    yield "exceptions: empty list", "coverage", "empty list", "FAIL", exc("qemu", "lacks")
    yield "exceptions: unknown key", "coverage", "unknown key expires", "FAIL", exc("qemu", "lacks", "Zba", more='expires = "x"\n')

    yield "exceptions: Zba twice", "coverage", "qemu lacks Zba is listed twice", "FAIL", exc("qemu", "lacks", "Zba", "Zba")
    yield "exceptions: Zkt is required, but called untestable", "coverage", "Zkt is required by RVA23S64, so it cannot be untestable", "FAIL", exc("any", "untestable", "Zkt")
    yield "exceptions: tool any for lacks", "coverage", "wrong tool, kind", "FAIL", exc("any", "lacks", "Zba")
    yield "exceptions: always-on for a name that is no probe", "coverage", "no probe Zfoo", "FAIL", exc("qemu", "always-on", "Zfoo")
    yield "exceptions: a misspelt table", "coverage", "unknown table exeption", "FAIL", dict(exceptions=EXC + '\n[[exeption]]\ntool = "qemu"\n')
    yield "exceptions: blank why", "coverage", "no why", "FAIL", dict(exceptions=re.sub('why = ".*"', 'why = "  "', EXC, count=1))
    yield "exceptions: fails only where the level has it not", "exceptions", "qemu does not lack Zkr", "FAIL", exc("qemu", "lacks", "Zkr")
    yield "exceptions: a part fails, only the extension is in the list", "spike-candidate", "Smctr:entry_access fails", "FAIL", \
        dict(exceptions=EXC.replace('"Smctr", "Smctr:entry_access"', '"Smctr"'))
    yield "spec: Zba moved from rva23 to server", "coverage", "Zba is required by RVA23S64, but not in level rva23", "FAIL", \
        dict(spec=neg_spec.drop_line(SPEC.replace("[ext.server]\n", "[ext.server]\nZba = {}\n"), "Zba"))

    def tool(which, script):
        return dict(tools=neg_spec.broken(which, script))
    for which, off in ((QEMU, "s/,zba=true/,zba=false/;s/,b=true//"), (SPIKE, "s/_zba_/_/;s/afdcbvh/afdcvh/")):
        t = "qemu" if which == QEMU else "spike"
        script = f'n=$#; while [ $n -gt 0 ]; do a=$(printf %s "$1" | sed "{off}"); shift; set -- "$@" "$a"; n=$((n-1)); done; exec $REAL "$@"'
        yield f"tool: {t} without Zba", f"{t}-rva23", "Zba fails at step", "FAIL", tool(which, script)
        yield f"tool: {t} without Zba, required", "rva23-required", f"{t}-rva23: Zba fails", "FAIL", tool(which, script)
        yield f"tool: {t} hangs", f"{t}-rva23", "no end after", "FAIL", tool(which, "exec sleep 30")
        yield f"tool: {t} stops early", f"{t}-rva23", "exit code", "FAIL", tool(which, '$REAL "$@" | grep -v DONE')
        yield f"tool: {t} exit code", f"{t}-rva23", "exit code 3", "FAIL", tool(which, '$REAL "$@"; exit 3')
        yield f"tool: {t} not installed", "tools", "not installed", "NOT_RUN", tool(which, None)
    yield "tool: extension that should be off", "qemu-rva23", "Zkr works, but is not in this level", "FAIL", \
        tool(QEMU, 'n=$#; while [ $n -gt 0 ]; do a=$(printf %s "$1" | sed "s/^rv64i,.*/&,zkr=true/"); shift; set -- "$@" "$a"; n=$((n-1)); done; exec $REAL "$@"')

    def says(e):  # changes the output
        return f'$REAL "$@" | sed "{e}"'

    def zba(state):
        return says(f"s/^PROBE Zba .*/PROBE Zba {state}/")
    fails = "fails at step 1, last cause 2"
    for which, name in ((QEMU, "qemu"), (SPIKE, "spike")):
        yield f"tool: {name} prints another line", f"{name}-rva23", "exit code 0", "FAIL", tool(which, 'echo odd; $REAL "$@"')
        yield f"tool: {name} prints after the end", f"{name}-rva23", "exit code 0", "FAIL", tool(which, says("s/^DONE/&\\nPROBE x works/"))
        yield f"tool: {name} probe without a result", f"{name}-rva23", "exit code 0", "FAIL", tool(which, says("s/^PROBE Zba works/PROBE Zba/"))
        yield f"tool: {name} warns", f"{name}-rva23", "disabling zba", "FAIL", tool(which, 'echo "warning: disabling zba" >&2; exec $REAL "$@"')
    second = 'case "$*" in *icount*) %s;; *) %s;; esac'
    real = 'exec $REAL "$@"'
    yield "tool: qemu, a probe for -icount fails there", "qemu-rva23", "Zkt fails", "FAIL", \
        tool(QEMU, second % (says(f"s/^PROBE Zkt .*/PROBE Zkt {fails}/"), says("s/^PROBE Zkt .*/PROBE Zkt works/")))
    yield "tool: qemu, another probe fails without -icount", "qemu-rva23", "not the same with -icount: Zba", "FAIL", tool(QEMU, second % (real, zba(fails)))
    yield "tool: qemu, another probe fails with -icount", "qemu-rva23", "not the same with -icount: Zba", "FAIL", tool(QEMU, second % (zba(fails), real))
    yield "tool: qemu breaks with -icount", "qemu-rva23", "exit code 3", "FAIL", tool(QEMU, second % ('$REAL "$@"; exit 3', real))
    yield "tool: qemu, event_switch is right", "exceptions", "qemu does not lack Sm:event_switch", "FAIL", \
        tool(QEMU, says("s/^PROBE Sm:event_switch .*/PROBE Sm:event_switch works/"))
    # by the ISA string of Spike: only candidate has zicfilp, server has zkr
    at = {"rva23": 'case "$*" in *zkr*) exec $REAL "$@";; *) %s;; esac', "server": 'case "$*" in *zicfilp*) exec $REAL "$@";; *zkr*) %s;; *) exec $REAL "$@";; esac',
          "candidate": 'case "$*" in *zicfilp*) %s;; *) exec $REAL "$@";; esac'}
    yield "tool: spike without Zba at level server only", "rva23-required", "spike-server: Zba fails", "FAIL", tool(SPIKE, at["server"] % zba(fails))
    yield "tool: spike breaks at level server only", "spike-server", "exit code 3", "FAIL", tool(SPIKE, at["server"] % "exit 3")
    yield "tool: spike loses a probe at level rva23 only", "same-probes", "Zba is missing in one of the runs", "FAIL", tool(SPIKE, at["rva23"] % says("/^PROBE Zba /d"))
    yield "tool: spike has Svvptc at level rva23, but not at server", "exceptions", "spike has no extra Svvptc", "FAIL", \
        tool(SPIKE, at["server"] % says(f"s/^PROBE Svvptc .*/PROBE Svvptc {fails}/"))
    yield "tool: spike lacks Zkr at candidate only, and is excused", "exceptions", "spike does not lack Zkr", "FAIL", \
        {**tool(SPIKE, at["candidate"] % says(f"s/^PROBE Zkr .*/PROBE Zkr {fails}/")), **exc("spike", "lacks", "Zkr")}

    def src(change):
        return dict(src=program(change), elf=None)
    yield "program: does not compile", "build", "error", "FAIL", src(lambda d: (d / "x.c").write_text("int x = ;\n"))
    yield "program: one probe less", "coverage", "Zba has no probe", "FAIL", \
        src(lambda d: [f.write_text(f.read_text().replace("PROBE(Zba)", "PROBE_PART(Zba, x)")) for f in d.glob("*.c")])
    yield "program: a probe twice", "qemu-rva23", "ran twice", "FAIL", \
        src(lambda d: (d / "x.c").write_text('#include "probe.h"\nPROBE(Zba) { return 0; }\n'))
    def extra(text):
        return src(lambda d: (d / "x.c").write_text('#include "probe.h"\n' + text))
    yield "program: a warning of the compiler", "build", "defined but not used", "FAIL", extra("static int f(void) { return 0; }\n")
    yield "program: a part of an unknown extension", "coverage", "Zfoo is probed or untestable, but not in the spec", "FAIL", extra("PROBE_PART(Zfoo, x) { return 1; }\n")
    yield "program: a part works where the extension is off", "qemu-rva23", "Zkr:x works, but is not in this level", "FAIL", extra("PROBE_PART(Zkr, x) { return 0; }\n")
    yield "program: a jump to address 0", "spike-rva23", "Zba:x fails at step ffffffffffffffff", "FAIL", \
        extra('PROBE_PART(Zba, x) { asm volatile("jalr ra, 0(zero)" ::: "ra"); return 5; }\n')
    yield "program: a part is lost", "coverage", f"{check.PROBES - 1} probes, not {check.PROBES}", "FAIL", \
        src(lambda d: (d / "scalar.c").write_text((d / "scalar.c").read_text().replace("PROBE_PART(Zicntr, instret)", "__attribute__((unused)) static int instret(void)")))
    yield "program: a trap where none is expected", "spike-rva23", "Zba:x fails at step 000000008", "FAIL", \
        src(lambda d: (d / "x.c").write_text('#include "probe.h"\nPROBE_PART(Zba, x) { asm volatile(".word 0"); return 0; }\n'))


def main():
    shutil.rmtree(ROOT / OUT, ignore_errors=True)
    (ROOT / OUT).mkdir(parents=True)
    check.build(ROOT / OUT / "probe.elf")
    recorded = recorder()
    base = run("base", tools=recorded)
    if {v for v, _ in base.values()} != {"PASS"} or set(base) != ITEMS:
        print(f"baseline is not usable: { {k: v for k, v in base.items() if v[0] != 'PASS'} }, items {sorted(ITEMS ^ set(base))}")
        return 1
    log = (ROOT / OUT / "base/evidence/isa-probe/qemu-rva23.log").read_text()
    if log.count("(second run, with -icount; ") != len(check.EXACT):
        print("baseline is not usable: the evidence does not say what comes from the run with -icount")
        return 1
    todo = list(cases())
    with ThreadPoolExecutor(4) as pool:  # each runs nine simulators
        got = list(pool.map(lambda c: run(c[0], **({"tools": recorded} if set(c[1][4]) == {"exceptions"} else {}), **c[1][4]), enumerate(todo)))
    failed = 0
    for (name, item, text, state, _), g in zip(todo, got):
        red = [k for k, (v, _) in g.items() if v != "PASS"]
        ok = "checker-ran" not in red and any(g[k][0] == state and text in g[k][1] for k in ([item] if item else red) if k in g)
        failed += not ok
        print(f"  {'PASS' if ok else 'FAIL'}  {name:<62} {', '.join(red) or 'nothing turned FAIL'}")
        if not ok:
            print(f"        wanted {item or 'any item'} {state} {text!r}, got {[g[k] for k in red][:2]}")
    print(f"neg-isa-probe: {len(todo) - failed}/{len(todo)} PASS")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
