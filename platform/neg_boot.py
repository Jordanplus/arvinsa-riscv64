#!/usr/bin/env python3
"""Negative tests of platform-boot on the small Linux, level rva23: break the harts or the machine in one place, the item must FAIL.
Only the number of harts has its own reason; the others stop the boot, and all that is seen is that it does not end."""
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = "build/neg/platform-boot"


def run(n, args):
    env = {**os.environ, "STATUS_DIR": f"{OUT}/{n}"}
    subprocess.run([sys.executable, ROOT / "flow/status.py", "run", "platform-boot", "--", sys.executable, ROOT / "platform/check_boot.py",
                    "--only", "isa-rva23", "--timeout", "25", *args], capture_output=True, env=env, cwd=ROOT)
    i, = json.loads((ROOT / OUT / str(n) / "platform-boot.json").read_text())["items"]
    return i["status"], i.get("reason") or ""


def main():
    shutil.rmtree(ROOT / OUT, ignore_errors=True)
    d = ROOT / OUT / "files"
    d.mkdir(parents=True)
    lua = (ROOT / "platform/machine.lua").read_text()

    def changed(name, old, new):
        assert len(re.findall(old, lua)) == 1, (name, old)
        (d / name).write_text(re.sub(old, new, lua))
        return ["--machine", d / name]

    cases = [  # name, arguments, words of the reason
        ("4 harts instead of 8", ["--harts", "4"], "4 harts, not 8"),
        ("harts without V, which the device tree promises", ["--more", "v=false,zve64d=false,zve64f=false,zve64x=false,zve32f=false,zve32x=false,zvfhmin=false,zvbb=false,zvkb=false"], ""),
        ("harts without Zicboz, which the device tree promises", ["--more", "zicboz=false"], ""),
        ("harts without Sstc, the timer that Linux uses", ["--more", "sstc=false"], ""),
        ("UART at another address", changed("uart.lua", r"mem = at\(0x10000000, 0x100\)", "mem = at(0x10000100, 0x100)"), ""),
        ("no software interrupts", changed("swi.lua", r"mem = at\(0x2000000, 0x4000\)", "mem = at(0x2010000, 0x4000)"), ""),
        ("no interrupt controller at its address", changed("plic.lua", r"mem = at\(0xc000000, 0x600000\)", "mem = at(0xd000000, 0x600000)"), ""),
        ("less RAM than the device tree says", changed("ram.lua", r'tonumber\(env\("RV_RAM", "128"\)\)', "512"), ""),
    ]
    with ThreadPoolExecutor(4) as pool:
        base, *results = pool.map(lambda c: run(*c), enumerate([[]] + [c[1] for c in cases]))
    if base[0] != "PASS":
        print(f"baseline is not PASS: {base}")
        return 1
    failed = 0
    for (name, _, words), (st, why) in zip(cases, results):
        ok = st == "FAIL" and words in why
        failed += not ok
        print(f"  {'PASS' if ok else 'FAIL'}  {name}: {why[:110]}")
    print(f"neg-platform-boot: {len(cases) - failed}/{len(cases)} PASS")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
