#!/usr/bin/env python3
"""boot-check: does RISC-V Linux run on the virtual platform, with the harts and the ISA that spec/isa.toml asks for?

isa-<level>     Ubuntu's kernel with init.c as its only process. Every hart must report the extensions of the level and no others.
                The firmware (OpenSBI) has names that the kernel lacks, and is compared too, for the hart that it boots on.
                What neither of them can show is not compared; the evidence lists it, for the level and beyond.
ubuntu-<level>  Ubuntu's disk image up to a root shell on the console, where a few commands must give the right answers.
Of the kernel's log, everything from the level warning up must be in EXPECTED.

QEMU runs with one thread per hart (MTTCG), so times and instruction counts of these boots mean nothing.
Usage: boot.py [--spec FILE] [--tools DIR] [--image DIR] [--only ITEM ...]
"""
import argparse
import base64
import pathlib
import re
import subprocess
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor

ROOT = pathlib.Path(__file__).resolve().parent.parent.parent
sys.path[:0] = [str(ROOT / "flow"), str(ROOT / "spec")]
import check_spec  # noqa: E402
import isa  # noqa: E402
import status  # noqa: E402

TOOLS, IMAGE = ROOT / ".tools", ROOT / ".tools/image"
FIRMWARE = "qemu/share/qemu/opensbi-riscv64-generic-fw_dynamic.bin"
HARTS = 8
# The kernel has these words in it, but does not print them as extensions. All others that it knows must be there.
UNPRINTED = {
    "B": "printed as Zba, Zbb, Zbs", "Zvkn": "printed as its parts", "Zvkng": "printed as its parts",
    "S": "not in the list of the kernel", "U": "not in the list of the kernel",
    "Sha": "not in the list of the kernel; the word is there for the hash",
    "Sv39": "in the line mmu", "Sv48": "in the line mmu",
    "Svadu": "with Svade also there the kernel has to assume Svade, and drops it",
}
# Lines of the kernel's log: <priority>[time] text; on the console without the priority, and there only warnings and worse,
# sometimes behind the control characters that a program has written to the terminal.
LOG = r"^.*?(?:<(\d+)>)?\[ *\d+\.\d+\] (.*)$"
EXPECTED = (r"cpu\d+: rdtime lacks granularity needed to measure unaligned access speed"
            r"|pci-host-generic \S+: Memory resource size exceeds max for 32 bits"
            r"|hrtimer: interrupt took \d+ ns"  # on a busy computer
            r"|dracut-pre-pivot\[\d+\]: Warning: /lib/modules/\S+ exists\. To export modules set rd\.driver\.export=force!"  # the disk has them
            r"|dracut-cmdline\[\d+\]: Warning: Kernel command line option 'copymods' is deprecated, use 'rd\.driver\.export' instead\."  # from the disk's initrd
            r"|reboot: Power down")
TROUBLE = r"unhandled signal|segfault"  # a process that dies is only information to the kernel


class Broken(Exception):
    """The machine did not get to where it should: what is wrong, and its output."""


def machine(names):
    """Without this option QEMU has the AIA CSRs but no IMSIC behind them."""
    return "virt" + ",aia=aplic-imsic" * ("Ssaia" in names) + ",aia-guests=1" * ("Ssaia" in names and "H" in names)


def qemu(spec, level, args, tools=TOOLS, image=IMAGE, harts=HARTS):
    return [tools / check_spec.QEMU, "-M", machine(spec.level(level)), "-cpu", spec.qemu(level), "-smp", str(harts),
            "-display", "none", "-serial", "stdio", "-no-reboot", "-kernel", image / "Image", *args]


def talk(cmd, steps, timeout, console=None):
    """Start it, and for every (regex, text) of steps wait for the regex, then type the text. Returns the output at its end.
    console: a file that gets the output as it comes."""
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    late = threading.Event()
    timer = threading.Timer(timeout, lambda: (late.set(), p.kill()))
    timer.start()
    out, done = b"", 0
    try:
        while chunk := p.stdout.read1(65536):
            out += chunk
            if console:
                with open(console, "ab") as f:
                    f.write(chunk)
            while steps and (m := re.search(steps[0][0], out[done:])):
                done += m.end()
                p.stdin.write(steps.pop(0)[1])
                p.stdin.flush()
        err, code = p.stderr.read().decode(errors="replace").strip(), p.wait()
    finally:
        timer.cancel()
        p.kill()
    text = out.decode(errors="replace").replace("\r", "")
    if late.is_set() or code or err or steps:
        why = f"no end after {timeout} s" if late.is_set() else f"exit code {code}, {len(steps)} steps left"
        raise Broken(f"{why}; {err[-300:]}; last lines: {text.splitlines()[-3:]}", text)
    return text


def initrd(out, tools=TOOLS):
    """An initramfs with nothing but init.c. The kernel has /dev/console in one of its own."""
    elf = out / "init"
    r = subprocess.run([tools / check_spec.GCC, "-march=rv64i", "-mabi=lp64", "-O1", "-Wall", "-Wextra", "-Werror", "-ffreestanding",
                        "-nostdlib", "-static", ROOT / "vp/boot/init.c", "-o", elf], capture_output=True, text=True)
    if r.returncode:
        raise Broken(f"build: {r.stderr[-1500:]}")
    (out / "initrd").write_bytes(cpio(elf.read_bytes()))
    return out / "initrd"


def cpio(init):
    """An archive of the format newc with one file, /init."""
    data = b""
    for name, mode, body in ((b"init", 0o100755, init), (b"TRAILER!!!", 0, b"")):
        head = [0, mode, 0, 0, 1, 0, len(body), 0, 0, 0, 0, len(name) + 1, 0]
        data += b"070701" + b"".join(b"%08X" % x for x in head) + name + b"\0"
        data += b"\0" * (-len(data) % 4) + body
        data += b"\0" * (-len(data) % 4)
    return data


def small(spec, level, ramdisk, timeout=60, **kw):
    return talk(qemu(spec, level, ["-m", "1G", "-initrd", ramdisk, "-append", "console=ttyS0 loglevel=5"], **kw), [], timeout)


def reported(text):
    """What /proc/cpuinfo says: [(set of extensions, mmu)], one per hart."""
    out = []
    for block in re.findall(r"^processor\t: \d+\n(?:.+\n)+", text, re.M):
        line = dict(re.findall(r"^([\w ]+?)\t*: (.*)$", block, re.M))
        if "isa" not in line or line["isa"] != line.get("hart isa"):
            raise Broken(f"not the same isa and hart isa: {block!r}", text)
        single, *rest = line["isa"].removeprefix("rv64").split("_")
        out.append((frozenset(single) | frozenset(rest), line.get("mmu")))
    return out


def known(image):
    """(names of the spec that the kernel prints, those that the firmware prints)"""
    names, kernel, firmware = isa.Spec().ext, (image / "Image").read_bytes(), (TOOLS / FIRMWARE).read_bytes()
    return ({n for n in names if n not in UNPRINTED and b"\0" + n.lower().encode() + b"\0" in kernel},
            {n for n in names if len(n) > 1 and b"\0" + n.lower().encode() + b"\0" in firmware})


def compare(spec, level, text, image, harts=HARTS):
    """(list of problems, evidence)"""
    names, (kernel, firmware) = spec.level(level), known(image)
    missing = [n for n in names if n in spec.exc("qemu", "missing")]
    want, fw_want = ({n.lower() for n in names if n in who and n not in missing} for who in (kernel, firmware))
    mmu = "sv48" if "Sv48" in names else "sv39"
    got = reported(text)
    bad = [f"{len(got)} harts, not {harts}"] * (len(got) != harts)
    for (exts, m), n in {x: got.count(x) for x in got}.items():
        bad += [f"{n} harts lack {' '.join(sorted(want - exts))}"] * bool(want - exts)
        bad += [f"{n} harts have {' '.join(sorted(exts - want))}, which the level has not"] * bool(exts - want)
        bad += [f"{n} harts have mmu {m}, not {mmu}"] * (m != mmu)
    line = re.findall(r"^Boot HART ISA Extensions +: (.*)$", text, re.M)
    if len(line) != 1:
        raise Broken(f"{len(line)} lines of the firmware about extensions, not 1", text)
    fw = set(line[0].split(","))
    bad += [f"firmware lacks {' '.join(sorted(fw_want - fw))}"] * bool(fw_want - fw)
    bad += [f"firmware has {' '.join(sorted(fw - fw_want))}, which the level has not"] * bool(fw - fw_want)
    hidden = [n for n in isa.Spec().ext if n not in kernel | firmware]
    return bad, (f"compared on every hart: {' '.join(sorted(want))}\ncompared on the boot hart, by the firmware: {' '.join(sorted(fw_want))}\n"
                 f"in the level, but QEMU does not have it: {' '.join(missing)}\n"
                 f"in the level, not compared: {' '.join(n for n in names if n in hidden and n not in missing)}\n"
                 f"not in the level, and nothing here would show it if the hart had it: {' '.join(n for n in hidden if n not in names)}\n"
                 + "".join(f"the kernel does not print {n}: {why}\n" for n, why in UNPRINTED.items()))


def trouble(text):
    """Every line of the kernel's log that should not be there; the first three in full."""
    bad = [m[2] for m in re.finditer(LOG, text, re.M)
           if re.search(TROUBLE, m[2]) or (m[1] is None or int(m[1]) % 8 <= 4) and not re.fullmatch(EXPECTED, m[2])]
    return [f"kernel says: {x[:150]}" for x in bad[:3]] + [f"and {len(bad) - 3} more lines"] * (len(bad) > 3)


def check_isa(spec, level, ramdisk, tools, image):
    text = small(spec, level, ramdisk, tools=tools, image=image)
    if "\nDONE\n" not in text or "] Linux version " not in text:
        raise Broken(f"init did not end or has no kernel log: {text.splitlines()[-3:]}", text)
    bad, log = compare(spec, level, text, image)
    return bad + trouble(text), f"{log}\n{text}"


# typed into the shell -> what must come out
COMMANDS = {"nproc": str(HARTS), "uname -m": "riscv64", ". /etc/os-release; echo $ID $VERSION_ID": "ubuntu 26.04",
            "systemctl is-system-running --wait": "running", "systemctl --failed --plain --no-legend | cut -d' ' -f1 | xargs": "",
            "python3 -c 'print(sum(range(10**6)))'": "499999500000", "echo hello | sha256sum | cut -c1-12": "5891b5b522d5",
            "dmesg -r | grep -c 'Linux version'": "1"}


# login gives up after 60 s, too early on a busy computer; then its session counts as a failed unit. talk() has the limit that matters.
LOGIN = b'[Service]\nExecStartPre=/bin/sed -i "s/^LOGIN_TIMEOUT.*/LOGIN_TIMEOUT 600/" /etc/login.defs\n'


def check_ubuntu(spec, level, ramdisk, tools, image):
    args = ["-m", "2G", "-initrd", image / "initrd", "-drive", f"file={image / 'disk.img'},if=virtio,snapshot=on",
            "-netdev", "user,id=n,restrict=on", "-device", "virtio-net-pci,netdev=n", "-append",
            # Without cloud-init, which waits for a data source, and without snapd and the AppArmor profiles, which take a third
            # of the time. The credentials make agetty log root in on the console.
            "console=ttyS0 loglevel=5 root=LABEL=cloudimg-rootfs rw cloud-init=disabled systemd.show_status=0 "
            "systemd.mask=snapd.service systemd.mask=snapd.seeded.service systemd.mask=snapd.socket systemd.mask=apparmor.service "
            "systemd.set_credential=agetty.autologin:root systemd.set_credential=login.noauth:yes "
            f"systemd.set_credential_binary=systemd.unit-dropin.serial-getty@ttyS0.service:{base64.b64encode(LOGIN).decode()}"]
    script = "".join(f"echo \"<{i}|$({c})>\"; " for i, c in enumerate(COMMANDS))
    # DO''NE: the echo of the typed line must not look like the answer
    steps = [(rb"root@ubuntu:~# ", f"dmesg -n 1; echo; {script}cat /proc/cpuinfo; dmesg -r; journalctl -b -p err --no-pager -o cat | tail -40; echo DO''NE; poweroff -ff\n".encode()),
             (rb"\nDONE\r?\n", b"")]
    text = talk(qemu(spec, level, args, tools=tools, image=image), steps, 600)
    answers = dict(re.findall(r"^<(\d+)\|(.*)>$", text, re.M))
    bad = [f"{c}: {answers.get(str(i))}, not {want}" for i, (c, want) in enumerate(COMMANDS.items()) if answers.get(str(i)) != want]
    more, log = compare(spec, level, text, image)
    return bad + more + trouble(text), f"{log}\n{text}"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--spec", type=pathlib.Path, default=ROOT / "spec/isa.toml")
    ap.add_argument("--tools", type=pathlib.Path, default=TOOLS)
    ap.add_argument("--image", type=pathlib.Path, default=IMAGE)
    ap.add_argument("--only", nargs="*")
    a = ap.parse_args()
    spec = isa.Spec(a.spec)
    jobs = {f"{kind}-{lv}": (f, lv) for kind, f in (("ubuntu", check_ubuntu), ("isa", check_isa)) for lv in isa.LEVELS}
    with tempfile.TemporaryDirectory() as d:
        ramdisk = initrd(pathlib.Path(d), a.tools)

        def one(name):
            f, lv = jobs[name]
            try:
                bad, log = f(spec, lv, ramdisk, a.tools, a.image)
            except (Broken, OSError) as e:
                bad, log = [str(e) if isinstance(e, OSError) else e.args[0]], e.args[1] if isinstance(e, Broken) and len(e.args) > 1 else None
            return status.item(name, "FAIL" if bad else "PASS", reason="; ".join(bad) or None, evidence=log)
        only = a.only or list(jobs)
        with ThreadPoolExecutor(3) as pool:
            items = list(pool.map(one, only)) + [status.item(n, "NOT_RUN", reason="--only") for n in jobs if n not in only]
    return status.write("boot-check", items)


if __name__ == "__main__":
    sys.exit(main())
