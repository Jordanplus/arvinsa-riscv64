"""The LLM's side of a trajectory on the device itself (E2-5): the NPU computes every token, the words of the answer come from the tape (D46).

In the guest it takes the place of llm.py, so that agent.sh stays as it is; llm.py is next to it as tape.py and still does all the rest: TLS,
the order of the answers, and the comparison of the steps with the recorded ones. For each request, before the answer goes out:
the text that the agent has really sent becomes tokens, those that the model has seen before stay in its cache, and sw/llm computes the
others and every token of the answer. The recorded waiting times are not used: the computing takes their place. Meanwhile the agent gets a `ping`
now and then, as from the API: one answer can take a quarter of an hour. The answer goes out as a whole at the end, not word by word.

/opt/npu: runtime (sw/llm), model (convert.py), chat.py, tokenizer.json, longest. /root/model.log gets lines of JSON:
what has come, what the model did for it, and what goes out then.
"""
import base64
import hashlib
import json
import pathlib
import struct
import subprocess
import sys
import threading
import zlib

HERE, LOG = pathlib.Path("/opt/npu"), pathlib.Path("/root/model.log")
sys.path[:0] = [str(HERE)]
import chat  # noqa: E402
import tape  # noqa: E402

NPU, BATCH, PING = 1, 32, 10


def note(**what):
    with open(LOG, "a") as f:
        print(json.dumps(what), file=f)


class Model:
    def __init__(self):
        self.tokenizer, self.seen, self.lock = chat.Tokenizer(HERE / "tokenizer.json"), [], threading.Lock()
        self.p = subprocess.Popen([HERE / "runtime"], cwd=HERE, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.p.stdin.write(struct.pack("<5I", NPU, int((HERE / "longest").read_text()), 0, 0, BATCH))
        self.p.stdin.flush()
        self.until("READY")

    def until(self, word):
        """What the runtime says up to this line: {words: number}"""
        said = {}
        for line in self.p.stdout:
            name, _, n = line.decode().rstrip("\n").rpartition(" ")
            said[name] = int(n)
            if name == word:
                return said
        raise RuntimeError(f"the runtime has ended: {said}")

    def ask(self, body, stream):
        prompt, answer = self.tokenizer.encode(chat.turns(json.loads(body))), self.tokenizer.encode(chat.answer(chat.spoken(stream)))
        kept = next((i for i, (a, b) in enumerate(zip(prompt, self.seen)) if a != b), min(len(prompt), len(self.seen)))
        kept = min(kept, len(prompt) - 1)  # the last one again, if there is nothing new: its logits are not kept
        new = [*prompt[kept:], *answer]
        self.p.stdin.write(struct.pack(f"<3I{len(new)}I", kept, len(prompt) - kept, len(answer), *new))
        self.p.stdin.flush()
        said = self.until("ANSWERED")
        self.seen = [*prompt, *answer[:-1]]  # nobody has computed anything from the last one
        note(kept=kept, prompt=len(prompt) - kept, answer=len(answer), **said, body=base64.b64encode(zlib.compress(body)).decode())


class Local(tape.Replay):
    def setup(self):
        super().setup()
        write = self.wfile.write

        def watched(data):
            if b"message_start" in data:
                note(sent=hashlib.sha256(data).hexdigest())
            return write(data)
        self.wfile.write = watched

    def answer(self, body, start):
        note(came=hashlib.sha256(body).hexdigest())
        self.body = body
        super().answer(body, float("-inf"))  # the recorded times are over

    def send(self, status, headers, chunks):
        data = b"".join(chunks)
        if status != 200:
            return super().send(status, headers, [data])
        if dict(headers).get("content-encoding"):
            data = zlib.decompressobj(47).decompress(data)

        def compute():
            try:
                with model.lock:  # an agent that hangs up and asks again has to wait
                    model.ask(self.body, data)
            except Exception as e:  # it must show in the verdict, whatever it is
                self.server.bad.append(f"the model: {type(e).__name__}: {e}")

        def stream():
            t = threading.Thread(target=compute)
            t.start()
            while t.join(PING) or t.is_alive():
                yield b'event: ping\ndata: {"type": "ping"}\n\n'
            yield data
        super().send(status, [[k, v] for k, v in headers if k != "content-encoding"], stream())


if __name__ == "__main__":
    model = Model()
    tape.Replay = Local
    tape.main()
