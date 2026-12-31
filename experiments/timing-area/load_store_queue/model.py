"""Reference model from brief.json: a program of loads and stores that run out of order. Only the list in program order is used, no pointers."""


def program(p, cycles, rnd):
    nl, ns, size = p["NumLoad"], p["NumStore"], {"l": p["LqEntries"], "s": p["SqEntries"]}
    ops, first = [], 0            # in program order; ops[first:] have not left
    number = {"l": 0, "s": 0}     # how many there were: the entry is this modulo the size
    gone = {"l": 0, "s": 0}
    late = []                     # (cycle, outputs)
    lines = [rnd.getrandbits(p["AddrWidth"])]
    lines += [lines[0] ^ 1 << rnd.randrange(p["AddrWidth"]) for _ in range(3)]
    seen = {k: 0 for k in ("hit", "wait", "unknown", "violation", "not the youngest", "not the oldest", "full l", "full s", "lap")}
    alone = {"store without an address": set(), "address bit, load": set(), "address bit, store": set()}  # what was the only reason once

    def pointer(kind, n):
        return n % (2 * size[kind])

    def overlap(a, b, side):
        differ = a["addr"] ^ b["addr"]
        if differ.bit_count() == 1 and a["mask"] & b["mask"]:
            alone["address bit, " + side].add(differ.bit_length() - 1)
        return not differ and a["mask"] & b["mask"]

    for t in range(12 * cycles):
        if t % 40 == 0:  # each address bit in turn is the only difference between two lines
            lines[1 + t // 40 % 3] = lines[0] ^ 1 << t // 40 % p["AddrWidth"]
        for _ in range(nl + ns + 1):  # enter
            kind = "l" if rnd.random() < nl / (nl + ns) else "s"
            if number[kind] - gone[kind] == size[kind]:
                seen["full " + kind] += 1
                break
            n = 1 << rnd.randrange(4)
            ops.append({"kind": kind, "n": number[kind], "other": number["s" if kind == "l" else "l"], "ran": None, "addr": rnd.choice(lines),
                        "mask": (1 << n) - 1 << rnd.randrange(8 // n) * n, "data": rnd.getrandbits(64), "slow": rnd.random() < .05 or number[kind] // size[kind] % size[kind] == number[kind] % size[kind]})  # entry k in lap k
            number[kind] += 1
        free = {"l": 0, "s": 0}
        while first < len(ops) and ops[first]["ran"] is not None and ops[first]["ran"] < t - 4 and rnd.random() < .8:  # leave in order
            o = ops[first]
            free[o["kind"]] |= 1 << o["n"] % size[o["kind"]]
            gone[o["kind"]] += 1
            first += 1
        run = {"l": [], "s": []}
        for o in ops[first:]:
            if o["ran"] is None and len(run[o["kind"]]) < (nl if o["kind"] == "l" else ns) and rnd.random() < (.02 if o["slow"] else .3):
                run[o["kind"]].append(o)
        i = {k: [] for k in ("ld_valid_i", "ld_addr_i", "ld_mask_i", "ld_idx_i", "ld_sq_head_i", "ld_sq_tail_i", "st_valid_i", "st_addr_i",
                             "st_mask_i", "st_data_i", "st_idx_i", "st_lq_head_i", "st_lq_tail_i")}
        fwd = {k: [] for k in ("fwd_hit_o", "fwd_wait_o", "fwd_unknown_o", "fwd_data_o")}
        viol = {k: [] for k in ("viol_valid_o", "viol_idx_o")}
        for port in range(nl):
            o = run["l"][port] if port < len(run["l"]) else None
            x = o or rnd.choice(ops)
            older = [s for s in ops[first:ops.index(o)] if s["kind"] == "s"] if o else []
            ran = [s for s in older if s["ran"] is not None and s["ran"] < t]
            hits = [s for s in ran if overlap(s, x, "load")]
            if len(older) - len(ran) == 1:
                alone["store without an address"] |= {s["n"] % size["s"] for s in older if s not in ran}
            all_of_it = bool(hits) and not x["mask"] & ~hits[-1]["mask"]
            for k, v in (("valid", int(bool(o))), ("addr", x["addr"]), ("mask", x["mask"]), ("idx", x["n"] % size["l"]),
                         ("sq_head", pointer("s", gone["s"])), ("sq_tail", pointer("s", max(x["other"], gone["s"])))):
                i[f"ld_{k}_i"].append(v)
            for k, v in (("hit", int(all_of_it)), ("wait", int(bool(hits) and not all_of_it)), ("unknown", int(len(ran) < len(older))),
                         ("data", hits[-1]["data"] if hits else 0)):
                fwd[f"fwd_{k}_o"].append(v)
            seen["hit"] += all_of_it
            seen["wait"] += bool(hits) and not all_of_it
            seen["unknown"] += len(ran) < len(older)
            seen["not the youngest"] += len(hits) > 1
            seen["lap"] += bool(o) and gone["s"] % size["s"] > x["other"] % size["s"]
        for port in range(ns):
            o = run["s"][port] if port < len(run["s"]) else None
            x = o or rnd.choice(ops)
            hits = [y for y in ops[ops.index(o):] if y["kind"] == "l" and y["ran"] is not None and y["ran"] < t and overlap(y, x, "store")] if o else []
            for k, v in (("valid", int(bool(o))), ("addr", x["addr"]), ("mask", x["mask"]), ("data", x["data"]), ("idx", x["n"] % size["s"]),
                         ("lq_head", pointer("l", x["other"])), ("lq_tail", pointer("l", number["l"]))):
                i[f"st_{k}_i"].append(v)
            viol["viol_valid_o"].append(int(bool(hits)))
            viol["viol_idx_o"].append(hits[0]["n"] % size["l"] if hits else 0)
            seen["violation"] += bool(hits)
            seen["not the oldest"] += len(hits) > 1
        for o in run["l"] + run["s"]:
            o["ran"] = t
        if first > 2000:
            del ops[:first]
            first = 0
        i |= {"sq_free_i": [free["s"]], "lq_free_i": [free["l"]]}
        late += [(t + 3, fwd), (t + 2, viol)]
        out = {}
        for when, o in late:
            if when == t:
                out |= o
        late = [x for x in late if x[0] > t]
        yield i, out
    for what, n in seen.items():
        assert n > 20, f"{what}: only {n} times"
    for what, n in alone.items():
        want = size["s"] if what.startswith("store") else p["AddrWidth"]
        assert len(n) == want, f"{what}: {len(n)} of {want}"


VECTORS = {"program": program}
