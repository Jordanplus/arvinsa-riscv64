#!/usr/bin/env python3
"""What the kernel does for a command of the NPU, and what some changes would save: runs an item of platform-traffic with the plugin blocks.c
and gives each function of the kernel to a part. One run takes about a minute and one core. It writes build/command-cost/ only.

Usage: run.py [--json FILE] [VARIANT...]       without names: all, three at a time"""
import argparse
import bisect
import collections
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent.parent
OUT = ROOT / "build/command-cost"
sys.path[:0] = [str(ROOT / "platform")]
import build  # noqa: E402

NM = ROOT / ".tools/riscv64-elf-gcc/bin/riscv64-elf-nm"
SYMBOLS = ROOT / "build/e2/mod/boot/System.map-7.0.0-43-generic"

WRITTEN = "	return first + rows <= size && find_next_zero_bit(map, first + rows, first) >= first + rows;"
PIECE = "      in[ni++] = (struct npu_piece){ weights.offset + x->packed + n * x->step, all * D, old < all * D ? old : all * D };\n"
VARIANTS = {  # item of platform-traffic, changes of npu.c, changes of the runtime
    "int8": ("llm-int8-64", [], {}),
    "int4": ("llm-int4-64", [], {}),
    "check by words": ("llm-int8-64", [(WRITTEN, """	if (first + rows > size)
		return false;
	if (rows <= BITS_PER_LONG)
		return bitmap_read(map, first, rows) == GENMASK(rows - 1, 0);
	return find_next_zero_bit(map, first + rows, first) >= first + rows;"""), ("bitmap_set(a->acc, acc, rows);", "bitmap_write(a->acc, ~0ul, acc, rows);")], {}),
    # Only to see what it costs: safe only if the driver clears the memories of the array first
    "check without rows": ("llm-int8-64", [(WRITTEN, "	return first + rows <= size;"), ("			bitmap_set(a->sp, sp, rows);\n", ""), ("			bitmap_set(a->acc, acc, rows);\n", "")], {}),
    "refill 12": ("llm-int8-64", [("#define REFILL		6", "#define REFILL		12")], {}),
    "hart 0": ("llm-int8-64", [], {"main.c": [("  how = run->how;\n", "  how = run->how;\n  { u64 one = 1; if (sys(122, 0, 8, (long)&one, 0, 0, 0)) die(\"affinity\", 0); }\n")]}),
    "one piece": ("llm-int8-64", [], {"matmul_npu.c": [(PIECE, """      const u64 at_ = weights.offset + x->packed + n * x->step;
      const u32 kept_ = old < all * D ? old : all * D;
      struct npu_piece *last = &in[ni - 1];
      if (ni > 1 && last->offset + (u64)last->beats * D == at_ && last->kept == last->beats) last->kept += kept_, last->beats += all * D;
      else in[ni++] = (struct npu_piece){ at_, all * D, kept_ };
""")]}),
}
VARIANTS["without rows on hart 0"] = "llm-int8-64", VARIANTS["check without rows"][1], VARIANTS["hart 0"][2]
APART = [(f"static int {f}(", f"static noinline int {f}(") for f in ("npu_check", "npu_execute", "npu_run")]  # so that each has a name
PARTS = {  # of what the program's own thread does in the kernel; the rest of it is "sleep and wake"
    "check": r"(npu:npu_check|npu:npu_written|_find_next_zero_bit|__bitmap_set)(\..*)?",
    "push": r"npu:npu_(execute|feed)(\..*)?",
    "caches": r"npu:npu_sync|.*dma.*",
    "copy and memory": r"npu:.*|.*(copy|kvfree|kvmalloc|vmemdup|vmalloc|vfree|free_|alloc|page|folio|fault|memcg|rmqueue|vma|slab|lruvec|clear_|pte|memset|memcpy).*",
}


def changed(src, dst, changes):
    shutil.copytree(src, dst)
    for name, prs in changes.items():
        text = (dst / name).read_text()
        for old, new in prs:
            if text.count(old) != 1:
                sys.exit(f"{name}: {old!r} is there {text.count(old)} times")
            text = text.replace(old, new)
        (dst / name).write_text(text)


def child(name):
    """The run itself, in a process of its own: check_traffic.py with one more plugin"""
    import check_traffic
    d, linux = place(name), check_traffic.linux

    def more(work, item, dims, files, modules, plugins, ram, append, extra=(), parts=None, timeout=0):
        (d / "npu.ko").write_bytes(files["npu.ko"])
        return linux(work, item, dims, files, modules, plugins, ram, append, [*extra, "--qemu=-plugin", f"--qemu={OUT / 'blocks.dylib'},out={d / 'blocks'}"], parts, 900)
    check_traffic.linux = more
    sys.argv = ["check_traffic.py", "--only", VARIANTS[name][0], "--driver", str(d / "driver"), "--llm", str(d / "llm"), "--json", str(d / "numbers.json")]
    check_traffic.main()


def place(name):
    return OUT / name.replace(" ", "-")


def symbols(text):
    """[(address, name)] of the functions, in order"""
    x = sorted((int(w[0], 16), w[2]) for w in map(str.split, text.splitlines()) if len(w) >= 3 and w[1] in "tTwW" and not w[2].startswith(".L"))
    return [a for a, _ in x], [n for _, n in x]


def of(name, kernel):
    """The numbers of one run, in the phase ANSWER"""
    d = place(name)
    status = json.loads((d / "status/platform-traffic.json").read_text())
    if status["verdict"] != "PASS":
        sys.exit(f"{name}: {status['items']}")
    first, *lines, end, _ = (d / "blocks").read_text().split("\n")
    if first != "errors 0" or end != "end":
        sys.exit(f"{name}: the plugin says {first!r} ... {end!r}")
    module = symbols(subprocess.run([NM, d / "npu.ko"], check=True, capture_output=True, text=True).stdout)
    # .init.text has the same addresses as .text in the file; it has run before
    keep = [(a, n) for a, n in zip(*module) if n not in ("init_module", "cleanup_module", "npu_driver_init", "npu_driver_exit", "npu_remove")]
    module = [a for a, _ in keep], [n for _, n in keep]
    rows = [(int(a, 16), int(n) * int(runs), int(task)) for a, n, phase, task, runs in (x.split() for x in lines if not x.startswith("task")) if phase == "3"]
    base = min(int(x.split()[0], 16) for x in lines if x.startswith("fffffffe") or x.startswith("ffffffff0")) & ~0xFFF

    def function(a):
        if not a >> 63:
            return "firmware"
        (at, names), a, mark = (kernel, a, "") if a >> 31 == 0x1FFFFFFFF else (module, a - base, "npu:")
        return mark + names[bisect.bisect_right(at, a) - 1]
    named = [(function(a), n, task) for a, n, task in rows]
    program = {task for f, _, task in named if f.startswith("npu:npu_run")}
    if len(program) != 1:
        sys.exit(f"{name}: npu_run() is in the tasks {program}")
    result, functions = collections.Counter(), collections.defaultdict(collections.Counter)
    for f, n, task in named:
        part = "firmware" if f == "firmware" else "other tasks" if task not in program else next((p for p, words in PARTS.items() if re.fullmatch(words, f)), "sleep and wake")
        result[part] += n
        functions[part][f] += n
    numbers = json.loads((d / "numbers.json").read_text())[VARIANTS[name][0]]
    known = sum(n for k, n in numbers["instructions"]["answer"].items() if not k.startswith("program"))
    if abs(sum(result.values()) / known - 1) > 0.005:
        sys.exit(f"{name}: {sum(result.values())} instructions, count.c says {known}")
    register = {r: numbers["registers"][f"answer, {r:#x}"] for r in (0x1008, 0x1010, 0x1020)}
    return {"commands": sum(n for k, (n, _) in ((k, v) for k, v in numbers["commands"]["answer"].items() if k != "refused")), "interrupts": register[0x1008][0], "jobs": register[0x1020][1],
            "pieces": register[0x1010][1] + register[0x1020][1], "instructions": dict(result), "count.c": known,
            "functions": {p: dict(x.most_common(8)) for p, x in functions.items()}}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("names", nargs="*", metavar="VARIANT", help=", ".join(VARIANTS))
    ap.add_argument("--json", type=pathlib.Path)
    ap.add_argument("--symbols", type=pathlib.Path, default=SYMBOLS, help="System.map of the kernel; it is in the package linux-modules that env/install.sh gets")
    a = ap.parse_args()
    names, kernel = a.names or list(VARIANTS), symbols(a.symbols.read_text())
    OUT.mkdir(parents=True, exist_ok=True)
    build.plugin("blocks", HERE / "blocks.c", OUT)

    def one(name):
        _, driver, runtime = VARIANTS[name]
        shutil.rmtree(place(name), ignore_errors=True)
        changed(ROOT / "sw/npu/driver", place(name) / "driver", {"npu.c": APART + driver})
        changed(ROOT / "sw/llm", place(name) / "llm", runtime)
        r = subprocess.run([sys.executable, __file__, "--child", name], env={**os.environ, "STATUS_DIR": str(place(name) / "status")}, capture_output=True, text=True)
        if r.returncode:
            sys.exit(f"{name}: {r.stdout[-500:]}{r.stderr[-1500:]}")
        return of(name, kernel)
    with ThreadPoolExecutor(3) as pool:
        result = dict(zip(names, pool.map(one, names)))
    for name, x in result.items():
        total = sum(x["instructions"].values())
        print(f"{name}: {x['commands']} commands, {x['interrupts']} interrupts, {x['pieces']} pieces, {x['jobs']} jobs; {total / 1e6:.1f} M instructions, count.c {x['count.c'] / 1e6:.1f} M")
        for part, n in sorted(x["instructions"].items(), key=lambda v: -v[1]):
            print(f"  {part:16} {n / 1e6:6.1f} M  {n / x['commands']:6.1f} per command  {n / x['interrupts']:7.0f} per interrupt  " + ", ".join(list(x["functions"][part])[:4]))
    if a.json:
        a.json.write_text(json.dumps(result, indent=1) + "\n")


if __name__ == "__main__":
    if sys.argv[1:2] == ["--child"]:
        child(sys.argv[2])
    else:
        main()
