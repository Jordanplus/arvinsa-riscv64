#!/bin/bash
# In the guest: run the agent once on a task, in its container.
#   agent.sh replay TASK TAPE    with the recorded answers
#   agent.sh relay TASK URL      to record: URL is that of `llm.py record` on the host
# Phases for the counting plugin (vp/count/share.py): 1 before the container is made, 2 after the harness, 3 after sync.
# UNMARKED=1 leaves them out: for the run that only warms the file cache.
# The last lines are for the caller: STEPS (replay), HARNESS its exit code, CGROUPS container and server.
set -eu
export SYSTEMD_PAGER=cat  # nobody is there to press a key
mode=$1 task=$2 what=$3 here=/opt/agent
mark() { [ -n "${UNMARKED:-}" ] || $here/mark$1; }

state=$(systemctl is-system-running --wait) || { echo "the system is $state"; systemctl --failed --no-legend; exit 1; }
systemctl reset-failed llm 2>/dev/null || true
systemd-run -q --unit=llm python3 $here/llm.py "$mode" "$what" --cert $here/llm.pem --listen 0.0.0.0:8443
from=$(systemctl show -P InvocationID llm)
said() { journalctl -q -o cat _SYSTEMD_INVOCATION_ID="$from"; }
until said | grep -q ready; do systemctl -q is-active llm || { said; exit 1; }; sleep 0.2; done
server=$(stat -c %i /sys/fs/cgroup/system.slice/llm.service)
id=$(mktemp -u)

mark 1
podman run -i --cidfile "$id" --runtime crun --network agent --add-host llm:10.99.0.1 --uidmap 0:100000:65536 --gidmap 0:100000:65536 \
  --memory "$(cat $here/$task/memory)" -e PI_OFFLINE=1 -e PI_CODING_AGENT_DIR=/opt/pi/agent -e NODE_EXTRA_CA_CERTS=/opt/pi/llm.pem -e ANTHROPIC_API_KEY=none \
  "localhost/agent-$task" /opt/pi/bin/node /opt/pi/pi-coding-agent/dist/bundle/cli.js --print --provider anthropic --model claude-sonnet-5-6 \
  < $here/$task/instruction.md > /root/said 2> /root/errors &
until container=$(stat -c %i "/sys/fs/cgroup/machine.slice/libpod-$(cat "$id" 2>/dev/null).scope" 2>/dev/null); do kill -0 $! || break; sleep 0.2; done
code=0; wait $! || code=$?
mark 2
sync
mark 3

systemctl stop llm
journalctl --sync
said | grep "^STEPS" || true
echo "HARNESS $code"
echo "CGROUPS $container $server"
