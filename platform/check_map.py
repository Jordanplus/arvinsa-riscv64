#!/usr/bin/env python3
"""platform-map: does docs/arch/platform.md say where things are on the platform? No simulation: machine.lua is run by the Lua that qbox uses.

map      the table of the memory map has every device of machine.lua and no other, with its address, size, PLIC source and when it is there
overlap  no two devices share an address or a PLIC source with as many NPU arrays as the document allows, and one more does not fit
linux    the device tree that linux.py makes has the devices that the table says Linux sees, at the same places
load     the table of what linux.py puts into the memory has its addresses

Usage: check_map.py [--doc FILE] [--machine FILE] [--linux FILE]
"""
import argparse
import collections
import ctypes
import itertools
import os
import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / d) for d in ("platform", "flow", "spec")]
import isa  # noqa: E402
import linux  # noqa: E402
import status  # noqa: E402

LUA = ROOT / ".tools/qbox/build/liblua.dylib"
HARTS, RAM = 8, 1024  # what linux.py takes when nothing else is said
WHEN = ("一律", "有磁碟", "有第二個磁碟", "有 NPU")
DISK, DISKS = {"RV_DISK": "disk"}, {"RV_DISK": "disk,disk"}
Device = collections.namedtuple("Device", "start size source")
LIST = """
local out = {"plic\\t" .. platform.plic_0.num_sources .. "\\t" .. platform.plic_0.hart_config}
for name, c in pairs(platform) do
    local function look(v)
        if type(v) == "table" and v.address and v.size then
            out[#out + 1] = ("%s\\t%d\\t%d\\t%s"):format(name, v.address, v.size, c.irq_out and c.irq_out.bind:match("^&plic_0%.irq_in_(%d+)$") or "")
        end
        for _, w in pairs(type(v) == "table" and v or {}) do look(w) end
    end
    look(c)
end
return table.concat(out, "\\n")
"""


def machine(file, **env):
    """({name: Device}, sources of the PLIC, its contexts) of machine.lua with these settings"""
    lua = ctypes.CDLL(LUA)
    lua.luaL_newstate.restype, lua.lua_tolstring.restype = ctypes.c_void_p, ctypes.c_char_p
    state = ctypes.c_void_p(lua.luaL_newstate())
    lua.luaL_openlibs(state)
    before = dict(os.environ)
    os.environ.update({"RV_LOAD": "x", "RV_MODULES": "x", "RV_OPTIONS": "x", "RV_HARTS": str(HARTS), "RV_RAM": str(RAM), **env})
    try:
        bad = lua.luaL_loadstring(state, (file.read_text() + LIST).encode()) or lua.lua_pcallk(state, 0, 1, 0, ctypes.c_ssize_t(0), None)
    finally:
        os.environ.clear()
        os.environ.update(before)
    said = lua.lua_tolstring(state, -1, None).decode()
    lua.lua_close(state)
    if bad:
        raise ValueError(f"{file.name}: {said}")
    (_, sources, contexts), *rows = (line.split("\t") for line in said.splitlines())
    got = {n: Device(int(a), int(s), int(q) if q else None) for n, a, s, q in rows}
    if len(got) != len(rows):
        raise ValueError(f"{file.name}: a device has more than one place")
    return got, int(sources), contexts


def arrays(n):
    return {"RV_NPU": ",".join(["16"] * n)}


def loads(doc):
    return re.findall(r"(?m)^\| `(0x\w+)` \| `(\w+)` \| [^|]+ \|$", doc)


def table(doc):
    """{when: {name: Device}}, the names that Linux sees, how many arrays there can be"""
    got, seen, most = {w: {} for w in WHEN}, set(), int(re.search(r"最多 (\d+) 個陣列", doc)[1])
    rows = re.findall(r"(?m)^\| `(0x\w+)`( \+ i × `(0x\w+)`)? \| `(0x\w+)` \| `(\w+)` \| (—|\d+)( \+ i)? \| ([^|]+) \| (有|沒有) \|", doc)
    lines = re.findall(r"(?m)^\| *`?0x.*", doc)
    if len(lines) != len(rows) + len(loads(doc)):
        raise ValueError(f"{len(lines)} rows with an address in the document, but {len(rows)} of devices and {len(loads(doc))} of what is loaded can be read")
    for start, _, step, size, name, source, each, when, sees in rows:
        if bool(step) != bool(each) and source != "—":
            raise ValueError(f"{name}: only one of address and PLIC source depends on i")
        for i in range(most if step else 1):
            n = f"{name}_{i}" if step else name
            if n in got[when]:
                raise ValueError(f"{n} is twice in the table")
            got[when][n] = Device(int(start, 16) + i * int(step or "0", 16), int(size, 16), None if source == "—" else int(source) + i * bool(step))
            seen |= {n} if sees == "有" else set()
    return got, seen, most


def show(d):
    return "\n".join(f"{n} {v.start:#x} {v.size:#x} {v.source}" for n, v in sorted(d.items(), key=lambda x: x[1].start))


def compare(what, got, want):
    return [f"{what}: {show({n: got[n]}) if n in got else n + ' missing'} in the document, {show({n: want[n]}) if n in want else 'missing'} in the machine"
            for n in sorted({*got, *want}) if got.get(n) != want.get(n)]


def check_map(a, doc):
    got, _, most = table(doc)
    bad, log = [], []
    for when, less, env in zip(WHEN, ({}, {}, DISK, {}), ({}, DISK, DISKS, arrays(most))):
        want, base = machine(a.machine, **env)[0], machine(a.machine, **less)[0] if env else {}
        want = {n: v for n, v in want.items() if base.get(n) != v}
        bad += compare(when, got[when], want)
        log.append(f"{when}\n{show(want)}")
    return bad, "\n".join(log)


def clashes(got, sources):
    order = sorted(got.items(), key=lambda x: x[1].start)
    bad = [f"{n} and {m} overlap" for (n, v), (m, w) in itertools.pairwise(order) if v.start + v.size > w.start]
    used = collections.Counter(v.source for v in got.values() if v.source is not None)
    bad += [f"PLIC source {s} belongs to {k} devices" for s, k in used.items() if k > 1]
    bad += [f"PLIC source {s} does not exist, the last one is {sources - 1}" for s in used if not 0 < s < sources]
    return bad


def check_overlap(a, doc):
    most = table(doc)[2]
    (got, sources, _), (more, *_) = (machine(a.machine, **DISKS, **arrays(n)) for n in (most, most + 1))
    bad = clashes(got, sources)
    bad += [f"{most} arrays are not the most: one more would fit"] * (not clashes(more, sources))
    return bad, f"{most} arrays\n{show(got)}"


def check_linux(a, doc):
    got, seen, most = table(doc)
    want, sources, contexts = machine(a.machine, **DISKS, **arrays(most))
    blob = linux.tree(isa.Spec(), "server", HARTS, RAM, "", pathlib.Path(__file__), 2, most)
    dts = subprocess.run(["dtc", "-q", "-I", "dtb", "-O", "dts"], input=blob, capture_output=True, check=True).stdout.decode()
    nodes = {}
    for name, body in re.findall(r"\n\t+([\w-]+@\w+) \{([^{}]*)\};", dts):
        if m := re.search(r"\treg = <0x0+ (0x\w+) 0x0+ (0x\w+)>;", body):
            q = re.search(r"\tinterrupts = <(0x\w+)>;", body)
            nodes[name] = Device(int(m[1], 16), int(m[2], 16), int(q[1], 16) if q else None)
    bad, left = [], {n: v for n, v in want.items() if n in seen}
    bad += [f"{n}: Linux sees it by the table, but it is not in the machine" for n in seen - set(want)]
    for node, v in nodes.items():
        mine = {n: w for n, w in left.items() if v.start <= w.start < v.start + v.size}
        # the timer and the software interrupts are one device for Linux, with a hole at its end
        ok = set(mine) == {"swi_0", "mtimer_0"} if node.startswith("clint@") else list(mine.values()) == [v]
        bad += [f"{node} {show({'': v}).strip()}: the machine has {show(mine) or 'nothing that Linux sees'} there"] * (not ok)
        left = {n: w for n, w in left.items() if n not in mine}
    bad += [f"{n}: Linux sees it by the table, but it is not in the device tree" for n in left]
    ndev = int(re.search(r"riscv,ndev = <(0x\w+)>", dts)[1], 16)
    bad += [f"PLIC: {ndev} sources in the device tree, {sources - 1} in the machine"] * (ndev != sources - 1)
    lines = [int(x, 16) for x in re.search(r"interrupt-controller@\w+ \{.*?interrupts-extended = <([^>]*)>", dts, re.S)[1].split()[1::2]]
    kinds = ",".join("".join({11: "M", 9: "S"}[x] for x in lines[i:i + 2]) for i in range(0, len(lines), 2))
    bad += [f"PLIC: contexts {kinds} in the device tree, {contexts} in the machine"] * (kinds != contexts)
    coherent = [n for n, body in re.findall(r"\n\t+(npu@\w+) \{([^{}]*)\};", dts) if "\tdma-noncoherent;" not in body]
    bad += [f"{', '.join(coherent)}: without dma-noncoherent Linux does not clean the caches"] * bool(coherent)
    return bad, f"{show(nodes)}\ncontexts {kinds}, {ndev} sources"


def check_load(a, doc):
    got = {n: int(x, 16) for x, n in loads(doc)}
    if len(got) != len(loads(doc)):
        return ["a name is twice in the table"], ""
    want = {n: getattr(linux, n) for n in ("ROM", "RAM", "KERNEL", "DTB", "INITRD")}
    return [f"{n}: {got.get(n, 0):#x}, linux.py has {want.get(n, 0):#x}" for n in sorted({*got, *want}) if got.get(n) != want.get(n)], str(want)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--doc", type=pathlib.Path, default=ROOT / "docs/arch/platform.md")
    ap.add_argument("--machine", type=pathlib.Path, default=ROOT / "platform/machine.lua")
    ap.add_argument("--linux", type=pathlib.Path, help="another linux.py, for the negative tests")
    a = ap.parse_args()
    if a.linux:
        exec(compile(a.linux.read_text(), linux.__file__, "exec"), vars(linux))
    if absent := [str(p.relative_to(ROOT)) for p in (LUA, linux.TOOLS / "qemu/bin/qemu-system-riscv64") if not p.exists()]:
        return status.write("platform-map", [status.item("tools", "NOT_RUN", reason=f"missing: {', '.join(absent)}")])
    items = []
    for name, f in (("map", check_map), ("overlap", check_overlap), ("linux", check_linux), ("load", check_load)):
        try:
            bad, log = f(a, a.doc.read_text())
        except ValueError as e:
            bad, log = [str(e)], ""
        items.append(status.item(name, "FAIL" if bad else "PASS", evidence=log + "\n", reason="; ".join(bad) or None))
    return status.write("platform-map", items)


if __name__ == "__main__":
    sys.exit(main())
