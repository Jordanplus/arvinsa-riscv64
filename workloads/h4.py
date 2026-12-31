#!/usr/bin/env python3
"""h4: is at least 20 % of what the agent's container retires kernel code? (docs/workloads.md section 4, written before any share was seen)

data     the five replays of every task are there and usable (spread.py), and so is the control in which waiting costs more (D20). A void
         control has to be made again like any other run; if none can be had (D20'), a person says why in CONTROLS/<task>/no-pause
verdict  H4 is PASS, FAIL or INCONCLUSIVE. This item is PASS if one of the three could be found; it is NOT_RUN as long as a run is missing,
         and then no share is shown
The share of a task is the mean of its five seeds, and that of H4 the mean of the tasks. INCONCLUSIVE if the replays are too far apart, or if
the result would be the other one with a single seed, with the whole system, or with the control, or if a task has no valid control (D20').
Usage: h4.py [REPLAYS CONTROLS]
"""
import json
import pathlib
import sys
import tomllib

import spread
import status

LIMIT = 0.20  # D15


def mean(v):
    return sum(v) / len(v)


def decide(box, whole, control, apart):
    """box, whole: {task: [share of each seed]}; control: {task: share, None if there is no valid run}; apart: what spread.py says against the runs"""
    first = mean([mean(v) for v in box.values()]) >= LIMIT
    why = list(apart)
    for n, seed in enumerate(zip(*box.values()), 1):
        if (mean(seed) >= LIMIT) != first:
            why.append(f"with seed {n} alone the mean is {mean(seed):.2%}")
    if ((other := mean([mean(v) for v in whole.values()])) >= LIMIT) != first:
        why.append(f"for the whole system the mean is {other:.2%}")
    if missing := [t for t, x in control.items() if x is None]:
        why.append(f"no valid control for {', '.join(missing)}")
    elif (mean(control.values()) >= LIMIT) != first:
        why.append(f"with the control the mean is {mean(control.values()):.2%}")
    return "INCONCLUSIVE" if why else "PASS" if first else "FAIL", why


def places(args):
    store = spread.HERE.parent / ".tools/workloads"
    return map(pathlib.Path, args) if args else (store / "replays", store / "controls")


def gather(replays, controls):
    """(what is missing or cannot be used, then what decide() takes)"""
    missing, apart, box, whole, control = [], [], {}, {}, {}
    for t in tomllib.loads((spread.HERE / "tasks.toml").read_text())["task"]:
        for i in spread.look(t, replays / t):
            if i["status"] == "FAIL":
                (missing if i["id"] == f"{t}.runs" else apart).append(f"{i['id']}: {i['reason']}")
        d = controls / t / "pause"
        wrong, shares = spread.usable(d, t, 1, control="pause")
        if (controls / t / "no-pause").exists():
            control[t] = None
        elif wrong:
            missing += [f"{t}: {x}" for x in wrong]
        else:
            seed = replays / t / "seed-1/count"
            if seed.exists() and seed.read_bytes() == (d / "count").read_bytes():
                missing.append(f"{t}: the control has the count of seed 1")
            control[t] = shares["container"]["kernel share"]
        if not missing:
            five = [json.loads((replays / t / f"seed-{n}/shares.json").read_text()) for n in spread.SEEDS]
            box[t], whole[t] = ([x[k]["kernel share"] for x in five] for k in ("container", "whole system"))
    return missing, box, whole, control, apart


def main():
    missing, box, whole, control, apart = gather(*places(sys.argv[1:]))
    if missing:
        return status.write("h4", [status.item("data", "NOT_RUN", reason="; ".join(missing)), status.item("verdict", "NOT_RUN", reason="a run is missing")])
    said, why = decide(box, whole, control, apart)
    log = json.dumps({"H4": said, "why": why, "container": box, "whole system": whole, "control": control}, indent=1)
    text = f"H4 is {said}: {mean([mean(v) for v in box.values()]):.2%} of the container, {mean([mean(v) for v in whole.values()]):.2%} of the whole system" + "".join(f"; {x}" for x in why)
    return status.write("h4", [status.item("data", "PASS", evidence=log), status.item("verdict", "PASS", evidence=log, expected=f">= {LIMIT:.0%}", detected=text)])


if __name__ == "__main__":
    sys.exit(main())
