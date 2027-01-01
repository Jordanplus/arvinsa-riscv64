# sw/llm/

**階段：E2-2、E2-5。Qwen3-0.6B 在平台的 Linux 上執行，矩陣乘法由 NPU 陣列做。全部是新寫的，不用 C 函式庫。**

| 檔案 | 內容 |
|---|---|
| `convert.py` | 在 Mac 上把 Hugging Face 的權重轉成一個檔案：INT8，或 INT4 加每 128 個輸入一個 scale（D49） |
| `main.c`、`linux.h`、`start.S` | 模型本身。是小型 Linux 裡唯一的程式時：載入 driver、從磁碟映射模型檔、讀 prompt 的 token 編號、逐一產生 token。是一般行程時：從標準輸入一個接一個收請求，KV cache 留著，只算新的 token（E2-5） |
| `chat.py` | 在平台上把 agent 的請求轉成 token：Messages API 的內容排成 ChatML，再用模型附的 tokenizer 檔切。只用 Python 標準函式庫 |
| `matmul.h` | 矩陣乘法的介面，下面兩個檔案各寫一份 |
| `matmul_npu.c` | 切成小塊、編成命令與工作，交給 `/dev/npu0` |
| `matmul_cpu.c` | 純 CPU 的參考（D50）：直接照定義算，讀沒有打包過的權重 |
| `host/host.c` | 讓 `main.c` 在 Mac 上執行，沒有陣列，給 `make platform-agent` 當參考 |
| `reference.py` | 在 Mac 上用 transformers 算同一個模型，在同樣的地方捨入，用來檢查 `main.c` 的浮點部分 |
| `quant.py` | `make llm-quant`：量化後和原模型差多少，沒有判定 |

權重由 `env/install.sh qwen3` 安裝（1.5 GB，commit 與 sha256 釘在 `env/versions.mk`）。轉換與比對需要 Mac 的 Python 有 numpy、torch、transformers、tokenizers；沒有的話 `make platform-llm` 會是 NOT_RUN。

## 分工

- **NPU 做所有矩陣乘法**：每層的 7 個、attention 的 Q·Kᵀ 與 softmax·V、最後選字的那一個。結果都以 INT32 取回。
- **CPU 做其餘部分**，float32：找每一列輸入的 scale 並轉成 INT8、乘回 scale、RMSNorm、位置旋轉、softmax、SiLU。
- KV cache 是 INT8，每個 token 一個 scale。V 的 scale 先乘進 softmax 的結果，因為一次矩陣乘法的一列輸入只能有一個 scale。
- 選字那一層（也是 embedding）在 INT4 的設定裡仍是 INT8。
- 程式固定在 hart 0，Linux 把陣列的中斷都交給它（D57）。這是平台上看到的行為，不是查詢得來的；換了中斷控制器要重看，錯了結果不變，只是多花指令，`make platform-traffic` 會 FAIL。
- prompt 每 32 個 token 一批。每次選 logit 最大的 token，沒有取樣。

## 權重放在哪裡

driver 給一塊實體連續的記憶體，載入時把整個模型打包進去，加上 KV cache，INT8 約 603 MB、INT4 約 383 MB（KV cache 很短時）。所以開機參數要有 `cma=1200M`，RAM 3 GB。模型檔的標頭佔 16 KiB，之後每個權重一個 byte，INT4 也是；打包寫錯時兩邊的結果會不同。

一個輸入矩陣留在 scratchpad 的下半部，權重每次搬 8 塊、兩個位置輪流用。邊長 4 的陣列放不下 3,072 個輸入，程式會停下來並說明；檢查只用邊長 16 與 64。

## 計數用的標記

程式用不做事的指令說明現在是哪個階段（載入、提問、回答、選字）、哪塊記憶體是什麼用途（輸入、輸出、weight、KV cache），定義在 `linux.h`。`platform/traffic.c` 與 `vp/count/count.c` 看得懂，平常沒有作用。標了 `PART` 的函式不會被編譯器併進別的函式，才能分開數。

## 限制

- 沒有時間數據。這裡的毫秒是模擬器花的時間。
- 只用一個陣列；多個陣列怎麼分工是 E3、E4 的題目。
- `chat.py` 的 ChatML 格式是憑記憶寫的，沒有和官方的樣板比對過；回答照錄音帶，所以只影響 token 數，不影響步驟。錄音帶裡大部分的思考內容是空的（API 沒有給），回答的 token 數因此低估。
- 量化用最簡單的方法，沒有校正資料；INT4 的選字和原模型差得比較多，數字見 `project-plan.md` D49。
