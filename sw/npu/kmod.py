#!/usr/bin/env python3
"""Build npu.ko for the kernel of .tools/image, on this machine. Usage: kmod.py [--src DIR] [--out DIR]

These are the steps of the kernel's own Makefiles (scripts/Makefile.build, .modpost, .modfinal) for one module: they ask for a newer
make and for programs that run on riscv64. The options are those of the top Makefile and arch/riscv/Makefile that decide how the
code fits to the kernel. Left out, because a module does not need them: ftrace, the stack protector, BTF, the signature, and the
options that only harden or align code (-fzero-call-used-regs, -fzero-init-padding-bits, -fmin-function-alignment, -fconserve-stack).
modpost compares the versions of the symbols, not these options. On 2026-12-30 a review compared 57 sizes and offsets of the structures
that npu.c uses with the BTF of the kernel: no difference.
"""
import argparse
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent.parent
KERNEL = ROOT / ".tools/linux-headers"
GCC = ROOT / ".tools/riscv64-elf-gcc/bin/riscv64-elf-gcc"
SRC, OUT = ROOT / "sw/npu/driver", ROOT / "build/sw/npu"
CFLAGS = ("-nostdinc -D__KERNEL__ -DMODULE -std=gnu11 -O2 -Wall -Wextra -Wundef -Werror -Wno-unused-parameter -Wno-sign-compare -Wno-pointer-sign "
          "-Wno-type-limits -Wno-missing-field-initializers -Wno-override-init -Wno-shift-negative-value -Wno-array-bounds -Wvla -Wframe-larger-than=1024 "
          "-fshort-wchar -funsigned-char -fno-common -fno-PIE -fno-strict-aliasing -fms-extensions -fno-delete-null-pointer-checks -fno-strict-overflow "
          "-fno-stack-check -fno-asynchronous-unwind-tables -fno-unwind-tables -fno-stack-protector -fno-omit-frame-pointer -fno-optimize-sibling-calls "
          "-ftrivial-auto-var-init=zero -fstrict-flex-arrays=3 -mabi=lp64 -march=rv64imac_zicsr_zifencei_zacas_zabha -Wa,-misa-spec=2.2 "
          "-mno-save-restore -mcmodel=medany -mno-riscv-attribute -mno-relax -mstrict-align").split()
NEEDS = (".tools/linux-headers/RELEASE", ".tools/linux-headers/modpost", ".tools/riscv64-elf-gcc/bin/riscv64-elf-gcc")


class Broken(Exception):
    """It does not build: the command and what it said."""


def sh(*cmd, cwd=None):
    r = subprocess.run([str(x) for x in cmd], capture_output=True, text=True, cwd=cwd)
    if r.returncode or r.stderr:  # a warning of modpost is an error too: a symbol that is not there, a section that does not fit
        raise Broken(f"{pathlib.Path(cmd[0]).name}: {r.stderr[-1500:]}")


def headers():
    return KERNEL / "usr/src" / f"linux-headers-{(KERNEL / 'RELEASE').read_text().strip()}"


def module(src=SRC, out=OUT, name="npu"):
    """out/<name>.ko from src/<name>.c"""
    out.mkdir(parents=True, exist_ok=True)
    tree = headers()
    gcc = [GCC, *CFLAGS, *(f"-I{tree / d}" for d in ("arch/riscv/include", "arch/riscv/include/generated", "include", "arch/riscv/include/uapi",
           "arch/riscv/include/generated/uapi", "include/uapi", "include/generated/uapi", "ubuntu/include")),
           *(x for h in ("compiler-version.h", "kconfig.h", "compiler_types.h") for x in ("-include", tree / "include/linux" / h)),
           f"-DKBUILD_MODNAME=\"{name}\"", f"-DKBUILD_BASENAME=\"{name}\"", f"-DKBUILD_MODFILE=\"{name}\"", f"-D__KBUILD_MODNAME=kmod_{name}", "-c"]
    sh(*gcc, src / f"{name}.c", "-o", out / f"{name}.o")
    (out / f".{name}.o.cmd").write_text(f"source_{name}.o := {src / name}.c\ndeps_{name}.o := \\\n")  # modpost makes srcversion from it
    for f in ("modules.order", f"{name}.mod"):  # the modules, and the objects of this one
        (out / f).write_text(f"{name}.o\n")
    sh(KERNEL / "modpost", "-M", "-m", "-b", "-x", "-a", "-o", "Module.symvers", "-T", "modules.order", "-i", tree / "Module.symvers", "-e", cwd=out)
    sh(*gcc, out / f"{name}.mod.c", "-o", out / f"{name}.mod.o")
    sh(*gcc, tree / "scripts/module-common.c", "-o", out / "module-common.o")
    sh(GCC, "-nostdlib", "-r", "-Wl,-melf64lriscv,-z,noexecstack,--build-id=sha1", "-mabi=lp64", "-march=rv64imac", "-T", tree / "scripts/module.lds",
       out / f"{name}.o", out / f"{name}.mod.o", out / "module-common.o", "-o", out / f"{name}.ko")
    return out / f"{name}.ko"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--src", type=pathlib.Path, default=SRC)
    ap.add_argument("--out", type=pathlib.Path, default=OUT)
    a = ap.parse_args()
    a.src, a.out = a.src.resolve(), a.out.resolve()
    absent = [n for n in NEEDS if not (ROOT / n).exists()]
    if absent:
        sys.exit(f"not installed: {', '.join(absent)} (env/install.sh linux-headers, gcc)")
    try:
        print(module(a.src, a.out))
    except Broken as e:
        sys.exit(str(e))


if __name__ == "__main__":
    main()
