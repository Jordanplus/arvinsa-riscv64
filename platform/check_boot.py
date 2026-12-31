#!/usr/bin/env python3
"""platform-boot: Linux on the qbox platform with 8 harts, by the rules of boot-check (vp/boot/boot.py).

For every level: the kernel with only init.c, whose /proc/cpuinfo has to show the extensions of the level on every hart, and
Ubuntu 26.04 up to a shell that answers. Disk and network card are virtio-mmio.

Usage: check_boot.py [--harts N] [--more OPTIONS] [--only ITEM...]
"""
import argparse
import functools
import pathlib
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "vp/boot"), str(ROOT / "spec"), str(ROOT / "flow"), str(ROOT / "platform")]
import boot  # noqa: E402
import isa  # noqa: E402
import status  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--harts", type=int, default=boot.HARTS)
    ap.add_argument("--more", default="", help="more CPU options, for the negative tests")
    ap.add_argument("--machine", default="", help="another machine.lua, for the negative tests")
    ap.add_argument("--timeout", type=int, default=60, help="seconds for the small Linux, which needs about 3")
    ap.add_argument("--only", nargs="*")
    a = ap.parse_args()
    absent = [p for p in (".tools/qbox/COMMIT", ".tools/image/RELEASE", "build/platform/rv_hart.dylib") if not (ROOT / p).exists()]
    if absent:
        return status.write("platform-boot", [status.item("tools", "NOT_RUN", reason=f"missing: {', '.join(absent)}")])
    linux = [sys.executable, ROOT / "platform/linux.py", "--harts", str(a.harts), "--more", a.more, *["--machine", a.machine] * bool(a.machine)]

    def qemu(  # the rules of boot-check start this machine instead
            spec, level, args, tools=None, image=boot.IMAGE, harts=None):
        o = dict(zip(args[::2], args[1::2]))
        disk = [] if "-drive" not in o else ["--disk", image / "disk.img"]
        return [*linux, "--level", level, "--ram", str({"1G": 1024, "2G": 2048}[o["-m"]]), "--initrd", o["-initrd"], "--append", o["-append"], *disk]
    boot.qemu, boot.small = qemu, functools.partial(boot.small, timeout=a.timeout)
    spec = isa.Spec()
    items = [(f"{kind}-{lv}", f, lv) for kind, f in (("isa", boot.check_isa), ("ubuntu", boot.check_ubuntu)) for lv in isa.LEVELS]
    items = [i for i in items if not a.only or i[0] in a.only]
    with tempfile.TemporaryDirectory() as d:
        ramdisk = boot.initrd(pathlib.Path(d))

        def one(i):
            try:
                bad, log = i[1](spec, i[2], ramdisk, boot.TOOLS, boot.IMAGE)
            except boot.Broken as e:
                bad, log = [e.args[0]], e.args[1] if len(e.args) > 1 else ""
            return status.item(i[0], "FAIL" if bad else "PASS", reason="; ".join(bad) or None, evidence=log)
        with ThreadPoolExecutor(3) as pool:
            result = list(pool.map(one, items))
    return status.write("platform-boot", result)


if __name__ == "__main__":
    sys.exit(main())
