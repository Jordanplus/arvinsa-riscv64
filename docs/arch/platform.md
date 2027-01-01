# 終端平台：memory map、中斷、模型的邊界

最後更新：2026-12-31　狀態：**功能層（E1）。這一層的任何數字都不能回答與時間有關的問題。**

這份文件說平台上有什麼、放在哪裡、哪裡不準。怎麼跑、每個檢查看什麼，在 [`platform/README.md`](../../platform/README.md)。`make platform-map` 拿第 1 節的表（說明欄除外）、陣列個數的上限，以及第 3 節的位址，和 `platform/machine.lua`、`platform/linux.py`、Linux 拿到的 device tree 比對，不一致就 FAIL。**第 2 節與所有說明文字沒有自動檢查**，2026-12-30 由獨立的審查逐句查過一次。標「實測」的是那次用裸機小程式試的，程式沒有留在 repo。

```
  hart 0 … hart N-1 (QEMU, RVA23S64)          NPU 0 … NPU M-1 (open-npu)
        │ load/store         ▲ 中斷              │ DMA          ▲ 暫存器   │ 中斷
        ▼                    │                   ▼              │          ▼
  ══════════════════════ router（位址解碼，沒有仲裁也沒有延遲）═══════════════════════
        │            │              │            │             │
       RAM          ROM      ACLINT、PLIC       UART     virtio 磁碟、網路
```

## 1. memory map

位址沿用 QEMU 的 `virt`，NPU 除外（本專案自己選的）。RAM 的大小是 `platform/linux.py` 的預設 1 GiB；裸機程式（`platform/run.py`）是 128 MiB。

| 位址 | 大小 | 元件 | PLIC 來源 | 何時存在 | Linux 的 device tree | 說明 |
|---|---|---|---|---|---|---|
| `0x1000` | `0x1000` | `rom_0` | — | 一律 | 沒有 | 開機程式。**可以被寫**，寫了沒有錯誤 |
| `0x100000` | `0x1000` | `exiter_0` | — | 一律 | 有 | 寫任何值都結束模擬；`0x5555` 是成功，其他是失敗。所以沒有重開機 |
| `0x2000000` | `0x4000` | `swi_0` | — | 一律 | 有 | ACLINT，M-mode 軟體中斷 |
| `0x2004000` | `0x8000` | `mtimer_0` | — | 一律 | 有 | ACLINT，`mtimecmp` 從頭開始，`mtime` 在 `0x200bff8`，10 MHz |
| `0xc000000` | `0x600000` | `plic_0` | — | 一律 | 有 | 96 個來源（0 不用），7 個優先級 |
| `0x10000000` | `0x100` | `uart_0` | 10 | 一律 | 有 | 16550 |
| `0x10001000` | `0x1000` | `disk_0` | 1 | 有磁碟 | 有 | virtio-mmio 磁碟，以 snapshot 開啟，不會寫回映像 |
| `0x10002000` | `0x1000` | `net_0` | 2 | 有磁碟 | 有 | virtio-mmio 網路卡，連不出去 |
| `0x10003000` | `0x1000` | `disk_1` | 3 | 有第二個磁碟 | 有 | 和 `disk_0` 相同 |
| `0x11000000` + i × `0x10000` | `0x2000` | `npu` | 16 + i | 有 NPU | 有 | NPU 陣列 i：前 `0x1000` 是運算單元的暫存器，後 `0x1000` 是 DMA、中斷與 reset，表在 `platform/rv_npu.cc` 開頭 |
| `0x80000000` | `0x40000000` | `ram_0` | — | 一律 | 有 | hart 與 NPU 的 DMA 共用 |

- 位址與中斷來源夠放最多 80 個陣列；實際跑過的最多 4 個。
- 其他位址沒有東西：load 與 store 得到 access fault（`router` 回 address error）。例外是 `cbo.clean`、`cbo.flush`、`cbo.inval`，不會報錯（`platform/exceptions.toml`）。
- 開 Linux 時用 `platform/linux.py --npu 16,16` 放 NPU，device tree 會多出每個陣列的節點（`arvinsa,npu-array`），driver 在 `sw/npu/driver/`，每個陣列是一個 `/dev/npuN`。節點標了 `dma-noncoherent`：陣列看不到 hart 的 cache，所以 Linux 用 `cbo.*` 清。這是目前的做法，不是定案（D43、O13）。

## 2. 中斷

| 中斷 | 來源 | 到哪裡 |
|---|---|---|
| M-mode 軟體中斷 | `swi_0` | 每個 hart 一條 |
| M-mode 計時器 | `mtimer_0` | 每個 hart 一條。Linux 不用它，用 hart 內的 Sstc |
| 外部中斷 | `plic_0`，來源編號見第 1 節 | 每個 hart 兩個 context：hart n 的 M-mode 是 2n，S-mode 是 2n + 1 |

- **NPU 的中斷是 level**：`IRQ_STATUS & IRQ_ENABLE` 不為 0 時一直拉高，軟體要先清 `IRQ_STATUS`，再向 PLIC 回報完成。**這裡的 PLIC 不會因為線還是高的就再送一次**（實測）：軟體忘了清，或順序寫反，在這裡看不出來，在硬體上會重複中斷。
- **沒有 IMSIC 與 APLIC。** 所以沒有 MSI；核心要通知別的 hart 時得請韌體代勞。韌體的指令數每次可差到 19%（`platform/README.md`），原因推測就是代勞時的等待。`server` 與 `candidate` 級的 CPU 有 AIA 的 CSR，device tree 也照樣宣告 Ssaia。

## 3. 開 Linux 時記憶體裡放什麼

由 `platform/linux.py` 放好，不是韌體載入的。

| 位址 | 名稱 | 內容 |
|---|---|---|
| `0x1000` | `ROM` | 6 道指令與 `fw_dynamic_info`；所有 hart 從這裡開始 |
| `0x80000000` | `RAM` | OpenSBI（`fw_dynamic`，取自 `.tools/qemu`） |
| `0x80200000` | `KERNEL` | Ubuntu 26.04 的核心 |
| `0x8fe00000` | `DTB` | device tree，取自 QEMU 的 `virt`，去掉平台沒有的裝置 |
| `0x90000000` | `INITRD` | initramfs |

所以 RAM 至少要有 256 MiB 再加上 initramfs。裸機程式直接載入到自己 ELF 檔的位址，hart 從 `0x80000000` 開始。

## 4. 兩種執行方式

| | 平常 | `--icount` |
|---|---|---|
| hart 怎麼跑 | 每個 hart 一條執行緒，同時跑 | 一條執行緒輪流跑 |
| 時鐘 | 跟著開發機的時鐘 | 所有 hart 合計每執行一道指令走 1 ns；全部在 `wfi` 時直接跳到下一個事件 |
| hart 之間的記憶體順序 | 開發機（ARM）的：漏了 `fence` 會偶爾出錯，但不保證會出錯 | 沒有測 |
| 用途 | 開機、驅動程式與功能測試 | 數指令；只有這種的計數能用 |
| 可重現 | 不可 | 大致可以：有已知答案的 user 程式每次相同，kernel 與韌體會變（`platform/README.md`） |

兩種的時鐘都不是硬體的時間。`mtime` 與 `rdtime` 只能拿來讓軟體往前走，不能拿來量快慢。

**`--icount` 下，等 NPU 的迴圈執行幾道指令由模擬器決定，不能用。** 同一筆 16 個 beat 的傳輸（實測，1 個 hart）：用 `wfi` 等是 9 道指令；反覆讀 `IRQ_STATUS` 約 33 萬圈，就是 `quantum_ns` 的 1 ms，把它改成十分之一圈數也變十分之一；反覆讀 RAM 裡的結果約 7 億圈，原因沒有查。所以要數指令的程式必須用中斷加 `wfi` 等 NPU，不能輪詢（driver 就是這樣做，`make platform-traffic` 會檢查）。

## 5. 各模型做到哪裡，哪裡不準

| 模型 | 來源 | 有做的 | 沒做或不準的 |
|---|---|---|---|
| hart | qbox v7.4.6 內的 QEMU 11.0.50 加 `env/qbox/` 的修補 | RVA23S64 的指令、特權級、MMU；三級設定（`spec/isa.toml`） | 沒有 pipeline、分支預測、cache 的模型。與規格的已知差異是 `vp/isa_probe/exceptions.toml` 裡 QEMU 的項目，加上 `platform/exceptions.toml` 列的增減；11.0.50 是開發中的快照，與 11.2.0 之間其他的修正沒有逐一檢查 |
| cache 與 coherence | 沒有模型 | — | 沒有 cache，所以永遠讀不到過期的 cache 資料。**軟體漏了 `cbo.*`，在這裡結果照樣正確，在沒有 coherence 的硬體上會錯。** `make platform-coherence` 用一個 plugin 檢查 driver 有沒有做（[`coherence.md`](coherence.md)）。漏了 `fence` 則看運氣：平常模式下兩個 hart 的 store buffering 測試，600 萬次裡約 300 次出現弱順序，加了 `fence` 是 0（實測）；通知 NPU 之前漏了 `fence` 大概看不出來（推測） |
| RAM | qbox 的 `gs_memory` | 正確的內容 | 不是 LPDDR5：沒有 channel、bank、refresh，沒有頻寬上限，大家同時存取也不會互相拖慢。qbox 記的固定 10 ns 延遲沒有意義。時間模型在 E3 |
| router | qbox | 位址解碼 | 沒有仲裁、延遲、頻寬。也沒有 IOMMU（D62）與存取權限：NPU 的 DMA 能讀寫 RAM 的任何地方，也能讀寫 ROM 與一部分裝置，例如改掉 PLIC 的優先級（實測） |
| NPU 運算單元 | `open-npu` 的功能模型，直接編譯，沒有改 | INT8、INT4 與 INT8 乘 INT4 weight 的矩陣乘法，結果和它自己的測試逐 byte 相同 | 沒有 cycle。陣列邊長只能是 4、16、64。各陣列互相獨立，沒有共用的 SRAM，也沒有陣列之間的直接通道 |
| NPU 的 DMA 與暫存器 | 本專案的 `platform/rv_npu.cc` | 輸入、輸出各一個 channel，實體位址，一段連續記憶體 | 沒有 scatter-gather、虛擬位址、排隊。**DMA 寫進已經執行過的程式碼時，hart 會繼續跑舊的，`fence.i` 也沒有用**（實測），正確的軟體在這裡會錯。**這個介面是為了功能測試訂的，不是產品的介面。** LOAD 要等較舊指令時，硬體還不收資料，這裡照搬 |
| 中斷控制器、計時器、UART | qbox 包的 QEMU 裝置 | 功能 | 沒有模擬中斷延遲，看到的延遲是開發機與 `quantum_ns` 造成的；沒有 AIA |
| 磁碟、網路 | QEMU 的 virtio | 功能 | 速度就是開發機的速度；網路連不出去 |
| 結束模擬 | qbox 的 `exiter` | — | 不回應那次寫入。要等 plugin 寫完結果時 guest 會多跑一小段，核心可能印出 Oops |

因此這個平台能回答：軟體跑不跑得起來；結果對不對，但 `fence`、清中斷的錯除外，coherence 的錯要掛上檢查器才看得到；`--icount` 下，不含等待的程式執行了多少指令。NPU 做了多少命令、DMA 搬了多少 byte、清了多少 cache line（`make platform-traffic`）。CPU 一般的 load 與 store 搬了多少還不能回答。不能回答：要多久、誰在等誰、頻寬夠不夠、coherence 用哪種做法比較好。

## 6. 還沒定的

- coherence 的做法（O13）：初稿在 [`coherence.md`](coherence.md)，E4 用時間模型決定。
- IOMMU 的代價：功能平台不加（D62），用 driver 配置的連續記憶體；位址轉換的延遲在 E4 用時間模型估。
- CPU 怎麼送命令：現在由 driver 逐一寫暫存器，runtime 固定在收中斷的那顆 hart（D57）。NPU 自己從記憶體讀命令是 E4 的題目，成本見 [`../analysis/2026-12-31_llm-counts.md`](../analysis/2026-12-31_llm-counts.md) 第 4 節。
- 一個 hart 管幾個陣列、陣列幾個、多大：E4，用時間模型決定。
