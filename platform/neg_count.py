#!/usr/bin/env python3
"""Negative tests of platform-count: the item that is named must FAIL for the reason that is named. What the plugin does by itself
is for `make neg-count`; here are the errors of that list that depend on what QEMU tells the plugin, and those of this machine."""
import json
import os
import pathlib
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "vp/count")]
import neg_count  # noqa: E402  the one in vp/count

OUT = neg_count.OUT = ROOT / "build/neg/platform-count"
FROM_LIST = ["an instruction that traps counts", "every instruction counts twice", "the switch of processes is not seen", "the return to user mode is not seen",
             "a device interrupt is taken for the timer", "only the first interrupt of a trap counts", "bytes before a trap count twice",
             "machine: a trap from it is one from the kernel", "the output has no end"]
CASES = [(name, text, want[0].rstrip("?"), change) for name, text, want, change in neg_count.CASES if name in FROM_LIST] + [
    ("an sfence.vma of the firmware counts for the kernel", "0 sfence.vma for 600 mprotect", "mix", ("count.c", "            r->n[c] += n;\n", "            int priv = h->key.priv;\n            h->key.priv = c == C_sfence && priv == M ? S : priv;\n            record(h)->n[c] += n;\n            h->key.priv = priv;\n")),
    ("the plugin wants a handle for x0", "assertion failed: (h->x[k])", "tree", ["--without", "1"]),
    ("the plugin has room for 64 harts only", "error code -1", "tree", ["--without", "0"]),
    ("the harts do not give way with pause", "in user mode for an answer", "wait", ["--more", "zihintpause=false"]),
]


def run(name, args):
    env = {**os.environ, "STATUS_DIR": str((OUT / name).relative_to(ROOT))}
    subprocess.run([sys.executable, ROOT / "flow/status.py", "run", "platform-count", "--", sys.executable, ROOT / "platform/check_count.py", *args],
                   capture_output=True, env=env)
    return {i["id"]: (i["status"], i.get("reason") or "") for i in json.loads((OUT / name / "platform-count.json").read_text())["items"]}


def main():
    assert len(CASES) == len(FROM_LIST) + 4, "a name of FROM_LIST is not in vp/count/neg_count.py"
    shutil.rmtree(OUT, ignore_errors=True)
    OUT.mkdir(parents=True)
    jobs = [("base", [])]
    for i, (*_, change) in enumerate(CASES):
        jobs.append((f"run{i}", change if isinstance(change, list) else ["--src", neg_count.source(f"case{i}", *change)["src"]]))
    with ThreadPoolExecutor(7) as pool:  # each uses about a third of a core
        base, *results = pool.map(lambda j: run(*j), jobs)
    if {s for s, _ in base.values()} != {"PASS"}:
        print(f"baseline is not PASS: {base}")
        return 1
    failed = 0
    for (name, text, item, _), got in zip(CASES, results):
        st, why = got.get(item, ("no such item", str(got)))
        ok = st == "FAIL" and text in why
        failed += not ok
        print(f"  {'PASS' if ok else 'FAIL'}  {name}: {item}: {why[:110 if ok else 500]}")
    print(f"neg-platform-count: {len(CASES) - failed}/{len(CASES)} PASS")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
