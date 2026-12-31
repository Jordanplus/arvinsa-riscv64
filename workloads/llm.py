"""The LLM's side of a trajectory: record it once, then play it back (docs/workloads.md, section 5).

  llm.py record TAPE --cap USD   on the host: passes requests on to the API and writes TAPE. Only this one has the key
                                 (ANTHROPIC_API_KEY in the environment); neither the guest nor the tape ever gets it
  llm.py relay URL               in the guest: TLS towards the harness, passes everything on to `record` at URL
  llm.py replay TAPE             in the guest: TLS towards the harness, answers from TAPE after the recorded waiting times

A tape has one line of JSON for each request, in order: path, body, status, headers, begin [seconds until they came], chunks [seconds
since the request, base64]. If anything goes wrong while recording, the line says why under "broken", no further request goes out
(the recording has to be made again anyway), and `replay` does not take the tape.
`replay` compares the steps of the agent with the recorded ones: the order of the tool calls, their arguments, and how each
ended. At SIGTERM it prints one line, "STEPS same ..." or "STEPS differ ...".
"""
import argparse
import base64
import http.client
import http.server
import json
import os
import re
import signal
import ssl
import sys
import threading
import time
import urllib.parse
import zlib

API = "https://api.anthropic.com"
CIPHER = "TLS_AES_256_GCM_SHA384"
KEEP = ("content-type", "content-encoding", "retry-after")  # of the answer; other headers can name the account
PASS = ("content-type", "anthropic-version", "anthropic-beta", "user-agent")  # of the request
MODEL = "claude-sonnet-5-6"
PRICE = {"input_tokens": 2, "cache_creation_input_tokens": 2.5, "cache_read_input_tokens": 0.1, "output_tokens": 10}  # USD per million


def steps(body):
    """What the agent has done so far, as the harness reports it: every tool call, and how every one ended."""
    found = []
    for m in json.loads(body).get("messages", []):
        for b in m["content"] if isinstance(m["content"], list) else []:
            if b["type"] == "tool_use":
                found.append(["call", b["id"], b["name"], b["input"]])
            elif b["type"] == "tool_result":
                text = b.get("content") or ""
                text = text if isinstance(text, str) else "\n".join(c.get("text", "") for c in text)
                end = re.findall(r"^Command (?:exited|timed out|aborted|terminated).*", text, re.M)  # Pi's own last line
                end = re.sub(r"[\d.]+ seconds", "", end[-1]) if end and b.get("is_error") else ""  # the time differs, the exit code must not
                found.append(["end", b["tool_use_id"], bool(b.get("is_error")), end])
    return found


def answer(exchange):
    data = b"".join(base64.b64decode(c) for _, c in exchange["chunks"])
    coding = dict(exchange["headers"]).get("content-encoding")
    return zlib.decompressobj(47).decompress(data) if coding else data  # gzip or zlib; record asks for nothing else


def cut(exchange):
    """An answer without its end. Not so an error that the API reports, with its status or in the stream: the harness may ask again."""
    return exchange["status"] in (0, 200) and not re.search(rb'"message_stop"|^event: error', answer(exchange), re.M)


def cost(exchange):
    """USD of one answer. The last number of each kind counts: an answer that comes in pieces repeats them, growing.
    The output is known only at the end: if that did not come, as much as the request allows, for an input of a token per byte."""
    data = answer(exchange)
    if exchange["status"] in (0, 200) and b'"message_stop"' not in data:
        return (len(exchange["body"].encode()) * PRICE["cache_creation_input_tokens"] + json.loads(exchange["body"])["max_tokens"] * PRICE["output_tokens"]) / 1e6
    return sum(int(n[-1]) * usd / 1e6 for key, usd in PRICE.items() if (n := re.findall(rf'"{key}":\s*(\d+)'.encode(), data)))


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    lock = threading.Lock()  # one request at a time: the tape is a sequence

    def log_message(self, *a):
        pass

    def do_POST(self):
        body = self.rfile.read(int(self.headers["content-length"]))
        with self.lock:
            self.answer(body, time.monotonic())

    def send(self, status, headers, chunks):
        self.send_response(status)
        for k, v in headers:
            self.send_header(k, v)
        self.send_header("transfer-encoding", "chunked")
        self.end_headers()
        for c in chunks:
            self.wfile.write(b"%x\r\n%s\r\n" % (len(c), c))
            self.wfile.flush()
        self.wfile.write(b"0\r\n\r\n")

    def ask(self, url, body, headers):
        u = urllib.parse.urlsplit(url)
        c = (http.client.HTTPSConnection if u.scheme == "https" else http.client.HTTPConnection)(u.netloc, timeout=900)
        c.request("POST", self.path, body, headers)
        r = c.getresponse()
        return r.status, [[k.lower(), v] for k, v in r.getheaders() if k.lower() in KEEP], iter(lambda: r.read1(65536), b"")


class Record(Handler):
    def answer(self, body, start):
        s, model = self.server, json.loads(body).get("model")
        x = {"path": self.path, "body": body.decode(), "status": 0, "headers": [], "begin": 0, "chunks": []}
        if s.broken or s.spent >= s.cap or model != MODEL:
            s.broken = s.broken or (f"the model is {model}" if model != MODEL else f"{s.spent:.4f} USD spent, the cap is {s.cap}")
            write(s, {**x, "broken": f"refused: {s.broken}"})
            return self.send(403, [["content-type", "application/json"]], [b'{"type":"error","error":{"type":"permission_error","message":"refused by llm.py"}}'])
        headers = {k: self.headers[k] for k in PASS if self.headers[k]}

        s.now = x

        def keep():
            for c in chunks:
                x["chunks"].append([round(time.monotonic() - start, 6), base64.b64encode(c).decode()])
                yield c
        try:
            x["status"], x["headers"], chunks = self.ask(s.api, body, {**headers, "x-api-key": s.key, "accept-encoding": "gzip"})
            x["begin"] = round(time.monotonic() - start, 6)
            self.send(x["status"], x["headers"], keep())
        except (OSError, http.client.HTTPException) as e:  # of the API, or the harness has hung up
            s.broken = x["broken"] = f"{type(e).__name__}: {e}"
            self.close_connection = True
        finish(s, x)
        s.now = None
        print(f"{x['status']}, {len(x['chunks'])} pieces, {time.monotonic() - start:.1f} s, {s.spent:.4f} USD so far", flush=True)


def finish(s, x):
    """Count the money and write the line."""
    try:
        if cut(x) and not s.broken:
            s.broken = x["broken"] = "an answer without its end"
        s.spent += cost(x)
    except zlib.error as e:
        s.broken = x["broken"] = f"an answer that cannot be read: {e}"
        s.spent += cost({**x, "status": 0, "chunks": []})
    write(s, x)


def write(s, x):
    with open(s.tape, "a") as f:
        f.write(json.dumps(x) + "\n")
    if "broken" in x:
        print(f"BROKEN {x['broken']}", flush=True)


class Relay(Handler):
    def answer(self, body, start):
        self.send(*self.ask(self.server.api, body, dict(self.headers)))


class Replay(Handler):
    def answer(self, body, start):
        s = self.server
        s.asked += 1
        if s.asked > len(s.tape):
            s.bad.append(f"request {s.asked}, but only {len(s.tape)} are recorded")
            return self.send(400, [["content-type", "application/json"]], [b'{"type":"error","error":{"type":"invalid_request_error","message":"end of tape"}}'])
        x = s.tape[s.asked - 1]
        if self.path != x["path"]:
            s.bad.append(f"request {s.asked}: {self.path}, recorded {x['path']}")
        new, old = steps(body), steps(x["body"])
        if new != old:
            at = next((i for i, (a, b) in enumerate(zip(new, old)) if a != b), min(len(new), len(old)))
            s.bad.append(f"request {s.asked}, step {at + 1}: {new[at:at + 1]}, recorded {old[at:at + 1]}")
        if self.connection.cipher()[0] != CIPHER:
            s.bad.append(f"request {s.asked}: cipher {self.connection.cipher()[0]}, not {CIPHER}")

        def wait():
            for t, c in x["chunks"]:
                time.sleep(max(0, start + t - time.monotonic()))
                yield base64.b64decode(c)
        time.sleep(max(0, start + x["begin"] - time.monotonic()))
        self.send(x["status"], x["headers"], wait())


def verdict(asked, tape, bad):
    if asked < len(tape):
        bad = bad + [f"{asked} requests, recorded {len(tape)}"]
    n = len(steps(tape[-1]["body"]))
    return f"STEPS differ: {'; '.join(bad)}" if bad else f"STEPS same: {asked} requests, {n} steps"


def main():
    p = argparse.ArgumentParser()
    p.add_argument("mode", choices=("record", "relay", "replay"))
    p.add_argument("what", help="the tape, or the address of `record`")
    p.add_argument("--listen", default="127.0.0.1:8443")
    p.add_argument("--cert", help="certificate and key, one file (relay, replay)")
    p.add_argument("--cap", type=float, help="USD (record): no request goes out once this much is spent")
    p.add_argument("--api", default=API, help="for tests (record)")
    a = p.parse_args()
    host, port = a.listen.split(":")
    s = http.server.ThreadingHTTPServer((host, int(port)), {"record": Record, "relay": Relay, "replay": Replay}[a.mode])
    s.daemon_threads = True
    signal.signal(signal.SIGTERM, lambda *_: threading.Thread(target=s.shutdown).start())
    if a.mode == "record":
        if a.cap is None or os.path.exists(a.what):
            sys.exit("record: --cap is needed, and the tape must not exist yet")
        s.api, s.key, s.cap, s.spent, s.tape, s.broken = a.api, os.environ["ANTHROPIC_API_KEY"].strip(), a.cap, 0.0, a.what, ""
        s.now = None
    else:
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.minimum_version = ssl.TLSVersion.TLSv1_3
        tls.load_cert_chain(a.cert)
        s.socket = tls.wrap_socket(s.socket, server_side=True)
        s.api = a.what
    if a.mode == "replay":
        with open(a.what) as f:
            s.tape = [json.loads(line) for line in f]
        if not s.tape or any("broken" in x for x in s.tape):
            sys.exit(f"{a.what} is not a complete recording")
        s.asked, s.bad = 0, []
    print("ready", flush=True)
    s.serve_forever()
    if a.mode == "record" and s.now:  # SIGTERM in the middle of an answer
        x = dict(s.now, broken="stopped before the answer was complete", chunks=list(s.now["chunks"]))
        finish(s, x)
        print(f"{s.spent:.4f} USD so far", flush=True)
    if a.mode == "replay":
        print(verdict(s.asked, s.tape, s.bad), flush=True)


if __name__ == "__main__":
    main()
