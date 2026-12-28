# B3: statistics and holdout-guard audit (2026-12-28)

Paths are relative to `W = C:/Users/Bryan/Documents/S3-event-research/.claude/worktrees/pead`.
Scripts are in `research/agents/B3_stats/`, their saved output in `data/research/agents/B3_stats/out_*.txt`.
All my runs used files that stop at 2020-12-31. `holdout.py`, `registry.py` and `e01_analyse.py` were read, never run or imported.
CONFIRMED = I ran it or read the line. UNCONFIRMED = from memory, or not checkable here.

## 1. Answer
1. **The formulas are right.** `engine.alpha` equals statsmodels' Newey-West to 15 decimals. Sharpe, Sortino, drawdown, CAGR and profit factor match a separate pandas version. I reran the main setting of all 24 ETF strategies: every stored CAGR, Sharpe, alpha, t and drawdown came back.
2. **A 10-day lag is enough for the daily portfolio regression**, even with 40 to 60 day holdings. It is not enough for per-event averages, which need a different test.
3. **There is a real boundary leak, in the per-trade figures only.** A trade is counted by its entry date, so validation averages include sales made in 2021 or later. This also affects single stocks. Portfolio results do not leak.
4. **The holdout lock is a reminder, not a lock.** What really protects the stock holdout now is that I found no 2021+ price files in this worktree. The machine where round 4 ran may still hold them (not checked).
5. **"About 405 trials" adds up, but 57 of them cannot be traced.** The records support 348. A fuller count is about 380 to 440.
6. **The "failed" verdicts of rounds 1 to 4 stand** for the portfolio and stock rules. The alert test (E01) fails on effect size; its t-values are unreliable (section 3).
7. **For PEAD, the main problem will be power, not the t-formula.** With 5 positions, six years of data can only reliably detect an edge of about 14% a year (2.8% per 50-day trade) over an equal-weight benchmark, before any correction for several tests.

## 2. Statistical functions

| Item | Finding | Status |
|---|---|---|
| Newey-West (`engine.py:72-78`) | Bartlett kernel, lag 10, no small-sample correction. Same as statsmodels HAC with `use_correction=False`; largest difference 5.6e-15 on 20 real cells, 4.7e-15 on 200 synthetic series | CONFIRMED, `verify_stats.py` |
| Small-sample correction | Adding n/(n-k) moves t by less than 0.002 | CONFIRMED |
| p-values | Normal distribution, one-sided (`holdout.py:43`). Fine for 1,500 days | CONFIRMED |
| Alpha per year | Daily intercept x 252 (simple, not compounded). Correct, but not comparable with CAGR | CONFIRMED |
| Sharpe, Sortino | Excess over T-bills, x sqrt(252). Match to 2e-4 | CONFIRMED |
| CAGR | 252 / number of days. Within 0.01 points of calendar years | CONFIRMED |
| Drawdown (`engine.py:88`) | The starting capital is not counted as a peak, so a fall from day one is understated by the first day's loss. No effect in the 10 cells tested | CONFIRMED |
| Monthly profit factor (`engine.py:90,94`) | Uses raw monthly returns, not excess returns | CONFIRMED |
| Risk-free | ^IRX / 252, previous day's close, so no look-ahead. ^IRX is a discount yield: at 5% the engine compounds to 5.13% and the true bill return is about 5.23% | CONFIRMED (formula); small |
| `round4.ew` (`round4.py:35-37`) | Regresses on the equal-weight return of yesterday's index members, rebalanced daily, after dividend tax, at no cost. Correct as written. Free daily rebalancing makes it a demanding benchmark, and it shares the missing-company gap | CONFIRMED by reading |
| `round4.one`, `rounds.one` | Compute discovery and validation in the same call and print both (`round4.py:38-42`, `rounds.py:8-10`). Nothing holds validation back until discovery is passed | CONFIRMED by reading |
| `registry.py` | Rewrites the whole CSV from the result files each time, so abandoned or overwritten runs leave no trace. For E01 rows, `gross_cagr_pct` holds the average event return, the alpha column holds the excess per event, and `trades` holds fund-days (`registry.py:7`). Do not average these columns across rounds | CONFIRMED by reading |
| Partial months | The first and last month of a segment count as full months in the profit factor when a strategy starts mid-month | CONFIRMED by reading; small |
| Idle cash | Earns 0 while the T-bill rate is subtracted (`engine.py:66,88`). Conservative and declared in the plan. A half-empty portfolio loses half the T-bill rate in alpha | CONFIRMED |

**The profit-factor gate of 1.20 does not test skill.** Holding SPY passes it in every segment: 1.61 (discovery), 1.92 (validation), 1.91 (holdout). CONFIRMED, `verify_stats.py` part C and `holdout_F01_F02.json`.

**The Deflated Sharpe in `holdout.py:32-36` is too strict for its purpose.** It charges 338 trials against data that only two pre-named rules touched. It did not decide the verdict: F01 and F02 failed on Sharpe (0.21, 0.12) and alpha t (-0.6, -0.6). CONFIRMED by reading.

**"Luck alone gives a best Sharpe of about 1.0"** (`NEXT_ACTIONS.md:7`): I get 1.04 with N=338 and 1.01 with N=405. It assumes the spread of the observed Sharpes (0.34 to 0.36) is all luck. With pure noise the figure depends on length: 0.77 for 15 years, 1.22 for 6 years. Read it as a rough size. CONFIRMED, `count.py`.

## 3. Is a 10-day lag enough?

Two different things must be kept apart.

**Daily portfolio returns (what `stats` uses): yes.** Each day's return is a separate period, so overlapping holdings do not by themselves create autocorrelation.

| Test with no edge (share of false positives, two-sided 5% / one-sided 5%) | Lag 10 | Lag 21 | Lag 63 | Lag 126 |
|---|---|---|---|---|
| Simulated, 6 years, 5 positions | 5.3 / 4.7 | 5.5 / 5.0 | 6.7 / 5.2 | 7.6 / 6.1 |
| Simulated, 6 years, 20 positions | 4.4 / 4.5 | 4.7 / 4.7 | 5.7 / 5.4 | 7.1 / 6.3 |
| Random picks from 275 real stocks, 2015-2020, 5 positions | 4.5 / 5.5 | 4.2 / 6.3 | 5.5 / 6.8 | 7.3 / 7.4 |
| Same, 20 positions | 5.7 / 4.9 | 5.9 / 5.4 | 7.0 / 6.7 | 8.9 / 7.5 |

CONFIRMED, `mc_lag.py` (1,500 runs), `placebo.py` (1,000 random portfolios). A longer lag makes the test worse, because the error estimate gets noisier. On the 24 real ETF rules, going from lag 10 to 63 changes |t| by a median of 5%; one discovery result crosses its gate (E03, 1.67 to 2.22), and E03 still fails validation (t -0.3). A 63-day block bootstrap gives the same pass or fail for validation, but its p-values can differ a lot: E03 discovery is 0.011 against 0.047 with lag 10, and E02 discovery 0.004 against 0.015 (`lagcheck_real.py`).

Limit: random picks share no common theme. Real earnings picks do, so their noise will be larger than shown here.

**Per-event averages: no.** Simulated six years with about 1,480 events, 60-day holding and one mild shared factor (assumed numbers, `mc_design.py`):

| Method | False positives, two-sided / one-sided (should be 5) |
|---|---|
| Events treated as independent | 24.8 / 16.8 |
| Clustered by entry month | 12.8 / 9.7 |
| Clustered by entry quarter | 9.2 / 7.1 |
| Daily portfolio, lag 10 / 21 | 7.3 / 5.5, 7.2 / 5.5 |
| Daily portfolio, 63-day block bootstrap | 6.8 / 6.1 |

**The E01 alert test (`e01_analyse.py:16-21`) is badly calibrated, mostly in the cautious direction.** It uses lag h-1 on h-day returns and measures the fund's average on the same data. I shifted the real 2015-2020 alerts in time to remove any link. The standard deviation of t should be 1. For the broad BULL group on country and sector funds it is 0.67 at 1 day and 0.27 at 20 days; for single codes it ranges from 0.21 to 1.43. So a t near 0 there is weak evidence of "no effect". The effect sizes are the better evidence: BULL excess was between -0.16% and +0.05% at 1 and 20 days, below cost. CONFIRMED, `e01_null.py`, `claims.py`.
Five alert settings passed the first screen. With a well-calibrated test, luck alone would give 5.0 out of 220; this test is not well calibrated, so take that as a rough comparison.
Did the screen drop something real? Of 220 discovery cells, 27 had raw and excess returns above cost at any t. Two of the 27 stayed above cost in validation (SHOOTING_STAR at 10 days on leveraged funds, t 1.6 then 1.4; SPRING_RECLAIM at 5 days on country and sector funds, t 1.0 then 1.3). Two out of 27 is not evidence of an edge. CONFIRMED, `e01_borderline.py`.

## 4. Segment-boundary leak

`engine.py:91` keeps a trade if its **entry** is inside the segment and never checks the exit. `seg` masks days, so CAGR, Sharpe, alpha and drawdown are clean.

- **Discovery into validation:** E04's average trade falls from +24.6% to +21.2% without the crossing trade; F08 from +10.4% to +6.0%.
- **Validation into the 2021+ holdout, ETFs:** 45 of 2,989 validation trades (main settings) closed in 2021 or later, in 21 of 24 strategies. Proof: the stored counts are higher than the counts on data that stops at 2020-12-31, while every daily statistic is identical (`replicate.py`).
- **Validation into the holdout, single stocks:** the same code ran on data to 2026-12-24. All 73 round 4 validation rows are exposed: `tr` and `win` in `results/round4.json` and `avg_trade_net_pct` in `experiment_registry.csv`. At most one trade per position slot is affected (S01 main setting: at most 5 of 180). The round 4 report does not print these averages. **I did not display them. Nobody should recompute them on cut data either: the difference would reveal 2021+ stock returns.**
- **E01:** alerts from the last 20 sessions of 2020 use 2021 prices for the longer horizons. That is 231 fund-days on leveraged funds and 417 on country and sector funds, all ETFs (`e01_null.py`).
- **Related gap:** trades still open at the end of the data are never recorded, so the average is also incomplete at that end.

## 5. Is the holdout lock effective? No

| Way around | Evidence |
|---|---|
| Any text opens it, any number of times. There is no "already used" check | `engine.py:81-83`; `locktest.py` on a copy with made-up dates |
| `python -O` removes the check altogether (and the QQQ ban) | same; the ban is also an `assert`, `engine.py:14` |
| `sim` returns results for all days, so `net[D>='2021-01-01']` works without `seg` and leaves no log line | `engine.py:51,67` |
| `stats` accepts any mask | `engine.py:87` |
| Per-trade figures leak (section 4) | `engine.py:91` |
| `stocks.py` prints single-stock daily moves above 45% by name and date, over all years | `stocks.py:52` (first 60 only; whether any 2021+ line was shown is UNCONFIRMED) |
| `dq.py` prints each ETF's largest move over all years | `dq.py:10` |
| The published rerun steps download data to 2026-12-27 again, including single stocks | `NEXT_ACTIONS.md:11-16`, `fetch.py`, `fetch_stocks.py` (`period2=1798329600`) |
| The log is a plain text file with a label only: no code hash, no settings, no result hash | `validation/holdout_access.jsonl`, one line |

**What works:** `fetch_dev.py` cuts every file at 2021-01-01 and removes Yahoo's live-price block. I checked the 89 ETF files and the 81 stock files present at that time: last bar 2020-12-31, no live-price fields. The 300 stock files used in `placebo.py` passed the same date check. One residue: Yahoo prices are adjusted for later splits, so an old price level hints at later splits. Do not filter on price level.

**Order of events.** The commits show plan first, results later, in all four rounds. They cannot prove that nothing ran earlier:
- The holdout was opened at 18:39:36.67, the same second as the commit that registered it (`7d4c73c`). `holdout.py` itself was first committed 37 seconds later (`ca10f60`).
- All commits of rounds 1 to 3 fall between 18:35:19 and 18:41:30, six minutes for three rounds and a holdout test, with author time equal to commit time.
- Round 1 code was first committed together with its results (`2a07eca`).
- Round 4's stock list was changed after the "not run yet" commit: 12 tickers and 2 membership periods were removed (`stocks.py:7`). The statement that this came before any run is UNCONFIRMED.

## 6. Number of trials

| Block | Claimed | What I can derive | Note |
|---|---|---|---|
| Earlier ideas | 57 | **52** documented (`reports/edge_search_2026-12-22.md:3`) | The other 5 are UNCONFIRMED |
| Alerts (E01) | 220 | 240 cells; 220 without the BULL and BEAR totals | 22 codes x 5 horizons x 2 groups |
| ETF portfolios | 73 | 73 = 37 + 24 + 12 settings | exact |
| Stocks | 55 | 55 = 28 settings + 27 position counts | exact |
| **Sum** | **405** | **348 from the registry, plus 57 claimed** | sum is right |

Not in the 405: E14 (one or two settings, no code and no registry row; I recomputed SPY at 4.0 and 3.7 bps a night, which matches), the 20 alert totals, and 12 other portfolios seen only on the holdout (10 variants of F01/F02 with other assets, 2 fixed-weight controls). Adding these gives 382 from this project, or 439 with the 57.
Another 104 runs repeated the same rules with other costs, fees or delay (72 + 18 + 14). They are stress tests, not new chances to win.
`holdout.py` used N = 57 + 220 + 61 = 338. The registry has 945 rows because it stores one row per setting and segment.
Going from 405 to 439 changes the luck benchmark by about 1%, so the exact number matters little. What matters is that **10 settings of S01, the price-and-volume stand-in for PEAD, were already tried on 2000-2020 stocks.** S01's main setting failed: against the equal-weight group t was 1.1 in discovery and -1.4 in validation.

## 7. What has been seen, and what is truly out of sample

| Data | Period | State |
|---|---|---|
| ETFs | to 2014, and 2015-2020 | Used up by rounds 1 to 3 |
| 22 desk funds | 2009 to 2026-12 | Alert codes viewed on all of it on 2026-12-22, before round 1 (`reports/desk_profit_research_2026-12-22.md:85-94`). The funds are mostly the same as the leveraged half of E01 (`desk_profit_research_2026-12-22_code/hist_test.py:12`), so that half was not a first look |
| ETFs | 2021-2026 | Opened once. **More funds were exposed than the status file says:** `holdout.py:28` also ran 8 and 10 asset versions, so SPY, EFA, EEM, IWM, VNQ, TLT, IEF, GLD, DBC and LQD are all used, not only SPY, TLT and GLD (`RESEARCH_STATUS.md:9`). EWT and EWY prices of 2026-11 were also looked at (`RESEARCH_JOURNAL.md:4`) |
| Single stocks | 2000-2020 | Seen by 9 rules in 55 settings. Discovery and validation were printed together, so validation was not held back |
| Single stocks | 2021+ | No strategy result opened on this branch, apart from the leak in section 4. Not untouched elsewhere: see section 10, and `CLAUDE.md` describes a daily stock scan (`patterns`) running on late-2026 data |

**Truly out of sample: only F01 and F02 (main setting) on 2021-2026. Both failed.** Round 1 validation may have been a first look for rules not tried before; whether E02, E03 or E05 were among the earlier 57 ideas is UNCONFIRMED. Validation in rounds 2 to 4 reused years already seen. The SPY result for 2021-2026 is known, so the PEAD holdout is unseen for stock selection, not for the market.

## 8. Claims checked against the stored results
- `FAILED_EXPERIMENTS.md`: 48 alpha and t pairs checked. 45 match; 3 differ only by double rounding (E03 9.947 shown as 10.0; E04 -0.847 as -0.9; E05 2.846 as 2.9).
- Round 4 report table: 54 of 54 numbers match. "No main setting passes discovery" is right. Three side settings did pass discovery on both benchmarks (S07 with 189 days; S01 with 1 and with 2 positions) and all failed validation. The report only mentions S01 with one.
- The 2026-12-28 accounting fix changed only the per-trade average (80 values in rounds 1 and 2). The holdout file still holds the old per-trade values.
- "A true Sharpe of 0.8 fails the 1.0 gate about 70% of the time": 69%. Right.
- Deflated Sharpe 0.02 / 0.01 and "about 0% without the best 5 months" were printed but never saved: UNCONFIRMED.

## 9. Proposed inference design for the event portfolio
General design only. I looked at no earnings result. Method names are standard; I did not look up papers (UNCONFIRMED from memory).

**Main test**
1. Build a **daily portfolio of all qualifying events**, net of costs at USD 1,280 a position. Daily return = average over the positions open that day (return per dollar invested, as in my simulation). Set a minimum number of open positions in advance and report the days left out. As a robustness line, show dollar profit per day over a fixed capital, which gives busy days more weight. Cost per trade does not depend on how many positions run, so this is a fair net result with far more power than 5 slots.
2. For each position, subtract the return of an equal-weight basket of the same eligible stocks on the same days. This removes the effect of holding cash and of survivors in the data.
3. Regress that difference on the basket's excess return. **Test the intercept with Newey-West, lag 21.** Lag 10 and lag 63 are robustness lines, fixed in advance and never chosen afterwards.
4. Second opinion: **paired block bootstrap, 63-day blocks** (about the holding period), 10,000 draws. Require p below the limit in both.
5. Also report alpha against SPY. Require both benchmarks to pass. Needing both does not call for an extra correction.

**Second question: could this account have earned it?** Fill the 5 (or 10) slots with a rule fixed in advance. Then draw the slots at random from the same events 1,000 times and show where the real rule falls.

**Per-trade averages** are description only. If a t is wanted, cluster by entry quarter and treat it as optimistic.

**One or two sided:** one-sided, because only a positive result leads to action. Use 2.5% on the holdout, not 5%, because the idea was already tried through S01. Always show the two-sided 95% interval.

**Family and Holm**
- Register one main setting. Discovery and validation are filters, not proof.
- If a grid is unavoidable in discovery, use the bootstrap maximum of t over the whole grid with the same date blocks.
- Holm divisor = number of candidates sent to the holdout. Send one, two at most. Slot counts, costs and sub-periods are reported but cannot rescue a failed main test.

**Counting trials:** one trial = one distinct rule whose result was seen on any segment, by anyone, including abandoned runs and S01's 10. Stress tests (cost, delay, fee) go in a separate column. Write the row before the run, with the code commit.

**Segment ends:** count a trade by its exit date; take no entry in the last H sessions of a segment (H = longest holding); report the number skipped. Load only data up to the segment end.

**Replace the profit-factor gate** (section 2) with the alpha gate, or measure it on returns above the benchmark.

**Power, from random picks of real S&P 500 stocks against their own equal-weight basket** (`placebo.py`; best case, because earnings picks are noisier):

| Positions | Error of alpha, 2000-14 / 2015-20 | Smallest true edge found 80% of the time in six years, one-sided 5% | One-sided 2.5% |
|---|---|---|---|
| 5 | 3.7% / 5.7% a year | 14% a year, 2.8% per 50-day trade | 16% a year |
| 20 | 1.9% / 2.9% | 7%, 1.4% | 8% |
| 50 | 1.2% / 1.8% | 4%, 0.9% | 5% |

If the expected net edge is below the row that applies, write "cannot be tested with this data" **before** opening the holdout, and leave it closed.

**A holdout guard that works:** keep 2021+ files out of the worktree until the code is frozen. Then run once, in a separate script that refuses if a log entry exists, raises real errors instead of `assert`, and records the commit, the settings and hashes of the data and the result.

**Fix before any PEAD run:** (a) `engine.py:91` exit check; (b) blank the 73 round 4 validation per-trade cells; (c) mark `NEXT_ACTIONS.md:11-16` as unsafe; (d) correct `RESEARCH_STATUS.md:9`; (e) make the engine refuse data after the segment end.

## 10. Incident to report (protocol rule 3)
While searching committed reports for earlier PEAD work, my `git grep` returned five lines from `research/swing-v4:reports/pipeline_replay_results_2026-12-26.md:47-51`. They are group figures for "B stocks" (8 large stocks, unnamed in what I saw) in a recent replay. By horizon (same close, next open, next close, day 2, day 3) they read: 3.4% 70/61/56/54; 4.7% 64/58/54/53; 5.6% 62/57/54/53; 7.3% 59/55/53/52; 8.5% 58/54/52/52. They look like typical move sizes and break-even hit rates. No price, no single-stock return, no earnings result. I did not open the file and used none of it.
It does show that some 2021+ single-stock data has been used in this repository on another branch.

Also seen: `reports/desk_profit_research_2026-12-22.md:126` quotes a published news-headline strategy's Sharpe for 2021 and 2024. It is not PEAD and I used none of it.

## 11. Not checked
- Round 4 could not be rerun: the stock panel is not here. Its regressions use the verified `alpha`, but the equal-weight benchmark was not rebuilt.
- Holdout numbers were read from the stored file, not recomputed.
- Fills, delisting treatment, ticker mapping and costs belong to other agents.
- The test suites were not run.
- Other places that may hold 2021+ single-stock files: the machine where round 4 ran (`data/` is not in git, so nothing shows whether `sp/raw` and `panel.npz` were deleted), and `data/patterns/` in the main checkout. I did not look.
- The stock files used were those downloaded so far (300 drawn from about 440), so the power table may shift slightly with the full set.
- The random-pick calibration says nothing about whether PEAD exists.
