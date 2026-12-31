# P1 量什麼、怎麼量、怎麼判定

**狀態：第一段已凍結，2026-12-26（D21），早於第一筆負載數據。** 本頁的門檻與定義不得更改；要改就開新的決策列，並重做受影響的量測。說明進度的句子（例如哪支程式還沒寫）可以更新。**第二段（題目清單與版本，第 8 節）也已凍結，2026-12-26（D28），同樣早於第一筆負載數據。** KVM 對照組的設定另外凍結，2026-12-26（D33，第 10 節），早於任何 KVM 計數。

標「裁決」的是使用者決定的，出處是 `project-plan.md` §1。標「建議值」的沒有數據支持，使用者已在 2026-12-26 全部核定（D21）。

## 1. 範圍

- 只在 QEMU 上數指令與事件，不量時間（D12）。QEMU 的數字不能回答 stall、延遲或 context switch 率。
- 負載：Pi（npm 版）、Terminal-Bench 2.1 選 4 題、以容器為沙箱，另有一組 KVM guest 對照（D14）。
- 每次只跑一個 agent，N＝1（建議值）。產品目標 N 由客戶需求決定（O16）。
- 結論只代表 Pi 加容器加這 4 題，不能推論到其他 harness 或沙箱。

## 2. 門檻

| 項目 | 門檻 | 沒過時 | 出處 |
|---|---|---|---|
| ~~重播誤差：user~~ | ~~每題用 5 個種子重播，user mode 退休指令總數的散布 ≤ 1%~~ | 前三題中兩題沒過，原因見第 9 節 | 裁決 D17，由 D32 取代 |
| 重播誤差：題目程式的 user | 每題用 5 個種子重播，容器裡除了 harness 行程（跑 Pi 的 Node.js）以外的 user mode 退休指令，散布 ≤ 1% | 記錄原因，回來請使用者決定，不自行放寬 | 裁決 D32，**看到前三題的散布之後才改** |
| 重播誤差：kernel 佔比 | 同一批 5 次，kernel 佔比的散布 ≤ 2 個百分點 | 同上 | 裁決 D17 |
| H4 kernel 路徑重 | kernel 佔退休指令 ≥ 20% | 見第 4 節 | 裁決 D15 |

散布＝（最大值 − 最小值）÷ 平均值；kernel 佔比本身是百分比，直接用最大值 − 最小值。

只報告、不判定的：harness 行程的 user 指令散布（D32）；syscall 次數與各類指令計數的散布（D17）；H3、H5 的記憶體部分、H6a、H6b（D15）。這些的散布還沒試過。

哪幾次算數（建議值）：

- 每個種子採用**第一次有效的那一次**。同一個種子重跑也會得到不同的數字（第 7 節），所以不能重跑到過關為止。
- 只有三種情況該次作廢，而且**必須**重跑（裁決 D21）：中途出錯；agent 走的步驟與錄製的不同；plugin 的輸出不完整、自報的 `errors` 不是 0，或有 cgroup 接不到根。「步驟不同」由重播程式自動判定：工具呼叫的順序、參數與結束碼有任何一項不一樣。判定要在讀出該次計數之前寫下。每一次作廢的執行都要列出原因與已有的數字。這些規則也適用於各種對照（D20、D21 與 KVM guest）。
- 4 題中只要有一題沒過重播誤差的門檻，H4 就判 INCONCLUSIVE，直到使用者決定怎麼處理。

## 3. QEMU 與 guest 的設定

| 項目 | 設定 | 說明 |
|---|---|---|
| QEMU | `env/versions.mk` 的版本加 `env/qemu/` 的修補 | 少了 `0037`、`0038`，多 hart 的計數是錯的（D10'，`make instret` 的 `harts`、`plugin` 兩項）；少了 `0039`，等待別的 hart 的空轉會算成 kernel 指令（D10''，`make count` 的 `wait`） |
| hart 數 | 8 | 裁決 D10' |
| ISA | `server` 級；`candidate` 級另跑一次（只用種子 1），只看待量測的 extension | 建議值 |
| 時鐘 | `-icount shift=0,sleep=off`、`-rtc base=<固定時刻>,clock=vm` | 建議值。每道指令當 1 ns，與真實速度無關 |
| 種子 | `-seed` 1 到 5 | 建議值。KVM guest 對照組~~只用種子 1~~ 用種子 1–3，`fix-ocaml-gc` 先只用種子 1（裁決 D34） |
| trigger | 關閉：`sdtrig=false,debug=false,num-triggers=0` | icount 下 QEMU 的 trigger 會卡住（`vp/README.md`） |
| guest 記憶體 | 8 GB | 建議值。題目最多宣告 4 GB（第 6 節），其餘留給系統與重播伺服器 |
| 容器的限制 | 記憶體照題目宣告的值；CPU 不限制 | 建議值 |
| 容器的網路 | 自己的 network namespace，以 veth 加 bridge 連到重播伺服器，沒有對外連線 | 建議值。直接用主機的網路會少算一段 kernel 路徑 |
| 映像 | 一份準備好的映像：以 `env/versions.mk` 釘的 Ubuntu 26.04 為底，加上 Pi、Node.js、crun、重播伺服器與 4 題的容器映像，雜湊記在 `workloads/` | 建議值。每次從同一份映像開始，寫入的內容不保留。不能用 savevm：它不保存每個 hart 的指令數（`0037`） |
| 檔案快取 | 每次都重新開機，不預先讀入任何檔案；`systemctl is-system-running` 回報 `running` 後才開始重播 | 裁決 D21。量到的是冷快取，kernel 工作比暖快取多 |
| 暖快取對照 | 每題用種子 1 另外跑一次：同一次開機裡先完整重播一次，再用新的容器重播第二次，只計第二次的容器 | 裁決 D21。只報告 kernel 佔比，與冷快取的種子 1 並列，不參與 H4 的判定 |
| KVM guest 對照組 | VMM 用 QEMU | 建議值；riscv64 上目前只剩它可試（[`isa-extensions.md`](arch/isa-extensions.md) 第 4 節）。版本、vCPU 數、記憶體、內層映像、磁碟與網路在 P1-9 之前、看到任何 KVM 計數之前寫定（D29）：見第 10 節（D33） |
| guest 裡關掉的服務 | cloud-init、snapd~~、AppArmor 規則載入~~ | ~~和 `make boot-check` 相同~~ AppArmor 照 Ubuntu 預設啟動（裁決 D31）：關掉時容器裡的行程不能互送訊號 |
| guest 裡的亂數 | **保留**：不設 `PYTHONHASHSEED`，不關位址隨機化 | 建議值。固定亂數會讓數字停在某一個偏高或偏低的值，見第 7 節 |

## 4. 計數的定義

- **範圍**（裁決 D18）：agent 容器的 cgroup 與它底下所有層的 cgroup 裡的行程。plugin 會輸出每個 cgroup 的上一層，用來找出底下的層。harness 整個放在容器裡。預錄回應的伺服器在容器外，不計入。
- **時間範圍**（裁決 D21）：從建立 agent 容器之前，到 harness 行程結束。開機不算；載入 Node.js 等啟動工作算。
- **user**（建議值）：這些行程在 U-mode 退休的指令。**kernel**：這些行程執行時在 S-mode 退休的指令，不含 idle 與計時器中斷；扣掉多少要另外報告。
- **idle**（建議值）：idle task（pid 0）在中斷之外執行的指令。它在中斷之外執行的 softirq 分不出來，也算 idle。idle 的 hart 收到的中斷（磁碟、網路等）不算 idle，留在全系統的計數裡；計時器中斷除外。
- **計時器中斷**：從進入計時器中斷的 trap，到它的 `sret`、核心在同一次 trap 裡改為處理別的中斷，或切換到別的行程為止，先到的為準。從別的中斷接著處理計時器中斷時，由核心挑到它開始算。在它的 `sret` 之前執行的 softirq 也一起扣掉（建議值）。
- **M-mode**（韌體，建議值）單獨報告，不算進 user 或 kernel。
- **kernel 佔比**＝ kernel ÷（user ＋ kernel）。
- **全系統的 kernel 佔比**（裁決 D18）：整個 guest 在 U-mode 與 S-mode 的指令，扣掉 idle、計時器中斷與重播伺服器的行程。起點和容器的相同；harness 結束後先執行一次 `sync`，算到它完成為止（裁決 D21），這樣留到最後才寫回磁碟的工作也算進去。一定要和上一項並列，因為上一項**會偏低**：kernel thread（寫回磁碟、日誌等）替 agent 做的工作不屬於任何容器行程。用一支複製檔案再 `sync` 的小程式試過（8 hart，兩次）：行程自己的 kernel 指令是 6.05 億，全系統是 7.31 億（[`2026-12-25_replay-trial.json`](analysis/data/2026-12-25_replay-trial.json) 的 `whole_system`）；扣掉 idle 的粗估 700–800 萬後，約多兩成。
- **等待幾乎不計入**：hart 之間的等待在 QEMU 裡量不出真實的指令數。有 `0039` 時等鎖、等別的 hart 回應幾乎不花指令，kernel 佔比因此偏低；沒有時會空轉一整輪，偏高（`vp/README.md`）。例外是用 `sched_yield()` 等待的程式，仍會空轉並算進 kernel，所以容器的 `sched_yield` 次數要和佔比並列。
- **等待較貴的對照**（裁決 D20）：每題用種子 1 另外跑一次，`-cpu` 加上 `zihintpause=false`，用 `pause` 等的 hart 會空轉，kernel 佔比偏高。與正常設定的佔比並列。這樣等的只有一部分的鎖（`mutex`、`rwsem` 等持有者放開時）；spinlock 與 IPI 用 `wrs` 等，仍會讓出，所以這不是上界，搶 spinlock 的代價看不到。
- **H4 的判定**：用容器的 kernel 佔比，並以全系統的佔比複核（裁決 D18）；其餘算法是建議值。每題取 5 個種子的平均，再取 4 題的平均，每題權重相同。≥ 20% 為 PASS，否則 FAIL。4 題各自的數字都要列出。下列任何一種情況判 INCONCLUSIVE：重播誤差沒過；只用任何一個種子的 4 題平均會得到相反結論；改用全系統的 kernel 佔比會得到相反結論；4 題平均改用等待較貴的對照（D20）會得到相反結論；任何一題得不到有效的 D20 對照（D20'）。
- 上面的歸屬與扣除由 P1-6 的 plugin 實作，每支先通過已知答案測試。歸屬到行程與 cgroup、扣除計時器中斷**已在小型 Linux guest 裡用已知答案驗證**（`make count`）；在完整的 Ubuntu 裡用 `unshare` 建立的容器試過，已知答案全對，user 與 kernel 的指令數和核心的 `perf` 差 0.7% 以內（[`2026-12-25_container-attribution-trial.json`](analysis/data/2026-12-25_container-attribution-trial.json)）。crun 1.21 的容器用同一種工作量驗過，兩個容器共 24 個行程的已知答案全對（[`2026-12-26_crun-attribution-trial.json`](analysis/data/2026-12-26_crun-attribution-trial.json)）。idle 的指令數沒有已知答案。兩種 kernel 佔比與依編號的 syscall 次數由 `vp/count/share.py` 算出；4 題的結果在 [`2026-12-27_agent-counts.md`](analysis/2026-12-27_agent-counts.md)。KVM guest 的歸屬也用已知答案驗證過（`make count`），並試過真的 Linux guest（[`2026-12-26_kvm-guest-trial.json`](analysis/data/2026-12-26_kvm-guest-trial.json)）。H6b 的函式歸屬用分頁內容找函式，已用已知答案驗證，也在 Ubuntu 裡用真的 OpenSSL、Nettle 與 Node.js 試過；沒列進清單的檔案會算成 0 而不報錯，所以映像做好時要逐一列出（[`2026-12-26_crypto-functions-trial.json`](analysis/data/2026-12-26_crypto-functions-trial.json)）。

只報告的指標（建議值）。沒有另外寫明時，範圍同上，每題列出 5 個種子的平均與散布：

| 指標 | 分子 | 分母 | 說明 |
|---|---|---|---|
| H3 間接分支 | 間接跳躍與間接呼叫的次數，不含函式返回 | 每千條 user ＋ kernel 指令 | 前一道是 `auipc`、而且寫的就是這個 `jalr` 的基底暫存器時，目標是固定的，屬於長距離的直接呼叫，不算間接，次數另列。核心裡這種呼叫很多（釘住的映像掃到約 28.9 萬處）。user 與 kernel 另外各列一次 |
| H5 記憶體 | 容器 cgroup 的匿名記憶體 | — | 基線：harness 就緒、還沒送出第一個請求時。尖峰：guest 時間每 0.1 秒讀一次的最大值，兩次讀取之間的尖峰看不到。用種子 1 **另外跑一次**，那一次的指令數不用在別的地方 |
| H6a 向量 | 向量指令數（V 與向量加解密） | user ＋ kernel 指令 | 另列向量 load/store 處理的 byte 數與 glibc 版本 |
| H6b 加解密 | AES-GCM 與 SHA-2 函式裡的指令 | user 指令 | 在沒有 Zvkng 的 `server` 級量；函式清單在 P1-6 寫定，早於第一筆負載數據：`vp/count/functions.py` 的 `CRYPTO`，只含做運算的函式（OpenSSL 與 Nettle），不含上層的 EVP、provider、TLS。AES、GCM 的其餘部分、SHA-2 分三組列；AES 那組也包含 OpenSSL 的亂數產生器與其他用到 AES 的模式。Ubuntu 26.04 的 `sha256sum` 與 Python 的 `_sha2` 用自己的實作，沒有算到，負載用到時會低估（D23） |
| syscall | 容器行程的 `ecall` 次數，依編號 | — | |
| 待量測 extension 的代理指標 | [`isa-extensions.md`](arch/isa-extensions.md) 列的次數 | 每千條 user ＋ kernel 指令 | `candidate` 級，只跑種子 1 |

KVM guest 對照組（建議值）：只報告，不參與 H4 的判定，~~只跑種子 1~~ 種子見 D34。同一題在 KVM guest 裡重播，分五項列出：VU-mode、VS-mode、跑 vCPU 的行程在 S-mode（KVM 與主機核心）、VMM 自己在 U-mode、M-mode。

## 5. 重播

- 錄製在同一份 riscv64 映像裡進行，但 QEMU 不用 `-icount`，比較快；只有 LLM 的連線可以對外（建議值）。這樣工具的輸出不會因為換了指令集而不同。
- 離線。注入預錄的 LLM 回應，照錄到的時間重現等待。
- 走真實的 TLS 連線，否則加解密會量成接近 0。固定用 TLS 1.3 的 `TLS_AES_256_GCM_SHA384`（建議值）：它是 Node.js 預設清單的第一順位（2026-12-25 在 v25.9.0 上查）。實際的 LLM 服務會選哪一種沒有查；若是 ChaCha20-Poly1305，H6b 的 AES 部分會是 0。
- 容器：crun、固定的使用者 ID 對映、映像先下載好（建議值）。

## 6. 選題規則（建議值）

1. 題庫是 Terminal-Bench 2.1 的全部題目，依題目 id 的字母順序檢查。
2. 先剔除宣告記憶體超過 4 GB 與需要 GPU 的題目，這只看題目的設定檔。
3. 其餘每一題依**題目說明要求產出的東西**分成四類：編譯（從原始碼建出程式）、Python 程式與測試、檔案與文字處理（shell、git）、服務與網路。符合兩類以上時，取這裡排在前面的一類；都不符合的不選。Python 以外、也不用編譯的程式算都不符合；要架起伺服器的算服務（D24）。每題的分類與一句理由**在跑任何一題之前**寫進 `workloads/` 並 commit。
4. 然後每類照字母順序試，取第一個同時符合下面四項的題目。某一類都不符合時，由題目最多的一類遞補，並寫明。每一題剔除的原因都要列出。
   - 映像能建成 riscv64 版：照題目的 Dockerfile，只換基底映像與套件來源（Ubuntu 24.04 一律換成 26.04，裁決 D26）；要改題目內容才能建的不算。
   - 不需要下載（裁決 D25）：題目明文要求下載，或要求的成品用到映像裡沒有、只能下載的軟體，就不選。
   - 題目要解決的問題在 riscv64 上也會出現（裁決 D27）。
   - 能離線重播：錄完之後在沒有對外網路時重播，每個工具呼叫的順序、參數與結束碼都和錄製時相同。
5. 每題用第一次錄完整的軌跡；中途出錯才能重錄，並列出原因。Pi 沒有解出的題目照樣使用，並註明。
6. 凍結後才發現某題跑不完時：還沒看到它的計數，就換同一類的下一題並寫明；已經看到計數，就回來請使用者決定。
7. 清單、每題的映像雜湊、Pi 與 Node.js 的版本寫進 `workloads/`，然後凍結。看到計數之後不得換題。

已知偏差：4 GB 的限制排除了大型編譯；離線重播沒有下載，一定要下載的題目也不選（D25），所以看不到安裝套件的工作。

## 7. 重播誤差的試跑（D17 的依據）

2026-12-25，用 6 支非 agent 的小程式（雜湊、Python、JSON、複製與壓縮檔案、shell 管線、4 個行程的 Python）在 Ubuntu 26.04 上試。程式、設定與全部數字在 [`2026-12-25_replay-trial.json`](analysis/data/2026-12-25_replay-trial.json)。

| 6 支合計的散布 | 1 hart | 8 hart |
|---|---|---|
| user 指令，種子 1 跑兩次 | 0.35% | 0.20% |
| user 指令，種子 1–5 | 0.31% | 0.33% |
| kernel 指令，種子 1–5 | 1.04% | 3.56% |
| kernel 佔比，種子 1–5 | 0.19 個百分點 | 0.70 個百分點 |

- **同一個種子跑兩次也不會完全相同。** QEMU 的 `icount_get_limit()` 會看主機的計時器，磁碟的完成時間也由主機決定；是哪一個造成的沒有查證。
- 單一程式的散布比合計大：user 最多 2.6%（python），kernel 最多 9.2%（procs，8 hart）。門檻因此訂在每題的合計。
- python 的差異來自 Python 的雜湊亂數：同一次開機跑 12 次，預設的散布是 1.7%，設 `PYTHONHASHSEED=0` 後是 0.056%，再關掉位址隨機化是 0.001%。但固定之後的值比預設的平均高 1.9%（只固定雜湊）到 2.1%（兩者都固定），所以保留亂數、取多個種子的平均。
- 試跑和正式量測的差別：trigger 沒有關；guest 記憶體是 2 GB；kernel 的數字是每支程式第二次執行時量的，檔案已在快取裡；沒有扣掉計時器中斷；用 `perf_event_open` 而不是 plugin 計數；沒有等系統回報 `running`；QEMU 還沒有 `0039`，等待別的 hart 的空轉算在 kernel 裡。冷快取時 kernel 佔比的散布沒有試過。
- 沒有試的：Node.js、容器、TLS、syscall 次數、各類指令計數。agent 可能比這些小程式更不穩定。

## 8. 裁決頁預設值的去留

[`2026-12-25_p1-decisions.html`](analysis/2026-12-25_p1-decisions.html) §8 的預設值：

| 預設值 | 處理 |
|---|---|
| N＝1、4、8 都報 | 不適用：那是為了實機量測（D12）。只跑 N＝1 |
| 量測 VM 限制 6 個 vCPU | 不適用（D12） |
| 產品目標 N 先不定 | 沿用（O16） |
| 每核 4 GB 的假設 | 不適用：它用來比較 CPU 與記憶體誰先用完，H5 的 CPU 部分不量（D12、D15） |
| harness 整個放進容器 | 沿用，第 4 節 |
| crun、固定 ID 對映、映像先下載 | 沿用，第 5 節 |
| 第一次建立容器分開報 | 不適用：那是為了建立時間（D12） |
| 照錄到的時間重現等 LLM、真的 TLS、離線 | 沿用，第 5 節 |
| QEMU 只跑 N＝1、icount、`server` 級加一次 `candidate` 級 | 沿用，但 hart 數從 6 改為 8：6 是為了和量測 VM 一致，這個理由不在了 |
| R 靠近門檻時複查 | 不適用：R 不量（D13）。H4 的對應規則在第 4 節 |
| 分兩段凍結 | 沿用，本頁開頭 |

原規劃的原生工具對照組（編譯、pytest、pip install、git、Node.js 工具）：不做（裁決 D18）。它原本用來和 agent 的時間分布對照，現在不量時間，P1 沒有任何判定用到它；P2 模型需要更多負載時再加。

## 8. 第二段：題目與版本（裁決 D28）

凍結時只以假的 API 試過能錄製、能在計數 plugin 下重播，還沒有錄過真的軌跡，也沒有看過負載的計數。四題已在 2026-12-26 錄好（[`workloads/tapes.json`](../workloads/tapes.json)），四題的答案都檢查過；檢查方式和題目自己的測試有出入的地方也寫在那裡。

| 項目 | 內容 |
|---|---|
| 題目 | `fix-ocaml-gc`、`cancel-async-tasks`、`bn-fit-modify`、`git-multibranch`；剔除的題目與原因在 [`workloads/tb21-tasks.md`](../workloads/tb21-tasks.md) |
| 映像 | [`workloads/image.json`](../workloads/image.json)：整份映像、每個容器、函式清單、`workloads/agent.sh`、`workloads/llm.py` 的雜湊，以及開機時刻 |
| harness | Pi 1.12.0，`--print` 模式、預設的工具與 effort；關掉 prompt cache 的保溫請求，因為它看時鐘決定要不要送 |
| Node.js | Ubuntu 26.04 的 22.22.1（以 RVA23 編譯），四個容器用同一份 |
| 容器 | podman 5.7.0、crun 1.21，自己的使用者 ID 對映與 network namespace，podman 預設的 seccomp 與 capabilities |
| 模型 | ~~以 API 呼叫 `claude-sonnet-5-6`（D14）~~ Claude Code 的子代理，指定 `sonnet`；實際的模型名稱取自它的紀錄，寫在 [`workloads/tapes.json`](../workloads/tapes.json)（D30） |
| 錄製 | ~~同一份映像、同一個開機時刻，不開 icount；每題一次，單題上限 45 美元；達到上限時進行中的那一次請求最多再多幾美元，四題合計仍不超過 D14 的 200 美元~~ 分兩步，見下（D30） |
| H6b 看不到的 | 容器裡另有 448 個檔案自帶 AES 或 SHA-2，不在清單裡，一律算 0（D23）；逐一列在 `workloads/image.json` |

**錄製（裁決 D30，在解任何一題之前寫定）**

1. **解題**：同一份映像、同一個開機時刻、同樣的容器設定。子代理的指示是 `workloads/solve-prompt.md`，四題用同一份；它只能用 Pi 的四個工具，看不到題庫的測試與解答。每題一個子代理，只做一次，不提示、不補問。步驟數與時間不設上限，也不套用題目自己的時限（模擬器比實機慢很多）。題目說明以外的錯誤（虛擬機或 `workloads/solve.py` 壞掉、子代理中斷、讀了容器以外和題目有關的檔案）才重做，並列出原因；沒有解出的照樣使用。
2. **錄製**：`workloads/solve.py tape` 把子代理的回答依原來的分組與順序交給真正的 Pi，由 `workloads/vm.py record` 錄下。每一步的呼叫與結束方式都要和解題時相同，不同就不用這卷，並回來請使用者決定。
3. **等待時間**取自子代理的紀錄：從上一個結果送出到每一段回答完成。每一段的內容在這段時間裡平均送出，每個串流事件 16 個字元（假設，沒有量過真正的 API）。
4. **不含的**：thinking 的文字（紀錄裡只有簽章，簽章照樣送出）；子代理沒有產生步驟的呼叫（讀指示、等待還沒結束的步驟），錄製時會逐一印出。

這些會讓每一輪的請求與回應大小和真的用 Pi 時不同，影響 H6b（TLS）與 harness 自己的指令數。

**已知差異**：
- 子代理同一個回答裡的幾步是一步接一步做的，Pi 是同時做的；它看到的長輸出（約 30 KB 以上）先是開頭 2 KB，要多一次讀檔才看得到其餘，Pi 的模型直接看得到 50 KB。
- 它也會看到使用者的 `CLAUDE.md` 等 Claude Code 自己的內容。
- 自動比對只看錯誤與結束碼；輸出文字不同的步驟會列出來給人看，不算失敗，因為時間與行程編號本來就會不同。

已知偏差：`cancel-async-tasks` 的 Python 與其他工具來自 Debian 13，是 RV64GC 編譯，向量指令會低估（D26）。`--print` 沒有終端機畫面更新的工作。`fix-ocaml-gc` 要建置整個編譯器，重播一次約 3 小時 45 到 50 分，沒有超過上限。

## 9. 正式重播的誤差（D32 的依據）

2026-12-26 到 12-27，每題冷快取重播 5 個種子，全部有效，沒有作廢的。每次的 user 指令數在 [`2026-12-26_replay-spread.json`](analysis/data/2026-12-26_replay-spread.json)；判定用 `make replay-check`。

| 題目 | 整個容器的 user | 其中 harness | 其中題目程式（門檻 1%） | kernel 佔比（門檻 2 個百分點） |
|---|---|---|---|---|
| `cancel-async-tasks` | 1.29% | 2.73% | 0.051% | 0.08 |
| `bn-fit-modify` | 0.23% | 1.40% | 0.014% | 0.06 |
| `git-multibranch` | 4.56% | 6.92% | 0.023% | 0.68 |
| `fix-ocaml-gc` | 0.006% | 1.23% | 0.006% | 0.01 |

- 整個容器的 user 有兩題超過 D17 原訂的 1%。前三題的差異幾乎都在 harness 行程裡；`fix-ocaml-gc` 的 harness 只佔很小一部分，影響不到總數。四題的題目程式最多差 0.051%。
- `fix-ocaml-gc` 的步驟就算編譯失敗，結束碼也是 0，所以另外查了行程：5 次的 `cc1`、`ocamlopt.opt`、`ocamltest.opt` 等行程數完全相同，編譯與測試都有做。每次約 3 小時 45 到 50 分。
- **原因只在 `git-multibranch` 用對照組查過**：同一卷錄音帶，Node.js 加上 `--single-threaded`（V8 不用別的執行緒編譯與回收垃圾），種子 1–3 的整個容器散布從 4.50% 降到 0.08%。所以差異來自 V8 的背景工作；背景執行緒差最多，主執行緒也跟著變。編譯與回收垃圾各佔多少沒有分開。
- 另外三題沒有做對照。`cancel-async-tasks` 也是背景執行緒差得最多；`bn-fit-modify` 是主執行緒差得比背景執行緒多，原因沒有查。
- 單一執行緒再固定雜湊與亂數種子，散布是 0.04%。多執行緒時固定種子會怎樣沒有試，所以不知道是什麼讓背景工作的時機每次不同。這 6 次對照只用來找原因，不列入結果。

## 10. KVM guest 對照組的設定（D33）

**已凍結，2026-12-26，早於任何人看到 KVM 計數或容器的 kernel 佔比**（寫入 git 晚於前 9 次有效的執行，見[結果頁](analysis/2026-12-27_agent-counts.md)第 5 節）**。** 只報告，不參與 H4 的判定。沒有標出處的是建議值。

| 項目 | 設定 | 說明 |
|---|---|---|
| 外層 | 和容器的正式重播相同：同一份映像、8 hart、`server` 級、icount、開機時刻 | 映像裡沒有的東西放在另一顆磁碟，映像不改 |
| VMM | Ubuntu 26.04 的 QEMU 10.2.1，`-accel kvm -cpu host -M virt` | riscv64 上目前只剩它可試 |
| 虛擬 CPU | 8 個 | 裁決 D33，和容器看到的 CPU 數相同 |
| 記憶體 | 2,560 MB | 裁決 D33。題目宣告的 2,048 MB 加 512 MB 給內層核心；和容器的上限不同，因為核心與檔案快取也在裡面 |
| 內層核心 | 和外層同一個 | 不用 initrd，直接以題目的映像當根目錄 |
| `zawrs` | 內層看不到：把裝置描述（device tree）裡的名字換成核心不認得的 | 裁決 D33。`-cpu host,zawrs=false` 關不掉（`vp/README.md`） |
| 內層的檔案系統 | 題目的容器映像原樣放進一個 ext4 磁碟檔，加上 `busybox`、題目說明與一支開機腳本 | virtio-blk，`cache=writeback` |
| 沙箱 | 虛擬機本身；裡面不再有容器，harness 以 root 執行 | 所以少了容器的 seccomp 與 namespace |
| 網路 | virtio-net 接到外層的 tap，不用 vhost | 封包由 VMM 處理；只連得到重播伺服器 |
| 錄音帶 | 和容器同一卷，步驟的比對規則也相同 | |
| 時間範圍 | 從啟動 VMM 之前到 VMM 結束 | 含內層核心開機，對應容器那邊的建立容器。內層關機前不執行 `sync`，內層還沒寫回的資料直接丟掉。QEMU 結束時會不會再把磁碟檔寫回外層磁碟，沒有查 |
| 歸屬 | VMM 自己的 cgroup | 第 4 節的五項 |
| 種子 | 1–3；`fix-ocaml-gc` 先只跑種子 1 | 裁決 D34。列出平均與散布 |

**和容器的其他差異**（反向驗證時列出，早於任何人看到 KVM 計數；大小都沒有量）：

- 程式當掉時，外層的容器會由 Ubuntu 的 apport 接收 core dump，內層沒有。`fix-ocaml-gc` 有一步會當掉，所以這一題的容器多了這份工作。
- 內層沒有 podman 設的限制（開檔數、行程數、`/dev/shm` 大小）、`HOSTNAME` 與 `container` 環境變數、預設路由與 DNS；harness 的輸出寫進檔案，不經過管線。
- 內層沒有記憶體 cgroup，Node.js 依整台虛擬機的記憶體決定 heap 大小。

凍結前試過（不掛計數 plugin）：`cancel-async-tasks`、`bn-fit-modify`、`git-multibranch` 都能在內層重播，步驟和錄音帶相同；其中 `cancel-async-tasks` 也在 icount 下跑完。`fix-ocaml-gc` 沒有先試，正式執行一次就有效。
