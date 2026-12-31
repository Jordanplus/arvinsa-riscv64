#!/usr/bin/env python3
"""What Qwen3 should say, computed on the host with transformers and torch, to check what main.c does in floating point.

`original` is the model as published, in float32. `quantized` is the same network with the rounding of convert.py and main.c put in
where they round; it shares only quantize() of convert.py with them. Its numbers cannot be equal to those of main.c, only close.

Usage: reference.py MODEL_DIR --bits 8|4 [--layers N] < {"tokens": [...], "ask": [[token, ...], ...]}
       For the last len(ask) positions, as JSON: the logits of these tokens, and as many of the best tokens with theirs
"""
import argparse
import json
import pathlib
import sys

import torch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import convert  # noqa: E402


def rows(x, scale=False):
    """INT8 with one scale for each row, as main.c does it for the inputs of every product"""
    s = x.abs().amax(-1, keepdim=True).clamp_min(1e-9 * 127) / 127
    q = (x / s).round()
    return (q, s) if scale else q * s


def load(path, layers=None):
    from transformers import AutoModelForCausalLM
    m = AutoModelForCausalLM.from_pretrained(path, dtype=torch.float32, attn_implementation="eager").eval()
    if layers:
        m.model.layers = m.model.layers[:layers]
        m.config.num_hidden_layers = layers
    return m


def attention(other=None):
    """Puts the attention with INT8 products, or another function, into the model code; returns the one that was there"""
    from transformers.models.qwen3 import modeling_qwen3 as q3

    def ours(module, q, k, v, mask, scaling, dropout=0.0, **_):
        q, k = rows(q), rows(q3.repeat_kv(k, module.num_key_value_groups))
        v, s = rows(q3.repeat_kv(v, module.num_key_value_groups), True)
        w = (q @ k.transpose(2, 3) * scaling + (0 if mask is None else mask)).softmax(-1)
        return (rows(w * s.transpose(2, 3)) @ v).transpose(1, 2).contiguous(), w
    before, q3.eager_attention_forward = q3.eager_attention_forward, other or ours
    return before


def change(m, bits):
    """The weights and the functions of model m, rounded"""
    attention()

    def rounded(w, b):
        q, s = convert.quantize(w.detach().numpy(), b)
        return torch.from_numpy(q * s.repeat(w.shape[1] // s.shape[1], 1))
    head = rounded(m.model.embed_tokens.weight, 8)
    m.lm_head.weight = torch.nn.Parameter(head)
    m.model.embed_tokens.weight = torch.nn.Parameter(head.clone())
    for x in m.modules():
        if isinstance(x, torch.nn.Linear):
            if x is not m.lm_head:
                x.weight.data = rounded(x.weight, bits)
            x.forward = lambda y, x=x: torch.nn.functional.linear(rows(y), x.weight)
    return m


@torch.no_grad()
def logits(m, tokens):
    """[position][vocab]"""
    return m(torch.tensor([tokens]), use_cache=False).logits[0]


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("model")
    ap.add_argument("--bits", type=int, choices=(8, 4), required=True)
    ap.add_argument("--layers", type=int)
    a = ap.parse_args()
    x = json.load(sys.stdin)
    m, out = load(a.model, a.layers), {}
    for name in ("original", "quantized"):
        y = logits(m if name == "original" else change(m, a.bits), x["tokens"])[-len(x["ask"]):]
        out[name] = {"logits": [[y[i][t].item() for t in ask] for i, ask in enumerate(x["ask"])], "best": [list(zip(t.indices.tolist(), t.values.tolist())) for t in (y[i].topk(len(ask)) for i, ask in enumerate(x["ask"]))]}
    json.dump(out, sys.stdout)
