#!/usr/bin/env python3
"""Negative tests of platform-agent, all with its short item: break the runtime, the guest's side, the text or the tape in one place; the item
must FAIL for the reason that is named."""
import base64
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "platform")]
import check_agent  # noqa: E402
from neg_npu import changed  # noqa: E402

OUT = ROOT / "build/neg/platform-agent"


def llm(name):
    def change(d, old, new):
        shutil.copytree(ROOT / "sw/llm", d / "src", ignore=shutil.ignore_patterns("__pycache__"))
        changed(d / "src" / name, d / "src" / name, old, new)
        return ["--llm", d / "src"]
    return change


def guest(d, old, new):
    return ["--guest", changed(ROOT / "workloads/npu_llm.py", d / "npu_llm.py", old, new)]


def tape(d, change):
    x = [json.loads(line) for line in check_agent.short(d / "tape").read_text().splitlines()]
    change(x)
    (d / "tape").write_text("".join(json.dumps(e) + "\n" for e in x))
    return ["--tape", d / "tape"]


def other_step(x):
    """The second request has the first tool call with another argument"""
    body = json.loads(x[1]["body"])
    call = next(b for m in body["messages"] if m["role"] == "assistant" for b in m["content"] if b["type"] == "tool_use")
    call["input"] = {**call["input"], "more": 1}
    x[1]["body"] = json.dumps(body)


def refused(x):
    x[1] |= {"status": 400, "headers": [["content-type", "application/json"]],
             "chunks": [[0, base64.b64encode(b'{"type":"error","error":{"type":"invalid_request_error","message":"no"}}').decode()]]}


runtime, text = llm("main.c"), llm("chat.py")
N = r"-?\d+"
CASES = [  # name, what to break, how, the reason
    ("the answer goes out without the model", guest, ("                    model.ask(self.body, data)", "                    pass"), r"the model was asked 0 times, not 2; the order is .*"),
    ("the model computes on the CPU", guest, ("NPU, BATCH, PING = 1,", "NPU, BATCH, PING = 2,"), rf"request 1, bytes from the array: 0, not {N}; .*"),
    ("the model has lost its layer", runtime, ("l < h->layers; l++) {\n    rms(", "l + 1 < h->layers; l++) {\n    rms("), rf"request 1, bytes from the array: {N}, not {N}; .*"),
    ("the last token but one of an answer is not computed", runtime, ("if (i + 1 < ask.answer) forward(known", "if (i + 2 < ask.answer) forward(known"), rf"request 1, bytes from the array: {N}, not {N}; .*"),
    ("the last part of the prompt is not computed", runtime, ("for (u32 i = 0; i < ask.prompt; i += run.batch) {", "for (u32 i = 0; i < ask.prompt; i += run.batch) if (ask.prompt < 1000 || i + run.batch < ask.prompt) {"),
     rf"request 1, bytes from the array: {N}, not {N}; request 1, STATES: .*"),
    ("the model goes on at the wrong place", runtime, ("forward(token + i, rows, ask.at + i,", "forward(token + i, rows, ask.at + i + (ask.at > 1024),"), rf"(request 2, bytes from the array: {N}, not {N}; )?request 2, STATES: .*"),
    ("the answer is read at the wrong place", runtime, ("forward(known, 1, ask.at + ask.prompt + i, logits)", "forward(known, 1, ask.at + ask.prompt + i - (ask.at && i == 5), logits)"), rf"request 2, STATES: {N}, not {N}; request 2, HASH: {N}, not {N}; request 2, CHOSEN: {N}, not {N}"),
    ("the model reads other tokens than the guest has made", guest, ("new = [*prompt[kept:], *answer]", "new = [*prompt[kept:-1], 0, *answer]"), rf"request 1, TEXT: {N}, not {N}; request 2, TEXT: {N}, not {N}; request 1, STATES: .*"),
    ("the attention sees only the last 40 tokens", runtime, ("sum += w[n] = expo(w[n] - most);", "sum += w[n] = n + 40 < seen ? 0 : expo(w[n] - most);"), rf"request 1, STATES: {N}, not {N}; request 1, HASH: {N}, not {N}; .*"),
    ("the answer goes out before the model has computed it", guest, ("            t.start()\n", "            t.start()\n            yield data\n            return\n"), r"(.*; )?the order is came sent .*"),
    # The first request of the tape: the second is now and then the same as what comes, byte for byte, because only a time in it differs
    ("the array's work for all tokens of a batch but the last is lost", runtime, ("feed(&layer[l], y, rows, z);\n", "feed(&layer[l], y, rows, z);\n    for (u32 i = 0; i < (rows - 1) * n; i++) z[i] = 0;\n"),
     rf"request 1, STATES: {N}, not {N}; request 2, STATES: {N}, not {N}"),
    ("the model takes always the same token", runtime, ("if (!b) best = top;", "if (!b) best = top * 0;"), rf"request 1, CHOSEN: {N}, not {N}; request 2, CHOSEN: {N}, not {N}"),
    ("the last answer has another word", guest, ("            yield data\n", '            yield data if self.server.asked == 1 else data.replace(b\'"text": "I \', b\'"text": "We \', 1)\n'), r"request 2: another answer than on the tape has gone out"),
    ("the model gets a request of the tape", guest, ("        self.body = body\n", "        self.body = self.server.tape[0]['body'].encode()\n"), r"request 2: the model got another request than has come; .*"),
    ("the model starts from the beginning each time", guest, ("kept = min(kept, len(prompt) - 1)", "kept = 0"), rf"request 2, kept: 0, not {N}; .*"),
    ("the model leaves out the first new token", guest, ("kept = min(kept, len(prompt) - 1)", "kept = min(kept, len(prompt) - 1) + 1"), r"STEPS: \[.differ: the model: RuntimeError: .*"),
    ("only the first block of an answer is computed", guest, ("chat.answer(chat.spoken(stream))", "chat.answer(chat.spoken(stream)[:1])"), rf"request 1, answer: {N}, not {N}; .*"),
    ("the end of a line is not part of the token before", text, ("[^{s}{l}{n}]+[\\r\\n]*|", "[^{s}{l}{n}]+|"), rf"request 1, prompt: {N}, not {N}; .*"),
    ("pairs that were learned at about the same time are joined from left to right", text, ("{tuple(m): i for i, m", "{tuple(m): i // 64 for i, m"), rf"request 1, prompt: {N}, not {N}; .*"),
    ("another step than on the tape", tape, (other_step,), r"STEPS: \[.differ: request 2, step 1: .*"),
    ("the agent ends with an error", tape, (refused,), r"HARNESS: \['1'\], not 0; .*"),
]


def one(x):
    i, (_, change, how, _) = x
    d = OUT / f"{i:02}"
    d.mkdir(parents=True)
    args = change(d, *how) if change else []
    subprocess.run([sys.executable, ROOT / "flow/status.py", "run", "platform-agent", "--", sys.executable, ROOT / "platform/check_agent.py", "--only", "short", "--keep", d, *args],
                   capture_output=True, env={**os.environ, "STATUS_DIR": str(d.relative_to(ROOT))})
    x = json.loads((d / "platform-agent.json").read_text())["items"][0]
    return x["status"], x["reason"] or ""


def main():
    pick = [c for c in CASES if not sys.argv[1:] or any(w in c[0] for w in sys.argv[1:])]  # words of names, to try a few
    shutil.rmtree(OUT, ignore_errors=True)
    failed = 0
    with ThreadPoolExecutor(3) as pool:  # each has a guest with more than 8 GB
        (st, why), *results = pool.map(one, enumerate([("", None, (), ""), *pick]))
    if st != "PASS":
        print(f"baseline is not PASS: {why}")
        return 1
    for (name, *_, words), (st, why) in zip(pick, results):
        ok = st == "FAIL" and re.fullmatch(words, why, re.S) is not None
        failed += not ok
        print(f"  {'PASS' if ok else 'FAIL'}  {name}: {why[:130 if ok else 600]}")
    print(f"neg-platform-agent: {len(pick) - failed}/{len(pick)} PASS" + f", {len(CASES) - len(pick)} not run" * (len(pick) != len(CASES)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
