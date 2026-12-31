# CPU 與 NPU 之間的 coherence

最後更新：2026-12-31　狀態：**初稿（E2-3）。做法還沒定（O13），E4 用時間層的數據定案。這份文件沒有任何時間數據。**

CPU 與 NPU 共用 LPDDR5（D43）。CPU 有 cache，NPU 的 DMA 直接讀寫記憶體，所以兩邊看到的可能不是同一份資料。這份文件說有哪幾種做法、現在用哪一種、檢查器怎麼判斷軟體對不對，以及時間層要建模什麼。

## 1. 問題

交接有兩個方向，各有自己的錯：

| 方向 | 可能出什麼錯 | 軟體該做的事 |
|---|---|---|
| CPU 寫，NPU 讀（輸入、weight） | 新資料還在 cache，NPU 從記憶體讀到舊的 | 寫完之後、NPU 讀之前，清（`cbo.clean`） |
| NPU 寫，CPU 讀（輸出） | cache 裡是舊的，CPU 讀不到新的 | NPU 寫完之後、CPU 讀之前，讓它失效（`cbo.inval`） |
| NPU 寫的地方，CPU 先前寫過 | cache 晚一點才把舊的那條 line 寫回記憶體，蓋掉 NPU 的結果 | NPU 寫之前，清 |

- 單位是 cache line，64 byte（`docs/arch/isa-extensions.md`）。同一條 line 裡只要有別的資料，也會一起受影響。
- 失效要在 NPU 寫完**之後**做。之前做的不算數：hart 隨時可能因為預取或推測執行，把舊的 line 再抓進 cache。
- **功能平台看不到這些錯。** QEMU 沒有 cache，漏了任何一步，結果照樣正確。實測：拿掉 driver 三次清 cache 裡的任何一次，`make platform-driver` 的資料比對全部通過。

## 2. 候選做法

取自 2026-12-30 分析頁第 7 節（`docs/analysis/2026-12-30_edge-ap-npu-vp-integration.html`），那裡有出處與查證狀態。

| | 做法 | 優點 | 代價 |
|---|---|---|---|
| C0 | 軟體維護：NPU 不參與 coherence，driver 用 `cbo.*` 清與失效 | 硬體最簡單；Linux 的 DMA API 直接支援 | 每次交接都要逐條 line 清；漏一步就是難查的錯 |
| C1 | I/O coherent：NPU 的讀會 snoop CPU 的 cache，寫會讓它失效 | 軟體不用清，錯誤類型少很多 | 每筆 DMA 都要經過 snoop 或目錄，weight 的大流量也要付 |
| C2 | 完全 coherent：NPU 有自己的 cache 並參與協定 | — | 運算單元的 scratchpad 由軟體管理，不是 cache，得不到對應的好處。**不建議** |
| C3 | 混合：weight 走不經 snoop 的路徑，其餘走 I/O coherent | 大流量不付 snoop 的代價，小而頻繁的交接不用清 | NPU 要兩種記憶體埠；軟體要保證 weight 沒有人在寫 |

- **現在用 C0**，因為平台上只有它不需要新的硬體模型：device tree 標 `dma-noncoherent`，Linux 就用 `cbo.*`。這不是定案。
- **起始假設是 C3**（O13），由時間層決定。C0、C1、C3 都要建模，可以切換（E3 出關條件 4）。
- C1 與 C3 都不免除記憶體順序：通知 NPU 之前的 `fence`，三種做法都需要。

### 協定

O13 分成兩題：叢集內（L1、L2、L3 之間）與對外（到記憶體控制器與 NPU）。

| 候選 | 用在哪裡 | 要先弄清楚的 |
|---|---|---|
| TileLink TL-C | 叢集內 | NPU 這種不快取的主控怎麼接 |
| CHI | 叢集內與對外 | 開源的實作有哪些、授權如何（O13 要求先盤點，**還沒做**） |
| AXI4 | 只能對外 | 不帶 snoop，不能當多核一致性協定 `[microarch 質疑]`；C0 夠用，C1 不行 |

功能層不需要選協定，它只看軟體有沒有做該做的事。

## 3. 現在的 driver（C0）

`sw/npu/driver/npu.c` 的 `npu_sync()` 對每個工作做四次，用 Linux 的 DMA API：

| 時機 | 對象 | 方向 | Linux 實際執行 | 拿掉會怎樣 |
|---|---|---|---|---|
| 執行前 | 輸入 | `DMA_TO_DEVICE` | `cbo.clean` | NPU 讀到舊資料 |
| 執行前 | 輸出 | `DMA_FROM_DEVICE` | `cbo.clean` | 舊的 line 之後可能蓋掉結果 |
| 執行後 | 輸入 | `DMA_TO_DEVICE` | 什麼都不做 | 沒有影響，NPU 只讀輸入 |
| 執行後 | 輸出 | `DMA_FROM_DEVICE` | `cbo.inval` | CPU 讀到舊資料 |

「實際執行」與「拿掉會怎樣」都由檢查器觀察到（`make neg-platform-coherence`）。第三次照樣寫著，因為 DMA API 要求成對，換了硬體或有 bounce buffer 時就不是空的。

工作執行中，程式不可以碰工作裡的那些 cache line（`sw/npu/driver/npu.h`）。

## 4. 檢查器

`platform/coherence.c` 是 QEMU 的 plugin，看每個 hart 的 load、store 與 `cbo.*`；NPU 的 DMA 由 `platform/rv_npu.cc` 在每次存取前通知它。它替 RAM 的每條 cache line 記兩個狀態：

| 狀態 | 意思 | 何時設定 | 何時清除 |
|---|---|---|---|
| DIRTY | CPU 寫過，還沒清 | 任何 store、`cbo.zero` | `cbo.clean`、`cbo.flush`、`cbo.inval` |
| STALE | NPU 寫過，還沒失效 | NPU 的 DMA 寫 | `cbo.inval`、`cbo.flush`、`cbo.zero`（整條 line 都是新的） |

違反這五條就報告，附上 line 的位址，以及是哪個陣列，或哪個 hart 的哪道指令（`cbo.*` 與 `sc` 只有 hart）：

| 規則 | 意思 |
|---|---|
| `npu-read-dirty` | NPU 讀到 DIRTY 的 line |
| `npu-write-dirty` | NPU 寫到 DIRTY 的 line |
| `cpu-read-stale` | CPU 讀到 STALE 的 line |
| `cpu-write-stale` | CPU 寫 STALE 的 line 的一部分，其餘的舊資料可能跟著寫回 |
| `inval-dirty` | 對 DIRTY 的 line 做 `cbo.inval`，CPU 寫的可能遺失 |

- **報告的意思是「某種 cache 會出錯」，不是「某顆特定的 CPU 一定會錯」。** 檢查器沒有容量與替換的模型，只要規格允許出錯就報。所以它不能用來算出錯的機率，也不能用來算代價。
- 報告一次之後，那條 line 當作已經修好，一個錯對一條 line 只報一次。檔案最多列 1,000 筆，總數另外記。
- 判斷以整條 line 為單位，比真的會出錯的情況嚴。例如把一條 STALE 的 line 用好幾道 store 整條蓋掉，或對內容已經不要的緩衝區做 `cbo.inval`，實際上沒有害處，也會報。
- 計畫只要求第一條規則（E2 出關條件 2）；其餘四條是同一份狀態就能判斷的，一起做。

**會誤報的情況：不經過 cache 的映射。** 檢查器把所有記憶體都當成有 cache。driver 若改用 `dma_alloc_coherent`（Svpbmt 的 NC 映射），不必清也是對的，檢查器仍會報（審查時實測 92,569 筆）。那時要先讓它認得記憶體的類型。

**看不到的事：**

- 工作失敗後，driver 先讓輸出失效、才 reset 陣列：陣列在兩者之間還可能寫，但平台的 DMA 幾乎不花時間，碰不到這個空檔。現在的 driver 順序是對的（先 reset）。
- 漏了 `fence`，或 `cbo.*` 與通知 NPU 的順序沒有用 `fence` 保證。
- 指令的抓取，以及 MMU 走頁表的讀取。
- QEMU 自己的裝置（virtio 磁碟）：當作 coherent，和 device tree 寫的相同。
- CPU 在 NPU 執行中去碰工作的記憶體：只有剛好違反上面的規則時才看得到，沒有「這段現在屬於誰」的狀態。
- hypervisor 的 `hlvx`，以及 `hlv`、`hsv` 跨分頁時的第二頁。平台上目前沒有軟體用它們碰 NPU 的記憶體。
- `cbo.*` 或 `sc` 的位址帶標籤（pointer masking，Ssnpm）時轉換不出來。這會計入錯誤，檢查因此 FAIL，不會靜靜略過；其他 load、store 不受影響。
- 沒有權限的 `cbo.*` 會 trap，但仍被算成做了；失敗的 `sc` 仍被算成寫了。後者是因為 QEMU 對 `sc` 要求記憶體通知時會誤把 RAM 當裝置。前者可能漏報，後者可能誤報；目前的軟體兩種都沒有遇到。
- 多個 hart 同時跑時，通知在存取之後才到，兩者之間別的 hart 可能插進來。同一條 line 由兩個 hart 沒有同步地交接時，判斷可能不準；有同步的不受影響（推測，沒有另外測）。

`make platform-coherence` 與反向測試怎麼跑、看什麼，見 [`platform/README.md`](../../platform/README.md)。

## 5. 時間層要建模什麼（E3）

| 項目 | C0 | C1 | C3 |
|---|---|---|---|
| 逐條 line 執行 `cbo.*` 的指令與等待 | 有 | 沒有 | 沒有 |
| 髒資料寫回記憶體的頻寬 | 有，集中在交接時 | 有，由 snoop 觸發 | 有，weight 除外 |
| 每筆 DMA 的 snoop 或目錄查詢 | 沒有 | 全部 | 只有 weight 以外的 |
| 失效後 CPU 重新讀回的 miss | 有 | 有 | 有 |

- 輸入是 E2-4 的計數：`cbo.*` 的次數與 byte 數、DMA 的 byte 數，依輸入、輸出、weight 分開。
- 沒有外部的錨點（R18）。只做已知答案測試：固定次數的交接，snoop 與失效的次數要對（`project-plan.md` §5）。
- 要特別看 weight：現在的 driver 每個工作都把 weight 當輸入再清一次，即使它從載入之後就沒有人寫過。實測（2026-12-31，一次性，Qwen3-0.6B 只留一層、INT8、28 個 token 的 prompt 產生 2 個 token，連開機在內）：5,587,480 次 `cbo.clean`，其中只有 2,693,384 次的 line 真的是髒的。產生的 token 愈多，重複的比例愈高。這部分代價改用「weight 只清一次」的 driver 就能省下，不需要 C3 的硬體。**所以比較三種做法時，C0 要用改過的 driver，不能用現在這個當對照。** 使用者 2026-12-31 裁決照這樣改（D51），還沒實作（E2-4a）。

## 6. 還沒定的

- C0、C1、C3 選哪一個，以及協定（O13）：E4。
- 開源 CHI 資源的盤點（O13）：E3 開始之前。
- 有 IOMMU 時（O24），DMA 用虛擬位址，檢查器要改在轉換之後記錄。
