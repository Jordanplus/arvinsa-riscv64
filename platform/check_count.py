#!/usr/bin/env python3
"""platform-count: does the plugin of vp/count count right on the QEMU inside qbox?

The guest, the known answers and the rules are those of `make count` (vp/count/check.py); only the machine is another one:
8 harts of level server on platform/machine.lua, one thread, icount, a PLIC and no IMSIC. Not level rva23: the virtual machine of
the guest reads stopi, which comes with Ssaia, and hangs without it, on the other QEMU too.

Usage: check_count.py [--src DIR] [--machine FILE] [--more OPTIONS] [--without N]
"""
import argparse
import pathlib
import shutil
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "vp/count"), str(ROOT / "flow")]
import check  # noqa: E402
import status  # noqa: E402

INCLUDE = ROOT / ".tools/qbox/build/_deps/libqemu-build/qemu-prefix/include"  # qemu-plugin.h of that QEMU
# Changes in a copy of count.c. The file itself has to stay: the runs of P1 name its hash, and replay-check and h4 refuse them otherwise.
PORT = [("static Hart harts[64];", "static Hart harts[256];"),  # as many as the machine could have
        ("for (int k = 0; k < 32; k++) {\n        g_assert(h->x[k]);", "for (int k = 1; k < 32; k++) {\n        g_assert(h->x[k]);"),  # x0 has the handle 0 here; nothing reads it
        ("GROUPS = 3,", "GROUPS = 12,")]  # of functions, for platform-traffic


def ported(src, out, without=None):
    """A copy of vp/count for the QEMU inside qbox"""
    shutil.copytree(src, out)
    text = (out / "count.c").read_text()
    for i, (old, new) in enumerate(PORT):
        assert text.count(old) == 1, old
        text = text.replace(old, new) if i != without else text
    (out / "count.c").write_text(text)
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--src", type=pathlib.Path, default=check.SRC)
    ap.add_argument("--more", default="", help="more CPU options, for the negative tests")
    ap.add_argument("--without", type=int, help="leave out this change of PORT, for the negative tests")
    ap.add_argument("--machine", type=pathlib.Path, default=ROOT / "platform/machine.lua")
    a = ap.parse_args()
    absent = [p for p in (".tools/qbox/COMMIT", ".tools/image/RELEASE", "build/platform/rv_hart.dylib") if not (ROOT / p).exists()]
    if absent:
        return status.write("platform-count", [status.item("tools", "NOT_RUN", reason=f"missing: {', '.join(absent)}")])

    def command(args, tools, image):
        o = dict(zip(args[::2], args[1::2], strict=True))
        assert list(o) == ["-m", "-seed", "-icount", "-rtc", "-plugin", "-initrd", "-append"], args  # none is left out here
        assert o["-icount"] == "shift=0,sleep=off" and o["-m"] == "1G"  # what machine.lua does with --icount
        return [sys.executable, ROOT / "platform/linux.py", "--level", "server", "--harts", str(check.HARTS), "--icount", "--machine", a.machine, "--image", image,
                "--more", ",".join(filter(None, ["sdtrig=false,debug=false,num-triggers=0", a.more])), *(f"--qemu={x}" for k in ("-seed", "-rtc", "-plugin") for x in (k, o[k])),
                "--initrd", o["-initrd"], "--append", o["-append"]]
    with tempfile.TemporaryDirectory(dir=ROOT / "build") as d:  # below .tools, which functions.py looks for
        src = ported(a.src, pathlib.Path(d) / "src", a.without)
        return check.run_all("platform-count", src, check.boot.TOOLS, check.boot.IMAGE, command, INCLUDE)


if __name__ == "__main__":
    sys.exit(main())
