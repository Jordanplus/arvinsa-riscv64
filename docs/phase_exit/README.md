# Phase 驗收紀錄

每個 Phase 結束時新增 `pN.md`，照下面的範本寫。沒有紀錄就不能把 Phase 標 PASS。舊紀錄不改寫；事後有變化時加註「（後續：日期、commit、說明）」。

## 範本

```markdown
# PN 驗收紀錄：<名稱>

日期：YYYY-MM-DD　結論：PASS／FAIL／INCOMPLETE　commit：<hash>　工作樹：乾淨／有修改

## 1. 出關條件對照
| # | 條件（抄 project-plan.md §6 原文） | 結果 | 證據（status 檔路徑與 sha256） |

## 2. 乾淨 clone 重跑
| 指令 | 平台 | 結果 | 時間 |

## 3. Negative test
| 案例 | 改壞什麼 | 必須 FAIL 的項目 | 實際結果 |

## 4. 沒做或沒跑的項目
| 項目 | 狀態（NOT_RUN／WAIVED） | 原因 | 誰決定的 |

## 5. 與計畫不同之處

## 6. 發現的問題與新風險

## 7. 限制（證據強度、取樣丟棄了什麼）
```
