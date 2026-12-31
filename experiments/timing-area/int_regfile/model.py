"""Reference model from brief.json: step() takes the inputs of a cycle and gives the outputs that are seen in that cycle."""
import random


class Model:
    def __init__(self, p):
        self.regs, self.p, self.now, self.out = {}, p, None, None  # now: the inputs of the last cycle

    def step(self, i):
        out, self.out = self.out, None
        if self.now:
            self.out = {"rdata_o": [self.regs.get(a) for a in self.now["raddr_i"]]}  # None: never written, not compared
            for en, a, d in zip(self.now["wen_i"], self.now["waddr_i"], self.now["wdata_i"]):
                if en:
                    self.regs[a] = d
        self.now = i
        return out or {}


def random_(p, cycles, rnd):
    """Reads and writes everywhere; half of the reads are of registers that are written now or were just before"""
    m, recent = Model(p), [0]
    for t in range(cycles):
        waddr = rnd.sample(range(p["Depth"]), p["NumWrite"]) if t * p["NumWrite"] >= p["Depth"] else \
            [(t * p["NumWrite"] + w) % p["Depth"] for w in range(p["NumWrite"])]
        recent = (waddr + recent)[:3 * p["NumWrite"]]
        i = {"raddr_i": [rnd.choice(recent) if rnd.random() < .5 else rnd.randrange(p["Depth"]) for _ in range(p["NumRead"])],
             "wen_i": [int(t * p["NumWrite"] < p["Depth"] or rnd.random() < .7) for _ in waddr], "waddr_i": waddr,
             "wdata_i": [rnd.getrandbits(p["Width"]) for _ in waddr]}
        yield i, m.step(i)


VECTORS = {"random": random_}
