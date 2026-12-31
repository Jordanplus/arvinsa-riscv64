#!/usr/bin/env python3
"""Negative tests of platform-isa: break the hart, the spec, the exceptions or the program in one place; the named items must FAIL
and, where nothing else is touched, the others must stay PASS."""
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "vp/isa_probe"), str(ROOT / "spec"), str(ROOT / "flow")]
import check  # noqa: E402

OUT = "build/neg/platform-isa"
LEVELS = {"rva23", "server", "candidate"}


def run(n, args):
    env = {**os.environ, "STATUS_DIR": f"{OUT}/{n}"}
    subprocess.run([sys.executable, ROOT / "flow/status.py", "run", "platform-isa", "--", sys.executable, ROOT / "platform/check_isa.py", *args],
                   capture_output=True, env=env, cwd=ROOT)
    return {i["id"]: (i["status"], i.get("reason") or "") for i in json.loads((ROOT / OUT / str(n) / "platform-isa.json").read_text())["items"]}


def main():
    shutil.rmtree(ROOT / OUT, ignore_errors=True)
    d = ROOT / OUT / "files"
    d.mkdir(parents=True)
    exc, spec = (ROOT / "platform/exceptions.toml").read_text(), (ROOT / "spec/isa.toml").read_text()

    def changed(name, text, old, new):
        assert len(re.findall(old, text)) == 1, (name, old)
        (d / name).write_text(re.sub(old, new, text))
        return d / name

    (d / "silent.S").write_text(".globl _start\n_start: li t0, 0x5555\n lui t1, 0x100\n sw t0, 0(t1)\n1: j 1b\n")
    gcc = ROOT / ".tools/riscv64-elf-gcc/bin/riscv64-elf-gcc"
    subprocess.run([gcc, "-march=rv64i", "-mabi=lp64", "-nostdlib", "-Wl,-n,-Ttext=0x80000000", d / "silent.S", "-o", d / "silent"], check=True)
    # the page that the MMU refuses, in the probe that is an exception because of its last lines: as if the hart gave another cause
    shutil.copytree(check.SRC, d / "probe")
    changed("probe/hyper.c", (check.SRC / "hyper.c").read_text(), r"cbo\[i\], TEST_VA\) == STORE_PAGE", "cbo[i], TEST_VA) == LOAD_PAGE")
    check.build(d / "early", src=d / "probe")
    off = LEVELS | {"rva23-required"}
    cases = [  # name, arguments, items that must FAIL, words that a reason must have
        ("hart without Zba", ["--more", "zba=false,b=false"], off, "Zba fails"),
        ("hart without Svinval", ["--more", "svinval=false"], off, "Svinval fails"),
        ("hart without H", ["--more", "h=false"], off, ""),
        ("hart with an extension that is in no level", ["--more", "zbc=true"], None, ""),
        ("hart with Zabha in every level", ["--more", "zabha=true"], {"rva23", "server"}, "Zabha works, but"),
        ("option that QEMU does not know", ["--more", "nosuch=true"], LEVELS, "exit code"),
        ("Zicbom no longer an exception", ["--exceptions", changed("e1", exc, r'"Zicbom:no_memory", ', "")], off, "Zicbom:no_memory"),
        ("exception for something that works", ["--exceptions", changed("e2", exc, r'\["Sdtrig"\]', '["Sdtrig", "Zba"]')], {"exceptions"}, "lacks Zba"),
        ("Zicbom an exception, but not from the requirement", ["--exceptions", changed("e3", exc, r"required = true.*", "")], {"rva23-required"}, "Zicbom"),
        ("requirement waived for an optional probe", ["--exceptions", changed("e4", exc, r'probe = \["Sdtrig"\]', 'required = true\nprobe = ["Sdtrig"]')], {"rva23-required"}, "Sdtrig may fail as a requirement, but is none"),
        ("Sdtrig:action1 not marked repaired", ["--exceptions", changed("e5", exc, r'"repaired"\nprobe = \["Sdtrig:action1"\]', '"repaired"\nprobe = []')], {"exceptions"}, "Sdtrig:action1"),
        ("an exception fails earlier than it may", ["--elf", d / "early"], {"rva23-required"}, "Zicbom:refused fails at step 00000000000002b7"),
        ("exception of a requirement without its step", ["--exceptions", changed("e7", exc, r"step = .*\n", "")], {"rva23-required"}, "for step None"),
        ("exception without a reason", ["--exceptions", changed("e6", exc, r'src = "platform/machine.lua"', "")], {"exceptions"}, "no src"),
        ("spec without Zba", ["--spec", changed("s1", spec, r"(?m)^Zba = .*\n", "")], None, "Zba"),
        ("program that prints nothing", ["--elf", d / "silent"], LEVELS, "[]"),
    ]
    with ThreadPoolExecutor(3) as pool:
        base, *results = pool.map(lambda c: run(*c), enumerate([[]] + [c[1] for c in cases]))
    if {s for s, _ in base.values()} != {"PASS"}:
        print(f"baseline is not PASS: {base}")
        return 1
    failed = 0
    for (name, _, want, words), got in zip(cases, results):
        red = {i for i, (s, _) in got.items() if s == "FAIL"}
        if name == "hart with an extension that is in no level":
            ok = not red  # nothing probes Zbc: this check cannot see it. Written down so that nobody thinks it can.
            name += " (not seen, known gap)"
        else:
            ok = (red >= {"rva23-required"} if want is None else red == want or want == off and red >= off) and any(words in r for _, r in got.values())
        failed += not ok
        print(f"  {'PASS' if ok else 'FAIL'}  {name}" + ("" if ok else f": {sorted(red)} {[r[:150] for s, r in got.values() if s == 'FAIL']}"))
    print(f"neg-platform-isa: {len(cases) - failed}/{len(cases)} PASS")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
