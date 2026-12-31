# vp/

**Phase：P0（isa-probe）、P1（開機檢查 `boot/`、指令數比對 `instret/`、指令歸屬 `count/`）。**

放什麼：功能平台的啟動設定、開機檢查、裸機 extension 探測、數指令的 QEMU plugin。

全部新寫，沒有從 `open-riscv-cva6` 複製檔案。CPU 設定一律由 `spec/isa.py` 產生。

## isa_probe/

一支裸機程式，在 QEMU 與 Spike 上實際執行 `spec/isa.toml` 列的 extension，結果與三級設定比對。

| 檔案 | 內容 |
|---|---|
| `scalar.c`、`vector.c`、`supervisor.c`、`hyper.c` | 探測。`PROBE(Zba)` 對應一個 extension，`PROBE_PART(Sdtrig, icount)` 對應其中一部分，輸出為 `Sdtrig:icount` |
| `probe.h`、`isa_probe/main.c`、`start.S`、`link.ld` | 框架。寫新探測前先看 `probe.h` 開頭的規則 |
| `isa_probe/exceptions.toml` | 模擬器與規格不同之處，每項有理由與原始碼出處 |
| `isa_probe/check.py` | `make isa-probe` |
| `remove.py`、`neg_remove.py`、`neg_probe.py` | `make neg-isa-probe`，約一分半 |

比對規則：

- 某一級有的 extension，探測要成功；沒有的要失敗。差異必須列在 `isa_probe/exceptions.toml`，列了但不再成立也會 FAIL。
- RVA23S64 必要項目以 UDB 的清單為準，不看 `spec/isa.toml`；`rva23-required` 這一項不接受任何例外。
- `remove.py` 每次從硬體設定拿掉一個 extension：它的探測必須失敗，其他探測必須照常成功。模擬器關不掉的行為標 `always-on`，這種探測在該模擬器上**沒有證明過會失敗**。兩邊都證明不了的列在 `remove.py` 的 `NEVER`。
- 只有 M-mode 碰得到的行為命名為 `Sm:…`，不算 RVA23S64 必要項目。
- 探測總數寫在 `isa_probe/check.py` 的 `PROBES`，增刪探測要一起改，避免有探測不見了卻沒人發現。

探測失敗時會印出步驟，十六進位。`hyper.c` 與 `scalar.c` 的步驟是原始碼行號；`0x8…` 開頭的是意外 trap 的指令位址。

必要項目上已知的錯誤都修補了：QEMU 在 `env/qemu/`（D10），Spike 在 `env/spike/`（D11）。其餘沒有修，用 QEMU 時要記得（出處見 `isa_probe/exceptions.toml`）：

- **用 `-icount` 數指令時，不要在量測區間寫 `minstret` 或 `mhpmevent`**，取兩次讀值的差。換事件前先用 `mcountinhibit` 停住計數器。
- **`-icount` 下，`amocas` 的 rd 不能用 x0**，否則後面幾道指令讀到的 x0 不是 0（`Zacas:x0`）。
- **`-icount` 要關掉 trigger**，否則 QEMU 會卡住或當掉。
- **不要用 QEMU 測 KVM guest 的 landing pad**：guest 的 `SPELP` 會在 trap 到 hypervisor 時遺失（`Zicfilp:guest`）。

審查 QEMU 修補時另外看到、沒有修也沒有探測的差異，都不屬於 RVA23S64 必要的 extension：

- load trigger：成功的 `SC` 會誤觸；兩個 hart 以上時，`AMO` 打到不能寫的頁會先報 page fault，沒有先報 breakpoint（Sdtrig）。單一 hart 的檢查看不到後者。
- load trigger 命中 `HLV` 時 GVA 是 0，`HLVX` 不觸發 load trigger；`cbo.clean`／`flush`／`inval` 在可讀的頁上不觸發 store trigger（Sdtrig）。
- shadow stack 頁先被一般 load 讀過、進了 TLB 之後，`cbo.clean`／`flush`／`inval` 會成功，手冊要求一律 store access fault（Zicfiss）。
- 沒有 `mseccfg.MML` 時，PMP 可以寫入保留的「可寫不可讀」設定，store 會照它放行；Spike 會擋掉這種設定。
- 有 Smaia 時，同步 exception 的編號若等於正在注入的中斷編號，會不管 `medeleg`／`hedeleg` 就交給 S-mode 或 guest。
- cache block 裡面夾著更小的 PMP 區時，`cbo.zero` 會寫到被擋的位元組。手冊把這種 PMP 設定列為 UNSPECIFIED（`norm:pmp_same`、`norm:cbo_rsv`）。
- `mhpmevent` 的保留位元 57:56 可以寫入（只有 M-mode 碰得到）。
- savevm 或 migration 不保存 `fflags`；V=1 時 gdb 看到的 `vsstatus` 是舊值。
- `hstatus.HUKTE` 不能寫（Svukte，實驗性，上游 backport 帶來的退步）。

## boot/

`make boot-check`：在 QEMU `virt` 上以 8 個 hart 開 RISC-V Linux，每個 hart 一個執行緒（MTTCG）。映像是 Ubuntu 26.04 的 cloud image（`env/install.sh image`），韌體是 QEMU 附的 OpenSBI v1.8.1。`server`、`candidate` 級用 AIA（APLIC＋IMSIC），`rva23` 級用 PLIC。

| 項目 | 內容 |
|---|---|
| `isa-<級>` | Ubuntu 的核心加上 `init.c` 這一個行程。每個 hart 在 `/proc/cpuinfo` 回報的 extension 要和 `spec/isa.toml` 的那一級相同，不能少也不能多。韌體認得一些核心沒有的名稱（例如 `Sdtrig`、`Ssccfg`、`Svadu`），所以也比對韌體印出來的清單，但只有開機的那一個 hart |
| `ubuntu-<級>` | 完整的 Ubuntu 開到 root shell，systemd 為 `running`、沒有失敗的服務，在 shell 裡執行的指令答案正確。ISA 也照上一列比對 |

- 核心紀錄裡 warning 以上的每一行都要在 `boot.py` 的 `EXPECTED` 裡，否則 FAIL；目前有六種預期的訊息；訊息前面黏著終端機控制碼時也會比對。journal 的錯誤只印進 evidence，不判定；服務失敗由 `systemctl --failed` 抓。
- **核心與韌體都不會回報的 extension 無法比對**（例如 `Zic64b`、`Sha` 的各部分、`Sspm`）：該有的沒有、不該有的多出來，這裡都看不到。evidence 逐項列出這兩種。它們的行為由 isa-probe 檢查，但 `Sdext` 沒有探測，`Ziccif`、`Zkt` 等的探測證明不了會失敗（`isa_probe/remove.py` 的 `NEVER`）。
- `Svadu`：`candidate` 級同時有 `Svade`，核心只好當成 `Svade`，**不會用到硬體更新 A／D 位元**。要量 `Svadu` 的效果時，得另外處理。
- `make neg-boot` 逐一拿掉 extension，比對必須指出少了哪一個。有兩類證明不了：少了 M、A、S、U、Zca、Zcd、Zifencei 等 12 項時根本開不了機，多半連韌體都沒有輸出；少了 C、`Ziccrse`、`Smaia`、`Smcsrind` 時 QEMU 照樣回報。這兩類與沒有拿掉的項目，每次執行都會印出來。
- 為了縮短時間，沒有跑 cloud-init 與 snapd，也沒有載入 AppArmor 的規則。完整開機一次約需 250–370 CPU 秒；機器忙碌時會到好幾分鐘，時限設 10 分鐘。
- 多 hart 的 TLB 資料競爭已用上游的修正處理（`env/qemu/0036-*.patch`）。它很少發生，**沒有任何檢查能證明修正有效**，只能相信上游的分析。

## instret/

`make instret`：一支裸機程式，分成 54 段，每段前後各讀一次 `minstret`，比對 QEMU（`-icount shift=0`）與 Spike 的退休指令數是否完全相等（P1 exit criterion 2）。三級設定都跑。全部新寫，沒有複製檔案；連結腳本、編譯選項與模擬器指令沿用 `isa_probe/`。

| 檔案 | 內容 |
|---|---|
| `segs.S` | 各段程式：整數、load/store（含不對齊與跨頁）、壓縮指令、乘除、浮點、向量、AMO 與 LR/SC、CSR、MMIO、函式呼叫、S-mode／U-mode／VS-mode 加分頁、各種 trap、shadow stack 與 landing pad、軟體與計時器中斷、WFI、`mcycle`，以及一段約 3,300 萬道指令的長迴圈 |
| `instret/main.c`、`instret.h` | 框架、一段由 GCC 編譯的程式、各段的大小 |
| `instret/check.py` | `make instret`，約 5 秒；機器忙時較久 |
| `instret/exceptions.toml` | 已知差異，每項有公式、理由與原始碼出處 |
| `harts.S`、`harts.c` | 8 個 hart 的程式與數指令的 QEMU plugin，用來檢查多 hart 的計數 |
| `neg_instret.py` | `make neg-instret`，約 4 分鐘 |

比對規則：

- `qemu-*`、`spike-*`：每段的指令數要等於已知答案。答案由 `instret/check.py` 的 `known()` 依原始碼算出，不經過模擬器；只有 GCC 編譯的那一段沒有。
- `same-*`：兩邊每段都相同。
- `total-*`：整趟總數減去各段之後，完整版與縮短版、QEMU 與 Spike 四次都要相同。
- `trace-*`：另跑一個縮短版（約 31 萬道），改用兩邊的指令紀錄來數，不靠 `minstret`。退休的指令與順序都要相同，數目要等於 `minstret`，每段 trap 的原因（`mcause`）也要正確。總數之後的四段（寫 `minstret`、停住計數器、兩段 `mcycle`）在這裡只比對順序與 trap 原因，不比對數目。
- `exceptions`：差異必須列在 `instret/exceptions.toml`，而且與公式完全相等；不再成立也會 FAIL。
- `harts`、`plugin`：只在 QEMU 的 `server` 級跑另一支程式。8 個 hart 同時跑長度不同的迴圈，每個 hart 的 `minstret`、`mhpmcounter3`（設了特權級過濾，和 Linux 的 `perf` 走 QEMU 裡同一段程式；但程式只在 M-mode 執行，過濾本身對不對沒有檢查）、plugin 的兩種計數，都要等於那個 hart 的已知答案。同一段的 `mcycle` 必須多於自己的指令數，證明其他 hart 真的穿插執行；否則一個接一個跑，算錯的計數器也會通過。沒有 `env/qemu/0037-*`、`0038-*` 的 QEMU 上兩項都 FAIL（2026-12-25 實際用舊版試過）。
- 增刪一段要同時改 `known()` 與 `SEGMENTS`，否則會 FAIL。

用 QEMU 數指令時要記得：

- **一種事件同時只有一個計數器有效**：在 Linux 用 `perf` 同時開兩個以上的「指令數」（例如 user 與 kernel 各一個），只有第一個會動，其餘讀到 0，而且沒有錯誤訊息。分兩次量，或改用 plugin。
- **`mhpmcounter` 的指令事件會多算引發 trap 的 `ecall`**，每次 1，Linux 的 `perf` 也一樣；`minstret` 不會。單一 hart 與沒有 `0037` 時也如此（另外試的，不在檢查裡）。沒有修。
- **睡著的 hart 若有快要溢位的指令計數器，QEMU 會很慢**：剩 8 道指令時，同一支程式從 0.1 秒變成 14–18 秒，結果仍正確。`0037` 之後才有，例如對整個系統用 `perf record` 取樣指令時可能遇到（後半是推測）。沒有修。
- **savevm 不保存每個 hart 的指令數**（`env/qemu/0037-*` 開頭），載入快照後計數器會跳。
- **引發 trap 的指令不算退休**（手冊 `machine.adoc` norm:ecall_ebreak_no_minstret_inc）。測過的 trap 中，兩邊的 `minstret` 都正確。shadow stack 與 landing pad 檢查失敗時原本會多算，`0041` 修好了（D36）。
- **從外面數「執行過的指令」會多算**：QEMU 的 `-d exec` 紀錄包含已開始執行、但引發 trap 的指令，要扣掉這種 trap 的次數。TCG plugin 也一樣，這點只用 QEMU 附的 `insn` plugin 試過一次，不在檢查裡。
- **不要用 `mcycle` 代替 `minstret`**：QEMU 的 `mcycle` 會多算引發 trap 的 `ecall` 與非法指令，每次 1；`ebreak` 與 fault 的 load 不會。
- **寫了指令事件的 `mhpmcounter` 之後，計數中的下一次讀取會多 1**：讀取的那道指令自己也算在內。`0040` 只修了 `minstret`，`mhpmcounter` 沒有修（審查時試過，不在檢查裡）。
- **`csrrs`、`csrrc` 用內容是 0 的暫存器（不是 x0）碰 `minstret` 時會多算 1**：手冊把它當成寫入，QEMU 沒有寫（審查時試過，不在檢查裡）。沒有修。
- **有 LR/SC 重試迴圈的程式不能和 Spike 逐道比對**：Spike 每 5000 道指令會取消一次 reservation，SC 失敗就多跑一圈。這是手冊允許的行為，不是計數錯誤。
- **等待裝置中斷（CLINT 的 `msip`、計時器）的程式也不能逐道比對**：Spike 每 5000 道指令才更新一次裝置中斷。寫 `msip` 後空轉等中斷，200 次在 QEMU 是 2,400 道，在 Spike 是 998,196 道（另外試的，不在檢查裡）。手冊只保證最後會看到（`machine.adoc` norm:msip_update_max_time）。直接寫 `mip` 的軟體中斷沒有這個問題。
- 不對齊的 `lr`：QEMU 報 load address misaligned（4），Spike 報 load access fault（5）。手冊兩種都允許，指令數相同。
- Spike 的 commit log 遇到做到一半才 fault 的向量 load/store，會多印一行；`minstret` 不受影響。

還沒有證明的：

- MTTCG、G-stage 分頁與 guest page fault、Sv48、AIA 中斷、多 hart 時的 trap 與特權級切換、`mhpmcounter` 依特權級分開計數與 overflow、`shift=0` 以外的設定。
- `trace-*` 讓 QEMU 每個 block 只放一道指令，所以**看不到 block 中途出錯時的計數錯誤**（shadow stack 檢查失敗就是，`0041` 才修好）；這類錯誤只能靠完整版的已知答案發現，沒有寫成一段的情況就沒有檢查。
- 長迴圈只有 `minstret` 與已知答案，沒有用指令紀錄再數一次。
- `irq_timer` 只比對指令的集合，不比順序，因為計時器中斷落在哪一道指令由模擬器決定；`lrsc_retry` 不比對兩邊的指令順序。
- trap 只比對 `mcause`，分不出同樣是非法指令的不同成因（例如 `vill` 與不存在的 CSR）。

QEMU 沒有時序，這個目錄的任何數字都不能用來回答延遲或 stall。

## count/

`make count`：QEMU plugin `count.c` 把 Linux guest 退休的指令歸屬到階段、hart、cgroup、行程、特權級與中斷種類（定義見 `docs/workloads.md` 第 4 節）。檢查用 Ubuntu 的核心加上 `guest.c` 這一個程式，8 個 hart、`server` 級、`-icount shift=0`，約 10 秒。`count.c` 不能改：P1 的正式重播紀錄記了它的 sha256。在 qbox 平台上的版本見 `platform/README.md`。

| 檔案 | 內容 |
|---|---|
| `count.c` | plugin。先輸出每個 cgroup 的上一層、每個行程依編號的 syscall 次數與依原因的例外次數，再逐行輸出一種組合的指令數（分成 26 類）、事件數與向量 load/store 的 byte 數；做法寫在檔案開頭 |
| `btf.py` | 從核心映像自帶的型別資料（BTF）讀出結構欄位的位移，當作參數交給 plugin；換核心不必改程式 |
| `classes.h` | 一道指令屬於哪一類 |
| `functions.py` | 產生函式清單，讓 plugin 另外數某些函式裡的指令（H6b）；H6b 要數哪些函式寫在裡面的 `CRYPTO` |
| `share.py` | 讀 plugin 的輸出，算出容器與全系統的 kernel 佔比，並列出容器只報告的數字：syscall、例外、各類指令、間接分支、向量、清單上的函式、KVM guest 的五項；輸出不完整或有錯時拒絕計算 |
| `guest.S`、`guest.c` | 指令數已知的 guest 程式 |
| `count/check.py` | `make count` |
| `neg_count.py` | `make neg-count`，約 5 分鐘，同時跑 6 個 QEMU |

| 項目 | 檢查什麼 |
|---|---|
| `offsets` | 八個欄位的位移都在 BTF 裡，而且只有一個答案 |
| `tree` | cgroup 的上下層關係正確 |
| `user` | 20 個行程分在三個 cgroup 搶 8 個 hart，中途改名並換 cgroup；另有一個行程的三個執行緒。每一段的 user 指令數與 syscall 次數要等於依原始碼算出的答案 |
| `place` | 上面這些行程在 kernel 裡的指令，也都要在當時的 cgroup、行程與階段；只檢查位置，數量沒有已知答案 |
| `counter` | 一個行程獨占一個 hart 時，user、kernel、中斷加起來要等於那個 hart 的 `instret` |
| `kernel` | 一次 `getppid` 的 kernel 指令數，沒有計時器中斷時由 `instret` 得到，有的時候由 plugin 扣掉之後得到，兩者要相等；中斷發生在 user mode（階段 7、13）與 kernel 裡（9、11）的都至少要有一個能比。沒有拿來比的階段與原因寫在 evidence。算成計時器中斷的指令，每次不得超過 5 萬道 |
| `wait` | 有執行緒在別的 hart 上時，一次 `mprotect`（核心用 `wrs.nto` 等）的 kernel 指令，和 user 程式用 `pause` 等別的 hart 回答的 user 指令，都不得超過 2 萬道。沒有 `env/qemu/0039-*` 時 `mprotect` 約 13 萬道 |
| `switch` | 兩個 cgroup 的兩個行程在同一個 hart 輪流讀寫 pipe，各自的指令數不能少於自己那一份單獨做時的指令數。只有下限 |
| `others` | 行程睡著時 idle task 有自己的指令；kernel thread 與韌體也有。idle 與 kernel thread 不得出現在 guest 的 cgroup 裡；其他中斷在行程的 cgroup 裡要有指令 |
| `timer` | 每個 hart 的計時器中斷次數要和 `/proc/interrupts` 相同，最多多 1；其他中斷有次數也有指令，次數不超過核心所說的。任何行程算成計時器中斷的指令，每次不得超過 5 萬道 |
| `syscalls` | 20 個行程在每個 cgroup 裡、每一種編號的 syscall 次數，要等於依原始碼數出的答案 |
| `mix` | 一個行程反覆執行每一類數量已知的指令，包括跨頁的長距離跳躍、返回、各種定址的向量 load/store，以及寫到一半才 page fault 的向量 store；各類的指令數與 byte 數要等於答案。另一個行程死在不存在的指令上，那道指令不能算進去 |
| `inside` | `functions.py` 找出 guest 的兩個函式，其中一個跨兩頁，都沒有標大小；函式裡的 user 指令數要等於答案，包括會 page fault 的，以及行程的第一道向量指令。找不到函式、符號檔屬於別的版本，都要拒絕；`CRYPTO` 也用一個假的函式庫試，少了四種函式的任何一種就要拒絕 |
| `faults` | 寫 500 個新頁就有 500 次 store page fault；清掉 accessed 標記後再讀，就有 500 次只差標記的 load page fault。取指的 page fault 都要算在 user mode |
| `machine` | 一個行程用 Ubuntu 的 `kvm.ko` 跑一個自己寫的 KVM guest（2,000 輪），同一個 hart 上另有一個行程插進來。guest 的 user mode 與核心各執行幾道、五種例外各幾次，都要等於依原始碼數出的答案；KVM 與 VMM 的指令要在那個行程與 cgroup 名下；整個 hart 的指令數要等於 `instret`。離開 guest 的次數只檢查範圍（例外次數，加上最多這段時間的中斷次數）。guest 自己的計時器中斷、`sret`、以及和 `__switch_to()` 裡一樣的指令，都不能當成主機的 |
| `total` | 所有組合的總和等於 plugin 自己數到的總數減去引發 trap 的指令；U-mode 的指令不能算在中斷裡；`share.py` 會判定作廢的其他情況也都沒有。這是內部一致性，不是外部證據 |
| `classes` | 所有 16 位元的編碼加上隨機的 32 位元編碼，去掉重複與無效的之後約 38 萬種，`classes.h` 的分類要和 `objdump` 給的名稱相符。`spec/isa.toml` 沒有的 extension 不比，名稱列在 evidence |
| `share` | 一份手寫的假輸出，每一行該算在哪裡都標好，指令數是互不相同的 2 的次方；`share.py` 的每個總和都要相符。改壞其中一處的 9 種輸出都要被拒絕 |

輸出的欄位對應到 `docs/workloads.md` 第 4 節的名詞（`priv`：0 是 U、1 是 S、3 是 M、4 是 VU、5 是 VS；`kind`：0 一般、2 中斷、3 計時器中斷）：

| 名詞 | 哪幾行 |
|---|---|
| user | 範圍內 cgroup 的 `priv` 0 |
| kernel | 範圍內 cgroup 的 `priv` 1、`kind` 0 與 2 |
| 計時器中斷 | `kind` 3 |
| idle | `pid` 0、`priv` 1、`kind` 0；名稱是 `(start)` 或 `swapper` 的開機過程也在裡面 |
| M-mode | `priv` 3 |
| KVM guest | `priv` 4 與 5，屬於跑那個 vCPU 的行程與 cgroup；事件數是離開 guest 的次數 |

`share.py` 用 guest 標的階段決定時間範圍（D21）：階段 1 從建立容器之前開始，階段 2 從 harness 結束開始，階段 3 從之後的 `sync` 完成開始。這三個標記由 `workloads/agent.sh` 與 `workloads/kvm.sh` 執行；標記是 user mode 的一道 `slti zero, zero, N`。agent 的步驟和錄製的是否相同，`share.py` 不知道。

用這支 plugin 時要記得：

- **一次 trap 可能處理好幾個中斷**：有 AIA 時，核心在同一次 trap 裡反覆讀 `stopi`，逐一處理。只看 `scause` 會漏算計時器中斷，所以 plugin 也追蹤 `stopi`。用 PLIC 的 `rva23` 級沒有測。
- **syscall 的 kernel 指令數不固定**：核心預設會隨機移動 kernel stack，1000 次裡約有 20 次要重新取亂數，那次約 5,000 道，平常約 465 道。檢查時用 `randomize_kstack_offset=off` 關掉；正式量測保留預設。
- **`instret` 在 Linux 裡平常是停住的**，要先用 `perf_event_open` 開一個指令計數器，並把 `/proc/sys/kernel/perf_user_access` 設為 2，user 程式才讀得到會動的值。
- **trap 進入到第一次讀 `stopi` 之前的指令**，依 `scause` 歸類；讀到「沒有下一個」之後到 `sret` 的指令，算在最後一個中斷。
- **不用 `wrs`、`pause` 的等待迴圈仍會空轉**，`0039` 幫不上忙。審查時試過：用 `sched_yield()` 等別的 hart，每等一次約 10 萬道，全部算在 kernel；只反覆讀記憶體則是約 11 萬道 user 指令。
- **等鎖幾乎不花指令**：`0039` 讓等待的 hart 每看一次就讓出一輪，再看時鎖多半已放開。審查時試過 4 個行程同時寫一個檔案，每次 64 KiB 的 kernel 指令約 2.3 萬道，和一個行程單獨寫時一樣；沒有 `0039` 時約 7.8 萬道。真實硬體在兩者之間，QEMU 給不出來。

在完整的 Ubuntu 26.04 裡另外試過（一次性，程式與數字在 [`docs/analysis/data/2026-12-25_container-attribution-trial.json`](../docs/analysis/data/2026-12-25_container-attribution-trial.json)）：兩個用 `unshare` 建立的容器同時跑，12 個行程的已知答案全對；另一個跑 Python 多執行緒、`tar`、`gzip`、`find`。同一個 guest 裡用 `perf` 對 cgroup 計數，user 差 0.02% 以內，kernel 差 0.3–0.7%。

關於各類計數：

- **間接分支**：`jalr` 前一道是寫到同一個基底暫存器的 `auipc` 時，算長距離的直接跳躍（`far`）；從 `ra`、`t0` 跳走而不寫回這兩個暫存器的算返回（`ret`）。用 `jr t0` 做一般跳躍的程式會被算成返回；Node.js 產生的程式碼有沒有這樣做，還沒查。
- **函式裡的指令（H6b）**：分頁的內容在記憶體裡和在檔案裡一樣，所以 plugin 用整頁內容的雜湊找函式，不需要載入位址，也不用關掉位址隨機化。結果分三組：AES、GCM 的其餘部分（計數模式與 GHASH）、SHA-2。
  - **沒有列進清單的檔案會算成 0，而且不會報錯。** 清單要從映像與每個容器映像裡實際的檔案產生，凡是帶有這些函式的檔案都要列。已知的例子：差一個安全更新的 OpenSSL；自帶 OpenSSL 的 Node.js（非官方建置的 riscv64 版）。`functions.py` 只核對符號檔與檔案是同一個版本，以及每個檔案都有 `NEEDED` 的四種函式。`share.py` 列出的「清單有幾頁、看到幾頁」是整個 guest 的合計，看不出漏了哪個檔案，只供人工參考。
  - **Ubuntu 26.04 的 `sha256sum` 沒有算到**：它是 Rust 寫的，用自己的 SHA-2，不用 OpenSSL。雜湊 8 MiB 約 4.26 億道 user 指令，SHA-2 是 0。Python 的 `_sha2` 也沒有列。
  - **AES 那組不只有 GCM**：OpenSSL 的亂數產生器也用 AES，每個用到它的行程約 17 萬到 32 萬道，之後每次取亂數再加約 6,500 道。GCM 那組不受影響，所以兩組要一起看。
- **在 Ubuntu 26.04 裡試過真的函式庫**（一次性，數字在 [`docs/analysis/data/2026-12-26_crypto-functions-trial.json`](../docs/analysis/data/2026-12-26_crypto-functions-trial.json)）：OpenSSL 多雜湊 8 MiB，多出的 user 指令有 99.9% 在 SHA-2 的函式裡，每 64 bytes 3,116 道，和從反組譯手算的相同；TLS 1.3 傳 4 MiB，多出的有 98.6% 在 AES 與 GCM 兩組裡；SHA-1 是 0。Nettle 與 Node.js 自帶的 OpenSSL 也都算得到。
- **向量的 byte 數**包含被 mask 遮掉的元素；fault-only-first 的 load 提早停止時仍算要求的長度。審查時在 Ubuntu 裡量過後者：6,180 萬次裡只有 169 次提早停止，共差 1,062 bytes。
- **shadow stack 的 `sspush`、`sspopchk` 算在 `alu`**。真的打開 shadow stack 而且這道指令 page fault 時，會扣錯類別，或讓 `share.py` 判定作廢。目前的使用者程式用不到。
- **`candidate` 級打開了 Svadu 與 Svvptc**，核心可能因此少掉它們要省的 page fault 與 `sfence.vma`。要看這兩個 extension 能省多少，得和 `server` 級的同一個數字並列；兩級都用同一支 plugin，不必多跑。

還沒有證明的：

- idle、kernel thread、softirq 與裝置中斷的指令數沒有已知答案，只檢查它們有出現、沒有算進別人的 cgroup。
- Node.js。crun 1.21 的容器在 Ubuntu 裡試過，24 個行程的已知答案全對（[`docs/analysis/data/2026-12-26_crun-attribution-trial.json`](../docs/analysis/data/2026-12-26_crun-attribution-trial.json)），但沒有網路流量與 overlayfs。
- 行程的名稱與 cgroup 只在進出 kernel 時更新：在 kernel 裡改變之後，到回到 user mode 之前的指令算在舊的名下。

關於 KVM guest（這裡的「主機」是 QEMU 裡的那個 Linux）：

- `share.py` 的五項是 VU-mode、VS-mode、跑 vCPU 的行程在 S-mode（KVM 與主機核心）、同一個行程在 U-mode（VMM）、M-mode。主機的計時器中斷另列。主機的 kernel thread 替它做的工作不在裡面。有 KVM guest 時，VU 與 VS 不算進容器或全系統的 user 與 kernel，所以這時印出的 kernel 佔比只是 KVM 加主機核心對 VMM，不能用。
- 主機的計時器中斷打斷 guest 時，從離開 guest 到 KVM 重新開中斷之間的指令算在 S-mode，不算計時器中斷，每次約 2,100 道。
- **VS-mode 不再細分**：guest 核心自己的 idle、計時器中斷、行程切換都算在 VS-mode，沒有扣除，所以不能拿來和容器的 kernel 佔比直接相比。
- guest 裡的 user 程式執行 `slti zero, zero, N` 也會開始新的階段。
- **在 Ubuntu 26.04 裡試過真的 Linux guest**（一次性，數字在 [`docs/analysis/data/2026-12-26_kvm-guest-trial.json`](../docs/analysis/data/2026-12-26_kvm-guest-trial.json)）：Ubuntu 的 QEMU 10.2.1 用 KVM 開同一個核心，2 個 vCPU。兩種工作量的 VU-mode 差 60,038,401 道，和答案相同；同一份工作量跑兩次，VU-mode 一道不差，但 S-mode 差了 34%（2.04 億對 1.52 億），離開 guest 的次數是 12,618 對 2,456，差別幾乎都在虛擬指令例外（`wfi`、`wrs.nto` 等，沒有再分）。只跑一次的 S-mode 數字不可靠。
- **內層的 Zawrs 關不掉**：KVM 讓 guest 的 `wrs.nto` 一律 trap（`hstatus.VTW`），`0039` 對它沒有作用。原本想讓內層 guest 不要 Zawrs，但 QEMU 10.2.1 的 `-cpu host,zawrs=false` 只印出 `KVM cannot disable extension zawrs`。P1-9 把裝置描述（device tree）裡的名字換掉，內層核心就看不到它（D33，`docs/workloads.md` 第 10 節）。
