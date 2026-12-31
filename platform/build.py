#!/usr/bin/env python3
"""Build the modules of platform/ against .tools/qbox, into build/platform/. Usage: build.py

The options of the compiler come from qbox's own build of cpu_riscv64, so SystemC and the ABI are the same.
"""
import json
import pathlib
import shlex
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
QBOX = ROOT / ".tools/qbox/build"
OUT = ROOT / "build/platform"
INCLUDE = QBOX / "_deps/libqemu-build/qemu-prefix/include"  # qemu-plugin.h of that QEMU
LIKE = "cpu_riscv64/src/riscv64.cc"  # the file of qbox whose options are used
UNIT = ROOT / ".tools/open-npu/npu-core/model"  # the arithmetic of the NPU, not copied
PLUGINS = "coherence", "traffic"
MODULES = {"rv_hart": [], "rv_npu": [UNIT / "npu_core_vp.cpp"]}  # module -> sources besides platform/<module>.cc


def build(name, src=None, unit=UNIT, out=OUT):
    """Compile when a source or qbox is newer than the result. The negative tests give another source, unit or directory."""
    src, lib = src or ROOT / f"platform/{name}.cc", out / f"{name}.dylib"
    more = [unit / p.name for p in MODULES[name]]
    used = [src, QBOX.parent / "COMMIT", *more, *(unit.glob("*.h") if more else [])]
    if lib.exists() and lib.stat().st_mtime > max(p.stat().st_mtime for p in used):
        return lib
    entry = next(e for e in json.loads((QBOX / "compile_commands.json").read_text()) if e["file"].endswith("/" + LIKE))
    args = shlex.split(entry["command"])
    keep = [a for i, a in enumerate(args) if a not in ("-c", "-o", entry["file"]) and args[i - 1] != "-o" and not a.endswith("_EXPORTS")]
    subprocess.run([*keep, "-dynamiclib", "-undefined", "dynamic_lookup", *[f"-I{unit}"] * bool(more), src, *more, "-o", str(lib) + ".new"], check=True)
    pathlib.Path(str(lib) + ".new").rename(lib)
    return lib


def plugin(name="coherence", src=None, out=OUT):
    """The same for a plugin of the QEMU inside qbox, platform/<name>.c"""
    src, lib = src or ROOT / f"platform/{name}.c", out / f"{name}.dylib"
    if lib.exists() and lib.stat().st_mtime > max(p.stat().st_mtime for p in (src, ROOT / "platform/hart.h", QBOX.parent / "COMMIT")):
        return lib
    glib = subprocess.run(["pkg-config", "--cflags", "glib-2.0"], check=True, capture_output=True, text=True).stdout.split()
    subprocess.run(["cc", "-dynamiclib", "-undefined", "dynamic_lookup", "-O2", "-Wall", "-Wextra", "-Wno-unused-parameter", "-Werror", f"-I{INCLUDE}", f"-I{ROOT / 'platform'}", *glib,
                    src, "-o", str(lib) + ".new"], check=True)
    pathlib.Path(str(lib) + ".new").rename(lib)
    return lib


def main():
    if not (QBOX.parent / "COMMIT").exists():
        sys.exit("not installed: .tools/qbox (env/install.sh qbox)")
    OUT.mkdir(parents=True, exist_ok=True)
    if not UNIT.exists():
        sys.exit("not installed: .tools/open-npu (env/install.sh open-npu)")
    for m in MODULES:
        print(build(m).relative_to(ROOT))
    for p in PLUGINS:
        print(plugin(p).relative_to(ROOT))


if __name__ == "__main__":
    main()
