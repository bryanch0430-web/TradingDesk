# 下一步(依次序)

> **PEAD 研究（2026-12-30）：已完成，判定 `FAIL`。** 探索期（2005–2014）未通過鎖定門檻（SPY alpha `t = 0.81`、等權股票池 alpha `t = 1.73`，均 `< 2.0`），因此已依規則停止，**未執行驗證期、未打開 2021+ 個股保留期**。請勿在這批資料上微調 PEAD 參數或把鄰居規則升格為主規則。詳見 `research/reports/pead/10_final_verdict.md`。以下是 2026-12-27 舊研究的紀錄。

1. **在用戶電腦上:** 唯讀查明 `live files untouched: False`(比對 `git status`、檔案修改時間、步驟 0 的輸出)。
2. **推送 `research/swing-v4` 與 `practice-fees`**,重現 V1/V2,並查明「HK$10,000 部位每筆 -0.58%」怎樣算出(見報告第 4 節)。
3. **下一個值得做的研究要新資料:** 含已下市公司的個股日線(財報漂移、個股反轉、個股動能)。這要付費,要用戶批准。
4. 個股 holdout(2021-2026,覆蓋率 91% 以上)仍未用過,留給有真正新資料(例如財報日期)的假設。
5. 沒有新資料之前,不再在這批日線上加點子。約 405 次試驗後,單靠運氣的最高 Sharpe 已約 1.0。

重跑:
```
python3 research/datasets/fetch.py data/research/raw
cd research/experiments
python3 -m pytest -q test_engine.py
python3 rounds.py 1; python3 rounds.py 2; python3 rounds.py 3
# 個股:先 clone github.com/fja05680/sp500,把 "S&P 500 Ticker Intervals.csv" 複製為 data/research/sp/intervals.csv
python3 ../datasets/fetch_stocks.py ../../data/research/sp; python3 stocks.py; python3 round4.py; python3 -m pytest -q test_stocks.py; python3 registry.py
python3 e01_signals.py; python3 e01_analyse.py; python3 feasibility.py
```
`holdout.py` 會再記一次 holdout 開啟,不要為了調參而重跑。
