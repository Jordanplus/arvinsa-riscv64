#!/usr/bin/env python3
"""platform-isa: does the hart of the qbox platform have the extensions of spec/isa.toml?

The program and the rules are those of isa-probe (vp/isa_probe). Exceptions are what isa-probe lists for QEMU, changed by
platform/exceptions.toml.

Usage: check_isa.py [--spec FILE] [--exceptions FILE] [--more OPTIONS] [--elf FILE]
"""
import argparse
import pathlib
import sys
import tempfile
import tomllib
from concurrent.futures import ThreadPoolExecutor

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "vp/isa_probe"), str(ROOT / "spec"), str(ROOT / "flow")]
import check  # noqa: E402
import isa  # noqa: E402
import status  # noqa: E402

NO_TRIGGERS = "sdtrig=false,debug=false,num-triggers=0"  # as in check.command()


def measure(spec_file, level, elf, more):
    """{probe: (works, line)}; the probes that need exact counters come from a second run with icount, as in isa-probe."""
    def run(*options, extra=""):
        return check.run([sys.executable, ROOT / "platform/run.py", "--spec", spec_file, "--level", level, *options,
                          "--more", ",".join(filter(None, [more, extra])), elf], timeout=60)[0]
    got, exact = run(), run("--icount", extra=NO_TRIGGERS)
    odd = [p for p in sorted(got.keys() | exact) if p not in check.EXACT and check.base(p) != "Sdtrig" and got.get(p, "")[:1] != exact.get(p, "")[:1]]
    if odd:
        raise check.Broken(f"not the same with icount: {', '.join(odd)}")
    return {p: exact[p] if p in check.EXACT else r for p, r in got.items()}


def load(path):
    """({what: probes}, {probe of RVA23S64 that may fail: the step where}, errors)"""
    own, bad = tomllib.loads(path.read_text()).get("exception", []), []
    sets = {w: check.exc(check.load_exceptions(ROOT / "vp/isa_probe/exceptions.toml"), "qemu", w) for w in ("lacks", "extra")}
    required = {}
    for x in own:
        names = set(x.get("probe", []))
        bad += [f"{x.get('what')} {sorted(names)}: no {k}" for k in ("why", "src") if not x.get(k, "").strip()]
        if x.get("what") == "repaired":
            bad += [f"{p} is not an exception that could be repaired" for p in names if not any(p in s for s in sets.values())]
            sets = {w: s - names for w, s in sets.items()}
        elif x.get("what") in sets:
            bad += [f"{p} is listed twice" for p in names & sets[x["what"]]]
            sets[x["what"]] |= names
            if x.get("required"):
                required |= dict(zip(x["probe"], x.get("step", []) + [None] * len(names)))
        else:
            bad.append(f"unknown kind {x.get('what')}")
    return sets, required, bad


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--spec", type=pathlib.Path, default=ROOT / "spec/isa.toml")
    ap.add_argument("--exceptions", type=pathlib.Path, default=ROOT / "platform/exceptions.toml")
    ap.add_argument("--more", default="", help="more CPU options, for the negative tests")
    ap.add_argument("--elf", type=pathlib.Path)
    a = ap.parse_args()
    items, results = [], {}

    def add(id, bad, evidence):
        items.append(status.item(id, "FAIL" if bad else "PASS", reason="; ".join(bad) or None, evidence=evidence))

    absent = [p for p in (".tools/qbox/COMMIT", "build/platform/rv_hart.dylib", f".tools/{check.check_spec.GCC}") if not (ROOT / p).exists()]
    if absent:
        return status.write("platform-isa", [status.item("tools", "NOT_RUN", reason=f"missing: {', '.join(absent)}")])
    spec, (sets, may_fail, errors) = isa.Spec(a.spec), load(a.exceptions)
    with tempfile.TemporaryDirectory() as d:
        elf = a.elf or check.build(pathlib.Path(d) / "probe.elf")

        def one(lv):
            try:
                return measure(a.spec, lv, elf, a.more)
            except (check.Broken, OSError) as e:
                return e
        with ThreadPoolExecutor(3) as pool:
            for lv, r in zip(isa.LEVELS, pool.map(one, isa.LEVELS)):
                if isinstance(r, Exception):
                    items.append(status.item(lv, "FAIL", reason=str(r)))
                else:
                    results[lv] = r
    for lv, got in results.items():
        on = check.has(spec, lv)
        bad = [f"{len(got)} probes, not {check.PROBES}"] * (len(got) != check.PROBES)
        bad += [f"{p} {line}" for p, (works, line) in got.items() if check.base(p) in on and not works and p not in sets["lacks"]]
        bad += [f"{p} works, but is not in this level" for p, (works, _) in got.items() if check.base(p) not in on and works and p not in sets["extra"]]
        add(lv, bad, "\n".join(f"{p} {line}" for p, (_, line) in got.items()))
    if len(results) == len(isa.LEVELS):
        must = check.mandatory()
        bad = [f"{lv}: {p} {line}" for lv, got in results.items() for p, (works, line) in got.items() if check.base(p) in must and not works and p not in may_fail]
        bad += [f"{lv}: {p} {got[p][1]}, but the exception is for step {step}" for lv, got in results.items() for p, step in may_fail.items()
                if p in got and not got[p][0] and f"step {step or 0:016x}," not in got[p][1]]
        bad += [f"{n} is required by RVA23S64, but not in level rva23" for n in sorted(must - set(spec.level("rva23")))]
        bad += [f"{p} may fail as a requirement, but is none" for p in sorted(may_fail) if check.base(p) not in must]
        add("rva23-required", bad, f"named exceptions: {', '.join(sorted(may_fail))}")
        bad = list(errors)
        for kind, want in (("lacks", False), ("extra", True)):
            for p in sorted(sets[kind]):
                seen = [got[p][0] for lv, got in results.items() if p in got and (check.base(p) in check.has(spec, lv)) == (kind == "lacks")]
                bad += [f"not true: {kind} {p}"] * (not seen or any(x != want for x in seen))
        add("exceptions", bad, "\n".join(f"{k}: {', '.join(sorted(v))}" for k, v in sets.items()))
    return status.write("platform-isa", items)


if __name__ == "__main__":
    sys.exit(main())
