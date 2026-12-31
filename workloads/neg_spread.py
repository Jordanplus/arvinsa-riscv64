#!/usr/bin/env python3
"""Negative tests of replay-check, with made-up runs: change one thing. Exactly the items named must turn red. The baseline has to be all PASS first.
And of judge() in vm.py, which says whether a replay is valid."""
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tomllib

HERE = pathlib.Path(__file__).resolve().parent
ROOT, OUT = HERE.parent, "build/neg/spread"
sys.path[:0] = [str(ROOT / "vp/count"), str(HERE)]
import share  # noqa: E402
import spread  # noqa: E402
import vm  # noqa: E402

TASKS = list(tomllib.loads((HERE / "tasks.toml").read_text())["task"])
T, ALL = TASKS[1], {"runs", "user", "kernel"}
HARNESS, OTHERS = 600_000, 400_000  # user instructions
KERNEL = 428_571  # with them a share of 30.0 %; 409_000 to 470_000 is 29.0 to 32.0 %
REPLAY = "bash /opt/agent/agent.sh replay {0} /root/tape"
AROUND = {  # what the guest is told, written down a second time: without UNMARKED the first warm replay would be counted too, and nothing would show it
    None: ("", REPLAY), "warm": ("", f"UNMARKED=1 {REPLAY}; {REPLAY}"),
    "pause": (",zihintpause=false", f"echo PAUSE $(grep -c zihintpause /proc/cpuinfo); {REPLAY}"), "memory": ("", f"python3 /root/memory.py & {REPLAY}; kill %1; wait"),
    "kvm": ("", "mkdir /kvm; mount /dev/vdc /kvm; bash /root/kvm.sh replay {0} /root/tape"),
}
SAID = "STEPS same: 6 requests, 10 steps\nHARNESS 0\nCGROUPS 5 6\n"


def log(task, control=None, said=SAID):
    return f"root@ubuntu:~# dmesg -n 1; tar xf /dev/vdb -C /; {AROUND[control][1].format(task)}; echo; cat /root/errors; echo; echo DO''NE; poweroff -ff\n{said}"


def text(n, harness=HARNESS, others=OTHERS, kernel=KERNEL, thread=1000, name="bash", node="node", errors=0, outside=9000, inner=()):
    """What count.c writes for seed n: the container is cgroup 5, its processes are in 7 below it, the server is 6. The harness has two threads, one with
    a name of its own. The 77 are not user instructions of the container; the first is of its own seed, as no two runs are the same. The last row is
    only of the whole system"""
    rows = [(1, 7, 30, 30, 0, 0, harness - 1000, node), (1, 7, 30, 31, 0, 0, thread, "libuv-worker"), (1, 7, 40, 40, 0, 0, others, name),
            (1, 7, 40, 40, 1, 0, kernel, "bash"), (0, 7, 40, 40, 0, 0, 77 + n, "bash"), (1, 6, 50, 50, 0, 0, 77, "bash"), (1, 7, 40, 40, 0, 3, 77, "bash"),
            (2, 1, 60, 60, 1, 0, outside + n, "kworker"),
            *((1, 7, 40, 40, priv, 0, k, "bash") for priv, k in inner)]
    return "\n".join(["cgroup 1 0", "cgroup 5 1", "cgroup 6 1", "cgroup 7 5", "classes alu", "phase hart cgroup tgid pid priv kind insns events bytes mix inside comm",
                      *(f"{phase} 0 {cgroup} {tgid} {pid} {priv} {kind} {k} 0 0 {k} 0 {comm}" for phase, cgroup, tgid, pid, priv, kind, k, comm in rows),
                      f"end executed={sum(r[6] for r in rows)} trapped=0 errors={errors} switch_at=1 pages=1 seen=1", ""])


def write(d, n, **how):
    """The count of a run and the shares that are really those of it"""
    (d / "count").write_text(text(n, **how))
    (d / "shares.json").write_text(json.dumps(share.shares(*share.read(d / "count"), 5, 6)))


def count(**how):
    return lambda d: write(d / T / "seed-3", 3, **how)


def put(name, text):
    return lambda d: (d / T / "seed-3" / name).write_text(text)


def edit(name, change):
    def do(d):
        f = d / T / "seed-3" / name
        x = json.loads(f.read_text())
        change(x)
        f.write_text(json.dumps(x))
    return do


CASES = {  # name: (change, red items of the task)
    "user of the others 1.1 % apart": (count(others=404_400), {"user"}),
    "user of the others 1.1 % less": (count(others=395_600), {"user"}),
    "user of the others 1.005 % of the mean apart, 0.995 % of the most": (count(others=404_020), {"user"}),
    "kernel share 2.1 points apart": (count(kernel=472_754), {"kernel"}),
    "kernel share 2.1 points less": (count(kernel=386_963), {"kernel"}),
    "a user count that is not the one of the shares": (edit("shares.json", lambda x: x["container"].update(user=1)), ALL),
    "a kernel share that is not the one of the count": (edit("shares.json", lambda x: x["container"].update({"kernel share": 0.301})), ALL),
    "kernel instructions missing in the count": (put("count", "\n".join(x for x in text(3).split("\n") if f" {KERNEL} " not in x)), ALL),
    "errors in the plugin": (put("count", text(3, errors=5)), ALL),
    "a count that ends in the middle": (put("count", "cgroup 1 0\n"), ALL),
    "a count of one word": (put("count", "cgroup"), ALL),
    "the count of another seed": (lambda d: write(d / T / "seed-3", 2), ALL),
    "two processes of Node.js": (count(name="node"), ALL),
    "no process of Node.js": (count(node="pi"), ALL),
    "a seed is missing": (lambda d: shutil.rmtree(d / T / "seed-5"), ALL),
    "no run at all": (lambda d: shutil.rmtree(d / T), ALL),
    "a void run": (put("verdict", "void: {}\n"), ALL),
    "a verdict that is not that of the log": (put("log", log(T, said=SAID.replace("same", "differ"))), ALL),
    "a verdict of another log": (put("log", log(T, said=SAID.replace("10 steps", "11 steps"))), ALL),
    "a run without shares": (lambda d: (d / T / "seed-3/shares.json").unlink(), ALL),
    "one seed twice": (edit("run.json", lambda x: x.update(seed=2)), ALL),
    "a run of another task": (edit("run.json", lambda x: x.update(task=TASKS[0])), ALL),
    "a run of another level": (edit("run.json", lambda x: x.update(level="candidate")), ALL),
    "a run of another tape": (edit("run.json", lambda x: x.update(tape="b")), ALL),
    "a run with another plugin": (edit("run.json", lambda x: x.update({"count.c": "b"})), ALL),
    "a run of another image": (edit("run.json", lambda x: x["sha256"].update({"agent.qcow2": "b"})), ALL),
    "a run with another clock": (edit("run.json", lambda x: x.update(clock="b")), ALL),
    "a run without its plugin": (edit("run.json", lambda x: x.pop("count.c")), ALL),
    "a control": (edit("run.json", lambda x: x.update(control="warm")), ALL),
    "a run with a setting of its own": (edit("run.json", lambda x: x.update(cpu="zihintpause=false")), ALL),
    "a run with another command in the guest": (put("log", log(T).replace("bash /opt", "sed -i s/a/b/ /opt/agent/agent.sh; bash /opt")), ALL),
}
CASES["all five runs with the tape of another task"] = (lambda d: [(f := d / T / f"seed-{n}/run.json").write_text(json.dumps({**json.loads(f.read_text()), "tape": spread.settings(TASKS[0], 1)["tape"]})) for n in range(1, 6)], ALL)
for what in ("cpu", "tape"):
    CASES[f"all five runs with another {what}"] = (lambda d, what=what: [(f := d / T / f"seed-{n}/run.json").write_text(json.dumps({**json.loads(f.read_text()), what: "x"})) for n in range(1, 6)], ALL)
FINE = {  # these are allowed
    "user of the others 0.9 % apart": count(others=403_600),
    "user of the others 0.999 % of the mean apart, 1.001 % of the least": count(others=404_004),
    "user of the harness 10 % apart": count(harness=660_000),
    "user of a thread of the harness 10 % of it apart": count(thread=61_000),
    "kernel share 1.9 points apart": count(kernel=468_429),
    "a void run beside them": lambda d: (d / T / "void-1-seed-3").mkdir(),
}


DIFFER, FAILED = SAID.replace("same", "differ"), SAID.replace("HARNESS 0", "HARNESS 1")
MEMORY = 'MEMORY {"base": 1, "peak": 2, "readings": 3, "longest gap": 0.1}\n'
KVM_DISK = json.loads((HERE / "kvm.json").read_text())["sha256"]


def kvm(d, t=T, n=2, inner=((4, 5000), (5, 6000)), said="SEES 0 of 8\n" + SAID, **run):
    """Is this made-up run in a virtual machine usable?"""
    d.mkdir(parents=True)
    (d / "log").write_text(log(t, "kvm", said))
    (d / "verdict").write_text(f"valid: {vm.judge((d / 'log').read_text(), 'kvm')[1]}\n")
    x = {**spread.settings(t, n), "control": "kvm", "kvm": KVM_DISK, **run}
    (d / "run.json").write_text(json.dumps({k: v for k, v in x.items() if v is not None}))
    write(d, n, inner=inner)
    return not spread.usable(d, t, n, control="kvm")[0]


KVMS = {  # name: (what differs, can it be used?)
    "nothing": ({}, True), "another disk": ({"kvm": {**KVM_DISK, "kvm.qcow2": "b"}}, False), "no disk": ({"kvm": None}, False), "another control": ({"control": "pause"}, False),
    "zawrs is there": ({"said": "SEES 8 of 8\n" + SAID}, False), "nothing in VU-mode": ({"inner": ((5, 6000),)}, False), "nothing in VS-mode": ({"inner": ((4, 5000),)}, False),
}
JUDGED = {  # name: (control, output of the guest, is it valid?)
    "a normal run": (None, SAID, True), "a warm run": ("warm", SAID * 2, True), "a pause run": ("pause", "PAUSE 0\n" + SAID, True), "a memory run": ("memory", SAID + MEMORY, True),
    "other steps": (None, SAID.replace("same", "differ"), False), "the harness failed": (None, SAID.replace("HARNESS 0", "HARNESS 1"), False),
    "no steps": (None, SAID.split("\n", 1)[1], False), "no cgroup": (None, SAID.replace("5 6", "5"), False), "QEMU broke": (None, SAID + "BROKEN x\n", False),
    "a normal run, twice": (None, SAID * 2, False), "warm, but only once": ("warm", SAID, False), "warm, other steps the first time": ("warm", SAID.replace("same", "differ") + SAID, False),
    "warm, the harness failed the second time": ("warm", SAID + SAID.replace("HARNESS 0", "HARNESS 1"), False),
    "pause, but the harts have it": ("pause", "PAUSE 8\n" + SAID, False), "pause, not known": ("pause", SAID, False),
    "pause, one hart has it": ("pause", "PAUSE 1\n" + SAID, False), "pause, nothing said": ("pause", "PAUSE \n" + SAID, False), "a normal run with a word of pause": (None, "PAUSE 0\n" + SAID, False),
    "warm, other steps the second time": ("warm", SAID + DIFFER, False), "warm, the harness failed the first time": ("warm", FAILED + SAID, False),
    "a kvm run": ("kvm", "SEES 0 of 8\n" + SAID, True), "kvm, but the inner Linux has zawrs": ("kvm", "SEES 8 of 8\n" + SAID, False), "kvm with two harts": ("kvm", "SEES 0 of 2\n" + SAID, False),
    "kvm, not known": ("kvm", SAID, False), "kvm, the harness has no exit code": ("kvm", "SEES 0 of 8\n" + SAID.replace("HARNESS 0", "HARNESS "), False),
    "two ends of the harness": (None, SAID + "HARNESS 0\n", False), "two containers": (None, SAID + "CGROUPS 5 6\n", False),
    "memory without a reading before the first request": ("memory", SAID + MEMORY.replace('"base": 1', '"base": null'), False), "memory without a line": ("memory", SAID, False),
}


def base(d):
    """Five runs of every task that are fine"""
    for t in TASKS:
        for n in range(1, 6):
            r = d / t / f"seed-{n}"
            r.mkdir(parents=True)
            (r / "log").write_text(log(t))
            (r / "verdict").write_text(f"valid: {vm.judge(log(t), None)[1]}\n")
            (r / "run.json").write_text(json.dumps(spread.settings(t, n)))
            write(r, n)


def red(name, change):
    d = ROOT / OUT / name.replace(" ", "-").replace("%", "pc")
    base(d)
    change(d)
    s = d / "status"
    subprocess.run([sys.executable, ROOT / "flow/status.py", "run", "replay-check", "--", sys.executable, HERE / "spread.py", d], capture_output=True, env={**os.environ, "STATUS_DIR": str(s)})
    items = json.loads((s / "replay-check.json").read_text())["items"]
    return {i["id"] for i in items if i["status"] not in ("PASS", "ADVISORY")}, len(items)


def main():
    shutil.rmtree(ROOT / OUT, ignore_errors=True)
    got = red("base", lambda d: None)
    if got != (set(), 4 * len(TASKS)):
        sys.exit(f"baseline is not usable: {got}")
    n = 0
    for name, (change, want) in {**CASES, **{k: (v, set()) for k, v in FINE.items()}}.items():
        found = red(name, change)[0]
        ok = found == {f"{T}.{x}" for x in want}
        n += ok
        print(f"  {'PASS' if ok else 'FAIL'}      {name}{'' if ok else f': red: {sorted(found)}'}")
    for name, (control, said, want) in JUDGED.items():
        ok = vm.judge(said, control)[0] == want
        n += ok
        print(f"  {'PASS' if ok else 'FAIL'}      judge: {name}")
    for control, (cpu, line) in AROUND.items():
        ok = (vm.CONTROLS[control][0], f"root@ubuntu:~# dmesg -n 1; {vm.command(T, control)}; echo; echo DO''NE; poweroff -ff\n") == (cpu, log(T, control, ""))
        n += ok
        print(f"  {'PASS' if ok else 'FAIL'}      command: {control}")
    for i, (name, (how, want)) in enumerate(KVMS.items()):
        ok = kvm(ROOT / OUT / f"kvm-{i}", **how) == want
        n += ok
        print(f"  {'PASS' if ok else 'FAIL'}      kvm: {name}")
    ok = "kvm" not in spread.settings(T, 1, control="pause") and list(vm.judge(SAID, None)[1]) == ["STEPS", "HARNESS", "CGROUPS", "BROKEN"]
    n += ok
    print(f"  {'PASS' if ok else 'FAIL'}      the other runs say nothing of kvm")
    whole = len(CASES) + len(FINE) + len(JUDGED) + len(AROUND) + len(KVMS) + 1
    print(f"neg-replay: {n}/{whole} PASS")
    return n != whole


if __name__ == "__main__":
    sys.exit(main())
