# sw/

**`npu/`：Linux 用 NPU 的 driver（E2-1），見 [`npu/README.md`](npu/README.md)。`llm/`：在平台上執行的語言模型（E2-2），見 [`llm/README.md`](llm/README.md)。以下是 P1 的部分，只有說明；開機檢查用的 Ubuntu 映像由 `env/install.sh image` 下載（釘日期與 sha256），檢查在 `vp/boot/`。**

放什麼：韌體、kernel 與 rootfs 的建置或下載腳本，以及映像檢查。

- 主要路線：以 Ubuntu 26.04 riscv64 cloud image 當 agent 負載的 rootfs，安裝 Pi 與容器的腳本在 `workloads/image.sh`。
- 最小映像：自建 OpenSBI、Linux、BusyBox，供日後 RTL 模擬使用，P4 前再做。
- 可參考 `open-riscv-cva6/sw/` 的 `build_image.sh`、`check_image.py`、`isa_scan.py`。它的映像沒有網路、git、Python、Node.js，也關掉 FPU，不能直接用。
