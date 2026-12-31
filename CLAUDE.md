# arvinsa-riscv64 專案規則

- **計畫文件**：`project-plan.md` 就是工作區 `CLAUDE.md` 所說的 plan.md，不要另建 plan.md。使用者的每個裁決都要回寫 `project-plan.md` §1／§2 與 `status.md`；影響定位時也更新 `README.md`。
- **改判**：開新列（D6'），舊列加刪除線，不刪除。
- **只做模型（D3'）**：目標是虛擬平台上 CPU 加 NPU 加 DDR 的架構探討，不寫產品 RTL，不做商用 IP。`experiments/` 是已完成的拋棄式試驗。
- **狀態詞彙**：照 `project-plan.md` §10。沒跑就是 `NOT_RUN`；沒有 `docs/phase_exit/pN.md` 就不能把 Phase 標 PASS。
- **每個 checker 都要有 negative test**：基準必須先 PASS，改壞後目標項必須 FAIL；checker 當掉或沒有狀態檔也算 FAIL。
- **數字要有出處**：引用 `[面向 編號]`、檔案加行號、或 run 編號；沒有就標「推測」或「建議值」。被推翻的 finding 只能引用更正後的內容。
- **門檻先定再量**：H4 與重播誤差的門檻在看到第一筆負載數據前凍結；tool-call 延遲的上限在 P3 開始前訂（D15）。訂了之後不得更改。
- **QEMU 的數字不能回答與時間有關的問題**（stall、延遲、context switch 率）。
- **未校準的模型分數一律標「未校準」**，也不得用來替 H1、H2 作結。
- **不動別人的 VM**：機器上名為 `cva6-build` 的 lima VM 不屬於本專案。
- **複製檔**：從 `open-riscv-cva6` 複製任何檔案時，同一個 commit 更新 `docs/provenance.md`；不得改動原專案。
- **與 `private-ai-cpu` 互不依賴（D5）**：不引用它的檔案當輸入。
- **目錄**：到對應 Phase 才建立新的頂層目錄，見 `project-plan.md` §8。
