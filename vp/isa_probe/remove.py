#!/usr/bin/env python3
"""Take one extension out of the hart at a time. Its probes must stop working: a probe that still works tests nothing, unless
the tool cannot switch the behaviour off (always-on in exceptions.toml; such an entry must be true as well). The probes of all
extensions that stay must go on working: one that fails depends on something that isa.toml does not say. Every probe must
have failed at least once in all this, on one of the tools, or be named in NEVER.

Usage: remove.py [--src DIR] [EXTENSION ...]
"""
import argparse
import pathlib
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

import check
import isa

# the probe program itself is made of these
NEEDED = {"I", "Zicsr"}
# Not shown to fail by anything here, so their PASS says little: hints, which do nothing with or without the extension; fetches
# from RAM, which always work; latency, which neither tool models. Sm:gva and Sm:instret_write fail on QEMU
# 11.2.0 without the patches in env/qemu.
NEVER = {*NEEDED, "Zihintntl", "Zihintpause", "Zicbop", "Ziccif", "Zkt", "Sm:gva", "Sm:instret_write"}
# What an extension or a part of one needs, although it is no dependency in the manual and so not in isa.toml.
WITH = {
    # Spike does not start without the other one, or switches this one on again; or QEMU has nothing left to test (Za128rs:
    # no LR/SC) or a fault that none of our levels shows (Zama16b: a misaligned AMO traps without Zicclsm)
    "Zawrs": {"A"}, "Zacas": {"A"}, "Zicfiss": {"A", "Zcmop", "Sv39"}, "Za128rs": {"Zalrsc"},
    "Zama16b": {"Zicclsm"}, "Sstc": {"Zicntr"}, "Ssstateen": {"Smstateen"},
    # nothing of it can be seen without the other one
    "Ziccrse": {"Zalrsc"}, "Zic64b": {"Zicboz"}, "Zvl32b": {"Zve32x"}, "Ssccptr": {"Sv39"}, "Svvptc": {"Sv39"},
    "Sdtrig": {"S"},  # the probes arm the triggers for U-mode and S-mode
    "Shcounterenw": {"Zihpm"}, "Smcdeleg": {"Zicntr", "Zihpm"},
    # parts that are about two extensions together
    "Ssaia:guest": {"H"}, "Ssaia:hvictl": {"H"}, "Ssccfg:guest": {"H"},
    "Ssccfg:lcofi": {"H", "Ssaia", "Sscofpmf"}, "Smcdeleg:lcofi": {"Ssaia", "Sscofpmf"}, "Smcsrind:vu": {"H", "Smstateen"},
    "Sdtrig:mhselect": {"H"}, "Sdtrig:cbo": {"Zicboz", "Zicbom", "Sv39"}, "Zicfiss:cbo": {"Zicbom"},
    "Zicclsm:page_pmp": {"Sv39"}, "Zaamo:order": {"Sv39"}, "Zacas:order": {"Sv39"}, "Zalrsc:lost_page": {"Sv39"}, "Zicbom:refused": {"Sv39"},
}
# Smaia only goes together with Ssaia: the IMSIC of QEMU's machine switches it on again, and Spike does not start with Ssaia alone.
TOGETHER = {"Smaia": "Ssaia"}
# Only names for other extensions together: without the name alone the hart is the same, so each part is taken out in turn.
SUMS = {"Zve64f", "Zvkn", "Zvkng"}
# Faults of QEMU that only harts have which are none of our levels: with VLEN = 32 it puts the fields of a segment load in the
# wrong place, and without S-mode it still wants senvcfg to allow cbo.* in U-mode (tcg/op_helper.c, check_zicbo_envcfg).
OUTSIDE = {("qemu", "Zvl64b", "Zve32x:memory"), ("qemu", "S", "Zicbom"), ("qemu", "S", "Zicboz")}


def parts(name, on):
    """What to take out for the probes of this extension."""
    if name not in SUMS:
        return [TOGETHER.get(name, name)]
    return [q for p in isa.Spec().ext[name]["implies"] for q in parts(p, on) if q not in on]


def without(name):
    """The spec without this extension, everything that needs it, and their machine-level parts."""
    s, gone = isa.Spec(), {name}
    while True:
        more = {n for n, e in s.ext.items() if gone & {*e.get("implies", []), e.get("mmode"), *WITH.get(n, ())}} - gone
        if not more:
            break
        gone |= more
    for n in gone:
        del s.ext[n]
    # Spike takes these from the names, QEMU has options for them
    s.hart["elen"] = 64 if "Zve64x" in s.ext else 32
    s.hart["vlen"] = max(int(n[3:-1]) for n in ["Zvl32b", *s.ext] if n.startswith("Zvl"))
    return s


def results(elf, exceptions, names):
    """(name, part taken out, tool -> list of problems), names of all probes, names of those that failed somewhere"""
    every, failed = set(), set()

    def one(job):
        name, part, tool = job
        on, lacks = check.exc(exceptions, tool, "always-on"), check.exc(exceptions, tool, "lacks")
        spec = without(part)
        try:
            got, _ = check.measure(tool, spec, "candidate", elf)
        except check.Broken as e:
            return [str(e)]
        bad = []
        every.update(got)
        failed.update(p for p, (works, _) in got.items() if not works)
        for p, (works, line) in got.items():
            if check.base(p) == name:
                bad += [f"{p} still works"] * (works and p not in on)
                bad += [f"{p} is not always on: {line}"] * (not works and p in on)
                bad += [f"{p} is both lacks and always-on"] * (p in lacks and p in on)
            elif not works and {check.base(p), *WITH.get(p, ())} <= {"Sm", *spec.ext} and p not in lacks and (tool, part, p) not in OUTSIDE:
                bad.append(f"{p} should go on working, but {line}")
        return bad
    jobs = [(n, p, t) for n in names for t in ("qemu", "spike") for p in parts(n, check.exc(exceptions, t, "always-on"))]
    with ThreadPoolExecutor(8) as pool:
        return dict(zip(jobs, pool.map(one, jobs))), every, failed


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--src", type=pathlib.Path, default=check.SRC)
    ap.add_argument("names", nargs="*")
    a = ap.parse_args()
    exceptions = check.load_exceptions(a.src / "exceptions.toml")
    with tempfile.TemporaryDirectory() as d:
        elf = check.build(pathlib.Path(d) / "probe.elf", a.src)
        got, _ = check.run(check.command("spike", isa.Spec(), "candidate", elf))
        names = [n for n in a.names or sorted({check.base(p) for p in got}) if n not in NEEDED | {"Sm"}]
        res, every, seen = results(elf, exceptions, names)
    failed = 0
    for (name, part, tool), bad in res.items():
        failed += bool(bad)
        if bad or a.names:
            print(f"  {'FAIL' if bad else 'PASS'}  {name if part == name else f'{name}, by {part},'} removed on {tool:<6} {'; '.join(bad)}")
    print(f"not removed: {', '.join(sorted(NEEDED))} (the probe program needs them)")
    on = [n for n, p, t in res if n in check.exc(exceptions, t, "always-on")]
    print(f"always-on: in {len(on)} of the {len(res)} removals the main probe of the extension goes on working, as exceptions.toml says")
    odd = (every - seen) ^ NEVER if not a.names else set()
    print(f"never seen to fail: {', '.join(sorted(every - seen))}" if not a.names else "never seen to fail: only known after all removals")
    if odd:
        print(f"  FAIL  NEVER in remove.py is wrong about {', '.join(sorted(odd))}")
    print(f"removal: {len(res) - failed}/{len(res)} PASS")
    return 1 if failed or odd or not res else 0


if __name__ == "__main__":
    sys.exit(main())
