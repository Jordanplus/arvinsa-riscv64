#!/usr/bin/env python3
"""Trial B, on this machine: are the three blocks right? Every size is linted and simulated against its model; then each error of
injections.json is put into the SystemVerilog, and the simulation must fail.

Usage: check.py [DIR]                        keeps everything in DIR
       check.py netlist DIR RUN...            simulates the routed netlist (function.v.gz) in directories of run.sh instead
"""
import gzip
import json
import os
import pathlib
import random
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

import blocks

CYCLES = {"int_regfile": 1500, "issue_queue": 20000, "load_store_queue": 1500}   # with 1500, the issue queue missed a quarter of the stuck-at faults


def sh(*cmd, cwd=None):
    r = subprocess.run([str(x) for x in cmd], capture_output=True, text=True, timeout=1800, cwd=cwd, env=os.environ | {"PYTHONDONTWRITEBYTECODE": "1"})
    return r.returncode, r.stdout + r.stderr


def width(expression, p):
    p = p | {"ADDR_WIDTH": (p.get("Depth", 2) - 1).bit_length(), "IDX_WIDTH": (p.get("Entries", 2) - 1).bit_length(),
             "LQ_IDX": (p.get("LqEntries", 2) - 1).bit_length(), "SQ_IDX": (p.get("SqEntries", 2) - 1).bit_length()}
    return expression if isinstance(expression, int) else eval(expression, {}, p)


def values(number, bits, n):
    """The n equal parts of a port, the lowest first"""
    return [number >> bits // n * k & (1 << bits // n) - 1 for k in range(n)]


def simulate(d, block, p, vector, text, netlist=False):
    """The first difference between the SystemVerilog and the model, or None. A netlist has no parameters"""
    d.mkdir(parents=True, exist_ok=True)
    b = blocks.brief(block)
    p = {x["name"]: x["default"] for x in b["parameters"]} | p
    ports = {k: [(x["name"], width(x["width"], p)) for x in b["ports"] if x["direction"] == k and x["name"] not in ("clk_i", "rst_n_i")]
             for k in ("input", "output")}
    bits = {k: sum(w for _, w in v) for k, v in ports.items()}
    steps = list(blocks.load(blocks.HERE / block / "model.py").VECTORS[vector](p, CYCLES[block], random.Random(1)))
    with open(d / "in.hex", "w") as f:
        for i, _ in steps:
            word = 0
            for name, w in ports["input"]:
                assert w % len(i[name]) == 0, name
                part = w // len(i[name])
                number = 0
                for k, v in enumerate(i[name]):
                    assert 0 <= v < 1 << part, (name, v)
                    number |= v << part * k
                word = word << w | number
            print(f"{word:x}", file=f)
    (d / f"{block}.sv").write_text(text)
    (d / "tb.sv").write_text(f"""`timescale 1ns / 1ps
module tb;
  logic clk = 0, rst_n = 0;
  logic [{bits["input"] - 1}:0] in, all[{len(steps)}];
  logic [{bits["output"] - 1}:0] out;
  {block} {"" if netlist else f"#({', '.join(f'.{k}({v})' for k, v in p.items())})"} dut (.clk_i(clk), .rst_n_i(rst_n),
    .{", .".join(f"{n}({v}[{hi}:{hi - w + 1}])" for v, k in (("in", "input"), ("out", "output"))
                 for (n, w), hi in zip(ports[k], [bits[k] - 1 - sum(w for _, w in ports[k][:j]) for j in range(len(ports[k]))]))});
  always #5 clk = !clk;
  initial begin
    $readmemh("in.hex", all);
    in = 0;
    repeat (3) @(negedge clk);
    rst_n = 1;
    foreach (all[t]) begin
      in = all[t];
      #1 $display("O %h", out);
      @(negedge clk);
    end
    $finish;
  end
endmodule
""")
    rc, out = sh("verilator", "--binary", "--timing", *(("--output-split", 20000, "-j", 4, "-CFLAGS", "-O0") if netlist else ("-O3", "-CFLAGS", "-O1")), "-Wno-fatal", "-Wno-lint", "--top", "tb", "tb.sv", f"{block}.sv", "-o", "sim", cwd=d)
    if rc:
        return "does not compile: " + out[-300:]
    rc, out = sh(d / "obj_dir/sim", cwd=d)
    rows = re.findall(r"^O (\w+)$", out, re.M)
    if rc or len(rows) != len(steps):
        return f"exit code {rc}, {len(rows)} cycles: {out[-200:]}"
    for t, (row, (_, want)) in enumerate(zip(rows, steps)):
        number, hi = int(row, 16), bits["output"]
        for name, w in ports["output"]:
            hi -= w
            if name in want:
                got = values(number >> hi & (1 << w) - 1, w, len(want[name]))
                for k, (g, x) in enumerate(zip(got, want[name])):
                    if x is not None and g != x:
                        return f"cycle {t} {name}[{k}]: {g:x}, the model has {x:x}"
    return None


def netlists(d, runs):
    """Every netlist must pass, and must fail after one of its flip-flops got the inverse of its data"""
    ok = True
    for run in map(pathlib.Path, runs):
        name = run.name
        block, p = blocks.CONFIGS[name.rsplit("_", 2)[0].replace("_sync", "").replace("_flat", "")]
        text = gzip.decompress((run / "function.v.gz").read_bytes()).decode().replace(f"{block}_sync", block)
        flops = list(re.finditer(r"^( +\S+ +<= )(.+);$", text, re.M))
        m = flops[len(flops) // 2]
        broken = text[:m.start()] + f"{m[1]}~({m[2]});" + text[m.end():]
        for vector in blocks.load(blocks.HERE / block / "model.py").VECTORS:
            r = simulate(d / f"{name}_{vector}", block, p, vector, text, True)
            print("FAIL" if r else "PASS", name, vector, r or "", flush=True)
            ok &= r is None
        r = simulate(d / f"{name}_broken", block, p, next(iter(blocks.load(blocks.HERE / block / "model.py").VECTORS)), broken, True)
        ok &= bool(r) and r.startswith("cycle ")
        print("PASS" if r and r.startswith("cycle ") else "FAIL", name, "with an error in one flip-flop:", r, flush=True)
    return not ok


def main():
    if sys.argv[1:2] == ["netlist"]:
        return netlists(pathlib.Path(sys.argv[2]).resolve(), sys.argv[3:])
    bad, total = [], 0
    with tempfile.TemporaryDirectory() as t, ThreadPoolExecutor(5) as pool:
        d = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else t).resolve()
        text = {b: blocks.generate(b) for b in blocks.BLOCKS}
        rtl = d / "rtl"
        rtl.mkdir(parents=True, exist_ok=True)
        for b in text:
            (rtl / f"{b}.sv").write_text(text[b])
        jobs = {}
        for tool in ("synth/synth_subset.py", "naming/naming_check.py"):
            jobs[tool] = pool.submit(lambda tool=tool: sh(blocks.KIT / "../../../.venv/bin/python", blocks.KIT / "scripts" / tool, rtl, "--out-dir", d / "reports"))
        for name, (block, p) in blocks.CONFIGS.items():
            jobs[f"lint {name}"] = pool.submit(lambda b=block, p=p: sh("verilator", "--lint-only", "-Wall", "-Wno-DECLFILENAME", "--replication-limit", 1 << 20, *(f"-G{k}={v}" for k, v in p.items()), rtl / f"{b}.sv"))
        for name, (block, p) in blocks.CONFIGS.items():
            for vector in blocks.load(blocks.HERE / block / "model.py").VECTORS:
                jobs[f"{name} {vector}"] = pool.submit(simulate, d / f"{name}_{vector}", block, p, vector, text[block])
        errors = {}
        for block in blocks.BLOCKS:
            vectors = blocks.load(blocks.HERE / block / "model.py").VECTORS
            p = next(p for b, p in blocks.CONFIGS.values() if b == block)
            for e in json.loads((blocks.HERE / block / "injections.json").read_text()):
                assert text[block].count(e["find"]) == 1, (block, e["find"], text[block].count(e["find"]))
                broken = text[block].replace(e["find"], e["replace"])
                name = f"injected {block}: {e['why']}"
                errors[name] = pool.submit(lambda b=block, p=p, x=broken, n=len(errors), vs=tuple(vectors):
                                           next((r for v in vs if (r := simulate(d / f"injected{n}_{v}", b, p, v, x))), None))
        for name, job in (jobs | errors).items():
            r = job.result()
            if name in errors:
                ok, r = bool(r) and r.startswith("cycle "), r
            elif isinstance(r, tuple):
                ok, r = r[0] == 0 and "%Warning" not in r[1], "" if r[0] == 0 else r[1][-600:]
            else:
                ok = r is None
            total += 1
            bad += [name] * (not ok)
            print("PASS" if ok else "FAIL", name + (f": {r}" if r else ""), flush=True)
    print(f"{total - len(bad)}/{total}")
    return bool(bad)


if __name__ == "__main__":
    sys.exit(main())
