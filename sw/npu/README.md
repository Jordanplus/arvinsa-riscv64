# sw/npu/

**階段：E2。Linux 用 NPU 陣列的軟體，全部是新寫的。這裡是 driver（E2-1）；用它執行語言模型的程式在 [`../llm/`](../llm/README.md)（E2-2）。**

| 檔案 | 內容 |
|---|---|
| `driver/npu.c` | 核心模組，每個陣列是一個 `/dev/npuN` |
| `driver/npu.h` | 程式怎麼用它：三個 ioctl 與 `mmap` |
| `kmod.py` | 在 Mac 上編出 `build/sw/npu/npu.ko`，照核心自己的 Makefile 的步驟，不需要 VM；先跑 `env/install.sh linux-headers` |
| `test/` | `make platform-driver` 的測試程式，是小型 Linux 裡唯一的程式 |

## driver 的做法

- **一次一個程式。** 第二個 `open` 得到 `EBUSY`。`open` 會 reset 陣列；同一次 `open` 裡，scratchpad、accumulator 與 weight 留到下一個工作。
- **記憶體由 driver 配置**（`NPU_ALLOC`），實體連續，程式用 `mmap` 拿到，仍然經過 cache。沒有 IOMMU（O24）。一塊能多大看核心當時有沒有連續的記憶體：核心預設留 32 MiB（CMA），更大的要用開機參數 `cma=` 留。試過的：`cma=768M` 拿到 640 MiB，`cma=1600M`（RAM 8 GiB）拿到 1,536 MiB，內容與 NPU 的結果都對；`cma=1G` 要整整 1,024 MiB 會得到 `ENOMEM`，要留餘裕。
- **程式之間的隔離**：`/dev/npuN` 預設只有 root 能開。reset 不會清 scratchpad 與 accumulator，所以 driver 記住 `open` 之後寫過哪些列，讀到沒寫過的列就 `EINVAL`；規格 5.2 節本來就不准讀。這是獨立審查發現的洞：原本下一個程式讀得到上一個的結果。**driver 沒有限制一個程式能配多少記憶體**，工作最多 100 萬個命令，很大的工作在清 cache 的那一段不理會 kill。
- **一個工作**（`NPU_RUN`）是一串命令，加上輸入與輸出各放在哪幾段記憶體。每個命令先照運算單元的規格檢查，合計的資料量也要剛好，不合就 `EINVAL`，什麼都不會發生；所以程式寫錯不會讓陣列停住。
- **cache**：工作開始前清輸入與輸出的那幾段，結束後讓輸出的那幾段失效，用 Linux 的 DMA API。device tree 標了 `dma-noncoherent`，核心就用 `cbo.*` 做。程式可以在每一段填 `kept`，表示前面多少列從上次清過之後沒有寫過，driver 就不再清那些（D51、D55）；新配置的記憶體由 driver 先清一次，所以填錯只會影響自己的資料。漏了一次在平台上看不出來，由 `make platform-coherence` 檢查。這是目前的做法，不是定案（D43、O13），見 [`docs/arch/coherence.md`](../../docs/arch/coherence.md)。
- **等待一律靠中斷**，不輪詢（[`docs/arch/platform.md`](../../docs/arch/platform.md) 第 4 節）。為此包裝多了一個中斷：命令佇列空出指定的格數（`QUEUE_WAIT`）。driver 沒有另外輪詢，由 `make platform-traffic` 在 icount 下檢查。
- 10 秒沒有任何中斷就 reset 陣列並回 `ETIMEDOUT`。DMA 出錯回 `EIO`，工作執行中程式被殺掉回 `EINTR`，也都會 reset。
- 授權是 GPL-2.0：用到只給 GPL 模組的核心函式。公開的 repo 裡是完整的原始碼（D53、D54）。
