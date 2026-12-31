# spec/

**Phase：P0（P0-7 完成）。全部新寫，只有 `ref/` 是外部檔案。**

放什麼：ISA 與 hart 參數的機器可讀單一來源，以及由它產生各工具設定的程式。

| 檔案 | 內容 |
|---|---|
| `isa.toml` | extension 清單、分級、相依關係、M-mode 對應項、hart 參數、具名例外（每項有理由與出處） |
| `isa.py` | 產生器：`python3 spec/isa.py qemu\|spike\|gcc\|list --level rva23\|server\|candidate` |
| `check_spec.py` | `make spec-check` |
| `neg_spec.py` | `make neg-spec` |
| `ref/udb-RVA23S64.yaml` | UDB 的 RVA23S64 清單，只當對照，來源見 `docs/provenance.md` |

## 三級

| 級別 | 內容 | 用途 |
|---|---|---|
| `rva23` | RVA23S64 必要項目 | 合規基準 |
| `server` | 再加 Server Platform v1.0 規則 RVA_020 的 extension 與 SEE_020 的 trigger 數量 | 建議的商用目標線，待 O1 裁決；P1 的 VP 要開 AIA，所以從這級開始用 |
| `candidate` | 再加待量測的項目 | 只供 VP 量測，不代表要做 |

標 `mmode` 的項目不在 profile 裡，是核心為了提供對應的 S-mode 功能需要的 M-mode 部分；產品要哪些 M-mode extension 由 O2 決定。

## 檢查比對什麼

產生的參數都來自同一份檔案，互相比對沒有意義，所以對照物都來自外部：

- `rva23` 級與 UDB 的 RVA23S64 必要清單完全相同。
- `rva23`、`server` 兩級與 QEMU 內建的 `rva23s64`、`riscv-server-ref` 相同，標 `mmode` 的除外；MMU、VLEN 等設定也要相同。PMP 例外：QEMU 的這兩個 CPU 沒有 PMP，我們打開。
- 每一級的設定，QEMU、Spike、GCC 都要接受且沒有警告；QEMU 與 GCC 宣告的清單要與本檔相符。
- 例外要仍然成立：工具後來支援了，對應的例外就會讓檢查 FAIL。
- 待量測項目與 `docs/arch/isa-extensions.md` §6 的表一致。

限制：

- **工具宣告有，不代表行為正確。** 例如 QEMU 只要 priv 版本夠新就一律宣告 `ssstrict`。行為由 `make isa-probe` 實測，差異列在 `vp/isa_probe/exceptions.toml`。
- **Spike 只驗得到「名稱被接受」與位址轉換模式**，它不會另外回報 extension 清單。
- **相依關係寫錯但沒有造成清單差異時，這裡抓不到。** 少了 `Smctr` 也抓不到：沒有工具會回報它。
- **`mmode` 項目多列了不會被抓到**，因為 profile 沒有規範 M-mode。
- Spike 的 trigger 數量與兩邊的 HPM 計數器數量（QEMU 16、Spike 29，RVA_060 要求至少 6）沒有比對。

用這些設定時要知道的差異（2026-12-25 用釘版工具實測）：

- **`aia=aplic-imsic` 是 QEMU 的 machine 選項，不在 `isa.py` 的輸出裡。** 不加它就沒有 IMSIC 暫存器；加了它，`rva23` 級會多出 Ssaia、Smaia。
- **QEMU 進 S-mode 前要先設一個 PMP 區段，否則立刻出錯。** Spike 重置時已經全開，不會出錯。
- **`rva23` 級讀 trigger CSR，QEMU 會 trap，Spike 讀到 0。** Spike 沒有選項能拿掉這些 CSR。

## 為什麼不直接用 ACT4 或 Sail 的格式

ACT4 用 UDB 設定檔，Sail 用自己的 JSON。兩者都沒有分級、理由與工具例外的欄位，所以本專案用自己的 TOML（Python 標準函式庫可讀），但 extension 名稱與 UDB 相同。P4 接 ACT4 時，再由本檔產生 UDB 設定檔；目前沒有這個輸出。
