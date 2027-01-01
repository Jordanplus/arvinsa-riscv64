#!/usr/bin/env python3
"""platform-agent: an agent and its LLM on the same device (E2-5). Ubuntu on the qbox platform, 8 harts and one NPU array of 64 x 64. The agent (Pi) works
on a task of P1 in its container; its LLM is sw/llm on the array instead of a computer far away. The words of the answers come from the tape (D46).

short     two requests and one round of tools, made from a tape; only the first layer of the model. For the negative tests
<task>    all of the trajectory, also with only the first layer. An hour or more each
whole-*   the same with all 28 layers. Takes hours, so only with --only

What has to be right:
  - the steps: the order of the tool calls, their arguments, and how each ended, are those of the tape (workloads/llm.py), and Pi ends well;
  - the text: every request that Pi has sent becomes the same tokens here, by the library of Hugging Face, as sw/llm/chat.py has made in the
    guest and the runtime has got; the answers are those of the tape, and the model starts where the text before ended. What text a request
    becomes is up to chat.py on both sides;
  - the work: for each request the array has sent back the bytes that follow from the numbers of tokens and the shapes of the matrices, so it
    has computed every token of the prompt that is new, and every token of the answer;
  - the numbers: what the layers have made of every token (STATES), the logits for every token of the answer (HASH), and the token that the
    model itself would have taken (CHOSEN) are those of the same program on this Mac, bit by bit (hashes for each request).
    There the products are straight from the definition, and it reads the whole text again for each request: nothing stays in a cache;
  - the answer: what goes out is the answer of the tape, byte for byte, and only when its last token is computed.
What the program itself or convert.py does wrong, it does wrong on both sides: that is for platform-llm. Whether the model would have given these answers is not asked: it would not (D46).
Not a measure of time.

Usage: check_agent.py [--only ITEM...] [--guest FILE] [--llm DIR] [--tape FILE] [--json FILE] [--keep DIR]
"""
import argparse
import base64
import hashlib
import json
import pathlib
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib
from concurrent.futures import ThreadPoolExecutor

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / d) for d in ("flow", "spec", "vp/boot", "platform", "sw/npu", "workloads", "sw/llm")]
import boot  # noqa: E402
import chat  # noqa: E402
import check_model  # noqa: E402
import check_npu  # noqa: E402
import kmod as module  # noqa: E402
import llm  # noqa: E402
import status  # noqa: E402
import vm  # noqa: E402

TASKS = "bn-fit-modify", "cancel-async-tasks", "git-multibranch", "fix-ocaml-gc"
ITEMS = ["short", *TASKS, *(f"whole-{t}" for t in TASKS)]
TAPES = ROOT / ".tools/workloads/tapes"
DIM, BATCH, CPU, MORE = 64, 32, 2, 1024  # MORE: tokens that the text may be longer than on the tape, because the tools print something else
HASHES = "STATES", "HASH", "CHOSEN"
READY = "\nMODEL LOG\n"
GCC = "gcc-16"  # of this Mac. Not Clang: see sw/llm/host/host.c
HOST = "-mcpu=native -O3 -Wall -Wextra -Werror -ffreestanding -fno-math-errno -fno-tree-loop-distribute-patterns".split()  # like check_model.CFLAGS


def recorded(tape):
    """(requests, their answers in plain) of a tape"""
    x = [json.loads(line) for line in tape.read_text().splitlines()]
    return [json.loads(e["body"]) for e in x], [llm.answer(e) for e in x]


def short(out):
    """Two requests: the first of a task, and the second with the beginning of an answer without tools"""
    x = [json.loads(line) for line in (TAPES / "cancel-async-tasks.tape").read_text().splitlines()]
    events, said = re.split(r"(?<=\n\n)", llm.answer(x[-1]).decode()), 0
    keep = []
    for e in events:
        said += "text_delta" in e
        keep += [e] * ("text_delta" not in e or said <= 2)
    x[1] |= {"headers": [["content-type", "text/event-stream; charset=utf-8"]], "chunks": [[0, base64.b64encode("".join(keep).encode()).decode()]]}
    out.write_text("".join(json.dumps(e) + "\n" for e in x[:2]))
    return out


def fnv(tokens):
    """As the runtime prints it: 64 bits with a sign"""
    h = 0xcbf29ce484222325
    for t in tokens:
        h = (h ^ t) * 0x100000001b3 % 2**64
    return h - 2**64 * (h >> 63)


def reference():
    """[(is it a mark?, text)] -> tokens, by the library"""
    from tokenizers import Tokenizer
    t = Tokenizer.from_file(str(check_model.MODEL / "tokenizer.json"))
    return lambda pieces: [n for mark, text in pieces for n in ([t.token_to_id(text)] if mark else t.encode(text, add_special_tokens=False).ids)]


def sent_back(kept, prompt, answer, layers):
    """Bytes from the array for one request: INT32, whole columns of the array"""
    c = json.loads((check_model.MODEL / "config.json").read_text())
    n, inter, heads, kv, d = (c[k] for k in ("hidden_size", "intermediate_size", "num_attention_heads", "num_key_value_heads", "head_dim"))
    up = lambda x: -(-x // DIM) * DIM  # noqa: E731
    one = sum(map(up, (heads * d, kv * d, kv * d, n, inter, inter, n)))
    passes = [(kept + i, min(BATCH, prompt - i)) for i in range(0, prompt, BATCH)] + [(kept + prompt + i, 1) for i in range(answer - 1)]
    return 4 * ((layers or c["num_hidden_layers"]) * sum(rows * (one + heads * (up(at + rows) + up(d))) for at, rows in passes) + answer * up(c["vocab_size"]))


def host(d):
    """The runtime for this computer, from the repository: what is broken for a negative test stays out of it"""
    src = ROOT / "sw/llm"
    # The harts have no vectors, and with them GCC joins other products and sums in the float32 of main.c. The integers are the same either way
    for args in (["-c", "-fno-tree-vectorize", "-fno-tree-slp-vectorize", src / "main.c", "-o", d / "host.o"], [d / "host.o", src / "matmul_cpu.c", src / "host/host.c", "-o", d / "host"]):
        r = subprocess.run([GCC, *HOST, *args], capture_output=True, text=True)
        if r.returncode:
            raise check_npu.Broken(f"build for this computer: {r.stderr[-1500:]}")
    return d / "host"


def hashes(program, model, asked):
    """[{name: hash}] by this computer. asked: [(prompt, answer)]; every prompt from its first token on"""
    with tempfile.TemporaryDirectory(dir=ROOT / "build") as d:
        (pathlib.Path(d) / "model").symlink_to(model)
        text = struct.pack("<5I", CPU, max(len(p) + len(a) for p, a in asked), 0, 0, BATCH) + b"".join(struct.pack(f"<3I{len(p) + len(a)}I", 0, len(p), len(a), *p, *a) for p, a in asked)
        r = subprocess.run([program], input=text, capture_output=True, cwd=d)
    said = [[int(x) for x in re.findall(rb"^%s (.*)$" % k.encode(), r.stdout, re.M)] for k in HASHES]
    return [dict(zip(HASHES, x)) for x in zip(*said)]


def judge(text, tape, tokens, layers, program, model):
    """(problems, what the model did for each request)"""
    said = {k: re.findall(rf"^{k} (.*)$", text, re.M) for k in ("STEPS", "HARNESS", "BROKEN")}
    bad = [f"{k}: {v}, not {w}" for k, v, w in (("STEPS", said["STEPS"], "same"), ("HARNESS", said["HARNESS"], "0"))
           if len(v) != 1 or not v[0].startswith(w + ": " if k == "STEPS" else w)] + [f"BROKEN {x}" for x in said["BROKEN"]]
    _, answers = recorded(tape)
    log = [json.loads(x) for x in text.partition(READY)[2].splitlines() if x.startswith("{")]
    rows, came, sent, order = [x for x in log if "kept" in x], [x["came"] for x in log if "came" in x], [x["sent"] for x in log if "sent" in x], [next(iter(x)) for x in log]
    bad += [f"the model was asked {len(rows)} times, not {len(answers)}"] * (len(rows) != len(answers))
    bad += [f"the order is {' '.join(order)}"] * (order != ["came", "kept", "sent"] * len(answers))
    went = [hashlib.sha256(b"%x\r\n%s\r\n" % (len(x), x)).hexdigest() for x in answers]  # as one chunk of HTTP
    bad += [f"request {i}: another answer than on the tape has gone out" for i, (a, b) in enumerate(zip(sent, went), 1) if a != b]
    before, asked = [], []
    for i, (row, stream) in enumerate(zip(rows, answers), 1):
        body = zlib.decompress(base64.b64decode(row.pop("body")))
        bad += [f"request {i}: the model got another request than has come"] * (came[i - 1:i] != [hashlib.sha256(body).hexdigest()])
        prompt = tokens(chat.turns(json.loads(body)))
        answer = tokens(chat.answer(chat.spoken(stream)))
        want = {"kept": len(before), "prompt": len(prompt) - len(before), "answer": len(answer), "ANSWERED": len(answer),
                "TEXT": fnv([*prompt, *answer]),
                "bytes from the array": sent_back(len(before), len(prompt) - len(before), len(answer), layers)}
        bad += [f"request {i}: the text before is not the beginning of this one"] * (prompt[:len(before)] != before)
        bad += [f"request {i}, {k}: {row.get(k)}, not {v}" for k, v in want.items() if row.get(k) != v]
        before = [*prompt, *answer[:-1]]
        asked.append((prompt, answer))
    want = hashes(program, model, asked) if asked else []
    bad += [f"the reference has answered {len(want)} times, not {len(asked)}"] * (len(want) != len(asked))
    bad += [f"request {i}, {k}: {row.get(k)}, not {w}" for i, (row, x) in enumerate(zip(rows, want), 1) for k, w in x.items() if row.get(k) != w]
    return bad, rows


def play(task, tape, layers, guest, text, runtime, ko, model, tokens, d, console):
    """The console of a whole replay"""
    bodies, answers = recorded(tape)
    longest = len(tokens(chat.turns(bodies[-1]))) + len(tokens(chat.answer(chat.spoken(answers[-1])))) + MORE
    (d / "longest").write_text(str(longest))
    clock = json.loads((ROOT / "workloads/image.json").read_text())["clock"]
    vm.pack(d / "disk.tar", [(tape, "root/tape"), (guest, "opt/agent/llm.py"), (ROOT / "workloads/llm.py", "opt/agent/tape.py"),
                             (text, "opt/npu/chat.py"), (check_model.MODEL / "tokenizer.json", "opt/npu/tokenizer.json"), (runtime, "opt/npu/runtime"),
                             (ko, "opt/npu/npu.ko"), (model, "opt/npu/model"), (d / "longest", "opt/npu/longest")])
    c = json.loads((check_model.MODEL / "config.json").read_text())
    layers = layers or c["num_hidden_layers"]
    said = sum(len(tokens(chat.answer(chat.spoken(x)))) for x in answers)
    limit = 1200 + (5 * said + longest if layers == 1 else 30 * said + 10 * longest)  # seconds. Only against a run that hangs: with one layer three times what it takes, or more
    cma = (model.stat().st_size + layers * 2 * c["num_key_value_heads"] * c["head_dim"] * (longest + 128) >> 20) + 200
    # The disk comes from the slot, not from its name: Linux gives the names in the order in which it finds them. The platform has no clock.
    # Without timers: at the jump of the clock some are due, fwupd-refresh fails without a network, and agent.sh wants a system without failures
    line = (f"systemctl stop '*.timer'; date -us {clock} > /dev/null; tar xf /dev/disk/by-path/platform-10003000.virtio_mmio -C / --warning=no-timestamp && insmod /opt/npu/npu.ko && bash /opt/agent/agent.sh replay {task} /root/tape; "
            f"echo; tail -c 2000 /root/errors; journalctl -q -o cat -u llm | grep -v '^STEPS' | tail -20; echo '{READY.strip()}'; cat /root/model.log")
    cmd = [sys.executable, ROOT / "platform/linux.py", "--level", "server", "--ram", str(8192 + cma), "--npu", str(DIM), "--disk", vm.IMAGE, "--disk", d / "disk.tar",
           "--initrd", boot.IMAGE / "initrd", "--append", vm.APPEND + f" systemd.mask=fwupd-refresh.timer cma={cma}M"]
    console.unlink(missing_ok=True)
    return boot.talk(cmd, vm.typed(line), limit, console)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only", nargs="*", choices=ITEMS)
    ap.add_argument("--guest", type=pathlib.Path, default=ROOT / "workloads/npu_llm.py")
    ap.add_argument("--llm", type=pathlib.Path, default=check_model.LLM)
    ap.add_argument("--tape", type=pathlib.Path, help="instead of that of the task, for the negative tests")
    ap.add_argument("--json", type=pathlib.Path, help="what the model did for each request")
    ap.add_argument("--keep", type=pathlib.Path, default=ROOT / "build/agent", help="for the consoles; they have the texts of the tasks, which stay out of git")
    a = ap.parse_args()
    only = a.only or ["short", *TASKS]
    need = [vm.IMAGE, *(TAPES / f"{t}.tape" for t in {"cancel-async-tasks" if n == "short" else n.removeprefix("whole-") for n in only}), ROOT / ".tools/qbox/COMMIT", ROOT / ".tools/image/RELEASE", ROOT / ".tools/qwen3/REVISION",
            *(ROOT / f"build/platform/{m}.dylib" for m in ("rv_hart", "rv_npu")), *(ROOT / f for f in module.NEEDS)]
    absent = [str(f.relative_to(ROOT)) for f in need if not f.exists()]
    absent += [GCC] * (not shutil.which(GCC))
    absent += [f"{x} for this Python" for x in ("numpy", "tokenizers") if subprocess.run([sys.executable, "-c", f"import {x}"], capture_output=True).returncode]
    if absent:
        return status.write("platform-agent", [status.item("tools", "NOT_RUN", reason=f"missing: {', '.join(absent)}")])
    a.keep.mkdir(parents=True, exist_ok=True)
    for n in only:
        vm.same_image("cancel-async-tasks" if n == "short" else n.removeprefix("whole-"))
    tokens, numbers = reference(), {}
    with tempfile.TemporaryDirectory(dir=ROOT / "build") as d:
        work = pathlib.Path(d)
        try:
            computer, runtime, ko, models = host(work), check_model.program(work / "runtime", a.llm.resolve(), module.SRC), module.module(out=work / "module"), {}
            for layers in {None if n.startswith("whole-") else 1 for n in only}:
                models[layers] = work / f"{layers}.bin"
                r = subprocess.run([sys.executable, a.llm / "convert.py", check_model.MODEL, models[layers], "--bits", "8", "--tokens", "40960", *["--layers", str(layers)] * bool(layers)], capture_output=True, text=True)
                if r.returncode:
                    raise check_npu.Broken(f"convert.py: {r.stderr[-800:]}")
        except (check_npu.Broken, module.Broken) as e:
            return status.write("platform-agent", [status.item("build", "FAIL", reason=str(e))])

        def one(name):
            (work / name).mkdir()
            task, layers = "cancel-async-tasks" if name == "short" else name.removeprefix("whole-"), None if name.startswith("whole-") else 1
            tape = a.tape or (short(work / name / "tape") if name == "short" else TAPES / f"{task}.tape")
            try:
                log = vm.plain(play(task, tape, layers, a.guest, a.llm / "chat.py", runtime, ko, models[layers], tokens, work / name, a.keep / f"{name}.console"))
                (a.keep / f"{name}.log").write_text(log)
                bad, numbers[name] = judge(log, tape, tokens, layers, computer, models[layers])
            except boot.Broken as e:
                bad = [e.args[0]]
                (a.keep / f"{name}.log").write_text(vm.plain(e.args[1]))
            except (ValueError, KeyError, zlib.error) as e:  # a log that cannot be read; the other items still count
                bad = [f"the log cannot be read: {e!r}"]
            return status.item(name, "FAIL" if bad else "PASS", reason="; ".join(bad[:6]) + f" ({len(bad)} in all)" * (len(bad) > 6) or None, evidence="\n".join(map(json.dumps, numbers.get(name, []))) + "\n")
        with ThreadPoolExecutor(2) as pool:
            result = list(pool.map(one, only))
    if a.json:
        a.json.write_text(json.dumps(numbers, indent=1) + "\n")
    return status.write("platform-agent", result)


if __name__ == "__main__":
    sys.exit(main())
