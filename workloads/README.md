# workloads/

**Phase：P1。全部新寫。四題都已錄好，不花 API 費用（D30）；清單在 `tapes.json`。**

放什麼：agent 軌跡的錄製、重播與取樣工具，以及負載清單。

- 重播時注入預錄的 LLM 回應，讓 CPU 端工作可重複。注入端要走真實的 TLS 連線，否則加解密會被量成接近 0。
- 每條軌跡記錄：harness 與版本、任務、各 runtime 的來源與編譯選項、授權。
- 軌跡可能含機密或個資，入庫前要檢查；大型檔案不進 git，只留雜湊與取得方式。

P1 的負載已裁決（D14）：Pi（npm 版）、Terminal-Bench 2.1 選 4 題、容器加一組 KVM guest。量法、門檻與選題規則見 [`docs/workloads.md`](../docs/workloads.md)。

原規劃的原生工具對照組（編譯、pytest、pip install、git、Node.js 工具）不做（D18），理由見同一頁第 8 節。

## 檔案

| 檔案 | 用途 |
|---|---|
| [`tb21-tasks.md`](tb21-tasks.md) | 選題的分類與理由，在跑任何一題之前寫定 |
| `tasks.toml` | 題庫的 commit、Pi 與模型的版本、選上的題目與替換的基底映像、函式庫的除錯符號 |
| `vm.py` | 主機端：`image` 做映像、`record` 錄一題、`replay` 在計數 plugin 下重播一題；`--control` 是另外的四種執行：`warm` 暖快取（D21）、`pause` 等待較貴（D20）、`memory` 記憶體（H5）、`kvm` 在虛擬機裡（D33）；`kvm-disk` 做虛擬機要用的磁碟 |
| `memory.py` | 在虛擬機裡、容器外，每 0.1 秒（guest 時間）讀一次容器的匿名記憶體 |
| `image.sh`、`crypto_files.py` | 在虛擬機裡做映像；找出容器裡自帶 AES 或 SHA-2 的檔案（D23） |
| `agent.sh`、`mark.S` | 在虛擬機裡跑一次 agent，並標出三個階段 |
| `llm.py` | LLM 那一端：`record` 在主機上轉送到 API 並寫成錄音帶；`relay`、`replay` 在虛擬機裡，對 harness 走 TLS 1.3 |
| `npu_llm.py` | E2-5：在虛擬機裡取代 `llm.py`，每個請求先由平台的 NPU 算完，再送出錄音帶上的回答。由 `make platform-agent` 使用 |
| `solve.py`、`solve.mjs` | 不用付費 API 的錄製（D30）：`open`／`step`／`close` 讓子代理在題目的容器裡用 Pi 的工具解題；`tape` 把它的回答交給真正的 Pi 並錄下，再比對每一步的結束方式 |
| `solve-prompt.md` | 給子代理的指示，四題用同一份 |
| `tapes.json` | 四卷錄音帶的雜湊、步驟數、模型、答案怎麼檢查，以及作廢的嘗試與原因 |
| `kvm.sh`、`kvm.json` | 在虛擬機裡：做 KVM 磁碟、以 KVM guest 代替容器重播一次；磁碟的雜湊與套件版本 |
| `spread.py`、`neg_spread.py` | `make replay-check`：5 個種子的重播誤差是否在門檻內（D17、D32）；反向測試是 `make neg-replay`，也測 `vm.py` 判定重播有效或作廢的函式 |
| `h4.py`、`neg_h4.py` | `make h4`：照 `docs/workloads.md` 第 4 節判定 H4，在看到任何 kernel 佔比之前寫好；少一次執行就不判定，也不顯示佔比。反向測試是 `make neg-h4` |
| `report.py` | P1-7 的全部數字（5 個種子的平均與散布、暖快取、等待較貴、`candidate` 級、記憶體、KVM guest），寫成一個 JSON 檔；少一次執行就拒絕輸出，也由 `make neg-h4` 測 |
| `check_llm.py`、`neg_llm.py` | `make llm-check` 與它的反向測試 `make neg-llm`；用假的 API，不花錢 |

## 怎麼運作

- **容器**：podman 加 crun，自己的使用者 ID 對映與 network namespace，podman 預設的 seccomp 與 capabilities，記憶體照題目宣告的值。只在容器的檔案系統上多加東西：Pi、Ubuntu 26.04 的 Node.js 與它的所有函式庫（`/opt/pi`），以及 Ubuntu 的 Node.js 執行時會讀的幾個模組（`/usr/share/nodejs`）。所以每個容器用同一份 Node.js，與容器自己的 glibc 無關。
- **網路**：錄製時虛擬機只連得到主機上的 `llm.py record`，重播時網卡只通到 QEMU 內部，連不到主機與外面。
- **金鑰**：只在主機的 `llm.py record` 裡；虛擬機、映像與錄音帶都沒有。回應的標頭只留三種，因為其他的可能透露帳號；錯誤回應的內容照原樣留在錄音帶裡，沒有過濾。
- **費用上限**（付費 API 才有意義；`solve.py tape` 用本機的假 API，`.cost` 檔裡的金額不是真的）：每次回應後累計花費，達到 `--cap` 就不再送出請求。進行中的那一次不會中斷，所以可能超過上限一次請求的錢。
- **時鐘**：`vm.py image` 做完映像時把時刻寫進 `image.json`，錄製與重播都從那一刻開機。它晚於映像裡所有檔案，否則 `make` 會把建好的東西全部重建，重播就和錄製時做不同的工作。
- **同一份映像**：錄製與重播前都核對映像、函式清單、`agent.sh`、`llm.py` 的雜湊與 `tasks.toml`；錄音帶旁另有一個 JSON 檔，記下題目與這些雜湊，不同就不重播。每次重播另寫一份執行紀錄（種子、設定級、錄音帶的雜湊）。
- **錄壞的不能用**：回應沒有結尾、連線中斷、模型不符或達到上限時，錄音帶會記下原因，之後不再送出任何請求，`replay` 也不收這卷。沒有結尾的回應以請求允許的最大輸出計費，所以顯示的花費是上界。API 自己回報的錯誤（例如太忙）不算錄壞，Pi 會重試，重播時也照樣重現。
- **Pi 的 prompt cache 保溫關掉**：預設在工具執行超過 270 秒時重送一次請求。何時重送取決於時鐘，重播跟不上錄音帶。
- **「步驟不同」**（D21）：Pi 每次請求都帶著先前的全部工具呼叫與結果。`llm.py replay` 逐一比對順序、參數、是否出錯與結束碼，結果寫在 `verdict`，早於讀出任何計數。工具印出的內容不同不算。結束碼取自 Pi 寫在結果最後的狀態行（`Command exited with code N`、逾時、中止）；逾時訊息裡的秒數不比。
- **錄音帶不進 git**：內容含題目原文（題庫要求不得進入訓練資料）與模型的輸出。只記雜湊。

## 已知限制

- 錄音帶的模型回答來自 Claude Code 的子代理，不是 Pi 直接呼叫 API，差異列在 [`docs/workloads.md`](../docs/workloads.md) 第 8 節（D30）。
- 每次執行的紀錄沒有 QEMU 的版本。目前全部的執行都用同一個 QEMU 檔案（2026-12-26 00:35 建好）；重建 QEMU 之後不能和這些結果混用，程式看不出來。
- 作廢的對照也要重跑。確定做不出來時（D20'），由人把原因寫進該題 `controls` 目錄下名為 `no-pause` 的檔案，H4 才會判 INCONCLUSIVE。
- H5 的「還沒送出第一個請求」以容器連上重播伺服器的那一刻判斷：基線是連上之前最後一次讀到的值。
- Pi 以 `--print` 執行，不開終端機畫面，所以沒有算到畫面更新的工作。
- 階段 2 從 `podman run` 返回開始，比 harness 結束稍晚。多出來的是 podman 收尾，只影響全系統的佔比，不影響容器的。
- `crypto_files.py` 找不到沒有查表的 AES（bit-sliced）。找到的檔案中，只有 OpenSSL 與 Nettle 會計入 H6b，其餘在 `image.json` 標為 `"in the list": false`。
