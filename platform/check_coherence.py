#!/usr/bin/env python3
"""platform-coherence: is the software right for harts whose caches the NPU arrays do not see (docs/arch/coherence.md)?

The platform has no caches, so software that forgets to clean one gets the right data here. The plugin coherence.c remembers what the
harts have written and not cleaned, and what the arrays have written and nobody has invalidated, and reports every use of it.

rules    the plugin itself: a bare-metal program (coherence_test/) does every kind of load, store and cbo.* and both directions of the DMA, and
         says what has to be reported. The reports must be these, in this order, and the bytes of the DMA and the numbers of cbo.* too.
one-* to timeout
         the machines and jobs of platform-driver, where the driver has to clean and invalidate: no report. The data must also be right, by the
         rules of platform-driver, and the plugin must have seen every byte that the arrays move, every line that the harts have written for a job
         before it was cleaned, and every line of an output before it was invalidated: the numbers follow from the jobs.

llm-*    the runtime of the language model with one layer: no report, and the plugin must have seen every byte that the runtime says it moved.

A report means that some cache could do harm, not that a certain one would. What the plugin does not see is in coherence.c.

Usage: check_coherence.py [--only ITEM...] [--vectors DIR] [--modules DIR] [--driver DIR] [--test DIR] [--llm DIR] [--rules DIR]
"""
import argparse
import collections
import pathlib
import re
import struct
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / d) for d in ("flow", "spec", "vp/boot", "platform", "sw/npu")]
import boot  # noqa: E402
import check_driver  # noqa: E402
import check_model  # noqa: E402
import check_npu  # noqa: E402
import kmod as module  # noqa: E402
import status  # noqa: E402

RULES = ROOT / "platform/coherence_test"
CFLAGS = ("-march=rv64gcv_zicbom_zicboz_zicbop -mabi=lp64d -mcmodel=medany -mno-relax -O2 -fno-tree-vectorize -Wall -Wextra -Werror -ffreestanding "
          "-fno-tree-loop-distribute-patterns -nostdlib -static -Wl,--no-warn-rwx-segments").split()
CASES = 340  # in coherence_test/main.c; change it together with the program
TIMEOUT = 100


def plugin(modules, out, ram):
    """Arguments for run.py and linux.py. ram: MiB"""
    return ["--qemu=-plugin", f"--qemu={modules / 'coherence.dylib'},out={out},ram={ram << 20}"]


def read(out):
    """([(rule, line of the RAM, who)], {name: number}) of a file of the plugin"""
    text = out.read_text() if out.exists() else ""
    if not text.endswith("\nend\n"):
        raise check_npu.Broken(f"the plugin did not get to its end: {text[-200:]!r}")
    messages = {x for x in out.with_name(out.name + ".stderr").read_text().splitlines() if x != "libqbox: invalid use of qemu_plugin_get_hwaddr"}
    if messages:
        raise check_npu.Broken(f"stderr: {sorted(messages)[:3]}")
    rows = [x.split(maxsplit=2) for x in text.splitlines()[:-1]]
    totals = {name: int(n) for kind, name, n in rows if kind == "total"}
    reports = [r for r in rows if r[0] != "total"]
    if totals["errors"] or len(reports) != min(totals["reports"], 1000):
        raise check_npu.Broken(f"the plugin is not sure: {totals}")
    return reports, totals


def rules(work, src, modules):
    """(problems, evidence)"""
    elf, out = work / "rules.elf", work / "rules.txt"
    r = subprocess.run([ROOT / ".tools" / check_npu.check_spec.GCC, *CFLAGS, "-T", ROOT / "vp/isa_probe/link.ld", check_npu.SRC / "start.S", src / "main.c", "-o", elf],
                       capture_output=True, text=True)
    if r.returncode:
        raise check_npu.Broken(f"build: {r.stderr[-1500:]}")
    r = subprocess.run([sys.executable, ROOT / "platform/run.py", "--harts", "2", "--npu", "16", "--modules", modules, *plugin(modules, out, 128), elf],
                       capture_output=True, text=True, timeout=TIMEOUT)
    text, done, _ = r.stdout.partition("\nDONE\n")  # what comes after it is the access fault of linux.py's --qemu
    if r.returncode or not done:
        raise check_npu.Broken(f"the program did not get to its end: exit code {r.returncode}, {text[-300:]!r}")
    reports, totals = read(out)
    want, got = re.findall(r"^expect (\S+) (\w+)$", text, re.M), [(rule, line) for rule, line, _ in reports]
    want_all, got_all = len(want), totals["reports"]
    first = next((i for i, (a, b) in enumerate(zip(want, got)) if a != b), min(len(want), len(got)))
    bad = []
    if want[:1000] != got or want_all != got_all:
        bad.append(f"report {first} is {got[first] if first < len(got) else None}, not {want[first] if first < want_all else None}; {got_all} reports, not {want_all}")
    said = {n: int(v) for n, v in re.findall(r"^total (\S+) (\d+)$", text, re.M)}
    bad += [f"{n}: {totals[n]}, not {v}" for n, v in said.items() if totals[n] != v]
    if len(said) != 6 or not text.endswith(f"\ncases {CASES}"):
        bad.append(f"the program is another one: {text[-60:]!r}")
    return bad, "\n".join([text, *map(" ".join, reports), str(totals)])


def moved(vectors, dims, names, trouble):
    """[(least, most)] bytes that the arrays have to read and write: the streams of the cases, and the jobs of driver() in sw/npu/test"""
    sums = []
    for suffix, rows in ((".in.bin", 16), (".out.bin", 9)):  # rows: DIM of them, in the eight jobs that get done and the STORE alone
        n = sum((vectors / f"d{d}" / (c + suffix)).stat().st_size for d, cases in zip(dims, names) for c in cases) + sum(rows * d * d for d in dims)
        sums.append((n, n + bool(trouble) * 2 * dims[0] ** 2))  # the job that ends badly may get to its end or not
    return sums


def lines(image):
    """[inputs, outputs]: cache lines in the pieces of all jobs, from the file /jobs (the structures are in sw/npu/test/main.c)"""
    def table(form, at, n):
        return struct.iter_unpack(form, image[at:at + n * struct.calcsize(form)])
    sums = [0, 0]
    for dim, tests, n_tests in table("<III", 4, struct.unpack_from("<I", image)[0]):
        for _, segments, n_segments in table("<III", tests, n_tests):
            for jobs, n_jobs, _, _ in table("<4I", segments, n_segments):
                for _, _, pi, ni, po, no, _, _ in table("<8I", jobs, n_jobs):
                    for k, (at, n) in enumerate(((pi, ni), (po, no))):
                        sums[k] += len({x for offset, beats, _ in table("<QII", at, n) for x in range(offset // 64, (offset + beats * dim - 1) // 64 + 1)})
    return sums


def allocated(image):
    """Cache lines of all memory that the program gets from the driver, which cleans it once: for each segment of a test, and twice in driver()"""
    def pages(n):
        return -(-(n or 1) // 4096) * 64
    total = 0
    for dim, tests, n_tests in struct.iter_unpack("<III", image[4:4 + 12 * struct.unpack_from("<I", image)[0]]):
        for _, segments, n_segments in struct.iter_unpack("<III", image[tests:tests + 12 * n_tests]):
            total += sum(pages(i) + pages(o) for _, _, i, o in struct.iter_unpack("<4I", image[segments:segments + 16 * n_segments]))
        total += 2 * (pages(130 * dim * dim) + pages(17 * dim * dim))
    return total


def driver(name, vectors, files, work, modules):
    dims, special = check_driver.ITEMS[name]
    trouble, says = check_driver.RECOVER[name][2:] if special else (0, None)
    ram, out = check_driver.RAM.get(name, 1024), work / f"{name}.txt"
    bad, log = check_driver.check(dims, vectors, files, ["--modules", modules, "--ram", str(ram), *plugin(modules, out, ram)], trouble, says)
    reports, totals = read(out)
    count = collections.Counter(r[0] for r in reports)
    if reports:
        bad.append(f"{totals['reports']} reports; of the first {len(reports)}: {dict(count)}, first {' '.join(reports[0])}")
    image, names, *_ = check_driver.pack(vectors, dims)
    ins, outs = lines(image)
    square = [-(-d * d // 64) for d in dims]  # lines of one output of driver() in sw/npu/test; its input has two of these squares
    # driver() writes its input once, its second half again and the second half of its output; a half may begin inside a line. All memory comes cleared, and the driver cleans that.
    # The kernel flushes other memory that it has just cleared
    cleaned = ins + outs + sum(2 * -(-2 * d * d // 64) - d * d // 64 + -(-d * d // 64) - d * d // 2 // 64 for d in dims) + allocated(image) + totals["cbo.flush"]
    want = dict(zip(("npu-read-bytes", "npu-written-bytes"), moved(vectors, dims, names, trouble)))
    want["dirty-lines-cleaned"] = cleaned, cleaned
    want["stale-lines-invalidated"] = outs + 9 * sum(square), outs + 9 * sum(square) + bool(trouble) * square[0]
    for n, (least, most) in want.items():
        if not least <= totals[n] <= most:
            bad.append(f"{n}: {totals[n]}, not {least}" + f" to {most}" * (most != least))
    return bad, "\n".join([log, *map(" ".join, reports), str(totals)])


def llm(name, disk, files, prompt, work, modules):
    """The runtime of the language model with one layer: it says itself which beats need no cleaning. Whether its products are right is the matter
    of platform-llm; here it has to get to its end, and the plugin has to see every byte that it moves"""
    bits, dim, _, tokens = LLM[name]
    out, ramdisk = work / f"{name}.txt", work / f"{name}.initrd"
    ramdisk.write_bytes(check_driver.cpio({**files, "run": struct.pack(f"<5I{len(prompt)}I", check_model.NPU, tokens, len(prompt), 0, check_model.BATCH, *prompt)}))
    log = boot.talk([sys.executable, ROOT / "platform/linux.py", "--npu", str(dim), "--ram", "2048", "--disk", disk, "--initrd", ramdisk, "--append",
                     "console=ttyS0 loglevel=5 panic=-1 cma=512M", "--modules", modules, *plugin(modules, out, 2048)], [], 600)
    bad = [f"it did not run to the end: {log[-200:]!r}"] * (f"\nDONE {tokens}\n" not in log)
    reports, totals = read(out)
    if reports:
        bad.append(f"{totals['reports']} reports; of the first {len(reports)}: {dict(collections.Counter(r[0] for r in reports))}, first {' '.join(reports[0])}")
    for total, says in ("npu-read-bytes", "bytes to the array"), ("npu-written-bytes", "bytes from the array"):
        said = re.findall(rf"^{says} (\d+)$", log, re.M)
        if said != [str(totals[total])] or said == ["0"]:
            bad.append(f"{total}: {totals[total]}, the program says {said}")
    if totals["stale-lines-invalidated"] * 64 != totals["npu-written-bytes"]:
        bad.append(f"stale-lines-invalidated: {totals['stale-lines-invalidated']}, not a line for every 64 bytes written")
    return bad, "\n".join([log, *map(" ".join, reports), str(totals)])


# bits, DIM, tokens of the prompt, tokens to generate. The keys and values reach beyond one tile in both. In the first, single tokens become the last
# of a tile (position 31) and the first of the next: there an error by one in what the runtime keeps shows
LLM = {"llm-int8-16": (8, 16, 31, 3), "llm-int4-64": (4, 64, 145, 3)}
ITEMS = ["rules", *check_driver.ITEMS, *LLM]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only", nargs="*", choices=ITEMS)
    ap.add_argument("--vectors", type=pathlib.Path)
    ap.add_argument("--modules", type=pathlib.Path, default=ROOT / "build/platform")
    ap.add_argument("--driver", type=pathlib.Path, default=module.SRC)
    ap.add_argument("--test", type=pathlib.Path, default=check_driver.TEST)
    ap.add_argument("--llm", type=pathlib.Path, default=check_model.LLM)
    ap.add_argument("--rules", type=pathlib.Path, default=RULES)
    a = ap.parse_args()
    only = a.only or ITEMS
    models = [n for n in only if n in LLM]
    absent = [p for p in (".tools/qbox/COMMIT", ".tools/image/RELEASE", *[".tools/qwen3/REVISION"] * bool(models), "build/platform/rv_npu.dylib", "build/platform/coherence.dylib", check_npu.CASES.relative_to(ROOT), *module.NEEDS)
              if not (ROOT / p).exists()]
    for x in ("numpy", *["torch", "tokenizers", "safetensors"] * bool(models)):
        if subprocess.run([sys.executable, "-c", f"import {x}"], capture_output=True).returncode:
            absent.append(f"{x} for this Python")
    if absent:
        return status.write("platform-coherence", [status.item("tools", "NOT_RUN", reason=f"missing: {', '.join(map(str, absent))}")])
    with tempfile.TemporaryDirectory(dir=ROOT / "build") as d:
        work = pathlib.Path(d)
        try:
            files, special, disks, prompts = {}, {}, {}, {}
            if only != ["rules"]:
                files = {"init": check_driver.program(work / "init", a.test.resolve()).read_bytes(), "npu.ko": module.module(a.driver.resolve(), work / "module").read_bytes()}
                special = {n: {**files, "npu.ko": check_driver.altered(a.driver.resolve(), work / n, *check_driver.RECOVER[n][:2])} for n in check_driver.RECOVER if n in only}
                if not a.vectors and {*only} & {*check_driver.ITEMS}:
                    check_npu.make_vectors(work)
            if models:
                from tokenizers import Tokenizer
                tokenizer = Tokenizer.from_file(str(check_model.MODEL / "tokenizer.json"))
                runtime = {**files, "init": check_model.program(work / "llm", a.llm.resolve(), a.driver.resolve()).read_bytes()}
                for n in models:
                    disks[n], prompts[n] = work / f"{n}.bin", tokenizer.encode(check_model.LONG, add_special_tokens=False).ids[:LLM[n][2]]
                    r = subprocess.run([sys.executable, a.llm / "convert.py", check_model.MODEL, disks[n], "--bits", str(LLM[n][0]), "--layers", "1"], capture_output=True, text=True)
                    if r.returncode:
                        raise check_npu.Broken(f"convert.py: {r.stderr[-800:]}")
        except (check_npu.Broken, module.Broken) as e:
            return status.write("platform-coherence", [status.item("build", "FAIL", reason=str(e))])

        def one(name):
            try:
                if name in LLM:
                    bad, log = llm(name, disks[name], runtime, prompts[name], work, a.modules.resolve())
                elif name == "rules":
                    bad, log = rules(work, a.rules, a.modules.resolve())
                else:
                    bad, log = driver(name, a.vectors or work, special.get(name, files), work, a.modules.resolve())
            except (check_npu.Broken, boot.Broken, subprocess.TimeoutExpired) as e:
                bad, log = [str(e.args[0])], str(e.args[1]) if len(e.args) > 1 else ""
            return status.item(name, "FAIL" if bad else "PASS", reason="; ".join(bad[:8]) + f" ({len(bad)} in all)" * (len(bad) > 8) or None, evidence=log)
        with ThreadPoolExecutor(4) as pool:
            result = list(pool.map(one, only))
    return status.write("platform-coherence", result)


if __name__ == "__main__":
    sys.exit(main())
