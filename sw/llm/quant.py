#!/usr/bin/env python3
"""How far the quantized Qwen3-0.6B is from the original, on the host (D49): the arithmetic of main.c in torch, over the first tokens of
the prompts that the tapes of P1 have. For each setting the loss, and how often the best token is that of the float32 model.

A sample of a few thousand tokens of one kind of text, in simulation: enough to order the settings, not a measure of quality.

Usage: quant.py [--tokens N] [--model DIR] [--tapes DIR] [--out FILE]
"""
import argparse
import json
import pathlib
import sys

import numpy as np
import torch
import torch.nn.functional as F
from tokenizers import Tokenizer

ROOT = pathlib.Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / "sw/llm"))
import convert  # noqa: E402
import reference  # noqa: E402

# weights of the layers: bits, inputs that share a scale (0: all); the same for the head; attention in INT8
SETTINGS = [((8, 0), (8, 0), False), ((8, 0), (8, 0), True), *(((4, g), (8, 0), True) for g in (0, 256, 128, 64, 32)), ((4, 128), (4, 128), True)]


def text(v):
    """The text of a message of the API, without what only the API needs"""
    if isinstance(v, str):
        return v
    if isinstance(v, list):
        return "\n".join(map(text, v))
    if v.get("type") == "text":
        return v["text"]
    if v.get("type") == "tool_use":
        return json.dumps({"name": v["name"], "arguments": v["input"]}, ensure_ascii=False)
    if v.get("type") == "tool_result":
        return text(v.get("content") or "")
    if v.get("type") == "thinking":
        return ""
    return text(v["content"]) if "role" in v else json.dumps(v, ensure_ascii=False)


def last(tape):
    """The body of the last request of a tape, the one with the longest text"""
    body = json.loads(tape.read_text().splitlines()[-1])["body"]
    return json.loads(body) if isinstance(body, str) else body


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tokens", type=int, default=1024)
    ap.add_argument("--model", type=pathlib.Path, default=ROOT / ".tools/qwen3")
    ap.add_argument("--tapes", type=pathlib.Path, default=ROOT / ".tools/workloads/tapes")
    ap.add_argument("--out", type=pathlib.Path, default=ROOT / "build/llm/quant.json")
    a = ap.parse_args()
    tok, texts = Tokenizer.from_file(str(a.model / "tokenizer.json")), []
    for f in sorted(a.tapes.glob("*.tape")):
        ids = tok.encode(text(last(f)["messages"]), add_special_tokens=False).ids
        texts.append(ids[:a.tokens])
        print(f"{f.stem}: {len(ids)} tokens, {max(0, len(ids) - a.tokens)} of them left out")
    if not texts:
        sys.exit(f"no tapes in {a.tapes}")
    device = "mps" if torch.backends.mps.is_available() else "cpu"
    m = reference.load(a.model).to(device)
    m.lm_head.weight = torch.nn.Parameter(m.lm_head.weight.detach().clone())  # the head apart from the embedding, which stays as it is
    linear = [x for x in m.modules() if isinstance(x, torch.nn.Linear)]
    weights = [x.weight.detach().cpu().numpy().copy() for x in linear]

    @torch.no_grad()
    def run():
        return [m(torch.tensor([t], device=device), use_cache=False).logits[0].float() for t in texts]
    best, rows = None, []

    def show(name, out):
        nonlocal best
        best = best or [x.argmax(-1) for x in out]
        count = sum(len(t) - 1 for t in texts)
        loss = sum(F.cross_entropy(x[:-1], torch.tensor(t[1:], device=device), reduction="sum").item() for x, t in zip(out, texts)) / count
        same = sum((x.argmax(-1) == b).sum().item() for x, b in zip(out, best)) / sum(map(len, texts))
        rows.append({"setting": name, "loss": round(loss, 4), "same": round(same, 4)})
        print(f"{name:62s} loss {loss:.3f}   same best token {same:6.1%}", flush=True)
    show("float32", run())

    def rounded(w, bits, group):
        q, s = convert.quantize(w, bits, group)
        return torch.from_numpy(q * np.repeat(s, w.shape[1] // s.shape[1], 1)).to(device)
    original, words = reference.attention(), lambda x: f"INT{x[0]}" + f" per {x[1]}" * (x[1] > 0)
    for x in linear:
        x.forward = lambda y, x=x: F.linear(reference.rows(y), x.weight)
    for layers, head, attention in SETTINGS:
        reference.attention(None if attention else original)
        for x, w in zip(linear, weights):
            x.weight.data = rounded(w, *(head if x is m.lm_head else layers))
        show(f"layers {words(layers)}, head {words(head)}, attention {'INT8' if attention else 'float32'}", run())
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps({"tokens": [len(t) for t in texts], "device": device, "rows": rows}, indent=1))


if __name__ == "__main__":
    main()
