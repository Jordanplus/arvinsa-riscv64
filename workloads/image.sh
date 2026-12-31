#!/bin/bash
# In the guest, as root, with a network: turn Ubuntu's image into the one that all runs start from. Called by vm.py image.
# /job has: agent/ (this directory's guest programs, a directory for each task: Dockerfile and its files in environment/), names.
set -eu
export DEBIAN_FRONTEND=noninteractive
pi=$1 job=/job o=/opt/pi
systemctl stop unattended-upgrades apt-daily.timer apt-daily-upgrade.timer  # only now: in the runs they are as Ubuntu has them
apt-get update -q > /dev/null
apt-get install -y -q --no-install-recommends nodejs npm podman buildah crun netavark patchelf ca-certificates > /dev/null

# Pi, and Node.js with all its libraries, so that the same program runs in every container, whatever its own C library.
# Of the files, only the header of the program node is changed; the code stays that of the packages.
npm install -g --no-fund --no-audit "@earendil-works/pi-coding-agent@$pi" > /dev/null
mkdir -p $o/bin $o/lib $o/agent
ldd /usr/bin/node | awk '$3 ~ /^\// {print $3} $1 ~ /^\// {print $1}' | sort -u | xargs -I{} cp -L {} $o/lib/
cp /usr/bin/node $o/bin/node
patchelf --set-interpreter $o/lib/ld-linux-riscv64-lp64d.so.1 --force-rpath --set-rpath $o/lib $o/bin/node
cp -a /usr/local/lib/node_modules/@earendil-works/pi-coding-agent $o/
echo '{"providers":{"anthropic":{"baseUrl":"https://llm:8443"}}}' > $o/agent/models.json
# Pi repeats a request when a tool runs for 270 s, to keep the prompt cache of the API warm. When that happens depends on the clock,
# so a replay could not follow the tape.
echo '{"cacheWarming":"off"}' > $o/agent/settings.json
# Ubuntu's Node.js loads a few of its own modules from there
grep -aoE '/usr/share/nodejs/[A-Za-z0-9_./@-]+\.(js|mjs|wasm)' $o/lib/libnode.so.* | sort -u > /tmp/modules

mkdir -p /opt/agent
cp -r $job/agent/. /opt/agent/
# valid at the date of the replays, which vp/count/check.py sets
openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -not_before 20250101000000Z -not_after 20360101000000Z -subj /CN=llm -addext subjectAltName=DNS:llm \
  -keyout /tmp/key.pem -out $o/llm.pem 2> /dev/null
cat $o/llm.pem /tmp/key.pem > /opt/agent/llm.pem
rm /tmp/key.pem

for t in $(cat $job/names); do  # setsid: without a terminal, as in any other place that builds images; packages would ask questions there and wait
  setsid -w buildah build --isolation chroot --network host -t "$t" "/opt/agent/$t/environment" > /tmp/log 2>&1 || { tail -30 /tmp/log; echo "no image for $t"; exit 1; }
  c=$(buildah from "localhost/$t")
  buildah copy -q "$c" $o $o > /dev/null
  while read -r f; do buildah copy -q "$c" "$f" "$f" > /dev/null; done < /tmp/modules
  buildah commit -q "$c" "agent-$t" > /dev/null
  root=$(buildah mount "$c")
  python3 $job/crypto_files.py "$t" "$root" /tmp/crypto
  buildah rm "$c" > /dev/null
  rm -r "/opt/agent/$t/environment"
done
podman network create --disable-dns --subnet 10.99.0.0/24 agent > /dev/null
apt-get clean
rm -rf /root/.npm /var/lib/apt/lists/*
tar cf /dev/vdc -C /tmp crypto
for p in nodejs libssl3t64 podman crun buildah netavark linux-image-riscv64 libc6; do dpkg-query -W -f 'VERSION ${Package} ${Version}\n' $p 2> /dev/null || true; done
podman images --no-trunc --format 'IMAGE {{.Repository}} {{.Digest}} {{.Size}}'
