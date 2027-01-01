# 現況

最後更新：2027-01-02

**2026-12-31：目標定為在虛擬平台上做 CPU 加 NPU 加 DDR 的模型層級架構探討，不做商用 IP，也不做 RTL（D3'）。** P4 到 P7、Gate A 與試驗 C 取消；E2 到 E4 照原計畫。下面提到 RTL、客戶與 Gate A 的地方是改判前的紀錄。

**2026-12-30 改判：方向改為終端（edge）的 application processor 加 LPDDR5 加 NPU 的虛擬平台，用來探討終端 AI 應用（D1'、D41–D44）。** 以本專案為主體，`open-npu` 的 NPU 模型只讀取用；CPU 是多核，只做大核、不做小核，不做 SMT；寬度、後端結構與三層 cache 都對齊 Arm Cortex-A725（D44'）；CPU 與 NPU 共用 LPDDR5，要有 coherence 架構。核心型態與參考核心照 Arm Cortex-A725：前端循序、後端亂序（D16'）。階段是 E0 到 E4（D45）。**E0 完成（[出關紀錄](docs/phase_exit/e0.md)），E1 完成（[出關紀錄](docs/phase_exit/e1.md)）**：平台能用 8 個 hart 開 Ubuntu 26.04，裸機程式能用一個或多個 NPU 陣列做矩陣乘法。**E2 完成（2027-01-02，[出關紀錄](docs/phase_exit/e2.md)）**，六個條件都通過，其中兩個有限定：agent 送出的文字照錄音帶，4 題只用模型的第一層；終端負載只凍結了第一段。Linux 程式能透過 driver 用 NPU（E2-1，[`sw/npu/README.md`](sw/npu/README.md)），結果和裸機相同；Qwen3-0.6B 能在平台的 Linux 上執行，矩陣乘法都由 NPU 做，每個 token 與 logit 都和純 CPU 的參考相同（E2-2，[`sw/llm/README.md`](sw/llm/README.md)）；driver 漏清 cache 抓得到（E2-3，[`docs/arch/coherence.md`](docs/arch/coherence.md)）；搬運量、`cbo.*` 與指令數量得到（E2-4，[`docs/analysis/2026-12-31_llm-counts.md`](docs/analysis/2026-12-31_llm-counts.md)）；Pi 與它的 LLM 在同一台平台上走完 P1 的 4 題，步驟和錄音帶相同，模型只用第一層（E2-5，[`platform/README.md`](platform/README.md)）；終端負載的定義與門檻已凍結第一段（E2-6，[`docs/workloads-edge.md`](docs/workloads-edge.md)）。還沒有 LPDDR5、coherence 與時間模型。分析與草案在 [`docs/analysis/2026-12-30_edge-ap-npu-vp-integration.html`](docs/analysis/2026-12-30_edge-ap-npu-vp-integration.html)。下面是改判之前的現況，仍然有效。

**P0 完成（2026-12-25，[出關紀錄](docs/phase_exit/p0.md)）：三個平台的環境、ISA 單一來源、isa-probe、出處紀錄與文件檢查都在乾淨 clone 重跑通過。QEMU 11.2.0 找到 37 項 RVA23S64 必要行為與手冊不符，已依 D10 用 35 個修補修好（另有 1 個修補處理多 hart 的 TLB 資料競爭）；Spike 找到 1 項，也比照修補（D11）。P1 完成（2026-12-27，[出關紀錄](docs/phase_exit/p1.md)；P1-2、P1-7b、P1-8 由 D12 取消）；P1-6 的 plugin（把指令歸屬到行程、cgroup、函式與 KVM guest，並分類計數，`make count`）在小型 Linux guest 裡通過已知答案測試，在完整的 Ubuntu 裡也與核心的 `perf` 相符，QEMU 能以 8 個 hart 開 Ubuntu 26.04 到 shell，54 段裸機程式在 QEMU 與 Spike 的退休指令數一致，只有手冊允許的 LR/SC 重試不同（D36）。** 4 題 agent 負載已在 QEMU 裡重播並計數：H4 是 FAIL（kernel 佔 9.87%，門檻 20%）。還沒有模型、沒有 RTL，也沒有任何時間數據。

| 檢查 | 結果（2026-12-26；`env-check`、`neg-env`、`doc-check` 與 `neg-doc` 是 2026-12-31，`neg-status` 與 `open-npu` 是 2026-12-30，重播與 H4 的四列是 2026-12-27；lima 與 Colab 兩列是 2026-12-25。沒有註明平台的在 Mac） |
|---|---|
| `make env-check` | PASS，36/36；QEMU 與 Spike 是修補後從原始碼重裝的；E0 加了 qbox、內含的 QEMU 與它的修補、`open-npu`、aarch64 的編譯器，E2-1 加了 Linux 的 header，E2-2 加了 Qwen3-0.6B |
| `make neg-env` | 123/123 PASS，36 個項目都有案例 |
| `open-npu` 自己的 regression（`--full`） | 14/14 PASS，在 `.tools/open-npu`，用本專案釘的 qbox；做法見 `env/README.md`。只證明環境重建成功，不是本專案的平台 |
| `make env-check-lima` | PASS，6/6，反向測試 25/25；VM 砍掉重建後結果相同 |
| `make env-check-colab` | PASS，5/5，反向測試 21/21 |
| `make env-check-lima-x86` | PASS，5/5，反向測試 21/21（2026-12-28）：Yosys、OpenROAD、ASAP7、gem5、XS-GEM5；VM 之後已刪除，要用時重建 |
| `make neg-status` | 12/12 PASS |
| `make spec-check` | PASS，16/16；對照 UDB、QEMU 內建 CPU 與三個工具的回報 |
| `make neg-spec` | 194/194 PASS |
| `make isa-probe` | PASS，10/10；206 個探測，其中 127 個屬於必要 extension，2 個工具、3 級設定。三級的必要項目在 QEMU 與 Spike 都通過；非必要項目的已知差異列在 `vp/isa_probe/exceptions.toml` |
| `make neg-isa-probe` | 逐一移除 extension 230/230、移除檢查的反向測試 47/47、isa-probe 的反向測試 329/329 |
| `make platform-isa` | PASS，5/5（2026-12-30）；qbox 平台的 hart，206 個探測，三級設定，各跑開與不開 icount |
| `make neg-platform-isa` | 16/16 PASS |
| `make platform-boot` | PASS，6/6（2026-12-30）；qbox 平台，8 個 hart，三級各開一次只有 `init.c` 的核心與一次 Ubuntu 26.04 |
| `make neg-platform-boot` | 8/8 PASS |
| `make platform-npu` | PASS，6/6（2026-12-31）；`open-npu` 運算單元（規格書 1.4）自己的測試向量，INT8、INT4 與 INT8 乘 INT4 weight，在平台上用 DMA 與中斷重播，逐 byte 相同；單一陣列三種大小，多個陣列三種組合 |
| `make neg-platform-npu` | 34/34 PASS；其中 7 項是獨立的反向驗證找出漏洞後補的，3 項是 E2-1 加的佇列中斷 |
| `make platform-driver` | PASS，9/9（2026-12-31）；同一批向量在 8 個 hart 的 Linux 下經由 driver 執行，逐 byte 相同；含三種出錯後的復原。漏清 cache 由 `make platform-coherence` 檢查，其他限制在 `platform/README.md` |
| `make neg-platform-driver` | 43/43 PASS |
| `make platform-coherence` | PASS，12/12（2026-12-31）；driver 該清、該失效 cache 的地方都做了。檢查器自己先通過 340 個已知答案的案例。規則與看不到的事在 `docs/arch/coherence.md` |
| `make neg-platform-coherence` | 55/55 PASS；其中一部分是三次獨立審查找出漏洞後補的 |
| `make platform-llm` | PASS，7/7（2026-12-31）；Qwen3-0.6B，INT8 與 INT4，在平台的 Linux 上，NPU 與純 CPU 的每個 token、每個 logit 的每個 bit 都相同；浮點部分和 Mac 上的模擬比對。限制列在 `platform/README.md` |
| `make neg-platform-llm` | 37/37 PASS；其中 5 項是獨立的反向驗證找出漏洞後補的 |
| `make platform-count` | PASS，18/18（2026-12-30）；`make count` 的 guest 與已知答案，在 qbox 平台上跑。限制列在 `platform/README.md` |
| `make neg-platform-count` | 13/13 PASS |
| `make platform-traffic` | PASS，13/13（2026-12-31）；NPU 的命令、DMA 的 byte 數、`cbo.*` 與 CPU 指令數，各有已知答案；driver 等 NPU 時沒有輪詢。限制列在 `platform/README.md` |
| `make neg-platform-traffic` | 59/59 PASS |
| `make traffic-llm` | PASS，2/2（2026-12-31）；完整的 28 層，INT8 與 INT4，數字在 [`docs/analysis/2026-12-31_llm-counts.md`](docs/analysis/2026-12-31_llm-counts.md)。是事件的數目，不是時間 |
| `make platform-map` | PASS，4/4（2026-12-31）；`docs/arch/platform.md` 的表和平台程式、device tree 一致 |
| `make neg-platform-map` | 34/34 PASS |
| `make platform-agent` | PASS，5/5（2027-01-01；乾淨副本重跑 4 小時 25 分，當時還有別的檢查在跑）；Pi 在平台的 Ubuntu 裡解 P1 的 4 題，LLM 是同一台平台上的 Qwen3-0.6B，只用第一層。步驟和錄音帶相同，每個 token 都由 NPU 陣列算過，數字和 Mac 上的參考逐 bit 相同。回答的內容照錄音帶（D46）。看不到的事在 `platform/README.md` |
| `make agent-whole` | PASS，1/1（2027-01-01）；`bn-fit-modify`，完整的 28 層：6 次回答，prompt 共算 4,900 個 token、回答 1,739 個，陣列寫出 51.6 GB。每個 token 每一層的輸出、logit、模型自己會選的 token，都和 Mac 上的參考逐 bit 相同。連同比對跑了 19,783 秒，這是模擬花的時間，不是平台的效能 |
| `make neg-platform-agent` | 21/21 PASS（2027-01-02，乾淨副本一次跑完）；3 項是獨立審查找出漏洞後補的 |
| `make doc-check` | PASS，5/5：文件引用的檔案、finding、編號、make target 都存在，複製檔有出處 |
| `make neg-doc` | 345/345 PASS（2027-01-02）；刪了也看不出來的檔案逐一印出 |
| `make boot-check` | PASS，6/6；三級各開一次 Ubuntu 26.04 與一次只有 `init.c` 的核心，8 個 hart。核心與韌體都不會回報的 extension 沒有比對，逐項列在 evidence |
| `make neg-boot` | 124/124 PASS |
| `make instret` | PASS，19/19；54 段程式，三級，`minstret` 只有手冊允許的 LR/SC 重試不同，其他已知差異列在 `vp/instret/exceptions.toml` |
| `make neg-instret` | 114/114 PASS；少了的案例是已修好的例外（D36） |
| `make count` | PASS，18/18；Ubuntu 的核心加一個自己寫的程式，8 個 hart，`server` 級。還沒證明的列在 `vp/README.md` |
| `make neg-count` | 124/124 PASS（2027-01-01） |
| `make llm-check` | PASS，6/6；錄製與重播伺服器，用假的 API，不花錢 |
| `make neg-llm` | 49/49 PASS |
| `make replay-check` | PASS，12/12，另有 4 項只報告；4 題各 5 個種子 |
| `make neg-replay` | 82/82 PASS |
| `make h4` | 判定得出：H4 是 FAIL，2/2 |
| `make neg-h4` | 53/53 PASS |
| `python3 experiments/spike-lockstep/check.py` | 234/234 PASS；試驗 A，拋棄式原型。2 支程式乘 3 級的基準、226 個植入的錯誤、2 個必須放過的合法改動 |
| 裸機程式（一次性，未納入 repo） | 同一支程式在 QEMU、Spike、Sail 都通過，QEMU 與 Spike 另以 `spec/` 產生的三級設定跑過；故意弄壞的版本都失敗 |

## 工具實測速度（P1-10，2026-12-27，Apple M5）

| 跑什麼 | 設定 | 速度 | 重複 |
|---|---|---|---|
| 裸機混合運算 | Spike，1 個 hart | 每秒 10.3 億道 | 3 次 |
|  | Spike，8 個 hart 合計 | 每秒 10.2 億道 | 3 次 |
|  | QEMU icount，1 個 hart | 每秒 39.7 億道 | 3 次 |
|  | QEMU icount，8 個 hart 合計 | 每秒 39.7 億道 | 3 次 |
|  | QEMU MTTCG，1 個 hart | 每秒 46.0 億道 | 3 次 |
|  | QEMU MTTCG，8 個 hart 合計 | 每秒 237.7 億道 | 3 次 |
| 重播 `cancel-async-tasks` | QEMU icount 加計數 plugin | 每秒 2.6 億道（全程 259 秒） | 2 次 |
|  | QEMU icount，沒有 plugin | 約每秒 4.4 億道（全程 152 秒） | 2 次 |
|  | QEMU MTTCG，沒有 plugin | 全程 152 秒；沒有指令數 | 2 次 |
| 重播 `fix-ocaml-gc` | QEMU icount 加計數 plugin，5 個同時跑，部分時間另有 1–4 個別的執行 | 每個每秒 2.0 億道（全程約 3 小時 47 分） | 5 次 |

除了最後一列，一次只跑一個。`cancel-async-tasks` 的指令有 73% 是 Ubuntu 開機。計數 plugin 讓它的全程時間變成 1.7 倍；沒有 plugin 的指令數沒有量，假設相同。程式與全部數字在 [`2026-12-27_tool-speed.json`](docs/analysis/data/2026-12-27_tool-speed.json)。

## Phase 狀態

| Phase | 內容 | 狀態 | 出關紀錄 |
|---|---|---|---|
| P0 | 起手與環境 | PASS | [`docs/phase_exit/p0.md`](docs/phase_exit/p0.md) |
| P1 | Functional VP 與負載特性 | PASS | [`docs/phase_exit/p1.md`](docs/phase_exit/p1.md) |
| P2 | 效能模型 v0、方法驗證、風險試驗。模型併入 E3（D45）；試驗 A、B 已完成，試驗 C 取消（D3'） | NOT_STARTED | — |
| P3 | DSE 與規格 v1.0 凍結。併入 E4（D45） | NOT_STARTED | — |
| E0 | 起手：釘住 `open-npu` 與 qbox 的版本，重建環境 | PASS | [`docs/phase_exit/e0.md`](docs/phase_exit/e0.md) |
| E1 | 功能平台：qbox 上的 RVA23S64 多 hart 加 NPU 模型 | PASS | [`docs/phase_exit/e1.md`](docs/phase_exit/e1.md) |
| E2 | 軟體堆疊：driver、runtime、小型 LLM 與一輪 agent 走通 | IN_PROGRESS | — |
| E3 | 時間層 v0：LPDDR5、cache 與 coherence、CPU 與 NPU 的時間模型 | NOT_STARTED | — |
| E4 | 架構探討 | NOT_STARTED | — |

沒有出關紀錄的 Phase 不能標 PASS。Gate A 與 P4 到 P7 取消（D3'），所以不在表裡。

## 已定決策（摘要，全文見 project-plan.md §1）

| # | 決策 |
|---|---|
| ~~D1~~ | ~~負載＝agent 編排，LLM 推論在遠端~~（D1'） |
| D2 | 全新自研核心，從 VP／performance modeling 先做起，並探討 ISA extension |
| ~~D3~~ | ~~最終目標是可交付的商用 IP~~（D3'） |
| D4 | 獨立 repo，從 `open-riscv-cva6` 複製需要的基礎設施（規劃時補充：基準為 `df66849`，複製來的 checker 視為未驗證） |
| D5 | 與 `private-ai-cpu` 互不依賴 |
| ~~D6~~ | ~~模型凍結規格後才寫 RTL，但提早做便宜的風險試驗~~（D3'） |
| D7 | 運算資源：Mac 原生、lima aarch64、Colab x86_64 |
| D8 | 計畫文件用 `project-plan.md` + `status.md` |
| D9 | 檢查結果用自訂格式，不引用 `private-flow` |
| D10 | QEMU 在 RVA23S64 必要項目上的錯誤自己修補，P0 出關條件不改 |
| D11 | Spike 的必要項目錯誤也自己修補 |
| D12 | P1 完全不在現成晶片上量負載，只在 QEMU 上數指令與事件；不租機器 |
| ~~D13~~ | ~~Gate A：有具名目標客戶才進 P2~~（D13'） |
| D14 | P1 負載：Pi（npm 版）、Terminal-Bench 2.1 選 4 題、容器加 KVM guest 對照；以 Sonnet 5.6 錄製，上限 200 美元 |
| D15 | P1 只判定 H4（kernel 佔指令數 ≥ 20%），其餘只報告、延後或刪除 |
| ~~D16~~ | ~~效能比較的參考核心是 Graviton 5~~（D16'） |
| D10' | D10 的修補範圍再納入 `0037`、`0038` 兩個修補；計數用 8 個 hart |
| D10'' | 再納入 `0039`：等待中的 hart 讓出這一輪，否則空轉會算成 kernel 指令 |
| D17 | 重播誤差：每題 5 個種子，~~user 指令散布 ≤ 1%~~（D32），kernel 佔比散布 ≤ 2 個百分點 |
| D18 | H4 以容器判定、全系統複核；先證明歸屬做得到再凍結 `docs/workloads.md`；不做原生工具對照組 |
| D18' | 以 `unshare` 建立的容器證明歸屬即可凍結；crun 在製作映像時再驗，早於第一筆負載數據 |
| D19 | P1 出關條件第 5 項放寬為 bare-metal 或 Linux guest 的已知答案程式 |
| D20 | H4 每題另跑一次等待較貴的對照（`zihintpause=false`），結論相反就判 INCONCLUSIVE |
| D20' | 任何一題得不到有效的 D20 對照，H4 判 INCONCLUSIVE；對照看不到 spinlock 的代價 |
| D21 | 凍結 `docs/workloads.md` 第一段；冷快取為準，每題另跑一次暖快取，只報告；補定計數的時間範圍與作廢規則 |
| D22 | footprint 從 P1-6 移到 P2 |
| D23 | H6b 的函式清單定案：OpenSSL 與 Nettle 的 AES、GCM、SHA-2 運算函式；`sha256sum` 與 Python `_sha2` 不列，低估寫明 |
| D24 | 選題分類：Python 以外、不用編譯的程式不選；架伺服器的題目算服務 |
| D25 | 不選一定要下載才做得出來的題目 |
| D26 | 題目的容器映像：Ubuntu 24.04 改用 26.04，Python 題用 Debian 13 |
| D27 | 題目的問題在 riscv64 上不出現就不選；編譯類改用 `fix-ocaml-gc` |
| D28 | 凍結 `docs/workloads.md` 第二段：四題、映像、版本與錄製方式 |
| D29 | KVM guest 對照組的設定分開凍結，在 P1-9 之前寫定 |
| D30 | 不用付費 API 錄製，改由 Claude Code 的 Sonnet 子代理透過 Pi 的工具解題，再由真正的 Pi 重做並錄下 |
| D31 | 負載的虛擬機照 Ubuntu 預設啟動 AppArmor；關掉時容器裡的行程不能互送訊號 |
| D32 | 重播誤差的 user 門檻只算題目執行的程式，不含 Pi 的 Node.js 行程；看到前三題的散布之後才改 |
| D33 | KVM guest 對照組：內層看不到 `zawrs`、8 個虛擬 CPU、2,560 MB；設定寫定，早於任何 KVM 計數 |
| D34 | KVM guest 對照組跑種子 1–3，不再只跑種子 1；`fix-ocaml-gc` 先跑種子 1 |
| D35 | H4 是 FAIL，但 P2、P3 的評估負載仍然包含 kernel |
| D36 | P1 出關條件 2：先修 QEMU 多算 `minstret` 的三段再判；只有手冊允許的 LR/SC 重試列為例外 |
| ~~D37~~ | ~~還沒有具名的目標客戶，Gate A 不通過；P1 出關後先做試驗 A、B~~（D37'） |
| D38 | 參考模型分工：Spike 逐指令比對，Sail 給 ACT4 期望值，QEMU 補 AIA、IOMMU、Ssctr |
| ~~D39~~ | ~~RTL 照公司內 arch-plan、rtl-designer 的作法，SystemVerilog 由產生器產出；試驗 B 在本專案做~~（D3'） |
| ~~D40~~ | ~~試驗 B 的擺放與繞線在 Colab，只上傳拋棄式樣本與腳本~~（D40'） |
| D40' | 不必用 Colab 的就在這台 Mac 上做；試驗 B 與 P2-T 改用本機的 lima VM |
| D1' | 負載＝終端裝置上的 AI agent：CPU 做編排與前後處理，LLM 推論在本機的 NPU |
| ~~D13'~~ | ~~只做虛擬平台的探討不受 Gate A 限制；寫產品 RTL 之前仍要有具名的目標客戶~~（D3'） |
| ~~D37'~~ | ~~仍然沒有具名的目標客戶；虛擬平台的工作可以進行，產品 RTL 不行~~（D3'） |
| D41 | 終端的 AP 加 LPDDR5 加 NPU 虛擬平台以本專案為主體；`open-npu` 以 commit 釘住、只讀取用 |
| ~~D42~~ | ~~先只在虛擬平台做架構與軟體探討，不做 RTL；P4 以後與試驗 C 擱置~~（D3'） |
| D43 | CPU 與 NPU 共用統一記憶體，要有 coherence 架構；做法還沒定 |
| ~~D44~~ | ~~CPU：多核、dual-issue、不做 SMT；cache 三層，對齊 Armv9 的 performance core~~（D44'） |
| D16' | 參考核心是 Arm Cortex-A725；前端循序、後端亂序 |
| D45 | 階段規劃核定：E0 到 E4；P2 的模型併入 E3，P3 併入 E4 |
| D44' | CPU：多核，只做大核、不做小核，不做 SMT；寬度、後端結構與三層 cache 都對齊 Arm Cortex-A725，取消 dual-issue |
| D46 | 終端負載：1B 走通、掃 1B 到 4B 加 8B；INT4 與 INT8；回答照錄音帶、推論真的在 NPU 上做；基準 LPDDR5X-8533、64 條、16 GB |
| D47 | E2 的模型用 Qwen3-0.6B；時間層的掃描用同一系列的 1.7B、4B、8B |
| D48 | INT4：先在 `open-npu` 加「INT4 weight 配 INT8 輸入」的模式，再更新釘住的版本 |
| D49 | INT4 weight 每 128 個輸入共用一個 scale |
| D50 | E2-2 的純 CPU 參考：同一個 runtime，只換掉矩陣乘法 |
| D51 | driver 對沒有人改寫過的 weight 只清一次 cache，由程式註明 |
| D52 | NPU 與 CPU 都開放，不做成公司私有 |
| D53 | 公開的 repo 只放乾淨的快照，不帶歷史，不含 private repo 的內容 |
| D54 | 自己寫的部分用 Apache-2.0；driver 仍是 GPL-2.0 |
| D3' | 目標是虛擬平台上 CPU 加 NPU 加 DDR 的模型層級架構探討；不做商用 IP，不做 RTL |
| D55 | 程式說明每一段前面多少列沒有寫過，driver 只清後面的；KV cache 只清新的部分，輸出在工作前不清 |
| D56 | 先細查送命令的成本（E2-4b），再決定要不要改 NPU 或 driver |
| D57 | runtime 把程式固定在收 NPU 中斷的那顆 hart；NPU 自己從記憶體讀命令列為 E4 的題目 |
| D58 | 終端負載文件分兩段凍結，第一段（負載、指標、門檻）已凍結 |
| D59 | NPU 陣列掃 1 個 16、4 個 16、1 個 64、2 個 64；4 個 64 只當對照 |
| D60 | 加「搶頻寬」的情境；工具延遲的上限是變慢倍數的中位數 1.2、最大 1.5 |
| D61 | 4 題都差 10% 以上而且同向才算有差 |
| D62 | 功能平台不加 IOMMU；E4 用時間層估位址轉換的代價 |

## 目前缺口

1. **瓶頸型態未知**：公開資料互相矛盾，本專案沒有自己的數據，P1 也不會量（D12）。要等 P3 的模型掃描，而且沒有實機可以對照。
2. **沒有確認能讀 PMU 的機器**（R3）：lima 與 Colab 的 VM 都沒有硬體 PMU；使用者裁決不租機器、不量（D12）。
3. **本專案自己寫的 QEMU 修補沒有上游審查**。修補過的 QEMU 在 icount 下跑完 46 次正式執行，最長約 6 小時，沒有當掉。多 hart 的 TLB 資料競爭用上游修正處理，沒有檢查能證明有效；有一次開機出現 2 個失敗的服務、有一次 `/proc/cpuinfo` 輸出夾雜，都沒有重現，原因未證實。QEMU 修補裡有 24 個、Spike 修補 1 個是本專案自己寫的，沒有送上游、也沒有上游的審查；換 QEMU 版本時要重新核對（`env/README.md`）。
4. **CVA6 錨點的原料不在本機**：`open-riscv-cva6` 的 submodule 沒有取回，也沒有建置產物。
5. **兩個模擬器都不完全照規格走**：已知差異列在 `vp/isa_probe/exceptions.toml` 與 `vp/README.md`；屬於必要 extension 的都已修補。這是目前找到的，不保證完整：P0 出關前的兩輪反向驗證都還找得到新的。Ssqosid 只有 Spike 能試，Ssctr、Smctr 只有 QEMU 能試；I、Zicsr、Zkt、Zicbop、Ziccif、Zihintntl、Zihintpause 的探測在兩邊都無法證明會失敗，PASS 沒有說服力。
6. **自己的 CPU 模型不會有 RTL 可以校準**（D3'）：只能和外部的公開模型對照（第 9 項）。
7. **平台需要的模型大多還沒有**（2026-12-30）：NPU 只有功能模型，沒有 LPDDR5、沒有 cache 與 coherence 模型、沒有任何時間模型。`open-npu` 的 NPU cycle 模型只在 INT8、HBM2 或固定延遲的條件下對過 RTL。
8. **平台裡的 QEMU 是開發中的快照**（2026-12-30）：qbox v7.4.6 內含 11.0.50。41 個修補已移植，另補 8 處；三級設定的 isa-probe 通過，必要項目只有一個具名例外（對不存在的位址做 `cbo.*` 不報錯）。兩版之間其他的上游修正沒有逐一檢查。計數 plugin 在這版上通過同一套已知答案（E1-5），但韌體的指令數每次可差到 19%，不能拿來比較。
9. **時間層幾乎沒有外部錨點**（2026-12-30）：LPDDR5 與 coherence 沒有實物可以對照，CPU 只有一個 6-wide 的公開亂序模型可以試著當錨；參考核心 Cortex-A725 的確切寬度也還沒查證。結論只能是相對比較，其餘標「未校準」。

## 需要使用者裁決

全文與取捨見 project-plan.md §2，還有 7 題。P1 前的 12 題已於 2026-12-25 處理（D11–D17）；第 3、8、9、10 題因 D12 不再適用。題目與取捨留在 [`docs/analysis/2026-12-25_p1-decisions.html`](docs/analysis/2026-12-25_p1-decisions.html)。

| 時點 | 題目 |
|---|---|
| 時間層開工前 | O6、O7 時間層的基底 |
| 時間層選定工具之後、第一筆時間數據之前 | O29 終端負載文件的第二段 |
| E4 | O1（ISA 基準）、O2、O10、O13（coherence） |

## 下一步

P1-5：四題依順序選出（[`workloads/tb21-tasks.md`](workloads/tb21-tasks.md)），錄製與重播程式寫好（[`workloads/README.md`](workloads/README.md)），用假的 API 在四題的正式映像上走通「錄製、在計數 plugin 下重播」，改過的帶子與拿錯題目的帶子都會被擋下。第二段已凍結（[`docs/workloads.md`](docs/workloads.md) 第 8 節）。使用者不用付費 API，改由 Claude Code 的子代理解題（D30，`workloads/solve.py`），不花 API 費用。四題都解出並錄好（[`workloads/tapes.json`](workloads/tapes.json)）。四題各 5 次重播有效，沒有作廢的，誤差在門檻內（D32，`make replay-check`，[`docs/workloads.md`](docs/workloads.md) 第 9 節）。P1-5 完成（2026-12-27）。

P1-7 完成（2026-12-27）：**H4 是 FAIL**，容器的 kernel 佔比 4 題平均 9.87%，全系統 15.16%，都低於 20%。這是指令比例，不是時間比例；`git-multibranch` 的全系統是 26.91%，所以不能說 kernel 不重要。只報告的項目與限制在 [`docs/analysis/2026-12-27_agent-counts.md`](docs/analysis/2026-12-27_agent-counts.md)。

P1-9 完成（2026-12-27）：QEMU 裡的 KVM guest 能開機並重播這 4 題，數字在同一頁第 4 節。`fix-ocaml-gc` 只跑一次，其他三題各 3 次；作廢 1 次，已重跑。

P1-10、P1-11 完成（2026-12-27）：速度表在上面，[特性報告](docs/analysis/2026-12-27_p1-characterization.html)用瀏覽器開。

P1-12 完成（2026-12-27）：[出關紀錄](docs/phase_exit/p1.md)六個條件都通過。條件 2 第一次沒過，因為 QEMU 有三段會多算 `minstret`；用 `0040`、`0041` 修好後（D36），在乾淨 clone 重裝五項工具並重跑全部檢查與反向測試，都通過。用新的 QEMU 重播三題，題目程式的指令數和原來 5 次的平均差不到 0.03%，H4 仍是 FAIL。

試驗 A 完成（P2-6，2026-12-27）：**可行**。上游 Spike 可以當函式庫，一次走一步，和另一個核心逐事件比對；植入的錯誤都會 FAIL。待測核心用 QEMU 代替，還沒有接真的 RTL。[一頁結論](experiments/spike-lockstep/README.md)列出既有 tandem 要重寫的部分與沒有涵蓋的情況。

P2-T 完成（2026-12-28）：Yosys、OpenROAD、ASAP7、gem5、XS-GEM5 都裝在本機的 lima-x86（D40'），只有 sv-elab 沒裝，因為用不到。專案暫停，VM 當天依使用者決定刪除；重建見 `env/README.md`。

試驗 B 完成（P2-7，2026-12-28）：issue queue 拆成每個發 2 道的小佇列後，週期和寬度無關；4-wide 換 6-wide，變慢的是暫存器檔（8–14%），標準單元面積多約四成；8-wide 224 項暫存器檔沒有繞通。絕對頻率不能直接用，只有組態之間的比例可用。[一頁結論](experiments/timing-area/README.md)列出數字、給 P3 模型的建議與沒有涵蓋的部分。

Gate A 之前能做的試驗都做完了。還沒有具名的目標客戶，不進 P2 的其他工作（D37）。使用者 2026-12-28 確認維持這個裁決，先停在這裡；有具名客戶時從 Gate A 接續。

**2026-12-30**：使用者提出新方向並裁決（D1'、D13'、D37'、D41–D44），見最上面一段。當天完成的只有分析與草案（[`docs/analysis/2026-12-30_edge-ap-npu-vp-integration.html`](docs/analysis/2026-12-30_edge-ap-npu-vp-integration.html)），事實與數字經一次獨立的反向驗證後修正；沒有執行任何模擬。`open-npu` 那邊暫停把運算單元送進 RTL 產生流程，並加一條終端的探討線，決策記在它自己的計畫文件。同一天使用者核定階段草案（D45），並指定核心型態與參考核心（D16'）；project-plan.md 的 §0、§3、§5、§6、§8、§9 與 task-list.md 已照此改寫。E0 同一天完成：釘住 `open-npu` 與 qbox v7.4.6，`open-npu` 的 regression 14/14，負載的主要設定已裁決（D46）。E1-1 到 E1-3 也在同一天完成：qbox 的 hart 能選三級設定並通過 isa-probe，8 個 hart 開得了 Ubuntu 26.04（[`platform/README.md`](platform/README.md)）。E1-4 也完成：NPU 陣列接上平台。E1-5 也完成：計數 plugin 在平台上通過已知答案測試；過程中發現測試用的 guest 有一個 race（在平台上 35 次有 4 次誤報 FAIL，計數本身都對），已修好。E1-6 的平台文件是 [`docs/arch/platform.md`](docs/arch/platform.md)。E1-7 也完成：E1 [出關](docs/phase_exit/e1.md)，六個條件都通過，平台的檢查與反向測試都在乾淨副本重跑過；沒跑的項目列在紀錄第 4 節。E2-1 也完成：Linux 的 NPU driver（[`sw/npu/README.md`](sw/npu/README.md)），結果和裸機逐 byte 相同；獨立審查找到一個隔離的洞（下一個程式讀得到上一個留在陣列裡的結果），已修好並有反向測試。E2-2（runtime 與模型轉換）：模型選定 Qwen3-0.6B（D47）；INT4 用的模式已加進 `open-npu`（D48，它的 D29），釘住的版本已更新到 `3f0d2e1`，平台與 driver 的檢查用新版的測試向量重跑過。**2026-12-31：E2-2 完成**：模型轉換、runtime 與純 CPU 的參考都在 [`sw/llm/`](sw/llm/README.md)，`make platform-llm` 7/7，反向測試 37/37。獨立審查的 session 中途關閉，沒有交出報告；它植入後存活的錯誤已逐一補進檢查，它列的其他題目沒有全部做完。**E2-3 完成（2026-12-31）**：[`docs/arch/coherence.md`](docs/arch/coherence.md) 初稿與檢查器，`make platform-coherence` 10/10，反向測試 42/42；拿掉 driver 任何一次必要的清或失效都會 FAIL。經一次獨立審查，找到的漏洞已補，補不了的寫進文件。語言模型的 runtime 只留一層時也是零報告（一次性）。順帶發現：driver 每個工作都把 weight 重新清一次，約一半的 `cbo.clean` 是多餘的，要不要改等 E2-4 的計數。**E2-4 完成（2026-12-31）**：計數與「driver 沒有輪詢」的檢查，`make platform-traffic` 13/13，反向測試 50/50。Qwen3-0.6B 回答階段每個 token，NPU 用 DMA 搬 610 MB（INT8）或 402 MB（INT4），九成以上是 weight；`cbo.*` 也有九成以上是重複清 weight，所以使用者裁決只清一次（D51）。經一次獨立審查，沒有找到數錯的地方，找到的漏洞已補。使用者同一天裁決 NPU 與 CPU 都開放（D52–D54），並把目標定為模型層級的架構探討（D3'）。**E2-4a 完成（2026-12-31）**：沒寫過的資料不重清 cache（D51、D55），回答階段每個 token 的 `cbo.*` 從 957 萬次降到 9.5 萬次（INT8）、從 652 萬次降到 28.8 萬次（INT4）。經兩次獨立審查，沒有找到做錯的地方；第二次找到兩種植入後檢查不出來的錯誤，已補上測試與反向測試。**E2-4b 量完（2026-12-31）**：核心為送命令執行的指令，76% 和中斷有關，只看算在程式頭上的部分則是檢查命令與「睡著與醒來」各約 42%（只留一層；`docs/analysis/2026-12-31_llm-counts.md` 第 4 節，經一次獨立審查更正）。使用者裁決先只把程式固定在收中斷的那顆 hart（D57，E2-4c），NPU 自己讀命令留到 E4。**E2-4c 完成（2026-12-31）**：核心與韌體的指令少了 22%（INT8）與 28%（INT4）。**E2-5、E2-6 完成（2027-01-01），E2-7 完成（2027-01-02）**：E2 [出關](docs/phase_exit/e2.md)，平台的檢查與反向測試都在乾淨副本重跑過，分兩輪；沒跑的項目列在紀錄第 4 節。出關紀錄的草稿經一次獨立審查，沒有推翻任何條件，找到的來源錯誤與漏寫的限制已改。**下一步是 E3**，從選定時間層的基底開始（O6、O7）。E3 開工前建議先補兩項 E2 沒做的：agent 的路徑（很多個請求、保留 KV cache）在 coherence 與計數的 plugin 下跑；每個 agent 用多少記憶體。2026-12-30 稍後使用者再指定只做大核、不做小核，寬度也對齊 Cortex-A725，取消 dual-issue（D44'）。要向使用者確認的一點記在 D16'：原話含「亂序排程與退休」，一般的亂序核心是循序退休。
