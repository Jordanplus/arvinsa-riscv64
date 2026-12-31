#!/usr/bin/env python3
"""In the guest, outside the container: the anonymous memory of the agent's container (H5, docs/workloads.md section 4), until SIGTERM.

Reads it every 0.1 s of the guest's time. Prints one line: MEMORY {"base": bytes at the last reading before the harness connected to the
server for the first time, "peak": the most of all readings, "readings", "longest gap": seconds between two of them}
"""
import glob
import json
import signal
import time

STEP = 0.1


def connected():
    """Has anybody a connection to port 8443, that of llm.py?"""
    return any(x[1].endswith(":20FB") and x[3] == "01" for name in ("tcp", "tcp6") for x in map(str.split, open(f"/proc/net/{name}")))


def anon(where="/sys/fs/cgroup/machine.slice"):
    for d in glob.glob(f"{where}/libpod-*.scope"):
        if "conmon" not in d:  # that is podman's own process beside the container; there is one container at a time
            try:
                return int(dict(x.split() for x in open(f"{d}/memory.stat"))["anon"])  # with all cgroups below it
            except OSError:  # it has just ended
                pass


def main():
    stop, base, last, seen, gap, before, asked = [], None, None, [], 0, None, False
    signal.signal(signal.SIGTERM, lambda *_: stop.append(1))
    due = time.monotonic()
    while not stop:
        if not asked and connected():  # before the reading: what is read afterwards may already be of the request
            asked, base = True, last
        now, n = time.monotonic(), anon()
        if n is not None:
            seen.append(n)
            gap = max(gap, now - before) if before else gap
            last, before = n, now
        due = max(due + STEP, time.monotonic())
        time.sleep(due - time.monotonic() if due > time.monotonic() else 0)
    print("MEMORY", json.dumps({"base": base, "peak": max(seen, default=None), "readings": len(seen), "longest gap": round(gap, 3)}), flush=True)


if __name__ == "__main__":
    main()
