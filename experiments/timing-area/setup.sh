#!/bin/bash
# Trial B: installs Yosys, OpenROAD and the ASAP7 platform on x86_64 Ubuntu 24.04, as root (vm.sh create, or Colab).
# Usage: setup.sh DIR      DIR/env.sh then has the paths
set -euo pipefail
D=$1
OSS=https://github.com/YosysHQ/oss-cad-suite-build/releases/download/2026-12-27/oss-cad-suite-linux-x64-20261227.tgz
OSS_SHA=b45d4794c5828ee305d8450d1c86fac694f93e0130c562c0ad964e74eacefd69
OR=https://github.com/The-OpenROAD-Project/OpenROAD/releases/download/26Q4-4911-gb6acd764df/openroad_26Q4-4911-gb6acd764df_amd64.deb
OR_SHA=95ae17bed5599601e8b5212aca6e972682f8b5ddec5188e4d54e089bbff02ffa
ORFS=https://github.com/The-OpenROAD-Project/OpenROAD-flow-scripts
ORFS_COMMIT=ab3f839e9229a2276ae3d50084233c7431d7bd2b

mkdir -p "$D"; cd "$D"
fetch() { curl -sfL --retry 3 -o "$1" "$2"; s=$(sha256sum "$1" | cut -d' ' -f1); echo "$1 $s"; [ "$s" = "$3" ] || { echo "FAIL: $1 is not the pinned file"; exit 1; }; }
fetch oss.tgz "$OSS" "$OSS_SHA" &
fetch or.deb "$OR" "$OR_SHA" &
(git init -q orfs && cd orfs && git remote add origin "$ORFS" && git config core.sparseCheckout true \
  && printf '%s\n' flow/platforms/asap7/ flow/scripts/abc_speed.script > .git/info/sparse-checkout && git fetch -q --depth 1 --filter=blob:none origin "$ORFS_COMMIT" && git checkout -q FETCH_HEAD) &
for j in $(jobs -p); do wait "$j"; done
tar xzf oss.tgz && rm oss.tgz
(apt-get update -qq && apt-get install -y -qq ./or.deb time) > apt.log 2>&1 || { tail -20 apt.log; exit 1; }
echo "export PATH=$D/oss-cad-suite/bin:\$PATH ASAP7=$D/orfs/flow/platforms/asap7" > env.sh
. ./env.sh
yosys -V
openroad -version
test -s "$ASAP7/lef/asap7sc7p5t_28_R_1x_220121a.lef" && test -s "$ASAP7/../../scripts/abc_speed.script" && echo ASAP7
