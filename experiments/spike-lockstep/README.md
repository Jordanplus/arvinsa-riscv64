# 試驗 A：Spike 逐指令比對（lockstep）

2026-12-27，P2-6，依 D38。這是拋棄式原型，不是 P4 的產品程式。

## 結論

**可行。** 固定版本的上游 Spike 可以當函式庫，一次走一步，和另一個核心逐事件比對。用的就是 `.tools/` 那份（含 D11 的 1 個修補），沒有為這個試驗另外改 Spike，也不用它的 `sim_t`。

- **待測核心用 QEMU 代替**，因為還沒有 RTL。它是獨立寫的，所以比對遇到的是真的差異。
- **基準一致：** 兩支裸機程式在三級 ISA 上全部比對到結尾。`make instret` 的 54 段程式每級約 36 萬個事件（指令、例外、中斷）；`edges.S` 約 700 個事件，專測合法但少見的行為。
- **植入錯誤必 FAIL：** 226 個錯誤都在預期的事件、以預期的原因停下；其中 4 個是在執行中的 QEMU 裡改暫存器。另有 2 個合法的改動必須放過。
- **檢查有牙：** 把 `lockstep.cc` 逐一放寬成 113 個版本，104 個會變紅。其餘 9 個：4 個要有兩階段位址轉換或 guest 才測得到（`mtinst` 三個、guest 的 `time` 一個），5 個放寬後結果不變或另有檢查擋住。這是一次性測試，腳本沒有納入 repo。
- **速度：** 每級 2.4 秒，約每秒 15 萬個事件，含讀文字檔與每步比對全部暫存器（Apple M5，單執行緒）。

重跑：`python3 experiments/spike-lockstep/check.py`，約 40 秒。需要 `.tools/` 的 QEMU、Spike 與 GCC。

## 既有的 tandem 要重寫多少

對象是 `open-riscv-cva6/rtl/tb/tandem.cpp`（413 行），只讀不改。

| 部分 | 處理 |
|---|---|
| 事件模型（退休、trap、中斷）與「誰說了算」的規則：周邊讀值、計數器、pending 位元、中斷注入、WFI | 規則沿用，已在這裡重寫並驗證 |
| 建立 Spike 與設定參數（`openhw::Simulation`、`openhw::Params`、取 protected 成員） | 全部重寫；改成自己的 `simif_t` 加 `processor_t`，只用公開成員 |
| 只比整數暫存器與單一筆 store | 不夠用；這裡另外比 F、V、CSR、特權級、實體位址與多筆存取 |
| SC 失敗時由核心決定、Debug Mode 的停機事件 | 規則可沿用，這裡沒有測（見「沒有涵蓋」） |

## 上游介面要注意的事

上游明言 C++ 介面不是公開 API `[reuse F08 備註]`，換版本時要重跑本目錄的檢查。這次踩到的：

1. **`sim_t` 代做的設定要自己補：** 虛擬位址寬度（`set_max_vaddr_bits`），沒設的話 `satp` 寫不進去。
2. **`put_csr` 不檢查前提：** `mstatus.FS` 關著時寫 `fflags`，Spike 直接 abort。
3. **commit log 不完整：** 沒有 `cbo.zero` 的寫入、沒有實體位址，跨頁 store 在第二頁失敗時也不記已寫入的部分。改用公開的 `memtracer_t` 就都看得到。
4. **沒有「這一步是退休還是 trap」的回報：** 用 log 裡 `epc`、`cause`、`tval` 三個 CSR 同時被寫來判斷。
5. **commit log 一定會印出文字：** 只能導到 `/dev/null`，不能只取資料。

## 核心可以和 Spike 不同的地方

每條規則用了幾次都會印出來，`check.py` 釘死次數，變多就 FAIL。

| 差異 | 處理 |
|---|---|
| `cycle`、`mcycle`、`time` 的讀值 | 用核心的值；`time`、`cycle` 不能倒退，除非軟體寫了 `mcycle` |
| `mip`、`sip` 的讀值 | 裝置驅動的位元可以多，不能少掉軟體設的；其他位元要相同 |
| 什麼時候進中斷 | 由核心決定。軟體中斷要真的 pending；計時器中斷之後第一次讀到的 `time` 不能早於 `stimecmp` |
| 周邊的讀值 | 用核心的值；存取的次數、順序與大小要相同 |
| 未對齊的 `lr`、`sc`、AMO | cause 可以是 misaligned 或 access fault |
| `mtinst`、`htinst` | 零，或正確轉換後的指令（向量與 Zcb 只接受零） |
| fault-only-first 載入後的 `vl` | 用核心的值，限 1 到原本的 `vl` |
| 浮點或向量指令沒有改變浮點狀態時的 `FS` | 可以不標 Dirty，但不能從 Dirty 退回 |
| 跨頁的存取在第二頁失敗 | 第一頁那部分可以做了或沒做；記憶體以核心為準（手冊 `supervisor.adoc`：「a portion of a misaligned store … may become visible」） |
| `sc` 沒有理由地失敗 | 可以，但 `rd` 要非零，而且沒有寫入 |
| `medeleg` 第 18 位元，核心沒有 Zicfilp、Zicfiss 時 | 可以寫得進去，但不能自己變 |

另外三種是 QEMU 端看不到，不是核心的自由；真的 RTL 應該要能比對：guest 執行中的 host CSR、trap 當下的 `minstret`、trap 前一道指令的 CSR（trap 後才比）。

## 沒有涵蓋

- 真的 RTL，以及和 Verilator 的連接；事件是先寫成檔案再比，不是同步進行。
- 多 hart、Linux 開機、Debug Mode、VLEN 128 以外的設定。
- guest 自己處理的中斷：遇到會停下並回報 `unsupported`。
- 太晚進或漏掉的中斷：比對器不知道中斷何時該來。外部中斷也沒有裝置會發出。
- 兩階段位址轉換與 guest page fault。
- fault-only-first 載入提早結束，下一刻又剛好有 trap：這時看不到 `vl`，會誤報。
- 向量存取對 RAM 的次數與順序；純量與裝置的有比對。
- 硬體更新 A/D 位元：這支程式沒有用到。
- 起點的暫存器取自核心，只檢查 M-mode、`MIE`、`MPRV`。

## 對 P4 的建議（未裁決）

- RTL 的退休介面除了一般 RVFI 欄位，還要給：F、V 與 CSR 的寫入、每筆存取的實體位址、`vl` 的實際結果、trap 當下的 CSR。
- 比對規則寫在一處，每條都附反向測試，並釘死使用次數。前兩版的檢查都全部通過，獨立審查仍各找到幾類會放過的錯誤，第二次還找到會誤報合法行為的規則。最後一版只有自己的測試驗過，沒有第三輪獨立審查。

## 檔案與事件格式

| 檔案 | 內容 |
|---|---|
| `events.c` | QEMU plugin，扮演待測核心，寫出事件 |
| `lockstep.cc` | 連結 Spike，逐事件比對，遇到第一個差異就停 |
| `edges.S` | 第二支程式：少見但合法的行為 |
| `check.py` | 建置、跑三級基準、植入錯誤 |

一行一個事件，數字是十六進位，`E` 的除外：

```
S pc priv 暫存器...                起點，全部暫存器
R pc 指令 下一個pc priv 改變的暫存器... 存取...     退休
T cause pc 下一個pc priv ...       例外
I cause pc 下一個pc priv ...       中斷
E 事件數（十進位）                 結尾
```

暫存器寫成 `x5=…`、`f3=…`、`v2=…`、`mstatus=…`；存取寫成 `l:虛擬位址:實體位址:位元組數:資料`，store 用 `s`，跨頁的拆成兩筆。priv 是 0、1、3，在 guest 裡加 4。priv 是 `-` 表示緊接著有 trap，這一刻的 CSR 看不到。
