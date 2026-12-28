# A2: earnings dates, actual EPS and estimates from vendors other than the SEC

All checks were made on 2026-12-28. No stock price or return was read. No account was opened and nothing was bought.

Labels:
- CONFIRMED: I ran the code or read the vendor's own page or file.
- CONFIRMED (fetch): the vendor's own page, read through a summarising fetch tool, not word for word.
- UNCONFIRMED: seen only in a search summary, on a third-party page, or inferred.

## 1. Answer

No single source passes, so the need splits into three parts.

| Need, 2005-2020 | Best source found | Verdict |
|---|---|---|
| Announcement date and time, including dead companies | ZipLime 8-K table on Hugging Face (free) | Usable. All 14 dead or acquired companies tested are present. |
| Consensus surprise fixed before the release | DoltHub `post-no-preference/earnings` (free) | Usable only for quarters ending from July 2016. |
| Consensus surprise, 2005 to mid-2016 | none credible at a price an individual can see | Cannot be tested credibly with free data. |
| Time-series surprise (SUE: EPS against the same quarter a year earlier) for the full period | Sharadar Fundamentals, full history, USD 39 for one month | Cheapest paid upgrade. It has no analyst estimates. |

- Best free option: ZipLime for dates, plus DoltHub for consensus. That gives about four years of surprises (2016-2020), not sixteen.
- Cheapest paid upgrade for a CONSENSUS surprise over 2005-2020: none verified. Alpha Vantage (USD 49.99 a month) and EODHD (USD 59.99 a month) sell long histories, but neither says the estimates are point-in-time, and their coverage of dead companies is untested or stated to be missing.

## 2. Nasdaq earnings calendar: blocked, and automated use is not allowed

- CONFIRMED: `www.nasdaq.com` and `api.nasdaq.com` accept the connection and then send nothing. Plain curl got 0 bytes in 25 s on each host. WebFetch got no data in 30 s. Other sites answered in under a second. I stopped there and did not imitate a browser.
- CONFIRMED (archived copy of 2026-05-06): `api.nasdaq.com/robots.txt` says `User-agent: *` / `Disallow: /`.
- CONFIRMED (archived copy of 2026-05-06): `www.nasdaq.com/robots.txt` asks for a 30 s crawl delay and disallows `/api/v1/*`.
- CONFIRMED (archived copy of 2026-11-28; terms last updated 2026-05-11): the legal page allows personal, non-commercial use only. It bars any process, "automated or manual", that captures data, and names scraping and data mining.
- NOT TESTABLE because of the block: how far back it goes, its fields, whether dead companies appear, and whether the forecast is overwritten.
- Advice: do not use it, even though many public scripts do.

## 3. What was measured

### 3.1 ZipLime `earnings-calendar` (Hugging Face, Apache-2.0, no account)
Built by a third party from SEC 8-K filings. Script: `zip_and_agreement.py`.

- CONFIRMED: 319,456 rows for 2005-2020. Distinct companies fall from 6,016 (2005) to 4,331 (2020), so companies that disappeared are still in it.
- CONFIRMED: 14 of 14 tested names are present, under the ticker used at the time:

| Company | Rows | First | Last |
|---|---|---|---|
| Lehman | 16 | 2005-03-15 | 2008-09-10 |
| Wachovia | 19 | 2005-01-14 | 2008-10-22 |
| Genentech | 17 | 2005-04-11 | 2009-01-15 |
| Sun Microsystems | 25 | 2005-01-13 | 2009-11-06 |
| Dell | 42 | 2005-02-10 | 2013-08-15 |
| Heinz | 41 | 2005-02-28 | 2013-02-21 |
| Celgene | 73 | 2005-01-27 | 2019-10-31 |
| Allergan plc | 37 | 2013-10-29 | 2020-02-10 |
| Allergan Inc | 44 | 2005-02-07 | 2015-02-06 |
| Merrill Lynch | 17 | 2005-01-25 | 2009-01-20 |
| Bear Stearns | 14 | 2005-03-16 | 2008-04-11 |
| Wyeth | 19 | 2005-01-31 | 2009-07-23 |
| Monsanto | 70 | 2005-01-05 | 2018-04-05 |
| Aetna | 64 | 2005-02-10 | 2018-10-30 |

Limits:
- The time is when the SEC accepted the 8-K, not when the press release came out. It should not be early, but it can be a session late. Allergan Inc shows 34 of 44 filings during market hours, and Bear Stearns 10 of 14 after the close, which looks like late filing. Entering at the next session is safe against look-ahead, but part of the reaction may already be over.
- Some companies have more than four rows a year (Celgene 73 in 15 years), so extra 8-Ks need filtering.
- The card says EPS figures start in 2009, come from the later 10-Q or 10-K (median 4 days after), and that `sue` is present in 45.3% of paired rows. It has no analyst estimates.
- I did not audit it against SEC originals.

### 3.2 DoltHub `post-no-preference/earnings` (free, no account for the SQL API)
Script: `dolt_probe.py`; raw replies in the data folder under `dolt/`.

- CONFIRMED: `eps_history` (reported, estimate) starts at period end 2016-07-31.

| Period-end year | Rows | Symbols |
|---|---|---|
| 2016 | 6,157 | 3,814 |
| 2017 | 16,347 | 4,274 |
| 2018 | 16,735 | 4,486 |
| 2019 | 16,918 | 4,628 |
| 2020 | 18,279 | 4,971 |

- CONFIRMED: it keeps companies whose rows end between 2018 and 2020 because they were acquired. Aetna, Allergan, Anadarko, CA, Celgene, Express Scripts, E*Trade, Monsanto, Red Hat, Raytheon, Tiffany and Time Warner are all present (Tiffany's last period is October 2020).
- CONFIRMED: `eps_estimate` holds dated consensus snapshots from 2017-10-26. The two dates looked up (2018-07-01 and 2018-07-15) are Sundays.
- Point-in-time test: the stored estimate equals the snapshot from before the release in 3 of 3 cases, all for the June 2018 quarter (IBM 3.03, MSFT 1.07, CELG 2.10). This is consistent with no later overwriting. It is a small test. The commit log did not load, so the snapshot dates rest on the `date` column alone.
- CONFIRMED: `earnings_calendar` starts 2020-01-22, so earlier rows have no announcement date. They must be joined to ZipLime by ticker and period.
- UNCONFIRMED: the original source of the numbers, and the licence.
- Several larger queries timed out at 50 s.

### 3.3 Alpha Vantage `EARNINGS` (published demo key, IBM only)
- CONFIRMED: fields are fiscal period end, report date, reported EPS, estimated EPS, surprise, surprise % and `reportTime` (pre-market or post-market). IBM starts 1996-04-17 with an estimate.
- CONFIRMED: `LISTING_STATUS` for 2014-07-10 lists only 428 delisted stocks, with just 9 delisted before 2009. Merrill, Genentech and Heinz are there. Lehman, Wachovia, Bear Stearns, Sun, Wyeth and Dell are not.
- Rough estimate: of 2,966 companies that stopped filing earnings 8-Ks before April 2014, about 10% have a symbol in that list (`av_delisted_gap.py`). The group includes companies that merely stopped filing, so treat 10% as approximate.
- UNCONFIRMED: whether `EARNINGS` answers for a dead ticker, and whether estimates are point-in-time. The documentation does not say.
- CONFIRMED (fetch): free key 25 requests a day; paid from USD 49.99 a month. Any key needs a sign-up.

### 3.4 EODHD earnings calendar (published demo key, AAPL and MSFT only)
- CONFIRMED: AAPL starts 1994-10-17 and MSFT 1996-04-18, with actual, estimate and a before/after-market flag. The flag is blank for 20 of 105 AAPL rows and 15 of 99 MSFT rows. Ten AAPL rows have no estimate.
- CONFIRMED (fetch): for companies delisted before 2018 only end-of-day prices are listed, so earnings for Lehman, Wachovia and similar names should be assumed missing.
- CONFIRMED (fetch): USD 59.99 a month for the plan with fundamentals and calendar.

### 3.5 Do the vendors agree?
- CONFIRMED: Alpha Vantage (IBM) and EODHD (MSFT, AAPL) report dates equal the 8-K date in 192 of 192 quarters, 2005-2020.
- CONFIRMED: before/after-market flags agree with the 8-K session in all but two of the 192 (one IBM, one MSFT).
- CONFIRMED: in the `sovai` dataset (54,251 rows, 2017-2020), 76.9% have an 8-K within five days. Of those, 92.3% fall on the same day, and 4.6% of vendor dates are one day before the 8-K.
- Surprise size differs between vendors. For IBM the median gap is 0.01 against a median surprise of 0.03-0.04, and in 1 of 16 quarters one vendor shows zero and the other a beat.
- These surprise checks cover three very large companies only. They say nothing about small or dead companies.

### 3.6 Trap: split-adjusted, rounded EPS
- CONFIRMED: Apple reported USD 1.76 a share on 2008-01-22 (Apple press release). Divided by the later 28-for-1 splits this is 0.0629. EODHD stores actual 0.06 and estimate 0.06, so the surprise is recorded as exactly zero. One stored cent equals USD 0.28 of the original EPS.
- From 2009 to 2014 the error for Apple is smaller: median USD 0.015, maximum USD 0.03 of original EPS (18 quarters).
- A count of zero surprises does not prove a general problem: AAPL has 8 of 38 and MSFT, with no later split, has 7 of 38.
- The effect is largest for stocks that later rose and split, so it is linked to future returns. Published work reports the same issue in I/B/E/S (Payne and Thomas 2003; seen as an abstract only, UNCONFIRMED in detail).

## 4. Vendor table, ranked for this project

| Rank | Source | Earliest | Time or flag | Estimates point-in-time? | Dead companies | Individual price | Account | Licence | Label |
|---|---|---|---|---|---|---|---|---|---|
| 1 | ZipLime (Hugging Face) | 2003 (card) | SEC acceptance time | no estimates | yes, 14 of 14 | free | no | Apache-2.0 | CONFIRMED |
| 2 | DoltHub earnings | period end 2016-07 | flag only from 2020 | consistent with yes, 3 of 3 | yes, from 2016 | free | no | not found | CONFIRMED |
| 3 | Sharadar Fundamentals + Events | 1998 | 8-K date, no time | no estimates; as-reported EPS by filing date | yes; claims 99% bias-free | USD 39 a month or 399 a year | yes | personal use | CONFIRMED (fetch) |
| 4 | Alpha Vantage | 1996 (IBM) | pre/post flag | not stated | list very thin; EPS untested | free 25 calls a day; USD 49.99 a month | yes | not read | CONFIRMED for IBM |
| 5 | EODHD | 1994 (AAPL) | flag, some blank | not stated | before 2018: prices only | USD 59.99 a month | yes | not read | CONFIRMED for 2 names |
| 6 | FirstRate Data | 2000 | BMO/AMC/in-hours | says "ahead of the release" | not stated for earnings | one-time price not found | yes | not read | CONFIRMED (fetch) |
| 7 | Massive + Benzinga | 2010-04-30 | time HH:MM:SS | not stated | not checked | USD 99 a month | yes | individual use | CONFIRMED (fetch) |
| 8 | Estimize (QuantConnect) | Jan 2011 | not checked | not stated; crowd forecasts | not stated | USD 75 a month, cloud only | yes | platform | CONFIRMED (fetch) |
| 9 | Finnhub | 2000 (API spec) | not checked | not stated | not checked | free: last 4 quarters; paid about USD 50-200 a month | yes | personal use | depth CONFIRMED, price UNCONFIRMED |
| 10 | Portfolio123 (FactSet) | not found | not checked | users say not before the 2020 switch | claims yes | from about USD 25-35 a month | yes | raw data not exportable | UNCONFIRMED |
| 11 | Financial Modeling Prep | about 30 years claimed | BMO/AMC | not stated | list exists | about USD 22-149 a month | yes | not read | UNCONFIRMED; site returned 403, stopped |
| 12 | Zacks via Intrinio | 20+ years | not checked | "pre-release mean" | not stated | about USD 950 a month plus USD 150 per extra year of history | yes | enterprise | UNCONFIRMED |
| 13 | I/B/E/S (LSEG, WRDS) | 1976; daily point-in-time from 2000 | not checked | yes, in the Point in Time product | not checked | institutional; no individual price seen | yes | institutional | UNCONFIRMED |
| 14 | Compustat Snapshot | 1986-1988, sources differ | not checked | no estimates; values not overwritten | not checked | institutional | yes | institutional | UNCONFIRMED |
| 15 | Wall Street Horizon, RavenPack | 2006 | date and revisions | no estimates seen | not checked | quote only | yes | commercial | UNCONFIRMED |

Even I/B/E/S has been changed after the fact: a 2009 Journal of Finance paper ("Rewriting History") found 1.6% to 21.7% of matched stock-recommendation records differed between downloads (search summary; it covers recommendations, not EPS estimates).

### Free sources to avoid or treat with care
- FinzData 8-K sample (Hugging Face): CONFIRMED survivorship bias. None of 10 dead companies is present, and company counts rise from 1,555 (2005) to 2,861 (2020).
- `sovai/earnings_surprise`: starts December 2016 and lacks Celgene and Monsanto. "WB" in 2017 is not Wachovia, because the ticker was reused.
- `paperswithbacktest/Stocks-Quarterly-Earnings`: 1996-2026, 6,406 symbols, but access must be requested. Its columns match Alpha Vantage's (my inference).
- OpenSourceAP (Chen and Zimmermann), CC-BY-4.0: an academic SUE for the CRSP universe. It is monthly, dated about three months after quarter end, and keyed by `permno` with no ticker, so it cannot be joined to tickers without CRSP. WARNING: the same repository holds return files and an `AnnouncementReturn` column that run past 2020. Do not open those.

## 5. Suggested use
1. Take event dates and sessions from ZipLime. Enter no earlier than its `first_tradeable_session`.
2. If the test must use analyst consensus, limit it to about 2016-2020 and say so. Four years may be too short for a firm conclusion.
3. If the test must cover 2005-2020, define the surprise as SUE before seeing any result. Sharadar as-reported EPS at USD 39 for one month is the cheapest verified route. Its EPS is dated to the 10-Q or 10-K, so the entry date must be the later of the 8-K and that filing, or the small look-ahead must be stated.
4. Before paying Alpha Vantage or EODHD, ask them in writing whether estimates are frozen at the announcement and whether dead tickers return earnings.
5. Never use split-adjusted, rounded EPS without the unadjusted figure.

## 6. Disclosures
- My DoltHub filter used the fiscal period end, so EPS for the December 2020 quarter, announced in January 2021, was displayed for IBM, MSFT and AAPL. The first `sovai` output also showed IBM and AAPL rows dated January 2021. The Alpha Vantage demo files first held later EPS and estimates. These are EPS figures, not prices or returns, but they fall outside the 2005-2020 event window. I removed post-2020 rows from the saved `sovai` and Alpha Vantage samples. The raw DoltHub replies still hold those three December 2020 rows.
- Archived copies were used only for Nasdaq's robots and legal text, never for calendar data.

## 7. Not checked
- Tiingo, Kaggle and Zacks on Nasdaq Data Link: no usable page was read. Three GitHub searches returned nothing, which does not mean nothing exists.
- FirstRate Data: one-time price and dead companies in the earnings table.
- Licence texts of DoltHub, Alpha Vantage, EODHD and FirstRate.
- ZipLime rows against SEC originals (sec.gov is off limits).
- Vendor estimates for small companies before 2017.
- Whether Sharadar's event codes include item 2.02.

## 8. Main URLs
- https://huggingface.co/datasets/ZipLime/earnings-calendar
- https://www.dolthub.com/repositories/post-no-preference/earnings
- https://sharadar.com/subscribe , https://sharadar.com/docs/fundamentals , https://sharadar.com/docs/events
- https://www.alphavantage.co/documentation/ , https://www.alphavantage.co/premium/
- https://eodhd.com/pricing , https://eodhd.com/financial-apis/delisted-stock-companies-data
- https://firstratedata.com/fundamental-data/earnings/
- https://massive.com/partners/benzinga , https://massive.com/docs/rest/partners/benzinga/earnings
- https://www.quantconnect.com/data/extractalpha-estimize
- https://finnhub.io/static/swagger.json
- https://www.apple.com/newsroom/2008/01/22Apple-Reports-First-Quarter-Results/
- https://web.archive.org/web/20260506162952/https://api.nasdaq.com/robots.txt
- https://web.archive.org/web/20261128230807/https://www.nasdaq.com/legal
