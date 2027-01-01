# 工作項清單

最後更新：2026-12-31

細列 P0–P2 與 E0–E2；E3、E4 列里程碑，等前一個階段的結果出來再展開。E 開頭的階段是 2026-12-30 改判後的平台工作（D45）。每項的「驗收」都是能執行的檢查。Phase 的完整出關條件見 [`project-plan.md`](project-plan.md) §6。

狀態：`NOT_STARTED`／`IN_PROGRESS`／`DONE`／`BLOCKED`（附原因）／`CANCELLED`（附決策編號）。

## P0 起手與環境

| ID | 工作 | 交付物 | 驗收 | 相依 | 狀態 |
|---|---|---|---|---|---|
| P0-0 | 規劃文件與目錄骨架 | 根目錄文件、ISA 初版、研究結果、HTML 報告 | 文件內的本機路徑都存在；D1–D8 各文件一致 | — | DONE（2026-12-25） |
| P0-1 | 決定 status 格式 | `flow/README.md` 記錄結論 | 使用者裁決 O9 | O9 | DONE（2026-12-25，D9：自訂） |
| P0-2 | status 共用寫出程式 | `flow/` 的程式與 schema | items 為空、checker 當掉、無狀態檔三種情況都判 FAIL | P0-1 | DONE（`make neg-status` 12/12） |
| P0-3 | 版本單一來源與環境檢查 | `env/versions.mk`、檢查程式、`Makefile` | 已裝的工具在 `make env-check` 逐項 PASS、沒裝的為 NOT_RUN；`make neg-env` 改錯任一版本必 FAIL。整體 PASS 要等 P0-4 | P0-2 | DONE（Mac：5 項 PASS、4 項 NOT_RUN；`make neg-env` 21/21。lima、Colab 的檢查項由 P0-5、P0-6 加） |
| P0-4 | Mac 端安裝 QEMU、Spike、Sail、riscv64-elf-gcc | `env/` 安裝腳本、`toolchain.md` 狀態更新 | env-check 的 Mac 子集 PASS；移除後依釘版重裝仍 PASS | P0-3 | DONE（env-check 11/11，含從零重裝；`make neg-env` 45/45） |
| P0-5 | 建立本專案自己的 lima VM | VM 定義檔 | env-check 的 lima 子集 PASS；砍掉重建後仍 PASS。不動機器上其他專案的 VM | P0-3 | DONE（2026-12-25；`make env-check-lima` 6/6，neg-env 25/25；砍掉重建後相同） |
| P0-6 | Colab 環境腳本 | 可重跑的設定腳本 | 全新 session 上基本子集 PASS；記錄 glibc 版本、session 上限與續跑方式 | P0-3 | DONE（2026-12-25；`make env-check-colab` 5/5，neg-env 21/21；記錄在 `env/README.md`，session 上限引自官方 FAQ，沒有實測） |
| P0-7 | ISA 單一來源 | `spec/` 的 extension 清單、相依閉包、QEMU 與 Spike 參數產生器、具名例外清單 | 能產生兩邊參數；例外清單每項有理由 | P0-4 | DONE（2026-12-25；`make spec-check` 16/16，`make neg-spec` 194/194；檢查抓不到的列在 `spec/README.md`） |
| P0-8 | isa-probe | `vp/` 裸機探測程式 | 必要項目在兩邊實測差異為 0；出現例外清單外的差異必 FAIL；從 `spec/` 拿掉一個 extension 必 FAIL | P0-7 | DONE（2026-12-25；`make isa-probe` 10/10，用修補過的 QEMU，見 D10 與 `env/qemu/`；QEMU 11.2.0 原版有 37 項必要行為不符，Spike 有 1 項（D11）） |
| P0-9 | 複製檔來源紀錄 | `docs/provenance.md` | 每個複製檔都有一列；程式檔沒有殘留 `cva6`、`cv64a60ax` 字樣 | 隨複製進行 | DONE（2026-12-25；3 列：UDB 清單、QEMU backport、Spike 修補裡的上下文。與 `open-riscv-cva6` 逐行比對，沒有從那裡複製檔案；`make doc-check` 的 `provenance` 項持續檢查） |
| P0-10 | 文件引用檢查 | `make doc-check` | 刪掉一個被引用的檔後必 FAIL | P0-3 | DONE（2026-12-25；`make doc-check` 5/5，`make neg-doc` 126/126，其中每個被引用的檔都逐一刪過；檢查抓不到的列在 `flow/README.md`） |
| P0-11 | P0 出關紀錄 | `docs/phase_exit/p0.md` | 乾淨 clone 重跑全部 P0 檢查 | 全部 | DONE（2026-12-25；commit `cb23455` 的乾淨 clone，工具從零重裝，全部通過） |

## P1 Functional VP 與負載特性

P1 只在 QEMU 上數指令與事件，不在現成晶片上量時間（D12）。`docs/workloads.md` 第一段已在 2026-12-26 凍結（D21）；題目清單與版本在第二段凍結（D28）；KVM 對照組的設定在 P1-9 之前另外凍結（D29）。

| ID | 工作 | 交付物 | 驗收 | 相依 | 狀態 |
|---|---|---|---|---|---|
| P1-1 | 指標、假設、門檻、量測條件凍結 | `docs/workloads.md` | 每個門檻、量法、QEMU 與 guest 的設定、選題規則都寫明並有日期，早於第一筆負載數據；裁決頁 §8 仍適用的預設值逐條寫入，不適用的列出原因；重播誤差先用非 agent 的小程式在 QEMU 的 Linux 上試過，再請使用者裁決 O18 | ~~O18~~（D17）、P1-3 | DONE（2026-12-26，D21；第二段見本節開頭） |
| P1-2 | ~~PMU 可行性試驗（R3）~~ | — | — | — | CANCELLED（D12） |
| P1-3 | RVA23 多 hart Linux 開機 | `vp/` 設定、開機檢查 | 開到 shell；guest 回報的 ISA 與 `spec/` 逐項相同；拿掉一個 extension 必 FAIL。開多 hart 前先處理上游 QEMU commit `9304830d`（TLB 資料競爭） | P0-11 | DONE（2026-12-25；`make boot-check` 6/6，neg-boot 124/124。少了就開不了機的 12 個、QEMU 照樣回報的 4 個 extension 證明不了比對會 FAIL，見 `vp/README.md`） |
| P1-4 | QEMU 對 Spike 指令數比對 | 比對程式 | bare-metal 確定性程式退休指令數完全相等 | P0-8 | DONE（2026-12-25；`make instret` 19/19，neg-instret 114/114。`minstret` 只有手冊允許的 LR/SC 重試不同（D36），其他具名差異見 `vp/instret/exceptions.toml`） |
| P1-5 | agent 軌跡錄製與重播 | `workloads/` | 映像與每個容器映像裡，凡是帶有 AES-GCM 或 SHA-2 函式的檔案都列進 `functions.py` 的清單，並記下 build ID（沒列的會算成 0 而不報錯），`sha256sum`、`_sha2` 這類不列的也寫出來（D23）；crun 容器裡用 `make count` 的同一組答案再驗一次歸屬（D18'）；icount 下每題用 5 個種子重播，達到 D17 的門檻；重播走真實 TLS 連線 | P1-1、P1-3、P1-6 | DONE（2026-12-27。四題由子代理解出並錄好（D30，`workloads/tapes.json`），各 5 次重播有效，誤差在 D32 的門檻內：題目程式最多 0.051%，kernel 佔比最多 0.68 個百分點） |
| P1-6 | 分析 plugin | 指令組成（含向量、加解密、LR/SC、AMO）、向量 load/store 的 byte 數、間接分支、特權級、page fault 種類、`sfence.vma` 次數、syscall 次數；歸屬到容器的 cgroup 與函式（H6b，位址隨機化不關），扣除 idle 與計時器中斷（定義見 `docs/workloads.md` 第 4 節） | 每支先通過已知答案測試（bare-metal 或 Linux guest，D19）；歸屬與扣除要在 Linux guest 裡用已知答案測；crun 容器在製作映像時用同一組答案再驗（D18'）；間接分支的測試要包含長距離的直接呼叫；植入計數錯誤必 FAIL | P1-3 | DONE（2026-12-26；`make count` 18/18，neg-count 123/123。歸屬到行程、cgroup、特權級，扣除計時器中斷，syscall 依編號，`share.py` 算出兩種 kernel 佔比；指令組成、向量 byte 數、間接分支、page fault 種類、`sfence.vma`，`make count`。H6b 的函式歸屬（`functions.py`）；KVM guest 分五項。crun 容器也用同一種工作量驗過（D18'）。footprint 移到 P2-11（D22）） |
| P1-7 | 在重播的 agent 負載上計數（QEMU） | 量測腳本與原始數據 | H4 有結論；H3、H5 的記憶體部分、H6a、H6b 與待量測 extension 的代理指標都有數據；扣掉的 idle 與計時器中斷有數字 | P1-1、P1-5、P1-6 | DONE（2026-12-27。H4 是 FAIL：容器 9.87%、全系統 15.16%；`docs/analysis/2026-12-27_agent-counts.md`） |
| P1-7b | ~~H1、H2 量測~~ | — | — | — | CANCELLED（D12） |
| P1-8 | ~~容器冷啟動時間~~ | — | — | — | CANCELLED（D12：只能在實機量） |
| P1-9 | KVM guest 對照組（D14） | 一頁結論與事件次數 | QEMU 裡的 KVM guest 能開機並重播負載；不能就記錄原因，沙箱只留容器 | P1-3、P1-5 | DONE（2026-12-27。能開機並重播 4 題；同一頁第 4 節） |
| P1-10 | 工具實測速度 | status.md 的速度表 | QEMU（icount、MTTCG、開關 plugin）與 Spike 的每秒指令數 | P1-6 | DONE（2026-12-27。`status.md` 的速度表，數據在 `docs/analysis/data/2026-12-27_tool-speed.json`） |
| P1-11 | 特性報告 | `docs/analysis/` 報告 | H4 有 PASS／FAIL／INCONCLUSIVE，只報告的項目有數據；待量測 extension 逐項附代理指標；列出丟棄了什麼 | P1-4、P1-5、P1-6、P1-7、P1-9 | DONE（2026-12-27。`docs/analysis/2026-12-27_p1-characterization.html`） |
| P1-12 | P1 出關 | `docs/phase_exit/p1.md` | 出關條件逐條對照 | P1-10、P1-11 | DONE（2026-12-27，PASS；commit `ede6f2a` 的乾淨 clone） |
| Gate A | 定位 go／no-go | 決議寫入 project-plan.md | 有具名的目標客戶（D13）；沒有就先修訂定位，不進 P2 | P1-12、O16 | CANCELLED（D3'） |

P1-6 的註記：`private-ai-cpu` 的文件記載 QBox 上 cache plugin 的結果不可信，原因沒寫。兩專案不互相依賴，但這個警訊要自己查證。

2026-12-30 的註記：改判（D1'、D13'、D41–D44）之後，P2 的模型工作項併入 E3、E4（D45），下面標成 CANCELLED 的各項不要照舊的內容動工；它們原本的驗收條件是為伺服器的 CPU 模型寫的。

## P2 效能模型 v0、方法驗證、風險試驗

O19（誤差門檻）要在開始前裁決；O8、O12 已裁決（D38、D39）。

| ID | 工作 | 交付物 | 驗收 | 相依 | 狀態 |
|---|---|---|---|---|---|
| P2-T | P2 工具安裝（本機 lima-x86，D40'） | 設定腳本、env-check 項目 | Yosys、sv-elab、OpenROAD、ASAP7、gem5、XS-GEM5 逐項 PASS 或記錄裝不起來的原因 | P0-6 | DONE（2026-12-28；`make env-check-lima-x86` 5/5，neg-env 21/21；sv-elab 沒裝，原因在 `toolchain.md`） |
| P2-0 | trace 擷取 | 擷取工具與格式說明 | trace 含 kernel、向量指令與分支結果；重放的指令數與 QEMU 計數一致。一個月內做不出就停，改走 execution-driven（R17） | Gate A | CANCELLED（D45：併入 E3） |
| P2-1 | 模型基底試驗（O6、O7） | 一頁比較 | 每個候選：能否建置、能否跑完同一段 Python 與 Node.js、實測速度。execution-driven 候選先做，不等 P2-0；只有 trace-driven 候選需要 P2-0 的結果 | Gate A、P2-T | CANCELLED（D45：併入 E3） |
| P2-2 | CVA6 錨點基準 | 重建 CVA6 RTL 模擬與 cycle 紀錄 | 重現 CoreMark IPC 0.80。先取回 `open-riscv-cva6` 的 submodule，在獨立副本進行，不改動原專案 | Gate A | CANCELLED（D45：併入 E3） |
| P2-3 | 模型 v0 | `model/` | CVA6 組態誤差在 O19 門檻內；拔掉一個機制 gate 必紅 | P2-1、P2-2、O19 | CANCELLED（D45：併入 E3） |
| P2-4 | OoO 錨點 | 逐項誤差表 | 有表；做不到時記錄原因，並請使用者決定是否進 P3 | P2-1 | CANCELLED（D45：併入 E3） |
| P2-5 | 取樣方法 | 取樣程式與誤差報告 | 誤差在 O19 門檻內；丟棄量有 log | P2-3；採 trace-driven 時加 P2-0 | CANCELLED（D45：併入 E3） |
| P2-6 | 試驗 A：Spike lockstep | `experiments/` 原型與一頁結論 | 能單步並輸出退休事件；植入一個錯誤時比對必 FAIL | P0-4、D38 | DONE（2026-12-27，可行；`experiments/spike-lockstep/README.md`） |
| P2-7 | 試驗 B：時序與面積 | `experiments/` 腳本、延遲與面積表 | 至少三種寬度、兩種容量，做到 global route | P2-T、D39、D40' | DONE（2026-12-28；`experiments/timing-area/README.md`；30 個組態，只有 8-wide 224 項暫存器檔沒有繞通） |
| P2-8 | 試驗 C：產能 | P4 模組清單與所需產能；`experiments/` 模組與工時紀錄 | 所需產能先寫定再開始；模組含推測狀態，通過自我檢查與植入錯誤測試；分開記錄人與 agent 的時間 | Gate A、P2-6、D39 | CANCELLED（D3'：不做 RTL） |
| P2-9 | agents/core 算法可行性 | 一頁結論 | full-system 模型實測速度、單次評估預估時間；太慢就定出替代算法 | P2-1 | CANCELLED（D45：併入 E4） |
| P2-11 | footprint（D22） | 每題碰過的不同 cache line 與分頁，指令與資料分開 | 依 cgroup 分開；通過已知答案測試。由 P2-0 的 trace 或 P2-1 選定的模型產生 | P2-0 或 P2-1 | CANCELLED（D45：併入 E3） |
| P2-10 | P2 出關、重估時程 | `docs/phase_exit/p2.md`、更新 project-plan.md | 用試驗 C 的數據重估 P3–P7 | 全部 | CANCELLED（D45：併入 E3 與 E4 各自的出關） |

P2-T 與試驗 A、B（P2-6、P2-7）可以在 Gate A 之前先跑，作法見 D38、D39、D40'。

## E0 起手

| ID | 工作 | 交付物 | 驗收 | 相依 | 狀態 |
|---|---|---|---|---|---|
| E0-1 | 釘住 `open-npu` 與 qbox 的版本 | `env/versions.mk`、env-check 的項目 | 改錯任一個 commit，`make env-check` 必須 FAIL | D41 | DONE（2026-12-30；釘 qbox v7.4.6，`make neg-env` 100/100） |
| E0-2 | 在這台 Mac 重建 `open-npu` 的環境 | 執行紀錄 | 它的 regression 14 項通過，或逐項寫明這台的 qbox 造成的差異 | E0-1 | DONE（2026-12-30；14/14 PASS，在 `.tools/open-npu`，做法見 `env/README.md`） |
| E0-3 | 終端負載文件的大綱與 O26 的題目 | `docs/workloads-edge.md` 的大綱 | 交給使用者；取用 `open-npu` 的檔案在 `docs/provenance.md` 有紀錄 | — | DONE（2026-12-30；主要設定已裁決，D46） |

## E1 功能平台

這個階段不作任何效能結論。

| ID | 工作 | 交付物 | 驗收 | 相依 | 狀態 |
|---|---|---|---|---|---|
| E1-1 | qbox 的 RVA23S64 hart 元件 | 選得到 CPU 型號的小元件 | 裸機程式跑得起來，回報的 ISA 與 `spec/isa.toml` 相符 | E0-1 | DONE（2026-12-30；`platform/rv_hart.cc`） |
| E1-2 | 在 qbox 的 hart 上跑 isa-probe | 差異表；修補或具名的例外清單 | 必要項目的差異逐項有處理；清單外的差異為 0；拿掉一個 extension 必須 FAIL | E1-1 | DONE（2026-12-30；`make platform-isa` 5/5，`make neg-platform-isa` 14/14，E1-7 補成 16/16；必要項目只有一個具名例外） |
| E1-3 | 多 hart 的平台開 Ubuntu 26.04 | 平台設定 | 開機到 shell，沿用 `make boot-check` 的檢查項目 | E1-2 | DONE（2026-12-30；`make platform-boot` 6/6，`make neg-platform-boot` 8/8；中斷控制器是 PLIC） |
| E1-4 | NPU 的記憶體映射包裝與 DMA，單一陣列與多個陣列 | TLM 模組、裸機測試 | INT8 與 INT4 的結果和 `open-npu` 運算單元自己的測試逐 byte 相同；改壞 weight、不接中斷、DMA 位址錯一格都必須 FAIL | E0-2 | DONE（2026-12-30；`make platform-npu` 6/6，`make neg-platform-npu` 30/30） |
| E1-5 | 計數 plugin 在 qbox 的 QEMU 上驗證 | 已知答案測試 | 通過；沒過就寫明不能用，並定出替代的計數方式 | E1-3 | DONE（2026-12-30；`make platform-count` 18/18，`make neg-platform-count` 13/13；韌體的指令數不能比較） |
| E1-6 | 平台文件 | `docs/arch/platform.md` | `make doc-check` 通過；memory map 與程式一致 | E1-4 | DONE（2026-12-30；`make platform-map` 4/4，`make neg-platform-map` 26/26） |
| E1-7 | E1 出關 | `docs/phase_exit/e1.md` | 出關條件逐條對照 | 全部 | DONE（2026-12-30，PASS；commit `27cd229` 的乾淨副本，八項工具全部重裝） |

## E2 軟體堆疊

只有指令數與搬運量，沒有時間。

| ID | 工作 | 交付物 | 驗收 | 相依 | 狀態 |
|---|---|---|---|---|---|
| E2-1 | Linux driver | driver 與測試程式（`sw/npu/`） | NPU 在 Linux 下做完矩陣乘法，結果和裸機測試相同 | E1-7 | DONE（2026-12-30；`make platform-driver` 9/9，`make neg-platform-driver` 41/41；漏清 cache 看不到，是 E2-3） |
| E2-2 | runtime 與模型轉換 | 把一個小型 LLM 編成 NPU 指令的工具 | NPU 路徑的輸出和純 CPU 的參考逐 token 相同 | E2-1、O26 | DONE（2026-12-31；`make platform-llm` 7/7，`make neg-platform-llm` 37/37；Qwen3-0.6B，INT8 與 INT4，`sw/llm/`） |
| E2-3 | coherence 檢查器 | `docs/arch/coherence.md` 初稿（先寫）、檢查器與植入錯誤的測試 | 拿掉 driver 的一次清 cache，必須 FAIL；正確的 driver 必須 PASS | E2-1 | DONE（2026-12-31；`make platform-coherence` 10/10，`make neg-platform-coherence` 42/42；不經過 cache 的映射會誤報） |
| E2-4 | 計數：CPU 指令、NPU 指令、DMA 搬運量、`cbo.*` 的次數與 byte 數 | 計數程式 | 各有已知答案測試；植入一個計數錯誤必須 FAIL。先確認 NPU 測試在 icount 下也通過。等 NPU 必須用中斷加 `wfi`，輪詢的圈數由模擬器決定（`docs/arch/platform.md` 第 4 節）；driver 沒有輪詢這件事也在這裡驗 | E2-2、E1-5 | DONE（2026-12-31；`make platform-traffic` 13/13，`make neg-platform-traffic` 50/50，完整的 28 層 `make traffic-llm` 2/2；數字在 `docs/analysis/2026-12-31_llm-counts.md`。NPU 的裸機測試在 icount 下六台各跑過一次，都通過） |
| E2-4a | 沒改過的資料不重清 cache（D51、D55） | driver 與 runtime 的改動 | 回答階段對 weight 的 `cbo.clean` 是 0，全程等於 weight 的大小除以 64 byte；KV cache 只清新的 token；`make platform-coherence` 仍 PASS；程式註明「沒寫過」卻寫過，必須 FAIL；新配置的記憶體沒有先清，必須 FAIL | E2-4 | DONE（2026-12-31；`make platform-coherence` 12/12，`make platform-traffic` 13/13，`make traffic-llm` 2/2，反向測試 55/55 與 58/58；數字在 `docs/analysis/2026-12-31_llm-counts.md`） |
| E2-4b | 送一個命令的成本拆開（D56） | `docs/analysis/` 的一節 | 每個命令約 520 道核心指令，分成檢查與複製命令、寫 register、中斷、喚醒、清 cache 各多少；做法是每次只改 driver 的一處，看指令數的差；各部分加起來與總數差多少要寫明；結果交使用者決定要不要改 NPU 或 driver | E2-4a | DONE（2026-12-31；`docs/analysis/2026-12-31_llm-counts.md` 第 4 節。做法改成用 plugin 按函式分開數，和計數程式差約 0.2%；幾種改法另外實際改了量。使用者裁決見 D57） |
| E2-4c | 程式固定在收 NPU 中斷的那顆 hart（D57） | runtime 的改動 | `make platform-traffic` 查韌體的指令數，每次中斷不超過 100 道；固定在別顆 hart 必須 FAIL；28 層的計數重跑 | E2-4b | DONE（2026-12-31；`make platform-traffic` 13/13、`make neg-platform-traffic` 59/59；回答階段每個 token，核心與韌體的指令從 210 M 降到 164 M（INT8）、從 219 M 降到 158 M（INT4）） |
| E2-5 | 一輪 agent 走通 | 重播紀錄 | LLM 產生工具呼叫、CPU 執行工具、結果送回；工具那一半沿用 P1 的 4 題，步驟與錄音帶相同 | E2-2 | DONE（2027-01-01；`make platform-agent` 5/5，`make neg-platform-agent` 21/21；模型只用第一層。完整 28 層的一題 `make agent-whole` 1/1） |
| E2-6 | 終端負載文件凍結 | `docs/workloads-edge.md` | 使用者核定；早於任何時間數據 | E2-5 | DONE（2027-01-01；第一段已凍結，D58 到 D61；第二段在 E3 凍結，O29） |
| E2-7 | E2 出關，含 O24 的結論 | 出關紀錄 | 出關條件逐條對照 | 全部 | IN_PROGRESS（O24 已裁決，D62。2027-01-01 從 `f6c2f68` 的乾淨 clone 重跑，11:22 因電力不足中止：跑完的全部通過。還沒跑完、要重跑的是 `make neg-platform-llm`、`neg-count`、`neg-boot`、`platform-agent`、`neg-platform-agent`；之後寫 E2 的出關紀錄並交獨立審查。紀錄暫存在本機的 build 目錄，不進 git） |

## E3、E4（里程碑）

| 里程碑 | 內容 | 進入前提 | 期間要裁決 |
|---|---|---|---|
| E3 | 時間層 v0：基底試驗、LPDDR5、cache 與 coherence、CPU 與 NPU 的時間模型 | E2 出關 | O6、O7、O29 |
| E4 | 架構探討與平台架構規格的第一版 | E3 出關 | O13、O1、O2、O10 |

E4 是最後一個階段。P3 併入 E4（D45）；P4 到 P7（RTL 到 IP release）取消（D3'）。
