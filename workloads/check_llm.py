#!/usr/bin/env python3
"""llm-check: does llm.py record what the API says, play it back, and see every step of the agent that is not the recorded one?

A pretended API and a pretended harness, both here, talk through llm.py: once through record and relay, then with replay.
tape      the harness gets the same answers from the API, from relay and from replay, not faster than recorded
broken    an answer that is cut, damaged or stopped, no answer, another model: counted at the most it can cost, no further request goes
          out, no replay. Not so an API that is too busy, with its status or in the stream: the harness asks again, also in the replay
secrets   neither the key nor the headers that can name the account are in the tape or reach the harness, and the API gets the key
cap       once the money is spent, no request reaches the API
same      the recorded steps are accepted, also when a tool prints something else
differs   one thing changed in the replay: it must say STEPS differ, and why
Usage: check_llm.py [LLM_PY]
"""
import collections
import gzip
import http.client
import http.server
import json
import os
import pathlib
import re
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import zlib
from concurrent.futures import ThreadPoolExecutor

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "flow"))
import status  # noqa: E402

KEY, ACCOUNT = "the-secret-key", "the-name-of-the-account"
# what the pretended model asks for, and how each call ends
CALLS = [[("bash", {"command": "true"}, 0), ("bash", {"command": "false"}, 1)], [("write", {"path": "/a", "content": "x"}, 0)], [("bash", {"command": "exit 3"}, 3)]]
PAUSE = 0.3  # s, in the middle of every answer; half of it before the headers
MOST = 100000  # tokens that a request allows for its answer
TOKENS = {"input_tokens": 1000, "cache_creation_input_tokens": 2000, "cache_read_input_tokens": 3000, "output_tokens": 400}
PRICE = (1000 * 2 + 2000 * 2.5 + 3000 * 0.1 + 400 * 10) / 1e6  # USD: https://platform.claude.com/docs/en/models/sonnet-5-6/overview, 2026-12-26


class Api(http.server.BaseHTTPRequestHandler):
    protocol_version, asked, keys = "HTTP/1.1", 0, set()
    trouble = []  # what goes wrong with the next requests: a status, or "error" for an event in the stream

    def log_message(self, *a):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers["content-length"]))
        if self.path == "/none":
            Api.asked += 1
            self.close_connection = True
            return
        trouble = Api.trouble.pop(0) if Api.trouble else None
        k = Api.asked % (len(CALLS) + 1)
        Api.asked += trouble is None
        Api.keys.add(self.headers["x-api-key"])
        calls = CALLS[k] if k < len(CALLS) else []
        events = [{"type": "message_start", "message": {"usage": {**TOKENS, "output_tokens": 1}}}]
        events += [{"type": "content_block_start", "content_block": {"type": "tool_use", "id": f"t{k}{i}", "name": n, "input": x}} for i, (n, x, _) in enumerate(calls)]
        events += [{"type": "message_delta", "usage": TOKENS}, {"type": "message_stop"}][:0 if self.path == "/cut" else 2]
        if trouble:
            events = events[:trouble == "error"] + [{"type": "error", "error": {"type": "overloaded_error"}}]
        data = gzip.compress("".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events).encode())
        if trouble == 529:  # not a stream
            data = gzip.compress(json.dumps(events[0]).encode())
        if self.path == "/damaged":
            data = data[:30] + bytes(20) + data[50:]
        self.send_response(529 if trouble == 529 else 200)
        for h in (("content-type", "text/event-stream"), ("content-encoding", "gzip"), ("retry-after", "7"), ("anthropic-organization-id", ACCOUNT), ("content-length", str(len(data)))):
            self.send_header(*h)
        time.sleep(PAUSE / 2)
        self.end_headers()
        self.wfile.write(data[:40])
        self.wfile.flush()
        time.sleep(PAUSE * (10 if self.path == "/slow" else 1))
        self.wfile.write(data[40:])


def harness(port, cert, path="/v1/messages", change=lambda messages: None, stop=99, more=False, model="claude-sonnet-5-6"):
    """(answers, headers, seconds). change() gets the messages before each request."""
    tls = ssl.create_default_context(cafile=cert) if cert else None
    c = http.client.HTTPSConnection("localhost", port, context=tls, timeout=20) if cert else http.client.HTTPConnection("localhost", port, timeout=20)
    messages, got, start = [{"role": "user", "content": "do it"}], [], time.monotonic()
    waits, good = [], 0
    while len(got) < stop:
        change(messages)
        c.request("POST", path, json.dumps({"model": model, "max_tokens": MOST, "messages": messages}), {"content-type": "application/json", "x-api-key": "none"})
        asked = time.monotonic()
        r = c.getresponse()
        waits.append(time.monotonic() - asked)
        got.append((r.status, r.read(), dict(r.getheaders())))
        if r.status == 529 or r.status == 200 and b"event: error" in gzip.decompress(got[-1][1]):
            continue
        if r.status != 200:
            break
        good += 1
        blocks = [json.loads(line[6:]).get("content_block") for line in gzip.decompress(got[-1][1]).decode().split("\n") if line[:6] == "data: "]
        calls = [b for b in blocks if b]
        if not calls and not more:
            break
        k = good - 1
        ends = [e for *_, e in CALLS[k]] if k < len(CALLS) else []
        messages += [{"role": "assistant", "content": calls},
                     {"role": "user", "content": [{"type": "tool_result", "tool_use_id": b["id"], "is_error": e != 0,
                                                   "content": [{"type": "text", "text": f"output {time.time()}" + f"\n\nCommand exited with code {e}" * (e != 0)}]} for b, e in zip(calls, ends)]}]
    return got, (time.monotonic() - start, min(waits))


def other_cipher(port, cert):
    """One request; Python cannot choose the cipher of TLS 1.3."""
    body = json.dumps({"messages": [{"role": "user", "content": "do it"}]})
    p = subprocess.Popen(["openssl", "s_client", "-quiet", "-connect", f"localhost:{port}", "-CAfile", cert, "-ciphersuites", "TLS_CHACHA20_POLY1305_SHA256"],
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    p.stdin.write(f"POST /v1/messages HTTP/1.1\r\nhost: localhost\r\ncontent-length: {len(body)}\r\n\r\n{body}".encode())
    p.stdin.flush()
    p.stdout.readline()
    p.kill()


class Server:
    """llm.py in one of its modes; what it printed is in .said after the with block"""

    def __init__(self, llm, *args, **env):
        with socket.socket() as s:  # a port that is free
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.cmd, self.env = [sys.executable, llm, *map(str, args), "--listen", f"127.0.0.1:{self.port}"], {**os.environ, **env}

    def __enter__(self):
        self.p = subprocess.Popen(self.cmd, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        first = self.p.stdout.readline()
        if first != "ready\n":
            raise RuntimeError(f"{self.cmd[2]} does not start: {(first + self.p.communicate()[0])[-600:]}")
        return self

    def __exit__(self, *a):
        self.p.terminate()
        try:
            self.said = self.p.communicate(timeout=20)[0]
        except subprocess.TimeoutExpired:
            self.p.kill()
            self.said = f"does not end at SIGTERM: {self.p.communicate()[0]}"


def ending(n, code):
    """The n-th result in the messages ends with this code (0: well)."""
    return result(n, code != 0, f"Command exited with code {code}" if code else "fine")


def result(n, error, text):
    def change(messages):
        results = [b for m in messages if m["role"] == "user" and isinstance(m["content"], list) for b in m["content"]]
        if len(results) > n:
            results[n] |= {"is_error": error, "content": text}
    return change


def renamed(messages):
    for m in messages[1:2]:
        m["content"][0]["name"] = "read"


def shorter(messages):
    if len(messages) > 6:
        messages[6]["content"].pop()


def longer(messages):
    if len(messages) == 7:
        messages[6]["content"].append({"type": "tool_result", "tool_use_id": "t99", "is_error": False, "content": "fine"})


def argument(messages):
    for m in messages:
        for b in m["content"] if m["role"] == "assistant" else []:
            if b["name"] == "write":
                b["input"] = {**b["input"], "path": "/b"}


def order(messages):
    if len(messages) > 2:
        messages[2]["content"].sort(key=lambda b: b["tool_use_id"], reverse=True)


LATE = "Command timed out after 5 seconds. The shell exited with code {} after {} seconds, but background processes it started kept writing output until the timeout."
SAME = {  # the third result as recorded, and in the replay
    "two status lines, another time": [(True, "Command exited with code " + a + "\n" + LATE.format(0, b)) for a, b in (("7", 1.2), ("8", 1.3))],
    "a tool that prints a status line": [(False, f"Command exited with code {n}") for n in (1, 2)],
    "an error that quotes one": [(True, f"not found: Command exited with code {n}") for n in (1, 2)],
}
DIFFERENT = {  # what is changed in the replay -> what the verdict must say
    "ends well, recorded: 1": (dict(change=ending(1, 0)), r"request 4, step 4: .*recorded \[\['end', 't01', True, 'Command exited with code 1'\]\]"),
    "another exit code": (dict(change=ending(3, 4)), r"request 6, step 8: .*code 4.* recorded .*code 3"),
    "only the error flag": (dict(change=result(2, True, "fine")), r"request 5, step 6: .*True, ''\]\], recorded .*False, ''"),
    "timed out": (dict(recorded=result(2, True, LATE.format(0, 1.2)), change=result(2, True, LATE.format(2, 1.2))), r"request 5, step 6: .*code 2 .* recorded .*code 0 "),
    "timed out, recorded: exited": (dict(recorded=result(2, True, "Command exited with code 1"), change=result(2, True, "Command timed out after 5 seconds")),
                                    r"request 5, step 6: .*timed out.* recorded .*code 1"),
    "aborted": (dict(change=result(2, True, "Command aborted")), r"request 5, step 6: .*aborted.* recorded .*False"),
    "another tool": (dict(change=renamed), r"request 4, step 1: .*'read'.* recorded .*'bash'"),
    "one end less": (dict(change=shorter), r"request 6, step 8: \[\], recorded .*'t20'"),
    "one end more": (dict(change=longer), r"request 6, step 9: .*'t99'.* recorded \[\]"),
    "another argument": (dict(change=argument), r"request 5, step 5: .*/b.* recorded .*/a"),
    "another order": (dict(change=order), r"request 4, step 3: .*'t01'.* recorded .*'t00'"),
    "fewer requests": (dict(stop=2), r"2 requests, recorded 6"),
    "more requests": (dict(more=True), r"request 7, but only 6 are recorded"),
    "another path": (dict(path="/v1/other"), r"request 1: /v1/other, recorded /v1/messages"),
    "another cipher": (dict(cipher=True), r"request 1: cipher TLS_CHACHA20_POLY1305_SHA256, not TLS_AES_256_GCM_SHA384"),
    "ends without a code": (dict(recorded=result(2, True, "x\nCommand terminated without an exit code"), change=result(2, True, "x")), r"request 5, step 6: .*True, ''\]\], recorded .*terminated"),
}


def check(llm, d):
    """{item: (problems, evidence)}"""
    cert, both = d / "cert.pem", d / "both.pem"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes", "-days", "2", "-subj", "/CN=localhost", "-addext",
                    "subjectAltName=DNS:localhost", "-keyout", d / "key.pem", "-out", cert], check=True, capture_output=True)
    both.write_text(cert.read_text() + (d / "key.pem").read_text())
    api = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Api)
    api.handle_error = lambda *a: None  # connections that llm.py was stopped in
    threading.Thread(target=api.serve_forever, daemon=True).start()
    url, tape, n = f"http://127.0.0.1:{api.server_port}", d / "tape", len(CALLS) + 3
    out = collections.defaultdict(lambda: ([], []))

    def note(item, bad, evidence):
        out[item][0].extend(bad)
        out[item][1].append(str(evidence))

    def played(change=None, recorded=None, cipher=False, **how):
        """What replay says; recorded() changes the messages on the tape."""
        lines = [json.loads(line) for line in tape.read_text().splitlines()]
        for x in lines if recorded else []:
            body = json.loads(x["body"])
            recorded(body["messages"])
            x["body"] = json.dumps(body)
        with tempfile.NamedTemporaryFile("w", dir=d) as f:
            f.write("".join(json.dumps(x) + "\n" for x in lines))
            f.flush()
            with Server(llm, "replay", f.name, "--cert", both) as p:
                other_cipher(p.port, cert) if cipher else harness(p.port, cert, change=change or (lambda messages: None), **how)
        return p.said

    Api.trouble = [529, "error"]
    def refused(name, bad):
        try:
            with Server(llm, "replay", bad, "--cert", both):
                said = "ready"
        except RuntimeError as e:
            said = str(e)
        note("broken", [f"{name}: replay takes the tape"] * ("is not a complete recording" not in said), said)

    direct, _ = harness(api.server_port, None)
    Api.trouble = [529, "error"]
    with Server(llm, "record", tape, "--cap", 10, "--api", url, ANTHROPIC_API_KEY=KEY + "\r\n") as r, Server(llm, "relay", f"http://127.0.0.1:{r.port}", "--cert", both) as y:
        first, _ = harness(y.port, cert)
    with Server(llm, "replay", tape, "--cert", both) as p:
        again, (seconds, first_wait) = harness(p.port, cert)
    plain = [(s, gzip.decompress(b), h["retry-after"]) for s, b, h in direct]
    for name, got in (("relay", first), ("replay", again)):
        note("tape", [f"{name}: not the answers of the API"] * ([(s, gzip.decompress(b), h.get("retry-after")) for s, b, h in got] != plain), f"{name}: {len(got)} answers")
    note("tape", [f"replay takes {seconds:.2f} s, recorded {n * PAUSE * 1.5:.2f} s and more"] * (seconds < n * PAUSE * 1.5), f"replay takes {seconds:.2f} s")
    note("tape", [f"headers after {first_wait:.2f} s, recorded {PAUSE / 2:.2f} s and more"] * (first_wait < PAUSE / 2), f"headers after {first_wait:.2f} s")
    note("same", [f"says {p.said!r}"] * (p.said != f"STEPS same: {n} requests, 8 steps\n"), p.said)
    text = tape.read_text() + json.dumps([h for *_, h in first])
    note("secrets", [f"{x} got out" for x in (KEY, ACCOUNT) if x in text] + [f"the API got the keys {Api.keys}"] * (Api.keys != {"none", KEY}), f"keys at the API: {Api.keys}, {len(text)} characters looked at")
    said = [float(x) for x in re.findall(r"([\d.]+) USD so far", r.said)]
    each = [b - a for a, b in zip([0, *said], said)]  # nothing for the 529, the most possible for the error in the stream
    note("cap", [f"counts {each} USD, not {PRICE:.4f} per answer"] * (len(said) != n or each[0] != 0 or not MOST * 10 / 1e6 < each[1] < MOST * 10 / 1e6 + 0.01 or any(abs(x - PRICE) > 2e-4 for x in each[2:])), r.said)
    for name, how, reached, most in (("cut", dict(path="/cut"), 1, True), ("no answer", dict(path="/none"), 1, True), ("damaged", dict(path="/damaged"), 1, True),
                                     ("stopped", dict(path="/slow"), 1, True), ("another model", dict(model="claude-fable-5-2"), 0, False)):
        before, bad = Api.asked, d / f"{name}.tape"
        with Server(llm, "record", bad, "--cap", 10, "--api", url, ANTHROPIC_API_KEY=KEY) as r:
            def ask(**x):
                try:
                    harness(r.port, None, stop=1, **x)
                except (http.client.HTTPException, OSError, ValueError, zlib.error):
                    pass
            if name == "stopped":
                threading.Thread(target=ask, kwargs=how).start()
                time.sleep(PAUSE * 3)
            else:
                ask(**how)
                ask()  # a good request
        note("broken", [f"{name}: {Api.asked - before} requests got to the API, not {reached}"] * (Api.asked - before != reached), f"{name}: {r.said}")
        usd = [float(x) for x in re.findall(r"([\d.]+) USD so far", r.said)]
        note("broken", [f"{name}: counts {usd} USD"] * (most and not (len(usd) == 1 and MOST * 10 / 1e6 < usd[0] < MOST * 10 / 1e6 + 0.01)), usd)
        refused(name, bad)
    before = Api.asked = 0  # the answers start with the first one again
    with Server(llm, "record", d / "capped", "--cap", PRICE * 1.5, "--api", url, ANTHROPIC_API_KEY=KEY) as r:
        got, _ = harness(r.port, None)
    note("cap", [f"{Api.asked - before} requests got to the API, not 2"] * (Api.asked - before != 2) + ["the harness was not refused"] * (got[-1][0] != 403), r.said)
    refused("capped", d / "capped")

    with ThreadPoolExecutor(8) as pool:
        same = pool.map(lambda v: played(recorded=result(2, *v[0]), change=result(2, *v[1])), SAME.values())
        ran = pool.map(lambda v: played(**v[0]), DIFFERENT.values())
    for name, said in zip(SAME, same):
        note("same", [f"{name}: says {said[:300]!r}"] * (said != f"STEPS same: {n} requests, 8 steps\n"), f"{name}: {said}")
    for (name, (_, why)), said in zip(DIFFERENT.items(), ran):
        note("differs", [f"{name}: says {said[:300]!r}"] * (not re.search(rf"^STEPS differ: .*{why}", said, re.M)), f"{name}: {said}")
    api.shutdown()
    return out


def main():
    llm = sys.argv[1] if len(sys.argv) > 1 else HERE / "llm.py"
    with tempfile.TemporaryDirectory() as d:
        try:
            got = check(llm, pathlib.Path(d))
        except (RuntimeError, OSError, EOFError, zlib.error, http.client.HTTPException, ValueError) as e:
            got = {"runs": ([f"{type(e).__name__}: {e}"], [])}
    return status.write("llm-check", [status.item(k, "FAIL" if bad else "PASS", reason="; ".join(bad) or None, evidence="\n".join(log)) for k, (bad, log) in got.items()])


if __name__ == "__main__":
    sys.exit(main())
