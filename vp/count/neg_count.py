#!/usr/bin/env python3
"""Negative tests of count. The baseline has to pass first. Then break the plugin, the guest or the kernel image in one place:
exactly the items concerned must not be PASS, and the first of them must say what is expected. An item with ? may be PASS or not:
it depends on what the kernel does in between."""
import json
import os
import pathlib
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

import check
from check import ROOT, SRC, boot

OUT = ROOT / "build/neg/count"


def run(name, **where):
    """{item: (status, reason)}"""
    d = OUT / name
    args = [x for k, v in where.items() for x in (f"--{k}", str(v))]
    r = subprocess.run([sys.executable, ROOT / "flow/status.py", "run", "count", "--", sys.executable, SRC / "check.py", *args],
                       capture_output=True, text=True, env={**os.environ, "STATUS_DIR": str(d.relative_to(ROOT))})
    try:
        return {i["id"]: (i["status"], i["reason"] or "") for i in json.loads((d / "count.json").read_text())["items"]}
    except (OSError, ValueError):
        return {"no status file": ("FAIL", r.stdout + r.stderr)}


def source(name, file, old, new):
    """A copy of the sources with one change."""
    d = OUT / name / "src"
    d.mkdir(parents=True)
    for f in ("count.c", "classes.h", "guest.c", "guest.S", "share.py", "functions.py"):
        shutil.copy(SRC / f, d)
    text = (d / file).read_text()
    if text.count(old) != 1:
        raise SystemExit(f"{name}: {old!r} is {text.count(old)} times in {file}, not once")
    (d / file).write_text(text.replace(old, new))
    return dict(src=d)


def image():
    """The kernel with another name for a structure in its type data; it would still boot."""
    d = OUT / "image"
    d.mkdir()
    data = (boot.IMAGE / "Image").read_bytes()
    (d / "Image").write_bytes(data.replace(b"\0css_set\0", b"\0css_sat\0"))
    return dict(image=d)


def without(*extensions):
    """QEMU without instructions that wait: without pause it is a no-op, and without wrs.nto the kernel takes pause."""
    d = OUT / "-".join(extensions)
    (d / "qemu/bin").mkdir(parents=True)
    (d / "riscv64-elf-gcc").symlink_to(boot.TOOLS / "riscv64-elf-gcc")
    exe = d / "qemu/bin/qemu-system-riscv64"
    exe.write_text(f"""#!/bin/bash
exec '{boot.TOOLS / "qemu/bin/qemu-system-riscv64"}' "${{@/%num-triggers=0/num-triggers=0{''.join(f',{e}=false' for e in extensions)}}}"
""")
    exe.chmod(0o755)
    return dict(tools=d)


ALL = list(check.ITEMS[1:])
CASES = [  # what is broken, the reason of the first item must have this, the items that are not PASS, (file, old, new)
    ("an instruction that traps counts", "known answer", ["user", "counter", "mix", "inside", "machine"], ("count.c", "    flush(h, class);\n", "    flush(h, -1);\n")),
    ("an instruction that an interrupt delays does not count", "but instret says", ["user?", "counter", "kernel?", "mix?", "inside?", "machine?", "total"], ("count.c", "    if (!interrupt && !(cause < 32", "    if (!(cause < 32")),
    ("every instruction counts twice", "known answer", ["user", "counter", "kernel", "wait", "mix", "machine"], ("count.c", "INLINE_ADD_U64, insns[class], 1)", "INLINE_ADD_U64, insns[class], 2)")),
    ("every system call counts twice", "known answer", ["user", "wait", "total"], ("count.c", "                record(h)->events++;\n", "                record(h)->events += 2;\n")),
    ("cgroup and name are not read before the return to user mode", "known answer", ["user", "place", "wait", "syscalls", "mix", "machine"], ("count.c", "        if (!h->depth) {\n            process(h);\n        }\n", "")),
    ("the process is the one before, until it returns to user mode", "reader: ", ["switch"], ("count.c", "    h->task = reg(h->x[11]);\n    h->depth = 0;\n    set_kind(h);\n    process(h);", "    process(h);\n    h->task = reg(h->x[11]);\n    h->depth = 0;\n    set_kind(h);")),
    ("the switch of processes is not seen", "is below None", ["tree", "user", "place", "kernel", "wait", "switch", "others", "syscalls", "mix", "faults", "machine", "total"], ("count.c", "SWITCH = 0x822e", "SWITCH = 0x823e")),
    ("the return to user mode is not seen", "known answer", ["user", "kernel", "wait", "mix", "inside", "faults", "machine", "total"], ("count.c", "    h->key.priv = reg(h->priv);\n", "")),
    ("a device interrupt is taken for the timer", "with timer interrupts only []", ["kernel", "timer"], ("count.c", "S_TIMER = 5", "S_TIMER = 9")),
    ("only the first interrupt of a trap counts", "but the kernel says", ["timer"], ("count.c", "if (interrupt && h->depth) {", "if (interrupt && h->depth && h->traps[h->depth - 1] != INTERRUPT) {")),
    ("a trap has no end", "known answer", ["user", "place", "kernel", "wait", "timer", "syscalls", "mix", "machine", "total"], ("count.c", "            h->depth--;\n", "")),
    ("user mode after an interrupt still belongs to it", " timer interrupts; ", ["kernel", "timer", "machine?", "total"], ("count.c", "            process(h);\n        }\n        set_kind(h);\n", "            process(h);\n        }\n")),
    ("the way to a timer interrupt counts as work for the process", "not all the same", ["kernel"], ("count.c", "!interrupt ? EXCEPTION : cause == S_TIMER ? TIMER : INTERRUPT", "EXCEPTION")),
    ("a combination is lost in the output", "instructions, not", ["total"], ("count.c", "        Key *k = &((Record *)r)->key;\n", "        Key *k = &((Record *)r)->key;\n        if (k->hart == 5 && k->priv == M) continue;\n")),
    ("the output has no end", "output of the plugin is not complete", ALL, ("count.c", '    fprintf(out, "end ', '    fprintf(stdout, "end ')),
    ("the plugin does not start", "exit code 1", ALL, ("count.c", "    if (!out || ", "    if (out || ")),
    ("the plugin does not compile", "error: ", ALL, ("count.c", "static FILE *out;", "static FILE *out")),
    ("the kernel's work for a process goes to the root cgroup", "(1, 20), (31, 20)", ["place", "kernel", "switch", "others?", "machine"], ("count.c", "            process(h);\n        }\n        if (h->depth == DEPTH) {", "            process(h);\n            h->key.cgroup = 1;\n        }\n        if (h->depth == DEPTH) {")),
    ("a switch keeps the cgroup of the process before", "in (cgroup, phase) [", ["place", "switch", "others", "machine"], ("count.c", "    h->depth = 0;\n    set_kind(h);\n    process(h);", "    h->depth = 0;\n    set_kind(h);\n    uint64_t old = h->key.cgroup;\n    process(h);\n    h->key.cgroup = old;")),
    ("the kernel's work goes to process 1", "(1, 1)", ["place", "kernel", "syscalls", "machine"], ("count.c", "            process(h);\n        }\n        if (h->depth == DEPTH) {", "            process(h);\n            h->key.pid = h->key.tgid = 1;\n        }\n        if (h->depth == DEPTH) {")),
    ("idle counts for the process that ran last", "no instructions of the idle task", ["others"], ("count.c", "    h->task = reg(h->x[11]);\n", "    uint64_t next = reg(h->x[11]);\n    int pid = 0;\n    mem(next + offset[PID], &pid, 4);\n    if (!pid) {\n        return;\n    }\n    h->task = next;\n")),
    ("kernel threads count for the process that ran last", "no instructions of kworkers", ["kernel?", "others"], ("count.c", "    h->task = reg(h->x[11]);\n", "    uint64_t next = reg(h->x[11]);\n    char comm[16] = {0};\n    mem(next + offset[COMM], comm, 16);\n    if (!strncmp(comm, \"kworker\", 7)) {\n        return;\n    }\n    h->task = next;\n")),
    ("page faults are taken for timer interrupts", "phase 15: ", ["kernel", "timer"], ("count.c", "!interrupt ? EXCEPTION : cause", "!interrupt ? (cause == ECALL_U ? EXCEPTION : TIMER) : cause")),
    ("a timer interrupt in a system call counts as work", "not all the same", ["kernel"], ("count.c", "i < h->depth; i++", "i < h->depth && i < 1; i++")),
    ("instructions of other interrupts count as those of the timer", "no instructions for other interrupts", ["others", "timer"], ("count.c", "            h->key.kind = h->traps[i];\n", "            h->key.kind = TIMER;\n")),
    ("only interrupts of the timer are counted", "0 other interrupts", ["timer"], ("count.c", "            record(h)->events++;\n            h->key.kind = kind;", "            record(h)->events += interrupt == S_TIMER;\n            h->key.kind = kind;")),
    ("a process inherits the timer interrupt of the one before", "instructions for 0 timer interrupts", ["timer", "total?"], ("count.c", "    h->task = reg(h->x[11]);\n    h->depth = 0;\n    set_kind(h);\n    process(h);", "    h->task = reg(h->x[11]);\n    process(h);")),
    ("a page fault in a system call is taken for a timer interrupt", "instructions for 0 timer interrupts", ["timer"], ("count.c", "!interrupt ? EXCEPTION : cause", "!interrupt ? (before == S ? TIMER : EXCEPTION) : cause")),
    ("kernel threads and idle are in the cgroup of the process before", "swapper/", ["others"], ("count.c", "    h->task = reg(h->x[11]);\n    h->depth = 0;\n    set_kind(h);\n    process(h);", "    h->task = reg(h->x[11]);\n    h->depth = 0;\n    set_kind(h);\n    uint64_t old = h->key.cgroup;\n    process(h);\n    if (h->key.cgroup == 1) {\n        h->key.cgroup = old;\n    }")),
    ("other interrupts belong to no process", "(1, 20), ", ["place", "others"], ("count.c", "k->phase, k->hart, k->cgroup,", "k->phase, k->hart, k->kind == INTERRUPT ? 1 : k->cgroup,")),
    ("the firmware counts as kernel", "no instructions of the firmware", ["others", "machine"], ("count.c", "k->pid, k->priv,", "k->pid, MIN(k->priv, S),")),
    ("a phase begins only on the hart that marks it", "(31, 0)", ["place", "timer?", "syscalls"], ("count.c", "    for (int i = 0; i < qemu_plugin_num_vcpus(); i++) {  // the", "    for (int i = hart; i <= (int)hart; i++) {  // the")),
    ("every cgroup is below the root", "is below 1, not", ["tree"], ("count.c", "g_memdup2(&up, 8)", "g_memdup2(&(uint64_t){id != 1}, 8)")),
    ("a name is written as it is", "output of the plugin is not complete", ALL, ("count.c", "mix->str, name);", "mix->str, comm);")),
    ("an sret that is refused counts", "1 errors in the plugin", ["total"], ("count.c", "    if ((h->key.priv & 3) == U) {\n        return;  // it", "    if (h->key.priv == V) {\n        return;  // it")),
    ("one instruction more per round", "known answer", ["user", "kernel?", "inside", "machine"], ("guest.S", "1:addi  t0, t0, -1          // from here\n", "1:addi  t0, t0, -1          // from here\n  nop\n")),
    ("one system call more", "known answer", ["user", "syscalls", "inside", "machine"], ("guest.S", "2:li    a7, 173             // getppid\n", "  addi  t1, t1, 1\n2:li    a7, 173             // getppid\n")),
    ("the process stays in its cgroup", "known answer", ["user", "place", "syscalls"], ("guest.c", '    set(i % 3 == 1 ? "/cg/a/cgroup.procs" : "/cg/b/cgroup.procs", "0");  // and once more, now in another one\n', "")),
    ("every process stays on one hart", "ran on more than one hart", ["user", "syscalls"], ("guest.c", "if (pid) continue;", "if (pid) continue;\n    on(i % 8);")),
    ("one instruction more than the counter sees", "but instret says", ["counter"], ("guest.S", "4:rdinstret t4\n", "4:rdinstret t4\n  nop\n")),
    ("no phase without a timer interrupt", "without interrupts []", ["kernel"], ("guest.S", "  rdinstret t3              // the first of the phase\n", "  rdinstret t3\n  li    a0, 3000000\n")),
    ("no timer interrupt in the kernel", "9 or 11 have to be there", ["kernel"], ("guest.c", '  put("INSTRET 9")', '  if (!sys(CLONE, 17, 0, 0, 0, 0)) {\n    name("beside");\n    for (long i = 0; i < 8000000; i++) asm volatile("");\n    sys(EXIT, 0, 0, 0, 0, 0);\n  }\n  put("INSTRET 9")')),
    ("system calls are counted under their first argument", "known answer", ["syscalls"], ("count.c", "reg(h->x[17])", "reg(h->x[10])")),
    ("system calls belong to the root cgroup", "known answer", ["syscalls"], ("count.c", "what, h->key.phase, h->key.cgroup,", "what, h->key.phase, (uint64_t)1,")),
    ("a repeated system call counts once", "known answer", ["syscalls", "faults", "machine", "total"], ("count.c", "GPOINTER_TO_SIZE(g_hash_table_lookup(traps, line)) + 1)", "1)")),
    ("share: the timer counts as kernel", "container: kernel", ["share"], ("share.py", '"timer" if r.kind == TIMER else ', "")),
    ("share: idle counts as kernel", "whole system: kernel", ["share"], ("share.py", '"idle" if r.pid == 0 and r.kind == PLAIN else ', "")),
    ("share: interrupts of an idle hart count as idle", "whole system: kernel", ["share"], ("share.py", "r.pid == 0 and r.kind == PLAIN", "r.pid == 0")),
    ("share: the server counts as part of the system", "whole system: user", ["share"], ("share.py", '"server" if r.cgroup in serving else', '"server" if False else')),
    ("share: the firmware counts as kernel", "container: kernel", ["share"], ("share.py", '"firmware" if r.priv == M else ', "")),
    ("share: cgroups below the container are left out", "container: user", ["share"], ("share.py", "if top in line(tree, c)}", "if top == c}")),
    ("share: the container is counted during the sync", "container: user", ["share"], ("share.py", "if r.phase == RUN and r.cgroup in inside:", "if r.phase in (RUN, SYNC) and r.cgroup in inside:")),
    ("share: the system is not counted during the sync", "whole system: user", ["share"], ("share.py", "if r.phase in (RUN, SYNC):", "if r.phase == RUN:")),
    ("share: the start of the guest counts", "whole system: user", ["share"], ("share.py", "if r.phase in (RUN, SYNC):", "if r.phase < 3:")),
    ("share: kernel divided by user", "container: kernel share", ["share"], ("share.py", 'x["kernel"] / (x["kernel"] + x["user"])', 'x["kernel"] / x["user"]')),
    ("share: system calls of all phases", "system calls ", ["share"], ("share.py", "if c.phase == RUN and c.cgroup", "if c.cgroup")),
    ("share: errors of the plugin are not looked at", "an error in the plugin: exit code 0", ["share"], ("share.py", '* bool(end["errors"])', "* 0")),
    ("share: the sum is not looked at", "an instruction too many: exit code 0", ["share"], ("share.py", '* (n != end["executed"] - end["trapped"])', "* 0")),
    ("share: the switch of processes is not looked at", "no switch of processes: exit code 0", ["share"], ("share.py", '* (not end["switch_at"])', "* 0")),
    ("share: a second root is not seen", "a cgroup without one above: exit code 1", ["share"], ("share.py", "* (len(roots) != 1)", "* 0")),
    ("share: a cgroup without a way to the root is not seen", "a cgroup above that is not known: exit code 0", ["share"], ("share.py", "if line(tree, c)[-1:] != roots[:1]]", "if not c]")),
    ("share: system calls are not compared", "a system call lost: exit code 0", ["share"], ("share.py", "* (by_number != by_process)", "* 0")),
    ("share: a container in which nothing ran", "nothing in the container: exit code 1", ["share"], ("share.py", 'if not box["user"] or not box["kernel"]:', "if False:")),
    ("share: refuses every output", "refuses a good output", ["share"], ("share.py", "    if bad:\n        raise Void", "    if True:\n        raise Void")),
    ("an instruction that traps is taken for an alu one", "known answer", ["user?", "mix", "inside", "total"], ("count.c", "    flush(h, class);\n", "    flush(h, class < 0 ? -1 : C_alu);\n")),
    ("an illegal instruction is taken for the last one that can trap", "known answer one load", ["mix"], ("count.c", "cause == ILLEGAL ? ", "cause == 99 ? ")),
    ("a far call counts as indirect", "known answer", ["mix"], ("count.c", "&& far(at, word, before)", "&& far(at, word, before) && 0")),
    ("a jalr after any auipc is a far call", "known answer", ["mix"], ("count.c", "== 0x17 && (int)(before >> 7 & 31) == base", "== 0x17 && base")),
    ("a jalr at the start of a block is never a far call", "known answer", ["mix"], ("count.c", "    if (!before) {  // the", "    if (0) {  // the")),
    ("returns count as indirect", "known answer", ["mix", "classes"], ("classes.h", "rd != 5 ? C_ret", "rd != 5 && 0 ? C_ret")),
    ("lr counts as amo", "known answer", ["mix", "classes"], ("classes.h", "w >> 27 == 2 ? C_lr : ", "")),
    ("vector stores count as loads", "known answer", ["mix", "classes"], ("classes.h", "C_fstore : C_vstore", "C_fstore : C_vload")),
    ("c.mul counts as alu", "c.mul", ["classes"], ("classes.h", "(w & 0xfc60) == 0x9c40 ? C_muldiv : C_alu", "C_alu")),
    ("vclmul counts as vector", "vclmul", ["classes"], ("classes.h", "(w >> 27) == 6 &&", "(w >> 27) == 99 &&")),
    ("an sfence.vma of the kernel counts for the firmware", "0 sfence.vma for 600 mprotect", ["mix"], ("count.c", "            r->n[c] += n;\n", "            int priv = h->key.priv;\n            h->key.priv = c == C_sfence && priv == S ? M : priv;\n            record(h)->n[c] += n;\n            h->key.priv = priv;\n")),
    ("sfence.vma counts as a fence", "sfence.vma for 600 mprotect", ["mix", "classes"], ("classes.h", "f7 == 0x09 || f7 == 0x0b", "f7 == 0x0b")),
    ("bytes before a trap count twice", "bytes of vector loads", ["mix"], ("count.c", "            h->bytes -= vector_bytes(h, h->vector);\n", "")),
    ("fields of a segment are not counted", "bytes of vector loads", ["mix"], ("count.c", "(end - start) * size * fields", "(end - start) * size")),
    ("whole registers count as vl elements", "bytes of vector loads", ["mix"], ("count.c", "if (mode == 0 && unit == 8)", "if (mode == 9)")),
    ("a mask counts as vl bytes", "bytes of vector loads", ["mix"], ("count.c", "end = (end + 7) / 8;", "")),
    ("inside: a trap in a listed function counts", "mix(): ", ["inside"], ("count.c", "trapping, class | group << 8)", "trapping, class)")),
    ("inside: the first vector instruction counts twice", "mix(): ", ["inside"], ("count.c", "class = class == (last & 0xff) ? last : class;", "class = cause != ILLEGAL ? last : class;")),
    ("inside: the last instruction of a function is left out", "mix(): ", ["inside"], ("functions.py", "PAGE) - 1\n", "PAGE) - 5\n")),
    ("inside: a function ends at the next label", "mix(): ", ["inside"], ("functions.py", "\\w+ FUNC +", "\\w+ (?:FUNC|NOTYPE) +")),
    ("inside: the hash of the list is another one", "0 of the ", ["inside"], ("functions.py", "0xcbf29ce484222325", "0xcbf29ce484222327")),
    ("inside: the groups are mixed up", "mix(): ", ["inside"], ("count.c", "N_CLASSES + group - 1", "COUNTERS - group")),
    ("inside: an expression that finds nothing is accepted", "does not say 'no function for", ALL, ("functions.py", "    if missing:\n", "    if False:\n")),
    ("inside: AES_encrypt is not in the list", "functions.py without None", ALL, ("functions.py", 'r"AES_encrypt|AES_set', 'r"AES_set')),
    ("inside: a library without GHASH is accepted", "functions.py without gcm_ghash_4bit", ALL, ("functions.py", 'r"gcm_ghash_4bit|_nettle_ghash_update",', "")),
    ("inside: symbols of another build are accepted", "does not say 'is not of the build of", ALL, ("functions.py", "or build(file) != build(symbols)", "or False")),
    ("share: functions of all cgroups", "user share of the listed", ["share"], ("share.py", "zip(*(r.inside for r in rows if r.phase == RUN and r.cgroup in inside and r.priv == U))", "zip(*(r.inside for r in rows if r.priv == U))")),
    ("all page faults are for the marks", "phase 15: 0 page faults", ["faults"], ("count.c", "only_marks(h, cause));", "(only_marks(h, cause) || 1));")),
    ("no page fault is for the marks", "phase 21: 0 page faults", ["faults"], ("count.c", "only_marks(h, cause));", "only_marks(h, cause) * 0);")),
    ("a fault at the first fetch after sret belongs to the kernel", "page faults at a fetch", ["faults", "machine"], ("count.c", "(reg(h->sstatus) >> SPP & 1) |", "(before & 1) |")),
    ("exceptions that the firmware gets first are lost", "illegal instructions of the process", ["faults", "machine"], ("count.c", "    if (!interrupt) {  // also", "    if (!interrupt && now == S) {  // also")),
    ("the marks are not cleared", "phase 21: 0 page faults", ["faults"], ("guest.c", '  set("/proc/self/clear_refs", "1");\n', "")),
    ("one page less is read", "phase 21: ", ["faults"], ("guest.c", "  for (long i = 0; i < PAGES; i++) *(vol", "  for (long i = 0; i < PAGES - 1; i++) *(vol")),
    ("share: exceptions of all cgroups", "exceptions of the container", ["share"], ("share.py", "if x.phase == RUN and x.cgroup in inside", "if x.phase == RUN")),
    ("share: faults for the marks are not told apart", "exceptions of the container", ["share"], ("share.py", "{' marks' * x.marks}", "")),
    ("share: indirect branches of 1000 user instructions only", "indirect branches per 1000", ["share"], ("share.py", 'both = mix["user"] + mix["kernel"]', 'both = mix["user"]')),
    ("share: vector bytes of all cgroups", "vector bytes", ["share"], ("share.py", "            moved += r.bytes\n", "        moved += r.bytes\n")),
    ("machine: a change of tp in its kernel is a switch of processes", "errors in the plugin", ["total"], ("count.c", "    if (h->key.priv != S) {\n        return;  // the kernel", "    if (0) {\n        return;  // the kernel")),
    ("machine: a stop is a trap of the process", "it has stopped 0 times", ["machine"], ("count.c", "if (now == S && before & V) {", "if (now == S && before & V && 0) {")),
    ("machine: a trap from it is one from the kernel", "the virtual machine", ["machine"], ("count.c", "|| reg(h->hstatus) >> SPV & 1 ? V : 0", "? V : 0")),
    ("machine: a fault at its first fetch in user mode belongs to its kernel", "page faults at a fetch", ["faults", "machine"], ("count.c", "    if ((now & 3) == S) {", "    if (now == S) {")),
    ("machine: it counts as the guest", "of the virtual machine: 0", ["machine", "total"], ("count.c", "    h->key.priv = reg(h->priv);\n", "    h->key.priv = reg(h->priv) & 3;\n")),
    ("machine: an sret that is refused in its user mode counts", "user mode of the virtual machine", ["machine", "total"], ("count.c", "    if ((h->key.priv & 3) == U) {\n        return;  // it", "    if (h->key.priv == U) {\n        return;  // it")),
    ("machine: the work of KVM goes to process 1", "KVM and the program that runs it are in", ["machine"], ("count.c", "        record(h)->events++;  // KVM", "        record(h)->events++;\n        h->key.cgroup = h->key.pid = h->key.tgid = 1;  // KVM")),
    ("machine: it belongs to process 1", "the virtual machine is in", ["machine"], ("count.c", "k->cgroup, k->tgid, k->pid, k->priv,", "k->cgroup, k->priv & V ? 1 : k->tgid, k->priv & V ? 1 : k->pid, k->priv,")),
    ("machine: stops are not counted", "it has stopped 0 times", ["machine"], ("count.c", "        record(h)->events++;  // KVM", "        // KVM")),
    ("machine: its kernel has one instruction more per turn", "the kernel of the virtual machine", ["machine"], ("guest.S", "2:csrr  t1, 0xdb0", "2:nop\n  csrr  t1, 0xdb0")),
    ("machine: no other process on the hart", "work(): ", ["inside", "machine"], ("guest.c", '    work(30 * ROUNDS, 1, 1, area, "rival");\n', "")),
    ("machine: there is no KVM", "did not get to its end", ALL, ("guest.c", "module_end - module, ", "0, ")),
    ("share: a virtual machine counts as kernel", "container: kernel", ["share"], ("share.py", '"virtual machine" if r.priv in (VU, VS) else ', "")),
    ("share: classes with those of a virtual machine", "instructions of the container", ["share"], ("share.py", "r.priv in (U, S) and r.kind", "r.priv != M and r.kind")),
    ("share: all processes run the virtual machine", "virtual machine of the container", ["share"], ("share.py", "r.tgid in hosts and r.priv == priv", "r.priv == priv")),
    ("share: virtual machines outside of the container", "virtual machine of the container", ["share"], ("share.py", "mine = [r for r in rows if r.phase == RUN and r.cgroup in inside]", "mine = [r for r in rows if r.phase == RUN]")),
    ("share: the firmware in a timer interrupt is not in M-mode", "virtual machine of the container", ["share"], ("share.py", " or priv == M))", "))")),
    ("share: exceptions of a virtual machine are the kernel's", "exceptions of the container", ["share"], ("share.py", "VU: 'VU', VS: 'VS'", "")),
    ("the guest cannot make its cgroups", "did not get to its end", ALL, ("guest.c", '(long)"cgroup2"', '(long)"cgroup3"')),
]


def main():
    shutil.rmtree(OUT, ignore_errors=True)
    OUT.mkdir(parents=True)
    base = run("base")
    if {k: v for k, (v, _) in base.items()} != dict.fromkeys(check.ITEMS, "PASS"):
        print(f"baseline is not usable: {base}")
        return 1
    cases = [(n, text, want, source(f"case{i}", *change)) for i, (n, text, want, change) in enumerate(CASES)]
    cases += [("the kernel has no type data for a structure", "css_set.dfl_cgrp", list(check.ITEMS), image()),
              ("the harts do not give way when they wait", "in the kernel for an mprotect", ["wait", "timer?"], without("zawrs", "zihintpause")),
              ("the harts do not give way with pause", "in user mode for an answer", ["wait"], without("zihintpause")),
              ("no QEMU", "No such file", ALL, dict(tools=OUT / "nothing"))]
    (OUT / "nothing").mkdir()
    (OUT / "nothing/riscv64-elf-gcc").symlink_to(boot.TOOLS / "riscv64-elf-gcc")
    failed = 0
    with ThreadPoolExecutor(6) as pool:  # QEMU needs one core for each
        for (name, text, want, _), got in zip(cases, pool.map(lambda c: run(f"run{c[0]}", **c[1][3]), enumerate(cases))):
            red = [k for k, (v, _) in got.items() if v != "PASS"]
            sure, maybe = [w for w in want if w[-1] != "?"], {w[:-1] for w in want if w[-1] == "?"}
            ok = [k for k in red if k not in maybe] == sure and got[sure[0]][0] == "FAIL" and text in got[sure[0]][1]
            failed += not ok
            print(f"  {'PASS' if ok else 'FAIL'}  {name:<62} {', '.join(red)}", flush=True)
            if not ok:
                print(f"        wanted {want} {text!r}, got {[(k, got[k][0], got[k][1][:300]) for k in red][:3]}")
    print(f"neg-count: {len(cases) - failed}/{len(cases)} PASS")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
