#!/usr/bin/env python3
"""Negative tests of platform-npu: break the data, the wiring, the module, the arithmetic or the program in one place; the item must
FAIL for the reason that is named."""
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "platform")]
import build  # noqa: E402
import check_npu  # noqa: E402

OUT = ROOT / "build/neg/platform-npu"
ONE, FOUR = "one-16", "four-16"


def changed(src, dst, old, new):
    text = src.read_text()
    assert text.count(old) == 1, (src.name, old, text.count(old))
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(text.replace(old, new))
    return dst


def data(d, name, edit):
    """The vectors with one file changed."""
    shutil.copytree(OUT / "vectors/d16", d / "vectors/d16")
    edit(d / "vectors/d16" / name)
    return ["--vectors", d / "vectors"]


def flip(offset):
    def edit(p):
        b = bytearray(p.read_bytes())
        b[offset] ^= 1
        p.write_bytes(b)
    return edit


def lua(d, old, new):
    return ["--machine", changed(ROOT / "platform/machine.lua", d / "machine.lua", old, new)]


def module(d, old, new):
    shutil.copy(ROOT / "build/platform/rv_hart.dylib", d)
    build.build("rv_npu", src=changed(ROOT / "platform/rv_npu.cc", d / "rv_npu.cc", old, new), out=d)
    return ["--modules", d]


def unit(d, old, new):
    shutil.copy(ROOT / "build/platform/rv_hart.dylib", d)
    shutil.copytree(build.UNIT, d / "unit", ignore=shutil.ignore_patterns("tests"))
    changed(build.UNIT / "npu_core_func.h", d / "unit/npu_core_func.h", old, new)
    build.build("rv_npu", unit=d / "unit", out=d)
    return ["--modules", d]


def program(d, old, new):
    changed(check_npu.SRC / "main.c", d / "src/main.c", old, new)
    shutil.copy(check_npu.SRC / "start.S", d / "src")
    return ["--elf", check_npu.build(d / "npu.elf", d / "src")]


A = 2 * 16  # the first two beats of these cases are A, then comes the weight
CASES = [  # name, item, how, its arguments, the whole reason as a regular expression
    ("one bit of an INT8 weight", ONE, data, ("hand.in.bin", flip(A)), r"array 0 hand: bad [^;]*"),
    ("one bit of an INT4 weight", ONE, data, ("int4_hand.in.bin", flip(A)), r"array 0 int4_hand: bad [^;]*"),
    ("one bit of an expected byte", ONE, data, ("gemmini_int8_q16_B.out.bin", flip(-1)), r"array 0 gemmini_int8_q16_B: bad line \d+ op O [^;]*, 1 in all"),
    ("one case missing", ONE, data, ("hand.txt", pathlib.Path.unlink), r"DIM 16: 134 cases, not 135; DIM 16: left out .*"),
    ("interrupt not connected to the right source", ONE, lua, ('"&plic_0.irq_in_" .. 16 + arrays', '"&plic_0.irq_in_" .. 40 + arrays'), r"exit code 1, 135 cases without .* got 0 want .*"),
    ("interrupts of two arrays swapped", FOUR, lua, ('.. 16 + arrays', '.. 16 + (arrays ~ 1)'), r".*array \d (registers: bad line \d+ op r|\w+: bad line \d+ op [IO] got 0 want) .*"),  # the other one's interrupts wake a hart by chance
    ("every array at the address of the first", FOUR, lua, ("0x11000000 + arrays * 0x10000", "0x11000000"), r"exit code \d, \d+ cases without .*shadowed.*"),
    ("one array of another size", FOUR, None, ["--arrays", "16,16,64,16"], r"(?!.*array [013] )exit code 1, .*array 2 .*"),
    ("DMA reads one beat too far", ONE, module, ("m_in.addr, data)", "m_in.addr + p_dim, data)"), r"array 0 address: bad .*"),
    ("DMA writes one beat too far", ONE, module, ("m_out.addr, data)", "m_out.addr + p_dim, data)"), r"array 0 address: bad .*"),
    ("DMA address stays behind after a burst", ONE, module, ("uint64_t(beats) * p_dim", "uint64_t(beats - beats / 256) * p_dim"), r"array 0 address: bad .*"),
    ("DMA knows only 32 bits of the address", ONE, module, ("t.set_address(addr);", "t.set_address(uint32_t(addr));"), r"(exit code 1, .*)?array 0 registers: bad [^;]*"),
    ("DMA does not see a bus error", ONE, module, ("return t.is_response_ok();", "return true;"), r"(exit code 1, .*)?array 0 registers: bad [^;]*"),
    ("DMA does not wait for a LOAD", ONE, module, ("m_in.left, m_load_rows, BURST", "m_in.left, ~uint64_t(0), BURST"), r"(exit code 1, .*)?array 0 registers: bad .*"),
    ("rows of a refused LOAD count", ONE, module, ("!stuck && m_unit.apb_read(npu_core::ERROR) == 0", "true"), r"exit code 1, .*array 0 errors: bad .*"),
    ("interrupts cannot be disabled", ONE, module, ("m_irq_status & m_irq_enable", "m_irq_status"), r"(exit code 1, .*)?array 0 registers: bad .*"),
    ("a busy channel can be changed", ONE, module, ("if (c.left != 0) return false;", ""), r"(exit code 1, .*)?array 0 registers: bad .*"),
    ("narrow accesses are taken", ONE, module, ("t.get_data_length() == 4 &&", ""), r"array 0 apb: bad .*array 0 registers: bad .*"),
    ("unit rounds down", ONE, unit, ("const int64_t t = q + (g && (s || (q & 1)));", "const int64_t t = q + (g && s && false);"), r"array 0 address: bad line \d+ op O .*"),
    ("unit mixes the halves of INT4", ONE, unit, ("low4(a) * low4(w) + high4(a) * high4(w)", "low4(a) * high4(w) + high4(a) * low4(w)"), r"array 0 int4_.*"),
    ("unit takes the other half of the INT4 weights", ONE, unit, ("(c.whi ? high4(w) : low4(w))", "(c.whi ? low4(w) : high4(w))"), r"array 0 (random_)?w4_.*"),
    ("program gives the DMA the next beat", ONE, program, ("transfer(npu + IN, in, o->data)", "transfer(npu + IN, in + dim, o->data)"), r"array 0 address: bad .*"),
    ("program compares nothing", ONE, program, ("  r->checks++;\n", "  return;\n"), r"array 0 address: ok 0, but \d+ comparisons are due.*"),
    ("program compares only the first beat", ONE, program, ("i < bytes; i++) check(", "i < dim; i++) check("), r"array 0 address: ok \d+, but \d+ comparisons are due.*"),
    ("vectors without their second half", ONE, data, ("address.txt", lambda p: p.write_text("\n".join(p.read_text().splitlines()[:40]))), r"address.(in|out).bin is not used up"),
    ("reads turned into operations that are left out", ONE, data, ("errors.txt", lambda p: p.write_text(re.sub(r"(?m)^R .*", "N", p.read_text()))), r"DIM 16: left out .*"),
    ("DMA writes a stray beat further on", ONE, module, ("account(m_out, access(", "access(tlm::TLM_WRITE_COMMAND, m_out.addr + data.size() + p_dim, beat);\n        account(m_out, access("), r"array 0 overlap: bad .*"),
    ("error in one channel stops the other", ONE, module, ("if (!ok) m_irq_status |= DMA_ERROR;", "if (!ok) m_irq_status |= DMA_ERROR, m_in.left = m_out.left = 0;"), r"(exit code 1, .*)?array 0 registers: bad .*"),
    ("interrupt line driven only when it changes", ONE, module, ("void drive_irq() {", "bool m_line = false;\n    void drive_irq() { if (m_line == ((m_irq_status & m_irq_enable) != 0)) return; m_line = !m_line;"), r"(exit code 1, .*)?array 0 registers: bad .*"),
    ("room in the queue is not reported", ONE, module, ("        m_irq_status |= QUEUE_READY;\n", ""), r"(exit code 1, .*)?array 0 registers: bad .*"),
    ("room in the queue is reported one command early", ONE, module, ("m_unit.apb_read(npu_core::STATUS) < m_queue_wait", "m_unit.apb_read(npu_core::STATUS) + 1 < m_queue_wait"), r"(exit code 1, .*)?array 0 registers: bad .*"),
    ("room in the queue is noticed only at a push", ONE, module, ("m_irq_status |= c.done;\n        queue_moved();", "m_irq_status |= c.done;"), r"(exit code 1, .*)?array 0 registers: bad .*"),
    ("arrays share the count of the rows to load", FOUR, module, ("    uint64_t m_load_rows;", "    inline static uint64_t m_load_rows;"), r"(exit code 1, .*)?array \d \w+: bad .*|exit code 1, .*'trap 7 .*"),  # or a channel is busy for longer than its program thinks
    ("one array after the other", FOUR, program, ("  h->begin = csrr(time);", "  while (finished != id) {}\n  h->begin = csrr(time);"), r"the arrays did not all run at the same time"),
]


def run(n, item, args):
    env = {**os.environ, "STATUS_DIR": str((OUT / str(n) / "status").relative_to(ROOT))}
    subprocess.run([sys.executable, ROOT / "flow/status.py", "run", "platform-npu", "--", sys.executable, ROOT / "platform/check_npu.py", "--only", *item,
                    *(["--vectors", OUT / "vectors"] if "--vectors" not in args else []), *args], capture_output=True, env=env, cwd=ROOT)
    return {i["id"]: (i["status"], i.get("reason") or "") for i in json.loads((OUT / str(n) / "status/platform-npu.json").read_text())["items"]}


def one(job):
    n, (_, item, how, args, _) = job
    d = OUT / str(n)
    d.mkdir()
    return run(n, [item], how(d, *args) if how else args)[item]


def main():
    shutil.rmtree(OUT, ignore_errors=True)
    check_npu.make_vectors(OUT / "vectors")
    base = run("base", [ONE, FOUR], [])
    if {s for s, _ in base.values()} != {"PASS"}:
        print(f"baseline is not PASS: {base}")
        return 1
    failed = 0
    with ThreadPoolExecutor(4) as pool:
        for (name, *_, words), (st, why) in zip(CASES, pool.map(one, enumerate(CASES))):
            ok = st == "FAIL" and re.fullmatch(words, why, re.S) is not None
            failed += not ok
            print(f"  {'PASS' if ok else 'FAIL'}  {name}: {why[:110 if ok else 600]}", flush=True)
    print(f"neg-platform-npu: {len(CASES) - failed}/{len(CASES)} PASS")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
