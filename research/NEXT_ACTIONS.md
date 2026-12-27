# 下一步(依次序)

1. **在用戶電腦上:** 唯讀查明 `live files untouched: False`(比對 `git status`、檔案修改時間、步驟 0 的輸出)。
2. **推送 `research/swing-v4` 與 `practice-fees`**,重現 V1/V2,並查明「HK$10,000 部位每筆 -0.58%」怎樣算出(見報告第 4 節)。
3. **下一個值得做的研究要新資料:** 含已下市公司的個股日線(財報漂移、個股反轉、個股動能)。這要付費,要用戶批准。
4. 沒有新資料之前,不再在這批 ETF 日線上加點子。約 350 次試驗後,單靠運氣的最高 Sharpe 已約 1.0。

重跑:
```
python3 research/datasets/fetch.py data/research/raw
cd research/experiments
python3 -m pytest -q test_engine.py
python3 rounds.py 1; python3 rounds.py 2; python3 rounds.py 3
python3 e01_signals.py; python3 e01_analyse.py; python3 feasibility.py
```
`holdout.py` 會再記一次 holdout 開啟,不要為了調參而重跑。
