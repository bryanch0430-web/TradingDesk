# 研究日誌
**2026-12-27(UTC)**
- main 是 `bb880bb`。GitHub 只有 main。研究分支 `research/autonomous-edge`,只加 `research/`,沒有改 desk 或 S3 檔案。
- 資料:Yahoo 日線 89 檔。0 個 OHLC 錯誤、0 個缺日。EWM 2015-12-21 是大額派息;EWT 2026-11 的急跌急升與同期 EWY 一致,保留。
- 引擎測試一度失敗:(1) 成本由現金支付,曝險 100.1%;(2) 除息日股息在開盤或收盤入帳的差別,少於 0.03%。兩者都查明原因後才改測試,引擎沒有改。
- 第 1 輪全敗 -> 第 2 輪 F01、F02 過前兩關 -> holdout 開一次,都失敗 -> 第 3 輪全敗。
- 每輪的登記都在執行之前 commit,可用 `git log -- research/RESEARCH_PLAN.md` 核對。
- 確認前一節發現的錯誤:`event_desk/implied_move.py:83` 與 `:102` 把一個交易日當 1/365 年,單日波幅低估約 17%(sqrt(252/365) = 0.83)。未修改。
