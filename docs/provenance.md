# 外部檔案來源

從別處複製進本 repo 的檔案，每個一列。`open-npu` 與 qbox 沒有複製進來，是以 commit 釘在 `env/versions.mk`、裝在 `.tools/`（E0-1）；`platform/rv_npu.cc` 直接編譯 `.tools/open-npu/npu-core/model/` 的模型，`platform/check_npu.py` 執行 `.tools/open-npu/npu-core/model/tests/cases.py` 產生測試向量，都不修改（MIT）。`open-riscv-cva6` 目前還沒有複製任何檔案（2026-12-25 逐行比對兩個 repo 的全部檔案，最多只有 2 行相同）。

| 檔案 | 來源 | commit | 授權 | 改動 |
|---|---|---|---|---|
| `spec/ref/udb-RVA23S64.yaml` | <https://github.com/riscv/riscv-unified-db> 的 `cfgs/profile/RVA23S64.yaml` | `13ae335fbee5aaaad2465641352ea7aff9e222ac` | CC0-1.0（檔頭標示） | 無（2026-12-25 重新下載比對，內容相同） |
| `env/qemu/*.patch` 中標明 Backport 的檔案 | <https://gitlab.com/qemu-project/qemu> master | 每個檔案開頭寫明 | GPL-2.0-or-later（被修改檔案的檔頭） | 只取 `target/riscv` 與 `accel/tcg/cputlb.c`，去掉測試；開頭改成純文字說明 |
| `env/qbox/*.patch` | <https://github.com/qualcomm/qemu>（上下文行）；`01NN` 移植自 `env/qemu/`；`02NN` 取自 QEMU 11.2.0 的源碼 | `7f32272c9ffcc558fc578c7a56620367d0c8fbaa` | GPL-2.0-or-later（被修改檔案的檔頭） | 每個檔案開頭寫明來源；`00NN` 是本專案寫的 |
| `sw/npu/driver/npu.c` | 不是複製的，本專案寫的；列在這裡是因為有授權檔頭 | — | GPL-2.0 | 核心模組用到只給 GPL 模組的函式（`dma_mmap_pages`），所以必須是 GPL；公開的 repo 裡是完整的原始碼（D53、D54），和商用 IP 一起交付的邊界照 O14 過法務 |
| `LICENSE` | <https://www.apache.org/licenses/LICENSE-2.0.txt> | 2026-12-31 下載 | Apache-2.0 的全文 | 無；本專案自己寫的部分用它（D54） |
| `sw/npu/driver/npu.h` | 同上 | — | GPL-2.0 加 Linux-syscall-note，使用者程式可以用 | — |
| `env/spike/*.patch` 的上下文行 | <https://github.com/riscv-software-src/riscv-isa-sim> | `78cc59e5ef665e37cb397f14d32713a85f56bde3` | BSD-3-Clause | 修改內容是本專案寫的 |
