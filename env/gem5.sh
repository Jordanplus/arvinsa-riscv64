#!/bin/bash
# P2-T: builds upstream gem5 or XS-GEM5 from source on Ubuntu 24.04, as root (the VM of trial B, or Colab) and runs its own demo program.
# Neither project publishes simulator binaries. Usage: gem5.sh gem5|xs-gem5 DIR      prints PASS or FAIL as the last line
set -euo pipefail
export PATH=/usr/bin:/bin DEBIAN_FRONTEND=noninteractive   # not the Python of Colab in /usr/local: scons and gem5 have to use the same one
D=$2/$1
case $1 in
  gem5)    URL=https://github.com/gem5/gem5          COMMIT=fed0e07e930fecf1e73dce94dd44e69a5bf70c46   # v26.0.0.0
           WANT='Hello world!' OPTS='' ;;
  xs-gem5) URL=https://github.com/OpenXiangShan/GEM5 COMMIT=08848bfa53e42ed72404ea34073a26e492348056
           WANT='Hello, XiangShan!' OPTS=--gold-linker ;;
esac
DRAMSIM3=29817593b3389f1337235d63cac515024ab8fd6e
DEMO=af4f593700ed3b871e722d501d360ec55f412b3d   # of OpenXiangShan/ready-to-run, named in the README of XS-GEM5

get() { git init -q "$1"; git -C "$1" fetch -q --depth 1 "$2" "$3"; git -C "$1" checkout -q FETCH_HEAD; }
(apt-get update -qq && apt-get install -y -qq build-essential git m4 scons cmake zlib1g-dev libprotobuf-dev protobuf-compiler \
  libprotoc-dev libgoogle-perftools-dev python3-dev libboost-all-dev pkg-config libsqlite3-dev zstd libzstd-dev time) > "$2/apt.log" 2>&1 \
  || { tail -20 "$2/apt.log"; echo "FAIL packages"; exit 1; }
test -d "$D" || get "$D" "$URL" "$COMMIT"
cd "$D"
if [ "$1" = xs-gem5 ]; then
  test -d ext/dramsim3/DRAMsim3 || get ext/dramsim3/DRAMsim3 https://github.com/umd-memsys/DRAMsim3 "$DRAMSIM3"
  cmake -S ext/dramsim3/DRAMsim3 -B ext/dramsim3/DRAMsim3/build -DCMAKE_POLICY_VERSION_MINIMUM=3.5 > dramsim3.log 2>&1
  cmake --build ext/dramsim3/DRAMsim3/build --target dramsim3 -j"$(nproc)" >> dramsim3.log 2>&1
  mkdir -p ready-to-run
  curl -sfL --retry 3 -o ready-to-run/linux.bin "https://raw.githubusercontent.com/OpenXiangShan/ready-to-run/$DEMO/linux.bin"
fi
/usr/bin/time -f "TIME %e s, %M KB" scons build/RISCV/gem5.opt $OPTS -j"$(nproc)" < /dev/null > build.log 2>&1 || { tail -20 build.log; echo "FAIL build"; exit 1; }
tail -1 build.log

# the demo has to print its greeting; the same check on a run without a program has to fail
demo() {
  rm -rf m5out; mkdir m5out
  if [ -f ready-to-run/linux.bin ]; then
    build/RISCV/gem5.opt configs/example/kmhv3.py --raw-cpt --generic-rv-cpt="$1" --disable-difftest > m5out/run.log 2>&1 || true
  else
    sed "s#tests/test-progs/hello/bin/riscv/linux/hello#$1#; s#\"../../../\"#\"..\"#" configs/learning_gem5/part1/simple-riscv.py > m5out/demo.py
    build/RISCV/gem5.opt m5out/demo.py > m5out/run.log 2>&1 || true
  fi
  grep -rqF "$WANT" m5out
}
PROGRAM=tests/test-progs/hello/bin/riscv/linux/hello; [ "$1" = gem5 ] || PROGRAM=ready-to-run/linux.bin
if demo no-such-program; then echo "FAIL the check accepts a run without a program"; exit 1; fi
demo "$PROGRAM" || { tail -20 m5out/run.log; echo "FAIL demo"; exit 1; }
grep -rhF "$WANT" m5out | head -1
echo "PASS $1 $COMMIT"
