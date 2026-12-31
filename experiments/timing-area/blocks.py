"""Trial B: the three blocks, their sizes, and how they become SystemVerilog.

The SystemVerilog is written by the emit helpers of the in-house kit (D39), which is only read and run:
ARVINSA_RTL_KIT is its arvinsa-rtl-designer directory. <block>/brief.json has the interface, <block>/gen.py the body.
"""
import importlib.util
import json
import os
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
KIT = pathlib.Path(os.environ.get("ARVINSA_RTL_KIT", HERE.parents[2] / "private-rtl-kit/.claude/skills/arvinsa-rtl-designer"))
BLOCKS = ("int_regfile", "issue_queue", "load_store_queue")

# Three widths of the core, two sizes each, and three for the issue queue: 24 is one queue of Kunminghu, 96 all of them in one piece. Proposed values. The larger ones are near Kunminghu: 224 registers, 96 entries for integer
# instructions (there in 4 queues of 24), 3 loads and 2 stores, 72 loads and 64 stores in flight [cores F01, microarch F05].
# Write ports: one for each result that wakes up instructions in the issue queue, so w + w/2.
CONFIGS = {f"int_regfile_w{w}_{n}": ("int_regfile", {"NumRead": 2 * w, "NumWrite": w * 3 // 2, "Depth": n}) for w in (4, 6, 8) for n in (128, 224)}
CONFIGS |= {f"issue_queue_w{w}_{n}": ("issue_queue", {"Width": w, "NumExt": w // 2, "Entries": n}) for w in (4, 6, 8) for n in (24, 48, 96)}
CONFIGS |= {f"load_store_queue_w{w}_{n}": ("load_store_queue", {"NumLoad": w // 2, "NumStore": s, "LqEntries": n, "SqEntries": n})
            for w, s in ((4, 2), (6, 2), (8, 3)) for n in (32, 64)}
# Other cuts: the ports of the MegaBoom register file, half of a queue split in two for width 8, one of the queues with 2 issue ports each (both hear the results of all), one store for width 4
CONFIGS["int_regfile_megaboom_128"] = ("int_regfile", {"NumRead": 12, "NumWrite": 6, "Depth": 128})
CONFIGS["issue_queue_w8half_48"] = ("issue_queue", {"Width": 4, "NumExt": 8, "Entries": 48})
CONFIGS |= {f"issue_queue_w{w}split_{n}": ("issue_queue", {"Width": 2, "NumExt": w * 3 // 2 - 2, "Entries": n}) for w in (4, 6, 8) for n in (24, 32)}
CONFIGS["load_store_queue_w4s1_32"] = ("load_store_queue", {"NumLoad": 2, "NumStore": 1, "LqEntries": 32, "SqEntries": 32})


def load(path):
    spec = importlib.util.spec_from_file_location(f"{path.parent.name}_{path.stem}", path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def brief(block):
    return json.loads((HERE / block / "brief.json").read_text())


def generate(block):
    """The SystemVerilog of a block"""
    if str(KIT / "scripts") not in sys.path:
        sys.path.insert(0, str(KIT / "scripts"))
    from emit.header import render_header
    from emit.sv_writer import render_module
    from rtl_gen import brief_conformance
    b, gen = brief(block), load(HERE / block / "gen.py")
    parameters = b["parameters"] + [{"name": n, "default": v, "localparam": True} for n, v in gen.LOCAL.items()]
    ports = [p | {"direction": p["direction"].removesuffix("put")} for p in b["ports"]]
    header = render_header(block, f"arvinsa-riscv64 experiments/timing-area/{block}/gen.py", f"{block}/brief.json",
                           function=b["function"]["statement"], microarch=b["microarchitecture"], interface=b["interface"])
    text = render_module(block, ports, gen.BODY.strip("\n"), parameters, header)
    if errors := brief_conformance.check(b, text):
        raise SystemExit("\n".join(["FAIL " + block, *errors]))
    for name, (what, params, local, sub_ports, body) in getattr(gen, "SUB", {}).items():
        params = [{"name": n, "default": v} for n, v in params.items()] + [{"name": n, "default": v, "localparam": True} for n, v in local.items()]
        sub_ports = [{"name": n, "direction": d, "width": w, "comment": c} for n, d, w, c in sub_ports]
        text += "\n" + render_module(name, sub_ports, body.strip("\n"), params, f"// {name}: {what}", timescale="")
    return text


if __name__ == "__main__":  # blocks.py DIR: writes the SystemVerilog for run.sh there, without the header, and the variants with a synchronous reset
    out = pathlib.Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    for name in BLOCKS:
        text = generate(name)
        text = text[text.index("`timescale"):]
        (out / f"{name}.sv").write_text(text)
        if " or negedge rst_n_i)" in text:
            text = text.replace(" or negedge rst_n_i)", ")").replace(f"\nmodule {name} #", f"\nmodule {name}_sync #").replace(f"\nendmodule : {name}\n", f"\nendmodule : {name}_sync\n")
            (out / f"{name}_sync.sv").write_text(text)
