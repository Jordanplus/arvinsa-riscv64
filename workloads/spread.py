#!/usr/bin/env python3
"""replay-check: do five replays of a task give the same count? (D17, D32, docs/workloads.md section 2)

For every task of tasks.toml, from REPLAYS/<task>/seed-1 to seed-5, each the output of `vm.py replay` and the first valid one of its seed:
runs      all five are there and valid by their logs, with their own seed, the tape, image and plugin of this repository, at the level
          `server`, by the command of `vm.py replay` and no other setting; the shares are those of the count, and no two counts are the same file
user      (most - least) / mean of the user instructions of the container without those of the harness, the process of Node.js that
          is Pi, is at most 1 %
harness   the same of the harness and of both together. Only reported (D32): V8 compiles and collects garbage on threads of its own
kernel    most - least of the kernel share of the container is at most 2 points
Shows the spreads; the counts themselves are only in the evidence. Other directories of a task, such as void runs, are named.
Usage: spread.py [REPLAYS]
"""
import hashlib
import json
import pathlib
import re
import sys
import tomllib

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / d) for d in ("flow", "vp/count")]
import share  # noqa: E402
import status  # noqa: E402
import vm  # noqa: E402

SEEDS = range(1, 6)
USER, KERNEL = 0.01, 0.02  # frozen before the first count (D17); that the first is not for the harness was decided after the first three tasks (D32)
def settings(task, seed, level="server", control=None):
    """What run.json has to say: the tape, the image and the plugin are those of the repository"""
    image, tapes = (json.loads((HERE / f).read_text()) for f in ("image.json", "tapes.json"))
    return {"task": task, "clock": image["clock"], "sha256": image["sha256"], "seed": seed, "level": level, "tape": tapes["tapes"][task]["tape"],
            "count.c": vm.sha256(HERE.parent / "vp/count/count.c"), **({"control": control} if control else {}),
            **({"kvm": json.loads((HERE / "kvm.json").read_text())["sha256"]} if control == "kvm" else {})}


def groups(d):
    """The cgroups of the container and of the server, of the last replay in this boot"""
    return [int(x) for x in re.search(r"'CGROUPS': \[.*'(\d+) (\d+)'\]", (d / "verdict").read_text()).groups()]


def user(d):
    """User instructions in the container: of the harness, of all others"""
    rows, tree, *_ = share.read(d / "count")
    box = groups(d)[0]
    mine = [r for r in rows if r.phase == share.RUN and r.priv == share.U and r.kind != share.TIMER and box in share.line(tree, r.cgroup)]
    harness = {r.tgid for r in mine if r.comm == "node"}
    if len(harness) != 1:
        raise ValueError(f"{len(harness)} processes of Node.js, not 1: which is the harness?")
    return [sum(r.insns for r in mine if (r.tgid in harness) == x) for x in (True, False)]


def apart(v):
    return (max(v) - min(v)) / (sum(v) / len(v))


def usable(d, task, seed, level="server", control=None):
    """(what is wrong with this run, its shares) of a directory that vm.py replay wrote"""
    if not (d / "verdict").exists() or not (d / "shares.json").exists():
        return [f"no {d.name}, or it is void or not finished"], None
    run, shares, log, bad = json.loads((d / "run.json").read_text()), json.loads((d / "shares.json").read_text()), (d / "log").read_text(errors="replace"), []
    want = settings(task, seed, level, control)
    if run != want:
        bad.append(f"{d.name} has other settings: {sorted(x for x in {*run, *want} if run.get(x) != want.get(x))}")
    good, said = vm.judge(log, control)
    if not good or (d / "verdict").read_text() != f"valid: {said}\n":
        bad.append(f"{d.name} is not valid by its log")
    typed = re.findall(r"^root@ubuntu:~# (.*?)\r*$", log, re.M)
    if typed != [f"dmesg -n 1; {vm.command(task, control)}; echo; echo DO''NE; poweroff -ff"]:
        bad.append(f"{d.name} is by another command: {typed}")
    if bad:
        return bad, None
    try:
        if json.loads(json.dumps(share.shares(*share.read(d / "count"), *groups(d)))) != shares:
            bad.append(f"{d.name}: the shares are not those of the count")
        if control == "kvm" and not (shares["virtual machine of the container"]["VU-mode"] and shares["virtual machine of the container"]["VS-mode"]):
            bad.append(f"{d.name}: nothing ran in the virtual machine")
    except (share.Void, ValueError) as e:
        bad.append(f"{d.name}: {e}")
    return bad, shares


def look(task, where):
    bad, counts, files = [], [], []
    for n in SEEDS:
        d = where / f"seed-{n}"
        wrong, shares = usable(d, task, n)
        bad += wrong
        if wrong:
            continue
        files.append(hashlib.sha256((d / "count").read_bytes()).digest())
        box = shares["container"]
        try:
            harness, others = user(d)
        except (share.Void, ValueError) as e:
            bad.append(f"seed {n}: {e}")
            continue
        if harness + others != box["user"]:
            bad.append(f"seed {n}: {harness} + {others} user instructions, not {box['user']}")
        counts.append({**box, "user of the harness": harness, "user of the others": others})
    if len(set(files)) != len(files):
        bad.append("two seeds have the same count")
    unused = sorted(p.name for p in where.glob("*") if p.name not in {f"seed-{n}" for n in SEEDS})
    log = json.dumps({"settings": settings(task, "1 to 5"), "container": counts, "not used": unused}, indent=1)
    yield status.item(f"{task}.runs", "FAIL" if bad else "PASS", evidence=log, reason="; ".join(bad) or None, detected=f"not used: {unused}" if unused else None)
    if bad:
        for what in ("user", "kernel"):
            yield status.item(f"{task}.{what}", "NOT_RUN", reason="not all five runs can be used")
        return
    kernel = [c["kernel share"] for c in counts]
    for what, got, most, text in (("user", apart([c["user of the others"] for c in counts]), USER, "{:.3%}"), ("kernel", max(kernel) - min(kernel), KERNEL, "{:.3%} (points)")):
        said = text.format(got)
        yield status.item(f"{task}.{what}", "PASS" if got <= most else "FAIL", evidence=log, expected=f"<= {most:.0%}", detected=said, reason=None if got <= most else f"{said}, more than {most:.0%}")
    yield status.item(f"{task}.harness", "ADVISORY", evidence=log, reason=f"{apart([c['user of the harness'] for c in counts]):.3%}, with all others {apart([c['user'] for c in counts]):.3%}: only reported")


def main():
    where = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else HERE.parent / ".tools/workloads/replays"
    return status.write("replay-check", [i for t in tomllib.loads((HERE / "tasks.toml").read_text())["task"] for i in look(t, where / t)])


if __name__ == "__main__":
    sys.exit(main())
