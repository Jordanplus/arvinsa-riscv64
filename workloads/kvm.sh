#!/bin/bash
# In the guest: the KVM guests of docs/workloads.md section 10. The disk they need is mounted at /kvm.
#   kvm.sh make TASK...      with a network: fill the disk with the VMM and a root file system for each task, which is the container's image
#   kvm.sh replay TASK TAPE  like agent.sh replay, but the harness runs in a virtual machine instead of a container
# Phases as in agent.sh: 1 before the VMM starts, 2 after it has ended, 3 after sync.
# The last lines are for the caller: SEES (harts of the inner Linux that have zawrs, and all), STEPS, HARNESS its exit code, CGROUPS VMM and server.
set -eu
export SYSTEMD_PAGER=cat DEBIAN_FRONTEND=noninteractive
mode=$1 k=/kvm here=/opt/agent
shift

if [ "$mode" = make ]; then
  systemctl stop unattended-upgrades apt-daily.timer apt-daily-upgrade.timer
  apt-get update -q > /dev/null
  apt-get install -y -q --no-install-recommends qemu-system-riscv busybox-static > /dev/null
  mkdir $k/lib
  cp "$(command -v qemu-system-riscv64)" $k/qemu
  ldd $k/qemu | awk '$3 ~ /^\// {print $3} $1 ~ /^\// {print $1}' | sort -u | xargs -I{} cp -L {} $k/lib/
  for p in qemu-system-riscv busybox-static; do dpkg-query -W -f 'VERSION ${Package} ${Version}\n' $p; done
  for t in "$@"; do
    root=$k/tree image=localhost/agent-$t
    cp -a "$(podman image mount "$image")" $root
    podman image unmount "$image" > /dev/null
    cp /usr/bin/busybox $root/busybox
    cp $here/$t/instruction.md $root/instruction.md
    {
      echo '#!/busybox sh'
      echo 'b=/busybox'
      echo '$b mount -t proc proc /proc; $b mount -t sysfs sys /sys; $b mkdir -p /dev/pts /dev/shm'
      echo '$b mount -t devpts pts /dev/pts; $b mount -t tmpfs shm /dev/shm'
      echo '$b ln -s /proc/self/fd /dev/fd; for n in 0:stdin 1:stdout 2:stderr; do $b ln -s /proc/self/fd/${n%:*} /dev/${n#*:}; done'
      echo '$b ip link set lo up; $b ip addr add 10.99.1.2/24 dev eth0; $b ip link set eth0 up; $b hostname agent'
      echo 'echo "127.0.0.1 localhost agent" > /etc/hosts; echo "10.99.1.1 llm" >> /etc/hosts'
      podman image inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$image" | sed -n "s/^\([A-Za-z_][A-Za-z_0-9]*\)=\(.*\)$/export \1='\2'/p"
      echo 'export HOME=/root PI_OFFLINE=1 PI_CODING_AGENT_DIR=/opt/pi/agent NODE_EXTRA_CA_CERTS=/opt/pi/llm.pem ANTHROPIC_API_KEY=none'
      echo "cd '$(podman image inspect -f '{{.Config.WorkingDir}}' "$image")' || cd /"
      echo '/opt/pi/bin/node /opt/pi/pi-coding-agent/dist/bundle/cli.js --print --provider anthropic --model claude-sonnet-5-6 < /instruction.md > /said 2> /errors'
      # what the agent said comes last, and only if it failed: it could look like one of these lines. poweroff -n: without a sync
      echo 'code=$?; echo; echo "SEES $($b grep -c zawrs /proc/cpuinfo) of $($b nproc)"; echo "INNER $code"; [ $code = 0 ] || $b tail -c 3000 /said /errors; $b poweroff -n -f'
    } > $root/init
    chmod 755 $root/init
    truncate -s 8G "$k/$t.img"
    mkfs.ext4 -q -F -d $root "$k/$t.img"
    rm -rf $root
  done
  exit
fi

task=$1 tape=$2
state=$(systemctl is-system-running --wait) || { echo "the system is $state"; systemctl --failed --no-legend; exit 1; }
modprobe kvm
ip tuntap add tap0 mode tap
ip addr add 10.99.1.1/24 dev tap0
ip link set tap0 up
systemd-run -q --unit=llm python3 $here/llm.py replay "$tape" --cert $here/llm.pem --listen 0.0.0.0:8443
from=$(systemctl show -P InvocationID llm)
said() { journalctl -q -o cat _SYSTEMD_INVOCATION_ID="$from"; }
until said | grep -q ready; do systemctl -q is-active llm || { said; exit 1; }; sleep 0.2; done
server=$(stat -c %i /sys/fs/cgroup/system.slice/llm.service)
vmm() {  # $1: more of -machine
  local machine=virt$1
  shift
  "$@" $k/lib/ld-linux-riscv64-lp64d.so.1 --library-path $k/lib $k/qemu -M "$machine" -accel kvm -cpu host -smp 8 -m 2560M -display none -serial stdio -no-reboot \
    -kernel $k/Image -append "console=ttyS0 loglevel=4 root=/dev/vda rw init=/init panic=-1" -drive "file=$k/$task.img,if=none,id=d,format=raw,cache=writeback" -device virtio-blk-device,drive=d \
    -netdev tap,id=n,ifname=tap0,script=no,downscript=no -device virtio-net-device,netdev=n
}
vmm ,dumpdtb=/tmp/all.dtb env > /dev/null
python3 -c 'd = open("/tmp/all.dtb", "rb").read(); open("/tmp/vm.dtb", "wb").write(d.replace(b"zawrs", b"zzzzz"))'  # a name that the kernel does not know
umount $k  # the files that this has read are not to be in the cache
mount /dev/vdc $k

$here/mark1
vmm ,dtb=/tmp/vm.dtb systemd-run -q --unit=vmm --wait -p StandardOutput=file:/root/inner -p StandardError=file:/root/errors &
until vm=$(stat -c %i /sys/fs/cgroup/system.slice/vmm.service 2>/dev/null); do kill -0 $! || break; sleep 0.2; done
code=0; wait $! || code=$?
$here/mark2
sync
$here/mark3

systemctl stop llm
journalctl --sync
tr -d '\r' < /root/inner > /root/inner.text
grep -a -m1 '^SEES ' /root/inner.text || true
said | grep "^STEPS" || true
[ $code = 0 ] && code=$(sed -n '/^INNER /{s///p;q;}' /root/inner.text)
[ "$code" = 0 ] || tail -n 60 /root/inner.text
echo "HARNESS $code"
echo "CGROUPS $vm $server"
