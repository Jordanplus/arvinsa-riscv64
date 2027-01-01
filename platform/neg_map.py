#!/usr/bin/env python3
"""Negative tests of platform-map: change the document or the machine in one place. Exactly the items that are named must FAIL, and the
first of them for the reason that is named."""
import json
import os
import pathlib
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "build/neg/platform-map"
FILES = {"--doc": ROOT / "docs/arch/platform.md", "--machine": ROOT / "platform/machine.lua", "--linux": ROOT / "platform/linux.py"}
UART, UART_ROW = "mem = at(0x10000000, 0x100)", "| `0x10000000` | `0x100` | `uart_0` | 10 | 一律 | 有 |"
CASES = [  # name, items that FAIL, words of the first reason, (file, old, new)...
    ("an address in the document", ["map"], "plic_0 0xc100000 0x600000 None in the document", ("--doc", "| `0xc000000` |", "| `0xc100000` |")),
    ("a size in the document", ["map"], "exiter_0", ("--doc", "| `0x100000` | `0x1000` |", "| `0x100000` | `0x2000` |")),
    ("a PLIC source in the document", ["map"], "disk_0", ("--doc", "`disk_0` | 1 |", "`disk_0` | 3 |")),
    ("the step between the arrays", ["map"], "npu_1", ("--doc", "i × `0x10000`", "i × `0x20000`")),
    ("a device is not in the document", ["map", "linux"], "uart_0 missing in the document", ("--doc", UART_ROW, "| UART | — | — | — | — | — |")),
    ("a device that the machine does not have", ["map"], "rtc_0 0x101000 0x1000 11 in the document, missing in the machine", ("--doc", UART_ROW, UART_ROW + " |\n| `0x101000` | `0x1000` | `rtc_0` | 11 | 一律 | 沒有 |")),
    ("the disk is always there", ["map"], "disk_0", ("--doc", "`disk_0` | 1 | 有磁碟", "`disk_0` | 1 | 一律")),
    ("the second disk is always there", ["map"], "disk_1", ("--doc", "`disk_1` | 3 | 有第二個磁碟", "`disk_1` | 3 | 一律")),
    ("the second disk comes with the first", ["map"], "disk_1", ("--doc", "`disk_1` | 3 | 有第二個磁碟", "`disk_1` | 3 | 有磁碟")),
    ("the machine has the second disk in another slot", ["map", "linux"], "disk_1", ("--machine", "slots, disks = { 1, 3 }, 0", "slots, disks = { 1, 4 }, 0")),
    ("the device tree does not have the second disk", ["linux"], "disk_1: Linux sees it by the table, but it is not in the device tree", ("--linux", "1000[123]000", "1000[12]000")),
    ("Linux sees the ROM", ["linux"], "rom_0", ("--doc", "`rom_0` | — | 一律 | 沒有", "`rom_0` | — | 一律 | 有")),
    ("Linux does not see the UART", ["linux"], "serial@10000000", ("--doc", UART_ROW, UART_ROW.replace("| 有 |", "| 沒有 |"))),
    ("more arrays than the PLIC has sources", ["overlap"], "PLIC source 96 does not exist", ("--doc", "最多 80 個陣列", "最多 81 個陣列")),
    ("fewer arrays than there is room for", ["overlap"], "one more would fit", ("--doc", "最多 80 個陣列", "最多 40 個陣列")),
    ("all arrays have the same PLIC source in the document", ["map", "overlap", "linux"], "only one of address and PLIC source depends on i", ("--doc", "| 16 + i |", "| 16 |")),
    ("a row that cannot be read", ["map", "overlap", "linux"], "rows with an address in the document, but", ("--doc", UART_ROW, UART_ROW + " |\n| `0x101000` | `0x1000` | `rtc_0` | 11、12 | 一律 | 沒有 |")),
    ("what is loaded is twice in the table", ["load"], "twice", ("--doc", "| `0x90000000` | `INITRD` |", "| `0x91000000` | `INITRD` | x |\n| `0x90000000` | `INITRD` |")),
    ("the address of the kernel", ["load"], "KERNEL", ("--doc", "| `0x80200000` | `KERNEL`", "| `0x80400000` | `KERNEL`")),
    ("a row of the load table is gone", ["load"], "DTB", ("--doc", "| `0x8fe00000` | `DTB` |", "| | |")),
    ("the machine moves the UART", ["map", "linux"], "uart_0", ("--machine", UART, "mem = at(0x10000100, 0x100)")),
    ("the machine and the document move the UART", ["linux"], "serial@10000000", ("--machine", UART, "mem = at(0x10000100, 0x100)"),
     ("--doc", "| `0x10000000` | `0x100` |", "| `0x10000100` | `0x100` |")),
    ("the machine and the document change its source", ["linux"], "serial@10000000", ("--machine", "irq_in_10", "irq_in_11"), ("--doc", "`uart_0` | 10 |", "`uart_0` | 11 |")),
    ("the machine has one more device", ["map"], "keep_alive_0 missing in the document", ("--machine", 'moduletype = "keep_alive"', 'moduletype = "keep_alive", mem = at(0x101000, 0x1000)')),
    ("only the fifth array is somewhere else", ["map", "linux"], "npu_4", ("--machine", "at(0x11000000 + arrays * 0x10000", "at((arrays == 4 and 0x12000000 or 0x11000000) + arrays * 0x10000")),
    ("a device inside another one", ["map"], "keep_alive_0 missing in the document", ("--machine", 'moduletype = "keep_alive"', 'moduletype = "Container", x = { mem = at(0x101000, 0x1000) }')),
    ("the arrays overlap", ["map", "overlap", "linux"], "npu_1", ("--machine", "arrays * 0x10000", "arrays * 0x1000")),
    ("the arrays share a PLIC source", ["map", "overlap", "linux"], "npu_1", ("--machine", '"&plic_0.irq_in_" .. 16 + arrays', '"&plic_0.irq_in_16"')),
    ("the PLIC has fewer sources", ["overlap", "linux"], "does not exist", ("--machine", "num_sources = 96", "num_sources = 64")),
    ("Linux does not see the arrays", ["linux"], "npu@11000000", ("--doc", "| 16 + i | 有 NPU | 有 |", "| 16 + i | 有 NPU | 沒有 |")),
    ("the device tree has the arrays somewhere else", ["linux"], "npu@11020000", ("--linux", "0x11000000, 0x10000, 0x2000, 16", "0x11000000, 0x20000, 0x2000, 16")),
    ("the device tree has other PLIC sources for them", ["linux"], "npu@11000000", ("--linux", "0x11000000, 0x10000, 0x2000, 16", "0x11000000, 0x10000, 0x2000, 17")),
    ("the device tree calls the arrays coherent", ["linux"], "without dma-noncoherent", ("--linux", "\\t\\t\\tdma-noncoherent;\\n", "")),
    ("the PLIC has only contexts of M-mode", ["linux"], "contexts", ("--machine", '("MS,"):rep(harts)', '("M,"):rep(harts)')),
]


def run(i, changes):
    d = OUT / str(i)
    d.mkdir()
    args = []
    for option, old, new in changes:
        text = FILES[option].read_text()
        assert text.count(old) == 1, (i, old, text.count(old))
        (d / FILES[option].name).write_text(text.replace(old, new))
        args += [option, d / FILES[option].name]
    subprocess.run([sys.executable, ROOT / "flow/status.py", "run", "platform-map", "--", sys.executable, ROOT / "platform/check_map.py", *args],
                   capture_output=True, env={**os.environ, "STATUS_DIR": str(d.relative_to(ROOT))})
    return {x["id"]: (x["status"], x["reason"] or "") for x in json.loads((d / "platform-map.json").read_text())["items"]}


def main():
    shutil.rmtree(OUT, ignore_errors=True)
    OUT.mkdir(parents=True)
    with ThreadPoolExecutor(6) as pool:
        base, *results = pool.map(lambda x: run(*x), enumerate([()] + [c[3:] for c in CASES]))
    if [s for s, _ in base.values()] != ["PASS"] * 4:
        print(f"baseline is not PASS: {base}")
        return 1
    failed = 0
    for (name, want, words, *_), got in zip(CASES, results):
        red = [n for n, (s, _) in got.items() if s != "PASS"]
        ok = red == want and got[want[0]][0] == "FAIL" and words in got[want[0]][1]
        failed += not ok
        print(f"  {'PASS' if ok else 'FAIL'}  {name}: {', '.join(red)}: {got[red[0]][1][:110 if ok else 500] if red else 'nothing is red'}")
    print(f"neg-platform-map: {len(CASES) - failed}/{len(CASES)} PASS")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
