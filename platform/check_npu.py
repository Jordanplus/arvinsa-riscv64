#!/usr/bin/env python3
"""platform-npu: the NPU arrays of the qbox platform, driven by a bare-metal program through registers, DMA and interrupts.

The test vectors and the expected bytes are those of the unit itself: made by its own npu-core/model/tests/cases.py in
.tools/open-npu, INT8, INT4 and INT8 with INT4 weights (W4), also the cases that open-npu has compared with the RTL of Gemmini. npu_test/ replays them.
An item is one machine: a list of arrays by DIM. With several arrays every one has its own hart, and they run at the same
time; `overlap` makes all of them have transfers and results that wait at once.

Every case has to report exactly the number of comparisons that its vectors ask for. What a hart cannot do on a bus is left out,
counted, and has to be exactly LEFT_OUT; the unit's own tests cover it.

Usage: check_npu.py [--vectors DIR] [--only ITEM...] [--machine FILE] [--modules DIR] [--elf FILE] [--arrays DIM,...]
       check_npu.py --build ELF [--src DIR]
       check_npu.py --make-vectors DIR
"""
import argparse
import collections
import json
import pathlib
import re
import struct
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "flow"), str(ROOT / "spec")]
import check_spec  # noqa: E402
import status  # noqa: E402

CASES = ROOT / ".tools/open-npu/npu-core/model/tests/cases.py"
SRC = ROOT / "platform/npu_test"
GROUPS = ("directed", "random", "random_int4", "random_w4", "gemmini")  # gemmini: none for DIM 4
SEEDS = 32
ITEMS = {"one-4": (4,), "one-16": (16,), "one-64": (64,), "two-64": (64, 64), "four-16": (16,) * 4, "mixed": (64, 16, 4, 16)}
NUMBER = {4: 126, 16: 135, 64: 131}  # cases, so that none gets lost unnoticed
# per DIM. strobe: a store of a hart cannot have these byte enables; unaligned: the bus refuses it before the unit sees it, the
# program checks that; silent: "no output now" needs the stream itself
LEFT_OUT = {4: {"strobe": 55, "unaligned": 45, "silent": 128}, 16: {"strobe": 55, "unaligned": 45, "silent": 137}, 64: {"strobe": 55, "unaligned": 45, "silent": 133}}
CFLAGS = ("-march=rv64ima_zicsr -mabi=lp64 -mcmodel=medany -mno-relax -O2 -Wall -Wextra -Werror -ffreestanding "
          "-fno-tree-loop-distribute-patterns -nostdlib -static -Wl,--no-warn-rwx-segments").split()
LOAD, VECTORS = 1, 0x84000000
REGISTERS = 276  # comparisons in registers() of main.c; change it together with the program


class Broken(Exception):
    """The program could not be built or did not run to its end, or there are no vectors."""


def make_vectors(out):
    def one(job):
        dim, group = job
        r = subprocess.run([sys.executable, "-B", CASES, str(dim), group, out / f"d{dim}", str(SEEDS)], capture_output=True, text=True)
        if r.returncode:
            raise Broken(f"vectors {dim} {group}: {r.stderr[-300:]}")
        info = json.loads(r.stdout)
        if info["missing"] or any(c.get("differ") for c in info["cases"]):
            raise Broken(f"vectors {dim} {group}: {info['missing']} not reached, or not the bytes of the RTL")
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(one, [(d, g) for d in NUMBER for g in GROUPS if (d, g) != (4, "gemmini")]))


def own_checks(dim):
    """Comparisons in registers() and overlap() of main.c"""
    return {"registers": REGISTERS, "overlap": 4 * (4 + 8 * dim * dim + 2 * 4096)}


def encode(path, dim, left_out):
    """(operations of one case for npu_test/main.c, how many, comparisons that it has to make)"""
    ops, fed, rows, checks = [], 0, 0, 0
    beats = {"I": 0, "O": 0}
    for n, line in enumerate(path.read_text().splitlines(), 1):
        kind, *f = line.split() if line[0] != "#" else "#"
        addr = data = 0
        if kind == "#":
            continue
        if kind == "W":
            addr, data, strobe, error = (int(x, 16) for x in f)
            if addr % 4:
                left_out["unaligned"] += 1
                continue
            if strobe != 0xF:
                assert error == 1, (path, n)
                if strobe not in (1, 2, 4, 8, 3, 12):
                    left_out["strobe"] += 1
                    continue
                kind, addr = "H" if strobe in (3, 12) else "B", addr + (strobe & -strobe).bit_length() - 1
        elif kind == "R":
            addr, data = int(f[0], 16), int(f[1], 16)
            if addr % 4:
                left_out["unaligned"] += 1
                continue
        elif kind == "P":
            data = int(f[0], 16)
            rows += (data >> 16) * (data & 3 == LOAD)
        elif kind in "IO":
            data = int(f[0])
            fed += data * (kind == "I")
            beats[kind] += data
            checks += (data + 1) * dim * (kind == "O")  # and a beat behind it, which has to stay as it was
        elif kind == "Q":
            data = max(0, fed - rows)  # beats that wait for a LOAD
        elif kind == "X":
            fed = rows = 0
        elif kind == "N":
            left_out["silent"] += 1
            continue
        else:
            raise Broken(f"{path.name}:{n}: unknown operation {line}")
        checks += kind in "RBH"
        ops.append(struct.pack("<III", ord(kind) | n << 8, addr, data))
    for kind, file in (("I", ".in.bin"), ("O", ".out.bin")):
        if beats[kind] * dim != path.with_suffix(file).stat().st_size:
            raise Broken(f"{path.stem}{file} is not used up")
    return b"".join(ops), len(ops), checks


def pack(vectors, dims):
    """(image for VECTORS, [{case: comparisons} of every array], {dim: operations left out})"""
    image, tables, left, names = bytearray(4096), {}, {}, []

    def put(data):
        image.extend(bytes(-len(image) % 64))
        image.extend(data)
        return len(image) - len(data)
    for dim in sorted(set(dims)):
        left[dim], tables[dim] = collections.Counter(), []
        for p in sorted((vectors / f"d{dim}").glob("*.txt")):
            ops, n, checks = encode(p, dim, left[dim])
            tables[dim].append((p.stem, checks, struct.pack("<IIIII", put(p.stem.encode() + b"\0"), put(ops), n, put(p.with_suffix(".in.bin").read_bytes()),
                                                    put(p.with_suffix(".out.bin").read_bytes()))))
    head = struct.pack("<I", len(dims))
    for i, dim in enumerate(dims):  # every array starts somewhere else, so that they do different things at the same time
        t = tables[dim]
        k = i * len(t) // len(dims)
        names.append({n: c for n, c, _ in t[k:] + t[:k]})
        head += struct.pack("<III", dim, put(b"".join(x for *_, x in t[k:] + t[:k])), len(t))
    image[:len(head)] = head
    return bytes(image), names, left


def build(out, src=SRC):
    r = subprocess.run([ROOT / ".tools" / check_spec.GCC, *CFLAGS, "-T", ROOT / "vp/isa_probe/link.ld", src / "start.S", src / "main.c", "-o", out],
                       capture_output=True, text=True)
    if r.returncode:
        raise Broken(f"build: {r.stderr[-1500:]}")
    return out


def check(dims, vectors, elf, work, more):
    """(what is wrong, evidence)"""
    image, names, left = pack(vectors, dims)
    data = work / ("-".join(map(str, dims)) + ".bin")
    data.write_bytes(image)
    try:
        r = subprocess.run([sys.executable, ROOT / "platform/run.py", "--harts", str(len(dims)), "--npu", ",".join(map(str, dims)),
                            "--data", f"{data}@{VECTORS:#x}", *more, elf], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=300)
    except subprocess.TimeoutExpired as e:
        raise Broken(f"no end after 300 s: {(e.stdout or b'')[-300:]}")
    lines = r.stdout.replace("\r", "").splitlines()
    got = {(int(m[1]), m[2]): m[3] for x in lines if (m := re.fullmatch(r"CASE (\d+) (\S+) (ok \d+|bad line .*)", x))}
    units = [re.fullmatch(r"UNIT (\d+) interrupts (\d+) strange (\d+) from (\d+) to (\d+)", x) for x in lines if x.startswith("UNIT")]
    other = [x for x in lines if x.strip() and not re.match(r"(CASE|UNIT) \d", x) and x != "DONE"]
    want = {(i, n): c for i, (d, ns) in enumerate(zip(dims, names)) for n, c in {**own_checks(d), **ns}.items()}
    bad = [f"array {i} {n}: {v}" for (i, n), v in sorted(got.items()) if not v.startswith("ok")]
    if not lines or lines[-1] != "DONE" or got.keys() != want.keys() or other or r.returncode != bool(bad):
        bad.insert(0, f"exit code {r.returncode}, {len(want.keys() - got.keys())} cases without a result, {other[:3]} {r.stderr[-300:]}")
    bad += [f"array {i} {n}: {v}, but {want.get((i, n))} comparisons are due" for (i, n), v in sorted(got.items()) if v.startswith("ok") and v != f"ok {want.get((i, n))}"]
    bad += [f"DIM {d}: {len(tables)} cases, not {NUMBER[d]}" for d, tables in zip(dims, names) if len(tables) != NUMBER[d]]
    bad += [f"DIM {d}: left out {dict(c)}, not {LEFT_OUT[d]}" for d, c in left.items() if c != LEFT_OUT[d]]
    bad += [f"array {u[1]}: interrupts {u[2]}, of another source {u[3]}" for u in units if u and (int(u[2]) == 0 or int(u[3]))]
    if None in units or len(units) != len(dims) or max(int(u[4]) for u in units) >= min(int(u[5]) for u in units):
        bad.append("the arrays did not all run at the same time")
    return bad, "\n".join([*lines, *(f"DIM {d} left out: {dict(c)}" for d, c in left.items())])


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--vectors", type=pathlib.Path)
    ap.add_argument("--only", nargs="*", choices=ITEMS)
    ap.add_argument("--machine")
    ap.add_argument("--modules")
    ap.add_argument("--elf", type=pathlib.Path)
    ap.add_argument("--arrays", help="use these arrays with the vectors of the item")
    ap.add_argument("--build", type=pathlib.Path)
    ap.add_argument("--src", type=pathlib.Path, default=SRC)
    ap.add_argument("--make-vectors", type=pathlib.Path)
    a = ap.parse_args()
    if a.build:
        return build(a.build, a.src) and 0
    if a.make_vectors:
        return make_vectors(a.make_vectors)
    absent = [p for p in (".tools/qbox/COMMIT", "build/platform/rv_npu.dylib", f".tools/{check_spec.GCC}", CASES.relative_to(ROOT)) if not (ROOT / p).exists()]
    try:
        import numpy
    except ImportError:
        absent.append("numpy for this Python")
    if absent:
        return status.write("platform-npu", [status.item("tools", "NOT_RUN", reason=f"missing: {', '.join(map(str, absent))}")])
    more = [x for k in ("machine", "modules", "arrays") if getattr(a, k) for x in (f"--{'npu' if k == 'arrays' else k}", getattr(a, k))]
    with tempfile.TemporaryDirectory() as d:
        work = pathlib.Path(d)
        if not a.vectors:
            make_vectors(work)
        elf = a.elf or build(work / "npu.elf")

        def one(name):
            try:
                bad, log = check(ITEMS[name], a.vectors or work, elf, work, more)
            except Broken as e:
                bad, log = [str(e)], ""
            return status.item(name, "FAIL" if bad else "PASS", reason="; ".join(bad[:8]) + f" ({len(bad)} in all)" * (len(bad) > 8) or None,
                               evidence=f"numpy {numpy.__version__}\n{log}")
        with ThreadPoolExecutor(3) as pool:
            result = list(pool.map(one, a.only or ITEMS))
    return status.write("platform-npu", result)


if __name__ == "__main__":
    sys.exit(main())
