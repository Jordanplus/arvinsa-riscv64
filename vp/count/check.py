#!/usr/bin/env python3
"""count: does the QEMU plugin count.c give the instructions of a Linux guest to the right process, cgroup, privilege and interrupt?

A small guest, the kernel of Ubuntu with guest.c as its only program, runs work whose instructions are known on 8 harts:
offsets  the fields of the kernel's structures are in its BTF type data
tree     the plugin knows which cgroup is below which
user     20 processes in three cgroups compete for the harts and change the cgroup half way, and three threads of one process run
         beside: the instructions in user mode and the system calls of each part are those that follow from the source (guest.S)
place    all that these did in the kernel, too, is in the cgroup, process and phase where they were
counter  while one process works alone on a hart: all instructions of the hart are as many as its counter instret says
kernel   of these, a system call takes the process as many in the kernel without timer interrupts as with them, whether they come in
         user mode or in the kernel; and what counts as timer interrupt is not more than such interrupts can take
wait     a process that waits for other harts, in the kernel with wrs.nto or in user mode with pause, does not run a loop meanwhile
switch   two processes in two cgroups on one hart pass data on; each has at least the instructions that its part takes alone
others   the idle task, kernel threads and the firmware have their own instructions, and the first two are in no cgroup of the guest
timer    there are as many timer interrupts on each hart as the kernel has counted itself, or one more; and others, not more than it says.
         No process has more instructions for timer interrupts than these can take
mix      one process runs a loop with a known number of each class of instructions in user mode, also with far calls, returns and vector
         loads and stores that begin with a page fault; another one ends with an instruction that does not exist: classes and bytes are those that follow from the source (guest.S)
inside   the functions that functions.py lists are found in memory by their pages: the instructions in them are those of the source, also
         with page faults and with the first vector instruction, which traps
faults   so many page faults at a store as fresh pages, and as many at a load only for the accessed bit after the guest had them cleared;
         those at a fetch are all of user mode, and an instruction that does not exist, which the firmware gets first, is there once
machine  one process runs a virtual machine with KVM, and another one is on the same hart in between: the instructions of the virtual machine
         in user mode and in its kernel and most of its exceptions are those that follow from the source, all instructions of the hart are as
         many as instret says, and those of the virtual machine, KVM and the program belong to its process. It stops for exceptions and interrupts. Its own timer interrupts, sret and changes of tp are not taken for those of the guest
classes  classes.h gives the class that follows from the mnemonic of objdump, for all 16 bit instructions and many others at random
syscalls the numbers of the system calls of each of the 20 processes, in each cgroup, are those that follow from the source
total    the sum of all combinations is the plugin's own count of what ran, less what ended in a trap; no instruction in user mode
         belongs to an interrupt; nothing else is wrong that share.py calls a run void for
share    share.py takes every kind of instructions of a made-up output for what it is, and refuses it when one thing in it is wrong

Usage: check.py [--tools DIR] [--src DIR] [--image DIR]
"""
import argparse
import collections
import json
import pathlib
import random
import re
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent.parent
sys.path[:0] = [str(ROOT / "flow"), str(ROOT / "spec"), str(ROOT / "vp/boot"), str(ROOT / "vp/count")]
import boot  # noqa: E402
import btf  # noqa: E402
import isa  # noqa: E402
import share as shares  # noqa: E402
import status  # noqa: E402
from share import INTERRUPT, PLAIN, TIMER, VS, VU, M, S, U, read  # noqa: E402

SRC = ROOT / "vp/count"
ITEMS = "offsets", "tree", "user", "place", "counter", "kernel", "wait", "switch", "others", "timer", "syscalls", "mix", "inside", "faults", "machine", "total", "classes", "share"
HARTS, HART = 8, 3
GUEST = dict(JOBS=20, ROUNDS=3_000_000, CALLS=1000, PASSES=100, THREADS=3, FLUSHES=300, MORE=16, PAGES=500, MIXES=5000, HART=HART, TURNS=2000)  # macros of guest.c
JOBS, ROUNDS, CALLS, PASSES, THREADS, FLUSHES, MORE, PAGES, MIXES, _, TURNS = GUEST.values()
# one round of mix() in guest.S: instructions of each class, and bytes of its vector loads and stores
MIX = dict(alu=18, muldiv=2, load=3, store=3, fload=1, fstore=1, fp=1, branch=2, jump=2, far=2, indirect=2, ret=3, lr=1, sc=1, amo=2, csr=1, fence=2, cbo=1,
           vset=2, vload=5, vstore=3, vector=2)
MIX_BYTES = 16 + 5 * 8 + 2 * 5 * 8 + 32 + 1 + 16 + 5 * 8 + 16
# the virtual machine in guest.S: instructions in its user mode and in its kernel
VM = {VU: (TURNS + 1) * (1 + 2 * 4096 + 1) + 1, VS: 16 + 3 * 5 + (TURNS + 2) * (14 + 3 + 4) + TURNS * (5 + 4) + 2}
ALONE = {1: (1, CALLS, 0), 3: (1, CALLS, 0), 5: (1, CALLS, 0), 7: (ROUNDS, CALLS, 0), 9: (1, MORE * CALLS, 0), 11: (1, MORE * CALLS, 0),
         13: (ROUNDS, CALLS, 0), 15: (1, 1, PAGES)}  # phase: rounds, calls, pages
SLEEP, COMPETE, RUNS, AFTER = 17, 20, 23, 99  # phases; from AFTER on the guest has read the timer interrupts
TICK = 50_000   # instructions that a timer interrupt cannot need: 5,000 to 18,000 seen
WAIT = 20_000  # the same for an mprotect (11,000 to 11,500 seen) and a question to another hart (15); far more if the harts do not give way
FIELDS = ("task_struct.pid", "task_struct.tgid", "task_struct.comm", "task_struct.cgroups", "css_set.dfl_cgrp", "cgroup.kn", "kernfs_node.id",
          "kernfs_node.__parent")
TIMEOUT = 200  # s; 7 to 9 on a busy computer


def sh(*cmd):
    r = subprocess.run([str(x) for x in cmd], capture_output=True, text=True)
    if r.returncode:
        raise boot.Broken(f"{pathlib.Path(cmd[0]).name}: {r.stderr[-1500:]}")
    return r.stdout


def plugin(out, src=SRC, include=boot.TOOLS / "qemu/include"):
    """Build count.c for the QEMU of this project, or the one that this directory of qemu-plugin.h belongs to."""
    glib = sh("pkg-config", "--cflags", "glib-2.0").split()
    sh("cc", "-shared", "-fPIC", "-O2", "-Wall", "-Wextra", "-Wno-unused-parameter", "-Werror", *["-Wl,-undefined,dynamic_lookup"] * (sys.platform == "darwin"),
       f"-I{include}", *glib, f"-I{src}", src / "count.c", "-o", out)
    return out


def arguments(lib, out, offsets, functions=None):
    """What makes QEMU count: one thread for all harts, one ns for an instruction, and the plugin."""
    return ["-icount", "shift=0,sleep=off", "-rtc", "base=2026-12-25T00:00:00,clock=vm",
            "-plugin", ",".join([str(lib), f"out={out}", *(f"{k}={v}" for k, v in offsets.items()), *[f"functions={functions}"] * bool(functions)])]


def command(args, tools, image):
    """The machine with this plugin. platform/check_count.py has another one."""
    cmd = boot.qemu(isa.Spec(), "server", args, tools=tools, image=image, harts=HARTS)
    cmd[cmd.index("-cpu") + 1] += ",sdtrig=false,debug=false,num-triggers=0"
    return cmd


def crypto(d, tools, src):
    """The list for H6b takes these functions, and is refused without one of them."""
    names = {"AES_encrypt": 1, "gcm_ghash_4bit": 2, "sha256_block_data_order_c": 3, "sha512_block_data_order_c": 3}
    for left_out in (None, *names):
        there = [n for n in (*names, "SHA1_Update") if n != left_out]
        (d / "lib.S").write_text("".join(f".type {n}, @function\n{n}: ret\n" for n in there))
        sh(tools / boot.check_spec.GCC, "-march=rv64i", "-mabi=lp64", "-nostdlib", "-static", "-Wl,-e,0", d / "lib.S", "-o", d / "lib")
        p = subprocess.run([sys.executable, src / "functions.py", d / "none", "--", d / "lib"], capture_output=True, text=True)
        got = {x.split()[2]: int(x.split()[1]) for x in p.stdout.splitlines()}
        if (got != names or p.returncode) if left_out is None else (not p.returncode or "no function for" not in p.stderr):
            raise boot.Broken(f"functions.py without {left_out}: exit code {p.returncode}, {got} {p.stderr}")


def simulate(d, offsets, tools, src, image, start, lib):
    """(output of the guest, rows, tree, calls, traps, end)"""
    sh(tools / boot.check_spec.GCC, "-march=rv64ima_zicsr_zicntr", "-mabi=lp64", "-mcmodel=medany", "-O1", "-Wall", "-Wextra", "-Werror",
       "-ffreestanding", "-fno-builtin", "-nostdlib", "-static", "-Wl,--build-id=0x0123456789abcdef", f"-Wa,-I,{image}", *(f"-D{k}={v}" for k, v in GUEST.items()),
       src / "guest.c", src / "guest.S", "-o", d / "init")
    (d / "initrd").write_bytes(boot.cpio((d / "init").read_bytes()))
    init, name = (d / "init").read_bytes(), bytes.fromhex("0123456789abcdef")
    (d / "same").write_bytes(init)
    (d / "other").write_bytes(init.replace(name, name[::-1]))
    sh(sys.executable, src / "functions.py", d / "functions", "mix", "wo.k", "--", f"{d / 'init'}={d / 'same'}")
    for expression, symbols, why in (("nothing", "same", "no function for"), ("mix", "other", "is not of the build of")):
        p = subprocess.run([sys.executable, src / "functions.py", d / "none", "mix", expression, "--", f"{d / 'init'}={d / symbols}"], capture_output=True, text=True)
        if not p.returncode or why not in p.stderr:
            raise boot.Broken(f"functions.py does not say '{why}' for {expression}, {symbols}")
    crypto(d, tools, src)
    # The kernel moves its stack at random for each system call, and takes ten times as long for every 48th or so, to get new random numbers.
    cmd = start(["-m", "1G", "-seed", "1", *arguments(lib, d / "count", offsets, d / "functions"), "-initrd", d / "initrd",
                 "-append", "console=ttyS0 loglevel=4 randomize_kstack_offset=off"], tools, image)
    text = boot.talk(cmd, [], TIMEOUT)
    if "\nDONE\n" not in text or "BROKEN" in text:
        raise boot.Broken(f"the guest did not get to its end: {text.splitlines()[-3:]}", text)
    return text, *read(d / "count")


def fixed(rounds, calls, pages):
    """Instructions of work() in guest.S between its two prctl"""
    return 3 * rounds + 4 * calls + 4 * pages + 5


def groups(text):
    return {p: int(n) for p, n in re.findall(r"^CGROUP (\S+) (\d+)$", text, re.M)}


def number(text, name):
    m = re.findall(rf"^{name} (\d+)$", text, re.M)
    return int(m[0]) if len(m) == 1 else None


def tree(text, rows, tree, calls, traps, end):
    ids = groups(text)
    root = tree.get(ids.get("/cg/a"))
    want = {ids.get("/cg/a"): root, ids.get("/cg/b"): root, ids.get("/cg/a/sub"): ids.get("/cg/a"), root: 0}
    bad = [f"{k} is below {tree.get(k)}, not {v}" for k, v in want.items() if tree.get(k) != v or not k]
    return bad + [f"no parent for {r.cgroup}" for r in rows if r.cgroup and r.cgroup not in tree], f"{ids}\n{tree}"


def known(text):
    """{name: (cgroup, instructions in user mode, system calls)} of the processes and threads that run work()"""
    ids, want = groups(text), {}
    for i in range(JOBS):
        want[f"w{i:02}"] = ids.get(("/cg/a", "/cg/b", "/cg/a/sub")[i % 3]), fixed(ROUNDS + 1000 * i, 100 + i, 500 + i), 101 + i
        want[f"x{i:02}"] = ids.get("/cg/a" if i % 3 == 1 else "/cg/b"), fixed(ROUNDS // 2 + i, 1 + i, 1), 2 + i
    for k in range(THREADS):
        want[f"t{k:02}"] = ids.get("/cg/b"), fixed(ROUNDS + 1000 * k, 10 + k, 1), 11 + k
    return want


def user(text, rows, tree, calls, traps, end):
    want, got, where = known(text), collections.defaultdict(lambda: (0, 0)), collections.defaultdict(set)
    for r in rows:
        if r.priv == U and re.fullmatch(r"[wxt]\d\d", r.comm):
            n, e = got[r.comm, r.cgroup]
            got[r.comm, r.cgroup] = n + r.insns, e + r.events
            where[r.comm].add(r.hart)
    want = {(k, c): (n, e) for k, (c, n, e) in want.items()}
    bad = [f"{k}: {got.get(k)}, known answer {want.get(k)}" for k in sorted(want.keys() | got.keys(), key=str) if got.get(k) != want.get(k)]
    if max(map(len, where.values()), default=0) < 2:
        bad += ["no process ran on more than one hart, so this shows less than it should"]
    return bad, "\n".join(f"{k[0]} in cgroup {k[1]}: instructions, system calls {got[k]}, harts {sorted(where[k[0]])}" for k in sorted(got))


def place(text, rows, tree, calls, traps, end):
    bad, log, leader = [], [], number(text, "THREADS")
    for name, (cgroup, _, _) in known(text).items():
        rs = [r for r in rows if r.comm == name]
        at, ids = {(r.cgroup, r.phase) for r in rs}, {(r.tgid, r.pid) for r in rs}
        if at != {(cgroup, COMPETE)}:
            bad.append(f"{name}: in (cgroup, phase) {sorted(at)}, not {(cgroup, COMPETE)}")
        if len(ids) != 1 or any((tgid == leader) != (name[0] == "t") or (tgid == pid) != (name[0] != "t") or tgid < 2 for tgid, pid in ids):
            bad.append(f"{name}: is (process, thread) {sorted(ids)}")
        n = sum(r.insns for r in rs if r.priv == S and r.kind == PLAIN)
        bad += [f"{name}: nothing in the kernel"] * (not n)
        log.append(f"{name}: (cgroup, phase) {at}, (process, thread) {ids}, in the kernel {n}")
    bad += ["the process with a line feed in its name is not there"] * (r"a\nb" not in {r.comm for r in rows})
    return bad, "\n".join(log)


def alone(text, rows):
    """{phase: (what instret says, rows of the hart in this phase)}"""
    said = {int(p): int(n) for p, n in re.findall(r"^INSTRET (\d+) (\d+)$", text, re.M)}
    return {p: (said.get(p), [r for r in rows if r.phase == p and r.hart == HART]) for p in ALONE}


def counter(text, rows, tree, calls, traps, end):
    sums = {p: (said, sum(r.insns for r in rs)) for p, (said, rs) in alone(text, rows).items()}
    return [f"phase {p}: {n}, but instret says {said}" for p, (said, n) in sums.items() if n != said], f"phase: (instret, plugin) {sums}"


def kernel(text, rows, tree, calls, traps, end):
    me, quiet, timed, bad, log = (groups(text).get("/cg/a/sub"), *[number(text, "ALONE")] * 2), {}, {}, [], []
    for p, (said, rs) in alone(text, rows).items():
        rounds, calls, pages = ALONE[p]
        bad += [f"phase {p}: counted for (cgroup, process, thread) {x}, not {me}" for x in {r[2:5] for r in rs if r.comm == "alone"} - {me}]
        events, insns = (sum(getattr(r, f) for r in rs if r.kind == TIMER) for f in ("events", "insns"))
        bad += [f"phase {p}: {insns} instructions for {events} timer interrupts"] * (insns > TICK * events)
        other = {(r.comm, r.kind) for r in rs if r.comm != "alone" or r.kind not in (PLAIN, TIMER)}
        work = sum(r.insns for r in rs if r.priv == S and r.kind == PLAIN)
        log.append(f"phase {p}: {work} instructions in the kernel for {calls} getppid and {pages} pages, {insns} for {events} timer interrupts"
                   + f"; not compared, something came in between: {sorted(other)}" * bool(other) + "; not compared, it has page faults" * bool(pages))
        if other or pages:
            continue
        if events:
            timed[p] = work / calls
        else:  # what instret says, less the instructions in user mode
            quiet[p] = ((said or 0) - 2 * rounds - 3 * calls - 4) / calls
    log = "\n".join(log) + f"\ninstructions of a getppid in the kernel, by phase\nfrom instret, without interrupts: {quiet}\nfrom the plugin, less the timer interrupts: {timed}"
    if not quiet or not {7, 13} & timed.keys() or not {9, 11} & timed.keys():
        bad.append(f"no phase to compare: without interrupts {sorted(quiet)}, with timer interrupts only {sorted(timed)}, 7 or 13 and 9 or 11 have to be there")
    return bad + [f"not all the same: {quiet} {timed}"] * (len({*quiet.values(), *timed.values()}) > 1), log


def wait(text, rows, tree, calls, traps, end):
    rs = [r for r in rows if r.comm == "flush"]
    n, calls = sum(r.insns for r in rs if r.priv == S and r.kind != TIMER), sum(r.events for r in rs if r.priv == U)
    each, ask = n / max(calls, 1), sum(r.insns for r in rows if r.comm == "ask" and r.priv == U) / FLUSHES
    bad = [f"{calls} system calls, not {2 * FLUSHES + 1}"] * (calls != 2 * FLUSHES + 1) + [f"{each:.0f} instructions in the kernel for an mprotect"] * (each > WAIT)
    return bad + [f"{ask:.0f} instructions in user mode for an answer"] * (not 0 < ask <= WAIT), f"mprotect: {n} for {calls}, {each:.0f} each\nanswer: {ask:.0f} each"


def switch(text, rows, tree, calls, traps, end):
    said, ids = re.findall(r"^PASSES (\d+) (\d+)$", text, re.M), groups(text)
    if len(said) != 1:
        return ["the guest does not say what a write and a read cost"], None
    said, at = dict(zip(("writer", "reader"), map(int, said[0]))), {"writer": ids.get("/cg/a"), "reader": ids.get("/cg/b")}
    got = {k: sum(r.insns for r in rows if (r.comm, r.cgroup, r.kind) == (k, at[k], PLAIN)) for k in said}
    bad = [f"{k}: {got[k]}, but {PASSES} times its part alone are {n}" for k, n in said.items() if got[k] < n]
    return bad + [f"{r.comm}: {r.insns} in cgroup {r.cgroup}" for r in rows if at.get(r.comm, r.cgroup) != r.cgroup], f"alone {said}\nin turns {got}"


def others(text, rows, tree, calls, traps, end):
    n = {"the idle task while the only process of the hart sleeps": sum(r.insns for r in rows if (r.phase, r.hart, r.pid, r.priv, r.kind) == (SLEEP, HART, 0, S, PLAIN)),
         "kthreadd": sum(r.insns for r in rows if r.pid == 2 and r.priv == S), "kworkers": sum(r.insns for r in rows if r.comm.startswith("kworker/") and r.priv == S),
         "the firmware": sum(r.insns for r in rows if r.priv == M)}
    bad, ours = [f"no instructions of {k}" for k, v in n.items() if not v], set(groups(text).values())
    bad += [f"{r.comm} in cgroup {r.cgroup}" for r in rows if r.cgroup in ours and (r.pid in (0, 2) or r.comm.startswith("kworker/"))]
    dev = sum(r.insns for r in rows if r.cgroup in ours and r.kind == INTERRUPT)
    return bad + ["no instructions for other interrupts than the timer's in a cgroup of the guest"] * (not dev), f"{n}, other interrupts in the cgroups of the guest {dev}"


def timer(text, rows, tree, calls, traps, end):
    lines = re.findall(r"^ *(\w+):((?: +\d+){%d}) (.*)$" % HARTS, text, re.M)
    said = [[int(x) for x in n.split()] for _, n, what in lines if what.endswith("riscv-timer")]
    if len(said) != 1:
        return [f"{len(said)} lines about the timer in /proc/interrupts, not 1"], None
    rest = [sum(int(n.split()[h]) for _, n, what in lines if not what.endswith("riscv-timer")) for h in range(HARTS)]
    got, dev, insns = ([sum(getattr(r, f) for r in rows if r.hart == h and r.kind == k and r.phase < AFTER) for h in range(HARTS)]
                       for f, k in (("events", TIMER), ("events", INTERRUPT), ("insns", INTERRUPT)))
    # 1: the kernel has counted this hart, but the read has not ended
    bad = [f"hart {h}: {g}, but the kernel says {s}" for h, (g, s) in enumerate(zip(got, said[0])) if not 0 <= g - s <= 1]
    # the kernel can find more than one other interrupt at a time
    bad += [f"hart {h}: {d} other interrupts with {i} instructions, but the kernel says {s}" for h, (d, i, s) in enumerate(zip(dev, insns, rest))
            if d > s + 1 or s and not (d and i)]
    each = collections.defaultdict(lambda: (0, 0))
    for r in rows:
        if r.kind == TIMER:
            e, i = each[r.comm, r.pid, r.cgroup]
            each[r.comm, r.pid, r.cgroup] = e + r.events, i + r.insns
    bad += [f"{k}: {i} instructions for {e} timer interrupts" for k, (e, i) in each.items() if i > TICK * e]
    return bad, f"timer: kernel {said[0]}\n      plugin {got}\nothers: kernel {rest}\n       plugin {dev}, instructions {insns}"


def syscalls(text, rows, tree, calls, traps, end):
    ids, bad = groups(text), []
    for i in range(JOBS):
        first, then, tgid = ids.get(("/cg/a", "/cg/b", "/cg/a/sub")[i % 3]), ids.get("/cg/a" if i % 3 == 1 else "/cg/b"), {r.tgid for r in rows if r.comm == f"w{i:02}"}
        # openat, write to cgroup.procs | close, prctl, getppid, prctl, openat, write | close, prctl, getppid, prctl, exit
        want = {(1, 56): 1, (1, 64): 1, (first, 57): 1, (first, 167): 2, (first, 173): 100 + i, (first, 56): 1, (first, 64): 1,
                (then, 57): 1, (then, 167): 2, (then, 173): 1 + i, (then, 93): 1}
        got = {(c.cgroup, c.number): c.times for c in calls if c.tgid in tgid and c.phase == COMPETE}
        bad += [f"w{i:02}: (cgroup, number): times {got}, known answer {want}"] * (got != want)
    return bad, f"{len(calls)} combinations, {sum(c.times for c in calls)} system calls"


def mix(text, rows, tree, calls, traps, end):
    rs = [r for r in rows if r.comm == "mix" and r.priv == U]
    got, moved = {c: sum(r.mix[c] for r in rs) for c in rs[0].mix} if rs else {}, sum(r.bytes for r in rs)
    want = {c: n * MIXES for c, n in MIX.items()}
    want["alu"] += 5  # after the loop: mv, li, la (2), li
    bad = [f"{c}: {got.get(c)}, known answer {want.get(c, 0)}" for c in sorted(got.keys() | want.keys()) if got.get(c) != want.get(c, 0)]
    bad += [f"{moved} bytes of vector loads and stores, known answer {MIX_BYTES * MIXES}"] * (moved != MIX_BYTES * MIXES)
    lone = {c: n for r in rows if r.comm == "strange" and r.priv == U for c, n in r.mix.items() if n}
    bad += [f"before the instruction that does not exist: {lone}, known answer one load"] * (lone != {"load": 1})
    # with an IMSIC the kernel tells the other harts itself; without one it asks the firmware, which says at its start what it uses
    where = S if re.search(r"^Platform IPI Device +: aia-imsic$", text, re.M) else M
    n = sum(r.mix["sfence"] for r in rows if r.priv == where and r.comm == "flush")
    return bad + [f"{n} sfence.vma for {2 * FLUSHES} mprotect"] * (n < 2 * FLUSHES), f"{got}, {moved} bytes; sfence.vma and sinval.vma of {2 * FLUSHES} mprotect: {n} in the {'kernel' if where == S else 'firmware'}"


def inside(text, rows, tree, calls, traps, end):
    got = [sum(r.inside[g] for r in rows if r.priv == U) for g in (0, 1)]
    # mix(): 8 instructions before its name is set and 1 after; those of the far jump are not in the function. work(): 7 and 1
    want = [MIXES * (sum(MIX.values()) - 2) + 5 + 9, sum(n + 8 for _, n, _ in known(text).values()) + fixed(30 * ROUNDS, 1, 1) + 8]
    bad = [f"{name}: {g}, known answer {w}" for name, g, w in zip(("mix()", "work()"), got, want) if g != w]
    bad += [f"{end['seen']} of the {end['pages']} pages of the list seen"] * (not 0 < end["pages"] == end["seen"])
    return bad + ["the kernel is in the functions"] * any(any(r.inside) for r in rows if r.priv != U), f"{got}, pages {end['pages']}, seen {end['seen']}"


def faults(text, rows, tree, calls, traps, end):
    got = collections.Counter()
    for x in traps:
        got[x.phase, x.number, x.marks] += x.times * (x.priv == U)
    want = {(15, 15, 0): PAGES, (21, 13, 1): PAGES}
    # the first instruction of a new process is on a page that it does not have yet; the kernel itself never fetches from such a page
    fetch, tgid = {p: sum(x.times for x in traps if x.phase and x.number == 12 and x.priv == p) for p in (U, S)}, {r.tgid for r in rows if r.comm == "strange"}
    illegal = [(x.priv, x.times) for x in traps if x.tgid in tgid and x.number == 2]
    bad = [f"page faults at a fetch: {fetch[U]} in user mode, {fetch[S]} in the kernel"] * (not fetch[U] or fetch[S] > 0)
    bad += [f"illegal instructions of the process that ends with one: (privilege, times) {illegal}"] * (illegal != [(U, 1)])
    return bad + [f"phase {k[0]}: {got[k]} page faults of cause {k[1]}, only for the marks: {k[2]}, known answer {n}" for k, n in want.items() if got[k] != n], f"(phase, cause, only for the marks): {dict(got)}; at a fetch {fetch}"


def machine(text, rows, tree, calls, traps, end):
    ids, said, here = groups(text), number(text, "MACHINE"), [r for r in rows if r.phase == RUNS and r.hart == HART]
    inner = [r for r in rows if r.priv in (VU, VS)]
    got = {p: sum(r.insns for r in inner if r.priv == p) for p in VM}
    bad = [f"{'user mode' if p == VU else 'the kernel'} of the virtual machine: {got[p]}, known answer {n}" for p, n in VM.items() if got[p] != n]
    bad += [f"instret says {said}, not {n}" for n in [sum(r.insns for r in here)] if n != said]
    me = ids.get("/cg/a"), *[number(text, "VMM")] * 2, "vmm"
    at = {(r.phase, r.hart, r.kind, *r[2:5], r.comm) for r in inner}
    bad += [f"the virtual machine is in {at}, not {me}"] * (at != {(RUNS, HART, PLAIN, *me)})
    around = {(*r[2:5], r.comm) for r in rows if r.comm == "vmm"}
    bad += [f"KVM and the program that runs it are in {around}, not {me}"] * (around != {me})
    n = collections.Counter()
    for x in traps:
        if x.priv in (VU, VS):
            n[x.priv, x.number] += x.times
    want = {(VU, 8): TURNS, (VS, 10): TURNS + 1, (VS, 12): 1, (VU, 12): 1, (VU, 22): 1}  # ecall, ecall, the fetch after the change of satp, the first one in user mode, sret
    bad += [f"exceptions of the virtual machine, (privilege, cause): {dict(n)}, known answer {want}"] * ({k: n[k] for k in want} != want)
    # it stops for the exceptions that its kernel does not get, and for interrupts of the guest
    stops, must = sum(r.events for r in inner), sum(v for (_, cause), v in n.items() if cause in (10, 20, 21, 22, 23))
    interrupts = sum(r.events for r in here if r.kind in (TIMER, INTERRUPT))
    bad += [f"it has stopped {stops} times, {must} times for exceptions, and there were {interrupts} interrupts"] * (not must < stops <= must + interrupts)
    other = {r.cgroup: sum(x.insns for x in rows if (x.comm, x.priv, x.cgroup) == (r.comm, U, r.cgroup)) for r in rows if r.comm == "rival"}
    bad += [f"the process beside it: {other}, known answer {fixed(30 * ROUNDS, 1, 1)}"] * (other != {ids.get("/cg/b"): fixed(30 * ROUNDS, 1, 1)})
    bad += ["the other process never ran in between"] * (not any(r.comm == "rival" for r in here))
    kvm = {k: sum(r.insns for r in here if (r.comm, r.priv, r.kind) == ("vmm", S, k)) for k in (PLAIN, INTERRUPT, TIMER)}
    return bad, f"{got}, instret {said}, exceptions {dict(n)}, stops {stops}, interrupts {interrupts}, the process beside it {other}, KVM and the kernel by kind {kvm}"


def total(text, rows, tree, calls, traps, end):
    bad = shares.defects(rows, tree, calls, traps, end)
    inside = sum(r.insns for r in rows if r.priv == U and r.kind != PLAIN)
    bad += [f"{inside} instructions in user mode count as those of an interrupt"] * bool(inside)
    return bad, f"{end}, {len(rows)} combinations"


def mnemonic_class(m, operands):
    """The class of an instruction by the name that objdump gives it, without looking at classes.h"""
    m = re.sub(r"^c\.", "", m)
    if m in ("jr", "jalr"):
        o = operands.split(",")
        rd = "zero" if m == "jr" else "ra" if len(o) == 1 else o[0]
        base = re.search(r"\((\w+)\)", operands)[1] if "(" in operands else o[-1] if len(o) == 1 else o[1]
        return "ret" if base in ("ra", "t0") and rd not in ("ra", "t0") else "indirect"
    for pattern, name in ((r"lr\..*", "lr"), (r"sc\.[wd].*", "sc"), (r"amocas\..*", "cas"), (r"amo.*|ssamoswap.*", "amo"), (r"vset.*", "vset"),
                          (r"v(aes|sha|gmul|ghsh|sm[34]|clmul).*", "vcrypto"), (r"vl(e|se|m|ox|ux|\d|seg|sseg).*", "vload"), (r"vsmul.*|vsext.*", "vector"),
                          (r"vs(e\d+|m|se\d+|ox|ux|\dr|seg|sseg).*", "vstore"), (r"v.*", "vector"), (r"fl[hwdq](sp)?", "fload"), (r"fs[hwdq](sp)?", "fstore"),
                          (r"fence.*|sfence\.(w|inval).*|pause", "fence"), (r"sfence\.vma|sinval\.vma|h(fence|inval)\..*", "sfence"), (r"f.*", "fp"),
                          (r"(mul|div|rem).*", "muldiv"), (r"l(b|h|w|d)u?(sp)?|hlvx?\..*", "load"), (r"s[bhwd](sp)?|hsv\..*", "store"),
                          (r"b(eq|ne|lt|ge)(u|z|i)?", "branch"), (r"jal|j", "jump"), (r"csr.*", "csr"), (r"cbo\..*", "cbo"),
                          (r"ecall|ebreak|[smd]ret|mnret|wfi|wrs\..*|sctrclr", "system")):
        if re.fullmatch(pattern, m):
            return name
    return "alu"


OTHER = r"(th|cv|sf|nds|mips|qc|smt|xt)\.|v\w*dota|[ls][bhwd]\.(aq|rl)|[uh]ret$"  # of a vendor, or in no extension that spec/isa.toml has


def classes(src, tools, d):
    random.seed(1)
    words = [random.getrandbits(25) << 7 | op for op in range(3, 128, 4) if op & 0x1c != 0x1c for _ in range(25_000)]
    words += [f7 << 25 | rs2 << 20 | rs1 << 15 | f3 << 12 | rd << 7 | 0x73 for f7 in range(128) for rs2 in range(32) for f3 in (0, 4) for rs1 in (0, 5) for rd in (0, 1)]
    words += [op << 20 | 5 << 15 | 2 << 12 | 0x0f for op in range(5)]  # cbo
    raw = b"".join(w.to_bytes(4, "little") for w in words) + b"".join(w.to_bytes(2, "little") for w in range(1 << 16) if w & 3 != 3)
    (d / "raw").write_bytes(raw)
    (d / "main.c").write_text("""#include <stdio.h>
#include "classes.h"
#define X(name) #name,
static const char *const names[] = {CLASSES(X)};
int main(void) { unsigned w; while (scanf("%x", &w) == 1) puts(names[classify(w)]); }
""")
    sh("cc", "-O1", "-Wall", "-Wextra", "-Werror", f"-I{src}", d / "main.c", "-o", d / "classify")
    seen, left = {}, set()
    for x in sh(tools / "riscv64-elf-gcc/bin/riscv64-elf-objdump", "-D", "-b", "binary", "-m", "riscv:rv64", "-M", "no-aliases,max", d / "raw").splitlines():
        _, word, name, operands, *_ = [y.strip() for y in x.split("\t")] + [""] * 4
        if not name or name.startswith(".") or name.endswith("unimp"):
            continue
        if re.match(OTHER, name):
            left.add(name)
        else:
            seen[word] = name, operands.split(" ")[0]
    got = subprocess.run([d / "classify"], input="\n".join(seen), capture_output=True, text=True).stdout.split()
    bad = [f"{word} {name} {ops}: {g}, not {mnemonic_class(name, ops)}" for (word, (name, ops)), g in zip(seen.items(), got, strict=True) if g != mnemonic_class(name, ops)]
    names = {name for name, _ in seen.values()}
    bad += [f"no {n} among them" for n in ("vaesem.vv", "vle64.v", "vs8r.v", "amocas.d", "lr.w", "sinval.vma", "wrs.nto", "c.mul", "cbo.zero") if n not in names]
    return bad, f"{len(seen)} different instructions with {len(names)} names; left out, not in spec/isa.toml: {sorted(left)}"


# A made-up output: phase, cgroup, process, privilege, kind, and where share.py has to put it: in the container, in the whole system.
# 10 is the container, with 11 and 12 below it, 20 the server with 21, 30 something else of the system.
TREE = {1: 0, 10: 1, 11: 10, 12: 11, 20: 1, 21: 20, 30: 1}
MADE_UP = [
    (1, 10, 100, U, PLAIN, "user", "user"), (1, 12, 101, U, PLAIN, "user", "user"), (1, 11, 102, S, PLAIN, "kernel", "kernel"),
    (1, 10, 100, S, INTERRUPT, "kernel", "kernel"), (1, 10, 100, S, TIMER, "timer", "timer"), (1, 10, 100, M, PLAIN, "firmware", "firmware"),
    (2, 10, 103, U, PLAIN, None, "user"), (2, 10, 103, S, PLAIN, None, "kernel"), (1, 30, 200, U, PLAIN, None, "user"),
    (1, 1, 2, S, PLAIN, None, "kernel"), (2, 1, 300, S, PLAIN, None, "kernel"),  # kernel threads
    (1, 1, 0, S, PLAIN, None, "idle"), (1, 1, 0, S, INTERRUPT, None, "kernel"), (1, 1, 0, S, TIMER, None, "timer"),
    (1, 20, 400, U, PLAIN, None, "server"), (1, 21, 401, S, PLAIN, None, "server"), (2, 20, 400, S, INTERRUPT, None, "server"),
    (0, 10, 100, U, PLAIN, None, None), (3, 10, 100, S, PLAIN, None, None), (0, 0, 0, M, PLAIN, None, None),
    (1, 10, 100, VU, PLAIN, *["virtual machine"] * 2), (1, 10, 100, VS, PLAIN, *["virtual machine"] * 2), (1, 30, 200, VU, PLAIN, None, "virtual machine"),
    (2, 10, 100, VS, PLAIN, None, "virtual machine"), (1, 10, 100, M, TIMER, "firmware", "firmware")]
CALLS_MADE_UP = [(1, 10, 100, U, 124, 0, 5), (1, 12, 101, U, 124, 0, 7), (1, 12, 101, U, 64, 0, 11), (1, 20, 400, U, 124, 0, 100), (2, 10, 103, U, 124, 0, 1000)]
STOPS_MADE_UP = [(1, 10, 100, VU, 0, 0, 6), (1, 10, 100, VS, 0, 0, 9), (1, 30, 200, VU, 0, 0, 90)]
TRAPS_MADE_UP = [(1, 10, 100, U, 13, 0, 3), (1, 12, 101, U, 13, 1, 4), (1, 11, 102, S, 13, 0, 5), (1, 10, 100, VU, 8, 0, 6), (1, 10, 100, VS, 10, 0, 7), (1, 30, 200, U, 13, 0, 50), (2, 10, 103, U, 13, 0, 500)]


def share(src, d):
    def output(rows=MADE_UP, tree=TREE, calls=CALLS_MADE_UP, made=CALLS_MADE_UP, errors=0, switch_at=1, more=0, end="end"):
        events = collections.Counter()
        for phase, cgroup, tgid, priv, _, _, n in made + STOPS_MADE_UP:
            events[phase, cgroup, tgid, priv] += n
        # every row has a power of 2, so a sum tells which rows are in it
        lines = [f"cgroup {a} {b}" for a, b in tree.items()] + ["syscall " + " ".join(map(str, c)) for c in calls]
        lines += ["exception " + " ".join(map(str, c)) for c in TRAPS_MADE_UP] + ["classes alu indirect vload"] + [" ".join(shares.Row._fields)]
        lines += [f"{p} 0 {c} {pid} {pid} {priv} {k} {1 << i} {events[p, c, pid, priv]} {1000 + i} {(1 << i) - i}:{i}:0 0:{i}:0 x" for i, (p, c, pid, priv, k, *_) in enumerate(rows)]
        (d / "made-up").write_text("\n".join([*lines, f"{end} executed={(1 << len(rows)) + 6 + more} trapped=7 switch_at={switch_at} errors={errors} pages=9 seen=8", ""]))
        r = subprocess.run([sys.executable, src / "share.py", d / "made-up", "10", "20"], capture_output=True, text=True)
        return r.returncode, r.stdout, r.stderr.strip()

    code, out, err = output()
    if code:
        return [f"refuses a good output: {err[-300:]}"], None
    got, bad = json.loads(out), []
    for k, name in enumerate(("container", "whole system"), 5):
        want = {x: sum(1 << i for i, r in enumerate(MADE_UP) if r[k] == x) for x in ("user", "kernel", "timer", "idle", "server", "firmware", "virtual machine")}
        want["kernel share"] = want["kernel"] / (want["kernel"] + want["user"])
        bad += [f"{name}: {x} {got[name].get(x)}, not {n}" for x, n in want.items() if got[name].get(x) != n]
    calls = got["system calls of the container"]
    bad += [f"system calls {calls}, not 64: 11 and 124: 12"] * (calls != {"64": 11, "124": 12})
    later, late = [(3, *r[1:]) for r in MADE_UP], [(3, *c[1:]) for c in CALLS_MADE_UP[:3]]
    away = dict(tree={k: v for k, v in TREE.items() if k not in (20, 21)}, rows=[r for r in MADE_UP if r[1] not in (20, 21)])
    kept = [c for c in CALLS_MADE_UP if c[1] != 20]
    # the rows of the container are 0 to 3; row i has i indirect branches and 1000 + i bytes
    # process 100 runs a virtual machine: rows 0, 3, 4, 5 and 24, and 20 and 21 in it; it has stopped 6 + 9 times
    want = {"virtual machine of the container": {"VU-mode": 1 << 20, "VS-mode": 1 << 21, "S-mode": 1 << 3, "U-mode": 1, "M-mode": 1 << 5 | 1 << 24, "timer": 1 << 4, "stops": 15},
            "user share of the listed functions": [0, 1 / 3, 0], "pages of the list, seen": [9, 8], "exceptions of the container": {"8 VU": 6, "10 VS": 7, "13 kernel": 5, "13 user": 3, "13 user marks": 4}, "vector bytes": 4006, "vector share": 0,
            "instructions of the container": {"user": {"alu": 2, "indirect": 1, "vload": 0}, "kernel": {"alu": 7, "indirect": 5, "vload": 0}},
            "indirect branches per 1000": {"both": 6000 / 15, "user": 1000 / 3, "kernel": 5000 / 12}}
    bad += [f"{k}: {got[k]}, not {v}" for k, v in want.items() if got[k] != v]
    for what, change, reason in (
            ("an error in the plugin", dict(errors=1), "1 errors"), ("no switch of processes", dict(switch_at=0), "__switch_to"),
            ("an instruction too many", dict(more=1), "instructions, not"), ("a cgroup without one above", dict(tree={**TREE, 30: 0}), "2 cgroups without"),
            ("a cgroup above that is not known", dict(tree={**TREE, 30: 99}), "cgroup 30 is not below"), ("no end", dict(end="en"), "not complete"),
            ("a system call lost", dict(calls=CALLS_MADE_UP[1:]), "by number"), ("no server", dict(**away, calls=kept, made=kept), "no cgroup 20"),
            ("nothing in the container", dict(rows=[r for r in later if r[:3] != (3, 10, 100) or r[3] != U] + [later[0]], calls=late, made=late), "nothing ran")):
        code, out, err = output(**change)
        bad += [f"{what}: exit code {code}, {err[-200:]!r}, not {reason!r}"] * (code != 1 or not err.startswith("void: ") or not err.startswith(f"void: {reason}") and reason not in err.split(";")[0])
    return bad, json.dumps(got)


def run_all(name, src, tools, image, start, include):
    """All items as the status file of this name, with the machine that start() gives and the plugin built for its QEMU"""
    items = []
    try:
        with tempfile.TemporaryDirectory() as d:
            offsets = btf.offsets((image / "Image").read_bytes(), FIELDS)
            items.append(status.item("offsets", "PASS", evidence=str(offsets)))
            run = simulate(pathlib.Path(d), offsets, tools, src, image, start, plugin(pathlib.Path(d) / "count.lib", src, include))
        for f in (tree, user, place, counter, kernel, wait, switch, others, timer, syscalls, mix, inside, faults, machine, total):
            bad, log = f(*run)
            more = f" and {len(bad) - 3} more" if len(bad) > 3 else ""
            items.append(status.item(f.__name__, "FAIL" if bad else "PASS", reason="; ".join(bad[:3]) + more or None, evidence=log))
        with tempfile.TemporaryDirectory() as d:
            for item, (bad, log) in ("classes", classes(src, tools, pathlib.Path(d))), ("share", share(src, pathlib.Path(d))):
                items.append(status.item(item, "FAIL" if bad else "PASS", reason="; ".join(bad[:3]) or None, evidence=log))
    except (boot.Broken, shares.Void, OSError, ValueError) as e:
        items.append(status.item(ITEMS[len(items)], "FAIL", reason=str(e.args[0] if isinstance(e, boot.Broken) else e)[-1500:]))
    items += [status.item(n, "NOT_RUN", reason=f"{items[-1]['id']} failed") for n in ITEMS[len(items):]]
    return status.write(name, items)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tools", type=pathlib.Path, default=boot.TOOLS)
    ap.add_argument("--src", type=pathlib.Path, default=SRC)
    ap.add_argument("--image", type=pathlib.Path, default=boot.IMAGE)
    a = ap.parse_args()
    return run_all("count", a.src, a.tools, a.image, command, boot.TOOLS / "qemu/include")


if __name__ == "__main__":
    sys.exit(main())
