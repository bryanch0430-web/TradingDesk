# V_engine: independent re-check of B1 (engine), B2 (universe) and B3 (statistics)

Written 2026-12-28. Research only. W = `C:/Users/Bryan/Documents/S3-event-research/.claude/worktrees/pead`.
CONFIRMED = I ran my own code or read the primary source. UNCONFIRMED = second-hand, inferred, or not checkable here.
All prices I used stop at 2020-12-31. I did not run `holdout.py`, `stocks.build()` or `registry.py`, and I sent nothing to Yahoo or sec.gov. SEC facts below come from files already on disk.

## 1. Answer

1. **The three audits are mostly right.** Of 55 findings: 38 UPHELD, 16 PARTLY, 0 REFUTED, 1 COULD_NOT_CHECK. No past verdict changes to a pass.
2. **The present code and stock panel cannot test PEAD.** The blocking faults are confirmed: the engine books 0 for a price move across a missing day and never books a delisting loss; about half of the index is missing in 2000-2007; 13 member spans hold another company's prices.
3. **I found eight things the three agents missed or understated** (section 3). Four matter most for PEAD:
   - Joining earnings to prices by today's ticker and SEC number (CIK) gives wrong or no filings for XOM, SYY, APA, BLK, NAVI, MRK, and for the first part of 25 other spans.
   - EPS as filed and the price files use different share counts. Any price-scaled surprise is wrong by the split factor.
   - Before about 2006, the file's opening price is the previous close on 11% to 17% of days, against about 3% from 2008. "Buy at the next open" is doubtful there.
   - When stocks tie in a ranking, the sort routine picks them in an arbitrary order that depends on the processor. The same code and data give S05 a validation CAGR of 0.24% or 5.12%.
4. **Power is low even in the best case.** With 5 positions and six years, only an edge of about 12% to 14% a year (2.3% to 2.8% per 50-day trade) is found 80% of the time.

## 2. Verdicts

UPHELD means CONFIRMED by my own run or by the primary source. In a PARTLY row, the text says which part is CONFIRMED and which is wrong or UNCONFIRMED.

### B1_engine

| Id | Verdict | What I did and what I found |
|---|---|---|
| B1-01 | UPHELD | My own share-count simulator against `engine.sim` on 23 main fund rules: largest daily gap 7.8e-16 |
| B1-02 | UPHELD | Hand case: expected -256.00 USD, engine 0.00. A 5 USD dividend on the first day back: expected +44.80, engine 0.00 |
| B1-03 | UPHELD | Hand case: with an exit rule the engine sells at the last price on a day without a price; without one, exposure stays 1.00 and no trade is recorded. All 578 stock files have a valid bar on 2020-12-31 |
| B1-04 | UPHELD | Hand cases: 512 USD loss avoided by an impossible sale; planned entry day 3, actual entry day 9 |
| B1-05 | UPHELD | Exposure 1.001 instead of 0.200. Largest past fund exposure 1.117. No band or 5% rule in `RESEARCH_PLAN.md`. E02 discovery t 2.17 -> 1.95. The 1.95 exposure limit is a theoretical ceiling, not something seen |
| B1-06 | UPHELD | The code buys fractions at any price. I did not rerun the yearly sizes. See new finding 8 on fractional orders |
| B1-07 | UPHELD | Independent proof without outside prices: Amazon's 2019 EPS as filed is 23.01 and the file price on the filing day is 100.44, a P/E of 4.4. The file lists no split after 1999 |
| B1-08 | UPHELD | `engine.py:12`; 1 bp per side = 0.256 USD per round trip on 1,280 |
| B1-09 | PARTLY | Code and arithmetic are right (gap 1.13 USD at a 3 USD share, Tiered break-even about 41 USD). The fee rates are second-hand: IBKR's page gave 403 to me too. The 0.003 venue fee is B1's assumption |
| B1-10 | UPHELD | 126 of 145 validation rows change their trade count on cut data; largest share per round 4 row 8.8% |
| B1-11 | UPHELD | I reran funds with no band, T-bill interest on idle cash, and true zero cost. Discovery gates move (E02, E03, E06, E08, E13, G04); no validation gate changes |
| B1-12 | UPHELD | I scrambled all prices after 2012-06-15: earlier signals of all 24 rules did not change. 290 stored rows reproduce on cut data to 9.1e-15 |
| B1-13 | UPHELD | My fixed-dollar account: median change in t 0.05, maximum 0.28 (B1: 0.04 and 0.21). E06 with real compounding: 1.16 -> 2.27 in discovery, -0.38 in validation |
| B1-14 | PARTLY | CONFIRMED only when every candidate ties (300 equal scores give columns 0-4). With partial ties, the normal case, `np.argsort` uses an unstable sort: 57 names tied in the best decile gave columns 23, 34, 36, 42, 497, not the first five. With AVX2 routines switched off it gave 76, 125, 235, 239, 390. So the order is arbitrary, not alphabetical. It already affects S05 (new finding 4) |
| B1-15 | PARTLY | Code facts, the first-day drawdown gap and both FINRA rates are confirmed. I did not rerun the three yearly sizes (interest, dividends, order size) |
| B1-16 | PARTLY | CONFIRMED: alpha t equals statsmodels to 1e-15; Sharpe, Sortino, CAGR and profit factor equal my own versions on 10 cells. Exception: maximum drawdown leaves out a loss on the first day (10% loss shown as 0%), as B1-15 itself says |
| B1-17 | PARTLY | CONFIRMED: S05 validation 4.48% stored, 0.2% rerun. The list of 16 is wrong for 2000-2020: DAY and XYZ are not needed; BALL, BNY, CTRA, SW, SKYD and VMRK are missing from it. The S05 gap lies inside the range that tie order alone produces (new finding 4). Its true cause is UNCONFIRMED |
| B1-18 | UPHELD | cp950 error reproduced on `intervals.csv` and `round1.json`; `data/research/raw` is empty |

### B2_universe

| Id | Verdict | What I did and what I found |
|---|---|---|
| F1 | UPHELD | SEC former names on disk confirm the names B2 had from memory: MNST was Hansen Natural (to 2011-12), PLD was AMB Property (to 2011-06), CNC is Centene. They also confirm BIIB = IDEC, CB = ACE, JCI = Tyco, IR = Gardner Denver, DD = DowDuPont, T = SBC, JPM = Chase. I compared 549 of 554 used spans and found no 14th wrong span |
| F2 | PARTLY | CONFIRMED: the 17 were never requested. The count is too low: WBD (for DISCA) and WTW (for WLTW) belong on the list. That makes 19 symbols, 27 spans, 69,787 member-days, 7.3 names a day in 2000 and 19.0 in 2020 |
| F3 | PARTLY | CONFIRMED: the 31 spans and 46,627 days. "Most renames" is wrong: of 135 renames since 2000, 79 fail the first-word rule and MAN covers 22 of those. That leaves 57 missed, or at most 64 with the 7 I could not judge (42% to 47%). Four more spans have their right prices on disk under another member: DOW->DD 4,445 days, SBC->T 1,487, FSR->USB 290, CMB->JPM 252 |
| F4 | UPHELD | My own panel gives the same code coverage in every year (43.4% in 2000 to 87.0% in 2020). "Right company" is 0 to 0.6 points lower, as the F1 spans imply |
| F5 | UPHELD | 279 "acquired" exits: 6 have prices, 5 of them another company's, so only Goodyear is left. 66 size drop-outs: mean -39.1%, median -40.3% (B2: -37.6 and -38.8) |
| F6 | PARTLY | 62 of 505 is right. "44 cannot be repaired" is up to 3 too high: WLTW->WTW is only a ticker change, and DISCA->WBD and HFC->DINO may be recoverable |
| F7 | PARTLY | Panel side CONFIRMED. Against the index I get +2.9 (2000-2014) and +0.5 (2015-2020) for the code version, +2.7 and +0.9 like for like. Index side UNCONFIRMED: two vendor pages agree within 0.1 points except 2012 (17.2 against 16.7), but both are fund estimates, 2000-2003 is backed out of one blog figure, and I did not see S&P's own table. The fee cut to 0.20% was on 2017-06-30, not 2018, which changes little |
| F8 | UPHELD, stronger | On my panel S04 makes 13.9% a year in 2000-2014. Without the wrong MNST span it makes 7.8%, and t against equal weight falls from 0.91 to -0.07 |
| F9 | UPHELD | All 17 days reproduce. FIS is dated 2008-07-03. 56 member days have a dividend above 5% |
| F10 | PARTLY | CONFIRMED: splits, volume, missing bars and high/low checks are clean. Not supported: "the bars that exist are usable", because opening prices before about 2006 are doubtful (new finding 3). Moves above 45%: B2 lists 43 on price only, I get 41 (2 unexplained). The code's own total-return count is 36 (2008: 17) |
| F11 | UPHELD | Same result in my own hand case |
| F12 | UPHELD, with a precision | Run in this folder today, `fetch_stocks.py` would skip existing and known-missing symbols and download 121 tickers with 2021+ data. It would not overwrite the development files. In a fresh folder it would download all |
| F13 | UPHELD | 50 to 66 of 443, depending on the definition. It is a lower limit, because some split-adjusted closes still land on whole cents |
| F14 | UPHELD | Own parser: 546 changes, 515 within 3 days, 356 exact |
| F15 | UPHELD | 56 unused files outside REUSED and WEN; two of them (BBT, GAP) overlap a member span, which leaves 54 |
| F16 | UPHELD | cp950 error reproduced; 578 + 496 = 1,074; the retry loop in `fetch_dev.py` ends without a record |

### B3_stats

| Id | Verdict | What I did and what I found |
|---|---|---|
| S1 | UPHELD | Own loop and statsmodels: gaps of 1e-16 and 1e-15 |
| S2 | UPHELD | 290 rows, not only the main ones, agree to 9.1e-15 |
| S3 | PARTLY | Right when events share no theme (5.1% at lag 10). With a mild shared factor I get 6.4% at lag 10 and 6.6% at lag 21, simulation error 0.8. B3's own design run gives 7.3%, which the claim leaves out. Its placebo test uses one shared history, so 4.5% is not proof |
| S4 | UPHELD | Independent histories: 27.9% two-sided and 17.9% one-sided (B3: 24.8 and 16.8). I did not rerun the clustered versions |
| S5 | UPHELD | 45 of 2,989 trades, in 21 of 24 rules |
| S6 | PARTLY | CONFIRMED: the code exposes all 73 rows. But not every row must hold a 2021+ exit. In my rerun on the development panel, 69 of 73 settings hold something on 2020-12-31 and four S02 settings hold nothing. Round 4's own panel is not here, so its exact number is UNCONFIRMED. Blank all 73 anyway |
| S7 | UPHELD | On an isolated copy: any text opens it, twice; under `-O` it opens with no text at all |
| S8 | UPHELD | Same precision as F12: 121 tickers in this folder. `fetch.py` would also fill the empty fund folder with data to 2026 |
| S9 | UPHELD | Checked on all 89 fund and all 578 stock files: nothing after 2020-12-31, only 5 meta fields |
| S10 | UPHELD | 73 = 37+24+12; 55; 240 cells, 220 without totals; 945 registry rows |
| S11 | UPHELD | 52 is written in the December report, 57 only in the plan |
| S12 | PARTLY | 8 settings of S01 are inside the 55. It is 10 only when the double-cost and delay stress runs are counted, which B3 elsewhere says are not trials |
| S13 | UPHELD | `holdout.py:28` runs all ten funds |
| S14 | UPHELD | Own shift test with the project's own `test()`: spread of t 0.59 at 1 day and 0.27 at 20 days instead of 1 (B3: 0.67 and 0.27). I did not rerun single codes or the 2-of-27 count |
| S15 | PARTLY | 231 + 417 = 648 is the sum of BULL and BEAR counts. Days with both are counted twice; distinct fund-days are 194 + 351 = 545 |
| S16 | UPHELD | SPY 1.61, 1.92, and 1.91 in the stored fund holdout file |
| S17 | PARTLY | CONFIRMED: power is low. The size depends on the pool. Members only: 12% a year for 5 positions (2.3% per 50-day trade), 6% for 20. All downloaded names, member or not: 13% and 7%. B3 has 14% and 7%. I cannot explain the rest of the gap. Use 12% to 14% |
| S18 | UPHELD | Commit and log times checked in git |
| S19 | UPHELD | Own parser: 45 agree, 3 differ (E03, E04, E05); 54 of 54 in the round 4 table |
| S20 | PARTLY | The values were not saved, but they can be checked roughly: the stored Sharpe values with a luck level of 1.04 and six years give 0.021 and 0.012, which match 0.02 and 0.01. That 338 trials is too strict is a judgement |
| S21 | COULD_NOT_CHECK | On purpose. Opening the file would repeat the sighting. The file name exists on that branch |

## 3. New findings

1. **Today's ticker often points to the wrong SEC company (CONFIRMED on local SEC files).**
   - XOM, SYY, APA, BLK and NAVI now belong to new holding companies. The old companies (for example Exxon Mobil, CIK 34088) have no ticker in `companies.parquet`, so a ticker join returns no earnings at all.
   - MRK points to CIK 310158, which was Schering-Plough until November 2009. The price file is old Merck, whose filings are under CIK 64978. That is 1,304 sessions of wrong earnings from September 2004.
   - In all, 30 used spans (58,574 of 1,418,285 member-days after 2004-09) have no filing record, or their first 10-Q or 10-K comes more than 70 sessions late. Others are XRX, DIS, CI, MDT, GOOG, ICE, AVGO, DUK and ORCL. MRK is extra.
   - Fix: join by CIK and date span, not by ticker.
2. **EPS as filed and prices use different share counts (CONFIRMED).** The files are adjusted for later splits; filings are not. P/E from the two sources: Amazon 4.4 (2019), NVIDIA 1.7 (year to January 2020), Apple 3.2 to 5.2 (2015-2019) and 33 after its 2020 split. A surprise divided by price is wrong by the split factor, and splits usually follow a price rise, so the error is probably not random (my inference). Fix: scale by a price and a share count from the same date, or adjust EPS with a full list of splits.
3. **Opening prices are doubtful before about 2006 (frequency CONFIRMED, cause UNCONFIRMED).** Share of member days where open equals the previous close to the cent: 17.1% (2000), 12.4% (2002), 15.8% (2003), 10.9% (2005), 8.0% (2006-07), then 2.6% to 3.0%. On the day after a big-news day, which is the fill day for PEAD, it is 11% to 14% in 2001-2005 and 1.8% in 2015-2020. Yahoo may fill a missing open with the old close. In 2000 and early 2001 prices moved in sixteenths, so part of the excess there is natural; that does not explain 2002-2005. Run a robustness test that enters at the close.
4. **Ties are broken by the computer, not by a rule (CONFIRMED).** `round4.mon` and `strategies.slots` rank with `np.argsort`, whose default sort is not stable.
   - On 162 of 240 month-ends more than 5 stocks sit exactly at the 52-week high (rule S05). The five chosen were the first in the alphabet in only 2 of 162.
   - Same code, data and PC, S05 validation CAGR: 0.24% normally, 5.12% with the AVX2 routines switched off, 2.76% with a stable sort. S04, which has no ties, is identical in all runs.
   - With 25 random orders it runs from -2.1% to 9.9%. The rule still fails in every order.
   - An earnings-surprise rank in deciles would have the same fault. Fix: a registered second sort key, plus `kind='stable'`.
5. **B1 did what B3 says nobody should do.** B1's `a12_round4.py` and its output `W/data/research/agents/B1_engine/a12_round4.out` print the stored round 4 validation trade count and average trade, which include 2021+ exits, next to a rerun on cut data for S01 to S09. See section 4. The lead should delete those columns.
6. **B1's replacement simulator `ref.py` is not ready as it is (CONFIRMED).** B1 recommends it for PEAD. Three edge cases fail: (a) a sale that waits for a price is still done after the rule changed back to "keep"; (b) with one holding and recovery 0, net returns contain NaN; (c) a dividend dated on a day without a bar is lost (17.92 USD expected, 0 booked).
7. **Rename links alone are not enough.** DOW->DD, SBC->T, FSR->USB and CMB->JPM must be added when the 13 wrong spans are removed, or their right prices leave the panel.
8. **Fractional shares and the opening auction may not go together (UNCONFIRMED).** A search extract of IBKR's US help page says "at the opening" orders are not supported for fractional shares. Nothing was found for the Hong Kong entity. The engine assumes both at once.

## 4. Disclosure under protocol rule 3

- **What I saw.** While reading B1's saved outputs I opened `a12_round4.out`. It shows stored round 4 validation average trades and trade counts for S01 to S09 beside values from cut data. These are portfolio averages, not a price or return of one stock, but they contain 2021+ exits.
- **What I did with it.** Before I stopped, I made one rough mental subtraction for one rule (S04). I used it for nothing, and I do not repeat any of the figures here. The difference is also mixed with the different stock lists.
- To map the finding ids I also wrote two small temporary files (`first.py`, `first.txt`: a copy of my own task text) to the session scratchpad, outside my folder.
- I saw no price or return of a single stock dated 2021 or later. The two vendor pages show fund-level returns; I asked only for 2004-2020.

## 5. Where the agents disagreed

| Question | Answer |
|---|---|
| B1: 16 missing symbols. B2: 17 | Neither is complete. For 2000-2020 it is 19: B2's 17 plus WBD and WTW |
| B2 F10: 43 moves above 45%. F12: 36 | Mostly different definitions. The code's own print gives 36; my price-only count is 41 |
| B1 recomputed round 4 trade averages. B3: do not | B3 is right |
| B3 S3: lag 10 is enough. B3 S4: 7.3% false positives | Lag 10 or 21 is acceptable, but not proof near the limit. Keep the second test (block bootstrap) |

## 6. Not checked

- IBKR's own pages for Hong Kong fees and fractional shares (403, not worked around).
- S&P's own yearly equal-weight returns.
- B1's yearly sizes from random prices (whole shares, interest, dividends, order size).
- B3's clustered event tests, single alert codes, and block bootstrap.
- Whether Yahoo has the 19 missing symbols, and with what history.
- Whether 2021+ stock files exist outside this worktree's price folders.
- The identity of 5 used spans with no SEC record under the ticker (APA, BLK, NAVI, SYY, XOM). They look right, but SEC names could not confirm them.

## 7. How to reproduce

`export PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1`, then run `W/.venv/Scripts/python.exe W/research/agents/V_engine/<script>`. Outputs are in `W/data/research/agents/V_engine/v*.out`.

| Script | Checks |
|---|---|
| `v1_engine.py` | B1-02 to 05, 08, 09, 14, 15, F11 |
| `v2_rounds.py`, `v3_counts.py` | B1-01, 10, 11; S2, S5, S9, S10, S12, S16 |
| `v4_panel.py`, `v7_spot.py`, `v9_data.py` | F4, F5, F8, F9, F10, F12, F13 |
| `v5_identity.py`, `v6_identity_time.py` | F1, new finding 1 |
| `v8_links.py`, `v19_links2.py` | F2, F3, F6, B1-17, new finding 7 |
| `v10_mc.py`, `v11_power.py` | S1, S3, S4, S17, new finding 3 |
| `v12_round4.py`, `v15_ties.py`, `v25_ties.py`, `v26_order.py`, `v27_cpu.py` | B1-14, B1-17, F3, F8, new finding 4 |
| `v13_misc.py`, `v18_rest.py` | S7, S19, B1-12, B1-13, F14 |
| `v14_e01.py`, `v16_alerts.py` | S14, S15 |
| `v17_eps.py`, `v22_cik.py` | B1-07, new findings 1 and 2 |
| `v20_ref_ew.py` | F7, new finding 6 |
| `v21_open.py` | S6, S19 |
| `v23_last.py`, `v24_stats.py` | B1-16, F15, S20 |

Web pages, 2026-12-28: [FINRA notice](https://www.finra.org/rules-guidance/notices/information-notice-20260317) (20.60 USD per million), [FINRA fee schedule](https://www.finra.org/rules-guidance/rule-filings/sr-finra-2024-019/fee-adjustment-schedule), [First Trust blog](https://www.ftportfolios.com/blogs/MarketBlog/2012/1/12/worth-the-weight) (65.1%), [chartrow](https://chartrow.com/sp500-equal-weight/returns), [alphacubator](https://www.alphacubator.com/analysis/RSP), [RSP fee cut](https://globenewswire.com/news-release/2017/06/29/1031986/0/en/Guggenheim-Halves-Fees-on-S-P-500-Equal-Weight-ETF-to-0-20.html) (search extract), [IBKR fractional FAQ](https://www.interactivebrokers.com/support/faq/content/order-types-use-fractional-shares-92012440) (search extract).
