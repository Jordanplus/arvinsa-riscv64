# platform/

**階段：E1 與 E2（功能平台 2026-12-30 [出關](../docs/phase_exit/e1.md)，軟體堆疊 2027-01-02 [出關](../docs/phase_exit/e2.md)）。全部是新寫的；`rv_hart.cc` 繼承 qbox 的 `QemuCpuRiscv64`，`machine.lua` 的元件用法參考 qbox 的 RISC-V 範例。**

終端平台的功能層：qbox（SystemC 與 TLM-2.0）上的 RISC-V 機器。目前有 hart、RAM、PLIC、計時器、UART、virtio 磁碟與網路卡，NPU 陣列（個數與大小可選），能跑裸機程式與 Ubuntu 26.04；Linux 透過 `sw/npu/` 的 driver 用 NPU；還沒有 IMSIC。**這一層的數字不能回答與時間有關的問題。** 位址、中斷與各模型哪裡不準，見 [`docs/arch/platform.md`](../docs/arch/platform.md)。

| 檔案 | 內容 |
|---|---|
| `rv_hart.cc` | hart 元件。用 QEMU `-cpu` 的寫法逐項指定 extension；qbox 自帶的元件沒有這個參數 |
| `machine.lua` | 機器：位址和 QEMU 的 `virt` 相同，hart 數、設定、程式、磁碟由環境變數給 |
| `rv_npu.cc` | 一個 NPU 陣列：`open-npu` 的運算單元模型（直接編譯 `.tools/open-npu` 裡的檔案，沒有複製），加上暫存器、兩個 DMA channel 與一條中斷線。暫存器表在檔案開頭 |
| `build.py` | 編譯本目錄的元件，放到 `build/platform/`；編譯選項取自 qbox 自己的建置 |
| `run.py` | 跑一支裸機程式，只輸出它的 UART；`--raw` 連 qbox 的訊息一起輸出 |
| `linux.py` | 開 Ubuntu 的核心：device tree 取自 `.tools/qemu` 的 `virt`，去掉平台沒有的裝置，加上 NPU 陣列（`--npu 16,16`） |
| `check_boot.py`、`neg_boot.py` | `make platform-boot`、`make neg-platform-boot` |
| `check_isa.py`、`neg_isa.py` | `make platform-isa`、`make neg-platform-isa` |
| `npu_test/` | 裸機程式：用 DMA 與中斷重播運算單元自己的測試向量，每個陣列由一個 hart 驅動 |
| `check_npu.py`、`neg_npu.py` | `make platform-npu`、`make neg-platform-npu` |
| `check_driver.py`、`neg_driver.py` | `make platform-driver`、`make neg-platform-driver` |
| `coherence.c` | QEMU 的 plugin：記住每條 cache line 有沒有清、有沒有失效，用錯就報告。規則見 [`docs/arch/coherence.md`](../docs/arch/coherence.md) |
| `coherence_test/` | 裸機程式：各種 load、store、`cbo.*` 與兩個方向的 DMA，並說出每一次該報告什麼 |
| `check_coherence.py`、`neg_coherence.py` | `make platform-coherence`、`make neg-platform-coherence` |
| `traffic.c` | QEMU 的 plugin：依階段與記憶體的用途，數 NPU 的命令、DMA 的 byte、`cbo.*` 與 NPU 暫存器的存取。檔案開頭有輸出格式與標記的寫法 |
| `hart.h` | 兩個 plugin 共用：讀 hart 的暫存器、換成實體位址 |
| `functions_test/` | Linux 上的小程式，12 個指令數已知的函式 |
| `traffic_test/` | 裸機程式：在 16 個階段、8 種用途裡把上面每一種都做過，並自己數一遍 |
| `check_traffic.py`、`neg_traffic.py` | `make platform-traffic`、`make neg-platform-traffic` |
| `check_model.py`、`neg_model.py` | `make platform-llm`、`make neg-platform-llm` |
| `check_agent.py`、`neg_agent.py` | `make platform-agent`、`make agent-short`、`make agent-whole`、`make neg-platform-agent` |
| `check_count.py`、`neg_count.py` | `make platform-count`、`make neg-platform-count` |
| `check_map.py`、`neg_map.py` | `make platform-map`、`make neg-platform-map`：memory map、中斷與載入位址和 [`docs/arch/platform.md`](../docs/arch/platform.md) 一致，也和 Linux 拿到的 device tree 一致。不跑模擬，1 秒內 |
| `exceptions.toml` | 和 `vp/isa_probe/exceptions.toml` 不同的地方 |

## make platform-isa

用 isa-probe 的同一支程式與規則，在 qbox 的 hart 上跑三級設定，每級兩次（開與不開 icount）。RVA23S64 必要項目只有一個具名例外：對不存在的位址做 `cbo.clean`、`cbo.flush`、`cbo.inval` 不會報錯（`Zicbom:no_memory`、`Zicbom:refused`）。`exceptions.toml` 註明它們停在哪一步，停在別處就 FAIL；探測程式的行號變了要跟著改。RAM 以外的地方對 qbox 裡的 QEMU 是同一塊，要知道 SystemC 端有沒有東西就得真的讀一次，可能改變裝置的狀態，所以不修。

非必要項目的差別：平台還沒有 IMSIC（Smaia、Ssaia）；這版 QEMU 沒有 Sdext，Sdtrig 是舊版規格。

看不到的事：沒有探測的 extension 多開了不會被發現（反向測試裡用 Zbc 示範）。

## make platform-boot

用 boot-check（`vp/boot/boot.py`）的規則，8 個 hart，三級設定各兩項：只有 `vp/boot/init.c` 的核心（每個 hart 回報的 extension 要和該級相符），以及 Ubuntu 26.04 開到 shell 並回答指令。約一分多鐘。和 boot-check 不同的是磁碟與網路卡走 virtio-mmio，中斷控制器一律是 PLIC（還沒有 IMSIC）。

磁碟的 DMA 要有 `global_peripheral_initiator` 才到得了 RAM；拿掉時核心會停在第一次讀磁碟。反向測試只改小的 Linux，沒有逐一弄壞 Ubuntu。M-mode 計時器的中斷線沒接也不會被發現：Linux 用 Sstc。

## make platform-npu

用 `open-npu` 運算單元自己的測試向量（由 `.tools/open-npu/npu-core/model/tests/cases.py` 當場產生，需要 numpy），在平台上逐 byte 比對。向量含 INT8、INT4、INT8 乘 INT4 weight（W4）、亂數指令，以及和 Gemmini RTL 比對過的矩陣乘法。六種機器：邊長 4、16、64 各一個陣列；兩個 64；四個 16；大小混合的四個。多個陣列時各由一個 hart 驅動；另有一項測試讓所有陣列同時有等待中的傳輸與結果，確認不會互相影響。每個案例回報的比對次數必須和向量推算的相同。約 15 秒。

- 陣列 i 在 `0x11000000 + i * 0x10000`，中斷是 PLIC 的 16 + i。中斷有四種原因：輸入完成、輸出完成、DMA 出錯、命令佇列空出指定的格數（E2-1 加的，driver 不必輪詢）。用 `run.py --npu 16,16` 之類的參數開。
- 沒有重播的操作逐類計數，數目不對就 FAIL：hart 的 store 做不出來的 byte enable、沒對齊的位址（bus 先擋下，另有測試）、「此時不可以有輸出」。這些由運算單元自己的測試涵蓋。
- **DMA 會等 LOAD。** 運算單元的模型任何時候都收輸入，真的硬體不會；所以 DMA 只搬已收下的 LOAD 要的列數，先等傳輸完成才送 LOAD 的軟體在這裡會停住，和硬體一樣。**看不到的一種：** LOAD 已收下、但要等較舊的指令時，硬體還不收資料，這裡的 DMA 照搬；軟體若因此先等輸入、後開輸出，在硬體上可能停住，這裡不會。
- DMA 出錯（`DMA_ERROR`）之後要 reset 那個陣列：輸出那一段已離開運算單元，不能重試。
- 陣列邊長只能是 4、16、64，是運算單元的限制。
- DMA 直接讀寫 RAM，看不到 cache 的問題（QEMU 沒有 cache）；`make platform-coherence` 才看得到。DMA 寫進 RAM 時也不會通知 QEMU，不能用來載入程式碼。

## make platform-driver

同一批測試向量，改在 8 個 hart 的 Linux 下經由 [`sw/npu/`](../sw/npu/README.md) 的 driver 執行。測試程式是小型 Linux 裡唯一的程式：載入 `npu.ko`，每個陣列開一個行程同時跑，逐 byte 比對，再試 driver 該拒絕的用法。九台機器：六台和 `make platform-npu` 相同；另外三台各讓第一個工作出錯一次（被殺掉、DMA 位址錯、沒有回應），之後的全部要正確。這三種錯是把 driver 改一行造成的，不是真的送 signal。約 1 分 10 秒。

- **和裸機測試相同的是輸出**：每個案例的預期輸出全部比對，一個 byte 都沒少，唯一的例外是 `resets` 這個案例；它在資料流中途重置陣列，driver 不提供這個操作。看暫存器、等到閒置、「此時不可以有輸出」、清 `ERROR`、運算單元會拒絕的命令、資料還沒送就被 reset 蓋過的 LOAD、匯流排會擋下的寫入也不重播，逐類計數，數目不對就 FAIL。大部分由 `make platform-npu` 在裸機上涵蓋，它自己沒重播的見上一節。
- 向量切成 1、5、40、400 個命令輪流的工作，所以有的比命令佇列長，有的要用到上一個工作留下的內容。部分工作的記憶體合成一整段：這時 DMA 要等命令全部送完才會結束，只有佇列的中斷能叫醒 driver。沒有這種工作的話，driver 忘了要這個中斷也測不出來（反向測試發現的）。
- 每段輸出後面留一列，確認沒有被寫到。
- 四個 16 的那台有 4 GiB 的 RAM，陣列用的記憶體有一部分在 4 GiB 以上；其他的 1 GiB，都在以下。
- **看不到的事**：driver 漏清 cache。這裡沒有 cache，結果照樣正確；由 `make platform-coherence` 檢查。driver 有沒有偷偷輪詢由 `make platform-traffic` 檢查。一個行程多條執行緒同時用同一個陣列、真的用 signal 殺掉執行中的程式，都沒有測。

## make platform-coherence

driver 有沒有在該清、該失效 cache 的時候做（E2-3）。平台沒有 cache，所以由 plugin `coherence.c` 記住每條 64 byte 的 line 是不是「CPU 寫過還沒清」或「NPU 寫過還沒失效」，用到就報告。五條規則、報告的意思與看不到的事，在 [`docs/arch/coherence.md`](../docs/arch/coherence.md) 第 4 節。約 3 分鐘，反向測試約 8 分鐘（其中 5 項要跑語言模型）。

- **`rules`**：先檢查 plugin 自己。裸機程式 `coherence_test/` 對 21 種 store、16 種 load（含 AMO、LR/SC、向量、`cbo.zero`、跨 line、跨分頁、經過頁表的）逐一做「有清」、「沒清」、「順序相反」等組合，共 340 個案例，並印出每次該報告的規則與位址。報告必須和它說的完全相同，順序也相同；DMA 的 byte 數與 `cbo.*` 的次數也要相符。約 1 秒。
- **`one-4` 到 `timeout` 九項**：和 `make platform-driver` 相同的機器、工作與規則，掛上 plugin 再跑一次。報告必須是 0，而且 plugin 數到的三種數目必須等於由測試工作算出來的：DMA 的 byte 數、清掉幾條髒的 line、失效幾條 NPU 寫過的 line。少看到一部分 DMA 或一部分 hart 的 plugin 不會過關；後兩種數目是獨立審查發現漏洞後加的，原本只追蹤前兩個 hart 的 plugin 也會 PASS。三台出錯的機器裡，出錯的那個工作可能做完也可能沒有，所以容許差一個工作的量。
- **拿掉 driver 的任何一次清或失效都會 FAIL**，而且資料比對仍然全部正確，可見原本的檢查抓不到。新記憶體沒有先清、程式說「沒寫過」（`kept`）其實寫過，也都會 FAIL。例外是工作結束後對輸入的那一次：NPU 只讀輸入，Linux 在那裡什麼都不做，拿掉也沒有錯。反向測試要求這一項維持 PASS，確認檢查器不會亂報。工作被殺掉之後忘了讓輸出失效也抓得到；**但失效和 reset 陣列的先後寫反抓不到**（審查時試過），因為 DMA 在這裡幾乎不花時間。
- **`llm-*`**：語言模型的 runtime 只留一層，一台邊長 16 的 INT8、一台邊長 64 的 INT4。runtime 自己說哪些列不必清，這裡檢查它說的對不對：報告必須是 0，plugin 數到的 DMA byte 數必須和 runtime 自己回報的相同，NPU 寫過的每條 line 都要失效。次數檢查（`make platform-traffic`）抓不到「改寫了 weight 卻沒說」，這是獨立審查發現的漏洞，所以加了這兩項。完整 28 層沒有試。
- plugin 的結果在模擬停止的那一刻寫好，不等行程結束：qbox 收尾時偶爾會當掉（1,100 次裡 4 次），等到最後才寫會漏掉。
- plugin 會讓機器慢約一倍，並改變多個 hart 之間的先後。已知一處 guest 看得到的差別：fault-only-first 的向量 load（`vle8ff.v`）回傳的長度變成 1，規格允許。

## make platform-traffic

數量對不對（E2-4）：NPU 的命令數與列數、DMA 的 byte 數、`cbo.*` 的次數（一次 64 byte）、NPU 暫存器的讀寫次數，由 plugin `traffic.c` 數；CPU 的指令數由 `vp/count/count.c` 數，依行程、特權級與函式分開。在 Linux 的項目裡兩個 plugin 同時掛上，並用 `--icount`。**這些是事件的數目，不是時間。**

- **`known`、`known-icount`**：裸機程式 `traffic_test/` 用兩個陣列、兩個 hart，自己數一遍做了什麼，用 plugin 的格式印出 246 行；兩邊必須逐行相同。含兩個 hart 同時做 40 萬次 `cbo.clean`、被拒絕的命令、佇列滿、一次傳輸跨三種用途、經過頁表的標記、對不存在位址的 DMA。它不輪詢，所以暫存器的讀寫次數也是已知的。
- **`one-4` 到 `mixed`**：`make platform-driver` 的六台機器與工作，結果照樣要全部正確；命令數、列數、byte 數、清除與失效的次數必須等於由工作算出來的。
- **`llm-*`**：Qwen3-0.6B 只留一層。命令、byte 與 `cbo.*` 依「提問、回答」與「輸入、輸出、weight、KV cache」分開，每一格必須等於由矩陣的形狀與 `sw/llm/matmul_npu.c` 寫明的切法算出來的。weight 只在提問階段清一次，回答階段必須是 0；KV cache 只清新 token 所在的一段；輸出在工作前不清；載入時 driver 清新記憶體的次數等於配置的大小除以 64。所以它證明「數得對、程式照說明做」，不證明那個切法是最省的：多餘的補零或重讀也算在預期之內。
- **兩個 plugin 互相核對**：`cbo.*` 的總數必須相同。兩者只共用指令的編碼規則，計數的寫法不同。
- **`functions`**：Linux 上的小程式 `functions_test/`，每一組各呼叫一個指令數已知的函式，證明 `vp/count/count.c` 的 12 組都分得開。`make platform-count` 只驗第 1、2 組。
- **driver 沒有輪詢**，用四個方法檢查，因為每一個都有抓不到的寫法。第 1、2、4 項的上限是看過正確的 driver 之後訂的，只用來抓輪詢，不是效能門檻：
  1. 處理的中斷不能比 driver 要求的事件多；讀 `IRQ_STATUS` 與 `STATUS` 的次數不能超過中斷、命令與等待解釋得了的。
  2. `llm-*` 限制核心替程式執行的指令數（每個命令 540 道、每條 line 5.5 道；正確的 driver 用掉 84% 到 97%），抓不讓出的迴圈。
  3. Linux 的模組（只有這個 driver）執行的 `pause` 與 `wrs.*` 必須是 0，所有 Linux 項目都查。迴圈裡有 `cpu_relax()` 時主要靠這一項：QEMU 遇到 `pause` 就讓出，迴圈跑的指令反而比睡著等還少，第 2 項看不到。用位址分辨是誰執行的，所以開機參數有 `nokaslr`。核心本體的只列出、不判定：那是兩個 hart 搶同一個 lock，次數看主機忙不忙，同一個項目看過 0 次也看過 1,668 次。
  4. `llm-*` 的程式睡著的次數（`getrusage` 的自願 context switch）至少要是中斷次數的 98%；正確的 driver 是 98.9% 以上。
  5. 限制：`one-*` 到 `mixed` 只有第 1、3 項，所以只讀記憶體又不讓出的迴圈，以及用核心的函式等（例如 `udelay()`），要靠 `llm-*` 抓；後者只有第 4 項看得到。用計時器睡一下再看的輪詢，審查時試過三種寫法，都只以「300 秒沒有跑完」失敗，沒有被認出是輪詢。
- **語言模型的程式和中斷在同一顆 hart**（D57），用韌體的指令數檢查：`llm-*` 每次中斷不得超過 100 道。同一顆時看過最多 6 道，不同顆時約 1,670 道，因為要請韌體叫醒另一顆。
- **軟體用不做事的指令做標記**：`slti zero, zero, N` 是階段（和 `vp/count/count.c` 相同），`slti zero, a0, N` 說從 a0 起的 a1 個 byte 是哪一種用途。沒有標記的都算第 0 階段、第 0 種。
- `make traffic-llm` 用同樣的檢查跑完整的 28 層，數字寫到 `build/llm/traffic.json`。
- **看不到的事**：hart 一般的 load 與 store 搬了多少（要有 cache 的模型，E3）；清掉的 line 有多少真的是髒的（`make platform-coherence` 的 plugin 有總數）；核心替新記憶體做的 `cbo.flush`、`cbo.zero` 有數，但沒有已知答案可比；取指令與走頁表。`cbo.*` 遇到 page fault 後重做，會算兩次。
- 「DMA 出錯的那次存取」也算進 byte 數。中斷有時會空跑一次（讀到 0），約每 7,000 次 1 次：事件剛好落在「讀」與「清」之間。
- 裸機的 `npu_test/` 會輪詢，在 icount 下慢很多，所以沒有收進檢查；2026-12-31 六台各跑過一次，全部通過（42 秒到 298 秒）。

## make platform-llm

Qwen3-0.6B 在 Linux 下執行（[`sw/llm/`](../sw/llm/README.md)），矩陣乘法由 NPU 做，和純 CPU 的參考比對（D50）。約 6 分鐘，反向測試約 13 分鐘。

- **`int8`、`int4`**：完整的 28 層，28 個 token 的 prompt，產生 16 個。NPU 與純 CPU 各開一次機，每個 token 相同，而且每一步全部 151,936 個 logit 的每個 bit 都相同（比雜湊）。
- **`layer-*`**：只留第一層與選字那一層，四種組合（INT8、INT4，邊長 64、16）。每個矩陣乘法兩種都算、當場比對。邊長 64 的兩項用比較長的 prompt，超過一塊權重與一批的大小。
- **`batch`**：兩層，同一個 prompt 一次送 32 個 token 與一次送 1 個，各開一次機，全部 logit 的每個 bit 必須相同。一次送 1 個時沒有「後面的 token」可看，所以 attention 的遮罩寫錯會不同。只有一層時看不到這種錯：前面的 token 做完 attention 的結果不會再傳給後面的。
- **轉換出來的模型檔先和公開的權重核對**，程式和 `sw/llm/convert.py` 不共用：每個整數是最接近的那個、INT4 的 scale 不比單純取最大值差、normalization 的權重逐 bit 相同、位置的 cos 與 sin 表、順序正確。模擬和轉換共用量化函式，那裡的錯只有這裡看得到。
- **矩陣乘法真的都由 NPU 做**：runtime 回報陣列送回的 byte 數，必須等於檢查程式照模型形狀另外算出的數字。只有第一個乘法用 NPU、其餘用 CPU 的程式會 FAIL。這個數字是 runtime 自己數的；由平台獨立計數的在 `make platform-traffic`。
- **浮點部分兩邊共用，寫錯時會一起錯**，所以另外和 Mac 上的模擬（`sw/llm/reference.py`）比 logit。一層時，半數以上的步驟要差 0.001 以內，每一步都要在 1 以內：實測大多在 0.0001 以內，少數步驟因為某個值剛好落在捨入的另一邊而差到約 0.4。28 層時這種差異會逐層放大，模擬自己用 float32 與 float64 算也差到約 1.7，所以只要求半數以上在 1.25 以內、全部在 3 以內。試過 9 種只發生在後面幾層的錯（例如漏掉某一層的 attention 或 MLP），每一種至少有 `int8` 或 `int4` 其中一項超出；影響更小的錯看不到。只在模擬那邊排進前 8 名的 token 也會比對。
- 需要 Mac 的 Python 有 numpy、torch、transformers、tokenizers，以及 `env/install.sh qwen3`；少了就是 NOT_RUN。
- **檢查裡的 prompt 最長只到 145 個 token**。更長的在 2026-12-31 各試過一次，程式沒有收進 repo：
  - 平台上，一卷錄音帶的 prompt（3,981 個 token），只留一層，INT8 與 INT4：NPU 與 CPU 的每個乘法都相同，送回的 byte 數也符合。各約 9 分鐘。
  - Mac 上，用一個照規格寫的簡單陣列代替平台，一層、4,090 個 token：記憶體與整數溢位的檢查（ASan、UBSan）沒有發現問題，累加值最大約 110 萬，離 INT32 的上限很遠。
  - 這麼長時不能用 0.001 的門檻：transformers 的位置表用 float32 算角度，在位置 4,000 附近差到 2.6e-4，`sw/llm/convert.py` 的表比較準。模擬換成精確的表、用 float64 算之後，INT4 的 16 步全部在 0.001 以內，INT8 剩 2 步（最大 0.35）；換之前是 6 步與 11 步不同。這個比較的 runtime 是在 Mac 上編的。
- 不檢查回答好不好，也沒有時間數據。

## make platform-agent

一輪 agent 全部在平台上走完：P1 的 Ubuntu 映像與容器裡的 Pi 照舊解題、執行工具，它的 LLM 換成同一台機器上的 [`sw/llm/`](../sw/llm/README.md)，矩陣乘法由邊長 64 的 NPU 陣列做，INT8。回答的內容照錄音帶（D46），但每個請求真的送來的文字都轉成 token，新的部分與回答的每一個 token 都真的算過，算完才回答。

- **`short`**（`make agent-short`）：兩個請求、一次工具呼叫，由錄音帶剪出來，只留模型的第一層。反向測試都用它。
- **4 題**（`make platform-agent`，連同 `short`）：整條軌跡，也只留第一層。
- **`whole-bn-fit-modify`**（`make agent-whole`）：完整的 28 層，2027-01-01 實測約 5.5 小時（模擬花的時間）。四題裡估計最快的一題：時間大多花在回答，因為回答的 token 是一個一個算的。

判定的內容：

- **步驟**：`workloads/llm.py` 的比對，工具呼叫的順序、參數、結束方式和錄音帶相同；Pi 正常結束。
- **文字**：guest 裡的 tokenizer（`sw/llm/chat.py`，只用 Python 標準函式庫）和主機上 Hugging Face 的 `tokenizers`，對每個請求真的送來的文字得到相同的 token；runtime 收到的也是這些（比雜湊）。算的必須是 Pi 送來的那份請求，不是錄音帶上的。請求轉成 ChatML 的那一段兩邊共用 `sw/llm/chat.py`，寫錯看不到。
- **工作量**：陣列送回的 byte 數，等於由 token 數與矩陣形狀算出的數字。
- **數字**：三種雜湊和同一支程式在 Mac 上算的相同，也就是逐 bit 相同：`STATES` 是各層對每一個 token 算出的結果，`HASH` 是選字用的全部 logit，`CHOSEN` 是模型自己會選的 token。只看 logit 不夠：只有一層時，陣列把前面 token 的 MLP 算錯也不會反映在 logit 上（獨立審查發現的）。Mac 那邊的乘法直接照定義算，而且每個請求都從第一個 token 重算，不用 KV cache，所以平台上「接著算」接錯了也會不同。Mac 上要用 Homebrew 的 GCC 編，並關掉浮點的向量化：Clang 或向量化會把不同的乘加合併，捨入就不同。
- **回答**：送出去的和錄音帶逐 byte 相同，而且最後一個 token 算完才送。
- **看不到的事**：`sw/llm/main.c` 與 `sw/llm/convert.py` 本身的錯，兩邊會一起錯，那是 `make platform-llm` 的工作，attention 的遮罩寫錯也是；模型自己會不會這樣回答（多半不會，D46）。主控台的紀錄含題目的文字，放在 `build/agent/`，不進 git。

需要 P1 的映像與錄音帶（`.tools/workloads/`）；以及 `gcc-16`（Homebrew，沒有釘版本）；少了就是 NOT_RUN。

## make platform-count

`make count` 的同一支 guest、同一組已知答案與規則（`vp/count/`），換成在 qbox 裡的 QEMU 上跑：8 個 hart、`server` 級、icount。約 40 秒；反向測試約 1 分 40 秒。18 項裡有 15 項和這個 QEMU 有關，`offsets`、`classes`、`share` 不碰模擬器。

- **`vp/count/count.c` 不能改。** P1 的正式重播紀錄記了它的 sha256，改一個 byte，`make replay-check` 與 `make h4` 就不收那些紀錄。這裡需要的三處差異寫在 `check_count.py` 的 `PORT`，編譯前套用在複本上：hart 上限由 64 改成 256（qbox 的機器回報 256）；不要求 x0 的 handle（這版 QEMU 給它 0，11.2.0 不會；plugin 從不讀 x0）；能分開數的函式由 3 組改成 12 組（`make platform-traffic` 要用）。
- **每次跑的數字不會完全一樣。** 同一個 guest 跑 4 次（2026-12-30）：有已知答案的行程，user 指令數完全相同；全部 user mode 差 0.001%，扣掉 idle 的 kernel 差 0.2%，**韌體（M-mode）差 19%**。平台沒有 IMSIC，核心請韌體通知別的 hart；韌體的指令大多在等，數目跟著排程變（後半句是推測）。韌體的數字不要拿來比較。
- 全程約有三分之二的時間 qbox 沒有在用 CPU，原因沒有查出來；和同步間隔（`quantum_ns` 從 0.1 到 100 ms）無關，只影響速度。
- 關機之後 guest 還會跑一小段：qbox 的 `exiter` 不回應那次寫入，核心因此多一次 access fault，並可能印出 Oops。`linux.py` 有 `--qemu` 時要等 plugin 寫完結果，不能像平常那樣直接收掉 qbox，所以看得到。只影響最後一個階段，那個階段的數字不要用。
- `rva23` 級不能用這支 guest：裡面的虛擬機器讀 `stopi`，要有 Ssaia；在 `.tools/qemu` 上也一樣。
- 超過 8 個 hart 時沒有跑過這項檢查，只確認過 12 個 hart 的編號正確。qbox 依名稱順序建立元件，所以 `machine.lua` 的 hart 名稱要補零。

## qbox 裡的 QEMU

- 是 11.0.50，上游開發中的快照，不是正式版本。修補在 `env/qbox/`：`00NN` 是讓它能用，`01NN` 是 `env/qemu/` 裡 `00NN` 的移植，`02NN` 取自 11.2.0。其中 `0201` 沒有的話，軟體根本進不了 guest mode。
- `02NN` 只補了本專案的檢查看得到的 8 處；11.0.50 與 11.2.0 之間還有其他修正，沒有逐一檢查。
- 不認得 `zicclsm` 與 `sdext` 兩個名稱，`run.py` 會略過：前者一直都有，後者沒有。
- icount 模式要用 `COROUTINE` 加 `tlm2`，或 `SINGLE`。
- 程式結束後 qbox 收尾時偶爾會當掉（約 500 次 1 次）。`run.py` 看到程式要求結束就直接收掉它；在那之前的任何錯誤仍算失敗。
