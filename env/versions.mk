# Single source of tool versions. Edit together with toolchain.md (make env-check compares both).
# <TOOL>_VERSION: exact, for tools that influence results; they live in .tools/.
# <TOOL>_MIN: lowest accepted version, for helper tools.
# *_SHA256: checked by env/install.sh on every download, and by env/check_env.py for the files that it kept.
# Only tools that env/check_env.py measures are listed; add the pin when the check is added.

QEMU_VERSION = 11.2.0
QEMU_SHA256 = baae6eac4a6dbeffaff194e23f0fe7f72514480071bb2d0f0e9b70c3b4aaded5
# D10: start of the sha256 over all of env/qemu/*.patch in order of their names; also in the version that QEMU reports.
QEMU_PATCHES = 821016376335
# libslirp v4.9.9. By commit: the server generates its archives, their bytes are not stable.
LIBSLIRP_COMMIT = 822342ad49160b59d73de802f2b93cb9d6ed0acc
# riscv-isa-sim master, 2026-12-24; upstream CI passed on macOS and Ubuntu.
SPIKE_COMMIT = 78cc59e5ef665e37cb397f14d32713a85f56bde3
# The same over env/spike/*.patch; env/install.sh writes it to .tools/spike/PATCHES.
SPIKE_PATCHES = 51405bb46257
SAIL_VERSION = 0.17.1
SAIL_MAC_ARM64_SHA256 = d4cb62003cac4e4b6771ea60477dc8d68ba0844e0afacb12ba1466bb9d801f3b
RISCV_ELF_GCC_VERSION = 16.2.0
GCC_SHA256 = e6738e29597f733270731aa90600f37ffdc045079dfc27ec7e8192cc81085c3e
RISCV_ELF_BINUTILS_VERSION = 2.47.20260726
BINUTILS_SHA256 = 3068128c75cda9f898ccb4211d360246e8e195ffcc9dfb655b23ae23a54800e8
# The same files, for the A53 firmware of open-npu.
AARCH64_ELF_GCC_VERSION = 16.2.0
AARCH64_ELF_BINUTILS_VERSION = 2.47.20260726

# qbox v7.4.6 and the QEMU 11.0.50 inside it, libqemu-v11.0-v0.22. Of the 41 patches in env/qemu, 27 apply to this one, 22 to
# that of v7.3.0 (E0-1).
QBOX_COMMIT = 8da99dd056b8e2e7c84902ed582fb8fbf27ce4e6
LIBQEMU_COMMIT = 7f32272c9ffcc558fc578c7a56620367d0c8fbaa
# The same over env/qbox/*.patch, for the QEMU inside qbox; env/install.sh writes it to .tools/qbox/PATCHES.
QBOX_PATCHES = 4e95413710c8
# The NPU models (D41), as published.
OPEN_NPU_COMMIT = 3f0d2e1612f5c0211eebae266bf69391896a6e91

# Ubuntu 26.04 cloud image for riscv64, by the date of its release, for vp/boot; kernel and initrd are separate files there.
RISCV_IMAGE = 20261212
RISCV_KERNEL_SHA256 = 565c223014abf9830657ba4caa2f6931ecd306a4e55d3502cfb2210daf90f306
RISCV_INITRD_SHA256 = bcbebbb4f8e03aacd0e7f955c4784bc68cb1a47ec9d60a3d90b6c56539129efc
RISCV_DISK_SHA256 = 70400666a6844defd5d185c01e722d32439974013623fc8f7227a43a4d5a3021
# The package of modules of the same kernel; vp/count loads kvm.ko, which is only on the disk otherwise.
RISCV_MODULES_SHA256 = c64b34439c2d3c78d0d5db4cf2194bdf1919fc46917ebe22184b407318f63547
# The headers of the same kernel, to build modules (sw/npu), from the snapshot LIMA_APT_SNAPSHOT.
RISCV_KERNEL_RELEASE = 7.0.0-43-generic
RISCV_HEADERS_SHA256 = 0164ecd76498ffa3fa42231acaa07f1a8d0c5d7aab261fce8753a38fb8e09a36
RISCV_HEADERS_ALL_SHA256 = 7cb39fc66c2f5b25c885cea6e7b030bf0fc615bdaa0ca8f33617e5df818adcf5
# env/modpost/*.h, which modpost of these headers is built with on macOS: cat env/modpost/*.h | shasum -a 256 | cut -c1-12
MODPOST_SHIM = 1ff596331905

# Qwen3-0.6B (D47) as published by Qwen on Hugging Face: the commit there, and the files that sw/llm needs.
QWEN3_REVISION = c1899de289a04d12100db370d81485cdf75e47ca
QWEN3_MODEL_SHA256 = f47f71177f32bcd101b7573ec9171e6a57f4f4d31148d38e382306f42996874b
QWEN3_CONFIG_SHA256 = 660db3b73d788119c04535e48cf9be5f55bc3100841a718637ae695b442f27dd
QWEN3_TOKENIZER_SHA256 = aeb13307a71acd8fe81861d94ad54ab689df773318809eed3cbe794b4492dae4

PYTHON_MIN = 3.14
MAKE_MIN = 3.81
DTC_MIN = 1.8.1
LIMA_MIN = 2.3.2
CLANG_MIN = 21

# lima VM, see env/lima/arvinsa-riscv64.yaml: date of the Ubuntu 26.04 image, time of the package snapshot.
LIMA_IMAGE = 20261212
LIMA_APT_SNAPSHOT = 20261220T000000Z
RISCV_LINUX_GCC_VERSION = 15.2.0-16ubuntu1
DTC_LIMA_MIN = 1.7.2

# Colab: the image changes whenever Google wants, so these are what a session has to offer at least. The glibc is exact:
# binaries that are built elsewhere depend on it.
PYTHON_COLAB_MIN = 3.13
GLIBC_COLAB = 2.39
COLAB_CPUS_MIN = 2
COLAB_MEM_GIB_MIN = 12

# The VM of experiments/timing-area/vm.sh (D40'). setup.sh there and env/gem5.sh have the same pins, and the sha256 of the downloads.
YOSYS_VERSION = 0.72+141
OPENROAD_VERSION = 26Q4-4911-gb6acd764df
ORFS_COMMIT = ab3f839e9229a2276ae3d50084233c7431d7bd2b
GEM5_COMMIT = fed0e07e930fecf1e73dce94dd44e69a5bf70c46
XS_GEM5_COMMIT = 08848bfa53e42ed72404ea34073a26e492348056
