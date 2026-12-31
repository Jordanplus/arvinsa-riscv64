#!/usr/bin/env python3
"""platform-driver: the NPU arrays of the qbox platform under Linux, through the driver sw/npu/driver.

The test vectors and the expected bytes are those of platform-npu: of the unit itself, made by open-npu. Here they become jobs for
/dev/npuN. sw/npu/test is the only program of a small Linux: it loads npu.ko, then one process for each array runs the jobs, all at
the same time, and compares every byte. An item is one machine, the same ones as in platform-npu, with 8 harts; or one array whose first job is
killed, gets a DMA error, or gets no answer, by a change in the driver that acts once.

A vector is cut into jobs where the streams are in step with the commands, after 1, 5, 40 or 400 commands in turn, so that there are
jobs that fit into the queue of the array, jobs that do not, and jobs that need what the one before has left there. The memory is in the pieces of the vector, one row apart, or
in one piece for the whole job: then the DMA is not done before all commands are sent, and only the queue can say when to go on. What cannot be
a job is left out, counted, and has to be exactly LEFT_OUT: looking at registers, commands that the unit refuses, LOADs that a reset
overtakes before their data, and one case, which resets the array in the middle of a stream. platform-npu does most of that on bare metal, see there for the rest.

No cache is modelled here: a driver that forgets to clean one passes. platform-coherence runs the same machines and looks for that.

Usage: check_driver.py [--vectors DIR] [--only ITEM...] [--machine FILE] [--modules DIR] [--driver DIR] [--test DIR]
"""
import argparse
import collections
import itertools
import pathlib
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / d) for d in ("flow", "spec", "vp/boot", "platform", "sw/npu")]
import boot  # noqa: E402
import kmod as module  # noqa: E402
import check_npu  # noqa: E402
import status  # noqa: E402

TEST = ROOT / "sw/npu/test"
CUTS = (1, 5, 40, 400)
LEFT_OUT = {d: {"looks at registers": r, "waits until idle": q, "no output allowed now": n, "refused commands": c, "clears of ERROR": e,
                "writes to other registers": 28, "errors of the bus": 106, "commands without their data": 84, "segments": 3, "cases": 1}
            for d, r, q, n, c, e in ((4, 11690, 2585, 128, 841, 802), (16, 11142, 2564, 137, 833, 794), (64, 7083, 1951, 133, 523, 484))}
DRIVER = 65  # comparisons in driver() of main.c besides those that depend on DIM; change it together with the program
TIMEOUT = 100
RAM = {"four-16": 4096}  # MiB; here a part of the memory for the arrays is above 4 GiB, elsewhere (1 GiB) all is below
# The first job ends badly, and all that follows has to be right: the driver with one change that acts once, the error of the program,
# and what the kernel says. The program makes 3 more comparisons.
ONCE = "static bool once; "
RECOVER = {
    "killed": ("if (left < 0)", ONCE + "if (left < 0 || !xchg(&once, true))", 4, None),
    "dma-error": ("writel(upper_32_bits(p->offset), channel + ADDR_HIGH);", ONCE + "writel(upper_32_bits(p->offset) | (xchg(&once, true) ? 0 : 0x100), channel + ADDR_HIGH);", 5, r"DMA error, ERROR 0x0"),
    "timeout": ("writel(p->beats, channel + BEATS);", ONCE + "if (xchg(&once, true)) writel(p->beats, channel + BEATS);", 110, r"no interrupt: 3 of 3 commands sent, .*"),
}
ITEMS = {**{n: (d, None) for n, d in check_npu.ITEMS.items()}, **{n: ((16,), n) for n in RECOVER}}
CFLAGS = ("-march=rv64ima -mabi=lp64 -mcmodel=medany -O2 -Wall -Wextra -Werror -ffreestanding -fno-tree-loop-distribute-patterns -nostdlib -static -D__EXPORTED_HEADERS__ "
          "-Wl,--no-warn-rwx-segments").split()


def refused(c, dim, weights):
    """Would the unit refuse this command? npu_core_spec.md, table 9-3, without a full queue"""
    sp, acc, push = c
    op, rows, sp_rows, acc_rows = push & 3, push >> 16, 128 * dim, 16 * dim
    most = {0: 0, 1: sp_rows, 2: dim, 3: acc_rows}[op]
    return (not 1 <= rows <= most or op in (1, 2) and (sp & 0xFFFF) + rows > sp_rows or op == 2 and push & 4 and (sp >> 16) + dim > sp_rows
            or op in (2, 3) and (acc & 0xFFFF) + rows > acc_rows or op == 2 and not push & 4 and not weights)


KINDS = {"R": "looks at registers", "Q": "waits until idle", "N": "no output allowed now"}


def segments(path, dim, left):
    """[[(commands, beats of the inputs, beats of the outputs)]]: the jobs between two resets of one vector"""
    done, sizes = [], itertools.cycle(CUTS)
    lines = [x.split() for x in path.read_text().splitlines() if x and x[0] != "#"]

    def fresh():
        return dict(jobs=[], cut=0, c=[], i=[], o=[], need=[0, 0], got=[0, 0], weights=False, sp=0, acc=0, stuck=False, size=next(sizes), step=(0, 0, 0))

    def end(s):
        c, i, o = s["step"]
        if c:  # all up to where the streams were in step for the last time
            s["jobs"].append((s["c"][:c], s["i"][:i], s["o"][:o]))
        if s["i"][i:] or s["o"][o:]:  # the streams do not fit to the commands: data that no LOAD has taken yet, output that nobody takes
            left["segments"] += 1
            return
        left["commands without their data"] += len(s["c"]) - c  # a reset comes before the data: that moves nothing in the streams
        if s["jobs"]:
            done.append(s["jobs"])
    s = fresh()
    for n, (kind, *f) in enumerate(lines):
        if kind == "X":
            end(s)
            s = fresh()
        elif kind in "WP":
            addr, data, strobe, error = (int(x, 16) for x in f) if kind == "W" else (8, int(f[0], 16), 15, 0)
            if error or strobe != 15:
                left["errors of the bus"] += 1
            elif addr == 0:
                s["sp"] = data
            elif addr == 4:
                s["acc"] = data & 0xFFFF
            elif addr == 0x10:
                s["stuck"] = False
                left["clears of ERROR"] += 1
            elif addr == 8:
                c = (s["sp"], s["acc"], data)
                # what the vector itself expects in ERROR next, if it looks before anything can change it
                look = next((x for x in map(lines.__getitem__, range(n + 1, len(lines))) if x[0] in "PXIO" or x[0] == "W" and int(x[1], 16) in (8, 16) or x[0] == "R" and int(x[1], 16) == 16), [""])
                says = int(look[2], 16) if look[0] == "R" else None
                bad = s["stuck"] or refused(c, dim, s["weights"])
                if says is not None and bool(says) != bool(bad) and says != 0x10:
                    raise check_npu.Broken(f"{path.name}: command {c} refused: {bool(bad)}, but the vector expects ERROR {says:#x}")
                if bad or says == 0x10:
                    s["stuck"] = True
                    left["refused commands"] += 1
                else:
                    s["c"].append(c)
                    s["weights"] |= data & 3 == 2
                    s["need"][0] += (data >> 16) * (data & 3 == 1)
                    s["need"][1] += (data >> 16) * (data & 3 == 3) * (4 if data & 16 else 1)
            else:
                left["writes to other registers"] += 1
        elif kind in "IO":
            s[kind.lower()].append(int(f[0]))
            s["got"][kind == "O"] += int(f[0])
        elif kind in KINDS:
            left[KINDS[kind]] += 1
        else:
            raise check_npu.Broken(f"{path.name}: unknown operation {kind}")
        if s["need"] == s["got"]:
            s["step"] = len(s["c"]), len(s["i"]), len(s["o"])
        if s["c"] and s["need"] == s["got"] and (len(s["c"]) >= s["size"] or n + 1 == len(lines) or lines[n + 1][0] == "X" or lines[n + 1][0] == "Q"):
            s["jobs"].append((s["c"], s["i"], s["o"]))
            s["c"], s["i"], s["o"], s["size"], s["step"] = [], [], [], next(sizes), (0, 0, 0)
    end(s)
    return done


def pack(vectors, dims):
    """(the file /jobs, [{case: comparisons} of every array], {dim: what is left out}, {dim: Counter of what there is})"""
    image, tables, left, there, names = bytearray(4096), {}, {}, {}, []

    def put(data):
        image.extend(bytes(-len(image) % 64))
        image.extend(data)
        return len(image) - len(data)

    def pieces(beats, dim):
        """struct npu_piece with offsets from the start of the memory, one row between two pieces, and the bytes that it all needs"""
        at = [sum(beats[:k]) + k for k in range(len(beats))]
        return put(b"".join(struct.pack("<QII", a * dim, b, 0) for a, b in zip(at, beats))), (sum(beats) + len(beats)) * dim
    for dim in sorted(set(dims)):
        left[dim], there[dim], tables[dim] = collections.Counter(), collections.Counter(), []
        for p in sorted((vectors / f"d{dim}").glob("*.txt")):
            before = left[dim]["segments"]
            parts = segments(p, dim, left[dim])
            data, want = (p.with_suffix(x).read_bytes() for x in (".in.bin", ".out.bin"))
            if left[dim]["segments"] != before:  # then the place in the data is not known: the whole case is left out
                left[dim]["cases"] += 1
                continue
            if not parts:
                left[dim]["cases"] += 1
                continue
            data_at, want_at, checks, table = put(data), put(want), 0, []
            used = [0, 0]
            for jobs in parts:
                rows, most = [], [0, 0]
                for c, i, o in jobs:
                    n = there[dim]["jobs"]
                    i, o = [sum(i)] if i and n % 2 else i, [sum(o)] if o and n % 3 else o
                    (pi, ni), (po, no) = pieces(i, dim), pieces(o, dim)
                    rows.append(struct.pack("<8I", put(b"".join(struct.pack("<III", *x) for x in c)), len(c), pi, len(i), po, len(o), data_at + used[0], want_at + used[1]))
                    used = [used[0] + sum(i) * dim, used[1] + sum(o) * dim]
                    most = [max(most[0], ni), max(most[1], no)]
                    checks += sum(b + 1 for b in o) * dim  # and a row behind every piece, which has to stay as it was
                    there[dim].update({"jobs": 1, "commands": len(c), "jobs larger than the queue": len(c) > 12, "of them with one piece of input": len(c) > 12 and len(i) == 1, "jobs that keep the weights": next((not x[2] & 4 for x in c if x[2] & 3 == 2), False)})
                table.append(struct.pack("<4I", put(b"".join(rows)), len(rows), *most))
            if used != [len(data), len(want)]:
                raise check_npu.Broken(f"{p.stem}: {used} bytes of the streams are used, of {len(data)} and {len(want)}")
            tables[dim].append((p.stem, checks, struct.pack("<III", put(p.stem.encode() + b"\0"), put(b"".join(table)), len(table))))
    head = struct.pack("<I", len(dims))
    for i, dim in enumerate(dims):  # every array starts somewhere else, so that they do different things at the same time
        t = tables[dim]
        k = i * len(t) // len(dims)
        names.append({n: c for n, c, _ in t[k:] + t[:k]})
        head += struct.pack("<III", dim, put(b"".join(x for *_, x in t[k:] + t[:k])), len(t))
    image[:len(head)] = head
    return bytes(image), names, left, there


def cpio(files):
    """An archive of the format newc"""
    data = b""
    for ino, (name, body) in enumerate([*files.items(), ("TRAILER!!!", b"")], 1):
        head = [ino, 0o100755 if body else 0, 0, 0, 1, 0, len(body), 0, 0, 0, 0, len(name) + 1, 0]
        data += b"070701" + b"".join(b"%08X" % x for x in head) + name.encode() + b"\0"
        data += b"\0" * (-len(data) % 4) + body
        data += b"\0" * (-len(data) % 4)
    return data


def program(out, src=TEST, driver=module.SRC):
    tree = module.headers()
    r = subprocess.run([module.GCC, *CFLAGS, f"-I{driver}", *(f"-I{tree / d}" for d in ("include/uapi", "arch/riscv/include/uapi", "arch/riscv/include/generated/uapi")),
                        src / "start.S", src / "main.c", "-o", out], capture_output=True, text=True)
    if r.returncode:
        raise check_npu.Broken(f"build: {r.stderr[-1500:]}")
    return out


def altered(src, out, old, new):
    """npu.ko from the driver with one change"""
    shutil.copytree(src, out / "src")
    f = out / "src/npu.c"
    text = f.read_text()
    if text.count(old) != 1:
        raise check_npu.Broken(f"{old!r} is {text.count(old)} times in npu.c")
    f.write_text(text.replace(old, new))
    return module.module(out / "src", out).read_bytes()


def check(dims, vectors, files, more, trouble, says, talk=boot.talk):
    """(list of problems, evidence). talk: check_traffic.py has another machine"""
    image, names, left, there = pack(vectors, dims)
    with tempfile.TemporaryDirectory() as d:
        ramdisk = pathlib.Path(d) / "initrd"
        ramdisk.write_bytes(cpio({**files, "jobs": image}))
        text = talk([sys.executable, ROOT / "platform/linux.py", "--npu", ",".join(map(str, dims)), "--initrd", ramdisk,
                          "--append", "console=ttyS0 loglevel=5 panic=-1" + f" -- {trouble}" * bool(trouble), *more], [], TIMEOUT)
    got = {(int(u), n): v for u, n, v in re.findall(r"^CASE (\d+) (\S+) (.*)$", text, re.M)}
    units = re.findall(r"^UNIT (\d+) from (\d+) to (\d+)$", text, re.M)
    irqs = re.findall(r"^ *\d+: ([ \d]+?) +SiFive PLIC +(\d+) \w+ +(\w+)\.npu$", text, re.M)
    want = {(i, n): f"ok {c}" for i, d in enumerate(dims) for n, c in {"driver": DRIVER + 3 * d * d + 3 * bool(trouble), **names[i]}.items()}
    bad = re.findall(r"^broken: .*$", text, re.M) + [f"array {i} {n}: {got.get((i, n))}, not {want.get((i, n))}" for i, n in sorted({*got, *want}, key=lambda x: (x not in got, x)) if got.get((i, n)) != want.get((i, n))]
    kernel = re.findall(r"^\[ *\d+\.\d+\] (?!cpu\d+: rdtime lacks|reboot: |npu: loading out-of-tree module taints kernel|hrtimer: interrupt took \d+ ns)(.*)$", text.partition("] reboot: ")[0], re.M)  # what comes later is the end of the machine, see linux.py --qemu
    if says:
        i = next((i for i, x in enumerate(kernel) if re.fullmatch(rf"npu \w+\.npu: {says}", x)), None)
        bad += ["the kernel does not say what went wrong"] if i is None else []
        kernel = [x for k, x in enumerate(kernel) if k != i]
    bad += [f"kernel: {x}" for x in kernel]
    if "\nDONE\n" not in text or len(units) != len(dims) or max(int(u[1]) for u in units) >= min(int(u[2]) for u in units):
        bad.append("the arrays did not all run at the same time to the end")
    if sorted(int(s) for _, s, _ in irqs) != [16 + i for i in range(len(dims))] or not all(sum(map(int, n.split())) for n, *_ in irqs):
        bad.append(f"interrupts: {irqs}")
    bad += [f"DIM {d}: left out {dict(c)}, not {LEFT_OUT.get(d)}" for d, c in left.items() if c != LEFT_OUT.get(d)]
    return bad, "\n".join([text, *(f"DIM {d}: {dict(there[d])}, left out: {dict(c)}" for d, c in left.items())])


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--vectors", type=pathlib.Path)
    ap.add_argument("--only", nargs="*", choices=ITEMS)
    ap.add_argument("--machine")
    ap.add_argument("--modules")
    ap.add_argument("--driver", type=pathlib.Path, default=module.SRC)
    ap.add_argument("--test", type=pathlib.Path, default=TEST)
    a = ap.parse_args()
    a.driver, a.test = a.driver.resolve(), a.test.resolve()
    only = a.only or list(ITEMS)
    absent = [p for p in (".tools/qbox/COMMIT", ".tools/image/RELEASE", "build/platform/rv_npu.dylib", check_npu.CASES.relative_to(ROOT), *module.NEEDS) if not (ROOT / p).exists()]
    try:
        import numpy  # noqa: F401
    except ImportError:
        absent.append("numpy for this Python")
    if absent:
        return status.write("platform-driver", [status.item("tools", "NOT_RUN", reason=f"missing: {', '.join(map(str, absent))}")])
    more = [x for k in ("machine", "modules") if getattr(a, k) for x in (f"--{k}", getattr(a, k))]
    with tempfile.TemporaryDirectory() as d:
        work = pathlib.Path(d)
        try:
            files = {"init": program(work / "init", a.test).read_bytes(), "npu.ko": module.module(a.driver, work / "module").read_bytes()}
            special = {n: {**files, "npu.ko": altered(a.driver, work / n, *RECOVER[n][:2])} for n in RECOVER if n in only}
            if not a.vectors:
                check_npu.make_vectors(work)
        except (check_npu.Broken, module.Broken) as e:
            return status.write("platform-driver", [status.item("build", "FAIL", reason=str(e))])

        def one(name):
            try:
                dims, special_name = ITEMS[name]
                trouble, says = RECOVER[name][2:] if special_name else (0, None)
                bad, log = check(dims, a.vectors or work, special.get(name, files), [*more, "--ram", str(RAM.get(name, 1024))], trouble, says)
            except (check_npu.Broken, boot.Broken) as e:
                log = e.args[1] if len(e.args) > 1 else ""
                bad = [*re.findall(r"Kernel panic.*", log)[:1], e.args[0]]
            return status.item(name, "FAIL" if bad else "PASS", reason="; ".join(bad[:8]) + f" ({len(bad)} in all)" * (len(bad) > 8) or None, evidence=log)
        with ThreadPoolExecutor(3) as pool:
            result = list(pool.map(one, only))
    return status.write("platform-driver", result)


if __name__ == "__main__":
    sys.exit(main())
