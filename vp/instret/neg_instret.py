#!/usr/bin/env python3
"""Negative tests of instret: break the program, a simulator, a known answer or the exception list in one place. Exactly the
items named for the case must turn red, and the first of them must say why. The baseline has to be all PASS first."""
import json
import os
import re
import shutil
import subprocess
import sys

import check
import neg_spec  # its helper to break a tool
from check_spec import GCC, QEMU, SPIKE

ROOT, OUT = check.ROOT, "build/neg/instret"
neg_spec.OUT = OUT
EXC = (check.SRC / "exceptions.toml").read_text()
NAME = {QEMU: "qemu", SPIKE: "spike"}


def at(*what, levels=check.isa.LEVELS):
    return [f"{w}-{lv}" for w in what for lv in levels]


ITEMS = {*at("qemu", "spike", "same", "total", "trace"), "segments", "exceptions", "harts", "plugin"}


def run(n, patch="", **inputs):
    """patch: Python that changes check.py before its main()"""
    d = ROOT / OUT / str(n)
    d.mkdir()
    args = {"elf": ROOT / OUT / "elf", **inputs}
    if "exceptions" in args:
        (d / "exceptions.toml").write_text(args["exceptions"])
        args["exceptions"] = d / "exceptions.toml"
    if args["elf"] is None:
        del args["elf"]
    main = f"import pickle, sys\nsys.path.insert(0, {str(check.SRC)!r})\nimport check\nreal = check.known, check.simulate\n{patch}\nsys.exit(check.main())"
    subprocess.run([sys.executable, str(ROOT / "flow/status.py"), "run", "instret", "--", sys.executable, "-c", main,
                    *(str(x) for k, v in args.items() for x in (f"--{k}", v))], capture_output=True, env={**os.environ, "STATUS_DIR": f"{OUT}/{n}"})
    return {i["id"]: (i["status"], i["reason"] or "") for i in json.loads((d / "instret.json").read_text())["items"]}


def program(name, file, old, new):
    """The source of the program with one change."""
    d = ROOT / OUT / f"src-{name}"
    shutil.copytree(check.SRC, d, ignore=shutil.ignore_patterns("*.py", "*.toml", "__pycache__"))
    text = (d / file).read_text()
    assert text.count(old) == 1, (name, old)
    (d / file).write_text(text.replace(old, new))
    return d


def variant(*change):
    """Both ELF files of a changed program."""
    d = program(*change)
    for size in check.SIZES:
        check.build(d / f"{size}.elf", size, src=d)
    return d


def swap(tool, size, other):
    """This simulator gets the ELF of the changed program, the other one does not."""
    return dict(tools=neg_spec.broken(tool, f"""n=$#
while [ $n -gt 0 ]; do a=$1; shift; case "$a" in */{size}.elf) a={other}/{size}.elf;; esac; set -- "$@" "$a"; n=$((n-1)); done
exec $REAL "$@" """))


def cases():
    """name, text in the reason of the first red item, red items, inputs"""
    mem = "SEG mem                              // 13\n  li    t0, N\n  la    a0, page\n  BEGIN\n"
    one_more = variant("mem", "segs.S", mem, mem + "  nop\n")
    compiled = variant("compiled", "segs.S", "  call  workload\n", "  nop\n  call  workload\n")
    outside = variant("outside", "main.c", "    setup();\n    for", '    setup();\n    asm volatile("nop");\n    for')
    calls = variant("calls", "segs.S", "  jal   ra, leaf1\n", "  jal   ra, leaf2\n")  # the addresses stay the same
    order = variant("order", "segs.S", "  andi  a2, t0, 1\n  beqz  a2, 2f\n", "  andi  a2, t0, 1\n  bnez  a2, 2f\n")
    cause = variant("cause", "segs.S", "  TRAPS trap_ecall, ecall\n", "  TRAPS trap_ecall, .word 0xffffffff\n")
    behind = variant("behind", "segs.S", "1:ecall\n  ebreak\n  .word 0xffffffff\n", "1:ecall\n  .word 0xffffffff\n  .word 0xffffffff\n")
    for tool, t in NAME.items():
        both = ["harts", "plugin"] * (t == "qemu")  # they run QEMU, too
        yield f"{t}: another trap than meant", f"{t}: trap_ecall has traps {{2: 200}}, not {{11: 200}}", at("trace"), swap(tool, "short", cause)
        yield f"{t}: another trap than meant, behind the total", f"{t}: behind the total there are traps", at("trace") + ["exceptions"] * (t == "qemu"), swap(tool, "short", behind)
        yield f"{t}: one instruction more in a segment", "mem: 2601 instructions, 0 events, known answer 2600", at(t, "same"), swap(tool, "full", one_more)
        yield f"{t}: one more in the segment without a known answer", "compiled: ", at("same"), swap(tool, "full", compiled)
        yield f"{t}: one more outside the segments", "outside the segments: ", at("total"), swap(tool, "full", outside)
        yield f"{t}: one more per round in the run with a log", f"{t}: calls 2200 in the log", at("trace"), swap(tool, "short", calls)
        yield f"{t}: the same number in another order", "the logs differ in piece 3 ", at("trace"), swap(tool, "short", order)
        yield f"{t}: segment missing in the output", "not the segments of known(): fp", at(t, "trace"), \
            dict(tools=neg_spec.broken(tool, '$REAL "$@" | sed "/^SEG fp /d"'))
        yield f"{t}: a trap that was not counted", "trap_load: 1400 instructions, 199 events", at(t, "same", "trace"), \
            dict(tools=neg_spec.broken(tool, '$REAL "$@" | sed "/^SEG trap_load /s/c8/c7/"'))
        yield f"{t}: stops before the end", "exit code 0", at(t, "trace"), dict(tools=neg_spec.broken(tool, '$REAL "$@" | grep -v DONE'))
        yield f"{t}: exit code", "exit code 3", at(t, "trace") + both, dict(tools=neg_spec.broken(tool, '$REAL "$@"; exit 3'))
        yield f"{t}: a warning", "exit code 0", at(t, "trace") + both, dict(tools=neg_spec.broken(tool, 'echo "option ignored" >&2; exec $REAL "$@"'))
        yield f"{t}: hangs", "no end after 5 s", at(t, "trace") + both, dict(tools=neg_spec.broken(tool, "exec sleep 60"), patch="check.TIMEOUT = 5")
        yield f"{t}: not installed", "not installed", ["tools"], dict(tools=neg_spec.broken(tool, None))
    yield "gcc: not installed", "not installed", ["tools"], dict(tools=neg_spec.broken(GCC, None))
    yield "qemu: one instruction less in the log", "qemu: whole run ", at("trace"), dict(tools=neg_spec.broken(
        QEMU, 'for l; do :; done; $REAL "$@"; rc=$?; case "$*" in *exec,int*) sed -i.old "2000d" "$l";; esac; exit $rc'))
    yield "qemu: without -icount", "straight: ", at("qemu", "same", "total") + ["exceptions"], dict(tools=neg_spec.broken(
        QEMU, 'case "$1 $*" in "-icount "*/full.elf*) shift 2;; esac; exec $REAL "$@"'))
    zkr = 'case "$*" in *zicfilp*) exec $REAL "$@";; *zkr*) %s;; *) exec $REAL "$@";; esac'  # level server only
    yield "spike: wrong at level server only", "mem: 2601 instructions", at("spike", "same", "total", "trace", levels=["server"]), dict(tools=neg_spec.broken(
        SPIKE, zkr % '$REAL "$@" | sed "s/^SEG mem 0000000000000a28/SEG mem 0000000000000a29/"'))

    every = at("qemu", "spike", "trace")
    yield "program: one instruction more on both", "mem: 2601 instructions", every, dict(elf=one_more)
    yield "program: another trap than meant", "trap_ecall has traps {2: 200}, not {11: 200}", at("trace"), dict(elf=cause)
    less = variant("less", "segs.S", "SEG fp ", "seg_fp: ")
    yield "a segment less in the program and in known()", "53 segments at 3 levels, not 54 at 3", ["segments"], \
        dict(elf=less, patch="check.known = lambda c: {s: v for s, v in real[0](c).items() if s != 'fp'}")
    yield "program: a segment less", "not the segments of known(): fp", every, dict(elf=less)
    yield "program: a segment more", "not the segments of known(): more", every, dict(elf=variant("more", "segs.S", "SEG mem  ", "SEG more\n  BEGIN\n  END\nSEG mem  "))
    yield "program: an unexpected trap", "ERROR unexpected trap", every, dict(elf=variant("trap", "segs.S", mem, mem + "  .word 0xffffffff\n"))
    yield "program: never ends", "no end after 5 s, last line: no output", every, dict(elf=variant("loop", "segs.S", mem, mem + "  j .\n"), patch="check.TIMEOUT = 5")
    error = program("error", "main.c", "ulong satp_sv39;", "ulong satp_sv39 = ;")
    yield "program: does not compile", "error: expected expression", ["build"], \
        dict(elf=None, patch=f"b = check.build; check.build = lambda *a: b(*a, src=check.pathlib.Path({str(error)!r}))")
    yield "known answer: one too low", "mem: 2600 instructions, 0 events, known answer 2599", every, \
        dict(patch="check.known = lambda c: real[0](c) | {'mem': (13 * c['N'] - 1, 0)}")
    yield "known answer: one event too many", "trap_load: 1400 instructions, 200 events, known answer 1400 and 201", every, \
        dict(patch="check.known = lambda c: real[0](c) | {'trap_load': (7 * c['N'], c['N'] + 1)}")

    def multi(name, *change):
        """harts() with a changed harts.S or harts.c"""
        return dict(patch=f"h = check.harts; check.harts = lambda tools: h(tools, check.pathlib.Path({str(program(name, *change))!r}))")
    many = 'case "$*" in *"-smp 8"*) %s;; *) exec $REAL "$@";; esac'
    round_ = "1:wfi\n  addi  t0, t0, -1 "
    yield "harts: one instruction more per round", "hart 7: [4002, 4002, ", ["harts"], multi("h1", "harts.S", round_, "1:nop\n" + round_[2:])
    yield "harts: one round more", "hart 7: [3005, 3005, ", ["harts", "plugin"], multi("h2", "harts.S", "  mul   s2, s2, t0 ", "  mul   s2, s2, t0\n  addi  s2, s2, 1 ")
    yield "harts: all have the number of hart 0", "hart 1: [24002, 24002, ", ["harts", "plugin"], multi("h3", "harts.S", "  sub   s2, s2, s0\n", "")
    yield "harts: only the filtered counter is wrong", "hart 0: [24002, 24003, ", ["harts"], \
        multi("h4", "harts.S", "  la    t0, done\n", "  addi  a1, a1, 1\n  sd    a1, 8(s1)\n  la    t0, done\n")
    yield "harts: one after another", "hart 7: no other hart ran during a loop", ["harts"], multi("h5", "harts.S", round_, "1:nop" + round_[5:])
    yield "harts: a hart less in the output", "7 harts, not 8", ["harts"], dict(tools=neg_spec.broken(QEMU, many % '$REAL "$@" | sed 29,32d'))
    yield "harts: hang", "no end after 9 s", ["harts", "plugin"], dict(tools=neg_spec.broken(QEMU, many % "exec sleep 60"), patch="check.TIMEOUT = 9")
    yield "harts: a warning", "option ignored", ["harts", "plugin"], dict(tools=neg_spec.broken(QEMU, many % 'echo "option ignored" >&2; exec $REAL "$@"'))
    yield "plugin: every callback says hart 0", "hart 0: [16000, 72000], known answer [16000, 16000]", ["plugin"], multi("p1", "harts.c", "u64_add(called, hart, 1)", "u64_add(called, 0, 1)")
    yield "plugin: counts two for one", "hart 0: [32000, 16000], known answer [16000, 16000]", ["plugin"], multi("p2", "harts.c", "INLINE_ADD_U64, inlined, 1)", "INLINE_ADD_U64, inlined, 2)")
    yield "plugin: does not compile", "error: ", ["plugin"], multi("p3", "harts.c", "static FILE *out;", "static FILE *out")
    yield "plugin: refuses to start", "exit code 1", ["plugin"], multi("p4", "harts.c", "    if (argc != 1 ", "    if (argc == 1 ")

    # from here on the simulators do not run again. r: what they gave, (tool, level, size) -> what run() or traced() gives
    same_run = f"r = pickle.load(open({str(ROOT / OUT / 'results')!r}, 'rb'))\ncheck.simulate = lambda *a: r"

    def changed(size, body, tools=("qemu", "spike")):
        """body: Python for these runs. got: segment -> (count, events); of the short run also pcs and traps from the log"""
        return dict(patch=f"""{same_run}
def add(got, segment, n, events=0):
    for s, e in ((segment, events), ("TOTAL", 0)):
        got[s] = got[s][0] + n, got[s][1] + e
for (t, lv, size), got in r.items():
    if size == {size!r} and t in {tools!r}:
        if size == "short":
            got, (pcs, _, traps, _) = got
        {body}
""")
    yield "a level less", "54 segments at 1 levels, not 54 at 3", ["segments", "harts", "plugin"], \
        dict(patch=same_run + "\nr = {k: v for k, v in r.items() if k[1] == 'rva23'}\ncheck.isa.LEVELS = ('rva23',)")
    yield "both: 20 million less in the whole run", "outside the segments: ", at("total"), changed("full", "got['TOTAL'] = got['TOTAL'][0] - 20_000_000, 0")
    yield "both: the log ends behind the total", "reads of minstret, not ", at("trace"), changed("short", "del pcs[got['TOTAL'][0] + 5:]")
    yield "qemu: events in a segment with an exception", "mcycle_trap has 5 events, not 600", ["exceptions"], \
        changed("full", "got['mcycle_trap'] = got['mcycle_trap'][0], 5", tools=("qemu",))
    yield "spike: more failed SC than the exception explains", "lrsc_retry has 1011 events, not at most ", ["exceptions"], \
        changed("full", "add(got, 'lrsc_retry', 5000, 1000)", tools=("spike",))
    for s in ("shadow_stack", "landing_pad"):
        yield f"qemu: without 0041, {s}", f"{s}: ", at("qemu", "same", levels=["candidate"]), \
            changed("full", f"add(got, {s!r}, 2400 * (lv == 'candidate'))", tools=("qemu",))
    yield "spike: repaired, trap_lr_misaligned", "cause of trap_lr_misaligned is {4: 200}, not {5: N} = {5: 200}", ["exceptions"], \
        changed("short", "for i in [i for i, x in enumerate(traps) if x[1] == 5][200:400]: traps[i] = traps[i][0], 4", tools=("spike",))  # behind those of trap_load

    def listed(text):
        return dict(exceptions=text, patch=same_run)
    red = {("qemu", "minstret"): at("qemu", "same"), ("spike", "minstret"): at("spike", "same", "trace"), ("qemu", "log"): at("trace"), ("spike", "log"): at("trace"), ("spike", "cause"): at("trace")}
    for b in re.findall(r"\n\[\[exception\]\]\n(?:\w.*\n?)+", EXC):
        tool, counter, first, extra = (re.search(p, b)[1] for p in ('tool = "(.*)"', 'counter = "(.*)"', r'segment = \["(\w+)"', 'extra = "(.*)"'))
        who = f"exception {tool} {counter} {first}"
        yield f"{who}: removed", f"{first}", red.get((tool, counter)), listed(EXC.replace(b, "\n"))
        plus1 = extra.replace("}", " + 1}") if counter == "cause" else extra + " + 1"
        yield f"{who}: one more", f"of {first} is ", ["exceptions"], listed(EXC.replace(b, b.replace(f'extra = "{extra}"', f'extra = "{plus1}"')))
        for k in ("why", "src"):
            yield f"{who}: no {k}", "needs tool, counter", ["exceptions"], listed(EXC.replace(b, re.sub(f'{k} = ".*"', f'{k} = ""', b)))

    def more(tool="qemu", counter="minstret", segment="mem", extra="N", key="why"):
        return listed(EXC + f'\n[[exception]]\ntool = "{tool}"\ncounter = "{counter}"\nsegment = ["{segment}"]\nextra = "{extra}"\n{key} = "x"\nsrc = "x"\n')
    yield "exception that is not true", "minstret of mem is 0 too high, not N = 200", ["exceptions"], more()
    yield "exception that is not true, for the log", "log of mem is 0 too high, not N = 200", ["exceptions"], more(counter="log")
    yield "exception for no difference", "qemu minstret mem makes no difference", ["exceptions"], more(extra="0")
    yield "exception for an unknown segment", "wrong tool, counter or segment", ["exceptions"], more(segment="foo")
    yield "exception for the segment without a known answer", "wrong tool, counter or segment", ["exceptions"], more(segment="compiled")
    yield "exception for the log of a segment behind the total", "wrong tool, counter or segment", ["exceptions"], more(counter="log", segment="mcycle_load")
    yield "exception with an unknown counter", "wrong tool, counter or segment", ["exceptions"], more(counter="mcycle")
    limit = 'events = "count // 5000 + 1"\n'
    yield "exception that uses events without a limit", "needs events, the most", ["exceptions"], listed(EXC.replace(limit, ""))
    yield "exception with a limit that is too low", "events, not at most 1", ["exceptions"], listed(EXC.replace(limit, limit.replace("5000", "5000000")))
    yield "exception for an unknown tool", "wrong tool, counter or segment", ["exceptions"], more(tool="sail")
    yield "exception with an unknown key", "and nothing else", ["exceptions"], more(key="reason")
    yield "exception listed twice", "is listed twice", ["exceptions"], more(segment="mcycle_trap")
    yield "exception list with a misspelt table", "unknown table exeption", ["exceptions"], listed(EXC + "\n[[exeption]]\ntool = \"qemu\"\n")
    yield "qemu: repaired, so that an exception is not true any more", "minstret of mcycle_trap is 0 too high", ["exceptions"], \
        changed("full", "got['mcycle_trap'] = got['mcycle_trap'][0] - 400, 0", tools=("qemu",))
    yield "qemu: without 0040", "minstret_write: 800 instructions, 0 events, known answer 600", at("qemu", "same"), \
        dict(tools=neg_spec.broken(QEMU, '$REAL "$@" | sed "s/^SEG minstret_write 0000000000000258/SEG minstret_write 0000000000000320/"'))
    yield "qemu: 0040 at the write, not at the read", "minstret_stop: 600 instructions, 0 events, known answer 800", at("qemu", "same"), \
        dict(tools=neg_spec.broken(QEMU, '$REAL "$@" | sed "s/^SEG minstret_stop 0000000000000320/SEG minstret_stop 0000000000000258/"'))


def main():
    shutil.rmtree(ROOT / OUT, ignore_errors=True)
    (ROOT / OUT / "elf").mkdir(parents=True)
    for size in check.SIZES:
        check.build(ROOT / OUT / f"elf/{size}.elf", size)
    base = run("base", f"def save(*a):\n    r = real[1](*a)\n    pickle.dump(r, open({str(ROOT / OUT / 'results')!r}, 'wb'))\n    return r\ncheck.simulate = save")
    if {v for v, _ in base.values()} != {"PASS"} or set(base) != ITEMS:
        print(f"baseline is not usable: { {k: v for k, v in base.items() if v[0] != 'PASS'} }, items {sorted(ITEMS ^ set(base))}")
        return 1
    failed = n = 0
    for n, (name, text, want, inputs) in enumerate(cases(), 1):
        got = run(n, **inputs)
        red = [k for k, v in got.items() if v[0] != "PASS"]  # when a run breaks, what needs its result is not in the file
        ok = set(red) == set(want) and got[want[0]][0] == ("NOT_RUN" if want == ["tools"] else "FAIL") and text in got[want[0]][1]
        failed += not ok
        print(f"  {'PASS' if ok else 'FAIL'}  {name:<66} {', '.join(sorted(red))}", flush=True)
        if not ok:
            print(f"        wanted {sorted(want)} {text!r}, got {[(k, got[k]) for k in red][:3]}")
    print(f"neg-instret: {n - failed}/{n} PASS")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
