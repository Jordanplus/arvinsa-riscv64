#!/usr/bin/env python3
"""Negative tests of doc-check: in a copy of the repo, delete every file that a document names, one at a time, and break each
other kind of reference once; the named item must turn FAIL and say why."""
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

from check_docs import FILES, FINDINGS, PLANNED, RAW, TEXT, find, references
from status import ROOT

OUT = ROOT / "build/neg/docs"
# without these the checker cannot start or read its input; that is a FAIL as well
CRASH = {"flow/status.py", "flow/check_docs.py", FINDINGS, RAW, "project-plan.md", "status.md", "task-list.md", "Makefile", "docs/provenance.md"}


def copy(n):
    d = OUT / str(n)
    for f in FILES:
        (d / f).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / f, d / f)
    subprocess.run(["git", "init", "-q", str(d)], check=True)
    return d


def run(n, change):
    d = copy(n)
    change(d)
    env = {k: v for k, v in os.environ.items() if k != "STATUS_DIR"}
    r = subprocess.run([sys.executable, str(d / "flow/status.py"), "run", "doc-check", "--", sys.executable, str(d / "flow/check_docs.py")],
                       capture_output=True, text=True, env=env)
    try:
        items = json.loads((d / "flow/status/doc-check.json").read_text())["items"]
    except OSError:
        items = [{"id": "checker-ran", "status": "FAIL", "reason": r.stderr}]
    shutil.rmtree(d)
    return r.returncode, {i["id"]: (i["status"], i["reason"] or "") for i in items}


def delete(f):
    return lambda d: (d / f).unlink()


def append(f, text):
    def change(d):
        (d / f).parent.mkdir(parents=True, exist_ok=True)
        with (d / f).open("a") as h:
            h.write(text)
    return change


def sub(f, pattern, new):
    def change(d):
        t, n = re.subn(pattern, new, (d / f).read_text(), count=1)
        assert n == 1, (f, pattern)
        (d / f).write_text(t)
    return change


def cases():
    """name, item that must fail, part of the reason, change"""
    plan = TEXT["project-plan.md"]
    opened = re.findall(r"(?m)^\| (O\d+) \|", plan)
    last = max(map(int, re.findall(r"(?m)^\| (?:~~)?O(\d+)", plan)))
    decision = re.findall(r"(?m)^\| (D\d+) \|", plan)[-1]
    patch = min(f for f in FILES if f.startswith("env/qemu/"))
    page = "docs/analysis/x.html"
    named = {}
    for doc, name, from_root in references():
        why, hits = find(doc, name, from_root)
        if why is None and "*" not in name and len(hits) == 1 and hits[0] in FILES and hits[0] != doc:
            named.setdefault(hits[0], doc)
    for f, doc in sorted(named.items()):
        yield f"deleted: {f}", "checker-ran" if f in CRASH else "paths", "" if f in CRASH else f"{doc}: ", delete(f)
    yield "all files of a pattern deleted", "paths", "env/qemu/*.patch does not exist", lambda d: shutil.rmtree(d / "env/qemu")
    yield "link to nothing", "paths", "nothing.md does not exist", append("README.md", "\n[x](docs/nothing.md)\n")
    yield "link in a page", "paths", "nothing.html does not exist", append(page, '<a href="nothing.html">x</a>')
    yield "path in a page", "paths", "docs/nothing.md does not exist", append(page, "<code>docs/nothing.md</code>")
    yield "path in a program", "paths", "docs/nothing.md does not exist", append("env/install.sh", "\n# see docs/nothing.md\n")
    yield "link that only works from the root", "paths", "spec/isa.toml does not exist", append("docs/arch/isa-extensions.md", "\n[x](spec/isa.toml)\n")
    yield "link to a file further down", "paths", "isa-extensions.md does not exist", append("README.md", "\n[x](isa-extensions.md)\n")
    yield "name like the old repo", "paths", "does not exist", append("README.md", "\n`open-riscv-cva6x/a.c`\n")
    yield "link out of the repo", "paths", "does not exist", append("README.md", "\n[x](../CLAUDE.md)\n")
    yield "line behind the end", "paths", "has fewer lines", append("README.md", "\n`flow/README.md:9999`\n")
    yield "range that ends behind the end", "paths", "has fewer lines", append("README.md", "\n`flow/README.md:1-9999`\n")
    yield "only an untracked product", "paths", "flow/x.json does not exist", append("README.md", "\n`flow/x.json`\n")
    for p in sorted(PLANNED):
        yield f"planned but there: {p}", "paths", f"{p} is planned in check_docs.py but exists", append(p + "x.txt" if p.endswith("/") else p, "x\n")
    yield "planned, named by nobody", "paths", "no document names it", sub("flow/check_docs.py", r"PLANNED = \{", 'PLANNED = {"docs/never.md", ')
    yield "elsewhere, not used", "paths", "is not used", sub("flow/check_docs.py", r"ELSEWHERE = \{", 'ELSEWHERE = {("README.md", "x.c"): "x", ')
    yield "unknown finding", "findings", "[isa ISA-99] is not in the findings", append("README.md", "\n[isa ISA-99]\n")
    yield "unknown finding in a page", "findings", "[isa ISA-99]", append(page, "[isa ISA-99]")
    yield "mistyped area", "findings", "[worklod F08] is not in", append("README.md", "\n[worklod F08]\n")
    yield "raw data empty", "findings", "not readable", lambda d: (d / RAW).write_text("{}")
    yield "second of two findings unknown", "findings", "[isa ISA-99]", append("README.md", "\n[isa ISA-01、ISA-99]\n")
    yield "refuted finding", "findings", "[workload F21] was refuted", append("README.md", "\n[workload F21]\n")
    yield "refuted finding, only a note", "findings", "[workload F21] was refuted", append("README.md", "\n[workload F21 備註]\n")
    yield "correction of a finding that holds", "findings", "has no correction", append("README.md", "\n[isa ISA-01 更正]\n")
    yield "finding with an unknown suffix", "findings", "unknown suffix", append("README.md", "\n[isa ISA-01 新增]\n")
    for n in ("D77", "O77", "H77", "R77", "P1-77"):
        yield f"undefined {n}", "numbers", f"README.md: {n} is not defined", append("README.md", f"\n見{n}說明。\n")
    yield "undefined O77 in a page", "numbers", "O77 is not defined", append(page, "<td>O77</td>")
    yield "range ends behind the last", "numbers", f"O{last + 1} is not defined", append("README.md", f"\nO1–O{last + 1}\n")
    yield "decision missing in status.md", "numbers", f"status.md lacks {decision}", sub("status.md", rf"\| {decision} .*\n", "")
    yield "open question closed in the plan only", "numbers", "open questions, project-plan.md has", sub("project-plan.md", rf"\| {opened[-1]} \|", f"| ~~{opened[-1]}~~ |")
    yield "one question closed, another opened, same number", "numbers", f"only one of project-plan.md and the table of status.md: O{last + 1} {opened[-1]}" if f"O{last + 1}" < opened[-1] else f"{opened[-1]} O{last + 1}", \
        sub("project-plan.md", rf"\| {opened[-1]} \|(.*)\n", rf"| ~~{opened[-1]}~~ |\1\n| O{last + 1} |\1\n")
    yield "no number of open questions", "numbers", "open questions", sub("status.md", r"還有 \d+ 題", "還有幾題")
    yield "make target gone", "targets", "make spec-check does not exist", sub("Makefile", r"\nspec-check:", "\nspec-chek:")
    yield "make target not phony", "targets", "neg-doc is not in .PHONY", sub("Makefile", r"(?m)^(\.PHONY.*) neg-doc", r"\1")
    yield "phony target without a rule", "targets", "nothing is not in .PHONY or has no rule", sub("Makefile", r"(?m)^(\.PHONY.*)", r"\1 nothing")
    for f, t in ((page, "<code>make nothing</code>"), ("env/install.sh", "\n# `make nothing`\n")):
        yield f"make target gone, named in {f}", "targets", "make nothing does not exist", append(f, t)
    yield "patch with a short commit", "provenance", "neither or both", sub(patch, r"(Backport of QEMU commit \w{12})\w+", r"\1")
    yield "patch without origin", "provenance", "neither or both", append("env/qemu/9999-x.patch", "x\n\ny\n")
    yield "patch with two origins", "provenance", "neither or both", sub(patch, r"\nBackport", "\nWritten for this project on x\nBackport")
    for w in ("cva" + "6", "CV64A60" + "AX"):
        yield f"old core in a program: {w}", "provenance", "names the old core", append("env/install.sh", f"\n# {w}_config\n")
    yield "old core in a file name", "provenance", "names the old core", append("vp/cva" + "6_tb.c", "x\n")
    yield "licence header without a row", "provenance", "no row", append("vp/isa_probe/new.c", "// SPDX-License-Identifier: MIT\n")
    yield "row without a file", "provenance", "no such file", append("docs/provenance.md", "| `spec/ref/x.yaml` | x | x | x | x |\n")


def main():
    shutil.rmtree(OUT, ignore_errors=True)
    rc, base = run("base", lambda d: None)
    if rc or {v for v, _ in base.values()} != {"PASS"}:
        print(f"baseline is not usable: {base}")
        return 1
    todo = list(cases())
    # files that no document names: say which of them could vanish without doc-check noticing
    rest = sorted(FILES - {name[len("deleted: "):] for name, *_ in todo})
    with ThreadPoolExecutor(6) as pool:
        got = list(pool.map(lambda c: run(c[0], c[1][3]), enumerate(todo)))
        unseen = [f for f, (rc, _) in zip(rest, pool.map(lambda c: run(f"rest{c[0]}", delete(c[1])), enumerate(rest))) if rc == 0]
    failed = 0
    for (name, item, text, _), (rc, g) in zip(todo, got):
        red = sorted(k for k, (v, _) in g.items() if v != "PASS")
        # a program or document that is gone may also take other items with it
        ok = rc != 0 and (item == "checker-ran" and red or g.get(item, ("",))[0] == "FAIL" and text in g[item][1])
        failed += not ok
        print(f"  {'PASS' if ok else 'FAIL'}  {name:<62} {', '.join(red) or 'nothing turned FAIL'}")
        if not ok:
            print(f"        wanted {item} {text!r}, got {g}")
    patches = [f for f in unseen if f.startswith("env/qemu/")]
    print(f"loss not seen: {len(patches)} patches in env/qemu (env-check sees it, by QEMU_PATCHES)"
          + "".join(f", {f}" for f in unseen if f not in patches))
    print(f"neg-doc: {len(todo) - failed}/{len(todo)} PASS")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
