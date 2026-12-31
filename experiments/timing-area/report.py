"""Trial B: turns the logs of run.sh into results.csv and prints it.

Usage: report.py DIR      DIR holds out/ and rtl/ (what was uploaded), and nl.txt (output of check.py netlist)

A run counts only if both tools ended well, all six stages are there, the logs have every number, the target period was missed
(else it could be shorter), and the parameters, the utilization, the number of ports, the SystemVerilog and the scripts are those
of its name; anything else is an error that names the run. A run that leaves the global router with overflow stays in the table,
but its period is not a result: the router takes detours then. Configurations without a run, or only with overflow, are listed.
"""
import csv, hashlib, pathlib, re, sys, tempfile

import blocks
import check

HERE = pathlib.Path(__file__).resolve().parent
FILES = ("synth.log", "synth.out", "flow.log", "synth.ys")
STAGES = ("placed", "design_repaired", "clock_tree", "timing_repaired", "global_routed", "without_wires")


def one(pattern, text, what, name):
    found = re.findall(pattern, text, re.M)
    if len(found) != 1:
        raise SystemExit(f"FAIL {name}: {len(found)} times {what}")
    return found[0]


def read(run, rtl):
    name, period, util = run.name.rsplit("_", 2)
    synth, out, flow, ys = ((run / f).read_text() for f in FILES)
    config = name.replace("_sync", "").replace("_flat", "")   # variants: synchronous reset, synthesis as one piece
    if config not in blocks.CONFIGS:
        raise SystemExit(f"FAIL {name}: no such configuration")
    block, p = blocks.CONFIGS[config]
    top = block + "_sync" * ("_sync" in name)
    if {k: int(v) for k, v in re.findall(r"-chparam (\w+) (\d+)", ys)} != p or f" -top {top} " not in ys or f" -D {period} " not in ys or (" -flatten " in ys) != ("_flat" in name):
        raise SystemExit(f"FAIL {name}: synth.ys has other parameters")
    ports = blocks.brief(block)
    p = {x["name"]: x["default"] for x in ports["parameters"]} | p
    if int(one(r"^Number of terminals: +(\d+)", flow, "number of ports", name)) != 2 + sum(check.width(x["width"], p) for x in ports["ports"]):   # 2 for the supply
        raise SystemExit(f"FAIL {name}: flow.log has another number of ports")
    sources = (rtl / f"{top}.sv").read_bytes() + (HERE / "flow.tcl").read_bytes() + (run / "abc.script").read_bytes()
    if one(r"^# sha256 (\w+)$", ys, "sha256", name) != hashlib.sha256(sources).hexdigest():
        raise SystemExit(f"FAIL {name}: made from other files")
    row = {"config": name, "period_ps": int(period), "util": int(util)}
    row["synth_um2"] = round(float(one(r"Chip area for module .*: ([\d.]+)", synth, "chip area", name)), 1)
    one(r"^DONE seconds", flow, "DONE", name)
    parts = re.split(r"^STAGE (\w+) seconds \d+$", flow, flags=re.M)
    if tuple(parts[1::2]) != STAGES:
        raise SystemExit(f"FAIL {name}: stages are {parts[1::2]}")
    part = dict(zip(STAGES, parts[2::2]))
    for stage, text in part.items():
        row[f"{stage}_ps"] = round(int(period) - float(one(r"\A\s*worst slack max (\S+)$", text, "worst slack", name)), 1)
    if row["timing_repaired_ps"] <= int(period) or row["global_routed_ps"] <= int(period):
        raise SystemExit(f"FAIL {name}: the target of {period} ps is met, take a shorter one")
    row["area_um2"] = float(one(r"^Design area ([\d.]+) um\^2", part["global_routed"], "area", name))
    row["utilization"] = int(one(r"^Design area .* (\d+)% utilization", part["global_routed"], "utilization", name))
    if abs(row["synth_um2"] * row["utilization"] / row["area_um2"] - int(util)) > 1:   # the floorplan was made for the area after synthesis
        raise SystemExit(f"FAIL {name}: the floorplan has another utilization")
    row["min_period_ps"] = float(one(r"^clk period_min = ([\d.]+)", part["global_routed"], "smallest period", name))
    if abs(row["min_period_ps"] - row["global_routed_ps"]) > 1:
        raise SystemExit(f"FAIL {name}: smallest period and worst slack disagree")
    row["wire_mm"] = round(int(one(r"^\[INFO GRT-0018\] Total wirelength: (\d+) um", part["timing_repaired"], "wire length", name)) / 1e3, 1)
    usage, *overflow = one(r"^Total +\d+ +\d+ +([\d.]+)% +(\d+) / +(\d+) / +(\d+)$", part["timing_repaired"], "congestion", name)
    row |= {"tracks_used_percent": float(usage), "overflow": int(overflow[2])}
    for f, what in ((out, "synth"), (flow, "flow")):
        seconds, kb = one(r"^TIME ([\d.]+) s, (\d+) KB", f, "TIME", name)
        row |= {f"{what}_s": round(float(seconds)), f"{what}_GB": round(int(kb) / 1e6, 1)}
    return row


def selftest(run, rtl, other):
    """Every damaged copy of a good run must be refused, and so must the logs of another run"""
    good = {f: (run / f).read_text() for f in (*FILES, "abc.script")}
    slack = one(r"^STAGE global_routed.*\nworst slack max (\S+)$", good["flow.log"], "worst slack", run.name)
    for what, f, old, new in (
            ("the run did not end", "flow.log", "\nDONE seconds", "\n"),
            ("a stage is missing", "flow.log", "STAGE clock_tree", "clock_tree"),
            ("no worst slack", "flow.log", f"\nworst slack max {slack}", "\n"),
            ("the slack is another one", "flow.log", f"\nworst slack max {slack}", "\nworst slack max 0.00"),
            ("another utilization", "flow.log", r"um\^2 \d+% utilization", "um^2 60% utilization"),
            ("the target is met", "flow.log", rf"worst slack max {slack}((?s:.*)\nclk period_min = )\S+", rf"worst slack max 5.00\g<1>{int(run.name.rsplit('_', 2)[1]) - 5}.00"),
            ("other parameters", "synth.ys", r"(-chparam \w+) \d+", r"\1 5"),
            ("other files", "synth.ys", "# sha256 .", "# sha256 x"),
            ("another flow", "abc.script", "&syn2", "&syn3"),
            ("the log of another run", "flow.log", r"(?s:.+)", (other / "flow.log").read_text().replace("\\", r"\\")),
            ("no time of the synthesis", "synth.out", "TIME", "time"),
            ("no area of the synthesis", "synth.log", "Chip area", "chip area")):
        text, n = re.subn(old, new, good[f], count=1 if f == "synth.ys" else 0)
        assert n, f"{what}: nothing to damage"
        with tempfile.TemporaryDirectory() as d:
            bad = pathlib.Path(d, run.name)
            bad.mkdir()
            for g, content in good.items():
                (bad / g).write_text(text if g == f else content)
            try:
                read(bad, rtl)
            except SystemExit as e:
                print(f"PASS refused: {what}: {e}")
            else:
                raise SystemExit(f"FAIL not refused: {what}")


if __name__ == "__main__":
    runs = sorted(p for p in pathlib.Path(sys.argv[1], "out").iterdir())
    rtl, checked = pathlib.Path(sys.argv[1], "rtl"), pathlib.Path(sys.argv[1], "nl.txt").read_text()
    rows = [read(r, rtl) for r in runs]
    selftest(runs[0], rtl, runs[-1])
    for r, run in zip(rows, runs):
        lines = re.findall(rf"^(PASS|FAIL) {run.name} ", checked, re.M)
        r["netlist"] = "NOT_RUN" if not lines else "FAIL" if "FAIL" in lines else "PASS"
    with (HERE / "results.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, rows[0], lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    for r in rows:
        print(" ".join(f"{k}={v}" for k, v in r.items()))
    missing = set(blocks.CONFIGS) - {r["config"] for r in rows}
    congested = set(blocks.CONFIGS) - missing - {r["config"] for r in rows if not r["overflow"]}
    print(f"{len(rows)} runs, {sum(r['overflow'] > 0 for r in rows)} with overflow; {len(blocks.CONFIGS)} configurations, only with overflow: {sorted(congested)}, missing: {sorted(missing)}")
    sys.exit(bool(missing) or any(r["netlist"] != "PASS" for r in rows))
