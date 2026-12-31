# 工具與版本（toolchain）

最後更新：2026-12-30　狀態：**P0 需要的工具在 Mac、lima、Colab 三處都已裝好，`make env-check`、`env-check-lima`、`env-check-colab` 都 PASS；P2 的工具 2026-12-28 在 lima-x86 通過 `make env-check-lima-x86`，之後該 VM 已刪除以騰出空間，要用時重建**

本文件列出本專案會用到的工具、建議版本與來源。版本出處見 [`docs/analysis/2026-12-25_research-findings.md`](docs/analysis/2026-12-25_research-findings.md) 中 `sw_platform` 面向的 finding。riscv64-elf-gcc、lima、uv、bitwuzla、yices2 的版本出自原始 JSON 的 `sw_platform` 建議（查自 formulae.brew.sh）。

## 維護規則

- `env/versions.mk` 是版本的單一來源，本文件是給人讀的說明；兩者同一個 commit 一起改。還沒納入 env-check 的工具，以本文件為準。
- `make env-check` 比對三件事：釘的版本、實測版本、本文件的記載。任何不一致即 FAIL。
- 每個下載物都要釘 commit 或 sha256。
- **Homebrew 會滾動更新，不能當釘版來源。** 會影響結果的工具（QEMU、Spike、Sail、riscv64-elf-gcc、Verilator、Yosys、OpenROAD、效能模型）要從釘住的 commit 自建，或用官方 release 檔加 sha256，裝到 repo 的 `.tools/`（目前四個用 `env/install.sh`）。其餘輔助工具（dtc、uv、lima、make、Python）只檢查最低版本。
- 同一工具需要兩個版本時（Verilator 5.050 與 5.054）分開目錄安裝，不動系統上的版本。
- 沒列在本文件的工具，不得成為任何 make target 的必要相依。
- 狀態只用：**待安裝**、**已安裝**（env-check 通過才能寫）、**有問題**（附原因）。
- 版本寫「安裝時確認」表示研究時沒查到確切版本，不要猜。

## 執行平台

| 代號 | 內容 | 適合 | 限制 |
|---|---|---|---|
| Mac | 開發機：Apple M5、10 核、32 GB、macOS 27.2 | 模擬器、Verilator、小型合成 | OpenROAD 沒有 macOS 版；沒有完整 Xcode |
| lima | Mac 上的 aarch64 Linux VM | Linux／OpenSBI／rootfs 建置 | 與 Mac 共用 32 GB。本專案的 VM 是 `arvinsa-riscv64`（`env/lima/`）；`cva6-build` 屬於別的專案 |
| lima-x86 | 另一個 lima VM（`arvinsa-trial-b`，2026-12-28 已刪除），裡面有一份 x86_64 的 Ubuntu 24.04，經 Rosetta 執行；用 `experiments/timing-area/vm.sh create` 建立 | 只有 x86_64 版的工具：OpenROAD、XS-GEM5；gem5 在同一個 VM 內原生執行 | 與 Mac 共用記憶體（設 24 GB，用完要停掉）；日後的 macOS 若拿掉 Rosetta 就不能用（D40'） |
| Colab | x86_64 Linux VM | 本機放不下的工作（D40'） | session 不常駐，長跑要 checkpoint 與續跑 |

「本機現況」欄是 2026-12-25 在該列的平台上實測的結果。有裝但版本不同、或還沒納入 env-check 的，仍算待安裝。

---

## 1. P0–P1 需要

| 工具 | 用途 | 建議版本 | 來源 | 平台 | 本機現況 | 狀態 | 風險與備註 |
|---|---|---|---|---|---|---|---|
| QEMU | 多核 RVA23 Linux 功能平台 | 11.2.0 `[sw_platform F01]` | 官方源碼檔＋sha256，自建 | Mac | 11.2.0 | 已安裝 | `rva23s64` 自 10.0.0 起有；Ubuntu 文件要求 10.1 以上 `[sw_platform F02]`。只編 riscv64 系統模擬，關掉圖形、VNC、USB 直通等功能；執行時仍連到 Homebrew 的 glib，它大改版時要重編 |
| QEMU 修補 | 必要項目的行為與手冊一致（D10），多 hart 計數正確（D10'），等待不算成工作（D10''） | 821016376335 | `env/qemu/*.patch`：上游 backport 與自己寫的 | Mac | 同左 | 已安裝 | 雜湊編進 `qemu-system-riscv64 --version`；換 QEMU 版本時逐一檢查還需不需要 |
| libslirp | 讓 QEMU 的 guest 能上網 | 822342ad49160b59d73de802f2b93cb9d6ed0acc | git commit 自建，靜態編進 QEMU | Mac | 同左 | 已安裝 | v4.9.9 |
| Spike | 參考 ISS、交叉比對 | 78cc59e5ef665e37cb397f14d32713a85f56bde3 | <https://github.com/riscv-software-src/riscv-isa-sim> 源碼 | Mac | 同左 | 已安裝 | 2026-12-24 的上游 master，上游自動測試在 macOS 與 Ubuntu 都通過；2021 年後沒有新 release；不認得 profile 名稱；C++ 介面不是公開 API |
| Spike 修補 | 必要項目的行為與手冊一致（D11） | 51405bb46257 | `env/spike/*.patch`：自己寫的 | Mac | 同左 | 已安裝 | 雜湊由安裝程式寫進 `.tools/spike/PATCHES`；換 Spike 版本時檢查還需不需要 |
| Sail RISC-V | ACT4 期望值、第二參考 | 0.17.1 `[sw_platform F06]` | <https://github.com/riscv/sail-riscv/releases>（有 Mac-arm64 檔） | Mac | 0.17.1 | 已安裝 | 沒有 AIA；多 hart 未確認 |
| riscv64-elf-gcc | bare-metal 測試程式 | 16.2.0 | 官方源碼檔＋sha256，自建（只有 C、rv64gc／lp64d、medany） | Mac | 16.2.0 | 已安裝 | 沒有 newlib |
| riscv64-elf-binutils | 組譯、連結、反組譯 | 2.47.20260726 | 官方源碼檔＋sha256，與 gcc 裝在同一目錄 | Mac | 2.47.20260726 | 已安裝 | 官方 2.47 發布檔，版本字串自帶日期；系統 Homebrew 另有一份，本專案不使用 |
| dtc | DTS → DTB | 1.8.1 | Homebrew `dtc` | Mac | 1.8.1 | 已安裝 | 只檢查最低版本 |
| lima | Linux VM | 2.3.2 | Homebrew `lima` | Mac | 2.3.2 | 已安裝 | 只檢查最低版本 |
| Ubuntu（lima VM） | 本專案 VM 的系統 | 20261212 | 26.04 server cloud image（日期版），釘 sha256 | lima | 同左 | 已安裝 | 伺服器上的日期版映像數個月後會移除，lima 會留下載檔 |
| Ubuntu 套件（lima VM） | VM 內全部套件的時間點 | 20261220T000000Z | snapshot.ubuntu.com，關掉自動更新 | lima | 同左 | 已安裝 | — |
| riscv64 Linux 交叉編譯器 | 建 OpenSBI、kernel | 15.2.0-16ubuntu1 | Ubuntu 套件 `gcc-riscv64-linux-gnu` | lima | 同左 | 已安裝 | 部分發行版的 glibc 以 RVA23 為基準 |
| dtc（lima VM） | DTS → DTB | 1.7.2 | Ubuntu 套件 | lima | 1.7.2 | 已安裝 | 只檢查最低版本 |
| Python（Colab） | 腳本、checker | 3.13 以上 | Colab 映像 | Colab | 3.13.18 | 已安裝 | 比 Mac 與 lima 舊；checker 要相容 |
| glibc（Colab） | 別處建好的程式能不能跑 | 2.39 | Colab 映像 | Colab | 2.39 | 已安裝 | 映像由 Google 更換，變了 env-check 就 FAIL |
| CPU 數（Colab） | 估算長跑 | 2 | CPU runtime | Colab | 2 | 已安裝 | 只檢查下限 |
| 記憶體 GiB（Colab） | 估算長跑 | 12 | CPU runtime | Colab | 約 12.7 | 已安裝 | 只檢查下限 |
| 容器 runtime | 沙箱（D14） | 安裝時確認 | lima、guest 內 | lima（錄製）、guest（重播） | 無 | 待安裝 | — |
| Pi（agent harness） | 代表負載（D14） | 安裝時確認 | npm | lima（錄製）、guest（重播） | — | 待安裝 | MIT；需要 Node.js 22.19 以上；還沒在 riscv64 上實測 |
| OpenSBI | M-mode 韌體 | v1.9 `[sw_platform F08]` | <https://github.com/riscv-software-src/opensbi> | lima | 無 | 待安裝 | 原始碼回報 SBI 3.0；下一版可能很快出現（推測） |
| U-Boot | DT 開機路徑 | v2026.10 `[sw_platform F08]` | <https://github.com/u-boot/u-boot> | lima | 無 | 待安裝 | 用 Ubuntu 映像時可直接用其附帶檔 |
| Linux kernel | 自建最小映像 | 6.18.x 或 7.3.x，需要時再決定（P1 用 Ubuntu 26.04 自己的核心） | <https://www.kernel.org/> | lima | 無 | 待安裝 | 6.18 是 longterm（EOL 2028-12）；7.3 在 releases 頁列為 longterm（EOL 2028-10），但首頁標 stable。user-space CFI 需 7.0 以上，KVM AIA 兩者都有 `[sw_platform F09 備註]` |
| qbox | 終端平台的 SystemC 與 TLM-2.0 骨架（E1） | 8da99dd056b8e2e7c84902ed582fb8fbf27ce4e6 | <https://github.com/qualcomm/qbox> 源碼自建，aarch64 與 riscv64 兩個 target；`env/install.sh qbox` | Mac | 同左 | 已安裝 | v7.4.6。SystemC 等相依套件由它的 `package-lock.cmake` 釘住，其中幾個只釘 tag；執行時連到 Homebrew 的 glib、pixman、libzip、SDL2 等，它們大改版時要重編 |
| QEMU（qbox 內） | 終端平台的 hart | 7f32272c9ffcc558fc578c7a56620367d0c8fbaa | <https://github.com/qualcomm/qemu>，tag `libqemu-v11.0-v0.22` | Mac | 同左 | 已安裝 | 版本字串是 11.0.50。hart 由 `make platform-isa` 檢查；不認得 `zicclsm`、`sdext` 兩個名稱 |
| QEMU（qbox 內）修補 | 在 macOS 上編得起來；必要項目的行為與手冊一致；icount 可用 | 4e95413710c8 | `env/qbox/*.patch`：自己寫的、`env/qemu/` 的移植、取自 11.2.0 的 | Mac | 同左 | 已安裝 | 51 個：2 個讓它能用，41 個移植，8 個取自 11.2.0。雜湊由安裝程式寫進 `.tools/qbox/PATCHES` |
| open-npu | NPU 的模型（D41） | 3f0d2e1612f5c0211eebae266bf69391896a6e91 | <https://github.com/Jordanplus/open-npu>，只讀取用；`env/install.sh open-npu` | Mac | 同左 | 已安裝 | MIT。放在 `.tools/`，不使用開發機上正在修改的那一份 |
| aarch64-elf-gcc | open-npu 的 A53 韌體（它的 regression 需要） | 16.2.0 | 和 riscv64-elf-gcc 同一份源碼檔；`env/install.sh gcc-arm` | Mac | 同左 | 已安裝 | open-npu 當時用 16.1.0 |
| aarch64-elf-binutils | 同上 | 2.47.20260726 | 和 riscv64-elf-binutils 同一份源碼檔 | Mac | 同左 | 已安裝 | — |
| Ubuntu riscv64 映像 | P1 的 kernel 與 rootfs | 20261212 | 26.04 server cloud image（日期版），kernel、initrd、磁碟、核心模組套件（Launchpad，只取 `kvm.ko`）各釘 sha256；`env/install.sh image` | Mac（QEMU） | 同左（26.04.1、Linux 7.0.0-43、glibc 2.43） | 已安裝 | 需要 RVA23 CPU。原本規劃 preinstalled server 映像 `[sw_platform F10]`，改用 cloud image：與 lima VM 同一天的版本，而且 kernel 與 initrd 有單獨的檔案，不必經過 U-Boot |
| Linux 的 header | 編 NPU driver（`sw/npu/`） | 7.0.0-43-generic | 和映像同一個核心（套件版本 7.0.0-43.43.1）的兩個 header 套件，取自 snapshot.ubuntu.com，各釘 sha256；`env/install.sh linux-headers` | Mac | 同左 | 已安裝 | 模組用本專案的 riscv64-elf-gcc 16.2.0 編，核心是 15.2.0；`make platform-driver` 檢查載得進去 |
| modpost | 把模組的符號版本對上核心 | 1ff596331905 | 原始碼在 header 套件裡，在 Mac 上編；macOS 沒有的 `elf.h` 與 `byteswap.h` 由 `env/modpost/` 補 | Mac | 同左 | 已安裝 | 左邊是那兩個檔案的雜湊，由安裝程式寫進 `.tools/linux-headers/SHIM` |
| Qwen3-0.6B | E2 的語言模型（D47） | c1899de289a04d12100db370d81485cdf75e47ca | <https://huggingface.co/Qwen/Qwen3-0.6B> 的 commit；權重、設定檔、tokenizer 各釘 sha256；`env/install.sh qwen3` | Mac | 同左 | 已安裝 | Apache-2.0。轉換與比對用 Mac 的 Python 套件，沒有釘版本：numpy 2.4.4、torch 2.11.0、transformers 5.7.0、tokenizers 0.22.2 試過可用 |
| Python | 腳本、checker | 3.14 以上 | Homebrew | Mac | 3.14.6 | 已安裝 | 只用標準函式庫 |
| uv | Python 環境鎖版 | 0.14.0 | Homebrew `uv` | Mac | 0.11.19 | 待安裝 | ACT4 需要 |
| GNU make | 單一入口 | 3.81（macOS 內建） | 系統 | Mac | 3.81 | 已安裝 | 不支援 `.ONESHELL`；Linux 上是較新版，Makefile 要兩邊都能跑 |
| C++ 編譯器 | Spike、模型、plugin | Apple clang 21 | Xcode Command Line Tools | Mac | 21.0.0 | 已安裝 | Linux 端版本安裝時確認 |

負載端的語言 runtime（guest 內）：

| Runtime | riscv64 現況 | 對量測的影響 |
|---|---|---|
| CPython | 官方 tier 3；**JIT 不支援 riscv64** `[sw_platform F16]` | Python 是純直譯器路徑，不能拿 arm64／x86 的 JIT 結果類推 |
| Node.js | 官方列為 Experimental，沒有官方二進位 `[sw_platform F15]` | 必須記錄來源與編譯選項 |
| Go | 1.27.5；`GORISCV64=rva23u64` 可用 `[sw_platform F14]` | — |
| Rust | `riscv64gc` 有 host tools；`riscv64a23` 沒有官方原生 rustc `[sw_platform F14 備註]` | 發行版套件的 target 要記錄 |
| runc、containerd | 上游有官方 riscv64 二進位 `[sw_platform F17 更正]` | 可釘上游版本 |

---

## 2. P2–P3 需要

| 工具 | 用途 | 建議版本 | 來源 | 平台 | 本機現況 | 狀態 | 風險與備註 |
|---|---|---|---|---|---|---|---|
| gem5 | 效能模型候選 | fed0e07e930fecf1e73dce94dd44e69a5bf70c46 | <https://github.com/gem5/gem5> 源碼自建（`env/gem5.sh`） | lima-x86 | VM 已刪除 | 待安裝 | v26.0.0.0 `[modeling F15]`；VM 內原生 aarch64 建置，自帶的 RISC-V Hello world 跑得起來；連結時約需 9 GB 記憶體；選 profile 不代表 RVA23 實作完整 |
| XS-GEM5 | OoO 校準錨點 | 08848bfa53e42ed72404ea34073a26e492348056 | <https://github.com/OpenXiangShan/GEM5> 源碼自建（`env/gem5.sh`） | lima-x86 | VM 已刪除 | 待安裝 | 在 x86_64 的 Ubuntu 24.04 內建置（經 Rosetta），自帶的裸機示範跑得起來，difftest 關掉；預建參考庫只有 x86_64 Linux 且要 glibc 2.38 以上 `[modeling F17 備註]`，那裡是 2.39 |
| Olympia／Sparta | 模型結構參考 | commit 安裝時確認 | <https://github.com/riscv-software-src/riscv-perf-model> | Mac／lima | 無 | 待安裝 | 自述為範例 `[modeling F19]` |
| Verilator | CVA6 錨點、日後 RTL | 5.054 `[sw_platform F22]` | 釘 tag 源碼自建 | Mac | 5.050 | 待安裝 | CVA6 錨點用該專案釘的 5.050，兩版分開安裝 |
| Yosys | 試驗 B 合成 | 0.72+141 | OSS CAD Suite 2026-12-27，釘 sha256 | lima-x86 | VM 已刪除 | 待安裝 | 版本不同結果就不同，試驗 B 內不換版；Mac 的 Homebrew 另有 0.66，不使用 |
| sv-elab（原 yosys-slang） | Yosys 的 SystemVerilog 前端 | 2026-11-24 release `[sw_platform F23]` | <https://github.com/povik/sv-elab> | — | 無 | 待安裝 | 試驗 B 不需要：Yosys 內建的前端讀得懂樣本。release 只有源碼，OSS CAD Suite 也沒有收，要用時得對同版 Yosys 自建 |
| OpenROAD | 試驗 B 擺放與 global route | 26Q4-4911-gb6acd764df | <https://github.com/The-OpenROAD-Project/OpenROAD/releases>，釘 sha256 | lima-x86 | VM 已刪除 | 待安裝 | 只有 prerelease 與 x86_64 預建檔，經 Rosetta 執行，結果與 Colab 逐位元相同（D40'） |
| ASAP7 library | 試驗 B | ab3f839e9229a2276ae3d50084233c7431d7bd2b | OpenROAD-flow-scripts 內附的 ASAP7 平台，釘 commit | lima-x86 | VM 已刪除 | 待安裝 | 僅供學術研究、不可製造 `[ip_product F21]` |

---

## 3. P4 以後需要

| 工具 | 用途 | 建議版本 | 備註 |
|---|---|---|---|
| riscv-arch-test（ACT4） | 相容性測試 | `act4` 分支固定 commit，安裝時確認 | 取代已棄用的 RISCOF；綁定 Sail 0.17.1 `[sw_platform F07]` |
| riscv-tests | ISA 自測 | commit 安裝時確認 | — |
| riscv-vector-tests | 向量單元測試 | commit 安裝時確認 | 需要 Go 與 Spike `[sw_platform F24]` |
| SymbiYosys | property check | 0.72（Homebrew `sby`） | 與 Yosys 同版 `[sw_platform 遺漏]` |
| EQY | equivalence | 安裝時確認 | Homebrew 沒有 |
| bitwuzla、yices2 | SMT solver | 0.11.1、2.8.0 | Homebrew |
| Verible | SystemVerilog lint | 安裝時確認 | — |
| Vivado | FPGA | P4 決定 | 沒有 macOS 版，需要 x86_64 Linux 主機（O15） |
| 商用 EDA | 簽核 | P7 前決定 | O15；經費與管道要在 P4 開工前確認 |

---

## 4. 不採用

| 工具 | 原因 |
|---|---|
| CVA6 內附的 Spike fork 與其 23 個 patch | 為 CVA6 改的；新核心用上游 `[reuse F08]` |
| RISCOF | 上游已標為棄用 `[sw_platform F07]` |
| Sniper | 核心時序模型限學術使用 `[modeling F22 備註]` |
| Dromajo | 只支援 RV64GC `[modeling F21]` |
| riscv-dv | 需要商用模擬器 `[sw_platform F24]` |
| force-riscv | 2023-10 後沒有更新 `[sw_platform F24 備註]` |
