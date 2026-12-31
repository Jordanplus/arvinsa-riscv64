#!/bin/bash
# Trial B on this Mac (D40'): OpenROAD has only x86_64 Linux binaries, so they run through Rosetta in a lima VM of their own.
# vm.sh create          makes the VM arvinsa-trial-b with an x86_64 Ubuntu 24.04 in /srv/x86 and the tools in /content/tools there
# vm.sh run FILE N      copies rtl/ (of check.py DIR, as ./rtl) and the scripts, then runs the lines "NAME TOP PERIOD UTIL params..." of FILE, N at a time
# vm.sh fetch DIR       copies the finished runs to DIR/out
# vm.sh sh 'command'    a command in /content/trialb there
set -euo pipefail
cd "$(dirname "$0")"
VM=arvinsa-trial-b
root() { limactl shell --workdir=/ $VM sudo "$@"; }
x86() { printf 'cd /content/trialb\n%s\n' "$1" | root x86 bash -s; }
case $1 in
  create)
    limactl create --tty=false --name=$VM --vm-type=vz --rosetta --cpus=8 --memory=24 --disk=80 --mount-none --containerd=none template:ubuntu-24.04
    limactl start --tty=false $VM
    root bash -s <<'V'
set -euo pipefail
F=ubuntu-base-24.04.5-base-amd64.tar.gz
cd /srv; mkdir -p x86
fallocate -l 16G swap; chmod 600 swap; mkswap -q swap; echo '/srv/swap none swap sw 0 0' >> /etc/fstab; swapon -a   # linking gem5 takes 9 GB
curl -sfLO https://cdimage.ubuntu.com/ubuntu-base/releases/24.04/release/$F
echo "e77b6f10c2590cef872b33ee9f635a0e3fd1f57fb074c0e52b5c7f56147a0c86  $F" | sha256sum -c
tar xzf $F -C x86; cp /etc/resolv.conf x86/etc/; mkdir -p x86/content/trialb
cat > /usr/local/bin/x86 <<'X'
#!/bin/bash
R=/srv/x86   # the mounts are gone after a restart of the VM
mountpoint -q $R/proc || { mount -t proc proc $R/proc; mount --rbind /dev $R/dev; mount -t sysfs sys $R/sys; }
exec chroot $R /usr/bin/env -i HOME=/root PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin LANG=C.UTF-8 DEBIAN_FRONTEND=noninteractive "$@"
X
chmod +x /usr/local/bin/x86
x86 bash -c 'apt-get update -qq && apt-get install -y -qq curl git python3 ca-certificates' > base.log 2>&1 || { tail -20 base.log; exit 1; }
V
    COPYFILE_DISABLE=1 tar czf - setup.sh | root tar xzf - -C /srv/x86/content/trialb 2>/dev/null
    x86 'bash setup.sh /content/tools' ;;
  run)
    cp "$2" jobs.txt; COPYFILE_DISABLE=1 tar czf - jobs.txt queue.sh run.sh flow.tcl rtl | root tar xzf - -C /srv/x86/content/trialb 2>/dev/null; rm jobs.txt
    x86 "bash queue.sh jobs.txt $3" ;;
  fetch)
    mkdir -p "$2"
    x86 'gzip -kf out/*/function.v; tar cf - out/*/{synth.log,synth.ys,synth.out,abc.script,flow.log,function.log,function.v.gz,wires.csv}' | tar xf - -C "$2" ;;
  sh) x86 "$2" ;;
esac
