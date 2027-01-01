#!/usr/bin/env python3
"""The virtual machine of the P1 loads: make its image, record a task, replay it under the counting plugin (docs/workloads.md).

  vm.py image TASKS            TASKS: a checkout of the task set of tasks.toml at its commit. Makes .tools/workloads/agent.qcow2
                               and writes what is in it to workloads/image.json, with the time at which all runs start: later than
                               any file in the image, or make would build again what is built
  vm.py record TASK TAPE --cap USD   costs money: asks the API, with the key in ANTHROPIC_API_KEY. The guest reaches `llm.py record`
                               on this computer and nothing else
  vm.py replay TASK TAPE OUT [--seed N] [--level L] [--control C]   the network leads nowhere. OUT/verdict is written before any
                               count is read; if it is not "valid" there is no OUT/shares.json. The controls of docs/workloads.md:
                               warm    the task twice in one boot, only the second time is counted (D21)
                               pause   `pause` does not wait, so waiting for a lock costs instructions (D20)
                               memory  memory.py reads the memory of the container meanwhile (H5); its counts are not for use
                               kvm     in a virtual machine instead of a container (section 10)
  vm.py kvm-disk               makes .tools/workloads/kvm.qcow2 for that, and writes what is in it to workloads/kvm.json
"""
import argparse
import base64
import datetime
import hashlib
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tarfile
import time
import tomllib

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(ROOT / d) for d in ("flow", "spec", "vp/boot", "vp/count", "workloads")]
import boot  # noqa: E402
import btf  # noqa: E402
import check  # noqa: E402
import functions as crypto  # noqa: E402
import isa  # noqa: E402
import llm  # noqa: E402
import share  # noqa: E402

STORE = ROOT / ".tools/workloads"
IMAGE, FUNCTIONS, KVM = STORE / "agent.qcow2", STORE / "functions", STORE / "kvm.qcow2"
LIST = HERE / "tasks.toml"
MEMORY = "8G"
# A card that leads nowhere: without any, systemd-networkd-wait-online fails and the system never gets to "running"
CARD, NOWHERE = ["-device", "virtio-net-pci,netdev=n"], "user,id=n,restrict=on,ipv6=off"
GUEST = ("agent.sh", "llm.py")  # of this directory, in the image
PORT = 8477  # of `llm.py record` on this computer
UNTRIGGERED = ",sdtrig=false,debug=false,num-triggers=0"  # vp/README.md: triggers hang under icount


# of the kernel, for Ubuntu with a root shell on the console
APPEND = ("console=ttyS0 loglevel=5 root=LABEL=cloudimg-rootfs rw cloud-init=disabled systemd.show_status=0 "
          "systemd.mask=snapd.service systemd.mask=snapd.seeded.service systemd.mask=snapd.socket "
          "systemd.set_credential=agetty.autologin:root systemd.set_credential=login.noauth:yes "
          f"systemd.set_credential_binary=systemd.unit-dropin.serial-getty@ttyS0.service:{base64.b64encode(boot.LOGIN).decode()}")


def typed(line):
    """The steps of boot.talk() that type a line into that shell and wait for its end"""
    return [(rb"root@ubuntu:~# ", f"dmesg -n 1; {line}; echo; echo DO''NE; poweroff -ff\n".encode()), (rb"\nDONE\r?\n", b"")]


def plain(text):
    """Without what is for the terminal"""
    return re.sub(r"\x1b(\[[?\d;]*[a-zA-Z]|\][^\x07\x1b]*(\x07|\x1b\\))", "", text)


def run(level, args, line, limit, console, harts=boot.HARTS, cpu=""):
    """Boot Ubuntu, type the line into the root shell of the console, and return what came out. The file `console` has it while it runs."""
    cmd = boot.qemu(isa.Spec(), level, ["-m", MEMORY, "-initrd", boot.IMAGE / "initrd", *args, "-append", APPEND], harts=harts)
    cmd[cmd.index("-cpu") + 1] += cpu
    at = cmd.index("-serial")
    cmd[at:at + 2] = ["-chardev", f"stdio,id=console,signal=off,logfile={console}", "-serial", "chardev:console"]
    return plain(boot.talk(cmd, typed(line), limit))


def pack(out, entries):
    def nobody(i):  # the name of the user of this computer is nothing for the guest
        i.uid = i.gid = 0
        i.uname = i.gname = "root"
        return i
    with tarfile.open(out, "w") as t:
        for path, name in entries:
            t.add(path, name, filter=nobody)
    return ["-drive", f"file={out},if=virtio,format=raw,readonly=on"]


def sha256(path):
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def functions(files, packages, out):
    """The list for H6b, from the libraries that are in the containers. Marks each of the files: is it in the list?"""
    where = STORE / "symbols"
    shutil.rmtree(where, ignore_errors=True)
    where.mkdir()
    for url, want in packages.items():
        deb = where / "package"
        subprocess.run(["curl", "-fsSL", "-o", deb, url], check=True)
        got = hashlib.sha256(deb.read_bytes()).hexdigest()
        if got != want:
            sys.exit(f"{url}: sha256 {got}, not {want}")
        inner = subprocess.run(["tar", "xOf", deb, "data.tar*"], capture_output=True, check=True).stdout
        subprocess.run(["tar", "xf", "-", "-C", where], input=inner, check=True)
    pairs = set()
    for f in files:
        f["in the list"] = pathlib.Path(f["path"]).name.startswith(("libcrypto.so", "libnettle.so"))
        if f["in the list"]:
            lib = STORE / "crypto" / f["sha256"]
            f["build id"] = build = crypto.build(lib)[0]
            symbols = where / f"usr/lib/debug/.build-id/{build[:2]}/{build[2:]}.debug"
            if not symbols.exists():
                sys.exit(f"{f['path']} of {f['task']}: no symbols for build {build} in {LIST}")
            pairs.add(f"{lib}={symbols}")
    subprocess.run([sys.executable, ROOT / "vp/count/functions.py", out, "--", *sorted(pairs)], check=True, stdout=subprocess.DEVNULL)


def make(tasks):
    want = tomllib.loads(LIST.read_text())
    commit = subprocess.run(["git", "-C", tasks, "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    if commit != want["source"]["commit"]:
        sys.exit(f"{tasks} is at {commit}, not {want['source']['commit']}")
    work = STORE / "make"
    shutil.rmtree(work, ignore_errors=True)
    agent = work / "job/agent"
    agent.mkdir(parents=True)
    for f in GUEST:
        shutil.copy(HERE / f, agent)
    for n in (1, 2, 3):
        subprocess.run([boot.TOOLS / boot.check_spec.GCC, "-march=rv64i", "-mabi=lp64", "-nostdlib", "-static", f"-DN={n}", HERE / "mark.S", "-o", agent / f"mark{n}"], check=True)
    for f in ("image.sh", "crypto_files.py"):
        shutil.copy(HERE / f, work / "job")
    (work / "job/names").write_text("".join(f"{t}\n" for t in want["task"]))
    for t, how in want["task"].items():
        shutil.copytree(tasks / "tasks" / t / "environment", agent / t / "environment")
        shutil.copy(tasks / "tasks" / t / "instruction.md", agent / t)
        (agent / t / "memory").write_text(f"{tomllib.loads((tasks / 'tasks' / t / 'task.toml').read_text())['environment']['memory_mb']}m\n")
        if "base" in how:
            d = agent / t / "environment/Dockerfile"
            text, n = re.subn(r"^FROM \S+", f"FROM {how['base']}", d.read_text(), flags=re.M)
            if n != 1:
                sys.exit(f"{t}: {n} lines FROM, not 1")
            d.write_text(text)
    disk, back = work / "disk.qcow2", work / "out.tar"
    img = boot.TOOLS / "qemu/bin/qemu-img"
    subprocess.run([img, "create", "-q", "-f", "qcow2", "-F", "qcow2", "-b", (boot.IMAGE / "disk.img").resolve(), disk, "40G"], check=True)
    with open(back, "wb") as f:
        f.truncate(256 << 20)
    text = run("server", ["-drive", f"file={disk},if=virtio", *pack(work / "in.tar", [(work / "job", "job")]), "-drive", f"file={back},if=virtio,format=raw",
                          "-netdev", "user,id=n", *CARD],
               f"growpart /dev/vda 1 > /dev/null; resize2fs /dev/vda1 2> /dev/null; tar xf /dev/vdb -C / --no-same-owner; "
               f"bash /job/image.sh {want['harness']['pi']} && echo MA''DE; rm -rf /job /tmp/*; sync", 6 * 3600, STORE / "console", harts=6)
    (work / "log").write_text(text)
    if "\nMADE\n" not in text:
        sys.exit(f"image.sh failed, see {work / 'log'}: {text[-1500:]}")
    with tarfile.open(back) as t:
        t.extractall(STORE, filter="data")  # crypto/<hash>
    subprocess.run([img, "convert", "-O", "qcow2", disk, work / "agent.qcow2"], check=True)
    lines = {k: [x.split() for x in re.findall(rf"^{k} (.*)$", text, re.M)] for k in ("VERSION", "IMAGE", "CRYPTO", "LOOKED")}
    files = [dict(zip(("task", "path", "sha256", "kinds"), x)) for x in lines["CRYPTO"]]
    functions(files, want.pop("symbols"), work / "functions")
    for f in (IMAGE, FUNCTIONS):  # only now, when everything is there
        os.replace(work / f.name, f)
    (HERE / "image.json").write_text(json.dumps({
        "clock": (datetime.datetime.now(datetime.UTC) + datetime.timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%S"),
        "sha256": {f.name: sha256(f) for f in (IMAGE, FUNCTIONS, *(HERE / g for g in GUEST))}, "tasks.toml": want,
        "packages": dict(lines["VERSION"]), "images": {n: [digest, " ".join(size)] for n, digest, *size in lines["IMAGE"]},
        "ELF files looked at": {n: int(k) for n, k, *_ in lines["LOOKED"]},
        "files with AES or SHA-2 of their own": files}, indent=1) + "\n")
    shutil.rmtree(work)
    print(f"{IMAGE}, {HERE / 'image.json'}")


def same_image(task):
    """What image.json says, after a look at whether it is about the present files."""
    have, want = json.loads((HERE / "image.json").read_text()), tomllib.loads(LIST.read_text())
    want.pop("symbols")
    for f in (IMAGE, FUNCTIONS, *(HERE / g for g in GUEST)):
        if sha256(f) != have["sha256"][f.name]:
            sys.exit(f"{f} is not the one of workloads/image.json")
    if have["tasks.toml"] != want or task not in want["task"]:
        sys.exit(f"the image is not the one of {LIST}, or has no task {task}")
    return have


def record(task, tape, cap, api):
    if tape.exists():
        sys.exit(f"{tape} exists")
    if "ANTHROPIC_API_KEY" not in os.environ:
        sys.exit("no ANTHROPIC_API_KEY")
    image = same_image(task)
    tape.with_name(tape.name + ".json").write_text(json.dumps({"task": task, "clock": image["clock"], "sha256": image["sha256"]}, indent=1) + "\n")
    spent = tape.with_name(tape.name + ".cost")
    with open(spent, "w") as f:
        server = subprocess.Popen([sys.executable, HERE / "llm.py", "record", tape, "--cap", str(cap), "--api", api, "--listen", f"127.0.0.1:{PORT}"], stdout=f, stderr=f)
    os.environ.pop("ANTHROPIC_API_KEY")  # QEMU does not get it
    while "ready\n" not in spent.read_text():
        if server.poll() is not None:
            sys.exit(f"llm.py record does not start: {spent.read_text()}")
        time.sleep(0.1)
    broken = False
    try:
        text = run("server", ["-drive", f"file={IMAGE},if=virtio,snapshot=on", "-netdev", f"{NOWHERE},guestfwd=tcp:10.0.2.100:80-cmd:/usr/bin/nc 127.0.0.1 {PORT}", *CARD,
                              "-rtc", f"base={image['clock']}"], f"bash /opt/agent/agent.sh relay {task} http://10.0.2.100; echo; cat /root/said /root/errors", 12 * 3600, tape.with_name(tape.name + ".console"))
    except boot.Broken as e:
        text, broken = f"{e.args[1]}\nBROKEN {e.args[0]}\n", True
    finally:
        server.terminate()
        server.wait()
    tape.with_name(tape.name + ".log").write_text(text)
    print(text[-1500:], spent.read_text()[-500:], sep="\n")
    if re.findall(r"^HARNESS (.*)$", text, re.M) != ["0"] or broken or re.search("^BROKEN ", spent.read_text(), re.M):
        sys.exit(f"not a complete recording: {tape}")


CONTROLS = {  # name: (added to -cpu, command in the guest around the replay). Each line that begins with a word in capitals is for judge()
    None: ("", "{}"),
    "warm": ("", "UNMARKED=1 {0}; {0}"),
    "pause": (",zihintpause=false", "echo PAUSE $(grep -c zihintpause /proc/cpuinfo); {}"),
    "memory": ("", "python3 /root/memory.py & {}; kill %1; wait"),
    "kvm": ("", None),
}


def command(task, control):
    """What replay() types in the guest"""
    if control == "kvm":
        return f"tar xf /dev/vdb -C /; mkdir /kvm; mount /dev/vdc /kvm; bash /root/kvm.sh replay {task} /root/tape; echo; cat /root/errors"
    return f"tar xf /dev/vdb -C /; {CONTROLS[control][1].format(f'bash /opt/agent/agent.sh replay {task} /root/tape')}; echo; cat /root/errors"


def judge(text, control):
    """(is the run valid?, what the guest said) from the output of the guest, before any count is read"""
    said = {k: re.findall(rf"^{k} (.*)$", text, re.M) for k in ("STEPS", "HARNESS", "CGROUPS", "BROKEN", "PAUSE", "MEMORY", "SEES")}
    times = 2 if control == "warm" else 1
    good = [len(v) for v in said.values()] == [times, times, times, 0, control == "pause", control == "memory", control == "kvm"]
    good = good and all(re.fullmatch(r"\d+ \d+", x) for x in said["CGROUPS"]) and all(x.startswith("same: ") for x in said["STEPS"]) and set(said["HARNESS"]) == {"0"}
    good = good and said["PAUSE"] in ([], ["0"]) and all(json.loads(x)["base"] for x in said["MEMORY"]) and said["SEES"] in ([], ["0 of 8"])
    return bool(good), {k: v for k, v in said.items() if v or k not in ("PAUSE", "MEMORY", "SEES")}


def kvm_disk():
    image, names = json.loads((HERE / "image.json").read_text()), list(tomllib.loads(LIST.read_text())["task"])
    same_image(names[0])
    new, tar = KVM.with_suffix(".new"), STORE / "kvm.tar"
    new.unlink(missing_ok=True)
    subprocess.run([boot.TOOLS / "qemu/bin/qemu-img", "create", "-q", "-f", "qcow2", new, "60G"], check=True)
    text = run("server", ["-drive", f"file={IMAGE},if=virtio,snapshot=on", *pack(tar, [(HERE / "kvm.sh", "root/kvm.sh"), (boot.IMAGE / "Image", "root/Image")]),
                          "-drive", f"file={new},if=virtio", "-netdev", "user,id=n", *CARD, "-rtc", f"base={image['clock']}"],
               f"mkfs.ext4 -q /dev/vdc; mkdir /kvm; mount /dev/vdc /kvm; tar xf /dev/vdb -C /; cp /root/Image /kvm/; bash /root/kvm.sh make {' '.join(names)} && echo MA''DE; umount /kvm",
               3600, STORE / "console", harts=4)
    tar.unlink()
    if "\nMADE\n" not in text:
        sys.exit(f"kvm.sh failed: {text[-1500:]}")
    os.replace(new, KVM)
    (HERE / "kvm.json").write_text(json.dumps({"sha256": {"kvm.qcow2": sha256(KVM), "kvm.sh": sha256(HERE / "kvm.sh"), "agent.qcow2": image["sha256"]["agent.qcow2"]},
                                               "packages": dict(x.split() for x in re.findall("^VERSION (.*)$", text, re.M))}, indent=1) + "\n")


def replay(task, tape, out, seed, level, control):
    image, made = same_image(task), json.loads(tape.with_name(tape.name + ".json").read_text())
    if made != {"task": task, "clock": image["clock"], "sha256": image["sha256"]}:
        sys.exit(f"{tape} was recorded with another task or image")
    kvm = json.loads((HERE / "kvm.json").read_text())["sha256"] if control == "kvm" else {}
    if kvm and kvm != {"kvm.qcow2": sha256(KVM), "kvm.sh": sha256(HERE / "kvm.sh"), "agent.qcow2": sha256(IMAGE)}:
        sys.exit(f"{KVM} or kvm.sh is not the one of workloads/kvm.json")
    out.mkdir(parents=True)
    run_json = {**made, "seed": seed, "level": level, "tape": sha256(tape), "count.c": sha256(ROOT / "vp/count/count.c")}
    (out / "run.json").write_text(json.dumps({**run_json, **({"control": control} if control else {}), **({"kvm": kvm} if kvm else {})}, indent=1) + "\n")  # spread.py takes no run with this
    offsets = btf.offsets((boot.IMAGE / "Image").read_bytes(), check.FIELDS)
    count = check.arguments(check.plugin(out / "count.lib"), out / "count", offsets, FUNCTIONS)
    count[count.index("-rtc") + 1] = f"base={image['clock']},clock=vm"
    files = [(tape, "root/tape")] + [(HERE / "memory.py", "root/memory.py")] * (control == "memory") + [(HERE / "kvm.sh", "root/kvm.sh")] * (control == "kvm")
    try:
        text = run(level, ["-seed", str(seed), *count,
                           "-drive", f"file={IMAGE},if=virtio,snapshot=on", *pack(out / "in.tar", files),
                           *["-drive", f"file={KVM},if=virtio,snapshot=on"] * (control == "kvm"), "-netdev", NOWHERE, *CARD],
                   command(task, control), (24 if control == "warm" else 12) * 3600, out / "console", cpu=UNTRIGGERED + CONTROLS[control][0])
    except boot.Broken as e:
        text = f"{e.args[1]}\nBROKEN {e.args[0]}\n"
    finally:
        (out / "in.tar").unlink()  # has the tape, which stays out of git
    (out / "log").write_text(text)
    good, said = judge(text, control)
    (out / "verdict").write_text(f"{'valid' if good else 'void'}: {said}\n")
    print(f"{'valid' if good else 'void'}: { {k: v for k, v in said.items() if k != 'MEMORY'} }")
    if good:
        try:
            got = share.shares(*share.read(out / "count"), *map(int, said["CGROUPS"][-1].split()))
        except (share.Void, ValueError) as e:  # ValueError: a file that ends in the middle
            (out / "verdict").write_text(f"void: {type(e).__name__}: {e}\n")
            sys.exit(f"void: {type(e).__name__}: {e}")
        (out / "shares.json").write_text(json.dumps(got, indent=1) + "\n")
    return 0 if good else 1


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    s = p.add_subparsers(dest="what", required=True)
    for name, *names in (("image", "tasks"), ("kvm-disk",), ("record", "task", "tape"), ("replay", "task", "tape", "out")):
        q = s.add_parser(name)
        for n in names:
            q.add_argument(n, type=str if n == "task" else pathlib.Path)
        if name == "record":
            q.add_argument("--cap", type=float, required=True)
            q.add_argument("--api", default=llm.API, help="for tests, which cost nothing")
        if name == "replay":
            q.add_argument("--seed", type=int, default=1)
            q.add_argument("--level", default="server", choices=isa.LEVELS)
            q.add_argument("--control", choices=[c for c in CONTROLS if c])
    a = vars(p.parse_args())
    sys.exit({"image": make, "kvm-disk": kvm_disk, "record": record, "replay": replay}[a.pop("what")](**a))
