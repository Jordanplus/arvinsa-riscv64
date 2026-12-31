#!/usr/bin/env python3
"""A trajectory without the paid API (D30): a subagent of Claude Code solves the task with the tools of Pi, step by step, in the task's
container on the riscv64 image; then its answers are played to the real Pi and that is recorded.

  solve.py open TASK DIR [--port N]     boots the image and serves steps until `close`. DIR/steps.jsonl gets every step and its result
  solve.py step DIR bash [--timeout S]  < command
  solve.py step DIR read PATH [--offset N] [--limit N]
  solve.py step DIR write PATH          < content
  solve.py step DIR edit PATH           < [{"oldText": "...", "newText": "..."}, ...]
  solve.py step DIR wait                the result of the last step, if that took longer than one call waits
  solve.py close DIR
  solve.py tape TASK DIR TRANSCRIPT TAPE   the turns, their order, waiting times and sizes are those of the subagent's transcript.
                                        Then `vm.py record`, with an API on this computer that gives these answers. Costs nothing;
                                        the USD in TAPE.cost are not real. Fails if a step ends in Pi otherwise than it did for the subagent
"""
import argparse
import datetime
import difflib
import http.server
import json
import os
import pathlib
import queue
import re
import socket
import subprocess
import sys
import threading
import time
import zlib

import llm
import vm

WAIT = 170  # s that one call waits for a result: Claude Code moves a command to the background after 180
PIECE = 16  # characters in one event of the stream (an assumption, docs/workloads.md section 8)
FORM = re.compile(r"python3 workloads/solve\.py step \S+ (wait|read \S+( --(offset|limit) \d+)*|(bash( --timeout [\d.]+)?|write \S+|edit \S+) <<'PI_EOF'\n(?:(?!PI_EOF\n).*\n)*PI_EOF)\s*")
GUEST = r"""set -eu
state=$(systemctl is-system-running --wait) || { echo "the system is $state"; exit 1; }
exec 3<>/dev/tcp/10.0.2.100/80
podman run -i --runtime crun --network agent --uidmap 0:100000:65536 --gidmap 0:100000:65536 --memory "$(cat /opt/agent/$1/memory)" \
  -e PI_OFFLINE=1 -e PI_CODING_AGENT_DIR=/opt/pi/agent -e NODE_EXTRA_CA_CERTS=/opt/pi/llm.pem -e ANTHROPIC_API_KEY=none \
  -e PI_CODING_AGENT=true -e AI_AGENT=pi --add-host llm:10.99.0.1 -v /root/solve.mjs:/opt/solve.mjs:ro "localhost/agent-$1" /opt/pi/bin/node /opt/solve.mjs <&3 >&3
"""


def lines(sock):
    return sock.makefile("r", encoding="utf-8")


def send(sock, x):
    sock.sendall(json.dumps(x).encode() + b"\n")


def opened(task, d, port):
    image = vm.same_image(task)
    d.mkdir(parents=True)
    (d / "solve.sh").write_text(GUEST)
    guests, clients = (socket.create_server(("127.0.0.1", p)) for p in (port, 0))
    drive = vm.pack(d / "in.tar", [(d / "solve.sh", "root/solve.sh"), (vm.HERE / "solve.mjs", "root/solve.mjs")])
    ended = threading.Event()

    def machine():
        try:
            text = vm.run("server", ["-drive", f"file={vm.IMAGE},if=virtio,snapshot=on", "-netdev", f"{vm.NOWHERE},guestfwd=tcp:10.0.2.100:80-cmd:/usr/bin/nc 127.0.0.1 {port}",
                                     *vm.CARD, *drive, "-rtc", f"base={image['clock']}"], f"tar xf /dev/vdb -C /; bash /root/solve.sh {task}", 12 * 3600, d / "console")
        except vm.boot.Broken as e:
            text = f"{e.args[1]}\nBROKEN {e.args[0]}\n"
        (d / "log").write_text(text)
        ended.set()
        os._exit(1 if "BROKEN" in text else 0)  # nobody can be served without it
    threading.Thread(target=machine).start()
    guest = guests.accept()[0]
    came = lines(guest)
    print("ready", json.loads(next(came))["ready"], flush=True)
    (d / "port").write_text(str(clients.getsockname()[1]))  # last: from now on there can be steps
    results, busy, last, n = queue.Queue(), None, None, 0

    def listen():
        for line in came:
            results.put(json.loads(line))
    threading.Thread(target=listen, daemon=True).start()
    while True:
        client = clients.accept()[0]
        try:
            ask = json.loads(next(lines(client)))
            if ask["name"] == "close":
                guest.shutdown(socket.SHUT_WR)
                return
            if ask["name"] != "wait":
                if busy:
                    send(client, {"refused": f"step {busy['n']} is still running: `wait` for it"})
                    continue
                n += 1
                busy = {"n": n, **ask}
                send(guest, busy)
            until = time.monotonic() + WAIT
            while busy and time.monotonic() < until:
                try:
                    r = results.get(timeout=1)
                except queue.Empty:
                    continue
                last, busy = {**busy, **r}, None
                with open(d / "steps.jsonl", "a") as f:
                    f.write(json.dumps(last) + "\n")
            send(client, {"n": busy["n"], "running": True} if busy else last or {"refused": "there was no step yet"})
        except (OSError, StopIteration):
            pass  # the client was stopped: the result is kept for `wait`
        finally:
            client.close()


def step(d, a):
    ask = {"name": a.tool}
    if a.tool == "bash":
        ask["input"] = {"command": sys.stdin.read().removesuffix("\n"), **({"timeout": a.timeout} if a.timeout else {})}
    elif a.tool == "read":
        ask["input"] = {"path": a.path, **{k: v for k in ("offset", "limit") if (v := getattr(a, k))}}
    elif a.tool == "write":
        ask["input"] = {"path": a.path, "content": sys.stdin.read()}
    elif a.tool == "edit":
        ask["input"] = {"path": a.path, "edits": json.load(sys.stdin)}
    with socket.create_connection(("127.0.0.1", int((d / "port").read_text()))) as s:
        send(s, ask)
        if a.tool == "close":
            return
        r = json.loads(next(lines(s)))
    if "refused" in r:
        sys.exit(f"NOT A STEP: {r['refused']}")
    if "running" in r:
        print(f"[step {r['n']} is still running; ask again with `wait`]")
        return
    print(f"[step {r['n']}{', error' if r['error'] else ''}]")
    print("\n".join(c.get("text", f"({c['type']})") for c in r["content"]))


def seconds(stamp):
    return datetime.datetime.fromisoformat(stamp).timestamp()


def turns(transcript, steps):
    """The answers of the model: [[seconds, block], ...], with the seconds from the request to the end of the block. Only blocks that Pi
    would have had: text, thinking (its signature: the transcript has no text), and the steps. Says what is left out and what to look at."""
    found, asked, left, look, result = [], None, [], [], {}
    entries = [json.loads(line) for line in open(transcript)]
    entries = [e for e in entries if e["type"] in ("user", "assistant") and isinstance(e["message"]["content"], (list, str))]
    entries = [e for e in entries if e["message"].get("model") != "<synthetic>"]  # Claude Code's own remarks, such as an error of the API
    for e in entries:
        for b in e["message"]["content"] if isinstance(e["message"]["content"], list) else []:
            if b["type"] == "tool_result":
                text = b["content"] if isinstance(b["content"], str) else "\n".join(c.get("text", "") for c in b["content"] or [])
                m = re.search(r"^\[step (\d+)", text, re.M)  # a long result comes with a remark before it
                result[b["tool_use_id"]] = int(m[1]) if m else None
    seen, now = set(), None
    for e in entries:
        m = e["message"]
        if e["type"] == "user":
            asked = seconds(e["timestamp"])
            continue
        if m["id"] != now:
            now = m["id"]
            found.append({"model": m["model"], "asked": asked, "blocks": [], "usage": m["usage"]})
        t = found[-1]
        at = seconds(e["timestamp"]) - t["asked"]
        for b in m["content"]:
            if b["type"] == "text":
                t["blocks"].append([at, {"type": "text", "text": b["text"]}])
            elif b["type"] == "thinking":
                t["blocks"].append([at, {"type": "thinking", "thinking": b["thinking"], "signature": b["signature"]}])
            elif b["type"] == "tool_use" and "solve.py step" in (command := b["input"].get("command", "")) and (n := result.get(b["id"])) and n not in seen:
                seen.add(n)
                if not FORM.fullmatch(command):
                    look.append(f"step {n} was asked for in another form: {command[:300]!r}")
                if command.split()[4] == "wait":
                    look.append(f"step {n} is in the answer that waited for it, not in the one that began it")
                if "pi-bash-" in json.dumps(steps[n]["input"]):
                    look.append(f"step {n} reads a file of Pi with a random name")
                t["blocks"].append([at, {"type": "tool_use", "id": f"toolu_{n}", "name": steps[n]["name"], "input": steps[n]["input"]}])
            elif b["type"] == "tool_use" and b["name"] == "SubagentHandback":
                t["blocks"].append([at, {"type": "text", "text": "\n".join(v for v in b["input"].values() if isinstance(v, str))}])
            else:
                left.append(f"{b['type']} {json.dumps(b.get('input', ''))[:150]}")
    if missing := set(steps) - seen:
        sys.exit(f"steps that are not in the transcript: {sorted(missing)}")
    does = [any(b["type"] == "tool_use" for _, b in t["blocks"]) for t in found]
    end = max(i for i, x in enumerate(does) if x) + 1
    said = [b for t in found[end:] for b in t["blocks"] if b[1]["type"] == "text" and b[1]["text"].strip()]
    if not said:
        sys.exit("the transcript has no last answer")
    kept = [t for t, x in zip(found[:end], does) if x]
    for t in kept:
        if len(together := [b["id"][6:] for _, b in t["blocks"] if b["type"] == "tool_use"]) > 1:
            look.append(f"steps {together} are of one answer: one after the other for the subagent, at the same time in Pi")
    look.append(f"longest waiting times: {sorted((round(t['blocks'][-1][0]) for t in kept), reverse=True)[:5]} s")
    if len(said) > 1:
        look.append(f"{len(said) - 1} texts before the last answer are left out")
    print(f"{len(steps)} steps in {len(kept)} answers, and a last one; model {sorted({t['model'] for t in found})}; "
          f"left out: {end - len(kept)} answers without a step, {len(left)} other calls: {left}", *look, sep="\n  ")
    return kept + [{**found[end], "blocks": said[-1:]}]


def events(turn, tokens):
    """The stream of one answer: [seconds, event]."""
    def message(**k):
        return {"id": "msg", "type": "message", "role": "assistant", "model": llm.MODEL, "content": [], "stop_reason": None, "stop_sequence": None, **k}
    usage = {"input_tokens": tokens, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0}
    out, before = [[0, {"type": "message_start", "message": message(usage={**usage, "output_tokens": 1})}]], 0
    for i, (at, b) in enumerate(turn["blocks"]):
        empty = {"text": {"type": "text", "text": ""}, "thinking": {"type": "thinking", "thinking": "", "signature": ""}, "tool_use": {**b, "input": {}}}[b["type"]]
        kind, key, text = {"text": ("text_delta", "text", b.get("text")), "thinking": ("thinking_delta", "thinking", b.get("thinking")),
                           "tool_use": ("input_json_delta", "partial_json", json.dumps(b.get("input"), ensure_ascii=False))}[b["type"]]
        parts = [{"type": kind, key: text[k:k + PIECE]} for k in range(0, len(text), PIECE)]
        if b["type"] == "thinking":
            parts.append({"type": "signature_delta", "signature": b["signature"]})
        block = [{"type": "content_block_start", "index": i, "content_block": empty}, *({"type": "content_block_delta", "index": i, "delta": p} for p in parts),
                 {"type": "content_block_stop", "index": i}]
        out += [[before + (at - before) * (k + 1) / len(block), x] for k, x in enumerate(block)]
        before = at
    stop = "tool_use" if any(b["type"] == "tool_use" for _, b in turn["blocks"]) else "end_turn"
    return out + [[before, {"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None}, "usage": {**usage, "output_tokens": turn["usage"]["output_tokens"]}}],
                  [before, {"type": "message_stop"}]]


class Answers(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def do_POST(self):
        start, body = time.monotonic(), self.rfile.read(int(self.headers["content-length"]))
        k = sum(m["role"] == "assistant" for m in json.loads(body)["messages"])
        self.send_response(200)
        for h in (("content-type", "text/event-stream"), ("content-encoding", "gzip"), ("transfer-encoding", "chunked")):
            self.send_header(*h)
        self.end_headers()
        z = zlib.compressobj(wbits=31)
        for at, x in events(self.server.turns[k], len(body) // 4):
            time.sleep(max(0, start + at - time.monotonic()))
            self.piece(z.compress(f"event: {x['type']}\ndata: {json.dumps(x, ensure_ascii=False)}\n\n".encode()) + z.flush(zlib.Z_SYNC_FLUSH))
        self.piece(z.flush())
        self.wfile.write(b"0\r\n\r\n")

    def piece(self, c):
        self.wfile.write(b"%x\r\n%s\r\n" % (len(c), c))
        self.wfile.flush()


def ends(steps):
    """The steps as `llm.steps` sees them in a request of Pi, without the names Pi gives them."""
    calls = [{"type": "tool_use", "id": str(s["n"]), "name": s["name"], "input": s["input"]} for s in steps]
    results = [{"type": "tool_result", "tool_use_id": str(s["n"]), "is_error": s["error"], "content": s["content"]} for s in steps]
    return bare(llm.steps(json.dumps({"messages": [{"content": calls}, {"content": results}]})))


def bare(found):
    return [x[2:] for x in found if x[0] == "call"], [x[2:] for x in found if x[0] == "end"]


def texts(body):
    return ["\n".join(c.get("text", "") for c in b["content"]) if isinstance(b["content"], list) else b["content"]
            for m in json.loads(body)["messages"] if isinstance(m["content"], list) for b in m["content"] if b["type"] == "tool_result"]


def differences(steps, body):
    (calls, how), (calls2, how2) = ends(steps), bare(llm.steps(body))
    if calls != calls2:
        return [f"Pi made other calls: {len(calls2)}, not {len(calls)}"]
    return [f"step {s['n']} ended {b}, for the subagent {a}" for s, a, b in zip(steps, how, how2, strict=True) if a != b]


def tape(task, d, transcript, out):
    steps = [json.loads(line) for line in open(d / "steps.jsonl")]
    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Answers)
    s.turns = turns(transcript, {x["n"]: x for x in steps})
    threading.Thread(target=s.serve_forever, daemon=True).start()
    r = subprocess.run([sys.executable, vm.HERE / "vm.py", "record", task, out, "--cap", "1000", "--api", f"http://127.0.0.1:{s.server_port}"],
                       env={**os.environ, "ANTHROPIC_API_KEY": "none"})
    if r.returncode:
        sys.exit(r.returncode)
    with open(out) as f:
        body = json.loads(f.readlines()[-1])["body"]
    bad = differences(steps, body)
    print("\n".join(bad) or f"SAME: all {len(steps)} steps have the same exit code or error as for the subagent")
    for s, b in zip(steps, texts(body)):  # no reason to fail: times and process numbers differ. For a person to read
        a = "\n".join(c.get("text", "") for c in s["content"])
        if a != b:
            print(f"--- step {s['n']} said something else", *list(difflib.unified_diff(a.splitlines(), b.splitlines(), "subagent", "Pi", lineterm="", n=0))[2:14], sep="\n")
    sys.exit(bool(bad))


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="mode", required=True)
    o = sub.add_parser("open")
    o.add_argument("task")
    o.add_argument("dir", type=pathlib.Path)
    o.add_argument("--port", type=int, default=8478)
    st = sub.add_parser("step")
    st.add_argument("dir", type=pathlib.Path)
    tools = st.add_subparsers(dest="tool", required=True)
    tools.add_parser("bash").add_argument("--timeout", type=float)
    tools.add_parser("wait")
    for t in ("read", "write", "edit"):
        q = tools.add_parser(t)
        q.add_argument("path")
        if t == "read":
            q.add_argument("--offset", type=int)
            q.add_argument("--limit", type=int)
    sub.add_parser("close").add_argument("dir", type=pathlib.Path)
    t = sub.add_parser("tape")
    t.add_argument("task")
    for x in ("dir", "transcript", "tape"):
        t.add_argument(x, type=pathlib.Path)
    a = p.parse_args()
    if a.mode == "open":
        opened(a.task, a.dir, a.port)
    elif a.mode == "tape":
        tape(a.task, a.dir, a.transcript, a.tape)
    else:
        if a.mode == "close":
            a.tool = "close"
        step(a.dir, a)


if __name__ == "__main__":
    main()
