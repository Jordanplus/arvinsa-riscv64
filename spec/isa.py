#!/usr/bin/env python3
"""Tool settings from spec/isa.toml.

Usage: isa.py {qemu|spike|gcc|list} [--level rva23|server|candidate] [--spec FILE]
  qemu   value of -cpu        spike  options for the simulator
  gcc    value of -march      list   the extensions of the level, one per line
"""
import argparse
import pathlib
import tomllib

ROOT = pathlib.Path(__file__).resolve().parent.parent
LEVELS = ("rva23", "server", "candidate")
LETTERS = "IMAFDCBVH"  # order that every tool accepts


class Spec:
    def __init__(self, path=ROOT / "spec/isa.toml"):
        d = tomllib.loads(pathlib.Path(path).read_text())
        self.hart, self.by_level, self.exceptions = d["hart"], d["ext"], d["exception"]
        self.ext = {n: {**e, "level": lv} for lv in LEVELS for n, e in self.by_level[lv].items()}

    def level(self, level):
        """Names of all extensions of a level, in file order."""
        upto = LEVELS[:LEVELS.index(level) + 1]
        return [n for n, e in self.ext.items() if e["level"] in upto]

    def exc(self, tool, *what):
        return {n for x in self.exceptions if x["tool"] == tool and x["what"] in what for n in x["ext"]}

    def forced_off(self):
        """Extension -> the QEMU option that turns it off."""
        return {n: x.get("option", n.lower()) for x in self.exceptions if x["what"] == "forced-off" for n in x["ext"]}

    def options(self, tool, level):
        """The extensions that are given to the tool by name."""
        skip = self.exc(tool, "missing", "no-switch")
        return [n for n in self.level(level) if n not in skip]

    def isa_string(self, tool, level):
        o = self.options(tool, level)
        if tool == "spike":  # --priv says it, and "_u" without S is refused
            o = [n for n in o if n not in ("S", "U")]
        return "_".join([f"rv{self.hart['xlen']}" + "".join(c for c in LETTERS if c in o).lower()]
                        + [n.lower() for n in o if n not in LETTERS])

    def qemu(self, level):
        """rv64i has every extension off that has an option. What QEMU has on without being asked is in the exceptions.
        MMU and PMP are off too, which nothing announces. PMP: Spike has 16 entries, and so has QEMU once it is on;
        the number for the product is decision O2."""
        h, o = self.hart, self.options("qemu", level)
        opts = [f"priv_spec=v{h['priv']}.0", f"vlen={h['vlen']}", f"elen={h['elen']}"]
        opts += [f"{c}_blocksize={h['cache_block']}" for c in ("cbom", "cbop", "cboz")]
        opts += ["pmp=true"] + ["mmu=true"] * ("Sv39" in o)
        opts += [f"num-triggers={h['triggers']}"] * ("Sdtrig" in o)
        opts += [f"{n.lower()}=true" for n in o if n != "I"]
        opts += [f"{option}=false" for n, option in self.forced_off().items() if n not in o]
        return ",".join(["rv64i"] + opts)

    def spike(self, level):
        names = self.level(level)
        triggers = self.hart["triggers"] if "Sdtrig" in names else 0
        return [f"--isa={self.isa_string('spike', level)}", f"--priv=m{'s' * ('S' in names)}{'u' * ('U' in names)}",
                f"--triggers={triggers}"]

    def gcc(self, level):
        return self.isa_string("gcc", level)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", choices=("qemu", "spike", "gcc", "list"))
    ap.add_argument("--level", choices=LEVELS, default="rva23")
    ap.add_argument("--spec", type=pathlib.Path, default=ROOT / "spec/isa.toml")
    a = ap.parse_args()
    s = Spec(a.spec)
    print({"qemu": lambda: s.qemu(a.level), "spike": lambda: " ".join(s.spike(a.level)),
           "gcc": lambda: s.gcc(a.level), "list": lambda: "\n".join(s.level(a.level))}[a.what]())
