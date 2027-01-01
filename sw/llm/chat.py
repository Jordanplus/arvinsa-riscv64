"""A request of the agent as the tokens of Qwen3, on the platform: only the standard library of Python.

The agent speaks the Messages API of Anthropic; the model wants one text with marks between the turns (ChatML) and its tools as JSON.
turns() makes that text. It follows the published form of Qwen3 for tools, written down from memory: what the model answers comes from the
tape anyway (D46), so only the amount of text matters. Tokenizer is the byte-level BPE of tokenizer.json; `make platform-agent` compares it with
the library that Hugging Face publishes for it.
"""
import functools
import heapq
import json
import re
import sys
import unicodedata

TOOLS = ("\n\n# Tools\n\nYou may call one or more functions to assist with the user query.\n\nYou are provided with function signatures within <tools></tools> XML tags:\n<tools>",
         '\n</tools>\n\nFor each function call, return a json object with function name and arguments within <tool_call></tool_call> XML tags:\n<tool_call>\n'
         '{"name": <function-name>, "arguments": <args-json-object>}\n</tool_call>')  # its marks are marks, as in the form of Qwen3
BEGIN, END, CALL, CALLED, RESULT, RESULTS, THINK, THOUGHT = "<|im_start|>", "<|im_end|>", "<tool_call>", "</tool_call>", "<tool_response>", "</tool_response>", "<think>", "</think>"


def words(content):
    """The text of a string or of a list of blocks"""
    return content if isinstance(content, str) else "\n".join(b.get("text", "") for b in content or [])


def answer(blocks):
    """What the model has said in one turn: [(is it a mark?, text)]"""
    out = []
    for b in [{"type": "text", "text": blocks}] if isinstance(blocks, str) else blocks:
        if b["type"] == "text":
            out.append((False, b["text"]))
        elif b["type"] == "tool_use":
            out += [(True, CALL), (False, "\n" + json.dumps({"name": b["name"], "arguments": b["input"]}, ensure_ascii=False) + "\n"), (True, CALLED)]
        elif b["type"] == "thinking":  # most are empty: the API does not show them, so the tape has too few tokens there
            out += [(True, THINK), (False, "\n" + b["thinking"] + "\n"), (True, THOUGHT), (False, "\n\n")] if b["thinking"] else []
        else:
            raise ValueError(f"a block of the type {b['type']} in an answer")
    return out + [(True, END)]


def turns(body):
    """The prompt of a request: [(is it a mark?, text)]"""
    tools = [json.dumps({"type": "function", "function": {"name": t["name"], "description": t["description"], "parameters": t["input_schema"]}}, ensure_ascii=False) for t in body.get("tools", [])]
    how = [(x in (CALL, CALLED), x) for x in re.split(f"({CALL}|{CALLED})", TOOLS[1]) if x]
    out = [(True, BEGIN), (False, "system\n" + words(body.get("system")) + (TOOLS[0] + "".join("\n" + t for t in tools)) * bool(tools)), *how * bool(tools), (True, END), (False, "\n")]
    for m in body["messages"]:
        if m["role"] == "assistant":
            out += [(True, BEGIN), (False, "assistant\n"), *answer(m["content"]), (False, "\n")]
            continue
        said = []
        for b in [{"type": "text", "text": m["content"]}] if isinstance(m["content"], str) else m["content"]:
            if b["type"] == "text":
                said.append((False, b["text"]))
            elif b["type"] == "tool_result":
                said += [(True, RESULT), (False, "\n" + words(b.get("content")) + "\n"), (True, RESULTS)]
            else:
                raise ValueError(f"a block of the type {b['type']} from the {m['role']}")
        if said:  # Pi has turns without any content
            out += [(True, BEGIN), (False, m["role"] + "\n"), *said, (True, END), (False, "\n")]
    return out + [(True, BEGIN), (False, "assistant\n")]


def spoken(stream):
    """The blocks of an answer that comes as server-sent events"""
    blocks, parts = [], []
    for line in stream.decode().splitlines():
        e = json.loads(line[6:]) if line.startswith("data: ") else {}
        if e.get("type") == "content_block_start":
            blocks.append(dict(e["content_block"]))
            parts.append([])
        elif e.get("type") == "content_block_delta":
            d = e["delta"]
            kind = {"text_delta": "text", "input_json_delta": "partial_json", "thinking_delta": "thinking", "signature_delta": None}[d["type"]]
            if kind:
                parts[e["index"]].append(d[kind])
    for b, p in zip(blocks, parts):
        key = {"text": "text", "tool_use": "input", "thinking": "thinking"}[b["type"]]
        b[key] = (json.loads("".join(p) or "{}") if key == "input" else b[key] + "".join(p))
    return blocks


class Tokenizer:
    def __init__(self, file):
        with open(file, encoding="utf-8") as f:
            t = json.load(f)
        self.ids, self.marks = t["model"]["vocab"], {a["content"]: a["id"] for a in t["added_tokens"]}
        self.rank = {tuple(m): i for i, m in enumerate(t["model"]["merges"])}
        plain = [*range(33, 127), *range(161, 173), *range(174, 256)]  # the bytes that stand for themselves; the others get 256, 257, ...
        other = iter(range(256, 512))
        self.byte = [chr(b) if b in plain else chr(next(other)) for b in range(256)]
        ranges = {"L": [], "N": []}
        for c in range(sys.maxunicode + 1):
            if (r := ranges.get(unicodedata.category(chr(c))[0])) is not None:
                if r and r[-1][1] == c - 1:
                    r[-1][1] = c
                else:
                    r.append([c, c])
        l, n = ("".join(f"\\U{a:08x}-\\U{b:08x}" for a, b in ranges[k]) for k in "LN")
        s = r"\t-\r \x85\xa0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000"
        self.cut = re.compile(rf"(?i:'s|'t|'re|'ve|'m|'ll|'d)|[^\r\n{l}{n}]?[{l}]+|[{n}]| ?[^{s}{l}{n}]+[\r\n]*|[{s}]*[\r\n]+|[{s}]+(?![^{s}])|[{s}]+")
        self.word = functools.lru_cache(1 << 16)(self.merge)

    def merge(self, word):
        """The tokens of one piece: always join the pair that was learned first, the left one of equals"""
        part = [self.byte[b] for b in word.encode()]
        after, before = [*range(1, len(part)), -1], [*range(-1, len(part) - 1)]
        heap = [(r, i, *p) for i, p in enumerate(zip(part, part[1:])) if (r := self.rank.get(p)) is not None]
        heapq.heapify(heap)
        while heap:
            _, i, a, b = heapq.heappop(heap)
            j = after[i]
            if part[i] != a or j < 0 or part[j] != b:
                continue
            part[i], part[j], after[i] = a + b, None, after[j]
            if after[j] >= 0:
                before[after[j]] = i
            for x, y in ((before[i], i), (i, after[i])):
                if x >= 0 and y >= 0 and (r := self.rank.get((part[x], part[y]))) is not None:
                    heapq.heappush(heap, (r, x, part[x], part[y]))
        return tuple(self.ids[p] for p in part if p is not None)

    def encode(self, pieces):
        """The numbers of [(is it a mark?, text)]. A mark in the text of someone else stays text"""
        out = []
        for mark, text in pieces:
            if mark:
                out.append(self.marks[text])
            else:
                for m in self.cut.finditer(unicodedata.normalize("NFC", text)):
                    out += self.word(m[0])
        return out
