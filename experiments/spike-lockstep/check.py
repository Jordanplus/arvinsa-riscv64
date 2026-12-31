#!/usr/bin/env python3
"""Trial A: Spike in lockstep with a core. The core is QEMU here, the programs are that of `make instret` and edges.S.

First the untouched events must be the same at every level of spec/isa.py. Then one error at a time is put into them, or into
the running core, and the comparison must stop at that event, for that reason. Anything else, a crash too, is a failure.

Usage: check.py [DIR]      keeps the programs and the events in DIR
"""
import importlib.util
import pathlib
import re
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent.parent
_s = importlib.util.spec_from_file_location("instret_check", ROOT / "vp/instret/check.py")
instret = importlib.util.module_from_spec(_s)
_s.loader.exec_module(instret)
TOOLS, isa, probe = instret.TOOLS, instret.isa, instret.probe

CSRS = "".join(re.findall(r'"([^"]*)"', re.search(r"CSRS\[\] = (.*?);", (HERE / "lockstep.cc").read_text(), re.S)[1])).split()
LABELS = {}  # of edges.S -> address
EVENTS = {"short": 360000, "edges": 700}  # at least; so that a short run is not taken for the whole
# How often a rule let the core differ, or something was not compared. More of them must not go unnoticed.
RULES = {
    "short": {
        "causes for misaligned atomics": 200,
        "events in a guest, without the CSRs of the host that have another set for the guest": 18426,
        "events with medeleg bit 18 set, which Spike does not have": 6122,
        "first parts of an access that failed in its second page, done or not": 64,
        "instructions right before a trap, whose CSRs are compared after the trap": 738,
        "interrupts with cause 1, when is up to the core": 200,
        "interrupts with cause 5, when is up to the core": 210,
        "reads of cycle": 200,
        "reads of mcycle": 4,
        "reads of mip, only the bits of devices": 656,
        "reads of time": 610,
        "start: all other registers are taken from the core": 1,
        "times FS not dirty after an instruction that changed no floating-point state": 288,
        "times the transformed instruction in mtinst or htinst, zero in Spike": 1065,
        "times vl after a fault-only-first load, only its range is checked": 200,
        "values of loads from devices": 3261,
        "values of minstret at a trap; the next instruction has it": 3876,
    },
    "edges": {
        "first parts of an access that failed in its second page, done or not": 17,
        "instructions right before a trap, whose CSRs are compared after the trap": 2,
        "interrupts with cause 5, when is up to the core": 1,
        "reads of cycle": 2,
        "reads of mcycle": 1,
        "reads of mip, only the bits of devices": 5,
        "reads of sip, only the bits of devices": 1,
        "reads of time": 2,
        "start: all other registers are taken from the core": 1,
        "times FS not dirty after an instruction that changed no floating-point state": 1,
        "times the transformed instruction in mtinst or htinst, zero in Spike": 19,
        "values of loads from devices": 0,
        "values of minstret at a trap; the next instruction has it": 23,
    },
}
CANDIDATE = {"events with medeleg bit 18 set, which Spike does not have": None, "values of minstret at a trap; the next instruction has it": 4276}


def sh(*cmd, **kw):
    r = subprocess.run([str(x) for x in cmd], capture_output=True, text=True, timeout=60, **kw)
    if r.returncode:
        raise SystemExit(f"FAIL {cmd[0]}: exit code {r.returncode}\n{r.stdout[-500:]}{r.stderr[-2000:]}")
    return r.stdout


def build(d):
    glib = sh("pkg-config", "--cflags", "glib-2.0").split()
    sh("cc", "-shared", "-fPIC", "-O2", "-Wall", "-Wextra", "-Wno-unused-parameter", "-Werror", "-Wl,-undefined,dynamic_lookup",
       f"-I{TOOLS}/qemu/include", *glib, HERE / "events.c", "-o", d / "events.so")
    sh("c++", "-std=c++20", "-O2", "-Wall", "-Wextra", "-Werror", "-isystem", TOOLS / "spike/include", HERE / "lockstep.cc",
       f"-L{TOOLS}/spike/lib", "-lriscv", f"-Wl,-rpath,{TOOLS}/spike/lib", "-o", d / "lockstep")
    gnu = f"{TOOLS}/riscv64-elf-gcc/bin/riscv64-elf-"
    (d / "short").mkdir(exist_ok=True), (d / "edges").mkdir(exist_ok=True)
    instret.build(d / "short/elf", "short")
    sh(gnu + "gcc", "-nostdlib", "-march=rv64gc", "-mabi=lp64d", "-mcmodel=medany", "-T", probe.SRC / "link.ld", HERE / "edges.S", "-o", d / "edges/elf")
    for program in ("short", "edges"):
        sh(gnu + "objcopy", "-O", "binary", d / program / "elf", d / program / "image")
    LABELS.update((name, int(a, 16)) for a, _, name in (x.split() for x in sh(gnu + "nm", d / "edges/elf").splitlines()))


def core(d, program, level, *more):
    """The events of a run of QEMU, as lines"""
    cmd = probe.command("qemu", isa.Spec(), level, d / program / "elf", icount=True)
    out = d / program / f"{level}{''.join(more)}.events"
    text = sh(*cmd, "-accel", "tcg,one-insn-per-tb=on", "-plugin", ",".join([f"{d}/events.so", f"out={out}", f"csrs={':'.join(CSRS)}", *more]),
              stdin=subprocess.DEVNULL)
    if program == "short" and not more and not text.endswith("DONE\n"):
        raise SystemExit(f"FAIL the program did not end: {text[-200:]!r}")
    return out.read_text().splitlines(keepends=True)


def lockstep(d, program, level, lines):
    names = isa.Spec().level(level)
    _, isa_string, _, triggers, _ = probe.command("spike", isa.Spec(), level, "")
    r = subprocess.run([d / "lockstep", isa_string.removeprefix("--isa="), triggers.removeprefix("--triggers="),
                        "48" if "Sv48" in names else "39", d / program / "image"], input="".join(lines), capture_output=True, text=True, timeout=120)
    return r.returncode, r.stdout, r.stderr


# The errors. Each takes the lines and gives (lines, number of the event, field); find() is the first event that fits.
def find(lines, pattern, after=1000):
    for i in range(after, len(lines)):
        if re.search(pattern, lines[i]):
            return i
    raise LookupError(f"no event fits {pattern}")


def edit(pattern, new, field, **kw):
    """Change what the pattern finds"""
    def f(lines):
        i = find(lines, pattern, **kw)
        x = lines.copy()
        x[i] = re.sub(pattern, new, x[i], count=1)
        assert x[i] != lines[i]
        return x, i, field
    return f


def flip(m):
    """The last hex digit of the match with its lowest bit changed"""
    return m[0][:-1] + f"{int(m[0][-1], 16) ^ 1:x}"


def lines_changed(pattern, change, field, **kw):
    def f(lines):
        i = find(lines, pattern, **kw)
        return change(lines, i), i, field
    return f


def insert(text, field, where=r"^R \w+ \w+ \w+ 3 ", **kw):
    return edit(where, lambda m: m[0] + text + " ", field, **kw)


def bit(n):
    """The last hex digit of the match with this bit changed"""
    return lambda m: m[0][:-1] + f"{int(m[0][-1], 16) ^ 1 << n:x}"


def later(make, n=1):
    """The error is seen n events later"""
    def f(lines):
        x, i, field = make(lines)
        return x, i + n, field
    return f


def not_pending(lines):
    """An interrupt by software once more, right after the program is back from one: interrupts are on, but its bit is off"""
    i = find(lines, r"^I 8000000000000001 ")
    back = find(lines, r"^R \w+ 30200073 ", after=i) + 1
    pc = lines[back].split()[1]
    return lines[:back] + [re.sub(r"^(I \w+) \w+", rf"\1 {pc}", lines[i])] + lines[back:], back, "kind"


def xor(n):
    """The number that the match ends with, with these bits changed"""
    return lambda m: re.sub(r"\w+$", lambda v: f"{int(v[0], 16) ^ n:0{len(v[0])}x}", m[0])


def edge(label, pattern, new, field, more=0):
    """edit() for the line of edges.S with this label, or for one of those after it"""
    def f(lines):
        i = find(lines, rf"^(R|T \w+) {LABELS[label]:x} ", after=0) + more
        x = lines.copy()
        x[i] = re.sub(pattern, new, x[i])
        assert x[i] != lines[i], lines[i]
        return x, i, field
    return f


def no_timer(label):
    """A timer interrupt that comes before this instruction"""
    def f(lines):
        i = find(lines, rf"^R {LABELS[label]:x} ", after=0)
        return lines[:i] + [f"I 8000000000000005 {LABELS[label]:x} {LABELS['handler']:x} 3\n"] + lines[i:], i, "timer"
    return f


def byte_by_byte(m):
    v, p, data = (int(x, 16) for x in m.groups())
    return "".join(f" s:{v + i:x}:{p + i:x}:1:{data >> 8 * i & 255:x}" for i in range(8))


def medeleg_by_itself(lines):
    """While software may write bit 18, a CSR instruction on another CSR changes it"""
    i = find(lines, r"^R \w+ 302\w+73 .* medeleg=")
    value = int(re.search(r" medeleg=(\w+)", lines[i])[1], 16) ^ 1 << 18
    return edit(r"^R \w+ (?!30[02])\w+[7f]3 .*", lambda m: f"{m[0]} medeleg={value:016x}", "medeleg", after=i + 1)(lines)


def too_early(lines):
    """The time is one less than stimecmp was at the interrupt"""
    due = int(re.search(r" stimecmp=(\w+)", lines[find(lines, rf"^R {LABELS['soon']:x} ", after=0)])[1], 16)
    return edge("now", r" x6=\w+", f" x6={due - 1:016x}", "timer")(lines)


def back_again(csr):
    """The second read of this counter gives zero"""
    pattern = rf"^R \w+ {csr}\w+[7f]3 \w+ \w x\d+="
    return lambda lines: edit(pattern + r"\w+", lambda m: m[0][:-16] + "0" * 16, "clock", after=find(lines, pattern) + 1)(lines)


R = r"^R \w+ \w+ \w+ \w "
ERRORS = {
    "a wrong result": edit(R + r"x\d+=\w+", flip, "x"),
    "a wrong result, high": edit(R + r"x\d+=\w", flip, "x"),
    "a result is not written": edit(r" x\d+=\w+", "", "x"),
    "another register changes too": insert("x27=0123456789abcdef", "x"),
    "a wrong floating-point result": edit(r" f\d+=\w+", flip, "f"),
    "a wrong floating-point result, high": edit(r" f\d+=\w", flip, "f"),
    "a wrong vector result": edit(r" v\d+=\w+", flip, "v"),
    "a wrong vector result, high": edit(r" v\d+=\w", flip, "v"),
    "a branch goes elsewhere": edit(r"^R \w+ \w{1,6}63 \w+", bit(1), "npc"),
    "a wrong pc": edit(r"^R \w+", bit(1), "pc"),
    "a wrong instruction": edit(r"^R \w+ \w+", flip, "instruction"),
    "a wrong value is stored": edit(r" s:\w+:\w+:8:\w+", flip, "store"),
    "a wrong value is stored, high": edit(r" s:\w+:\w+:8:\w(?=\w{15} )", flip, "store"),
    "a store has another virtual address": edit(r" s:\w+", flip, "store"),
    "a store goes to another page": edit(r" s:4\w+:\w+(?=\w{3}:)", flip, "physical"),
    "a store is too short": edit(r"( s:\w+:\w+):8:0 ", r"\1:4:0 ", "physical"),
    "a store is missing": edit(r" s:\S+", "", "physical"),
    "a store too many": insert("s:80010000:80010000:1:0", "physical"),
    "cbo.zero leaves out a byte": edit(r"^(R \w+ \w*200f .*) s:\S+$", r"\1", "physical"),
    "a load has another virtual address": edit(r" l:8\w+", flip, "load"),
    "a load comes from another page": edit(r" l:4\w+:\w+(?=\w{3}:)", flip, "physical"),
    "a load gets another value": edit(r" l:8\w+:\w+:8:\w+", flip, "load"),
    "a wrong privilege": edit(r"^(R \w+ 30200073 \w+) 1", r"\1 0", "privilege"),
    "the guest is no guest": edit(r"^(R \w+ 30200073 \w+) 5", r"\1 1", "privilege"),
    "a wrong field of the host in mstatus in a guest": edit(r"^R \w+ 30200073 \w+ 5 .* mstatus=\w+(?=\w)", bit(3), "mstatus"),
    "a csrr reads something else": edit(r"^R \w+ 342\w+[7f]3 \w+ \w x\d+=\w+", flip, "x"),
    "a csrr reads another minstret": edit(r"^R \w+ b02\w+[7f]3 \w+ \w x\d+=\w+", flip, "x"),
    "a wrong sepc": edit(r" sepc=\w+", bit(2), "sepc"),
    "a wrong mepc at a trap": edit(r"^T.* mepc=\w+", bit(2), "mepc"),
    "a wrong mtval at a trap": edit(r"^T.* mtval=\w+", flip, "mtval"),
    "mtval2 is written at a trap": insert("mtval2=0000000000000004", "mtval2", r"^T \w+ \w+ \w+ 3 "),
    "a wrong instruction in mtinst": edit(r"^T 7 .* mtinst=\w+(?=\w{3})", flip, "mtinst"),
    "a wrong offset in mtinst": edit(r"^T f .* mtinst=0{9}\w+(?=\w{4})", bit(3), "mtinst"),
    "mtinst is written at an interrupt": insert("mtinst=0000000000001234", "mtinst", r"^I \w+ \w+ \w+ 3 "),
    "htinst is written at a trap to M-mode": insert("htinst=0000000000001234", "htinst", r"^T \w+ \w+ \w+ 3 "),
    "minstret counts one too many": edit(r" minstret=\w+", flip, "minstret"),
    "a wrong cause": edit(r"^T b ", "T 9 ", "cause"),
    "a wrong cause of a misaligned lr": edit(r"^T 4 ", "T 6 ", "cause"),
    "an amo at an aligned address is misaligned": edit(r"^T 7 (\w+ \w+ 3)(?=.* mtinst=\w+2f )", r"T 6 \1 mcause=0000000000000006", "cause"),
    "an instruction that traps retires": edit(r"^T b (\w+) (\w+)", r"R \1 73 \2", "kind"),
    "an interrupt while they are off": edit(r"^R (\w+) \w+ (\w+)", r"I 8000000000000007 \1 \2", "kind"),
    "an interrupt by software that is not pending": not_pending,
    "another interrupt": edit(r"^I 8000000000000001", "I 8000000000000009", "cause"),
    "an interrupt in a guest": edit(r"^R (\w+) \w+ (\w+) 5", r"I 8000000000000005 \1 \2 5", "unsupported"),
    "an interrupt is not taken": lines_changed(r"^I ", lambda x, i: x[:i] + x[i + 1:], "format"),
    "mip has a wrong bit of software": edit(r"^R \w+ 344\w+[7f]3 \w+ \w x\d+=\w+", bit(1), "pending"),
    "the time goes back": back_again("c01"),
    "the cycles go back": back_again("c00"),
    "an instruction is missing": lines_changed(r"^R", lambda x, i: x[:i] + x[i + 1:], "pc"),
    "an instruction retires twice": lambda x: (x[:2001] + x[2000:], 2001, "pc"),
    "two instructions in the wrong order": lambda x: (x[:2000] + [x[2001], x[2000]] + x[2002:], 2000, "pc"),
    "the events stop": lambda x: (x[:2000], 2000, "end"),
    "the end is missing": lambda x: (x[:-1], len(x) - 1, "end"),
    "the last instructions are missing": lambda x: (x[:-6] + x[-1:], len(x) - 6, "end"),
    "something comes after the end": lambda x: (x + x[-2:-1], len(x) - 1, "end"),
    "the start is missing": lambda x: (x[1:], 0, "format"),
    "the start does not have all CSRs": edit(r" satp=\w+", "", "format", after=0),
    "the start has interrupts on": edit(r"^S .* mstatus=\w+", bit(3), "reset", after=0),
    "no privilege, and no trap follows": later(edit(r"^(R \w+ \w+ \w+) 3 minstret=\w+$", r"\1 -", "format")),
    "no privilege, but CSRs": edit(r"^(R \w+ \w+ \w+) 3 ", r"\1 - ", "format"),
    "no privilege at a trap": edit(r"^(T \w+ \w+ \w+) \w", r"\1 -", "format"),
    "a register that does not exist": insert("x32=0000000000000000", "format"),
    "a register is there twice": edit(r" minstret=\w+", lambda m: m[0] * 2, "format"),
    "a kind of access that does not exist": insert("q:80010000:80010000:1:0", "format"),
    "a fault-only-first load gives nothing": edit(r"(?<= vl=)0{15}1(?=.* l:)", "0" * 16, "vl"),
    "a fault-only-first load gives too much": edit(r"(?<= vl=)0{15}1(?=.* l:)", "00000000000000ff", "vl"),
    "another vector load ends early": insert("vl=0000000000000001", "vl", r"^R \w+ 20\w{3}07 \w+ 3 "),
    "FS is not dirty after a new result": edit(r"^(R.* f\d+=.* sstatus=)8000000(\w{5})6(?=\w{3})", r"\g<1>0000000\g<2>2", "sstatus"),
    "FS is no longer dirty": insert("sstatus=0000000200002200 mstatus=0000000a00002200", "sstatus", r"^R \w+ \w+ \w+ 3 (?=minstret=\w+$)", after=28664),
    "medeleg changes by itself": insert("medeleg=0000000000040000", "medeleg"),
    "a device refuses a load": edit(r"^R (\w+) \w+ (\w+) 3 .* l:10000005:.*$", r"T 5 \1 \2 3", "device"),
    "a load from another device address": edit(r" l:10000005:10000005:", " l:10000005:10000006:", "device"),
    "a wrong instruction, high": edit(r"^R \w+ \w(?=\w{7} )", flip, "instruction"),
    "the second part of a store has another virtual address": edit(r" s:\w+:\w+:[1-7]:\w+ s:\w+(?=:\w+:[1-7]:)", bit(3), "store"),
    "cbo.zero has another virtual address": edit(r"^R \w+ \w*200f .* s:\w+(?=:\w+:1:0\s*$)", xor(0x1000), "store"),
    "a device gets a store twice": edit(r" s:10000000:\S+", lambda m: m[0] * 2, "accesses"),
    "a device gets a load three times": edit(r" l:10000005:\S+", lambda m: m[0] * 3, "accesses"),
    "a device gets another byte": edit(r" s:10000000:\w+:1:\w+", flip, "store"),
    "a store in RAM is done byte by byte": edit(r" s:(8\w+[08]):(8\w+):8:(\w+)", byte_by_byte, "accesses"),
    "an amo stores before it loads": edit(r"^(R \w+ \w+[2a]f .*) l:(\S+) s:\2\b", r"\1 s:\2 l:\2", "accesses"),
    "something else is stored first": edit(r" s:(8\w+[08]:8\w+):8:\w+", lambda m: f" s:{m[1]}:8:deadbeef{m[0]}", "accesses"),
    "medeleg changes by itself, when software may write it": medeleg_by_itself,
    "a wrong bit is written to medeleg": edit(r"^R \w+ 302\w+73 .* medeleg=\w+", xor(1), "medeleg"),
    "a wrong mstatus at a trap": edit(r"^T \w+ \w+ \w+ 3 .* mstatus=\w+", xor(0x80), "mstatus"),
    "a wrong sstatus at a trap": edit(r"^T \w+ \w+ \w+ 1.* sstatus=\w+", xor(0x100), "sstatus"),
    "a wrong hstatus at a trap": insert("hstatus=00000000deadbeef", "hstatus", r"^T \w+ \w+ \w+ 1 "),
    "a wrong mcause at a trap": edit(r"^T \w+ \w+ \w+ 3 .* mcause=\w+", xor(1), "mcause"),
    "a wrong scause at a trap": edit(r"^T \w+ \w+ \w+ 1 .* scause=\w+", xor(1), "scause"),
    "the start has MPRV on": edit(r"^S .* mstatus=\w+", xor(1 << 17), "reset", after=0),
    "the start is not in M-mode": edit(r"^S \w+ 3", bit(1), "reset", after=0),
    "a trap has neither a privilege nor CSRs": edit(r"^(T \w+ \w+ \w+) .*", r"\1 -", "format"),
    "a kind of line that does not exist": edit(r"^R ", "Rubbish ", "format"),
    "a kind of register that does not exist": insert("y5=0000000000000000", "format"),
    "half a vector register": insert("v3=0000000000000000", "format"),
    "something that is no number": edit(r"( minstret=\w+)\w", r"\1z", "format"),
    "an access of no bytes": insert("s:80010000:80010000:0:0", "format"),
    "an access of nine bytes": insert("s:80010000:80010000:9:0", "format"),
}
for name, n in {"MPRV": 17, "TVM": 20, "TW": 21, "TSR": 22, "GVA": 38, "MPV": 39}.items():
    ERRORS[f"a wrong mstatus.{name} in a guest"] = edit(r"^R \w+ 30200073 \w+ 5 .* mstatus=\w+", xor(1 << n), "mstatus")
# Every CSR changes by itself, outside and inside a guest. minstret is on every line and has its own case, as has mstatus in a
# guest; the CSRs of the guest are not seen there.
for c in CSRS:
    for name, where in {"": R[:-3] + "3 ", " in a guest": R[:-3] + "5 "}.items():
        if c != "minstret" and not (name and (c == "mstatus" or c.startswith("vs") and c != "vstart")):
            ERRORS[f"{c} changes{name}"] = insert(f"{c}=00000000deadbeef", c, rf"{where}(?!.*\b{c}=)(?=.*\w=)")
END = r"(?=\n)"
PART = "s:40000ffe:{:x}:2:7788"  # of the stores at sd and c_sd: what is in the first page
EDGES = {
    "FS stays as it is when software writes it": edge("fs_on", r" [ms]status=\w+", "", "sstatus"),
    "FS is not dirty after a new flag": edge("flags", r" [ms]status=\w+", "", "sstatus"),
    "a timer interrupt while stimecmp is 2^64-1": no_timer("never"),
    "a timer interrupt while stimecmp is off": no_timer("no_stce"),
    "a timer interrupt before its time": too_early,
    "mip does not have the SEIP that software has set": edge("seip", r" x6=\w+", xor(1 << 9), "pending"),
    "mip has VSSIP": edge("seip", r" x6=\w+", xor(1 << 2), "pending"),
    "mip has LCOFIP": edge("seip", r" x6=\w+", xor(1 << 13), "pending"),
    "mip has a bit that does not exist": edge("seip", r" x6=\w+", xor(1 << 20), "pending"),
    "sip does not have the SSIP that software has set": edge("sip", r" x6=\w+", xor(1 << 1), "pending"),
    "medeleg changes when it is read": edge("medeleg", END, " medeleg=0000000000040000", "medeleg"),
    "a strided load ends early": edge("strided", END, " vl=0000000000000002", "vl"),
    "an amo at a multiple of its size is misaligned": edge("amo", r"^T 7 (.* mcause=0+)7", r"T 6 \g<1>6", "cause", 2),
    "a wrong cause of a misaligned lw": edge("lw", r"^T 5 (.* mcause=0+)5", r"T 4 \g<1>4", "cause", 2),
    "a device gets another byte": edge("uart", r" s:\S+", flip, "store"),
    "a masked load gives a transformed instruction": edge("masked", END, " mtinst=0000000000000407", "mtinst"),
    "a wrong offset in mtinst for a compressed store": edge("c_sd", r" mtinst=\w+", xor(1 << 15), "mtinst"),
    "a wrong register in mtinst for a compressed store": edge("c_sd", r" mtinst=\w+", xor(1 << 20), "mtinst"),
    "the first part of a store goes to another place": edge("sd", END, lambda m: " " + PART.format(LABELS["page"] + 0xffc), "physical"),
    "the first part of a store is wrong": edge("sd", END, lambda m: " " + PART.format(LABELS["page"] + 0xffe)[:-1] + "9", "store"),
    "the first part of a store is gone when it is read": lambda x: (
        edge("c_sd", END, " " + PART.format(LABELS["page"] + 0xffe), None)(x)[0], edge("back", END, " ", "load")(x)[1], "load"),
    "sc fails, but says that it did not": edge("sc", r" s:\S+", "", "x"),
}
# No errors: a core may do this
ALLOWED = {
    "sc fails without a reason": edge("sc", r" x12=\w+(.*) s:\S+", r" x12=0000000000000001\1", None),
    "a store that fails in its second page has done the first part": edge("sd", END, lambda m: " " + PART.format(LABELS["page"] + 0xffe), None),
}
# At the level candidate, whose Zicfilp gives medeleg the bit
CANDIDATES = {"medeleg does not take a bit that it has": edit(r"^R \w+ 302\w+73 .* medeleg=\w+", xor(1 << 18), "medeleg")}
IN_THE_CORE = {"x5": "x", "x10": "x", "f3": "f", "v9": "v"}  # register -> field; before event 100000 its lowest bit changes


def main():
    bad, total = [], 0

    def report(name, ok, text):
        nonlocal total
        total += 1
        print("PASS" if ok else "FAIL", name + ":", text, flush=True)
        bad.extend([name] * (not ok))

    with tempfile.TemporaryDirectory() as t, ThreadPoolExecutor(6) as pool:
        d = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else t).resolve()
        build(d)
        runs = [(program, level) for program in RULES for level in isa.LEVELS]
        lines = dict(zip(runs, pool.map(lambda run: core(d, *run), runs)))
        for run, (rc, out, err) in zip(runs, pool.map(lambda run: lockstep(d, *run, lines[run]), runs)):
            m = re.match(r"SAME (\d+) events", out)
            rules = {what: int(n) for n, what in re.findall(r"^by a rule: (\d+) (.*)$", out, re.M)}
            want = {k: n for k, n in (RULES[run[0]] | (CANDIDATE if run == ("short", "candidate") else {})).items() if n is not None}
            report(" ".join(run), rc == 0 and not err and m and int(m[1]) == len(lines[run]) - 1 >= EVENTS[run[0]] and rules == want,
                   (out + err[-300:]).strip() + "".join(f"\nnot {want.get(k)}: {rules.get(k)} {k}" for k in rules | want if rules.get(k) != want.get(k)))
        if bad:
            print("the untouched events are not the same: no use to put errors into them")
            return 1

        cases = []
        for run, group in {("short", "rva23"): ERRORS, ("short", "candidate"): CANDIDATES, ("edges", "rva23"): EDGES | ALLOWED}.items():
            cases += [(name, run, lambda f=f, run=run: f(lines[run])) for name, f in group.items()]
        cases += [(f"in the running core {reg} changes", runs[0], lambda reg=reg, field=field: (core(d, *runs[0], f"flip=100000:{reg}"), 100000, field))
                  for reg, field in IN_THE_CORE.items()]

        def caught(case):
            name, run, make = case
            try:
                x, event, field = make()
            except LookupError as e:
                return "an event", 1, (None, "", str(e))
            return *((f"DIFFER event {event} {field}: ", 1) if field else ("SAME ", 0)), lockstep(d, *run, x)
        for (name, *_), (want, code, (rc, out, err)) in zip(cases, pool.map(caught, cases)):
            ok = rc == code and not err and out.startswith(want)
            report(name, ok, f"exit code {rc}, {(out + err)[:150].splitlines()[:1]}" + f", not {want}" * (not ok))
    print(f"{total - len(bad)}/{total}")
    return bool(bad)


if __name__ == "__main__":
    sys.exit(main())
