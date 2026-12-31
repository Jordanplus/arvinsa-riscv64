#!/usr/bin/env python3
"""Negative tests of env-check: change one pin or one document row, exactly that item must turn FAIL."""
import json
import os
import re
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

import check_env
from check_env import ROOT

OUT = "build/neg/env"


def run(n, versions, toolchain, env={}):
    """Run env-check on changed inputs in its own directory; {item: status}."""
    out = f"{OUT}/{n}"
    d = ROOT / out
    d.mkdir(parents=True)
    (d / "versions.mk").write_text(versions)
    (d / "toolchain.md").write_text(toolchain)
    subprocess.run([sys.executable, str(ROOT / "flow/status.py"), "run", "env-check", "--", sys.executable,
                    str(ROOT / "env/check_env.py"), "--versions", str(d / "versions.mk"),
                    "--toolchain", str(d / "toolchain.md")], capture_output=True, env={**os.environ, "STATUS_DIR": out, **env})
    return {i["id"]: i["status"] for i in json.loads((d / "env-check.json").read_text())["items"]}


def main():
    v, t = (ROOT / "env/versions.mk").read_text(), (ROOT / "toolchain.md").read_text()
    shutil.rmtree(ROOT / OUT, ignore_errors=True)
    base = run("base", v, t)
    bad = [k for k, s in base.items() if s == "FAIL"]
    if bad or "PASS" not in base.values():
        print(f"baseline is not usable: {base}")
        return 1
    cases, skipped = [], []
    for tool, pin, row, where, *_ in check_env.TOOLS:
        if tool not in base:
            continue
        if base[tool] != "PASS":
            skipped.append(tool)
            continue
        old = check_env.pins(ROOT / "env/versions.mk")[pin]
        both = (re.sub(rf"(?m)^{pin} = .*$", f"{pin} = 99.9", v),
                "\n".join(l.replace(old, "99.9") if l.startswith(f"| {row} |") else l for l in t.split("\n")))
        cases += [(f"{tool}: pin and document say 99.9", tool, *both),
                  (f"{tool}: only the pin says 99.9", tool, both[0], t),
                  (f"{tool}: only the document says 99.9", tool, v, both[1]),
                  (f"{tool}: pin removed", tool, re.sub(rf"(?m)^{pin} = .*\n", "", v), t)]
    for item, pin, _ in check_env.DOWNLOADS:
        if base.get(item) == "PASS":
            cases += [(f"{item}: another sha256 in the pin", item, re.sub(rf"(?m)^{pin} = .*$", f"{pin} = {'0' * 64}", v), t),
                      (f"{item}: pin removed", item, re.sub(rf"(?m)^{pin} = .*\n", "", v), t)]
        elif item in base:
            skipped.append(item)
    cases.append(("a pin nobody checks", "unused-pins", v + "FOO_VERSION = 1\n", t))
    changed = {}
    (ROOT / OUT / "x.patch").write_text("x")
    for tool, item in (("qemu", "qemu-patches"), ("spike", "spike-patches"), ("qbox", "qbox-patches"), ("modpost", "modpost")):
        if base.get(item) == "PASS":
            changed[len(cases)] = {f"{tool.upper()}_PATCH_FILES": str(ROOT / OUT / "x.patch")}
            cases.append((f"{item}: other files than {tool} was built with", item, v, t))
    failed = 0
    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(lambda c: run(c[0], c[1][2], c[1][3], changed.get(c[0], {})), enumerate(cases)))
    for i, ((name, target, vv, tt), got) in enumerate(zip(cases, results)):
        want = {**base, target: "FAIL"}
        ok = got == want and ((vv, tt) != (v, t) or i in changed)
        failed += not ok
        print(f"  {'PASS' if ok else 'FAIL'}  {name}" + ("" if ok else f": {got}"))
    print(f"neg-env: {len(cases) - failed}/{len(cases)} PASS")
    if skipped:
        print(f"neg-env: no case for {len(skipped)} tools whose baseline is not PASS: {', '.join(skipped)}")
    return 1 if failed else 2 if skipped else 0


if __name__ == "__main__":
    sys.exit(main())
