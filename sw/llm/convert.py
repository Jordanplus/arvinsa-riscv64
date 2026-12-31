#!/usr/bin/env python3
"""Qwen3 from the safetensors of Hugging Face to the file that sw/llm/main.c runs: integer weights and one scale for each output.

INT8: one scale for each output. INT4 (D49): one for each output and 128 inputs; the head, which is the embedding too, stays INT8.
A weight takes a byte in both, in the plain order [output][input]: the program packs it for the array when it loads, and the CPU
reference reads it as it is, so that a mistake in the packing shows.

Usage: convert.py MODEL_DIR OUT --bits 8|4 [--tokens N] [--layers N]
       tokens: the longest text, for the tables of the positions. layers: only the first ones, for tests: rounding makes any small
       difference grow from layer to layer, so that only a short model can be compared closely with another program
"""
import argparse
import json
import pathlib
import struct

import numpy as np

MAGIC, GROUP, PAGE = 0x334E5751, 128, 4096
LAYER = ("input_layernorm", "post_attention_layernorm", "self_attn.q_norm", "self_attn.k_norm")
MATRICES = ("self_attn.q_proj", "self_attn.k_proj", "self_attn.v_proj", "self_attn.o_proj", "mlp.gate_proj", "mlp.up_proj", "mlp.down_proj")


def quantize(w, bits, group=None):
    """(INT8 array [output][input], float32 scales [output][group]). group: inputs that share a scale, 0 for all"""
    most = 2 ** (bits - 1) - 1
    group = (GROUP if bits == 4 else 0) if group is None else group
    x = w.reshape(len(w), -1, group or w.shape[1]).astype(np.float32)
    top = np.maximum(np.abs(x).max(-1, keepdims=True), 1e-9) / most
    best = None
    for r in (1.0,) if bits == 8 else (1.0, .9, .8, .7, .6, .5):  # INT4: a narrower range can have the smaller squared error
        s = top * np.float32(r)
        q = np.clip(np.rint(x / s), -most - 1, most)
        e = ((q * s - x) ** 2).sum(-1, keepdims=True)
        if best is None:
            best = [q, s, e]
        else:
            better = e < best[2]
            best = [np.where(better, a, b) for a, b in zip((q, s, e), best)]
    return best[0].astype(np.int8).reshape(w.shape), best[1][..., 0].astype(np.float32)


def tensors(path):
    """name -> float32 array; numpy has no bfloat16, so the bits are moved by hand"""
    raw = np.memmap(path, np.uint8, "r")
    size = int(raw[:8].view(np.uint64)[0])
    head = json.loads(bytes(raw[8:8 + size]))

    def get(name):
        t = head[name]
        a, b = t["data_offsets"]
        if t["dtype"] != "BF16":
            raise SystemExit(f"{name} is {t['dtype']}, not BF16")
        return (raw[8 + size + a:8 + size + b].view(np.uint16).astype(np.uint32) << 16).view(np.float32).reshape(t["shape"])
    return get


def convert(model, out, bits, tokens=4096, layers=None):
    c = json.loads((model / "config.json").read_text())
    get = tensors(model / "model.safetensors")
    if not c["tie_word_embeddings"] or c["hidden_act"] != "silu" or c["attention_bias"] or c.get("rope_scaling"):
        raise SystemExit("not the kind of model that main.c knows")
    d, layers = c["head_dim"], layers or c["num_hidden_layers"]
    angle = np.arange(tokens)[:, None] / c["rope_theta"] ** (np.arange(0, d, 2) / d)
    with open(out, "wb") as f:
        at = []

        def put(x):
            f.seek(-f.tell() % PAGE, 1)
            at.append(f.tell())
            f.write(x.tobytes())
        f.seek(PAGE * 4)
        for x in (*quantize(get("model.embed_tokens.weight"), 8), get("model.norm.weight"), np.cos(angle).astype(np.float32), np.sin(angle).astype(np.float32)):
            put(x)
        for i in range(layers):
            for n in LAYER:
                put(get(f"model.layers.{i}.{n}.weight"))
            for n in MATRICES:
                for x in quantize(get(f"model.layers.{i}.{n}.weight"), bits):
                    put(x)
        f.write(bytes(-f.tell() % PAGE))
        f.seek(0)
        head = struct.pack("<11If", MAGIC, c["hidden_size"], c["intermediate_size"], layers, c["num_attention_heads"],
                           c["num_key_value_heads"], d, c["vocab_size"], bits, tokens, len(at), c["rms_norm_eps"]) + struct.pack(f"<{len(at)}Q", *at)
        assert len(head) <= PAGE * 4
        f.write(head)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("model", type=pathlib.Path)
    ap.add_argument("out", type=pathlib.Path)
    ap.add_argument("--bits", type=int, choices=(8, 4), required=True)
    ap.add_argument("--tokens", type=int, default=4096)
    ap.add_argument("--layers", type=int)
    a = ap.parse_args()
    a.out.parent.mkdir(parents=True, exist_ok=True)
    convert(a.model, a.out, a.bits, a.tokens, a.layers)
