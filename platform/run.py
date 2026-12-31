#!/usr/bin/env python3
"""Run a bare-metal program on the qbox platform (machine.lua). What it writes to the UART goes to stdout, and so does every message
of qbox that is not in NOISE; --raw shows those too.

Usage: run.py [--level rva23|server|candidate] [--spec FILE] [--harts N] [--icount] [--more OPTIONS]
              [--npu DIM,...] [--data FILE@ADDRESS] [--machine FILE] [--modules DIR] [--qemu ARGUMENT]... ELF
"""
import argparse
import os
import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "spec")]
import isa  # noqa: E402

QBOX = ROOT / ".tools/qbox/build/platforms-vp"
# QEMU 11.0.50 does not know these names. Zicclsm: it always does misaligned accesses. Sdext: it does not have it.
UNKNOWN = ("zicclsm", "sdext")
# the banner of SystemC and the messages of qbox; anything else that is not from the program is shown and fails the checks
NOISE = re.compile(r"\s*$|\s+(SystemC \d|Copy.*by all Contributors|ALL RIGHTS RESERVED)|\[I\] \[|Simulation (Time|Duration): |\s+\[(FILE|PROCESS):")
END = re.compile(r"\[E\] \[.*\]Exiter +: Abnormal value: (\d+)$")  # the program wrote to 0x100000; 0x5555 is success, as on QEMU


def options(spec, level):
    """What follows rv64i in -cpu, without the names that this QEMU does not know."""
    kind, *names = spec.qemu(level).split(",")
    assert kind == "rv64i"
    return ",".join(n for n in names if n.split("=")[0] not in UNKNOWN)


def start(env, machine=ROOT / "platform/machine.lua", modules=ROOT / "build/platform", **kw):
    """Popen of qbox. It is killed when this program ends in any way: the checks kill this one when it takes too long."""
    p = subprocess.Popen([QBOX, "-l", machine], env={**os.environ, "RV_MODULES": str(modules), **env}, stdout=subprocess.PIPE, **kw)
    subprocess.Popen(["sh", "-c", f"while kill -0 {os.getpid()} && kill -0 {p.pid}; do sleep 1; done; kill -9 {p.pid}"],
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    return p


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--level", choices=isa.LEVELS, default="rva23")
    ap.add_argument("--spec", type=pathlib.Path, default=ROOT / "spec/isa.toml")
    ap.add_argument("--harts", type=int, default=1)
    ap.add_argument("--icount", action="store_true")
    ap.add_argument("--more", default="", help="more CPU options, for example debug=false")
    ap.add_argument("--npu", default="", help="DIM of every NPU array, for example 16,16")
    ap.add_argument("--data", default="", help="another file for the memory, as FILE@ADDRESS")
    ap.add_argument("--machine", type=pathlib.Path, default=ROOT / "platform/machine.lua")
    ap.add_argument("--modules", type=pathlib.Path, default=ROOT / "build/platform")
    ap.add_argument("--qemu", action="append", default=[], help="one more argument for the QEMU inside, as in linux.py: a plugin gets the time to write its results")
    ap.add_argument("--raw", action="store_true", help="show the output of qbox as it is")
    ap.add_argument("elf", type=pathlib.Path)
    a = ap.parse_args()
    env = {"RV_LOAD": ",".join(filter(None, [str(a.elf.resolve()), a.data])), "RV_NPU": a.npu, "RV_HARTS": str(a.harts), "RV_ICOUNT": "1" * a.icount, "RV_QEMU": " ".join(a.qemu),
           "RV_OPTIONS": ",".join(filter(None, [options(isa.Spec(a.spec), a.level), a.more]))}
    p = start(env, a.machine, a.modules, stdin=subprocess.DEVNULL, stderr=None if a.raw else subprocess.STDOUT, text=True, errors="replace")
    code = None
    for line in p.stdout:
        if a.raw or not NOISE.match(line) and not END.match(line):
            print(line, end="", flush=True)
        if m := END.match(line):
            # Do not wait for qbox to take itself down: the hart may still be on its way back from this write, and about one run
            # in 500 crashed there (v7.4.6). Whatever goes wrong before this line still counts.
            code = 0 if int(m[1]) == 0x5555 else 1
            if not a.qemu:
                p.kill()
                p.wait()
                return code
    p.wait()
    return code if code is not None else p.returncode or 3  # it ended, but not because the program said so


if __name__ == "__main__":
    sys.exit(main())
