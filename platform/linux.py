#!/usr/bin/env python3
"""Boot the pinned Ubuntu kernel on the qbox platform; the console is stdin and stdout, with the few messages of qbox in between.

Usage: linux.py [--level rva23|server|candidate] [--harts N] [--ram MIB] [--disk FILE [--disk FILE]] [--npu DIM,...] [--icount] [--qemu ARGUMENT]... [--more OPTIONS]
                [--machine FILE] [--image DIR] --initrd FILE --append STRING
"""
import argparse
import pathlib
import re
import struct
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "platform"), str(ROOT / "spec")]
import isa  # noqa: E402
import run  # noqa: E402

TOOLS = ROOT / ".tools"
FIRMWARE = TOOLS / "qemu/share/qemu/opensbi-riscv64-generic-fw_dynamic.bin"
ROM, RAM, KERNEL, DTB, INITRD = 0x1000, 0x80000000, 0x80200000, 0x8fe00000, 0x90000000
ABSENT = r"pci@|fw-cfg@|flash@|rtc@|platform-bus@|virtio_mmio@"  # devices of "virt" that the platform does not have
NPU, NPU_STEP, NPU_SIZE, NPU_IRQ = 0x11000000, 0x10000, 0x2000, 16  # array i, as in machine.lua


def tree(spec, level, harts, ram, append, initrd, disks, arrays=0):
    """The device tree of QEMU's "virt" without what is not there. The names of the extensions are those of this level. disks: how many"""
    with tempfile.TemporaryDirectory() as d:
        f = pathlib.Path(d) / "virt.dtb"
        subprocess.run([TOOLS / "qemu/bin/qemu-system-riscv64", "-M", f"virt,dumpdtb={f}", "-smp", str(harts), "-m", f"{ram}M",
                        "-cpu", spec.qemu(level), "-display", "none"], check=True, capture_output=True)
        dts = subprocess.run(["dtc", "-q", "-I", "dtb", "-O", "dts", f], check=True, capture_output=True, text=True).stdout
    keep = ("$.", "virtio_mmio@1000[12]000", "virtio_mmio@1000[123]000")[disks]
    out, skip = [], None
    for line in dts.splitlines():
        indent = line[:len(line) - len(line.lstrip())]
        if skip is None and re.match(rf"\s*({ABSENT}|chosen )", line) and not re.search(keep, line):
            skip = indent
        if skip is None:
            out.append(line)
        elif line == skip + "};":
            skip = None
    end = INITRD + initrd.stat().st_size
    chosen = (f'\tchosen {{\n\t\tstdout-path = "/soc/serial@10000000";\n\t\tbootargs = "{append}";\n'
              f"\t\tlinux,initrd-start = <0 {INITRD:#x}>;\n\t\tlinux,initrd-end = <0 {end:#x}>;\n\t}};\n")
    text = "\n".join(out)
    text = re.sub(r"\n\taliases \{.*?\n\t\};", "", text, flags=re.S)
    plic = re.search(r"\tinterrupt-controller@\w+ \{[^}]*\tphandle = (<\w+>);", text)[1]
    # not coherent: the array does not see the caches of the harts, so Linux has to clean them (D43; how it will be is open, O13)
    npus = "".join(f"\n\t\tnpu@{at:x} {{\n\t\t\tcompatible = \"arvinsa,npu-array\";\n\t\t\treg = <0 {at:#x} 0 {NPU_SIZE:#x}>;\n\t\t\tinterrupts = <{NPU_IRQ + i}>;\n"
                   f"\t\t\tinterrupt-parent = {plic};\n\t\t\tdma-noncoherent;\n\t\t}};\n" for i in range(arrays) for at in [NPU + i * NPU_STEP])
    text, found = re.subn(r"(\n\tsoc \{.*?)(\n\t\};)", lambda m: m[1] + npus + m[2], text, count=1, flags=re.S)
    assert found
    root = text.rindex("};")
    return subprocess.run(["dtc", "-q", "-I", "dts", "-O", "dtb"], input=(text[:root] + chosen + text[root:]).encode(), check=True, capture_output=True).stdout


def rom():
    """What QEMU's virt has at 0x1000: a0 = hart, a1 = device tree, a2 = struct fw_dynamic_info, then the firmware."""
    code = (0x00000297, 0x02828613, 0xf1402573, 0x0202b583, 0x0182b283, 0x00028067)
    info = (0x4942534f, 2, KERNEL, 1, 0, 0)  # magic, version, next address, S-mode, options, boot hart: 0 as in QEMU. With --icount hart 0 then boots, and CPU n of Linux is hart n
    return struct.pack("<6I2Q6Q", *code, RAM, DTB, *info)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--level", choices=isa.LEVELS, default="rva23")
    ap.add_argument("--harts", type=int, default=8)
    ap.add_argument("--ram", type=int, default=1024)
    ap.add_argument("--disk", type=pathlib.Path, action="append", default=[])
    ap.add_argument("--npu", default="", help="NPU arrays by their DIM, for example 16,16")
    ap.add_argument("--modules", type=pathlib.Path, default=ROOT / "build/platform", help="directory of rv_npu.dylib and rv_hart.dylib")
    ap.add_argument("--icount", action="store_true")
    ap.add_argument("--more", default="", help="more CPU options, which the device tree does not know")
    ap.add_argument("--qemu", action="append", default=[], help="one more argument for the QEMU inside, for example --qemu=-plugin --qemu=FILE; it may write "
                    "its results when it ends, so qbox gets the time for that. The guest then runs on for a moment after it has asked for the end, and gets an access fault for that: the exiter of qbox does not answer")
    ap.add_argument("--machine", type=pathlib.Path, default=ROOT / "platform/machine.lua")
    ap.add_argument("--initrd", type=pathlib.Path, required=True)
    ap.add_argument("--append", required=True)
    ap.add_argument("--image", type=pathlib.Path, default=TOOLS / "image")
    a = ap.parse_args()
    spec = isa.Spec()
    with tempfile.TemporaryDirectory() as d:
        d = pathlib.Path(d)
        (d / "dtb").write_bytes(tree(spec, a.level, a.harts, a.ram, a.append, a.initrd, len(a.disk), len(a.npu.split(",")) if a.npu else 0))
        (d / "rom").write_bytes(rom())
        load = {d / "rom": ROM, FIRMWARE: RAM, a.image / "Image": KERNEL, d / "dtb": DTB, a.initrd.resolve(): INITRD}
        env = {"RV_LOAD": ",".join(f"{f}@{at:#x}" for f, at in load.items()), "RV_RESET": hex(ROM), "RV_NPU": a.npu, "RV_RAM": str(a.ram),
               "RV_HARTS": str(a.harts), "RV_ICOUNT": "1" * a.icount, "RV_QEMU": " ".join(a.qemu), "RV_DISK": ",".join(str(f.resolve()) for f in a.disk),
               "RV_OPTIONS": ",".join(filter(None, [run.options(spec, a.level), a.more]))}
        p = run.start(env, a.machine, a.modules, stderr=subprocess.STDOUT)
        tail, code = b"", None
        while chunk := p.stdout.read1(65536):
            sys.stdout.buffer.write(chunk)
            sys.stdout.buffer.flush()
            tail = (tail + chunk)[-4096:]
            if m := re.search(rb"Exiter +: Abnormal value: (\d+)\r?\n", tail):  # see run.py
                code = 0 if int(m[1]) == 0x5555 else 1
                if not a.qemu:
                    p.kill()
                    p.wait()
                    return code
        p.wait()  # a crash on the way out does not count, see run.py: who asked for results has to see that they are complete
        return code if code is not None else p.returncode or 3


if __name__ == "__main__":
    sys.exit(main())
