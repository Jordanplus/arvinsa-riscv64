# arvinsa-riscv64

終端（edge）application processor 的虛擬平台：64-bit RISC-V 多核 CPU、NPU 與 DDR（LPDDR5 統一記憶體）。目標是用模型探討三者怎麼搭配，負載是終端的 AI 應用（agent 的編排在 CPU，LLM 推論在本機的 NPU）。不做商用 IP，也不做 RTL（D3'）。

這是 2026-12-30 改判後的定位（D1'、D41–D44），2026-12-31 再把目標定為模型層級的架構探討（D3'）；在那之前的定位是伺服器上跑大量 AI agent 的編排工作、LLM 推論在遠端，下面 P0、P1 的成果是在那個定位下做的，CPU 側仍然沿用。

**目前有規劃文件、環境檢查、ISA 單一來源、裸機 ISA 探測，能在 QEMU 上開機的 RISC-V Linux、指令計數 plugin 與可重播的 4 題 agent 負載（`make help`），還沒有時間模型；終端平台做完起手（E0），平台上的 RISC-V hart 通過 ISA 檢查，並能用 8 個 hart 開 Ubuntu 26.04、用同一支 plugin 計數，裸機程式能用上面的 NPU 陣列（E1 完成，[出關紀錄](docs/phase_exit/e1.md)）；Linux 能透過 driver 用 NPU，並執行一個小型語言模型，在同一台平台上走完 agent 的一輪（E2 完成，[出關紀錄](docs/phase_exit/e2.md)），還沒有 LPDDR5、coherence 與時間模型。** P1 的結果：kernel 佔 agent 容器指令的 9.87%，低於 20% 的門檻（H4 是 FAIL）。 現況見 [`status.md`](status.md)。

## 做法

先用 virtual platform 跑真實負載並計數，再建有時間的模型，用它比較不同的 CPU、NPU 與記憶體組態。沒有實物或 RTL 可以校準的部分標「未校準」，只作相對比較。ISA 基準建議為 RVA23S64（待確認，O1）。每個 Phase 都有可執行的出關檢查。NPU 模型取自 `open-npu`，只讀取用（D41）。

## 文件

| 檔案 | 內容 |
|---|---|
| [`docs/analysis/2026-12-25_p1-decisions.html`](docs/analysis/2026-12-25_p1-decisions.html) | P1 開始前的 12 題，結果是 D11–D17。選項與取捨留作紀錄（用瀏覽器開） |
| [`docs/analysis/2026-12-25_analysis-and-plan.html`](docs/analysis/2026-12-25_analysis-and-plan.html) | 最初的分析結論與路線比較（用瀏覽器開）。內容停在 D9 之前，待裁決事項以 project-plan.md 為準 |
| [`docs/analysis/2026-12-30_edge-ap-npu-vp-integration.html`](docs/analysis/2026-12-30_edge-ap-npu-vp-integration.html) | 2026-12-30 的改判依據：和 `open-npu` 統合成終端平台的分析、選項、coherence 與 CPU、NPU 組態、階段草案（用瀏覽器開） |
| [`project-plan.md`](project-plan.md) | 單一計畫來源：決策、目標、階段（P0、P1、E0 到 E2 已完成，接著是 E3、E4）、風險、目錄 |
| [`status.md`](status.md) | 現況、缺口、下一步 |
| [`task-list.md`](task-list.md) | P0–P2 與 E0–E2 的工作項與驗收 |
| [`toolchain.md`](toolchain.md) | 工具、版本、來源、狀態 |
| [`docs/workloads-edge.md`](docs/workloads-edge.md) | 終端的負載、指標與門檻（2027-01-01 凍結第一段；量測方法的其餘部分在 E3 凍結） |
| [`docs/workloads.md`](docs/workloads.md) | P1 量什麼、怎麼量、門檻與選題規則（2026-12-26 凍結第一段） |
| [`docs/analysis/2026-12-27_p1-characterization.html`](docs/analysis/2026-12-27_p1-characterization.html) | P1 特性報告：給人從頭讀的版本（用瀏覽器開） |
| [`docs/analysis/2026-12-27_agent-counts.md`](docs/analysis/2026-12-27_agent-counts.md) | P1 的計數結果：H4 是 FAIL（kernel 佔 9.87%，門檻 20%）、只報告的項目、KVM guest 對照組與限制 |
| [`docs/arch/platform.md`](docs/arch/platform.md) | 終端平台的 memory map、中斷、各模型哪裡不準 |
| [`docs/arch/isa-extensions.md`](docs/arch/isa-extensions.md) | ISA 要加哪些 extension |
| [`docs/analysis/2026-12-25_research-findings.md`](docs/analysis/2026-12-25_research-findings.md) | 199 筆研究 finding、出處與反向驗證結果 |
| [`CLAUDE.md`](CLAUDE.md) | 專案工作規則 |

## 決策摘要

D1' 負載為終端裝置上的 AI agent，LLM 推論在本機的 NPU（取代 D1：agent 編排、LLM 在遠端）；D2 全新自研、modeling 先行；D3' 目標是虛擬平台上 CPU 加 NPU 加 DDR 的模型層級架構探討，不做商用 IP 與 RTL（取代 D3、D6、D13'、D37'、D39、D42）；D52 CPU 與 NPU 都開放、不做成公司私有；D53 公開的 repo 只放乾淨的快照；D54 授權 Apache-2.0；D4 獨立 repo、從 `open-riscv-cva6` 複製基礎設施；D5 與 `private-ai-cpu` 互不依賴；D7 用 Mac、lima、Colab；D8 計畫文件為 `project-plan.md` + `status.md`；D9 檢查結果用自訂格式；D10、D11 QEMU 與 Spike 的必要項目錯誤自己修補；D12 P1 只在 QEMU 上數指令與事件，不在現成晶片上量；D14 P1 負載為 Pi 加容器，4 題；D15 P1 只判定 kernel 佔比；D16' 參考核心是 Arm Cortex-A725，前端循序、後端亂序（取代 D16：Graviton 5）；D10' 再納入兩個 QEMU 計數錯誤的修補，計數用 8 個 hart；D17 重播誤差的門檻；D18 kernel 佔比以容器判定、全系統複核，先證明量得到再凍結量法；D10''、D18'、D19、D20、D20' 是 2026-12-26 對計數修補、容器證明、出關條件與 kernel 佔比對照的補充；D21 凍結 P1 的量法；D22 把 footprint 移到 P2；D23 H6b 的函式清單定案；D24 選題分類的補充；D25 不選一定要下載的題目；D26 題目的容器映像改用 Ubuntu 26.04；D27 題目的問題在 riscv64 上不出現就不選；D28 凍結四題與版本；D29 KVM 對照組的設定分開凍結；D30 不用付費 API，由 Claude Code 的子代理解題；D31 負載的虛擬機照 Ubuntu 預設啟動 AppArmor；D32 重播誤差的 user 門檻不含 harness 行程；D33 寫定 KVM guest 對照組的設定；D34 KVM guest 對照組改跑 3 個種子；D35 H4 是 FAIL，但 P2、P3 的評估負載仍然包含 kernel；D36 先修 QEMU 的 `minstret` 多算再判 P1 條件 2；D38 參考模型三方分工；D40' 試驗 B 改在本機的 lima VM，不用 Colab；D41 終端平台以本專案為主體，`open-npu` 只讀取用；D43 CPU 與 NPU 共用記憶體，要有 coherence 架構；D44' CPU 是多核，只做大核、不做小核，不做 SMT，寬度、後端結構與三層 cache 都對齊 Arm Cortex-A725（取代 D44 的 dual-issue）；D45 階段是 E0 起手、E1 功能平台、E2 軟體堆疊、E3 時間層、E4 架構探討；D46 終端負載：1B 走通、掃 1B 到 4B 加 8B，INT4 與 INT8，回答照錄音帶、推論真的在 NPU 上做，LPDDR5X-8533 為基準。全文見 project-plan.md §1。

## 證據強度

- 外部數字多為廠商自報或論文結果，經 agent 重開出處核對，**沒有人工複核**。
- 效能、面積、時程的目標值都是推測，等 E3、E4 的數據。
- 只用開源工具與模型，結果不等於晶片或 RTL 的量測。

## 授權

本專案自己寫的部分是 Apache-2.0（[`LICENSE`](LICENSE)）。例外：Linux driver `sw/npu/driver/` 是 GPL-2.0，它的介面檔另有 Linux-syscall-note；`env/` 裡的修補照被修改的程式；複製進來的檔案見 [`docs/provenance.md`](docs/provenance.md)。
