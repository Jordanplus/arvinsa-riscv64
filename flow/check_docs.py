#!/usr/bin/env python3
"""doc-check: what the documents refer to must exist, and copied files must say where they come from. See flow/README.md.

Only files that git tracks or would add count, so nothing in .tools, build or flow/status can hide a loss.
"""
import json
import pathlib
import re
import subprocess
import sys

import status
from status import ROOT

FINDINGS = "docs/analysis/2026-12-25_research-findings.md"
RAW = "docs/analysis/data/2026-12-25_research-workflow.json"
NEG_LOG = "docs/phase_exit/p0-logs/neg-doc.txt"  # what neg_docs.py printed, so it names its broken examples
EVIDENCE = (RAW, "docs/analysis/data/2026-12-25_p1-decisions-evidence.json", NEG_LOG)  # raw text, not programs
# Named in the plan, written later. An entry whose file exists, or that no document names any more, is an error.
PLANNED = {
    "docs/phase_exit/p2.md", "docs/arch/perf-model.md",
    "docs/arch/microarchitecture.md", "docs/arch/threat-model.md", "docs/errata.md", "docs/ip/", "verification-plan.md",
    "rtl/", "dv/", "formal/", "synth/", "sta/", "power/", "release/",
}
# Not in this repo: (document, name) -> where it is.
ELSEWHERE = {
    ("project-plan.md", "plan.md"): "the workspace rule that D8 answers",
    ("project-plan.md", "perf-model/"): "the upstream project of the old core",
    ("sw/README.md", "build_image.sh"): "open-riscv-cva6/sw",
    ("sw/README.md", "isa_scan.py"): "open-riscv-cva6/sw",
    ("sw/README.md", "check_image.py"): "open-riscv-cva6/sw",
    ("docs/provenance.md", "target/riscv"): "QEMU",
    ("docs/provenance.md", "accel/tcg/cputlb.c"): "QEMU",
    ("docs/provenance.md", "cfgs/profile/RVA23S64.yaml"): "riscv-unified-db",
    ("docs/arch/isa-extensions.md", "src/profiles/rva23.adoc"): "riscv-isa-manual",
}
SUFFIX = r"\.(?:md|py|c|h|S|toml|mk|sh|ya?ml|json|html|ld|patch)"
CODE = (r"`([^`\n]+)`", r"<code>([^<\n]+)</code>")  # in a .md, in a .html
AREAS = "workload|isa|cores|modeling|reuse|microarch|ip_product|sw_platform"
OWN = ("flow/check_docs.py", "flow/neg_docs.py", NEG_LOG)  # full of broken examples
OLD_REPO = "open-riscv-cva6"  # its name may be said
OLD_CORE = re.compile("cva" + "6|cv64a60" + "ax", re.I)


def git(*args, **kw):
    return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True, **kw).stdout.splitlines()


FILES = {f for f in git("-c", "core.quotepath=off", "ls-files", "-co", "--exclude-standard") if (ROOT / f).is_file()}
DIRS = {str(p) for f in FILES for p in pathlib.PurePath(f).parents}
DOCS = sorted(f for f in FILES if f.endswith(".md"))
PAGES = sorted(f for f in FILES if f.endswith(".html"))
TEXT = {f: (ROOT / f).read_text(errors="replace") for f in FILES}


def normal(path):
    """Without . and .., or None when it leaves the repo."""
    out = []
    for p in path.split("/"):
        if p == "..":
            if not out:
                return None
            out.pop()
        elif p not in ("", "."):
            out.append(p)
    return "/".join(out)


def references():
    """(document, name, may it be relative to the root?)"""
    for f in DOCS:
        for m in re.finditer(r"\]\(([^)\s]+)\)", TEXT[f]):
            if not re.match(r"\w+:|#", m[1]):
                yield f, m[1].split("#")[0], False
    for f in DOCS + PAGES:
        for m in re.finditer(CODE[f in PAGES], TEXT[f]):
            for w in m[1].split():
                if re.search(rf"^[^/].*/|{SUFFIX}(:[\d-]+)?$", w) and not re.search(r"://|^[-~$\[]", w):
                    yield f, w, True
    for f in PAGES:
        for m in re.finditer(r"""(?:href|src)=["']([^"'#]+)""", TEXT[f]):
            if not re.match(r"\w+:", m[1]):
                yield f, m[1], False
    for f in sorted(FILES - {*DOCS, *PAGES}):  # comments and messages of programs
        if f.endswith((".json", ".patch")) or f in OWN:
            continue
        for m in re.finditer(rf"(?<![\w./-])((?:{'|'.join(sorted({d.split('/')[0] for d in DIRS} - {'.'}))})/[\w./-]*{SUFFIX})\b", TEXT[f]):
            yield f, m[1], True


def find(doc, name, from_root):
    """Why this name does not hold, or None; and the files it stands for."""
    path, _, line = name.partition(":")
    here = str(pathlib.PurePath(doc).parent)
    tries = [t for t in (normal(f"{here}/{path}"), normal(path) if from_root else None) if t]
    for t in tries:
        if "*" in t:
            hits = [f for f in FILES if pathlib.PurePath(f).full_match(t)]
        else:
            hits = [t] if t in FILES or t in DIRS else []
        if not hits and from_root and "/" not in path:  # a README may name a file in a directory below it
            hits = [f for f in FILES if pathlib.PurePath(f).name == path and pathlib.PurePath(here) in pathlib.PurePath(f).parents]
            hits = hits if len(hits) == 1 else []
        if hits:
            last = max(map(int, re.findall(r"\d+", line)), default=0)
            if last > len(TEXT.get(hits[0], "").splitlines()):
                return f"{doc}: {name}: {hits[0]} has fewer lines", hits
            return None, hits
    return f"{doc}: {name} does not exist", tries


def paths():
    bad, log, used, seen = [], [], set(), set()
    products = {}
    for doc, name, from_root in references():
        if (doc, name) in seen:
            continue
        seen.add((doc, name))
        why, hits = find(doc, name, from_root)
        planned = {h for h in hits if h in PLANNED or h + "/" in PLANNED}
        if why is None:
            log.append(f"ok        {doc}: {name} -> {' '.join(sorted(hits))}")
        elif (doc, name) in ELSEWHERE:
            used.add((doc, name))
            log.append(f"elsewhere {doc}: {name} ({ELSEWHERE[doc, name]})")
        elif planned:
            used |= planned
            log.append(f"planned   {doc}: {name}")
        elif name.startswith(OLD_REPO + "/"):
            log.append(f"elsewhere {doc}: {name}")
        elif re.search(r"[<|\\]|\bpN\.md$", name):
            log.append(f"pattern   {doc}: {name} (not checked)")
        else:
            products[doc, name] = why, hits
    for (doc, name), (why, hits) in products.items():
        if git("check-ignore", *(h + e for h in hits for e in ("", "/x"))):
            log.append(f"product   {doc}: {name} (not in git)")
        else:
            bad.append(why)
    bad += [f"{p} is planned in check_docs.py but exists" for p in sorted(PLANNED) if p.rstrip("/") in FILES | DIRS]
    names = {p if p in used else p.rstrip("/") for p in PLANNED}
    bad += [f"{p} is planned in check_docs.py but no document names it" for p in sorted(names - used)]
    bad += [f"{d}: {n} is in ELSEWHERE but is not used" for d, n in sorted(ELSEWHERE.keys() - used)]
    return bad, log


def findings():
    text, raw = TEXT[FINDINGS], json.dumps(json.loads(TEXT[RAW]))
    known = set(re.findall(rf"\[((?:{AREAS}) [\w-]+)\]", text))
    refuted = set(re.findall(rf"(?m)^### \[((?:{AREAS}) [\w-]+)\] 推翻", text))
    bad, log = [], []
    if not known or not refuted or "weak_recommendations" not in raw:
        bad.append(f"{FINDINGS} or {RAW} is not readable")
    for f in DOCS + PAGES:
        if f == FINDINGS:
            continue
        for m in re.finditer(rf"\[({AREAS}|\w+(?= (?:F|ISA-)\d)) ([^\]]+)\]", TEXT[f]):
            for part in m[2].split("、"):
                ref, _, note = part.partition(" ")
                key = f"{m[1]} {ref}"
                log.append(f"{f}: [{key}{' ' + note if note else ''}]")
                if ref in ("遺漏", "質疑"):
                    continue
                if key not in known:
                    bad.append(f"{f}: [{key}] is not in the findings")
                elif note not in ("", "更正", "備註"):
                    bad.append(f"{f}: [{key} {note}]: unknown suffix")
                elif (key in refuted) != (note == "更正"):
                    bad.append(f"{f}: [{key}] was refuted, cite 更正" if key in refuted else f"{f}: [{key}] has no correction")
    return bad, log


def numbers():
    """D, O, H, R and task numbers are defined; status.md repeats the decisions and open questions of the plan."""
    plan, stat, tasks = TEXT["project-plan.md"], TEXT["status.md"], TEXT["task-list.md"]
    done = set(re.findall(r"(?m)^\| (D\d+'*) \|", plan))
    open_ = set(re.findall(r"(?m)^\| (O\d+) \|", plan))
    closed = set(re.findall(r"(?m)^\| ~~([DO]\d+'*)~~ \|", plan))
    defined = done | open_ | closed | set(re.findall(r"(?m)^\| (H\d+[a-z]?|R\d+) ", plan)) \
        | {"H6"} | set(re.findall(r"(?m)^\| (P\d-\w+) \|", tasks))
    bad, log = [], [f"defined: {' '.join(sorted(defined))}"]

    def used_in(text):
        # not the names of findings; ranges such as O13–O15 are spelled out; re.A: a Chinese character ends a word
        text = re.sub(rf"\[(?:{AREAS}) [^\]]+\]", "", text)
        text = re.sub(r"([DOHR])(\d+)–\1(\d+)", lambda m: " ".join(f"{m[1]}{i}" for i in range(int(m[2]), int(m[3]) + 1)), text)
        return set(re.findall(r"(?a)(?<![\w-])(?:[DO]\d{1,2}|H\d{1,2}[a-z]?|R\d{1,2}|P\d-\w+)(?!\w)", text))

    for f in DOCS + PAGES:
        if f == FINDINGS:
            continue
        used = used_in(TEXT[f])
        log.append(f"{f}: {' '.join(sorted(used))}")
        bad += [f"{f}: {n} is not defined" for n in sorted(used - defined)]
    if lost := done - set(re.findall(r"(?m)^\| (D\d+'*) \|", stat)):
        bad.append(f"status.md lacks {' '.join(sorted(lost))}")
    listed = used_in(" ".join(re.findall(r"(?m)^\|.*", stat.partition("## 需要使用者裁決")[2].partition("\n## ")[0])))
    if listed != open_:
        bad.append(f"open questions in only one of project-plan.md and the table of status.md: {' '.join(sorted(listed ^ open_))}")
    m = re.search(r"還有 (\d+) 題", stat)
    if not m or int(m[1]) != len(open_):
        bad.append(f"status.md says {m and m[1]} open questions, project-plan.md has {len(open_)}")
    return bad, log


def targets():
    have = set(" ".join(re.findall(r"(?m)^([a-z][a-z0-9 -]*):", TEXT["Makefile"])).split())
    phony = set(re.search(r"(?m)^\.PHONY: (.*)", TEXT["Makefile"])[1].split())
    bad, log = [f"Makefile: {t} is not in .PHONY or has no rule" for t in sorted(have ^ phony)], [f"targets: {' '.join(sorted(have))}"]
    for f in sorted(FILES - {"flow/neg_docs.py", RAW}):
        for t in re.findall(r"(?:`|<code>)make ([a-z0-9-]+)(?:`|</code>)", TEXT[f]):
            log.append(f"{f}: make {t}")
            if t not in have:
                bad.append(f"{f}: make {t} does not exist")
    return bad, log


def provenance():
    """Copied files have a row, and nothing of the old core is left in a program."""
    rows = re.findall(r"(?m)^\| `([^`]+)`", TEXT["docs/provenance.md"])
    bad, log = [], [f"rows: {' '.join(rows)}"]
    bad += [f"docs/provenance.md: {r}: no such file" for r in rows if not any(pathlib.PurePath(f).full_match(r) for f in FILES)]
    for f in sorted(FILES):
        t = TEXT[f]
        if f.startswith("env/qemu/"):
            own = "\nWritten for this project on " in t
            if own == bool(re.search(r"\nBackport of QEMU commit [0-9a-f]{40}\n", t)):
                bad.append(f"{f}: neither or both of backport and written for this project")
        elif not f.endswith((".md", ".html")) and f not in EVIDENCE:
            if OLD_CORE.search(f + t.replace(OLD_REPO, "")):
                bad.append(f"{f}: names the old core")
            if f not in OWN and re.search(r"(?i)copyright|SPDX-License", t) and not any(pathlib.PurePath(f).full_match(r) for r in rows):
                bad.append(f"{f}: has a licence header but no row in docs/provenance.md")
        else:
            continue
        log.append(f)
    return bad, log


def main():
    items = []
    for check in (paths, findings, numbers, targets, provenance):
        bad, log = check()
        name = check.__name__
        items.append(status.item(name, "FAIL" if bad else "PASS", evidence="\n".join(bad + log) + "\n",
                                 detected=f"{len(log)} looked at", reason="; ".join(bad) or None))
    return status.write("doc-check", items)


if __name__ == "__main__":
    sys.exit(main())
