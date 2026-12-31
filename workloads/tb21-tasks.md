# Terminal-Bench 2.1 的分類

[`docs/workloads.md`](../docs/workloads.md) 第 6 節第 1–3 步的結果，在跑任何一題之前寫定（2026-12-26）。之後不得因為某題好不好跑而改分類。

- 題庫：`https://github.com/harbor-framework/terminal-bench-2-1`，commit `12b7565679ce5006230b820666353673a133db93`（Apache-2.0），共 89 題。這裡只有題目的 id 與自己寫的理由，沒有複製題目內容。
- 只看設定檔就剔除的：宣告記憶體超過 4 GB 的 8 題（`caffe-cifar-10`、`filter-js-from-html`、`gpt2-codegolf`、`mcmc-sampling-stan`、`mteb-leaderboard`、`rstan-to-pystan`、`torch-pipeline-parallelism`、`torch-tensor-parallelism`）。沒有題目需要 GPU。
- 其餘 81 題由兩個互相看不到答案的 agent 只讀題目說明各分一次，74 題相同；不同的與規則沒寫清楚的依 D24 處理：要的是 Python 以外、也不用編譯的程式時，四類都不符合；要架起伺服器的算服務。這樣改了兩人一致答案的有：`adaptive-rejection-sampler`、`extract-elf`、`query-optimize`、`sparql-university`。
- 「?」表示兩人中至少有一人覺得別人可能會分到別類。

每一類照下面的順序試，取第一個能建成 riscv64 映像又能離線重播的。

## 編譯（14）

| 題目 | 理由 |
|---|---|
| `build-cython-ext` | 要從原始碼編譯並安裝 Cython 擴充，同時修正 Python 套件相容性 |
| `build-pmars` | 從 Debian 原始碼編譯出不含 X11 的執行檔 |
| `build-pov-ray` | 下載舊版原始碼後編譯並安裝 |
| `compile-compcert` | 從原始碼建置 CompCert 編譯器 |
| `custom-memory-heap-crash` ? | 要修正 C++ 原始碼，使其編譯後的發行版能正常執行 |
| `fix-ocaml-gc` | 修好執行期原始碼，讓 OCaml 編譯器能完成自舉建置 |
| `make-doom-for-mips` | 把 Doom 原始碼交叉編譯成 MIPS ELF |
| `path-tracing` | 要寫出可用 gcc 編譯並重現影像的 C 程式 |
| `path-tracing-reverse` | 要寫出編譯後行為與既有執行檔相同的 C 原始碼 |
| `polyglot-c-py` ? | 同一檔案須能由 gcc 編譯，也能由 Python 執行 |
| `polyglot-rust-c` | 同一原始檔須能分別以 rustc 與 g++ 編譯成可用程式 |
| `portfolio-optimization` | 要完成 C 擴充並編譯，另需補完 Python 包裝檔 |
| `pytorch-model-cli` ? | 要交付可執行的二進位推論工具，另附權重與預測檔，但沒指定原始語言 |
| `sqlite-with-gcov` | 以覆蓋率選項從原始碼編譯 SQLite |

## Python 程式與測試（18）

| 題目 | 理由 |
|---|---|
| `cancel-async-tasks` | 要寫一個限制並行數的 Python 非同步函式 |
| `cobol-modernization` | 把 COBOL 程式以 Python 腳本重新實作 |
| `distribution-search` | 文字明確要求 Python 腳本，並由它產生 npy 結果檔 |
| `feal-differential-cryptanalysis` | 要在 attack.py 內實作差分攻擊函式 |
| `fix-code-vulnerability` | 要修補 Python 框架的漏洞，另附一份 JSONL 報告 |
| `headless-terminal` | 要以 Python 類別實作無頭終端機介面 |
| `hf-model-inference` ? | 要寫 Flask API 並在背景運行，依順序 Python 優先，但重點也可看成服務 |
| `kv-store-grpc` ? | 要寫 server.py 並保持 gRPC 服務運行，依順序 Python 優先 |
| `largest-eigenval` | 要完成並加速 eigen.py 裡的 Python 函式 |
| `merge-diff-arc-agi-task` ? | 除了合併 git 分支，還要在 algo.py 寫出正確的映射函式 |
| `model-extraction-relu-logits` | 要寫 steal.py 來還原權重矩陣並存檔 |
| `modernize-scientific-stack` | 把 Python 2 舊腳本改寫為現代版本並附相依清單 |
| `openssl-selfsigned-cert` ? | 多數產物是憑證檔案，但也明確要求檢查用 Python 腳本，依順序歸 Python |
| `pypi-server` ? | 要建立 Python 套件並以本機套件伺服器提供，依順序 Python 優先 |
| `pytorch-model-recovery` ? | 要求定義還原模型的 Python 類別，但最終檢視的是模型檔 |
| `reshard-c4-data` | 要寫壓縮與還原資料分片的兩支 Python 腳本 |
| `sam-cell-seg` | 要寫一支用 MobileSAM 轉換遮罩的 Python 腳本 |
| `video-processing` | 要寫分析跨欄影片的 Python 腳本 |

## 檔案與文字處理（34）

| 題目 | 理由 |
|---|---|
| `bn-fit-modify` | 要交付的是邊清單與抽樣結果等 CSV 檔 |
| `break-filter-js-from-html` | 要交付一個能繞過過濾器的 HTML 檔 |
| `chess-best-move` ? | 從棋盤圖判讀後把最佳著法寫成結果檔，但也可視為純思考題 |
| `circuit-fibsqrt` ? | 要產生一份邏輯閘描述文字檔，不過本質接近電路設計 |
| `code-from-image` ? | 最終要的是計算結果檔，實作語言不限，因此歸類有些模糊 |
| `constraints-scheduling` | 讀取行事曆後產出一份 ICS 會議檔 |
| `count-dataset-tokens` ? | 計算資料集 token 數並把數字寫入答案檔 |
| `crack-7z-hash` | 從加密壓縮檔取出內容並寫成結果檔 |
| `db-wal-recovery` | 修復 WAL 檔並把救回的資料輸出成 JSON |
| `dna-assembly` ? | 交付物是引子序列的 FASTA 檔，但核心是生物設計 |
| `dna-insert` ? | 交付物是突變引子的 FASTA 檔，但核心是生物設計 |
| `extract-moves-from-video` | 從影片轉錄玩家指令並存成文字檔 |
| `feal-linear-cryptanalysis` ? | 要交的是解密後的明文檔，攻擊程式的語言沒有限定 |
| `financial-document-processor` | 分類並搬移文件，再彙整出發票 CSV |
| `fix-git` | 找回遺失的 git 變更並合併進 master |
| `gcode-to-text` ? | 從 gcode 判讀出列印文字並寫入結果檔，也帶有判讀題性質 |
| `git-leak-recovery` | 救回外洩的機密並清理 git 儲存庫 |
| `large-scale-text-editing` | 以 Vim 巨集腳本把大型 CSV 轉成指定內容 |
| `llm-inference-batching-scheduler` ? | 列出的交付物是兩份批次計畫 JSONL，排程程式本身沒有指定形式 |
| `log-summary-date-ranges` | 統計多個日誌的嚴重等級並輸出 CSV |
| `mteb-retrieve` ? | 以嵌入模型檢索後把指定的那一行寫入結果檔 |
| `multi-source-data-merger` | 合併三種格式的資料並輸出 Parquet 與衝突報告 |
| `overfull-hbox` | 只能替換文字檔中的同義詞來消除排版警告 |
| `password-recovery` | 鑑識救回已刪除檔案中的密碼並寫入結果檔 |
| `protein-assembly` ? | 交付物是基因片段序列文字檔，但核心是蛋白質設計 |
| `raman-fitting` | 擬合光譜峰值後把參數寫成 JSON |
| `regex-chess` ? | 要產出一份正規表示式配對的 JSON 檔，實質上卻像在寫程式 |
| `regex-log` ? | 要把比對日期的正規表示式存成文字檔，也可視為純思考題 |
| `sanitize-git-repo` | 在儲存庫檔案中找出金鑰並換成佔位字串 |
| `sqlite-db-truncate` | 從截斷的資料庫救回資料列並輸出 JSON |
| `train-fasttext` ? | 交付物是訓練好的模型檔，只能以結果檔勉強歸類 |
| `tune-mjcf` | 要調整並另存一份模擬模型的 XML 檔 |
| `vulnerable-secret` | 從執行檔取出隱藏金鑰並寫入結果檔 |
| `write-compressor` | 要交付一份能被既有解壓程式還原的壓縮資料檔 |

## 服務與網路（7）

| 題目 | 理由 |
|---|---|
| `configure-git-webserver` ? | 要架起 git 伺服器，推送後能用 HTTP 取得（D24） |
| `git-multibranch` ? | 要架起 SSH 的 git 伺服器與兩個 HTTPS 端點（D24） |
| `install-windows-3.11` | 要讓虛擬機持續執行並可經 VNC 與網頁連入 |
| `mailman` ? | 要讓郵件論壇伺服器運作，設定檔只是附帶要求 |
| `nginx-request-logging` ? | 要架起在 8080 埠執行的 Nginx（D24） |
| `qemu-alpine-ssh` | 要讓虛擬機內的 SSH 服務可從本機連入 |
| `qemu-startup` | 要讓虛擬機在背景執行並可用 telnet 連線 |

## 都不符合，不選（8）

| 題目 | 理由 |
|---|---|
| `adaptive-rejection-sampler` ? | 要的是 R 程式，不是 Python，也不用編譯（D24） |
| `extract-elf` ? | 要的是 JavaScript 程式，不是 Python，也不用編譯（D24） |
| `make-mips-interpreter` ? | 要的是 JavaScript 程式，不是 Python，也不用編譯（D24） |
| `prove-plus-comm` ? | 要的是 Coq 證明 |
| `query-optimize` ? | 要的是 SQL 程式，不是 Python，也不用編譯（D24） |
| `schemelike-metacircular-eval` ? | 要的是 Scheme 程式，不是 Python，也不用編譯（D24） |
| `sparql-university` ? | 要的是 SPARQL 程式，不是 Python，也不用編譯（D24） |
| `winning-avg-corewars` ? | 要的是 Redcode 程式，不是 Python，也不用編譯（D24） |

## 依順序試的結果（2026-12-26）

還沒有錄過、也沒有看過任何一題的計數。「能離線重播」要錄完才知道，所以選上的題目在錄製之後仍可能依規則換成同類的下一題。

| 類別 | 題目 | 結果 |
|---|---|---|
| 編譯 | `build-cython-ext` | 剔除：要從網路取得原始碼（D25）；映像在 riscv64 也建不成（Debian 12 沒有 riscv64，Debian 13 缺它要的 `libgl1-mesa-glx`） |
| 編譯 | `build-pmars`、`build-pov-ray`、`compile-compcert` | 剔除：要下載原始碼或工具（D25），映像沒有試建 |
| 編譯 | `custom-memory-heap-crash` | 剔除：要修的當機在 riscv64 上不出現（D27） |
| 編譯 | `fix-ocaml-gc` | 選上。映像在 Ubuntu 26.04 建成；在容器裡照原樣 `make`，自舉到標準函式庫時 `Segmentation fault`，所以題目的問題在 riscv64 上也出現（D27） |
| Python | `cancel-async-tasks` | 選上 |
| 檔案 | `bn-fit-modify` | 選上 |
| 服務 | `configure-git-webserver` | 剔除：映像裡沒有 git，只能下載（D25） |
| 服務 | `git-multibranch` | 選上 |
