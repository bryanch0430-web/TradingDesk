# A3 - Daily prices for all US-listed common stocks, 2004-2020, delisted companies included

Checked 2026-12-28. Research only. All paths are inside
`C:/Users/Bryan/Documents/S3-event-research/.claude/worktrees/pead` (W).
`D` = `W/data/research/agents/A3_prices`. Scripts are in this folder.

CONFIRMED = I read the primary page or ran the code. UNCONFIRMED = second-hand, a vendor's own claim, or my inference.

---

## 1. Answer

1. **A market-wide test with delisted companies is possible with free data, but the best free file has a rights problem.**
   The Hugging Face set `mito0o852/OHLCV-1m` holds 1-minute bars from 1992 to 2026-03, with 7,800 to 8,900 US symbols in every June from 2004 to 2020.
   It contains the dead companies, at unadjusted prices, under the symbol used at the time.
   Against the exchange directories of the day it holds **98.7% to 100% of listed common stocks at every date checked from 2004 to 2020** (section 3).
2. **The rights problem.** The page credits Finnhub, shows no licence, and a user's question about the licence (2026-11-19) has no answer.
   Finnhub's terms forbid passing its data on without written approval. The user should decide; I do not recommend using it silently.
3. **The other free sources are badly survivor-biased before about 2015** (Yahoo-style lists, Tiingo, WIKI, DoltHub, Alpha Vantage).
   Example: of common stocks that died in the 12 months after June 2008, Tiingo lists at most 15% and WIKI at most 1%.
4. **Cheapest clean fix: Sharadar "Prices", full history, USD 39 for one month** (or USD 299 a year), bought direct from sharadar.com.
   December 1997 on, live and delisted, unadjusted and adjusted close, splits, dividends, delisting reasons, merger payouts, permanent ID.
   For one month only, the raw data must be deleted within 30 days of ending. Results may be kept.
5. **A free, useful by-product:** Sharadar publishes its full security master with no account: 21,107 stocks, 14,840 of them delisted,
   with permanent ID, CIK (99.5% of rows), CUSIPs, first and last price date. It carries no prices. It is the bridge to SEC filings.

---

## 2. The best free file: `mito0o852/OHLCV-1m` (Hugging Face)

| Item | Finding | Status |
|---|---|---|
| Files | 411 monthly Parquet files, `data/ohlcv_YYYY-MM.parquet`, 1992-01 to 2026-03, 87.7 GB. 2004-2020 = 204 files, 52.6 GB, 12 per year | CONFIRMED (HF API) |
| Holdout safety | One file per month, so 2021+ files need never be opened. `remote.py` refuses any name from 2021 on | CONFIRMED |
| Fields | UTC minute, open, high, low, close, volume, ticker. No company name, no ID, no split or dividend table | CONFIRMED |
| Adjustment | **Unadjusted.** AAPL last regular bar 645.57 on 2014-06-06 and 93.70 on 2014-06-09, its 7-for-1 split | CONFIRMED |
| Symbols | As used on the day (SUNW in 2004-2005, JAVA in 2008). Nasdaq fifth letters are split off: AMSWA is `AMSW.A`, CMCSA is `CMCS.A` | CONFIRMED |
| Licence | None on the page. Finnhub's terms: no redistribution without written approval | CONFIRMED |
| Origin | "Finnhub" is the uploader's statement | UNCONFIRMED |

### Named delisted companies (symbol counts by month, `D/hf_ticks/`)
| Company | In the set? | Company | In the set? |
|---|---|---|---|
| Lehman LEH | yes, last bar 2008-09-17 | Sun JAVA (SUNW before) | yes |
| Wachovia WB | yes | EMC | yes, to 2016 |
| Bear Stearns BSC | yes | Dell (old) DELL | yes, to 2013 |
| Countrywide CFC | yes | Heinz HNZ | yes, to 2013 |
| Washington Mutual WM | yes, last bar 2008-09-26 | Circuit City CC | yes |
| Genentech DNA | yes | Yahoo YHOO, Sigma SIAL | yes |
| Wyeth WYE | yes | Enron, WorldCom | not tested (off the exchanges before 2004) |

### Three traps, all seen in the data
- **Symbols are reused.** `BSC` is Bear Stearns until May 2008 and then a small ELEMENTS exchange-traded note
  (`D/wayback/otherlisted_20080921.txt`: `BSC|ELEMENTS BG SM CP ET|P`). `WM` is Washington Mutual in 2008 and Waste Management later (`WMI` until then).
  WB, DNA, DELL, CC and EMC are also reused. A symbol must be joined together with a date.
- **The lead's Yahoo files have the same trap, and it hits S&P members.** `W/data/research/sp/intervals.csv` has WM as Washington Mutual, a member from 1998-12-09 to 2008-09-30,
  and EP as El Paso Corporation, 2001-12-31 to 2012-05-25. The Yahoo files `WM` and `EP` hold other companies:
  in September 2008 Yahoo's WM is near 34 while the real one is near 4, and Yahoo's EP runs from 1.92 to 3.12 in the first week while El Paso is near 15.5.
  CB is one row from 1996 on, but in 2008 the symbol was the old Chubb Corp and the Yahoo file does not follow its prices.
  ES, GIC and TFC also mismatch in 2008-09, but their membership dates do not overlap, so they do no harm.
  I tested only the 93 tickers in my 2008-09 sample. All reused symbols need this check. I did not check whether the lead's code already handles it.
- **No over-the-counter tail.** LEHMQ, WAMUQ and CCTYQ are absent from every month I read. The last price is the last exchange price,
  which overstates what a holder of a bankrupt stock got back. There are no delisting returns.

### Quality against Yahoo (lead's pre-2021 files, read only; `vs_yahoo.py`)
Daily bars built from a sample of row groups per month (3, 6, 3 and 3 groups).
Set aside: symbols with a split or spin-off that month (DHI, EOG; AAPL, UNP; FMC) and, in 2008-09, six symbols that belonged to another security then (CB, EP, ES, GIC, TFC, WM; confirmed in the 2008-09 exchange directory).

| Month | Tickers | Stock-days kept | Median close gap | Closes within 10 / 50 / 100 bp | 99th pct close gap | Closes off by over 5% | Median open gap |
|---|---|---|---|---|---|---|---|
| 2005-03 | 40 | 880 | 3.7 bp | 73% / 96% / 98% | 154 bp | 1 | 0.0 bp |
| 2008-09 | 87 | 1,824 | 7.9 bp | 56% / 88% / 95% | 458 bp | **18 (1.0%)** | 3.5 bp |
| 2014-06 | 76 | 1,596 | 0.4 bp | 96% / 99% / 99% | 80 bp | 3 (all LIN) | 0.0 bp |
| 2019-03 | 71 | 1,481 | 0.5 bp | 95% / 100% / 100% | 29 bp | 0 | 0.0 bp |

- **Closes can be badly wrong on crash days.** On 2008-09-29 Regions Financial shows 9.96 here and 8.25 at Yahoo; Digital Realty 39.00 against 44.38.
  Probably the late auction trade is missing (UNCONFIRMED). The regular open is the safer price to use: at the 10 bp level opens agree with Yahoo as well as or better than closes in all four months.
  Even so, 16 opens in 2008-09 differ from Yahoo by over 5%. I did not check which side is right.
- **The official close is not marked.** I used the 16:00 bar if there is one, else the 15:59 bar. Only 38% to 78% of stock-days have a 16:00 bar.
  On wild days the gap is large (WM 2008-09-19: 3.70 at 15:59, 4.25 in the 16:00 bar).
- **Volume is lower than Yahoo's**: median 96% in 2005 and 2008, 93% in 2014, 88% in 2019. My guess is missing auction prints (UNCONFIRMED).
- **Trading days:** 34 months checked (March and October, 2004-2020, one row group each), no missing NYSE session (`checks.py`). Other months not checked.
- **Last trade date** equals the free master's last price date for 10 of 11 stocks that died inside a sampled month. The other differs by 15 days.
- The comparison covers S&P 500 names only, because Yahoo files exist only for S&P names. **Small-company quality is not tested.**

### Work needed to use it
- Time: I measured about 3.3 to 4.5 MB/s, so 52.6 GB is roughly 3 to 4.5 hours if the link holds. One read stalled and needed a retry.
  `daily.py` streams a month to daily bars and stores no raw file. Expect about 1.4 GB of daily output (estimate from the sample files).
- `daily.py` drops Nasdaq-100 products when it reads. Any other converter must do the same (protocol rule 4), because the raw files contain them.
- Splits must be found another way: Yahoo split events for survivors, and a rule on overnight price ratios for the dead. **Not built or tested.** This is the largest technical risk.
- Symbol to company: free Sharadar master plus the exchange directories (section 5).

---

## 3. Survivorship gap by year

**Test A, the clean one (`coverage.py`).** Common stocks in the Nasdaq Trader directory of that date (Wayback Machine copy) that have trades that month in the HF set.
"Common" is a filter on the security name, so counts are approximate; before 2010 the NYSE names are cut short and some funds and notes slip in.

| Month | Nasdaq listed | in HF | NYSE + AMEX listed | in HF |
|---|---|---|---|---|
| 2004-06 | 2,991 | 100.0% | 3,339 | 99.7% |
| 2005-06 | 2,917 | 100.0% | 3,437 | 99.3% |
| 2006-06 | 2,906 | 99.9% | 3,319 | 99.0% |
| 2007-04 / 06 | 2,871 | 99.9% | 3,310 | 98.7% |
| 2008-09 | 2,775 | 100.0% | 3,279 | 99.1% |
| 2009-02 | 2,712 | 100.0% | 2,896 | 99.0% |
| 2010-09 / 2011-01 | 2,493 | 99.6% | 2,128 | 99.7% |
| 2011-11 | 2,412 | 99.9% | 2,103 | 99.9% |
| 2012-06 | 2,350 | 99.7% | no file | - |
| 2013-10 | 2,312 | 99.9% | 2,093 | 99.9% |
| 2014-04 | 2,348 | 99.8% | 2,121 | 99.9% |
| 2015-07 | 2,445 | 99.8% | 2,151 | 99.9% |
| 2016-06 | 2,409 | 99.9% | no file | - |
| 2017-09 | 2,403 | 99.8% | 2,017 | 100.0% |
| 2018-06 | 2,419 | 99.8% | 2,015 | 100.0% |
| 2019-06 | 2,485 | 99.7% | 1,982 | 99.9% |
| 2020-02 | 2,504 | 99.8% | 1,946 | 100.0% |

**One bar in the month counts as covered here.** With a floor of 100 one-minute bars in the month the shares are 80-94% (Nasdaq) and 85-98% (NYSE + AMEX);
with a floor of 1,000 bars, 53-70% and 61-88%. Small stocks trade in few minutes of the day, so this shows thin trading, or thin capture; I cannot tell which.

Most of the misses are warrants, when-issued lines and notes that my name filter let through (`D/coverage_missing.csv`), so the true gap is smaller still.
S&P 500 members each June (`W/data/research/sp/intervals.csv`): 99.4% to 99.8% by plain symbol. The only misses are CMCSA, DISCA and DISCK, which the set writes as `CMCS.A` and so on.

**Test B, all sources on one yardstick (`gap.py`).** Reference: common stocks in the free Sharadar master.
"Dying" = live in mid June and gone within 12 months, bankrupt names included. The match is by symbol and date.
A reused symbol can give a false hit, so the Tiingo and WIKI shares are upper bounds on true coverage where symbols did not change.

| June | Live | Tiingo has | WIKI has | Dying | Tiingo has | WIKI has |
|---|---|---|---|---|---|---|
| 2004 | 6,346 | 47% | 28% | 408 | 5.1% | 1.2% |
| 2006 | 6,248 | 53% | 31% | 485 | 3.9% | 1.6% |
| 2008 | 5,977 | 64% | 35% | 396 | 15.2% | 0.8% |
| 2010 | 5,521 | 72% | 40% | 385 | 23.4% | 1.3% |
| 2012 | 5,264 | 80% | 46% | 327 | 32.1% | 0.3% |
| 2014 | 5,241 | 87% | 50% | 275 | 66.2% | 43.3% |
| 2016 | 5,181 | 94% | 46% | 356 | 87.4% | 47.8% |
| 2018 | 5,090 | 95% | ended | 301 | 95.7% | ended |
| 2020 | 5,169 | 95% | ended | 151 | 84.1% | ended |

The HF set scores only 67% to 81% (live) and 57% to 80% (dying) here. Test A says this is mostly a naming effect, not missing stocks: the master stores the **last** symbol, the set stores the symbol **of the day**.
Test A avoids this. It also shows the size of the symbol-mapping job.

**What a survivors-only source loses (`master.py`):** share of common stocks live in June that are no longer listed today:
2004 73%, 2006 70%, 2008 66%, 2010 62%, 2012 57%, 2014 53%, 2016 47%, 2018 40%, 2020 34%.

---

## 4. Other free sources

| Source | Dates | Delisted names | Prices | Licence | Verdict | Status |
|---|---|---|---|---|---|---|
| Quandl WIKI on Kaggle (`marketneutral/quandl-wiki-prices-us-equites`) | to 2018-03-27 | 3,199 tickers. **None ends before 2014-04-01.** Absent: LEH, WB, BSC, CFC, DNA, WYE, JAVA, HNZ, CC. Present: EMC, DELL, YHOO, SIAL; WM is Waste Management. S&P 500 members with a WIKI symbol: 360 of 500 (2004), 427 (2008), 484 (2012) | Unadjusted and adjusted, dividends, splits | "Unknown"; description says public domain | Not survivor-free. No login needed (463 MB zip) | CONFIRMED (whole file scanned, only dates kept) |
| Nasdaq Data Link WIKI API | - | - | - | - | Needs an API key | CONFIRMED |
| DoltHub `post-no-preference/stocks`, copy at HF `siddharthmb/stocks-ohlcv` | 2011-01-03 on | 3,844 symbols on 2011-01-03 (HF minute set: about 8,000). 0 of 16 known names that were later delisted or renamed present on five days 2011-2016; 5 on 2018-03-22 | Not checked | None shown | Survivors only before about 2018 | CONFIRMED; that it is DoltHub data is inferred from the column `act_symbol` |
| HF `AYUSHKHAIRE/all-stock-market-data-daily-updates` | 2010 on (AAPL) | No LEH, BSC, CFC, WYE, EMC, HNZ, YHOO, SIAL | Split-adjusted | CC0 as stated | Survivors only | CONFIRMED |
| HF `younginpiniti/us-stocks-daily-all` and a copy | not checked | not checked | - | None shown | Not opened; no date in the file names, so 2021+ rows are likely | UNCONFIRMED |
| HF `paperswithbacktest/Stocks-Daily-Price` | 1962 on | unknown | - | "other" | Gated, needs login | CONFIRMED |
| **HF `J0eywang/CRSP`; Kaggle `meliodaz/daily-crsp-df`, `crsp-with-mkt-ret-68-24`** | - | - | - | The first says "only for people with WRDS access" | **Looks like restricted CRSP data. Not opened. Do not use** | Notice CONFIRMED for the first; Kaggle copies judged by title only |
| Stooq | - | - | - | - | Browser check on every page. I stopped, as the rules require | CONFIRMED (blocked) |
| Alpha Vantage listing status | - | Demo file: 434 delisted rows to 2014-07; only 8 before 2008. Has DNA and HNZ, not LEH, WB, WYE, JAVA | list only | needs key | Too thin. DNA's end date is 2010-04-05 (master: 2009-03-26) | CONFIRMED |
| Tiingo free tier | 30+ years claimed | See test B. No LEH, BSC, CFC, WYE, CCTYQ | - | Internal use | 500 symbols a month; poor before 2014 | CONFIRMED |
| Kaggle `finzdata/us-stocks-2008-2009-with-delisted-companies` | 2008-2009 | 100 stocks, 50 dead | - | CC BY-NC-SA | Too small; could serve as a cross-check | Page read only |
| Kaggle `tsaustin/us-historical-stock-prices-with-earnings-data` | 20 years, updated 2021-06 | unknown | with earnings dates and estimated EPS | Unknown | Contains 2021 rows. **Not opened.** Perhaps useful to whoever handles earnings dates | Page read only |
| CMU (Pavlo) | 1970-2006 | collected in 2007 | unadjusted | none | Server gave no reply | Page read; file UNCONFIRMED |
| Zenodo | - | - | - | - | Six searches, nothing suitable. HF Data Library now starts 2022 and is paused | CONFIRMED |
| GitHub | - | - | - | - | Nine repository searches, no usable price or membership set. The search is narrow | CONFIRMED (search only) |
| Harvard Dataverse | - | - | - | - | API returned 403 | not checked |

### QuantConnect cloud: a free and properly licensed route, with strings
- US stocks from AlgoSeek since January 1998, about 27,500 securities, delisted included, with a security master for splits, dividends, symbol changes and delistings. Cloud price: "Free". CONFIRMED (dataset pages; coverage is their claim).
- Needs an account and a **one-time USD 1 charge**. That gives credit for 40 backtests or notebook sessions. CONFIRMED (tier page).
- **No export of data, not even samples or via logs.** Only code and summary results may leave. An AI agent using the account is bound by the same rule. CONFIRMED (terms, section 2.6).
- The study would have to be written and run on their site, with the end date fixed at 2020-12-31. I opened no account.

---

## 5. Free lists of what was listed when

1. **Nasdaq Trader symbol directories in the Wayback Machine.** CONFIRMED, 30 files saved in `D/wayback/`, full index in `cdx_symdir.txt`.
   Symbol, security name, exchange, and (by file) ETF and test flags.
   - Nasdaq: `nasdaq.txt` and `mrktsym.txt` 2001-2008, `nasdaqlisted.txt` 2008-2026.
   - NYSE and AMEX: `cqssym.txt` 2002-2008, `otherlisted.txt` 2008-2011, 2013, 2017 on. `nasdaqtraded.txt` (all exchanges) 2014, 2015, 2018 on.
   - Holes for NYSE/AMEX: 2012 and 2016. No file for Nasdaq in 2010.
2. **Sharadar security master**, free with the published sample key, no account. CONFIRMED.
   Saved as `D/vendor/shar_tickers_stocks.csv`. Common stocks live in June: 6,369 (2004), 5,982 (2008), 5,261 (2012), 5,191 (2016), 5,201 (2020).
   Personal-use terms apply. It is a snapshot of today: exchange, category and "is delisted" are current values, **so do not use them as inputs to a rule.**
   Completeness check against the Nasdaq directories: 73% to 81% match by symbol and date, 84% to 87% by symbol or name. The rest I looked at are mostly renamed companies (Arkansas Best, Autobytel, Acxiom), so the unmatched 13% to 16% is mostly renames. The true gap is not measured.
   Vendor's own claim: "99% free of survivorship bias" (UNCONFIRMED).
3. **Joining directory symbols to the master (and so to the CIK) by symbol and date alone:** 62% in 2004, 76% in 2011, 82% in 2020 (`join.py`). The rest needs name matching.
4. **Index membership**
   - S&P 500: already held by the lead (`intervals.csv`).
   - S&P 400: Wikipedia list history starts 2010-12-31. S&P 600: starts 2018-08-27. CONFIRMED (Wikipedia API). Nothing free found for 2004-2010.
   - Russell 3000: Wayback copies of the iShares IWV holdings file dated 2015-05-01 and 2019-04-13 only (before 2021). Direct dated downloads from iShares returned a web page, not a file.
   - Norgate Platinum sells the full histories (below).
   - **A market-wide test does not need index membership.** Use the directories plus a price and dollar-volume filter known on the day.

---

## 6. Paid sources (prices read on 2026-12-28)

| Vendor | Price | History | Delisted | Actions / delisting returns | Permanent ID | Licence and export | Status |
|---|---|---|---|---|---|---|---|
| **Sharadar Prices** (direct) | Full history **USD 39/month** or 299/year; 5 years 9/month; 10 years 19/month. With fundamentals: 69/month or 499/year | Dec 1997 | Yes; about 15,000 dead stocks in the master | Splits, dividends, spin-offs, delisting reasons, merger cash and stock paid (vendor estimates 99% coverage). No ready-made delisting return. Some names run on after delisting (Lehman to 2008-10-15) | permaticker, CIK, CUSIP, FIGI | Individuals only. Bulk CSV. Delete within 30 days of ending unless a year was paid. **A hosted AI service may see limited excerpts only** | CONFIRMED (site, terms) |
| **Norgate Platinum** | USD 346.50 for 6 months, 630 for 12 | 1990 | Yes, in Platinum and Diamond only (25,222 dead names since 1950, as of Sep 2022) | Adjusted data; no delisting returns seen | assetid | **Also has S&P 400/500/600/1500 and Russell membership from the 1990s or earlier.** Windows software plus Python. Access ends when it lapses (search result) | Prices, membership CONFIRMED; lapse rule UNCONFIRMED |
| EODHD | USD 19.99/month or 199/year | "30+ years" | Yes, but **for stocks delisted before 2018 prices only: no splits or dividends** | Weak before 2018 | ISIN sometimes | Personal plan, 100,000 calls a day | CONFIRMED; how many dead names exist before 2010 is unknown |
| MarketParquet | USD 79 once | 2000 | **Own page: nobody who stopped trading before 2007; "fuller coverage from 2012"** | Split-adjusted only, no dividends | none seen | Perpetual, personal | CONFIRMED. **Fails for 2004-2011** |
| FirstRate Data | USD 299-399 (third-party pages) | Jan 2000 | 7,000+, but "not the complete universe", worse further back | Split and dividend files | none; symbol changes incomplete before 2022 | Perpetual | Coverage CONFIRMED (own FAQ); price UNCONFIRMED |
| FinzData | 20 years USD 480, 25 years USD 575, once, plus 19.95/month updates; security master 299 | 2000 | "Every US stock, delisted names included" | In the security master | yes, separate product | Personal | Prices CONFIRMED; coverage UNCONFIRMED |
| Massive (Polygon) | Advanced USD 199/month for all history; cheaper plans 5 or 10 years | 2003-09-10 | Kept, marked inactive | Splits and dividends (UNCONFIRMED) | not checked | Individual use | History, price, delisted CONFIRMED |
| Tiingo Power | USD 30/month | 30+ years | Poor before 2014 (test B) | Yes (UNCONFIRMED) | none seen | Internal use | CONFIRMED |
| Databento | Usage-based; USD 199/month plan; USD 125 credit | US stocks from 2018-05-01 | - | - | - | - | Start date from a search result. Too short either way |
| Algoseek | listed products from USD 1,500/month | 2007 | Yes | Yes | ASID | Institutional | CONFIRMED (pricing page); beyond the budget |
| QuantConnect local copy | Daily file 100 QCC (USD 1) per ticker; security master USD 600/year | 1998 | Yes | Yes | yes | Local use only | CONFIRMED; expensive for the whole market |
| CRSP | No price for individuals found | 1925 | Yes, best | **Only source here with true delisting returns** | PERMNO | Sold to institutions; its page points individuals elsewhere | UNCONFIRMED (search excerpt; page now redirects to Morningstar) |

---

## 7. Recommendation

- **First choice: ask the user for USD 39.** One month of Sharadar Prices, full history. By its own documents it closes the gap for 2004-2020 and removes four jobs
  the free file needs (official closes, splits, dividends, symbol mapping). I have not seen its prices, so check LEH, WB and RF first. At USD 299 a year the raw data may be kept, which matters if results must be reproduced later.
  - Holdout rule: the full bulk file contains 2021+ rows. Request with `to=2020-12-31`, or drop those rows while unpacking, before any file is written.
  - Price filters: Sharadar's open, high, low and close are split-adjusted to today, the same leak as Yahoo's. Use `closeunadj` for any price level or share count. Skip `closeadj` and the `metrics` table (latest price, 52-week range).
  - AI rule: scripts may process the file on this PC. Do not paste tables, whole price histories or bulk files into an AI chat.
- **If nothing may be spent:** (a) QuantConnect cloud, licensed, but needs an account and USD 1, and the work stays on their site;
  or (b) the Hugging Face minute set, technically ready, only if the user accepts the unclear rights.
- **Do not** run the market-wide test on Yahoo, Tiingo, WIKI or DoltHub data and call it market-wide. For 2004-2012 they miss most companies that later died.
- **Warning for the lead's Yahoo files:** Yahoo prices are divided by all later splits and many spin-offs, including those after 2020. A rule such as "price above USD 5"
  or "USD 1,280 buys N shares" applied to those prices uses future information. Use unadjusted prices for such filters.

---

## 8. Holdout and safety log

- No single-stock price or return dated 2021 or later was printed or stored, as far as I can tell. HF files from 2021 on are refused by name; `dolt_days.py` drops later rows.
- **Weak guard, no harm seen:** `peek_csv.py` looks for a date text, so it does not protect against epoch time stamps. I used it on one such file (AYUSHKHAIRE AAPL, first 6,000 bytes). The rows shown were from 2010.
- **Nasdaq-100 products (rule 4):** my first version of `daily.py` had no ban list, so three sample files held daily bars of ONEQ, PSQ, QQQX (2008-09), QID (2014-06) and PSQ, QQEW, QQQX (2019-03).
  QQQ, QQQQ, TQQQ and SQQQ were not in them. None was printed or used. I rewrote the files without them and put the ban list in `daily.py`.
  `D/hf_ticks/` and the vendor lists still name such products, with bar counts or dates only.
- Things from after 2020 that I did see, none of them a price or a return:
  - Listing status and last price **dates** up to 2026 in the Sharadar and Tiingo lists.
  - Yahoo price scale factors, which include splits after 2020 (for example NFLX, ORLY) and possibly spin-off ratios after 2020 (for example DTE, LH, WDC).
  - Two spin-off factors on MarketParquet's method page (DD 0.418, FDX 0.8058).
- `vs_yahoo.py` stopped once on its date guard. Cause: tickers with no Yahoo rows in that month. I checked all 578 files present at the time: latest bar 2020-12-31.
- Five pages fetched from iShares turned out to be current product pages. I saw only their opening lines of code and deleted them.
- No request to sec.gov or Yahoo. No account opened, nothing bought, no browser check bypassed. A few small temporary files in `/tmp` were deleted.
- Volume read: HF about 0.3 GB, streamed and not kept; WIKI 60 MB and then the whole 463 MB file once, streamed, only ticker and dates kept. That second read is larger than a "small sample"; the data end in March 2018. On disk: 29 MB.

## 9. Not checked

- Small-company price quality in the HF set, and split detection for dead companies.
- Why single opens and closes differ by over 5% from Yahoo in 2008-09, case by case.
- Whether Sharadar's prices are right. I saw its lists and documents, not its prices.
- Stooq content. Harvard Dataverse. Kaggle search was by keyword only.
- How many dead stocks EODHD, FinzData and Massive really hold before 2010 (needs an account).
- HF trading-day completeness outside March and October.
- Whether using the HF copy privately is lawful in Hong Kong. That is a legal question.

## 10. Files

- Scripts: `remote.py`, `daily.py`, `tickers_by_month.py`, `map_groups.py`, `coverage.py`, `gap.py`, `master.py`, `master_check.py`, `join.py`, `vs_yahoo.py`, `checks.py`, `wiki_sample.py`, `dolt_days.py`, `peek_csv.py`, `show.py`, `t1.py`
- Data: `D/hf_ticks/` (symbols by month), `D/hf_daily/part_*.parquet` (four sample months), `D/wayback/` (directories), `D/vendor/shar_tickers_stocks.csv` (security master), `D/misc/tiingo_supported.zip`, `D/misc/wiki_dates.csv`, `D/coverage_missing.csv`

### Main sources
https://huggingface.co/datasets/mito0o852/OHLCV-1m ·
https://finnhub.io/terms-of-service ·
https://sharadar.com/subscribe · https://sharadar.com/terms · https://sharadar.com/prices · https://sharadar.com/docs/faqs · https://sharadar.com/blog/posts/free-tickers-table ·
https://norgatedata.com/stockmarketpackages.php · https://norgatedata.com/data-content-tables.php · https://norgatedata.com/data-package-faq.php ·
https://eodhd.com/pricing · https://eodhd.com/financial-apis/delisted-stock-companies-data ·
https://marketparquet.com/data/stocks/delisted · https://marketparquet.com/pricing · https://firstratedata.com/about/FAQ · https://finzdata.com/shop ·
https://massive.com/pricing · https://massive.com/docs/flat-files/stocks/day-aggregates · https://www.tiingo.com/about/pricing · https://databento.com/pricing · https://algoseek.com/pricing/ ·
https://www.quantconnect.com/data/algoseek-us-equities · https://www.quantconnect.com/docs/v2/cloud-platform/organizations/tier-features · https://www.quantconnect.com/terms/ ·
https://www.kaggle.com/datasets/marketneutral/quandl-wiki-prices-us-equites
