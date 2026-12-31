#!/usr/bin/env python3
"""share: the two kernel shares of docs/workloads.md section 4, and the numbers that are only reported, from the output of count.c.

The guest marks three points: phase 1 begins before the container is made, phase 2 when the harness has ended, phase 3 when the
sync after it is done. The share of the container is that of phase 1, the share of the whole system that of phases 1 and 2.
A run that docs/workloads.md section 2 calls void has no shares; whether the agent took the recorded steps is not known here.

Usage: share.py OUTPUT CONTAINER SERVER    (the ids of two cgroups: of the container and of the server that replays)
Prints JSON. Exit code 1 and the reasons if the run is void.
"""
import collections
import json
import pathlib
import sys

RUN, SYNC = 1, 2  # phases
U, S, M, VU, VS = 0, 1, 3, 4, 5  # the last two: in a virtual machine
PLAIN, INTERRUPT, TIMER = 0, 2, 3
VECTOR = "vset", "vload", "vstore", "vcrypto", "vector"
Row = collections.namedtuple("Row", "phase hart cgroup tgid pid priv kind insns events bytes mix inside comm")
Trap = collections.namedtuple("Trap", "phase cgroup tgid priv number marks times")  # marks: a page fault only for the accessed or dirty bit


class Void(Exception):
    pass


def read(path):
    """(rows with mix as {class: instructions} and inside as [instructions in the functions of each group], {cgroup: the one above}, system calls, exceptions, what the last line says)"""
    *lines, end, last = pathlib.Path(path).read_text(errors="replace").split("\n") if pathlib.Path(path).stat().st_size else ["", ""]
    tree = [line.split()[1:] for line in lines if line.startswith("cgroup ")]
    calls, traps = ([Trap(*map(int, line.split()[1:])) for line in lines if line.startswith(what + " ")] for what in ("syscall", "exception"))
    classes, head, *lines = lines[len(tree) + len(calls) + len(traps):] + ["", ""]
    lines, classes = lines[:-2] if head else [], classes.split()
    rows = [line.split(" ", len(Row._fields) - 1) for line in lines]
    if classes[:1] != ["classes"] or head.split() != list(Row._fields) or not end.startswith("end ") or last or {*map(len, rows)} != {len(Row._fields)}:
        raise Void(f"output of the plugin is not complete: {head!r} ... {end!r}")
    return ([Row(*map(int, x[:-3]), dict(zip(classes[1:], map(int, x[-3].split(":")))), [*map(int, x[-2].split(":"))], x[-1]) for x in rows], {int(a): int(b) for a, b in tree}, calls, traps,
            {k: int(v, 0) for k, v in (x.split("=") for x in end.split()[1:])})


def line(tree, cgroup):
    """The cgroup and all above it, up to the root or to the first that is not known"""
    seen = []
    while cgroup and cgroup not in seen:
        seen.append(cgroup)
        cgroup = tree.get(cgroup)
    return seen


def defects(rows, tree, calls, traps, end):
    n, roots = sum(r.insns for r in rows), [c for c, up in tree.items() if not up]
    bad = [f"{n} instructions, not {end['executed']} - {end['trapped']}"] * (n != end["executed"] - end["trapped"])
    bad += [f"{end['errors']} errors in the plugin"] * bool(end["errors"]) + ["it has not seen __switch_to()"] * (not end["switch_at"])
    bad += [f"{len(roots)} cgroups without one above, not 1"] * (len(roots) != 1)
    bad += [f"cgroup {c} is not below the root" for c in sorted({r.cgroup for r in rows} - {0}) if line(tree, c)[-1:] != roots[:1]]
    by_number, by_process = sum(c.times for c in calls), sum(r.events for r in rows if r.priv == U)
    return bad + [f"{by_number} system calls by number, but {by_process} by process"] * (by_number != by_process)


def shares(rows, tree, calls, traps, end, container, server):
    bad = defects(rows, tree, calls, traps, end) + [f"no cgroup {c}" for c in (container, server) if c not in tree]
    if bad:
        raise Void("; ".join(bad))
    inside, serving = ({c for c in tree if top in line(tree, c)} for top in (container, server))
    names = "user", "kernel", "timer", "idle", "server", "firmware", "virtual machine"
    box, whole = dict.fromkeys(names, 0), dict.fromkeys(names, 0)
    for r in rows:
        what = ("firmware" if r.priv == M else "virtual machine" if r.priv in (VU, VS) else "timer" if r.kind == TIMER else "server" if r.cgroup in serving else
                "idle" if r.pid == 0 and r.kind == PLAIN else "user" if r.priv == U else "kernel")
        if r.phase in (RUN, SYNC):
            whole[what] += r.insns
        if r.phase == RUN and r.cgroup in inside:
            box[what] += r.insns
    if not box["user"] or not box["kernel"]:
        raise Void(f"nothing ran in the container: {box}")
    # only reported, for the container; instructions as in its share
    by_number, by_cause, mix, moved = collections.Counter(), collections.Counter(), {"user": collections.Counter(), "kernel": collections.Counter()}, 0
    for c in calls:
        if c.phase == RUN and c.cgroup in inside:
            by_number[c.number] += c.times
    for x in traps:
        if x.phase == RUN and x.cgroup in inside:
            by_cause[f"{x.number} { {U: 'user', VU: 'VU', VS: 'VS'}.get(x.priv, 'kernel')}{' marks' * x.marks}"] += x.times
    for r in rows:
        if r.phase == RUN and r.cgroup in inside and r.priv in (U, S) and r.kind != TIMER:
            mix["user" if r.priv == U else "kernel"].update(r.mix)
            moved += r.bytes
    both = mix["user"] + mix["kernel"]
    inside_functions = [sum(x) for x in zip(*(r.inside for r in rows if r.phase == RUN and r.cgroup in inside and r.priv == U))]

    # the processes in the container that run a virtual machine: the five parts of docs/workloads.md section 4, and what is left out of them
    mine = [r for r in rows if r.phase == RUN and r.cgroup in inside]
    hosts = {r.tgid for r in mine if r.priv in (VU, VS)}
    machine = {name: sum(r.insns for r in mine if r.tgid in hosts and r.priv == priv and (r.kind != TIMER or priv == M))
               for name, priv in (("VU-mode", VU), ("VS-mode", VS), ("S-mode", S), ("U-mode", U), ("M-mode", M))}
    machine |= {"timer": sum(r.insns for r in mine if r.tgid in hosts and r.kind == TIMER and r.priv != M), "stops": sum(r.events for r in mine if r.priv in (VU, VS))}

    def per(m, *names):
        return sum(m[n] for n in names) / sum(m.values())
    for x in (box, whole):
        x["kernel share"] = x["kernel"] / (x["kernel"] + x["user"])
    return {"container": box, "whole system": whole, "system calls of the container": dict(sorted(by_number.items())),
            "exceptions of the container": dict(sorted(by_cause.items())), "instructions of the container": mix,
            "indirect branches per 1000": {k: 1000 * per(m, "indirect") for k, m in (("both", both), *mix.items())},
            "vector share": per(both, *VECTOR), "vector bytes": moved,
            # without pages of the list that were seen this says nothing: the list may be of another version of the library
            # of CRYPTO in functions.py: AES, the rest of GCM, SHA-2
            "user share of the listed functions": [n / box["user"] for n in inside_functions], "pages of the list, seen": [end["pages"], end["seen"]], "virtual machine of the container": machine}


if __name__ == "__main__":
    try:
        print(json.dumps(shares(*read(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3])), indent=1))
    except Void as e:
        sys.exit(f"void: {e}")
