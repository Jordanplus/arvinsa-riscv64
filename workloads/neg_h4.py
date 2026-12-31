#!/usr/bin/env python3
"""Negative tests of h4, with made-up runs and made-up shares: each rule of docs/workloads.md section 4 must decide when it alone is broken."""
import json
import os
import shutil
import subprocess
import sys

import h4
import neg_spread as made
import report
import spread
import vm

OUT = made.ROOT / "build/neg/h4"
A, B, C, D = made.TASKS


def shares(a, b=None, c=None, d=None):
    """Five seeds for every task"""
    return {t: x if isinstance(x, list) else [x] * 5 for t, x in zip(made.TASKS, (a, *(a if x is None else x for x in (b, c, d))))}


def one(*x):
    return dict(zip(made.TASKS, x * 4 if len(x) == 1 else x))


DECIDED = {  # name: (container, whole system, control, against the runs, what H4 must be)
    "all above": (shares(0.3), shares(0.3), one(0.3), [], "PASS"),
    "all below": (shares(0.1), shares(0.1), one(0.1), [], "FAIL"),
    "exactly 20 %": (shares(0.2), shares(0.2), one(0.2), [], "PASS"),
    "19.99 %": (shares(0.1999), shares(0.1999), one(0.1999), [], "FAIL"),
    "one task far above, the mean is not": (shares(0.5, 0.05, 0.05, 0.05), shares(0.1), one(0.1), [], "FAIL"),
    "three tasks below, the mean is not": (shares(0.6, 0.1, 0.1, 0.1), shares(0.3), one(0.3), [], "PASS"),
    "one seed below": (shares([0.19, 0.22, 0.22, 0.22, 0.22]), shares(0.3), one(0.3), [], "INCONCLUSIVE"),
    "one seed above": (shares([0.1, 0.1, 0.1, 0.1, 0.21]), shares(0.1), one(0.1), [], "INCONCLUSIVE"),
    "a seed below in one task only": (shares([0.19, 0.22, 0.22, 0.22, 0.22], 0.3, 0.3, 0.3), shares(0.3), one(0.3), [], "PASS"),
    "the whole system above": (shares(0.19), shares(0.21), one(0.19), [], "INCONCLUSIVE"),
    "the whole system below": (shares(0.21), shares(0.19), one(0.21), [], "INCONCLUSIVE"),
    "the whole system below in the mean, not in seed 1": (shares(0.21), shares([0.3, 0.17, 0.17, 0.17, 0.17]), one(0.21), [], "INCONCLUSIVE"),
    "the control above": (shares(0.19), shares(0.19), one(0.21), [], "INCONCLUSIVE"),
    "the control below": (shares(0.21), shares(0.21), one(0.19), [], "INCONCLUSIVE"),
    "the control below in one task, the mean is not": (shares(0.21), shares(0.21), one(0.1, 0.3, 0.3, 0.3), [], "PASS"),
    "the control above in one task, the mean is not": (shares(0.19), shares(0.19), one(0.3, 0.1, 0.1, 0.1), [], "FAIL"),
    **{f"no control for task {n}": (shares(0.3), shares(0.3), {**one(0.3), t: None}, [], "INCONCLUSIVE") for n, t in enumerate(made.TASKS, 1)},
    "replays too far apart": (shares(0.3), shares(0.3), one(0.3), ["x"], "INCONCLUSIVE"),
}
SEEDS, PAUSED = {t: [428_000 + 1000 * i + 100 * n for n in range(1, 6)] for i, t in enumerate(made.TASKS)}, {t: 500_000 + i for i, t in enumerate(made.TASKS)}  # kernel instructions


def control(d, t, **run):
    """The control of a task: seed 1, with the command and the settings of it"""
    r = d / "controls" / t / "pause"
    r.mkdir(parents=True)
    text = made.log(t, "pause", "PAUSE 0\n" + made.SAID)
    (r / "log").write_text(text)
    (r / "verdict").write_text(f"valid: {vm.judge(text, 'pause')[1]}\n")
    (r / "run.json").write_text(json.dumps({**spread.settings(t, 1, control="pause"), **run}))
    made.write(r, 9, kernel=PAUSED[t])


def again(**run):
    return lambda d: (shutil.rmtree(d / "controls" / B), control(d, B, **run))


def put(name, text):
    return lambda d: (d / "controls" / B / "pause" / name).write_text(text)


def give_up(d):
    shutil.rmtree(d / "controls" / C / "pause")
    (d / "controls" / C / "no-pause").write_text("three attempts were void: ...\n")


OPEN = ("NOT_RUN",) * 2, None
RUNS = {  # name: (change, status of the two items, H4 if there is one). The made-up runs have a share of 30 %
    "nothing": (lambda d: None, ("PASS", "PASS"), "PASS"),
    "a seed is missing": (lambda d: shutil.rmtree(d / "replays" / A / "seed-4"), *OPEN),
    "a control is missing": (lambda d: shutil.rmtree(d / "controls" / C), *OPEN),
    "a control is void": (lambda d: (put("verdict", "void: {}\n")(d), (d / "controls" / B / "pause/shares.json").unlink()), *OPEN),
    "a control that is not finished": (lambda d: (d / "controls" / B / "pause/shares.json").unlink(), *OPEN),
    "a control that cannot be had": (give_up, ("PASS", "PASS"), "INCONCLUSIVE"),
    "a normal run in place of a control": (lambda d: (shutil.rmtree(d / "controls" / B / "pause"), shutil.copytree(d / "replays" / B / "seed-1", d / "controls" / B / "pause")), *OPEN),
    "a control with the count of seed 1": (lambda d: [shutil.copy(d / "replays" / B / "seed-1" / f, d / "controls" / B / "pause") for f in ("count", "shares.json")], *OPEN),
    "a control with another tape": (again(tape="b"), *OPEN),
    "a control of another seed": (again(seed=2), *OPEN),
    "a control of another level": (again(level="candidate"), *OPEN),
    "a control of another task": (again(task=A), *OPEN),
    "another control": (again(control="warm"), *OPEN),
    "a control with one more setting": (again(cpu="x"), *OPEN),
    "a control by the normal command": (put("log", made.log(B, None, "PAUSE 0\n" + made.SAID)), *OPEN),
    "a control in which the harts have it": (put("log", made.log(B, "pause", "PAUSE 8\n" + made.SAID)), *OPEN),
    "a control that is called valid, but the harts have it": (lambda d: (put("log", x := made.log(B, "pause", "PAUSE 8\n" + made.SAID))(d), put("verdict", f"valid: {vm.judge(x, 'pause')[1]}\n")(d)), *OPEN),
    "a control with other shares than its count": (put("shares.json", "{}"), *OPEN),
    "a control with half a count": (put("count", "cgroup 1 0\n"), *OPEN),
    "user of the others 1.1 % apart": (lambda d: made.write(d / "replays" / D / "seed-3", 3, others=404_400), ("PASS", "PASS"), "INCONCLUSIVE"),
    "kernel share 3 points apart": (lambda d: made.write(d / "replays" / D / "seed-3", 3, kernel=500_000), ("PASS", "PASS"), "INCONCLUSIVE"),
    "19 % in the containers, 22 % in the whole system": (lambda d: [made.write(r, i, kernel=234_568, outside=50_000) for i, r in enumerate(sorted(d.glob("*/*/*")))], ("PASS", "PASS"), "INCONCLUSIVE"),
    "15 % in all runs": (lambda d: [made.write(r, i, kernel=176_470) for i, r in enumerate(sorted(d.glob("*/*/*")))], ("PASS", "PASS"), "FAIL"),
}


def main():
    shutil.rmtree(OUT, ignore_errors=True)
    n = 0
    for name, (*given, want) in DECIDED.items():
        got = h4.decide(*given)[0]
        n += got == want
        print(f"  {'PASS' if got == want else 'FAIL'}      decide: {name}{'' if got == want else f': {got}'}")
    for name, (change, want, result) in RUNS.items():
        d = OUT / name.replace(" ", "-").replace("%", "pc")
        made.base(d / "replays")
        for t in made.TASKS:
            control(d, t)
            for i, k in enumerate(SEEDS[t], 1):
                made.write(d / "replays" / t / f"seed-{i}", i, kernel=k)
        change(d)
        subprocess.run([sys.executable, made.ROOT / "flow/status.py", "run", "h4", "--", sys.executable, made.HERE / "h4.py", d / "replays", d / "controls"],
                       capture_output=True, env={**os.environ, "STATUS_DIR": str(d / "status")})
        items = json.loads((d / "status/h4.json").read_text())["items"]
        ok = tuple(i["status"] for i in items) == want
        if result:
            log = json.loads((d / "status/evidence/h4/verdict.log").read_text())
            ok = ok and items[-1]["detected"].startswith(f"H4 is {result}: ") and log["H4"] == result
        else:  # nobody may see a share yet
            ok = ok and not (d / "status/evidence").exists() and not any(x in (d / "status/h4.json").read_text() for x in ("0.3", "0.2", "%"))
        if name == "nothing":  # the right numbers in the right places: of the container, with the 77 + seed more of the whole system, of the control
            whole = {t: [json.loads((d / "replays" / t / f"seed-{i}/shares.json").read_text())["whole system"]["kernel share"] for i in range(1, 6)] for t in made.TASKS}
            ok = ok and log["container"] == {t: [k / (k + 1_000_000) for k in v] for t, v in SEEDS.items()} and log["whole system"] == whole != log["container"]
            ok = ok and log["control"] == {t: k / (k + 1_000_000) for t, k in PAUSED.items()}
        n += ok
        print(f"  {'PASS' if ok else 'FAIL'}      {name}{'' if ok else f': {items}'}")
    for name in ("nothing", "a seed is missing", "a control is void"):  # none of them has the other runs of a task
        d = OUT / name.replace(" ", "-")
        for full in (0, 1, 2):  # without them, without the virtual machine of the last task, with all
            if full:
                for t in made.TASKS if full == 1 else made.TASKS[-1:]:
                    for i in range(1, 2 if t == "fix-ocaml-gc" else 4):
                        if full == 2 or t != made.TASKS[-1]:
                            made.kvm(d / "controls" / t / f"kvm-{i}", t, i, inner=((4, 5000 + i), (5, 6000)))
            for t in made.TASKS * (full == 1):
                for x in report.ALSO:
                    how = {"level": "candidate"} if x == "candidate" else {"control": x}
                    r = d / "controls" / t / x
                    r.mkdir()
                    text = made.log(t, how.get("control"), made.SAID * (2 if x == "warm" else 1) + made.MEMORY * (x == "memory"))
                    (r / "log").write_text(text)
                    (r / "verdict").write_text(f"valid: {vm.judge(text, how.get('control'))[1]}\n")
                    (r / "run.json").write_text(json.dumps(spread.settings(t, 1, **how)))
                    made.write(r, 10, kernel=300_000)
            p = subprocess.run([sys.executable, made.HERE / "report.py", d / "out.json", d / "replays", d / "controls"], capture_output=True, text=True)
            want = full == 2 and name == "nothing"
            ok = (p.returncode == 0) == want == (d / "out.json").exists() and (want or p.stderr.startswith("not yet: ") and "%" not in p.stdout + p.stderr)
            if ok and want:
                x = json.loads((d / "out.json").read_text())["tasks"][A]
                k = SEEDS[A]
                ok = x["five seeds"]["container/kernel"] == {"mean": sum(k) / 5, "spread": (k[4] - k[0]) / (sum(k) / 5)} and x["memory"] == json.loads(made.MEMORY[7:]) and x["warm"]["container/kernel"] == 300_000
                y = json.loads((d / "out.json").read_text())["tasks"][D]["kvm"]
                ok = ok and y["seeds"] == 3 and y["virtual machine of the container/VU-mode"] == {"mean": 5002, "spread": 2 / 5002} and not any("kernel share" in a for a in y)
            n += ok
            print(f"  {'PASS' if ok else 'FAIL'}      report: {name}, {('no other runs', 'one task without its virtual machine', 'all other runs')[full]}{'' if ok else f': {p.stdout}{p.stderr}'}")
    whole = len(DECIDED) + len(RUNS) + 9
    print(f"neg-h4: {n}/{whole} PASS")
    return n != whole


if __name__ == "__main__":
    sys.exit(main())
