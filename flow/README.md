# flow/

檢查結果（status JSON）的格式與共用寫出程式，以及文件檢查。格式是本專案自訂的（D9），不引用其他 repo 的 schema，只用 Python 標準函式庫。

| 檔案 | 內容 |
|---|---|
| `status.py` | `write()` 寫結果檔、`load()` 讀回並重新核對、`run` 執行 checker |
| `neg_status.py` | negative test：每一種假 PASS 都必須被擋下（`make neg-status`） |
| `check_docs.py`、`neg_docs.py` | `make doc-check`、`make neg-doc`：文件引用的東西都存在，複製檔有出處 |
| `status/` | 產物，不進 git；證據檔在 `status/evidence/<check>/` |

## 怎麼寫一支 checker

1. 用 `status.item(...)` 建立檢查項，最後 `sys.exit(status.write("<check>", items))`。
2. 在 `Makefile` 用 `flow/status.py run <check> -- <指令>` 執行，不要直接執行 checker。
3. 為它寫 negative test：基準先 PASS，改壞後只有目標項轉 FAIL。

## 判定規則

checker 不能自己宣告結論，由 `status.py` 從檢查項算出：

| 情況 | 結論 | 離開碼 |
|---|---|---|
| 沒有任何檢查項 | FAIL | 1 |
| 任一項 FAIL | FAIL | 1 |
| 任一項 NOT_RUN，或沒有任何一項 PASS | INCOMPLETE | 2 |
| 其餘 | PASS | 0 |

`run` 在下列情況一律改寫成 FAIL：checker 當掉、沒寫結果檔、檔案讀不懂、離開碼與結論不符。執行前會先刪掉舊檔，所以不會讀到過期的結果。

檢查項：

- 狀態用 `project-plan.md` §10 的六個詞。
- PASS 必須附證據（原始輸出），以 sha256 綁定。
- 其他狀態必須寫原因；WAIVED 還要寫誰核准。
- ADVISORY 不影響結論。

結果檔記錄 repo 的 commit 與工作樹有沒有未提交的修改（`repo_dirty`）。`repo_dirty` 為 true 的結果不能當 Phase 出關證據；目前沒有程式強制這一點，靠出關時在乾淨 clone 重跑。

經過 `make` 執行時，FAIL 與 INCOMPLETE 的離開碼都會變成 2，要區分請看結果檔。

## doc-check

| 檢查項 | 內容 |
|---|---|
| `paths` | 文件（Markdown 與 HTML）的連結與程式碼字體裡的路徑、程式裡以頂層目錄開頭的檔名都存在，`檔案:行號` 不超過檔尾。只算 git 會收的檔案；還沒 commit 的新檔也算，所以出關仍要在乾淨 clone 重跑 |
| `findings` | Markdown 與 HTML 引用的研究 finding 存在；被推翻的只能引用「更正」 |
| `numbers` | D、O、H、R 與工作項編號都有定義；`status.md` 的決策與待裁決題目和 `project-plan.md` 一致 |
| `targets` | 文件與程式裡以程式碼字體寫的 make target 存在，且都在 `.PHONY` |
| `provenance` | `docs/provenance.md` 每一列都有檔案；每個 QEMU 修補寫明來源；有授權檔頭的程式檔都有一列；程式檔的檔名與內容沒有舊核心的名稱（repo 名稱除外；P2 做 CVA6 錨點時這條要放寬） |

還沒寫的文件與別處的檔案分別列在 `check_docs.py` 的 `PLANNED` 與 `ELSEWHERE`；檔案出現了或沒有人再引用，就會 FAIL，要從清單刪掉。

抓不到的：

- 沒用程式碼字體或連結寫的檔名、章節編號（§）、外部網址、表格裡的數字對不對、`status.md` 與 `task-list.md` 的進度是否一致。
- 不進 git 的路徑（`.tools/`、`build/`、`flow/status/` 底下）寫錯，log 標 `product`。
- 程式裡提到的根目錄檔案與編號。
- 整個 `env/qemu/` 是一個樣式，少一個修補要靠 env-check 的雜湊發現。
- 含 `<…>` 的樣式與 `pN.md`，log 標 `pattern`。
- 從別處複製、但沒有授權檔頭也沒登記的檔案。P0-9 時另外和 `open-riscv-cva6` 逐行比對過，結果沒有。
