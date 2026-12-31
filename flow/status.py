#!/usr/bin/env python3
"""Status files: one JSON per check, written only through write(). See flow/README.md.

A checker calls write(); it cannot state its own verdict. Run checkers through
    flow/status.py run <check> -- <command...>
so that a crash, a missing file or a stale file ends as FAIL.
"""
import datetime
import hashlib
import json
import os
import pathlib
import platform
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
STATUSES = ("PASS", "FAIL", "SKIP", "NOT_RUN", "WAIVED", "ADVISORY")
EXIT = {"PASS": 0, "FAIL": 1, "INCOMPLETE": 2}


def status_dir():
    return ROOT / os.environ.get("STATUS_DIR", "flow/status")


def platform_name():
    if sys.platform == "darwin":
        return "mac"
    if "COLAB_RELEASE_TAG" in os.environ:
        return "colab"
    return "lima-x86" if os.path.isdir("/srv/x86") else "lima"   # /srv/x86: made by experiments/timing-area/vm.sh


def item(id, status, evidence=None, expected=None, detected=None, reason=None, waived_by=None):
    """evidence: raw output (str); stored next to the status file and bound by sha256."""
    return dict(id=id, status=status, expected=expected, detected=detected, reason=reason,
                waived_by=waived_by, evidence=evidence)


def problem(i):
    """Why this item is malformed, or None."""
    if i["status"] not in STATUSES:
        return f"unknown status {i['status']!r}"
    if i["status"] == "PASS" and not i["evidence"]:
        return "PASS without evidence"
    if i["status"] != "PASS" and not i["reason"]:
        return f"{i['status']} without a reason"
    if i["status"] == "WAIVED" and not i["waived_by"]:
        return "WAIVED without waived_by"


def verdict(items):
    """(verdict, reasons). ADVISORY items never count."""
    fails = [i["id"] for i in items if i["status"] == "FAIL"]
    if not items:
        return "FAIL", ["no items: nothing was checked"]
    if fails:
        return "FAIL", [f"FAIL: {x}" for x in fails]
    open_ = [f"NOT_RUN: {i['id']}" for i in items if i["status"] == "NOT_RUN"]
    if not any(i["status"] == "PASS" for i in items):
        open_.append("no item passed")
    return ("INCOMPLETE", open_) if open_ else ("PASS", [])


def git(*args):
    r = subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else None


def write(check, items):
    """Write the status file and return the process exit code."""
    items = [dict(i) for i in items]
    ids = [i["id"] for i in items]
    if len(ids) != len(set(ids)):
        raise ValueError(f"duplicate item ids in {check}")
    ev_dir = status_dir() / "evidence" / check
    for i in items:
        if problem(i):
            raise ValueError(f"{check}/{i['id']}: {problem(i)}")
        text, i["evidence"], i["evidence_sha256"] = i["evidence"], None, None
        if text:
            ev_dir.mkdir(parents=True, exist_ok=True)
            p = ev_dir / f"{i['id']}.log"
            p.write_text(text)
            i["evidence"] = os.path.relpath(p, ROOT)
            i["evidence_sha256"] = hashlib.sha256(p.read_bytes()).hexdigest()
    v, reasons = verdict(items)
    commit = git("rev-parse", "HEAD")
    doc = dict(schema="riscv64.status", schema_version=1, check=check, verdict=v, reasons=reasons,
               generated_at=datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
               platform=platform_name(), machine=platform.machine(), repo_commit=commit,
               repo_dirty=bool(git("status", "--porcelain")) if commit else None, items=items)
    status_dir().mkdir(parents=True, exist_ok=True)
    (status_dir() / f"{check}.json").write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n")
    return EXIT[v]


def load(check):
    """Read a status file back and re-derive everything in it; ValueError if it does not hold."""
    try:
        d = json.loads((status_dir() / f"{check}.json").read_text())
        if (d["schema"], d["schema_version"], d["check"]) != ("riscv64.status", 1, check):
            raise ValueError("not a status file of this check")
        for i in d["items"]:
            if problem(i):
                raise ValueError(f"{i['id']}: {problem(i)}")
            if i["evidence"] and hashlib.sha256((ROOT / i["evidence"]).read_bytes()).hexdigest() != i["evidence_sha256"]:
                raise ValueError(f"{i['id']}: evidence does not match its sha256")
        if d["verdict"] != verdict(d["items"])[0]:
            raise ValueError("verdict does not follow from the items")
        return d
    except (OSError, KeyError, TypeError, json.JSONDecodeError) as e:
        raise ValueError(f"unreadable status file: {e!r}") from e


def run(check, cmd):
    f = status_dir() / f"{check}.json"
    f.unlink(missing_ok=True)
    rc = subprocess.run(cmd).returncode
    try:
        d = load(check)
        if rc != EXIT[d["verdict"]]:
            raise ValueError(f"exit code {rc} does not match verdict {d['verdict']}")
    except ValueError as e:
        write(check, [item("checker-ran", "FAIL", reason=f"{e} (exit code {rc})")])
        d = load(check)
    for i in d["items"]:
        note = i["reason"] or i["detected"] or ""
        print(f"  {i['status']:<9} {i['id']:<22} {note}")
    print(f"{check}: {d['verdict']} ({sum(i['status'] == 'PASS' for i in d['items'])}/{len(d['items'])} PASS)")
    return EXIT[d["verdict"]]


if __name__ == "__main__":
    if len(sys.argv) < 5 or sys.argv[1] != "run" or sys.argv[3] != "--":
        sys.exit("usage: status.py run <check> -- <command...>")
    sys.exit(run(sys.argv[2], sys.argv[4:]))
