# 研究計畫與預先登記(第 1 輪)

寫於 2026-12-27(UTC),**在計算任何策略回報之前**。只做研究:不下單、不連券商、不改 `event_desk/` 與 S3 檔案。
QQQ、TQQQ、SQQQ 與其他 Nasdaq-100 產品一律不下載、不計算(CLAUDE.md 第 6 節第 4 條)。

## 資料切分(全部策略共用)
| 區段 | 日期 | 用途 |
|---|---|---|
| Discovery | 有資料起 至 2014-12-31 | 找訊號 |
| Validation | 2015-01-01 至 2020-12-31 | 淘汰 |
| Holdout | 2021-01-01 至 2026-12-24 | 每個入選策略只看一次;看過後不再調整 |

限制:以往的 57 個點子看過部分 2021 後資料(只限 7 個行業的基金);文獻結論也是用這些年份得出。所以 holdout 是「本專案未用過這些規則」,不是完全沒人看過。

## 成交與成本
- 訊號用第 t 日收盤,第 t+1 日開盤成交。沒有例外。
- 回報 = 價格 + 股息 x 70%(非美國人預扣 30%,IRS)。現金利息 0(小額現金不計息)。
- 部位 USD 1,280(約 HK$10,000)。每邊成本 = 佣金 + 半個價差與滑價。
- 佣金:Fixed USD 1.00(現行方案,主要結果);Tiered USD 0.35 加約 0.10 場所費(替代方案)。來源:IBKR 官方頁,2026-12-27。
- 半價差與滑價:大型 ETF 2 bps;國家與行業 ETF 4 bps;槓桿與波動率產品 6 bps。
- 壓力:總成本 1.25x、1.5x、2x;延遲一日進場。

## 判定(先定,不改)
- Alpha = 對 SPY(同樣扣稅)的日回報迴歸截距,Newey-West 10 日。Sharpe 用扣除國庫券利率後的回報。
- **Discovery 過關:** 淨回報 > 0、淨 alpha > 0 且 t >= 2.0。
- **Validation 過關:** 淨回報 > 0、淨 alpha > 0 且 t >= 1.0、Sharpe >= 0.6、鄰近參數多數同號。
- **Holdout 過關(用戶目標):** Sharpe >= 1.0、profit factor(月回報)>= 1.20、最大回撤 <= 25%、alpha 單尾 p 經 Holm(入選數)後 < 0.05,而且 2x 成本後仍 > 0。
- 全程試驗數從 57 累計;Deflated Sharpe 用全部已試的設定數。

## 假設
| ID | 規則(主要設定) | 為何可能有 edge | 鄰近參數 |
|---|---|---|---|
| E01 | 步驟三:desk 的日線警報(`kline.analyze`)看多就買,持有 1/3/5/10/20 日,對比同基金同期平均。槓桿基金,另加從未用過的國家與行業 ETF | 技術形態 | 無 |
| E02 | 多資產時間序列動能:10 檔,12 個月回報 > 0 才持有,每檔 1/10,月調 | 反應不足、避險需求 | 6、9 月 |
| E03 | 雙動能:8 檔資產取 12 個月最強 1 檔,回報 <= 0 則現金,月調 | 同上 | 6、9 月;前 2 檔 |
| E04 | SPY 在 200 日均線之上才持有,月調 | 風險控制 | 150、250 日 |
| E05 | 國家動能:22 檔取 12-1 月前 3 名,月調 | 資訊擴散慢 | 6-1、9-1 月 |
| E06 | 國家短期反轉:每週買 5 日回報最差 3 檔 | 流動性提供 | 3、10 日 |
| E07 | 行業動能:9 檔 SPDR 取 6 個月前 3 名,月調 | 資訊擴散慢 | 9、12 月 |
| E08 | IBS < 0.2 買國家 ETF(最低 3 檔),持有到 IBS > 0.8 或 5 日 | 收盤壓力的補償 | 0.1、0.3 |
| E09 | SPY/DIA/MDY/IWM:在 200 日均線上且 RSI2 < 10 買,收盤高於 5 日均線賣 | 短期過度反應 | 5、15 |
| E10 | 月底效應:SPY 由最後一個交易日收市前一日訊號,持有到下月第 3 日 | 定期資金流 | 2、4 日 |
| E11 | 波動率風險溢價:VIX < VIX3M 時持有 SVXY(2018-02-28 前回報折半以對齊 -0.5x) | 賣保險的溢價 | 門檻 0.95、1.05 |
| E12 | 波動率管理:SPY 權重 = min(1, 10%/20 日年化波幅),每週 | 波幅可預測 | 8%、12% |
| E13 | 月底股債再平衡:倒數第 5 個交易日,買本月落後的一方(SPY/TLT),持有到月底 | 機構再平衡 | 倒數 4、7 日 |
| E14 | SPY 只持有隔夜 | 隔夜溢價 | IWM |
| E15 | 組合:只合併通過 Validation 的策略 | 分散 | 無 |

不測:個股財報漂移與個股因子。免費資料只有現存公司(倖存者偏差),結果不可信。做空也不測(HK$10,000 帳戶不可行)。

---
# 第 2 輪預先登記(第 1 輪看完之後、執行第 2 輪之前寫)

第 1 輪沒有策略通過 Validation,holdout 未打開。資料切分、成本、判定門檻全部不變。試驗數繼續累計。
第 1 輪已看過 2015-2020,所以這輪的 Validation 不再是完全乾淨;真正的證據只剩 holdout。

| ID | 規則(主要設定) | 為何可能有 edge | 鄰近參數 |
|---|---|---|---|
| F01 | SPY/TLT/GLD 按 60 日波幅倒數加權,月調 | 分散不同風險溢價(不是預測) | 20、120 日 |
| F02 | F01,但只持有價格在 200 日均線上的資產,其餘現金 | 加上趨勢 | 150、250 日 |
| F03 | 9 檔行業中 252 日波幅最低 3 檔,月調 | 低波幅異常(槓桿受限的買家) | 126、63 日 |
| F04 | 25 檔行業與產業 ETF,1 個月回報前 3 名,月調 | 產業動能 | 2、3 月 |
| F05 | 國家:過去 5-10 年同一月份平均回報前 3 名 | 季節性資金流 | 最少 3、8 年 |
| F06 | 國家:過去 5 年回報最差 3 檔,月調 | 長期反轉(價值) | 3、4 年 |
| F07 | HYG/IEF 比率高於 50 日均線才持有 SPY,每週 | 信用市場領先股市 | 20、100 日 |
| F08 | SPY 在 200 日均線上持有 SPY,否則持有 TLT/GLD 中 6 個月較強者(回報須 > 0),月調 | 趨勢加避險資產 | 150、250 日 |

F01 不宣稱有預測力。即使通過,也只能叫「分散投資」,不能叫 alpha edge。

---
# Holdout 開啟登記(打開之前寫)

入選:F01(60 日)與 F02(60 日波幅、200 日均線)。只用主要設定。Holm 除數 = 2。
E15 不做:F01 與 F02 是同一組資產,不是獨立訊號。

**主要結果:** 每檔部位約 HK$10,000(總資金 USD 3,840),Fixed 佣金,下一日開盤。門檻照第 1 輪:Sharpe >= 1.0、月 profit factor >= 1.20、最大回撤 <= 25%、對 SPY 的 alpha 單尾 p 經 Holm < 0.05、2x 成本仍 > 0。

**一併報告,但不能改變判定:**
1. 帳戶總額只有 HK$10,000(USD 1,280)時,Fixed 與 Tiered。
2. 對照:SPY 買入持有;SPY/TLT/GLD 固定各 1/3(月調);60/40(SPY/IEF)。
3. 事後選資產的檢查:同一規則換成 8 檔(MA8)與 10 檔(MA10)資產,以及三檔中逐一拿走一檔。
4. 1.25x、1.5x、2x 成本;延遲一日;額外滑價 10 bps;拿走最好的 5 個月;每年表現;SPY 高低波幅分段。
5. 區塊自助法(21 日,2,000 次)的 Sharpe 95% 區間;Deflated Sharpe(計入全部已試設定)。
6. F02 對 F01 的增量 alpha:趨勢有沒有加值。

**事先的功效說明:** 6 年資料的 Sharpe 標準誤約 0.41。即使真 Sharpe 是 0.8,也有約七成機會過不了 1.0。過不了不等於沒有價值,但一律不改門檻。

---
# 第 3 輪預先登記(holdout 用於 F01/F02 之後、執行之前寫)

F01、F02 在 holdout 失敗,已關閉,不調整。holdout 已揭露 SPY、TLT、GLD 在 2021-2026 的表現,所以任何只用這三檔的新規則不再有乾淨的 holdout;
G02、G03、G04 若通過前兩關,也只能送前瞻 paper,不能再叫「已驗證」。門檻不變。

| ID | 規則(主要設定) | 理由 | 鄰近參數 |
|---|---|---|---|
| G01 | SPY 上月回報 > 0,就持有上月落後美國最多的 3 檔國家 ETF,否則現金 | 美國領先其他市場(Rapach 等 2013) | 前 5 檔;2 個月 |
| G02 | SPY 與 EFA 取 12 個月較強者;SPY 12 個月回報 <= 0 則 AGG | Antonacci GEM | 6、9 月 |
| G03 | 11 月至 4 月持有 SPY,其餘 IEF | 季節性 | 10 月開始;5 月結束 |
| G04 | 10 年減 3 個月利差高於自身 5 年中位數持有 TLT,否則現金,月調 | 期限溢價 | 3、7 年 |

---
# 第 4 輪預先登記:個股(執行之前寫,2026-12-28 UTC)

**股票池:** 第 t 日當時真正在 S&P 500 內的股票(歷史成分股:github.com/fja05680/sp500,MIT)。改代號的公司接到現用代號。
**已知缺口:** Yahoo 沒有多數已下市公司。先報告每年覆蓋率。缺的多是被收購或倒閉的公司,所以結果偏好,「大跌後買入」類最嚴重。
**主要對照:** 同一批有資料的股票等權持有(EW,同樣有缺口,不計成本)。只贏 SPY 不算,因為 EW 本身已含倖存者偏差。
**資料切分、費用、下一日開盤成交、判定門檻不變**,但 alpha 門檻要對 SPY **和** 對 EW 都達到:Discovery 兩者 t >= 2.0;Validation 兩者 t >= 1.0;holdout 兩者經 Holm < 0.05。
個股 holdout(2021-2026)未用過。滑價每邊 4 bps(早年實際較大,所以 Discovery 偏好)。5 個部位,每個 USD 1,280。另報 1、2、10 個部位,只作參考。
股價低於 USD 5(分割調整後)不能用來篩選,因為那會用到未來的分割;不設股價門檻。

| ID | 規則 | 理由 | 鄰近參數 |
|---|---|---|---|
| S01 | 重大好消息延續:單日相對 SPY 升 >= 5%、成交量 >= 50 日平均 2.5 倍;持有 40 日 | 財報後漂移的代理(沒有財報日期) | 20、60 日;門檻 4%、7% |
| S02 | 壞消息過度反應:同上但跌 >= 8%;持有 20 日 | 恐慌賣壓 | 10、40 日;門檻 6%、12% |
| S03 | 週反轉:200 日均線上,5 日相對回報最差,每週 | 流動性提供 | 3、10 日 |
| S04 | 12-1 月動能最強,月調 | 反應不足 | 6-1、9-1 月 |
| S05 | 收盤最接近 52 週高位,月調 | 錨定偏差 | 126 日高位 |
| S06 | 252 日波幅最低,月調 | 低波幅異常 | 126 日 |
| S07 | 動能除以波幅(12-1 月回報 / 252 日波幅),月調 | 平穩動能,較少崩盤 | 6-1、9-1 月 |
| S08 | 過去 5-10 年同月平均回報最高,月調 | 季節性(Heston-Sadka) | 最少 3 年 |
| S09 | RSI2 < 5 且在 200 日均線上,收盤高於 5 日均線或 10 日後賣 | 短期過度反應 | 2、10 |

試驗數由約 350 起繼續累計。

---
# PEAD 預先登記(2026-12-28,計算任何財報後回報之前寫)

中文摘要:買入「盈利比去年同季高、而且公佈後股價反應是最強一成」的美國普通股,於反應日之後的下一個開市價買入,持有 20 個交易日。
每筆 USD 1,280,計足 IBKR 固定佣金與買賣差價。先跑 2005-2014;不過關就停,不改規則。以下英文為準。

## 1. Status of the evidence
- No return after an earnings event has been computed by anyone in this project at the time of writing. The commit that adds this section is the registration.
- 2005-2020 is **not** fresh ground: S01 (ten settings, a price-and-volume stand-in) failed on it, and the papers used to choose this rule cover these years.
  A pass would be a replication, not a discovery. Only 2021+ is unseen for stock selection.
- Changes after this commit are allowed only for data facts (counts, checksums, a bug), only before the first performance number, and are listed in section 12.

## 2. Primary hypothesis (one)
**H1.** US common stocks that report quarterly earnings above the same quarter of the year before, **and** whose announcement return is in the top tenth of recent
announcements, earn more over the next 20 sessions than the market and than comparable stocks, after all costs at USD 1,280 a position.

Reason: investors react too little to good earnings news. The announcement return says the news was better than expected; the earnings figure says that it was
earnings news and not a rumour, a takeover or plain momentum. The price jump alone was already tried (S01) and is not accepted as evidence of PEAD.

## 3. Definitions
| Item | Rule |
|---|---|
| Sessions | NYSE calendar |
| Event | Form 8-K with Item 2.02, accepted 2004-08-23 to 2020-12-31, by a company whose common stock (not ADR, not Canadian, not a partnership or fund) is listed on NYSE, AMEX or Nasdaq. One share class per company: the one with the highest dollar volume |
| First news only | Dropped if the same company had an Item 2.02 filing in the 45 calendar days before |
| Stale filing | Dropped if accepted more than one session after the report date on the form |
| Public time | SEC acceptance time from the filing header. If missing: treated as after the close of the filing date, reaction session = the session after that, so entry waits one extra session |
| Base session b | Last close before the news can have been out (before the report date if that is one session before acceptance, else the last close before acceptance) |
| Reaction session R | First session whose close is after acceptance |
| Announcement return EAR | stock close(R)/close(b) - 1, split-corrected, minus the same for SPY. Prices without dividends |
| Eligible event | At b: unadjusted close of at least USD 5.00; median dollar volume of the last 60 sessions at least USD 10 million; traded in at least 55 of these 60; a price on R |
| Threshold | 90th percentile (linear interpolation) of EAR of all eligible events with R in the **previous** calendar quarter; at least 200 events |
| Earnings surprise | Diluted GAAP EPS of the quarter minus EPS of the same quarter a year earlier, **both read from the press release of this very filing**. If EPS cannot be read: net income in the same way. If neither: no trade |
| **Signal** | EAR above the threshold and above 0, and earnings surprise above 0 |
| Entry | Opening price of session e = R + 1. Whole shares: floor(1280 / open). No share affordable or no trade that day: no position |
| Exit | Opening price of session e + 20. No stop, no early exit. No trade that day: next session with a trade |
| Several signals | At most 100 positions at once, capital USD 128,000, never more than one per company. If short of slots: highest EAR first. Exits before entries at the same open |
| Capital | Fixed USD 128,000, no compounding, no borrowing. Idle cash is left out of the result (excess returns are on invested money) |
| Splits | Share count follows the split factor. Factors come from the rule-based table of module P2, which looks only at the past |
| Delisting | Takeover: last price. Bankruptcy or removal for cause, or no known reason: last price minus 30% (NYSE, AMEX) or minus 55% (Nasdaq) (Shumway 1997; Shumway and Warther 1999). The same in the benchmark |
| Dividends | Left out on all sides: stock, SPY, equal weight. A line with SPY dividends (after 30% tax) is reported |
| Missing data | No price: position kept at the last price. No earnings figure: no trade; the number is reported. Nothing is filled in |
| Not used | Anything of 2021+. QQQ and every other Nasdaq-100 product |

Why 100 slots: the number of slots does not change the cost or gain of one trade, only how many of them are counted. With 5 or 10 slots the test cannot see an edge
below about 1% a trade. What a small account would have earned (10 slots, USD 12,800; 2 slots, USD 2,560) is reported with 1,000 random fillings, and decides nothing
except for the drawdown rule in section 7.

## 4. Costs
- **Main:** IBKR Fixed plan as published in December 2026: USD 0.005 a share, minimum 1.00, maximum 1% of the trade; SEC and FINRA fees on sales; half-spread and slippage per
  side from module P4 by dollar volume and period. The same fees for all years, because the question is whether the edge pays today.
- **Alternative:** Tiered plan (0.0035 a share, minimum 0.35, plus exchange and clearing fees).
- **Stress:** 1x, 1.5x and 2x of **all** parts together (commission, fees, spread).
- HKD figures use 7.80 HKD per USD. No currency exchange cost: the account keeps its USD.

## 5. Benchmarks and statistics
- Daily net result y(t) = profit and loss of day t / 128,000, marked at the close.
- SPY, and **EW**: all common stocks that pass the price and volume rule at the last close of the month, bought in equal dollars at that close, held one month, no costs, delisting rule as above.
- **Alpha:** regress y - E*rf on X - E*rf with a constant. E = money invested / capital. X = what the same dollars would have earned in the benchmark over the same hours
  (overnight and day part apart, so that entry and exit at the open match). t by Newey-West, Bartlett, lag 21. Lags 10 and 63 are shown.
- Exact daily sums, with V = value of a position at the previous close (at the opening price for a position bought that day): held all day: V x benchmark close-to-close;
  bought at the open: V x benchmark open-to-close; sold at the open: V x benchmark close-to-open. X is their sum / capital. E is the sum of V at the previous close / capital
  (positions bought that day do not count in E). rf = 13-week Treasury bill yield (^IRX, previous close) / 252.
  The regression uses every session from the first entry to the last exit of the period, days without positions included.
- EW inside a month: weights drift, no rebalancing; a stock without a price keeps its last one; money from a delisted stock stays in cash until the month ends.
- Sharpe: mean / standard deviation of y - E*rf, times root 252. Monthly profit factor: sum of winning months / sum of losing months, in dollars.
- Drawdown: fall of 128,000 + running profit from its peak, start included.
- Confidence interval: block bootstrap, 63-session blocks, 10,000 draws, seed 20261228. Per-trade averages with errors grouped by entry month.
- Random control: for each trade another stock of the EW universe of the same volume third on the same dates, without an earnings filing in the 20 sessions before; 1,000 draws, seed 20261228.
- Holm: three hypotheses reached a holdout in this project (F01, F02, H1), so H1 is tested with factor 3 at 5%, one-sided, on both benchmarks (the larger p counts).
- Trials so far: 439 (recount in report 02). This study adds 1 main and 4 neighbour settings.

## 6. Neighbours (at most four; never promoted)
N1 hold 10 sessions. N2 hold 40 sessions. N3 top fifth instead of top tenth. N4 buy at the close of session e and sell at the close 20 sessions later.
N2 and N3 use 200 slots and USD 256,000 so that slots do not bind.

## 7. Periods and gates
| Period | Trades counted | Must all hold |
|---|---|---|
| Discovery | b from 2005-01-03, exit by 2014-12-31 | Net profit > 0; alpha t >= 2.0 against SPY; alpha t >= 2.0 against EW |
| Validation | b from 2015-01-02, exit by 2020-12-31 | Net profit > 0; alpha t >= 1.0 against both; Sharpe >= 0.60; at least 3 of 4 neighbours with positive net alpha against EW |
| Holdout | b from 2021-01-04 | Sharpe >= 1.00; monthly profit factor >= 1.20; drawdown <= 25% on 100 slots and on the 10-slot account; alpha significant after Holm; net profit > 0 at 2x costs; average net gain at least 0.40% a trade (about USD 5) |

No trade is opened if its planned exit falls after the end of its period. **First failure ends the study.** The next period is then not opened, nothing is tuned and no other rule is tried.
Validation numbers may not be computed or looked at before the Discovery verdict is committed.

## 8. What a failure would and would not mean
Fake-event tests on S&P stocks suggest a standard error of 0.25-0.35% a trade in Discovery. A true net edge of 0.3% would fail these gates most of the time.
So the report must give the 95% interval of the net gain per trade. "FAIL" means "not shown to be tradable". Only values above the upper limit are excluded.

## 9. Tests of the result (reported whatever they show; they rescue nothing)
1. Entry one session later. 2. Costs 1.5x and 2x, Tiered plan, break-even cost and break-even position size. 3. By year; without the best 1% of trades; share of profit from the ten best companies.
4. Random control. 5. Same EAR but earnings not up, and earnings unreadable. 6. Equally large jumps **without** an earnings filing within 10 sessions (is it only momentum?).
7. Fake dates 30 sessions before the real ones. 8. Exposure to market, size and momentum factors (Kenneth French library) and to the stock's own industry (two-digit SIC group).
9. SPY with dividends. 10. By dollar volume and price group. 11. Equal weight per position per day instead of per dollar.

## 10. Proofs required before the first run
The data gate of phase 1 (report 01) must be passed: event table, splits, prices, costs and the earnings reader each checked by a second agent. The earnings reader must give the right
sign in at least 95% of the readable releases of a sealed sample; otherwise the study ends as "insufficient data".
Future prices cannot change past signals (cut-the-future test). Entry after acceptance for every row. BMO, AMC, in-session, unknown time, half days, holidays, daylight saving. Double filings. Symbol reuse and
change. Forward and reverse splits inside base-to-exit. Delisting by takeover and by bankruptcy. Halts. Minimum and maximum commission. Fee on both sides. Slots, ties and exits before entries.
Period borders. Refusal of 2021+ data. A planted edge is found and a zero edge is not.

## 11. Independent recomputation
Agent F gets this section, the frozen input files and their description, not agent E's code or results, and writes everything again. Required agreement: 99% of trades identical;
net gain per trade within 0.02 points; alpha t within 0.10; total profit within 1%. Every larger difference must be explained before a verdict.

## 12. Data freeze and changes before the first run
Frozen on 2026-12-29 (before any real PEAD performance number; see `research/reports/pead/01_data_feasibility.md` and `data/research/frozen/checksums.txt`). `G_referee/precheck.py` returned exit code 0 (`ok`, all 9 row-count checks `0`).
- `events.parquet`: 312,253 rows (288,434 `common` undropped; 2,380 BDC/fund rows per Reading 33); `securities.parquet`: 52,269 (12,473 `common`); `delist.parquet`: 8,295; `companies.parquet`: 11,099; `eps.parquet`: 24,073 parsed (0 errors, 21,676 readable `table:`; 19,482/19,482 candidates fetched incl. retry of `0001193125-07-229741`, plus 3 unread filings flagged by E before any calculation: `0001283699-14-000020`, `0001283699-14-000033`, `0001397187-14-000076`).
- Eligible events by reaction year (`pead_candidates.py`, `close >= 5`, `mdv >= 10M`, `traded >= 55/60`, total 77,676): 2004: 851; 2005: 3,608; 2006: 4,169; 2007: 4,709; 2008: 4,711; 2009: 3,799; 2010: 4,130; 2011: 4,443; 2012: 4,289; 2013: 4,592; 2014: 5,220; 2015: 5,426; 2016: 5,210; 2017: 5,440; 2018: 5,796; 2019: 5,587; 2020: 5,696.
- SHA-256 checksums of all 26 frozen files (`data/research/frozen/checksums.txt`):
  - `bars_2004.parquet`: `5dc8064287848617a811b4fa72ef4b8298d526d81232c579e7c1940b6a3fcfd4`
  - `bars_2005.parquet`: `9853eec0c343a7b20ffc8fb5d83e6d5f566cc722e0f14de6bd09c1e6bff155c0`
  - `bars_2006.parquet`: `f88935d446520e5ff58c73563f0b93625f0732bce10f7dcce7fc0a9e64b2890c`
  - `bars_2007.parquet`: `89a6474014c864d9e6ab2d366d2e284dc3a26bd947f766e6a06824886fc05efc`
  - `bars_2008.parquet`: `3812712174d4e0c43ac5bd5140b72ea28c3315ee3b055748e9cdbf5da57d5973`
  - `bars_2009.parquet`: `64de40a5fa5ba34e92b396b06aa228649365a1f7e40d70d55ac3796937e3b231`
  - `bars_2010.parquet`: `9e0bcd9f862bdc0b424de6406638351d3fe44bf9f8446ebc09ae8b5301432651`
  - `bars_2011.parquet`: `d8ded79b30f791f0322fec75c4a0c0659b97deda04b59746e1530861603852ba`
  - `bars_2012.parquet`: `a3057f0c30d53c4deeb4b671caf1092136f06f7c862911698e4ce1b41b12d34b`
  - `bars_2013.parquet`: `09326b1e5afbcdacacfc0db2be5e24f9d8d7efd17244f53bd84b7c6f64205f0e`
  - `bars_2014.parquet`: `09bf6af54f3355b34d38d8f8a5625f7a8b164cf0f1df7899febd90b76fc75215`
  - `bars_2015.parquet`: `a09960a498f82b8cf9397ecae7f184d540eb7822e4e92ef143cafe29e9780444`
  - `bars_2016.parquet`: `b22a9fc41a1c1d235c33ec98b20734c3278b54e3d63084ecebbfbabf39cd7df4`
  - `bars_2017.parquet`: `8be7de0a0d0e5c183d661ce3c58cd4c28b92cfd176a5def6e8b9bcb6077e134a`
  - `bars_2018.parquet`: `bffec2d41226f2c603dabf2c018e74ef395995c6e3faa814e8f51993f9c2e01f`
  - `bars_2019.parquet`: `03752e015b53445aee9ae72f55afc8f96276651a28117047e78755fe6e289ddd`
  - `bars_2020.parquet`: `696aa59e0d45d776e61ff4008b769362c9eb39e98bac3b063b5939e859c5e8eb`
  - `companies.parquet`: `e5ab1c9a19cd5b7ab221c79b7b9a308d64a7812c286d97e0287020ec8780d2b6`
  - `delist.parquet`: `1685055fa318ab9a9c1b8449fb1e8e97d0f71fffda3944ba9f425a3cbbb57a0f`
  - `eps.parquet`: `49dafe6e58d21e618bda6be6c49c13bb53ebd88535be454ca8b3fe7b5ba74740`
  - `events.parquet`: `cf0711d93b63e6e6351eaa99aef1e1253f6563b5ece9b6a25300509277872ed8`
  - `factors.parquet`: `40db37e91813ad5bd74092f1f2f7bfcfeebec9b82e19698e1d09587d4ff9d308`
  - `irx.json`: `920119ff464d3757ecabb641722d5b2d68e86f327a2d167e93b23ae0aa68bbbe`
  - `securities.parquet`: `b273429dbea1d603dca974ecbc511009cdb0ea4f6988beee1261b84afdcc7289`
  - `spread.csv`: `5265aa472a1ddc8965dbf0f0c79d0e1756cc3b7bbfe2cb513377ad0e0fd8416b`
  - `spy.json`: `301ebf3393cf02d973ba3192f5ced02b0126efcfc79e4b7313ad98de8848b270`

### 12a. Readings fixed on 2026-12-28, before any performance number
The two programmers and a reviewer listed every sentence above that can be read in two ways. These readings hold for both programs.
| No. | Point | Reading |
|---|---|---|
| 1 | Earnings surprise "readable" | Only results that parser P1 took from a **table** (`method` starts with `table:`). Results from loose sentences (3 of 20 wrong in the sealed sample) and "net income only" results (7 of 10 right in the first sample) count as unreadable, so the net income fallback of section 3 is not used. EPS level with last year: no signal. Measured sign accuracy of the parser on the sealed sample: 98.3% against SEC data (353), 96.0% against reading by eye (101). The 95% gate is passed |
| 2 | Report date and acceptance | Distance = number of sessions s with report date < s <= acceptance date in New York. 0: b = last close before acceptance. 1: b = last close before the report date. More: stale, dropped. Report date after acceptance: like 0. No report date: dropped |
| 3 | Exact second of the close | "After" and "before" are strict on both sides |
| 4 | 45-day rule | Every Item 2.02 filing of the company counts, also amendments and filings dropped for another reason. Day 45 is included |
| 5 | No acceptance time | R = first session after the filing date, entry the session after |
| 6 | 60-session volume | The 60 sessions end at b. A day without a trade counts as zero volume. A closing price on b itself is required |
| 7 | Slots | A signal that cannot be bought takes no slot. Equal EAR: lower accession number first |
| 8 | Fee floor and cap | The 1% maximum wins over the minimum, as in the broker's own rule. Only matters below USD 100 a trade |
| 9 | Delisting | Booked at the open of the session after the last trade, normal exit costs on the amount received; the benchmark gets the overnight part of that day. In the EW basket the same loss, no costs |
| 10 | Series that ends without a known reason | Counts as "no known reason" (minus 30% or 55%) in trades and basket. The end of the loaded data is never a delisting. Alpha without this loss on such stocks is shown as well |
| 11 | Exit pushed past the end of a period | Closed at the last price on the last session, with costs; counted |
| 12 | Average net gain of a trade | Shown on money invested and on USD 1,280. The 0.40% gate uses USD 1,280 |
| 13 | EW basket | Uses a list of all common stocks with their exchange, not only companies with an earnings filing |
| 14 | Newey-West | No small-sample correction |
| 15 | Bootstrap | Circular blocks of 63 sessions, whole daily rows drawn together, for alpha and for the net gain per trade |
| 16 | Prices | Compared and divided in whole hundredths of a cent, so that 1280 / 12.80 is 100 shares |
| 17 | Cost model | One order costs: commission max(0.005 x shares, 1.00), at most 1% of the trade; audit-trail fee 0.000003 a share; on sales SEC fee 20.60 per million dollars and FINRA fee 0.000195 a share (at most 9.79), the rates of 2026 in all years. Half-spread per side in basis points = max(base, half a cent / price) + surcharge. Base and surcharge come from the frozen file `spread.csv` by year of the fill and by the 60-session median dollar volume at b (same volume for both sides). Fill type "open" (first minutes) for the main rule; neighbour N4 uses fill type "auction" |
| 18 | Spread for 2018-2020 | No published table covers these years. Main case: the 2016 table (2020: times 1.74). A second line uses the higher SEC table of early 2022. Reason: the 2022 table would create an artificial jump in cost in 2018. It has no effect on Discovery |
| 19 | Stock halted at the end of a period | A stock that trades again later is not a delisting: reading 11 applies |
| 20 | Event after the last trading day of its security | Dropped |
| 21 | Spin-off or special dividend | The split table treats a few spin-offs as splits (value kept). Others stay as price falls and are listed |
| 22 | Series that goes on under another security number (rename, class change, spin-off of the parent line) | The last price is paid, like a takeover. Only a series that truly ends takes the 30% or 55% loss |
| 23 | Canadian company, partnership | Canadian: place of incorporation in Canada according to SEC data. Partnership: "L.P.", "LP" or "Limited Partnership" in the legal name in force on the day of the filing, or marked as a partnership by the security master. Both are left out of the events and of the EW basket |
| 24 | Exchange | The master names today's or the last exchange. A stock with a bar in the exchange price files counts as listed on that day. If the master says NYSE, AMEX (also NYSE American, NYSE MKT) or Nasdaq, that is used; for every other word: NYSE if the symbol has at most three letters, else Nasdaq |
| 25 | Reason of a series end | Merger papers together with a removal from listing beat a bankruptcy filing. Doubtful cases of companies with events are read one by one, blind to prices |
| 26 | Shared format | `research/datasets/FROZEN_FORMAT.md`. An event above the threshold whose press release was never fetched stops the program |
| 27 | Known gaps, not filled | No bars for NYSE symbols D to F on 2012-08-01 (38 events); stocks that moved over the counter; GOOGL after 2020-12-14 is missing data, no delisting |
| 28 | Opening price | The first trade of the regular session, if it comes by 10:00 New York (delayed openings count). It is replaced only if it is a misprint: far from both the last close and the trading of the rest of the first half hour. Then the average price of that half hour is used. The half hour serves only to recognise misprints. The rule may not depend on the size of the overnight gap. No trade by 10:00: no opening price |
| 29 | Price table, second version (`panel2`) | After the check by agent Q2: misprints in opens and closes repaired; splits missed or false according to his labels corrected; a split of one share class carried to the other; labelled spin-offs and special dividends keep value (factor = last close / first price), all others stay as price falls (this replaces reading 21); splits get a column that tells share splits from value adjustments. All of this was decided market-wide, without looking at earnings dates |
| 30 | Wrong joins | Series cut at the dates where the letters passed to another company, true one-for-one successors linked. Old security numbers stay, new pieces get new numbers |
| 31 | Drawdown of the 10-slot account (Holdout gate) | The account that fills its slots by the rule of section 3 (highest EAR first). The random fillings are only reported |
| 32 | Kind of fill (completes 17) | It follows the rule, not the hour: every order of the main rule and of N1 to N3 pays the "open" surcharge, also a position closed at the end of a period and a delisting; every order of N4 pays the "auction" surcharge |
| 33 | Funds | Business development companies (they elect under the Investment Company Act with form N-54A) are funds: left out of the events and of the EW basket |
| 34 | How a program knows that a series has ended | Only from `delist.parquet`. A stock that stops without a row there is held at its last price (reading 11) and takes no loss; both programs count such stocks. The frozen table has a row for every common series that ends before 2020-12-14. No price file after the end of the tested period is opened |
| 35 | Price written for a delisted position | `exit_price` is the last price before the loss; the loss is a separate column |
| 36 | Opening price: confirmed first trades and odd first prints (completes 28) | A first trade before 09:35 New York confirmed by solid trading in the first five minutes (at least USD 100,000 apart from the first trade, within 7% of the first trade) or by the 09:35-10:00 half-hour average (within 7% of the first trade) stays, regardless of overnight gap size or later intraday move (drop the 40% gap limit and 25% later-move junk test for that case; do not use the half-hour average when the first trade itself came at or after 09:35). A first print more than 7% from the last close, from the five-minute average, and from the 09:35-10:00 half-hour average, while those three agree within 3%, is a misprint and replaced by the 09:35-10:00 average (or if that average itself holds a misprint, by the nearer of the five-minute average and the rest-of-day average) |
| 37 | Unlabelled spin-offs and value-day opening price (completes 29) | T2's 65 unlabelled spin-offs (`repairs.csv` kind K) come from Yahoo surviving stocks only; adding them without dead companies from the same source would introduce survivorship bias. None of those 65 survivor-only rows are added; unlabelled spin-offs stay as price falls. On already-labelled value days, when the first print is more than 5% from the 09:35-10:00 half-hour average, both the opening price and the value factor (last close / opening) use the 09:35-10:00 average, uniformly across all value days (surviving and delisted) |
| 38 | Standard error of per-trade averages (G's A3) | Per-trade averages grouped by entry month use the small-sample cluster adjustment factor `G / (G - 1)` (where `G` is the number of entry months) and Student's `t` distribution with `G - 1` degrees of freedom for 95% confidence intervals (`NaN` if `G < 2`). E changes to match F |
| 39 | Section 9 robustness test definitions (G's B1-B6) | Both programs use E's definitions for Section 9 tests 2 (break-even size) and 4-8 (F changes): (B3) break-even position size uses executed main-rule trades and average net gain per USD of target position size; (B5) test 4 random control excludes stocks with an Item 2.02 filing whose R is in the 20 sessions before e or that became public before the open of e (a filing with R = e released after the open does not disqualify); (B4) test 5 runs without a slot limit; (B1) test 6 searches all b-to-R session lengths observed in main-rule signals, excludes companies with any Item 2.02 filing having R in [b - 10, R + 10], with no slot limit; (B2) test 7 drops moved events whose b-to-exit window overlaps any true Item 2.02 event (b to exit) of the same company, with no slot limit; (B6) test 8 own-industry benchmark uses two-digit SIC peers in the EW basket excluding the stock itself, requiring at least 5 peers (else full EW basket) |
| 40 | Releases above the threshold near period end (G's D11) | Fetch press releases for all eligible events above the threshold (including N3 top-fifth and R near period end such as after 2014-12-16) so no unread release above any threshold can occur; always run E with `--neighbours` |
