# env/

**Phase：P0。全部是新寫的，只沿用 `open-riscv-cva6` 三方比對的做法與 VM 定義的寫法。`env/qemu/` 與 `env/spike/` 含上游 QEMU、Spike 的程式碼片段，來源見 `docs/provenance.md`。**

放什麼：版本單一來源、環境檢查、工具安裝腳本、QEMU 修補、lima VM 與 Colab 的設定。

| 檔案 | 內容 |
|---|---|
| `versions.mk` | 版本單一來源 |
| `check_env.py`、`neg_env.py` | `make env-check`、`make neg-env` |
| `install.sh` | 把工具裝進 `.tools/`（Mac） |
| `qemu/*.patch` | QEMU 修補（D10、D10'），`install.sh qemu` 依檔名順序套用 |
| `spike/*.patch` | Spike 修補（D11），做法相同；雜湊寫在 `.tools/spike/PATCHES` |
| `qbox/*.patch` | qbox 內的 QEMU 的修補，做法相同；雜湊寫在 `.tools/qbox/PATCHES`。編號的意思見 `platform/README.md` |
| `modpost/*.h` | 在 macOS 上編核心的 `modpost` 要用的 `elf.h` 與 `byteswap.h`（自己寫的）；雜湊寫在 `.tools/linux-headers/SHIM` |
| `open-npu-constraints.txt` | 跑 open-npu 的 regression 時給 pip 的版本限制（numpy） |
| `lima/arvinsa-riscv64.yaml` | 本專案的 lima VM |
| `gem5.sh` | 編譯 gem5 或 XS-GEM5 並跑自帶的示範程式（P2-T） |
| `remote.sh` | `make env-check-lima`、`make env-check-lima-x86`、`make env-check-colab`：把檢查需要的 6 個檔案複製過去，跑 env-check 與 neg-env，結果放 `flow/status/<平台>/` |

## Mac

安裝：`env/install.sh sail|qemu|spike|gcc|gcc-arm|image|linux-headers|qbox|open-npu|qwen3`（`qwen3` 是語言模型的權重，1.5 GB；`image` 是 RISC-V 的 Ubuntu 映像，約 0.9 GB；`gcc-arm` 只給 open-npu 的韌體用），一次一個，可以同時跑；`JOBS=<n>` 設平行數（預設 4）。

- 只寫入 `.tools/`。下載物先核對 `versions.mk` 的 sha256 或 commit，不符就停。
- 在 `.tools/build/` 建置，全部成功才換掉舊的；每一步的 log 也在那裡，失敗時會留著。
- `make env-check` 比對版本，也重算 `.tools/cache/` 裡下載檔的 sha256；不重算已安裝檔案的雜湊。刪掉 `.tools/cache/` 的話，相關的項目會是 NOT_RUN。
- `qbox` 與 `open-npu` 例外：別的程式會用到它們的源碼樹與絕對路徑，所以直接在 `.tools/qbox`、`.tools/open-npu` 建置，重裝時先刪掉舊的。不要在裡面改檔案，env-check 只看安裝時記下的 commit。
- 建置需要 Xcode Command Line Tools，QEMU 另外需要 Homebrew 的 ninja、pkgconf、glib；qbox 再加 cmake、pixman、libzip、asio、SDL2、gnutls、jpeg-turbo。`make platform-agent` 另外需要 Homebrew 的 gcc（`gcc-16`）。

## QEMU 修補

- 每個檔案開頭寫明是上游哪個 commit 的 backport，或是本專案自己寫的。QEMU 是 GPLv2，這些修補也是。公開的 repo 裡是修補的原始碼（D53、D54），公開前沒有經過法務。
- 修補檔的雜湊釘在 `versions.mk`，也編進 QEMU 的版本字串。改了修補卻沒重編，env-check 會 FAIL。
- 換 QEMU 版本時：先刪掉新版已含的 backport，再跑 `make isa-probe`，看剩下的還需不需要。例外：`qemu/0015-keep-cycle-overflow-deadlines-in-virtual-nanosecon.patch`（cycle 計數器 overflow 的時間）只影響 `-icount shift` 大於 0 的執行，isa-probe 用 `shift=0`，拿掉它不會有任何檢查變紅，要自己對照上游。`qemu/0036-swap-victim-tlb-full-entries-under-the-tlb-lock.patch`（多 hart 的 TLB 資料競爭）也一樣，沒有檢查會變紅。`qemu/0037-*`、`qemu/0038-*`（多 hart 計數，D10'）與 `qemu/0040-*`、`qemu/0041-*`（`minstret` 多算，D36）由 `make instret` 檢查，不是 isa-probe。`qemu/0039-*`（等待中的 hart 讓出這一輪，D10''）由 `make count` 的 `wait` 檢查；只有 1 個 hart 時也會多離開迴圈一次，不影響結果。

## open-npu 與 qbox（E0）

裝好 `qbox`、`open-npu`、`gcc`、`gcc-arm` 之後，在 repo 根目錄跑 open-npu 自己的 regression：

```sh
T=$PWD/.tools
PIP_CONSTRAINT=$PWD/env/open-npu-constraints.txt PATH=$T/aarch64-elf-gcc/bin:$T/riscv64-elf-gcc/bin:$PATH \
  $T/open-npu/vp/run_regression.sh --full
```

- 第一次會下載約 1 GB 並編譯 Coral NPU 的模擬器，全部放在 `.tools/open-npu/.work/`；需要 Python 3.11 到 3.13。之後約 1.5 分鐘。
- 2026-12-30 實測：14/14 PASS。open-npu 當時測的是 qbox v7.3.0 加本機修改，這裡是 v7.4.6 加 `env/qbox/` 的修補。
- **qbox v7.4.6 不再建置 `hello-qbox-vp`**，open-npu 要這個名稱；同一份程式現在叫 `platforms-vp`，`install.sh` 放一個連結。
- **為什麼釘 v7.4.6**：它內含 QEMU 11.0.50，v7.3.0 是 10.2.92。把 `env/qemu/` 的 41 個修補依序套上去（檔案搬過目錄的先對應路徑），前者 26 個完全吻合、1 個要放寬上下文、14 個套不上；後者是 18、4、19。全部在 E1 移植完，放在 `env/qbox/`。

## lima VM

建立與啟動的指令在 `arvinsa-riscv64.yaml` 開頭。映像釘 sha256，套件釘在 snapshot.ubuntu.com 的一個時間點，並關掉自動更新，所以砍掉重建會得到同樣的版本。VM 看不到 repo 與家目錄。用完可以 `limactl stop arvinsa-riscv64` 讓出記憶體。機器上的 `cva6-build` 不屬於本專案，不要動。

## 只有 x86_64 版的工具（lima-x86）

OpenROAD 只有 x86_64 Linux 的預建檔。`experiments/timing-area/vm.sh create` 另開一個 VM（`arvinsa-trial-b`，8 核、24 GB），裡面放一份 x86_64 的 Ubuntu 24.04，經 Rosetta 執行，並裝好 Yosys、OpenROAD、ASAP7。

- **兩個模擬器**都沒有預建檔，要自己編：以 root 執行 `gem5.sh gem5 /srv/sim`（VM 內原生），以及在 x86_64 環境裡執行 `gem5.sh xs-gem5 /content/sim`，輸出存成同目錄的 `gem5.log`、`xs-gem5.log`。最後一行是 PASS 才算裝好；沒給程式的那次執行必須失敗。
- **2026-12-27、28 實測**（4 核，同時有別的工作）：gem5 的編譯約 30 分鐘；第一次在連結時記憶體不足（要約 9 GB），加上 swap 後從那一步接著做就過。XS-GEM5 約 75 分鐘、最多 10.5 GB。
- **檢查**：`make env-check-lima-x86`。
- **現況**：VM 在 2026-12-28 通過檢查後刪除（45 GB），接續 P2 時照上面重建。

## Colab

本機放不下時才用（D40'）。


`make env-check-colab` 用 `colab` CLI 開一個新的 CPU session，跑完自動釋放。登入用 ADC（`gcloud auth application-default login`，scope 見 CLI 說明）。**它會把 `remote.sh` 裡 `FILES` 列的檔案上傳到登入帳號的 Colab VM。**

- 2026-12-25 實測：Ubuntu 24.04.5、Python 3.13.18、glibc 2.39、2 核、約 12.7 GiB，核心沒有提供硬體 PMU（`/sys/bus/event_source/devices` 沒有 `cpu`）。
- **session 上限**：免費版最多 12 小時，Pro+ 最多 24 小時，閒置會提早結束，實際上限會變動（[Colab FAQ](https://research.google.com/colaboratory/faq.html)，2026-12-25 查）。沒有實測。
- **續跑**：session 結束後 VM 內容全部消失。長跑的程式要自己定期存 checkpoint，用 `colab download` 取回，再用 `colab upload` 放進新 session 接著跑。目前還沒有這種程式，第一個用到的是 P2。

平台差異只准出現在這個目錄，其他地方不寫死絕對路徑。
