# 送一個命令的成本（E2-4b）

拋棄式的量測：核心替語言模型送 NPU 命令時，每一部分執行多少道指令，以及幾種改法各省多少。結論在 [`docs/analysis/2026-12-31_llm-counts.md`](../../docs/analysis/2026-12-31_llm-counts.md) 第 4 節，數字在 [`docs/analysis/data/2026-12-31_command-cost.json`](../../docs/analysis/data/2026-12-31_command-cost.json)。

```
python3 experiments/command-cost/run.py [--json 檔案] [版本...]
```

- 每個版本約一分鐘、一顆核心，全部約兩分鐘；只寫 `build/command-cost/`，不改 `sw/`。需要的東西和 `make platform-traffic` 相同，另外要核心的 `System.map`（在 `linux-modules` 套件裡，用 `--symbols` 指定）。
- `blocks.c` 是 QEMU plugin，數核心與韌體的每一段程式在哪個行程裡執行幾次；`run.py` 依 `System.map` 換成函式名稱，再分成幾部分。
- 每個版本都要先通過 `platform-traffic` 的檢查，而且總數和 `vp/count/count.c` 的差要在 0.5% 以內（實際約 0.2%），否則停止。
- 各版本的改法寫在 `run.py` 的 `VARIANTS`。`check without rows` 只用來看成本，直接拿來用不安全，理由在分析頁。
- 數字是用 commit `fd8a6ea` 的軟體量的。之後 runtime 自己固定在收中斷的 hart（D57），現在重跑，每個版本都已經固定；要重現原來的數字，先取出那個 commit。
