#!/usr/bin/env python3
"""The numbers of P1-7, for docs/analysis: every number of share.py for every task. Says nothing until all runs are there, like h4.py.

five seeds  mean, and spread: (most - least) / mean. For the two kernel shares it is most - least (docs/workloads.md section 2)
seed 1, and of the runs with seed 1 only: pause (D20), warm (D21), candidate: the numbers themselves
memory      of the container (H5), from memory.py. The counts of that run are not for use, and are not here
kvm         mean and spread as above, over seeds 1 to 3 (D34; of fix-ocaml-gc only seed 1): the parts of section 4 for the processes that run
            the virtual machine, its exits (stops), and the exceptions by cause. Other numbers of share.py mean nothing for such a run
Usage: report.py OUT [REPLAYS CONTROLS]
"""
import json
import pathlib
import re
import sys
import tomllib

import h4
import spread

ALSO = "warm", "candidate", "memory"
KVM = "virtual machine of the container", "exceptions of the container"


def flat(x, name=""):
    """{path: number}"""
    if isinstance(x, (dict, list)):
        return {k: v for a, b in (x.items() if isinstance(x, dict) else enumerate(x)) for k, v in flat(b, f"{name}/{a}" if name else str(a)).items()}
    return {name: x}


def seeds(runs):
    """{path: mean and spread} of the numbers of several seeds. One that a seed does not have, such as a system call, is 0 there"""
    table = {}
    for k in sorted({k for x in runs for k in x}):
        v = [x.get(k, 0) for x in runs]
        table[k] = {"mean": h4.mean(v), "spread": max(v) - min(v) if k.endswith("kernel share") else spread.apart(v) if any(v) else 0}
    return table


def main():
    out = pathlib.Path(sys.argv[1])
    replays, controls = h4.places(sys.argv[2:])
    missing, tasks = h4.gather(replays, controls)[0], {}
    for t in tomllib.loads((spread.HERE / "tasks.toml").read_text())["task"]:
        runs = {}
        for x in ALSO:
            wrong, runs[x] = spread.usable(controls / t / x, t, 1, **({"level": "candidate"} if x == "candidate" else {"control": x}))
            missing += [f"{t}: {w}" for w in wrong]
        inner = []
        for n in (1,) if t == "fix-ocaml-gc" else (1, 2, 3):
            wrong, x = spread.usable(controls / t / f"kvm-{n}", t, n, control="kvm")
            missing += [f"{t}: {w}" for w in wrong]
            inner.append(x and flat({k: x[k] for k in KVM}))
        if missing:
            continue
        five = [flat(json.loads((replays / t / f"seed-{n}/shares.json").read_text())) for n in spread.SEEDS]
        pause = controls / t / "pause/shares.json"
        tasks[t] = {"five seeds": seeds(five), "seed 1": five[0], "pause": flat(json.loads(pause.read_text())) if pause.exists() else None,
                    **{x: flat(runs[x]) for x in ALSO if x != "memory"}, "memory": json.loads(re.search(r"(?m)^MEMORY (.*)$", (controls / t / "memory/log").read_text())[1]),
                    "kvm": {"seeds": len(inner), **seeds(inner)}}
    if missing:
        sys.exit(f"not yet: {'; '.join(missing)}")
    out.write_text(json.dumps({"what": __doc__.split("\n\n")[1].split("\nUsage")[0], "tasks": tasks}, indent=1) + "\n")
    print(out)


if __name__ == "__main__":
    main()
