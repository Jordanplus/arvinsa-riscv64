"""Reference model from brief.json: a list of instructions in the order of age."""


class Model:
    def __init__(self, p):
        self.p, self.queue, self.entered, self.ext = p, [], [], []
        self.ready, self.out = [0] * p["Width"], [None] * p["Width"]  # the output registers
        self.seen = {"full": 0, "back to back": 0, "waits for an older one": 0}

    def step(self, i):
        w, bank = self.p["Width"], self.p["Entries"] // self.p["Width"]
        out = {"in_ready_o": self.ready, "out_valid_o": [int(o is not None) for o in self.out],
               "out_dst_o": [o["dst"] if o else 0 for o in self.out], "out_idx_o": [o["idx"] if o else 0 for o in self.out]}
        awake = {o["dst"] for o in self.out if o} | set(self.ext)
        for q in self.queue + self.entered:
            before = all(q["ready"])
            q["ready"] = [r or s in awake for r, s in zip(q["ready"], q["src"])]
            q["just"] = all(q["ready"]) and not before
        issue = []
        for port in range(w):
            can = [q for q in self.queue if q["port"] == port and all(q["ready"])]
            issue.append(can[0] if can else None)
            self.seen["waits for an older one"] += len(can) > 1
            self.seen["back to back"] += bool(can) and can[0]["just"]
        used = {q["idx"] for q in self.queue}
        for q in self.entered:  # the first free entry of the lane's bank
            q["idx"] = next(e for e in range(q["lane"], self.p["Entries"], w) if e not in used)
        now_used = used | {q["idx"] for q in self.entered}
        ready = [int(sum(e % w == lane for e in now_used) <= bank - 2) for lane in range(w)]
        self.seen["full"] += ready.count(0)
        self.queue = [q for q in self.queue if not any(q is x for x in issue)] + self.entered
        self.entered = [{"lane": lane, "src": i["in_src_i"][2 * lane:2 * lane + 2], "ready": [bool(r) for r in i["in_src_ready_i"][2 * lane:2 * lane + 2]],
                         "dst": i["in_dst_i"][lane], "port": i["in_port_i"][lane].bit_length() - 1}
                        for lane in range(w) if i["in_valid_i"][lane] and self.ready[lane]]
        self.ext = [t for v, t in zip(i["ext_valid_i"], i["ext_tag_i"]) if v]
        self.ready, self.out = ready, issue
        return out


def drive(p, cycles, rnd, tags, ready, ext):
    """tags: how many registers are in use; ready: how often a source is there already; ext: how often a wakeup comes from outside"""
    m, w = Model(p), p["Width"]
    regs = rnd.sample(range(1 << p["TagWidth"]), tags)
    for t in range(cycles):
        busy = t // 200 % 4  # the rate changes, so that the queue fills up and runs empty
        i = {"in_valid_i": [int(rnd.random() < (.3, .9, 1, .5)[busy]) for _ in range(w)], "in_src_i": [rnd.choice(regs) for _ in range(2 * w)],
             "in_src_ready_i": [int(rnd.random() < (ready / 4 if busy == 2 else ready)) for _ in range(2 * w)], "in_dst_i": [rnd.choice(regs) for _ in range(w)],
             "in_port_i": [1 << rnd.randrange(w) for _ in range(w)], "ext_valid_i": [int(rnd.random() < (ext / 20 if busy == 2 else ext)) for _ in range(p["NumExt"])],
             "ext_tag_i": [rnd.choice(regs) for _ in range(p["NumExt"])]}
        yield i, m.step(i)
    for what, n in m.seen.items():
        assert n > 20, f"{what}: only {n} times"


VECTORS = {"random": lambda p, n, rnd: drive(p, n, rnd, 60, .6, .6), "dependent": lambda p, n, rnd: drive(p, n, rnd, 200, .5, .9)}
