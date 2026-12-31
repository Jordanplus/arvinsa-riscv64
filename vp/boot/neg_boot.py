#!/usr/bin/env python3
"""Negative tests of boot-check. The baseline has to pass first. Then
- take one extension at a time out of the hart: the comparison with the full level must say that it is missing;
- let boot-check run on a machine or on an output that is wrong in one place: exactly the items concerned must turn FAIL.
"""
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import boot
from boot import ROOT, isa

sys.path.insert(1, str(ROOT / "vp/isa_probe"))
import remove  # noqa: E402

OUT = ROOT / "build/neg/boot"
# Without these nothing gets as far as to report an ISA, so the comparison is not shown to notice them. How far it gets instead:
SILENT = "the firmware prints nothing", lambda t: not t
BANNER = "the firmware starts, the kernel prints nothing", lambda t: "OpenSBI v" in t and "Linux version" not in t and "sbi_trap_error" not in t
TRAP = "the firmware stops with a trap", lambda t: "sbi_trap_error" in t
PANIC = "the kernel panics", lambda t: "Kernel panic" in t
NO_START = {**dict.fromkeys(["M", "S", "U", "Zmmul", "Zicsr", "Zifencei", "Zaamo", "Zca"], SILENT),
            "A": BANNER, "Sv39": BANNER, "Zalrsc": TRAP, "Zcd": PANIC}
WAIT = 20  # s; a good boot takes about 3
NO_SATP = "qemu-system-riscv64: warning: No satp mode set. Defaulting to 'bare'"  # QEMU's only message in all these cases
# The report stays the same without these: QEMU still says C when it has Zca (and Zcd, if there is D), always says Ziccrse, its
# IMSIC switches Smaia on again, and Ssccfg Smcsrind (target/riscv/cpu.c, SSCFG_IMPLIED).
STAY = {"C", "Ziccrse", "Smaia", "Smcsrind"}


def run(name, tools=boot.TOOLS, image=boot.IMAGE, only=("isa-server", "ubuntu-server")):
    """{item: status} of boot-check, and its evidence directory"""
    d = OUT / name
    r = subprocess.run([sys.executable, ROOT / "flow/status.py", "run", "boot-check", "--", sys.executable, ROOT / "vp/boot/boot.py",
                        "--tools", tools, "--image", image, "--only", *only],
                       capture_output=True, text=True, env={**os.environ, "STATUS_DIR": str(d.relative_to(ROOT))})
    try:
        return {i["id"]: i["status"] for i in json.loads((d / "boot-check.json").read_text())["items"] if i["id"] in only}, d / "evidence/boot-check"
    except (OSError, ValueError):
        return {"no status file": r.stdout + r.stderr}, None


def fake(name, script):
    """Tools with this shell script in the place of QEMU; the real one is $QEMU."""
    d = OUT / name / "tools"
    q = d / boot.check_spec.QEMU
    q.parent.mkdir(parents=True)
    q.write_text(f"#!/bin/sh\nQEMU={boot.TOOLS / boot.check_spec.QEMU}\n{script}\n")
    q.chmod(0o755)
    gcc = pathlib.Path(boot.check_spec.GCC)
    (d / gcc.parts[0]).symlink_to(boot.TOOLS / gcc.parts[0])
    return d


def removal(name, full, ramdisk):
    """None, or what is wrong"""
    less = remove.without(name)
    try:
        text = boot.small(less, "candidate", ramdisk, harts=1, timeout=WAIT if name in NO_START else 60)
    except boot.Broken as e:
        if name not in NO_START:
            return e.args[0]
        what, true = NO_START[name]
        return None if e.args[0].startswith((f"no end after {WAIT} s; ;", f"no end after {WAIT} s; {NO_SATP};")) and true(e.args[1]) else f"not so that {what}: {e.args[0]}"
    if name in NO_START:
        return "the kernel starts without it"
    (got, mmu), = boot.reported(text)
    bad, _ = boot.compare(full, "candidate", text, boot.IMAGE, harts=1)
    lost = {n.lower() for n in full.level("candidate")} - {n.lower() for n in less.level("candidate")}
    if name == "D":  # the kernel does not use F without D
        lost |= {n.lower() for n in full.level("candidate")} - {n.lower() for n in remove.without("F").level("candidate")}
    if name in STAY:
        return None if not bad else f"it does change the report: {bad}"
    if name == "Sv48":
        return None if bad == ["1 harts have mmu sv39, not sv48"] else str(bad)
    if name == "Svade":  # shows as well why Svadu is in UNPRINTED
        return None if bad == ["1 harts lack svade", "1 harts have svadu, which the level has not", "firmware lacks svade"] else str(bad)
    lack = {x for b in bad if (m := re.match("(?:1 harts lack|firmware lacks) (.*)", b)) for x in m[1].split()}
    return None if name.lower() in lack <= lost and not any("has not" in b or "mmu" in b for b in bad) else f"{bad}"


def main():
    shutil.rmtree(OUT, ignore_errors=True)
    OUT.mkdir(parents=True)
    ramdisk, full = boot.initrd(OUT), isa.Spec()
    base, logs = run("base")
    if set(base.values()) != {"PASS"}:
        print(f"baseline is not usable: {base}")
        return 1
    failed = total = 0

    def report(name, problem):
        nonlocal failed, total
        total, failed = total + 1, failed + bool(problem)
        print(f"  {'FAIL' if problem else 'PASS'}  {name}" + (f": {problem}" if problem else ""), flush=True)

    seen = set.union(*boot.known(boot.IMAGE), {"Sv48"}, NO_START) - {"I"} - full.exc("qemu", "missing")
    names = [n for n in full.level("candidate") if n in seen]
    with ThreadPoolExecutor(6) as pool:
        for n, problem in zip(names, pool.map(lambda n: removal(n, full, ramdisk), names)):
            report(f"hart without {n}", problem)

    good = {k: (logs / f"{k}.log").read_text() for k in base}
    good = {k: v[v.index("\n\n") + 2:] for k, v in good.items()}  # behind the list of what was compared

    def replay(name, change, only, code=0, err="", want="FAIL"):
        """boot-check on the output of the baseline, with one change; without one it has to PASS"""
        text = change(good[only])
        if ((text, code, err) == (good[only], 0, "")) != (want == "PASS"):
            return "the case changes nothing"
        f = OUT / f"{name}.txt"
        f.write_text(text)
        wait = "read x;" if only.startswith("ubuntu") else ""
        got, _ = run(name, tools=fake(name, f"cat '{f}'; {wait} printf '%s' '{err}' >&2; exit {code}"), only=(only,))
        return None if got == {only: want} else str(got)

    u, i = "ubuntu-server", "isa-server"
    first = good[i][good[i].index("isa\t"):].split("\n")[0]
    cases = [
        ("no change, small boot", lambda t: t, i), ("no change, Ubuntu", lambda t: t, u),  # so the others fail because of theirs
        ("one hart reports another isa", lambda t: t.replace("_zba", "", 1), i),
        ("one hart lacks zba in both lines", lambda t: t.replace("_zba", "", 2), i),
        ("one hart has zacas in both lines", lambda t: t.replace("_zba", "_zacas_zba", 2), i),
        ("one hart has another mmu", lambda t: t.replace("sv48", "sv39", 1), i),
        ("a kernel message inside an isa line", lambda t: t.replace("_zba", "\n[   12.3] cpu1: something\n_zba", 1), i),
        ("no isa line on one hart", lambda t: t.replace(first + "\n", "", 1), i),
        ("one hart is missing", lambda t: t[:t.index("processor\t: 7")] + "DONE\n", i),
        ("init did not get to its end", lambda t: t.replace("\nDONE\n", "\n"), i),
        ("no kernel log", lambda t: "\n".join(x for x in t.split("\n") if not re.match(r"(<\d+>)?\[", x)), i),
        *((f"kernel says, {where}: {x}", lambda t, x=x: t.replace("\nDONE\n", f"\n{x}\nDONE\n"), where) for where in (i, u) for x in (
            "[    9.1] I/O error, dev vda, sector 2048 op 0x0:(READ)", "<3>[    9.1] EXT4-fs error (device vda1): ext4_lookup:1817: inode #2",
            "<4>[    9.1] CPU5: failed to come online", "<6>[    9.1] python3[812]: unhandled signal 11 code 0x1 at 0x0")),
        ("firmware reports svadu more", lambda t: t.replace(",svade,", ",svade,svadu,"), i),
        ("firmware reports no sdtrig", lambda t: t.replace(",sdtrig,", ","), i),
        ("firmware reports no extensions", lambda t: t.replace("Boot HART ISA Extensions", "x"), i),
        ("kernel warning, small boot", lambda t: "[    1.0] WARNING: CPU: 0 PID: 1\n" + t, i),
        ("kernel oops, Ubuntu", lambda t: t.replace("\nDONE\n", "\n[   50.0] Oops [#1]\nDONE\n"), u),
        ("kernel warning behind control characters, Ubuntu", lambda t: t.replace("\nDONE\n", "\n\x1b[6n\x1b[!p[   50.0] WARNING: CPU: 0 PID: 1\nDONE\n"), u),
        ("no output", lambda t: "", i),
        *((f"wrong answer to: {c}", lambda t, n=n: t.replace(f"\n<{n}|", f"\n<{n}|x", 1), u) for n, c in enumerate(boot.COMMANDS)),
        ("one answer is missing", lambda t: t.replace("\n<5|", "\n", 1), u),
        ("no shell", lambda t: t.replace("root@ubuntu:~# ", ""), u),
    ]

    def one(k):
        label, change, only = cases[k]
        return replay(f"case{k}", change, only, want="PASS" if k < 2 else "FAIL")
    with ThreadPoolExecutor(6) as pool:
        for (label, *_), problem in zip(cases, pool.map(one, range(len(cases)))):
            report(label, problem)
        more = {"QEMU ends with exit code 1": dict(code=1), "QEMU prints a warning": dict(err="warning: something")}
        for (label, kw), problem in zip(more.items(), pool.map(lambda x: replay(f"more{x[0]}", lambda t: t, i, **x[1]), enumerate(more.values()))):
            report(label, problem)

        def real(job):
            name, kw, want = job
            got, _ = run(name, **kw)
            return None if got == want else str(got)
        part = OUT / "part"
        part.mkdir()
        (part / "Image").symlink_to(boot.IMAGE / "Image")
        jobs = [
            ("seven harts", dict(tools=fake("seven", 'for a; do shift; [ "$a" = 8 ] && a=7; set -- "$@" "$a"; done; exec "$QEMU" "$@"'), only=(i,)), {i: "FAIL"}),
            ("QEMU gets zba=false behind our back", dict(tools=fake("zba", 'for a; do shift; case $a in rv64i,*) a="$a,zba=false,b=false";; esac; set -- "$@" "$a"; done; exec "$QEMU" "$@"'), only=(i,)), {i: "FAIL"}),
            ("disk and initrd are missing", dict(image=part), {i: "PASS", u: "FAIL"}),
            ("QEMU gets svadu=true behind our back, rva23", dict(tools=fake("svadu", 'for a; do shift; case $a in rv64i,*) a="$a,svadu=true";; esac; set -- "$@" "$a"; done; exec "$QEMU" "$@"'), only=("isa-rva23",)), {"isa-rva23": "FAIL"}),
            ("no kernel", dict(image=OUT / "nothing", only=(i,)), {i: "FAIL"}),
            ("no QEMU", dict(tools=fake("none", "exit 127"), only=(i,)), {i: "FAIL"}),
        ]
        for (label, *_), problem in zip(jobs, pool.map(real, jobs)):
            report(label, problem)
    t = time.monotonic()
    try:
        boot.talk(["sleep", "30"], [], 1)
        problem = "a machine that hangs is not stopped"
    except boot.Broken as e:
        problem = None if "no end after 1 s" in e.args[0] and time.monotonic() - t < 5 else e.args[0]
    report("QEMU never ends", problem)
    print(f"neg-boot: {total - failed}/{total} PASS")
    print(f"not taken out: {' '.join(n for n in full.level('candidate') if n not in names)}")
    print(f"taken out, but nothing starts without them: {' '.join(NO_START)}; the report stays the same: {' '.join(sorted(STAY))}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
