#!/usr/bin/env python3
"""Negative tests of llm-check: break llm.py in one place. Exactly the items named must turn red. The baseline has to be all PASS first."""
import json
import os
import pathlib
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

HERE = pathlib.Path(__file__).resolve().parent
ROOT, OUT = HERE.parent, "build/neg/llm"
ITEMS = {"tape", "broken", "same", "secrets", "cap", "differs"}
CASES = {  # name: (old, new, red items)
    "answer cut short": ("            yield base64.b64decode(c)\n", "            yield base64.b64decode(c)[:-1]\n", {"runs"}),
    "does not wait": ("time.sleep(max(0, start + t - time.monotonic()))", "pass", {"tape"}),
    "status is always 200, also at the cap": ("self.send(403,", "self.send(200,", {"runs"}),
    "key in the tape": ('"path": self.path, "body"', '"path": self.path, "key": s.key, "body"', {"secrets"}),
    "all headers are kept": (" if k.lower() in KEEP]", " if k.lower() not in ('transfer-encoding', 'content-length')]", {"secrets"}),
    "the key of the harness goes to the API": ('"x-api-key": s.key', '"x-api-key": self.headers["x-api-key"]', {"secrets"}),
    "no cap": ("or s.spent >= s.cap or", "or", {"cap", "broken"}),
    "output is free": ('"output_tokens": 10}', '"output_tokens": 0}', {"cap", "broken"}),
    "the first count of the tokens": ("int(n[-1])", "int(n[0])", {"cap"}),
    "too busy is the end": ("exchange[\"status\"] in (0, 200) and not re", "not re", {"runs"}),
    "an error in the stream is the end": ('|^event: error', "", {"runs"}),
    "replay is never too busy": ('self.send(x["status"], x["headers"], wait())', 'self.send(200, x["headers"], wait())', {"tape", "same", "differs"}),
    "retry-after is lost": (', "retry-after")', ")", {"tape"}),
    "damaged answers are fine": ("    except zlib.error as e:", "    except KeyError as e:", {"broken"}),
    "stopped answers are fine": ('if a.mode == "record" and s.now:', "if False:", {"broken"}),
    "a refusal is not on the tape": ('            write(s, {**x, "broken"', '            0 and write(s, {**x, "broken"', {"broken"}),
    "the key as it is": ('os.environ["ANTHROPIC_API_KEY"].strip()', 'os.environ["ANTHROPIC_API_KEY"]', {"runs"}),
    "the input of a cut answer is free": ('len(exchange["body"].encode())', "0", {"cap", "broken"}),
    "without an exit code not looked at": ("exited|timed out|aborted|terminated", "exited|timed out|aborted", {"differs"}),
    "headers at once": ('        time.sleep(max(0, start + x["begin"] - time.monotonic()))\n', "", {"tape"}),
    "goes on after a broken answer": ("if s.broken or s.spent", "if s.spent", {"broken"}),
    "a cut answer is fine": ("        if cut(x) and not s.broken:", "        if False:", {"broken"}),
    "a cut answer costs what it says": ("    if exchange[\"status\"] in (0, 200) and b'\"message_stop\"' not in data:", "    if False:", {"cap", "broken"}),
    "any model": ("or model != MODEL:", "or False:", {"broken"}),
    "replays a broken tape": ('if not s.tape or any("broken" in x for x in s.tape):', "if False:", {"broken"}),
    "error flag not looked at": ('bool(b.get("is_error")), end]', "True, end]", {"differs"}),
    "timeouts not looked at": ("exited|timed out|aborted|terminated", "exited|aborted|terminated", {"same", "differs"}),
    "aborted not looked at": ("exited|timed out|aborted|terminated", "exited|timed out|terminated", {"differs"}),
    "the first status line": ("end[-1]) if end", "end[0]) if end", {"same"}),
    "status lines anywhere": ('r"^Command (?:', 'r"Command (?:', {"same"}),
    "the time counts": ('re.sub(r"[\\d.]+ seconds", "", end[-1])', "end[-1]", {"same"}),
    "status lines without an error": (' if end and b.get("is_error") else ""', ' if end else ""', {"same"}),
    "name of the tool not looked at": ('b["id"], b["name"], b["input"]', 'b["id"], b["input"]', {"differs"}),
    "missing last steps are fine": ("if new != old:", "if new != old[:len(new)]:", {"differs"}),
    "more last steps are fine": ("if new != old:", "if new[:len(old)] != old:", {"differs"}),
    "ends of calls not looked at": ('            elif b["type"] == "tool_result":', '            elif b["type"] == "none":', {"same", "differs"}),
    "calls not looked at": ('            if b["type"] == "tool_use":', '            if b["type"] == "none":', {"same", "differs"}),
    "arguments not looked at": ('b["name"], b["input"]]', 'b["name"]]', {"differs"}),
    "exit code not looked at": ('bool(b.get("is_error")), end]', 'bool(b.get("is_error"))]', {"differs"}),
    "whole output looked at": ('bool(b.get("is_error")), end]', 'bool(b.get("is_error")), text]', {"same", "differs"}),
    "order not looked at": ("    return found\n", "    return sorted(found, key=str)\n", {"differs"}),
    "steps not compared": ("        if new != old:", "        if False:", {"differs"}),
    "fewer requests are fine": ("    if asked < len(tape):", "    if False:", {"differs"}),
    "more requests are fine": ('            s.bad.append(f"request {s.asked}, but only {len(s.tape)} are recorded")\n', "", {"differs"}),
    "path not looked at": ('if self.path != x["path"]:', "if False:", {"differs"}),
    "cipher not looked at": ("if self.connection.cipher()[0] != CIPHER:", "if False:", {"differs"}),
    "always the same": ('return f"STEPS differ: {\'; \'.join(bad)}" if bad else', "return", {"differs"}),
    "no verdict": ("        print(verdict(s.asked, s.tape, s.bad), flush=True)", "        pass", {"same", "differs"}),
    "does not start": ('    print("ready", flush=True)', "    raise SystemExit", {"runs"}),
}


def run(name, text):
    d = f"{OUT}/{list(CASES).index(name) if name in CASES else 'base'}"
    (ROOT / d).mkdir(parents=True)
    (ROOT / d / "llm.py").write_text(text)
    subprocess.run([sys.executable, ROOT / "flow/status.py", "run", "llm-check", "--", sys.executable, HERE / "check_llm.py", ROOT / d / "llm.py"],
                   capture_output=True, env={**os.environ, "STATUS_DIR": d})
    return {i["id"] for i in json.loads((ROOT / d / "llm-check.json").read_text())["items"] if i["status"] != "PASS"}, \
        {i["id"] for i in json.loads((ROOT / d / "llm-check.json").read_text())["items"]}


def main():
    shutil.rmtree(ROOT / OUT, ignore_errors=True)
    good = (HERE / "llm.py").read_text()
    red, items = run("base", good)
    if red or items != ITEMS:
        sys.exit(f"baseline is not usable: red {red}, items {items}")

    def one(name):
        old, new, want = CASES[name]
        if good.count(old) != 1:
            return f"{good.count(old)} places for the change, not 1"
        red, _ = run(name, good.replace(old, new))
        return "" if red == want else f"red: {sorted(red)}, not {sorted(want)}"
    with ThreadPoolExecutor(6) as pool:
        got = dict(zip(CASES, pool.map(one, CASES)))
    for name, bad in got.items():
        print(f"  {'FAIL' if bad else 'PASS'}      {name}{': ' * bool(bad)}{bad}")
    n = sum(not b for b in got.values())
    print(f"neg-llm: {n}/{len(got)} PASS")
    return n != len(got)


if __name__ == "__main__":
    sys.exit(main())
