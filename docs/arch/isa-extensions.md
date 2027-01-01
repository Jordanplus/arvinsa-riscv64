# ISA 與 extension 探討（初版）

最後更新：2026-12-31　狀態：**初版；P1 的代理指標已有數據（第 6 節），還沒有任何時間或 cycle 的數據**

本文件回答「ISA 要加哪些 extension」。結論欄是目前的建議；標「待量測」的項目由 P1 的動態使用率與 P3 的模型數據決定，之後在本文件補上數據出處。

2026-12-31 起不做商用 IP 與 RTL（D3'），下面說的「實作」與「硬體成本」只用來決定模型裡放什麼。

引用格式：`[面向 編號]` 見 [`../analysis/2026-12-25_research-findings.md`](../analysis/2026-12-25_research-findings.md)。標「推測」者沒有出處。**硬體成本欄全部是推測**，研究中沒有找到各 extension 的公開面積數字（V 與 CFI 除外，見各節）。

---

## 1. 結論

1. **建議基準是 RVA23S64（待使用者確認，O1）。** 理由是軟體生態，不是效能：Ubuntu 25.10 起最低基準就是 RVA23，26.04 LTS 沿用 `[isa ISA-07]`。Debian 與 Fedora 在查證時仍是 RV64GC，所以說法限「Ubuntu 25.10 以後需要」。
2. **採用 RVA23S64，V 與 H 就不能省。** 兩者都是必要項目 `[isa ISA-01、ISA-03]`。能調整的是實作規模，不是要不要做。
3. **建議再對齊 Server Platform v1.0 的 hart 規則**（待裁決 O1）。目標是多沙箱伺服器，AIA、Sv48、debug 這些東西事後補會動到特權架構。
4. **目前不定義任何自訂指令。** 沒有證據顯示既有 extension 有解不了的缺口；新指令也會讓標準發行版用不到。P1 若找到具體缺口再議。
5. **RVA23 之後沒有查到下一個 major profile 的草案**，只有加選項的 RVA23.1；其 TSC 送交 Board 的表決已於 2026-09-25 通過，Board 是否正式批准未確認 `[isa ISA-05、ISA-06]`。

---

## 2. 合規線：RVA23S64 必要項目（採用後不可裁）

完整清單依 `[isa ISA-01、ISA-03]`，出處為 riscv-isa-manual `src/profiles/rva23.adoc` 第 21–88、172–245 行。

| 類別 | Extension | 對 agent 負載的意義 | 實作注意 |
|---|---|---|---|
| 基本 | RV64I、M、A、F、D、C、Zicsr、Zicntr、Zihpm、Zifencei | 一般程式；JavaScript 數值是 double，所以 D 是 Node.js 的實質前提（推測） | 既有 CVA6 配置沒有 F/D `[isa ISA-13]`，相關測試與 formal 都要新做 |
| 位元操作 | B（Zba／Zbb／Zbs） | 位址計算、字串、雜湊；V8 用 Zba 縮短 pointer decompression `[workload F16]` | 成本低 |
| 條件與壓縮 | Zicond、Zcb、Zimop、Zcmop | 減少難預測分支、縮小程式碼 | Zimop／Zcmop 讓 CFI 程式在不支援的核心上仍可執行 |
| 向量 | V、Zvfhmin、Zvbb、Zvkt | glibc 2.44 已有 RVV 版 `memcpy`、`strlen` 等 13 個常式 `[isa ISA-24 備註]`，所以不做推論也會用到 | VLEN ≥ 128、精確 trap；見 §5 |
| 浮點補充 | Zfa、Zfhmin | 低 | 隨 FPU |
| cache 操作 | Zicbom、Zicbop、Zicboz、Zic64b | `cbo.zero` 清頁、prefetch | cache line 固定 64 byte |
| 等待與提示 | Zawrs、Zihintpause、Zihintntl | 多行程鎖等待時省電、減少匯流排流量 | Zawrs 需要 reservation 監看 |
| 記憶體模型相關 | Ziccif、Ziccrse、Ziccamoa、Zicclsm、Za64rs | — | Zicclsm 要求支援 misaligned 存取，LSU 要一開始就納入 |
| 固定延遲 | Zkt、Zvkt | 防時序側通道 | 約束乘法器與向量單元的時序設計（推論） |
| pointer masking | Supm、Ssnpm | 記憶體安全工具、runtime 標記指標 | 位址路徑多一級處理 |
| 虛擬記憶體 | Sv39、Svbare、Svade、Svpbmt、Svinval、Svnapot | 大量短命行程、fork/exec、大頁 | TLB 要支援 NAPOT |
| 特權 | Ss1p13、Sstc、Sscofpmf、Ssu64xl、Ssccptr、Sstvecd、Sstvala、Sscounterenw | Sstc 省掉每次計時器設定的 SBI 呼叫；Sscofpmf 讓 `perf` 能取樣 | — |
| 虛擬化 | Sha（H、Ssstateen、Shcounterenw、Shvstvala、Shtvala、Shvstvecd、Shvsatpa、Shgatpa） | microVM 級沙箱隔離的前提 | 見 §4 |

---

## 3. Server Platform v1.0 的 hart 規則（建議，O1）

依 `[isa ISA-14]`；規格於 2026-05-06 批准。

| Extension | 規則 | 為什麼對本產品有用 | 驗證難處 |
|---|---|---|---|
| Sv48 | RVA_020 必須 | 大記憶體機器；Sv48 會連帶要求 Sv48x4 與 vsatp Sv48，two-stage walk 最深的情況要一起建模 `[isa ISA-17 備註]` | page walk 組合數 |
| Ssaia（連帶 Smaia） | RVA_020 必須 | 每個 guest 有自己的中斷檔，VM 中斷不必每次經過 hypervisor | Sail 沒有 AIA `[isa ISA-18]`；用 Spike 與 QEMU 互比 |
| Ssccfg（連帶 Smcdeleg、Smcsrind、Sscsrind） | RVA_020 必須 | S-mode 直接管理效能計數器 | 計數值本來就難與參考模型比對 |
| Sdtrig、Sdext | RVA_020 必須；SEE_020 要求 4＋4 個位址 trigger 等 | 客戶除錯 | Sail 的 Sdext 仍在審查；需要 Debug Module |
| Zkr | RVA_020 必須 | 開機熵源 | 需要實體 entropy source |
| Ssstrict | RVA_020 必須 | 保留編碼一律 trap | 適合用 formal 證明（推測） |
| 至少 6 個 Zihpm 計數器 | RVA_060 必須 | 剖析 | — |
| Svadu | RVA_030 建議；規格預告日後會轉必要 `[isa 遺漏]` | 硬體更新 A/D bit，減少 page fault | 與 Svade 的切換 |
| Ssctr | RVA_040 建議；若實作，深度必須 32。規格預告日後會轉必要 `[isa 遺漏]` | 低負擔的分支紀錄 | Spike 與 Sail 都還沒有，只有 QEMU `[sw_platform 遺漏]` |

對外用語限制：Server Platform 還有 SoC、韌體、平台層規則，core IP 做不到，**只能寫「滿足 RVA_010–RVA_060 與 SEE_010／020 的 hart 要求」**。

---

## 4. 虛擬化（H）

- 必要項目，沒有「不做」的選項 `[isa ISA-16]`。
- 主要成本推測在 two-stage translation 的 TLB 與 page walker、VS CSR 組、trap 委派的組合驗證。沒有找到公開的面積或驗證成本數字。
- 它會動到 TLB／PTW 骨架，所以 P3 必須把 H 影響的介面列進凍結清單，即使 RTL 分期。
- 軟體現況：Linux 主線有 KVM AIA `[isa ISA-08]`。Firecracker 與 gVisor 都不支援 riscv64 `[workload F15 備註]`；Cloud Hypervisor 為實驗性，另需 AIA 與 Smstateen `[sw_platform F17 更正]`。所以 riscv64 上只剩 QEMU/KVM guest 可試；在 QEMU 模擬器裡能開機有公開紀錄（裁決頁第 3 節），我們修補過的 QEMU 加 AIA 也能開機並重播 4 題 agent 負載（P1-9，[P1 計數結果](../analysis/2026-12-27_agent-counts.md) 第 4 節）。

---

## 5. 向量（V）的實作策略

- 最小合規：VLEN ≥ 128、支援 64-bit 元素與 double、精確 trap `[isa ISA-24]`。
- 先例：SiFive P870 用兩條 128-bit 向量 pipeline，與 FP 分開；香山 Kunminghu 為 VLEN=128 `[isa ISA-25]`。找不到「向量與 FP 共用 datapath」的量產公開實例。
- 面積參考只有一筆：Saturn（VLEN 512、DLEN 256、16 nm）單獨 0.41 mm² `[isa ISA-25]`，規模不同，不能直接換算。
- **P3 比較兩案**：(a) VLEN=128、單條共用 pipeline 加 sequencer；(b) VLEN=128、獨立雙 pipeline。VLEN=256 只當掃描點。
- Server Platform 的 RVA_050 要求同一系統內 VLEN 一致 `[isa ISA-14 備註]`，定案後很難改。
- 驗證不足的後果：GhostWrite 是 C910／C920 向量指令的架構性 bug，非特權程式可寫任意實體記憶體 `[ip_product 遺漏]`（只有搜尋摘要）。向量 store 的權限檢查要有專門的植入錯誤測試。

---

## 6. VP 先建、RTL 待量測

**不能直接看「使用率」。** 這些 extension 多半不在發行版的編譯基準裡，程式不會用到，使用率接近 0 只反映編譯方式，不代表沒有價值。所以量的是**代理指標**（例如鎖操作次數、page fault 次數），P1 只報這些次數、不作結論；要不要做由 E4 用模型估計省下的 cycle 決定。加解密也只報告（D15），同樣由 E4 決定（D3'）。

| Extension | RVA23 地位 | 可能的價值 | 軟體現況 | 用什麼數據決定 |
|---|---|---|---|---|
| Zicfilp、Zicfiss（CFI） | 選配 | 沙箱內跑不受信任的程式碼時，擋控制流程劫持 | **還不能用**：Linux 7.0 起支援，但 LLVM 仍標 experimental、上游 glibc 到 2.45 開發版沒有條目 `[isa ISA-19 備註]` | 理由是「架構上難以後補」（shadow stack 動到頁表語意），不是近期賣點。CVA6 上的研究回報面積 +1.0%、效能最多降 15.6% `[microarch F18]`，但那是 in-order 核心 |
| Zvkng、Zvbc | 選配；Zvbc 規格預告會轉必要 | TLS、雜湊 | Linux 已辨識 | P1 的 H6b：列入清單的 AES-GCM 與 SHA-2 函式合計佔 user 指令 0.003–0.81%，是下限（重播走真實 TLS）；要不要列入由 E4 決定（D3'） |
| Zacas、Zabha | 開發中選項，預期轉必要 | 鎖與 lock-free 結構 | Linux 有 Kconfig；Spike、Sail 支援 `[isa ISA-21]` | P1（`server` 級）：每千條指令 AMO 0.13–0.47 次、LR 0.08–0.32 次 |
| Ziccamoc、Zama16b | 開發中選項 | 配合 Zacas | Spike、Sail 支援；Linux 主線沒有對應條目 | 隨 Zacas 決定 |
| Sspm | 選配 | 讓 supervisor 自己也用 pointer masking；必要項目 Ssnpm 只管較低特權級（推測） | 未查 | 沒有已知需求，傾向不做；P3 前確認 |
| Svadu | 選配 | 減少 fork/exec 後的 page fault | Linux 支援 | P1：每百萬條指令 page fault 4.6–11.5 次，其中只缺 A／D 位元的 0.04–0.43 次 |
| Svvptc | 選配 | 減少新增頁表項後的 fence | Linux 支援 | P1：每千條指令 `sfence.vma` 與 `sinval.vma` 0.008–0.034 次 |
| Svrsw60t59b | RVA23.1 開發中選項 | 保留兩個 PTE bit 給 kernel | Linux 已使用，預設開 `[isa 遺漏]` | 成本極低（推測），傾向直接做 |
| Ssqosid | RVA23.1 選配 | 標記租戶，限制 cache 與頻寬佔用 | CSR 已在主線；CBQRI 的 resctrl driver 尚未合併 `[isa ISA-22]` | core 端只有一個 CSR，真正成本在 cache 與記憶體控制器 |
| Ssctr | RVA23.1 選配 | 分支紀錄 | Linux 沒有條目 `[isa ISA-08 備註]` | 與 Ssaia、Ssccfg 共用 Sscsrind，CSR 規劃先預留 |
| Ssdbltrp | RVA23.1 開發中選項 | 偵測 double trap | Linux 沒有條目 | 改動 trap 進入路徑，CSR 規劃先預留 |

---

## 7. 延後與不做

| 項目 | 決定 | 理由 |
|---|---|---|
| Sv57 | 延後 | Sv48 已有 256 TiB 虛擬位址；多一級會加深 two-stage walk（推測對本負載無益） `[isa ISA-17]` |
| CoVE、Smmtt（機密運算） | 延後 | 查不到已批准的證據，Linux patch 未合併 `[isa ISA-23]` |
| IOMMU、RERI、CBQRI | 不屬於 hart | SoC 層 IP。伺服器 SoC 需要，本專案不建（IOMMU 見 D62） |
| Zfh、Zvfh、BF16 系列 | 延後 | 機器學習數值格式，本機不做推論 |
| Zvksg（SM3／SM4） | 延後 | 看目標市場 |
| Zkn、Zks（scalar crypto） | 不做 | RVA23 已不列為選項，方向是向量 crypto `[isa ISA-02]` |
| Zbc | 低優先 | 規格稱大概不會轉必要 `[isa ISA-02 備註]` |
| Q、Zfinx、P、Ztso、Zcmp、Zcmt | 不做 | 不在 RVA23 清單，發行版不會用到 |
| RVB23 | 不採用 | 定位是自建 embedded Linux `[isa ISA-06]` |

---

## 8. 參考模型涵蓋缺口

依 `[isa ISA-11、ISA-18]` 與 `[sw_platform 遺漏]`。「有」表示原始碼或文件中存在，不代表本專案已驗證其正確性。

| 功能 | 上游 Spike | Sail | QEMU 11.2 |
|---|---|---|---|
| RVA23 必要項目 | 除 Sv39、Ss1p13 外名稱都認得；沒有 profile 字串，要自己列 | 官方稱全部支援 | 有 `rva23s64` CPU；11.2.0 實測有 37 項行為與手冊不符，已修補（D10，`env/qemu/`）；Spike 有 1 項，也已修補（D11，`env/spike/`） |
| Ssaia／Smaia、IMSIC、APLIC | 有 | **沒有** | 有 |
| Sdext | 有 | 審查中 | 有 |
| Ssctr／Smctr | **沒有** | 審查中 | 有 |
| Smepmp | 有 | 審查中 | 有 |
| Ssqosid | 有 | 有 | **沒有** |
| IOMMU | **沒有** | 未查 | 有 |
| 多 hart | 有 | **未確認** | 有 |

QEMU、Spike、GCC 做不到的項目與理由，逐項列在 [`spec/isa.toml`](../../spec/isa.toml) 的例外清單，由 `make spec-check` 核對。Sdext、Smepmp、Ssqosid 三列的 Spike 欄與 Ssqosid 的 QEMU 欄，是 2026-12-25 用釘版工具查的。實際執行後找到的行為差異列在 [`vp/isa_probe/exceptions.toml`](../../vp/isa_probe/exceptions.toml)，由 `make isa-probe` 核對。

影響：Ssqosid 在 VP 上只能用 Spike 試。ACT4 用 Sail 算期望值，所以 AIA 的相容性測試目前沒有期望值來源，要用 Spike 與 QEMU 互相比對。

---

## 9. 待補查

- M-mode 組合：Smepmp、Smstateen、Smrnmi、Smdbltrp、Smcntrpmf、PMP 項數（O2）。
- RVA23.1 是否已由 Board 批准。
- Android 對 riscv64 的現行 ABI 要求。
- 各 extension 的面積成本：只能靠 P2 試驗 B 與 P3 的合成取得。
