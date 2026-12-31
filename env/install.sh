#!/bin/bash
# Install the pinned tools into .tools/ (nothing outside the repo is changed).
# Usage: env/install.sh qemu|spike|sail|gcc|gcc-arm|image|linux-headers|qbox|open-npu|qwen3      JOBS=<n> (default 4)
# Every download is checked against env/versions.mk before it is used. A tool is built in
# .tools/build and replaces .tools/<tool> only after the whole build succeeded. Except qbox and open-npu:
# they are used from their source tree, whose absolute path is in the build, so they are built in place.
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
T=$ROOT/.tools
JOBS=${JOBS:-4}
mkdir -p "$T/cache" "$T/build"

pin() {
  local v
  v=$(sed -n "s/^$1 = //p" "$ROOT/env/versions.mk")
  [ -n "$v" ] || { echo "FAIL: $1 is not set in env/versions.mk" >&2; exit 1; }
  echo "$v"
}

fetch() { # url sha256 -> path of the verified file
  local f=$T/cache/${1##*/}
  [ -f "$f" ] || { curl -fsSL --retry 3 -o "$f.part" "$1" && mv "$f.part" "$f"; }
  if ! echo "$2  $f" | shasum -a 256 -c - > /dev/null 2>&1; then
    echo "FAIL: sha256 of $1 is $(shasum -a 256 "$f" | cut -d' ' -f1), expected $2" >&2
    rm -f "$f"
    exit 1
  fi
  echo "$f"
}

patches() { # directory in env/, pin -> hash of the patches in it
  local p
  p=$(cat "$ROOT/env/$1"/*.patch | shasum -a 256 | cut -c1-12)
  [ "$p" = "$(pin "$2")" ] || { echo "FAIL: env/$1/*.patch is $p, expected $(pin "$2")" >&2; exit 1; }
  echo "$p"
}

apply() { # directory in env/, source tree
  step patch bash -c "cd '$2' && for f in '$ROOT/env/$1'/*.patch; do patch -p1 -F0 --batch < \"\$f\" || exit 1; done"
}

clone() { # url commit dir [no-submodules]: the commit id verifies the content
  git init -q "$3"
  step "fetch-${3##*/}" git -C "$3" fetch -q --depth 1 "$1" "$2"
  git -C "$3" checkout -q "$2"
  [ -n "${4:-}" ] || step "submodules-${3##*/}" git -C "$3" submodule update --init --recursive --depth 1
}

step() { # name command...: output to a log, shown only on failure
  local n=$1; shift
  echo "== $TOOL: $n ($(date +%H:%M:%S))"
  "$@" > "$W/$n.log" 2>&1 || { tail -25 "$W/$n.log"; echo "FAIL: $TOOL $n (log: $W/$n.log)"; exit 1; }
}

install_sail() {
  local v f a
  v=$(pin SAIL_VERSION)
  case $(uname -sm) in
    "Darwin arm64") a=Mac-arm64 ;;
    *) echo "FAIL: no pinned Sail file for $(uname -sm)"; exit 1 ;;
  esac
  f=$(fetch "https://github.com/riscv/sail-riscv/releases/download/$v/sail-riscv-$a.tar.gz" "$(pin SAIL_MAC_ARM64_SHA256)")
  mkdir "$W/out"
  step unpack tar xf "$f" -C "$W/out" --strip-components 1
}

install_spike() {
  local c p
  c=$(pin SPIKE_COMMIT)
  p=$(patches spike SPIKE_PATCHES)
  clone https://github.com/riscv-software-src/riscv-isa-sim "$c" "$W/src"
  apply spike "$W/src"
  mkdir "$W/obj"; cd "$W/obj"
  step configure ../src/configure --prefix="$T/spike" --without-boost --without-boost-asio --without-boost-regex
  step build make -j"$JOBS"
  step install make install DESTDIR="$W/dest"
  mv "$W/dest$T/spike" "$W/out"
  git -C "$W/src" rev-parse HEAD > "$W/out/COMMIT"
  echo "$p" > "$W/out/PATCHES"
}

install_qemu() {
  local v s q p meson
  v=$(pin QEMU_VERSION); s=$(pin LIBSLIRP_COMMIT)
  p=$(patches qemu QEMU_PATCHES)
  q=$(fetch "https://download.qemu.org/qemu-$v.tar.xz" "$(pin QEMU_SHA256)")
  step unpack tar xf "$q" -C "$W"
  apply qemu "$W/qemu-$v"
  clone https://gitlab.freedesktop.org/slirp/libslirp "$s" "$W/libslirp"
  # libslirp (guest network), static, built with the meson that QEMU ships.
  meson=$(ls "$W/qemu-$v"/python/wheels/meson-*.whl)
  export PYTHONPATH=$meson
  step slirp-setup python3 -m mesonbuild.mesonmain setup "$W/slirp" "$W/libslirp" --prefix "$W/slirp-out" \
    --libdir lib -Ddefault_library=static --buildtype release
  step slirp-build ninja -C "$W/slirp" -j"$JOBS" install
  unset PYTHONPATH
  mkdir "$W/obj"; cd "$W/obj"
  export PKG_CONFIG_PATH=$W/slirp-out/lib/pkgconfig
  step configure "$W/qemu-$v/configure" --prefix="$T/qemu" --target-list=riscv64-softmmu --with-pkgversion="patches $p" --enable-plugins \
    --enable-slirp --disable-docs --disable-werror --disable-guest-agent --disable-cocoa --disable-gtk --disable-sdl \
    --disable-vnc --disable-png --disable-pixman --disable-gnutls --disable-gcrypt --disable-nettle --disable-libssh --disable-libusb --disable-zstd --disable-gio
  step build ninja -j"$JOBS"
  step install env DESTDIR="$W/dest" ninja install
  mv "$W/dest$T/qemu" "$W/out"
  git -C "$W/libslirp" rev-parse HEAD > "$W/out/LIBSLIRP_COMMIT"
}

install_gcc() { build_gcc riscv64-elf RISCV_ELF --with-arch=rv64gc --with-abi=lp64d --with-cmodel=medany; }
install_gcc-arm() { build_gcc aarch64-elf AARCH64_ELF; } # firmware of open-npu

build_gcc() { # target, prefix of its pins, options of gcc. C only, no libc: bare-metal tests
  local v b g bu t=$1 P=$T/$1-gcc
  v=$(pin "$2_GCC_VERSION"); b=$(pin "$2_BINUTILS_VERSION"); shift 2
  b=${b%.20??????} # the 2.47 release reports its date, the file name does not have it
  g=$(fetch "https://ftp.gnu.org/gnu/gcc/gcc-$v/gcc-$v.tar.xz" "$(pin GCC_SHA256)")
  bu=$(fetch "https://ftp.gnu.org/gnu/binutils/binutils-$b.tar.bz2" "$(pin BINUTILS_SHA256)")
  step unpack bash -c "tar xf '$g' -C '$W' && tar xf '$bu' -C '$W'"
  # gmp, mpfr, mpc: versions and sha512 are part of the verified GCC tarball.
  step prerequisites bash -c "cd '$W/gcc-$v' && ./contrib/download_prerequisites --no-isl --sha512"
  mkdir "$W/obj-b" "$W/obj-g"
  cd "$W/obj-b"
  step binutils-configure "$W/binutils-$b/configure" --target="$t" --prefix="$P" --disable-nls --disable-werror \
    --disable-gdb --with-system-zlib --without-zstd
  step binutils-build make -j"$JOBS" MAKEINFO=true
  step binutils-install make install MAKEINFO=true DESTDIR="$W/dest"
  export PATH=$W/dest$P/bin:$PATH
  cd "$W/obj-g"
  step gcc-configure "$W/gcc-$v/configure" --target="$t" --prefix="$P" --enable-languages=c --without-headers \
    --disable-nls --disable-shared --disable-threads --disable-libssp --disable-libquadmath --disable-multilib \
    "$@" --with-system-zlib --without-zstd --without-isl
  step gcc-build make -j"$JOBS" MAKEINFO=true all-gcc all-target-libgcc
  step gcc-install make install-gcc install-target-libgcc MAKEINFO=true DESTDIR="$W/dest"
  mv "$W/dest$P" "$W/out"
}

install_image() { # Ubuntu for riscv64: kernel, initrd, disk, module kvm
  local v u k i d m
  v=$(pin RISCV_IMAGE)
  u=https://cloud-images.ubuntu.com/releases/resolute/release-$v
  k=$(fetch "$u/unpacked/ubuntu-26.04-server-cloudimg-riscv64-vmlinuz-generic" "$(pin RISCV_KERNEL_SHA256)")
  i=$(fetch "$u/unpacked/ubuntu-26.04-server-cloudimg-riscv64-initrd-generic" "$(pin RISCV_INITRD_SHA256)")
  d=$(fetch "$u/ubuntu-26.04-server-cloudimg-riscv64.img" "$(pin RISCV_DISK_SHA256)")
  m=$(fetch https://launchpadlibrarian.net/883190920/linux-modules-7.0.0-43-generic_7.0.0-43.43.1_riscv64.deb "$(pin RISCV_MODULES_SHA256)")
  mkdir "$W/out"
  # QEMU cannot unpack the EFI wrapper on riscv64: offset and size of the zstd data are at byte 8.
  step unpack python3 -c "import compression.zstd as z, struct, sys
b = open(sys.argv[1], 'rb').read()
assert b[4:8] == b'zimg' and b[24:28] == b'zstd'
o, n = struct.unpack('<II', b[8:16])
open(sys.argv[2], 'wb').write(z.decompress(b[o:o + n]))" "$k" "$W/out/Image"
  step kvm bash -c "ar p '$m' data.tar | tar xf - -O --include '*/kvm.ko.zst' > '$W/kvm.ko.zst'"
  step unpack-kvm python3 -c "import compression.zstd as z, sys
open(sys.argv[2], 'wb').write(z.decompress(open(sys.argv[1], 'rb').read()))" "$W/kvm.ko.zst" "$W/out/kvm.ko"
  cp -c "$i" "$W/out/initrd"
  cp -c "$d" "$W/out/disk.img"
  chmod a-w "$W/out/disk.img" # the boots write to a snapshot
  echo "$v" > "$W/out/RELEASE"
}

install_linux-headers() { # what a module for the kernel of the image is built with; modpost in there is a program for riscv64
  local r u h g b o f
  r=$(pin RISCV_KERNEL_RELEASE)
  u=https://snapshot.ubuntu.com/ubuntu/$(pin LIMA_APT_SNAPSHOT)/pool/main/l/linux-riscv
  b=linux-riscv-headers-${r%-generic}; g=linux-headers-$r
  o=$W/out/usr/src
  mkdir "$W/out"
  h=$(fetch "$u/${g}_7.0.0-43.43.1_riscv64.deb" "$(pin RISCV_HEADERS_SHA256)")
  f=$(fetch "$u/${b}_7.0.0-43.43.1_all.deb" "$(pin RISCV_HEADERS_ALL_SHA256)")
  step unpack bash -c "ar p '$h' data.tar.zst | tar xf - -C '$W/out' ./usr/src && ar p '$f' data.tar.zst | tar xf - -C '$W/out' ./usr/src"
  step modpost cc -O2 -Wall -Werror=implicit-function-declaration -Wno-gnu -I"$ROOT/env/modpost" -I"$o/$b/scripts/include" \
    -I"$o/$g/scripts/mod" "$o/$b/scripts/mod/"{modpost,file2alias,sumversion,symsearch}.c -o "$W/out/modpost"
  cat "$ROOT"/env/modpost/*.h | shasum -a 256 | cut -c1-12 > "$W/out/SHIM" # of what modpost was built with here
  echo "$r" > "$W/out/RELEASE"
}

install_qbox() { # SystemC platform with QEMU inside (E0-1); its package-lock.cmake pins the rest by tag or commit
  local c q p
  c=$(pin QBOX_COMMIT); q=$(pin LIBQEMU_COMMIT)
  p=$(patches qbox QBOX_PATCHES)
  rm -rf "$DEST"
  clone https://github.com/qualcomm/qbox "$c" "$DEST"
  # the lock file names libqemu by a tag, which could move; its submodules are firmware and tests
  clone https://github.com/qualcomm/qemu "$q" "$DEST/libqemu" no-submodules
  apply qbox "$DEST/libqemu"
  step configure cmake -S "$DEST" -B "$DEST/build" -DCMAKE_BUILD_TYPE=Release "-DLIBQEMU_TARGETS=aarch64;riscv64" "-DCPM_libqemu_SOURCE=$DEST/libqemu" \
    -DBUILD_TESTING=OFF -DGS_ENABLE_VIRGLRENDERER=OFF -DGS_ENABLE_VIRCLRENDERER=OFF # tests need lld; nothing here draws
  step build cmake --build "$DEST/build" -j"$JOBS"
  # open-npu asks for the program by its name in v7.3.0; the source of the two is the same but for comments
  ln -s platforms-vp "$DEST/build/hello-qbox-vp"
  echo "$q" > "$DEST/LIBQEMU_COMMIT"
  echo "$p" > "$DEST/PATCHES"
  echo "$c" > "$DEST/COMMIT"
}

install_open-npu() { # sources only; its own regression builds the rest in .work there, see env/README.md
  rm -rf "$DEST"
  clone https://github.com/Jordanplus/open-npu "$(pin OPEN_NPU_COMMIT)" "$DEST"
}

install_qwen3() { # the LLM of E2: weights, configuration, tokenizer
  local v u x f
  v=$(pin QWEN3_REVISION)
  u=https://huggingface.co/Qwen/Qwen3-0.6B/resolve/$v
  mkdir "$W/out"
  for x in model.safetensors:MODEL config.json:CONFIG tokenizer.json:TOKENIZER; do
    f=$(fetch "$u/${x%:*}" "$(pin "QWEN3_${x#*:}_SHA256")")
    ln "$f" "$W/out/${x%:*}" # not a copy: 1.5 GB
  done
  echo "$v" > "$W/out/REVISION"
}

main() { # a function, so that bash has read the whole file before a long build starts
  TOOL=${1:-}
  case $TOOL in
    qemu|spike|sail|image|linux-headers|qbox|open-npu|qwen3) DEST=$T/$TOOL ;;
    gcc) DEST=$T/riscv64-elf-gcc ;;
    gcc-arm) DEST=$T/aarch64-elf-gcc ;;
    *) sed -n '2,6p' "$0"; exit 1 ;;
  esac
  W=$T/build/$TOOL
  rm -rf "$W"; mkdir -p "$W"
  "install_$TOOL"
  cd "$ROOT"
  [ ! -d "$W/out" ] || { rm -rf "$DEST"; mv "$W/out" "$DEST"; }
  rm -rf "$W"
  echo "PASS: $TOOL installed in ${DEST#$ROOT/}"
}

main "$@"; exit
