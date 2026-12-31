#!/usr/bin/env python3
"""Negative tests of remove.py. First a program and an exception list with one fault of every kind that it looks for: it has to
name exactly these. Then every entry of its tables is taken out: one that is not needed could hide something."""
import copy
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

import check
import remove

PLANTED = '''#include "probe.h"
PROBE_PART(Zicond, x) { return 0; }
PROBE_PART(Zvkng, x) { return 0; }
PROBE_PART(Zbb, x) { return TRY(ARCH("zba", "sh1add t0, t0, t0"), OUT(), IN()) != OK; }
PROBE_PART(Zfa, x) { if (TRY(ARCH("zfa", "fli.s f0, 1.0"), OUT(), IN()) != OK) print("\\nodd\\n"); return 0; }
'''
WANTED = {("Zicond", "Zicond:x still works"), ("Zicond", "Zicond is not always on"), ("Zbb", "Zbb:x still works"), ("Zba", "Zbb:x should go on working"),
          ("Zfa", "'odd'"), ("F", "'odd'"), *((f"Zvkng, by {p},", "Zvkng:x still works") for p in ("Zvkned", "Zvknhb", "Zvkb", "Zvkg"))}


def planted(d):
    shutil.copytree(check.SRC, d, ignore=shutil.ignore_patterns("*.py", "__pycache__"))
    (d / "x.c").write_text(PLANTED)
    f = d / "hyper.c"  # a probe that is always-on on both tools tests nothing any more
    f.write_text(f.read_text().replace("PROBE(Shgatpa)\n{", "PROBE(Shgatpa)\n{\n    return 0;", 1))
    with (d / "exceptions.toml").open("a") as e:
        for tool, probe in (("qemu", "Zicond"), ("spike", "Zicond"), ("qemu", "Ssqosid")):
            e.write(f'\n[[exception]]\ntool = "{tool}"\nwhat = "always-on"\nprobe = ["{probe}"]\nwhy = "x"\nsrc = "x"\n')


def wrong(r):
    """What is wrong with the answer of remove.py to the planted faults."""
    stdout, stderr = r.communicate()
    lines = stdout.splitlines()
    fails = [x for x in lines if x.startswith("  FAIL")]
    want = {(f"  FAIL  {job} removed on {t} ", text) for job, text in WANTED for t in ("qemu", "spike")}
    want |= {("  FAIL  Ssqosid removed on qemu ", "Ssqosid is both lacks and always-on"), ("  FAIL  NEVER in remove.py", "Shgatpa")}
    bad = [f"missed: {a}{b}" for a, b in sorted(want) if not any(x.startswith(a) and b in x for x in fails)]
    bad += [f"not planted: {x}" for x in fails if not any(x.startswith(a) for a, _ in want)]
    n = re.fullmatch(r"removal: (\d+)/(\d+) PASS", lines[-1] if lines else "")
    if r.returncode != 1 or not n or int(n[2]) - int(n[1]) != len(fails) - 1:  # the line about NEVER is no removal
        bad.append(f"exit code {r.returncode}, {lines[-1:]} {stderr[-300:]}")
    if "not removed: I, Zicsr (the probe program needs them)" not in lines:
        bad.append("other extensions are left out")
    return bad


def main():
    failed = total = 0

    def report(name, ok, more=""):
        nonlocal failed, total
        failed, total = failed + (not ok), total + 1
        if not ok or name.startswith("planted"):
            print(f"  {'PASS' if ok else 'FAIL'}  {name} {more}")
    with tempfile.TemporaryDirectory() as t:
        d = pathlib.Path(t) / "src"
        planted(d)
        whole_run = subprocess.Popen([sys.executable, check.SRC / "remove.py", "--src", d], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        r = subprocess.run([sys.executable, check.SRC / "remove.py", "I"], capture_output=True, text=True)
        report("planted: nothing to remove", r.returncode == 1 and "removal: 0/0" in r.stdout)

        elf, exceptions = check.build(pathlib.Path(t) / "probe.elf"), check.load_exceptions(check.SRC / "exceptions.toml")
        entries = [("WITH", k, n) for k, needs in remove.WITH.items() for n in needs] + [("TOGETHER", k, k) for k in remove.TOGETHER] + \
                  [("SUMS", k, k) for k in remove.SUMS] + [("OUTSIDE", k, k[1]) for k in remove.OUTSIDE]
        for table, key, name in entries:
            whole = getattr(remove, table)
            less = copy.deepcopy(whole)
            if table == "WITH":
                less[key].discard(name)
            elif table == "TOGETHER":
                del less[key]
            else:
                less.discard(key)
            setattr(remove, table, less)
            # what the entry is about: taking out what is needed, or the extension itself
            res, _, _ = remove.results(elf, exceptions, sorted({name, check.base(key) if isinstance(key, str) else name} - remove.NEEDED))
            setattr(remove, table, whole)
            report(f"{table}: {key} {name if name != key else ''} is needed", any(res.values()))
        bad = wrong(whole_run)
        report("planted faults", not bad, "; ".join(bad))
    print(f"neg-remove: {total - failed}/{total} PASS")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
