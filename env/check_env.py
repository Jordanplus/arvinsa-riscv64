#!/usr/bin/env python3
"""env-check: pinned version (versions.mk) == measured version == version in toolchain.md.

Usage: check_env.py [--versions FILE] [--toolchain FILE]
"""
import argparse
import hashlib
import os
import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "flow"))
import status  # noqa: E402

T = str(ROOT / ".tools")
# (item, pin in versions.mk, row in toolchain.md, platforms, command, regex on its output)
TOOLS = [
    ("qemu", "QEMU_VERSION", "QEMU", ("mac",), [f"{T}/qemu/bin/qemu-system-riscv64", "--version"], r"version (\S+)"),
    # the version that QEMU reports has the patches it was built with; they must be the ones in the repo
    ("qemu-patches", "QEMU_PATCHES", "QEMU 修補", ("mac",),
     ["sh", "-c", f"{T}/qemu/bin/qemu-system-riscv64 --version; cat $QEMU_PATCH_FILES | shasum -a 256"], r"\(patches (\w{12})\)[^$]*?^\1"),
    ("libslirp", "LIBSLIRP_COMMIT", "libslirp", ("mac",), ["cat", f"{T}/qemu/LIBSLIRP_COMMIT"], r"^([0-9a-f]{40})$"),
    ("spike", "SPIKE_COMMIT", "Spike", ("mac",), ["cat", f"{T}/spike/COMMIT"], r"^([0-9a-f]{40})$"),
    ("spike-patches", "SPIKE_PATCHES", "Spike 修補", ("mac",),
     ["sh", "-c", f"cat {T}/spike/PATCHES; cat $SPIKE_PATCH_FILES | shasum -a 256"], r"\A(\w{12})\n\1"),
    ("sail", "SAIL_VERSION", "Sail RISC-V", ("mac",), [f"{T}/sail/bin/sail_riscv_sim", "--version"], r"(\d+\.\d+(?:\.\d+)?)"),
    ("riscv64-elf-gcc", "RISCV_ELF_GCC_VERSION", "riscv64-elf-gcc", ("mac",),
     [f"{T}/riscv64-elf-gcc/bin/riscv64-elf-gcc", "-dumpfullversion"], r"(\S+)"),
    ("riscv64-elf-binutils", "RISCV_ELF_BINUTILS_VERSION", "riscv64-elf-binutils", ("mac",),
     [f"{T}/riscv64-elf-gcc/bin/riscv64-elf-as", "--version"], r"\) (\S+)$"),
    ("aarch64-elf-gcc", "AARCH64_ELF_GCC_VERSION", "aarch64-elf-gcc", ("mac",),
     [f"{T}/aarch64-elf-gcc/bin/aarch64-elf-gcc", "-dumpfullversion"], r"(\S+)"),
    ("aarch64-elf-binutils", "AARCH64_ELF_BINUTILS_VERSION", "aarch64-elf-binutils", ("mac",),
     [f"{T}/aarch64-elf-gcc/bin/aarch64-elf-as", "--version"], r"\) (\S+)$"),
    # written when the build succeeded; install.sh builds these in place, so an edited tree is not what was pinned
    ("qbox", "QBOX_COMMIT", "qbox", ("mac",), ["cat", f"{T}/qbox/COMMIT"], r"^([0-9a-f]{40})$"),
    ("libqemu", "LIBQEMU_COMMIT", "QEMU（qbox 內）", ("mac",), ["cat", f"{T}/qbox/LIBQEMU_COMMIT"], r"^([0-9a-f]{40})$"),
    ("qbox-patches", "QBOX_PATCHES", "QEMU（qbox 內）修補", ("mac",),
     ["sh", "-c", f"cat {T}/qbox/PATCHES; cat $QBOX_PATCH_FILES | shasum -a 256"], r"\A(\w{12})\n\1"),
    ("open-npu", "OPEN_NPU_COMMIT", "open-npu", ("mac",), ["cat", f"{T}/open-npu/.git/HEAD"], r"^([0-9a-f]{40})$"),
    ("riscv-image", "RISCV_IMAGE", "Ubuntu riscv64 映像", ("mac",), ["cat", f"{T}/image/RELEASE"], r"^(\d{8})$"),
    ("linux-headers", "RISCV_KERNEL_RELEASE", "Linux 的 header", ("mac",), ["cat", f"{T}/linux-headers/RELEASE"], r"^(\S+)$"),
    ("modpost", "MODPOST_SHIM", "modpost", ("mac",),
     ["sh", "-c", f"cat {T}/linux-headers/SHIM; cat $MODPOST_PATCH_FILES | shasum -a 256"], r"\A(\w{12})\n\1"),
    ("qwen3", "QWEN3_REVISION", "Qwen3-0.6B", ("mac",), ["cat", f"{T}/qwen3/REVISION"], r"^([0-9a-f]{40})$"),
    ("python", "PYTHON_MIN", "Python", ("mac", "lima"), [sys.executable, "--version"], r"Python (\S+)"),
    ("make", "MAKE_MIN", "GNU make", ("mac", "lima", "colab"), ["make", "--version"], r"GNU Make (\S+)"),
    ("dtc", "DTC_MIN", "dtc", ("mac",), ["dtc", "--version"], r"DTC v?(\S+)"),
    ("lima", "LIMA_MIN", "lima", ("mac",), ["limactl", "--version"], r"version (\S+)"),
    ("clang", "CLANG_MIN", "C++ 編譯器", ("mac",), ["clang", "--version"], r"clang version (\S+)"),
    ("lima-image", "LIMA_IMAGE", "Ubuntu（lima VM）", ("lima",), ["cat", "/etc/cloud/build.info"], r"^serial: (\S+)$"),
    ("lima-packages", "LIMA_APT_SNAPSHOT", "Ubuntu 套件（lima VM）", ("lima",), ["cat", "/etc/apt-snapshot"], r"^(\S+)$"),
    ("riscv64-linux-gnu-gcc", "RISCV_LINUX_GCC_VERSION", "riscv64 Linux 交叉編譯器", ("lima",),
     ["riscv64-linux-gnu-gcc", "--version"], r"\(Ubuntu (\S+)\)"),
    ("dtc-lima", "DTC_LIMA_MIN", "dtc（lima VM）", ("lima",), ["dtc", "--version"], r"DTC v?(\S+)"),
    ("python-colab", "PYTHON_COLAB_MIN", "Python（Colab）", ("colab",), [sys.executable, "--version"], r"Python (\S+)"),
    ("glibc-colab", "GLIBC_COLAB", "glibc（Colab）", ("colab",), ["ldd", "--version"], r"GLIBC (\d+\.\d+)"),
    ("cpus-colab", "COLAB_CPUS_MIN", "CPU 數（Colab）", ("colab",), ["nproc"], r"^(\d+)$"),
    ("memory-colab", "COLAB_MEM_GIB_MIN", "記憶體 GiB（Colab）", ("colab",), ["free", "--gibi"], r"^Mem: +(\d+)"),
    # the VM of experiments/timing-area/vm.sh; the logs of env/gem5.sh end with PASS only if the demo program ran
    ("yosys", "YOSYS_VERSION", "Yosys", ("lima-x86",), ["sudo", "x86", "bash", "-c", ". /content/tools/env.sh; yosys -V"], r"^Yosys (\S+)"),
    ("openroad", "OPENROAD_VERSION", "OpenROAD", ("lima-x86",), ["sudo", "x86", "openroad", "-version"], r"^(\S+)"),
    ("asap7", "ORFS_COMMIT", "ASAP7 library", ("lima-x86",), ["cat", "/srv/x86/content/tools/orfs/.git/HEAD"], r"^([0-9a-f]{40})$"),
    ("gem5", "GEM5_COMMIT", "gem5", ("lima-x86",), ["cat", "/srv/sim/gem5.log"], r"^PASS gem5 ([0-9a-f]{40})\s*\Z"),
    ("xs-gem5", "XS_GEM5_COMMIT", "XS-GEM5", ("lima-x86",), ["cat", "/srv/x86/content/sim/xs-gem5.log"], r"^PASS xs-gem5 ([0-9a-f]{40})\s*\Z"),
]
# (item, pin in versions.mk, files in .tools/cache): what env/install.sh has downloaded, on the Mac
DOWNLOADS = [
    ("qemu-file", "QEMU_SHA256", "qemu-*.tar.xz"),
    ("sail-file", "SAIL_MAC_ARM64_SHA256", "sail-riscv-Mac-arm64.tar.gz"),
    ("gcc-file", "GCC_SHA256", "gcc-*.tar.xz"),
    ("binutils-file", "BINUTILS_SHA256", "binutils-*.tar.bz2"),
    ("riscv-kernel-file", "RISCV_KERNEL_SHA256", "*-riscv64-vmlinuz-generic"),
    ("riscv-initrd-file", "RISCV_INITRD_SHA256", "*-riscv64-initrd-generic"),
    ("riscv-disk-file", "RISCV_DISK_SHA256", "*-riscv64.img"),
    ("riscv-modules-file", "RISCV_MODULES_SHA256", "linux-modules-*_riscv64.deb"),
    ("riscv-headers-file", "RISCV_HEADERS_SHA256", "linux-headers-*_riscv64.deb"),
    ("riscv-headers-all-file", "RISCV_HEADERS_ALL_SHA256", "linux-riscv-headers-*_all.deb"),
    ("qwen3-model-file", "QWEN3_MODEL_SHA256", "model.safetensors"),
    ("qwen3-config-file", "QWEN3_CONFIG_SHA256", "config.json"),
    ("qwen3-tokenizer-file", "QWEN3_TOKENIZER_SHA256", "tokenizer.json"),
]


def pins(path):
    out = {}
    for line in path.read_text().splitlines():
        m = re.fullmatch(r"(\w+)\s*=\s*(.*?)\s*", line)
        if m:
            out[m[1]] = m[2]
    return out


def key(v):
    return [int(x) for x in re.findall(r"\d+", v)]


def documented(toolchain, row, pin):
    """The version column of the tool's row starts with the pin. Only tables with that column count."""
    in_table = False
    for line in toolchain.splitlines():
        c = [x.strip().strip("`") for x in line.strip().strip("|").split("|")]
        if len(c) > 2 and c[0] == "工具":
            in_table = c[2] == "建議版本"
        elif not line.startswith("|"):
            in_table = False
        elif in_table and c[0] == row:
            return re.match(rf"(?:Apple clang )?{re.escape(pin)}(?![\w.])", c[2]) is not None
    return False


def check(tool, pin_name, row, cmd, regex, pin, toolchain):
    def result(st, reason=None, detected=None, evidence=None):
        return status.item(tool, st, expected=f"{pin_name}={pin}", detected=detected, reason=reason, evidence=evidence)
    if pin is None:
        return result("FAIL", f"{pin_name} is not in versions.mk")
    if not pin:
        return result("NOT_RUN", f"{pin_name} is not decided yet")
    if not documented(toolchain, row, pin):
        return result("FAIL", f"toolchain.md row {row!r} does not say {pin}")
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=30, env={
            **{f"{t.upper()}_PATCH_FILES": str(ROOT / f"env/{t}/*.patch") for t in ("qemu", "spike", "qbox")}, "MODPOST_PATCH_FILES": str(ROOT / "env/modpost/*.h"), **os.environ})
    except FileNotFoundError:
        return result("NOT_RUN", f"not installed: {cmd[0].replace(str(ROOT) + '/', '')}")
    out = r.stdout + r.stderr
    m = re.search(regex, out, re.M)
    if r.returncode or not m:
        return result("FAIL" if cmd[0] != "cat" else "NOT_RUN", f"no version from {cmd[0].split('/')[-1]}: {out.strip()[:80]}")
    got = m[1]
    ok = key(got) >= key(pin) if pin_name.endswith("_MIN") else got == pin
    return result("PASS" if ok else "FAIL", None if ok else f"pinned {pin}, measured {got}", got, out)


def check_download(item, pin_name, pattern, pin):
    found = {}
    for f in sorted(pathlib.Path(T, "cache").glob(pattern)):
        with f.open("rb") as h:
            found[hashlib.file_digest(h, "sha256").hexdigest()] = f.name
    st = "PASS" if pin in found else "FAIL" if found or not pin else "NOT_RUN"
    reason = None if st == "PASS" else f"no .tools/cache/{pattern} has the sha256 of {pin_name}" if pin else f"{pin_name} is not in versions.mk"
    return status.item(item, st, expected=f"{pin_name}={pin}", detected=" ".join(found) or None, reason=reason,
                       evidence="\n".join(f"{h}  {n}" for h, n in found.items()) or None)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--versions", type=pathlib.Path, default=ROOT / "env/versions.mk")
    ap.add_argument("--toolchain", type=pathlib.Path, default=ROOT / "toolchain.md")
    a = ap.parse_args()
    p, doc, here = pins(a.versions), a.toolchain.read_text(), status.platform_name()
    items = [check(t, pin, row, cmd, rx, p.get(pin), doc) for t, pin, row, where, cmd, rx in TOOLS if here in where]
    if here == "mac":
        items += [check_download(i, pin, files, p.get(pin)) for i, pin, files in DOWNLOADS]
    unused = sorted(set(p) - {t[1] for t in TOOLS + DOWNLOADS})
    if unused:
        items.append(status.item("unused-pins", "FAIL", reason=f"pinned but never checked: {', '.join(unused)}"))
    return status.write("env-check", items)


if __name__ == "__main__":
    sys.exit(main())
