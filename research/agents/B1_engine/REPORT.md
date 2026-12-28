# B1: audit of the backtest engine

Written 2026-12-28. Scope: `research/experiments/engine.py`, plus `strategies.py`, `rounds.py`, `round4.py` and `stocks.py` where they feed it.
All runs used data that stops at 2020-12-31. No holdout, no network prices, no original file changed.
CONFIRMED = I ran the code or read the primary source. UNCONFIRMED = everything else, with the reason.

## 1. Conclusion

1. **The core arithmetic is correct.** A separately written share-and-cash simulator (`ref.py`) gives the same result as `engine.sim` when it makes the same assumptions. On 40 synthetic runs, daily returns, costs, trade records, turnover and exposure agree to about 1e-15. On 70 real fund configurations (rounds 1-3) and the 9 main stock rules of round 4, daily net returns agree to 1e-15. CONFIRMED.
2. **I found no look-ahead** in the simulator or in any parameter set of the rules, with one tiny calendar exception (finding 15). CONFIRMED.
3. **No past verdict changes to a pass.** With costs removed completely, only F01 and F02 pass both development gates, and they passed them before. They then failed the holdout, which I did not rerun. CONFIRMED for the development gates.
4. **The engine is not ready for an earnings-drift test.** It is safe for funds with complete price histories. For single stocks it ignores delisting losses, loses the price move across a missing day, sells on days without a price, ignores small trims, buys fractions of shares, and charges 4 basis points of slippage on every stock. Findings 1 to 6 must be dealt with first.
5. **Existing data cannot show how large the delisting error is.** None of the 578 development stock files ends before 2020-12-28, so no delisted company is in the data at all.

## 2. Findings that matter for earnings drift

Sizes are for USD 1,280 per position. "Past" says whether an old verdict could change.

| # | Where | Expected | Actual | Size | Severity | Past |
|---|---|---|---|---|---|---|
| 1 | `engine.py:34-37`, `:49`; `stocks.py:45-46` | A held stock that skips a day and reopens 20% lower loses 20% | The move across the missing day is replaced by 0, in the P&L and in the total-return index used for signals. A dividend on the first day back is lost too | USD -256 expected, 0 booked. A 30% rise: +384 expected, 0 booked | critical | No: 0 missing days in 84 fund files and 578 stock files |
| 2 | `engine.py:49`, `:56` | After the last bar, book what the holder really received | The position stays at its last price for ever, or is "sold" at that price on a later day that has no price | Up to USD 1,280 per event (384 for an assumed 30% loss). It flatters whenever the holder gets less than the last price | critical | No: no delisted stock is in the data |
| 3 | `engine.py:56` with `strategies.py:41` | No price, no trade. A missed entry is cancelled or filled at the next open | (a) A held stock without a bar on an order day is sold at yesterday's price even if the rule says keep. (b) A missed buy is skipped, but the slot counts as filled; the stock is then bought on some later, unrelated order day | (a) USD 512 loss avoided in the test case. (b) planned entry day 3, actual entry day 9 | material | No, same reason as 1 |
| 4 | `engine.py:57` | A no-trade band relative to the position, stated in the plan | The band is 5% of **total equity**. It is not in `RESEARCH_PLAN.md`. With 20 or more small positions, a cut from 5% to 1% is ignored completely | Exposure stays 1.00 instead of 0.20. After big moves, exposure can reach 1.32 (hand-made case); theoretical limit for 20 slots 1.95. Typical maximum in random tests 1.03 to 1.07 | material | Discovery gate only: E02 main, t 2.17 -> 1.95 without the band. Final verdict unchanged |
| 5 | `engine.py:56-65` | Whole shares (or proof that this account can trade fractions) | Fractions of any size, at any price | Lost return in random tests: 0.3%/yr at a USD 50 share price, 1.1%/yr at 200, 3.8%/yr at 700. Above USD 1,280 the stock cannot be bought at all | material | No: it flatters |
| 6 | `engine.py:12` | Spread and slippage by stock and date | 4 bp per side for every stock, all years | Each extra bp per side costs USD 0.256 per round trip. At 20 bp per side the engine is USD 4.10 per round trip too cheap (0.32% of the position) | material | No: it flatters |
| 7 | `engine.py:48`, `:59` | Commission has a per-share part | Flat 1.00 (Fixed) or 0.45 (Tiered) | Fixed is right at USD 6.40 per share and above; at 3.00 it is 1.13 per order too low. Tiered 0.45 is too low under about USD 41 (0.41 per order at USD 10; 0.30%/yr in a 20-slot, 60-day test) and slightly too high above | minor (Fixed), material (Tiered with cheap stocks) | No |
| 8 | `engine.py:91` | Statistics of the 2015-2020 segment use prices up to 2020 | Trades are assigned by entry date only, so a trade opened in 2020 and closed in 2021 or later is averaged into the validation figures. Trades still open at the end of the data, and delisted holdings, disappear from the average | Closed-trade count changes in **126 of 145** validation rows of rounds 1-3 when post-2020 data is absent. E02 main: average trade +1.97% (50 trades) becomes -1.34% (42 trades) | material (holdout rule) | No: gates use daily returns, not trade averages |

Finding 8 also applies to round 4. Each k-slot rule could have up to k trades closed at 2021+ single-stock prices inside the stored `avg_trade_net_pct` and win rate (at most 8.8% of the trades of any row). So the statement that the single-stock holdout is untouched is not strictly true for those two columns. The daily returns, t values and Sharpe ratios are clean.

## 3. Smaller findings

| # | Where | What | Size |
|---|---|---|---|
| 9 | `engine.py:59` | Mixed accounting: commission is worked out as if equity always equals the starting capital, while returns compound. In daily returns this equals "USD 1,280 per position, always", which is the stated plan. The CAGR is therefore not money the account would have earned | Median change in t 0.04, maximum 0.21, against a true fixed-dollar account (main fund rules). With real compounding, E06 would pass Discovery (t 1.16 -> 2.29) but still fail Validation (-0.38) |
| 10 | `engine.py:65` | Cash can be negative at 0% interest; sales and purchases use the same opening price, so sale money is spent at once | 0.02 to 0.04%/yr at 6.3% interest (assumed rate). Largest exposure in past runs: 1.117 (funds), 1.105 (stocks). Removing the band changes fund CAGR by -0.15%/yr on average, -0.93 at worst |
| 11 | `engine.py:56` | The order size uses the opening price of the fill day. A real order sent before the open must use the previous close | +0.02%/yr in random data. With a 10% opening gap the position is USD 128 larger or smaller than planned |
| 12 | `engine.py:59` | No SEC or FINRA fee on sales | About USD 0.03 per sale (0.002%) at current rates |
| 13 | `strategies.py:39` | Equal-ranked signals are taken in column order, which is alphabetical for stocks. A coarse rank (deciles, for example) would always favour tickers starting with A | Changes which stocks are bought; no sign known in advance |
| 14 | `engine.py:88` | Maximum drawdown ignores a loss on the first day of a segment, because the starting value 1.0 is left out | A 10% first-day loss shows as 0%. No effect on the main fund rules (0.000 points) |
| 15 | `strategies.py:57`, `:60`, `:71` | Month-end rules (E10, E13) count real sessions, so they "know" unplanned closures. On 2012-10-26 the code counts 1 session left; the planned calendar had 3 | One case found; both rules failed anyway |
| 16 | `engine.py:35` | Dividends are added to the position at the ex-day open, free of commission; real cash arrives weeks later | 0.02%/yr at a 1.5% yield |
| 17 | `engine.py:87-89` | A rule that is almost never invested gets a large negative t, because cash earns 0 and the T-bill rate is subtracted | t = -12.9 for a rule that never trades (stored for G04, 7 years) |
| 18 | `engine.py:24` | Bars with zero volume count as tradable | 18 of 1,686,112 S&P member-days. It will matter for smaller companies |
| 19 | `stocks.py:52` | With full data, this line prints dates and returns of large single-stock moves in 2021+ | Would break the holdout rule; harmless with development files |

## 4. Could a past verdict change?

- **Direction.** All final verdicts are FAIL, so only an error that *hurt* results could turn one into a pass. Findings 4 (on average), 5 and 6 flatter results, and so does 7 for cheap stocks. Findings 1, 2 and 3 never occurred in the past data.
- **Costs.** I read the stored cost-free t values (`a5_bound.py`). Rounds 1-3: 73 configurations; only F01 (3 sets) and F02 (3 sets) pass both t gates without costs, and all six did so with costs. Round 4: of 55 configurations, 8 pass Discovery without costs and none of these passes Validation. CONFIRMED.
- **Accounting.** I reran 70 fund configurations with no band, with strict cash accounting, and with strict accounting plus no dividend tax (`a6_funds_variants.py`; the three SVXY configurations were left out because they use a return multiplier). Some Discovery gates move: E02 main falls out without the band; the three E06 sets come in with real compounding; with no dividend tax, single sets of E02 and E03, two of G03 and one of G04 come in as well. **No Validation gate changes in any variant.** CONFIRMED.
- **F01 and F02 holdout failure.** Not rerun, by rule. The stored figures (alpha -1.9% and -1.4%, Sharpe 0.21 and 0.12 against a limit of 1.0) are far outside anything the errors above produce in the development data.

## 5. End-to-end reproduction

- **Rounds 1-3 reproduce exactly.** 290 stored rows against a rerun on data cut at 2020-12-31: every daily statistic agrees to 1e-14. This also shows that no signal used later data. Only the trade columns differ (finding 8). `a4_rerun.py`, CONFIRMED.
- **Round 4 reproduces only roughly.** Same failures, but t values move by up to 1.03 and CAGR by up to 4.2 points (S05 validation: +4.5% stored, +0.2% rerun). `a12_round4.py`, CONFIRMED. I found two causes:
  - The stored run used files that start in 2000; the development files start earlier, which adds warm-up history. I removed this difference before the comparison above.
  - The stock lists differ. The development download never asked for 16 replacement tickers that `stocks.build` needs, among them META, ELV, COR and WTW (`a14_coverage_gap.py`). That these explain the whole remainder is UNCONFIRMED: the original panel is not in the workspace.
- That a handful of missing names moves a five-stock rule by four points a year is itself a warning about results with few positions.

**Two practical traps on this PC.** Set `PYTHONUTF8=1`: without it, reading `round*.json` or `intervals.csv` stops with a cp950 error (`registry.py:4-7`, `holdout.py:31`, `stocks.py:9`), and new result files are written in cp950. Set `RESEARCH_RAW`: the default folder is empty.

## 6. A data trap that the engine cannot see

The development files are adjusted for splits that happened **after** 2020 but do not list them, because the download stops at 2021-01-01 (`fetch_dev.py:56`). Example: AMZN closes at 162.846 on 2020-12-31 in the file, and the latest split listed is from 1999. From general knowledge (UNCONFIRMED here) it really traded near USD 3,257, so USD 1,280 bought no whole share. CMG (27.73, no split listed) looks the same.

Consequences: real share counts, whole-share limits, per-share commission and any price filter are wrong for such stocks, and a low adjusted price reveals a later split. A list of later split ratios (dates and ratios only, no prices) would fix this. Dividends are adjusted in the same way as prices (yields are continuous across the AAPL 2014 and 2020 splits, SSO 2015 and 2020, EWJ 2016). CONFIRMED.

## 7. What is correct (CONFIRMED)

| Item | Test |
|---|---|
| Signal at close t, fill at the open of t+1, exit at the open; `delay=1` adds one day | `a8`, `a9`: a signal built from the *future* overnight move earns nothing (-0.8 +- 3.0 %/yr over 40 random worlds); one built from the first intraday move after the fill earns +955 %/yr, as it must |
| Results before day X do not depend on prices from day X | `a8` item 2: identical |
| Signals do not depend on later prices | `a15`: 146 fund checks and 28 stock checks, all parameter sets, 0 problems. The project's 27 tests pass |
| Commission minimum and 1% cap; cost multiplier; half spread on both sides | `a1`: 1e-15 |
| 30% dividend tax; no dividend for a buyer at the ex-day open; holder at the previous close gets 70% | `a8` item 4 |
| Trade record with partial buys and sells, including costs | `a1`: every trade equal to 2e-15 |
| `gross` = net return plus that day's cost | `a1`; differs from a true cost-free run by at most 0.5%/yr (F06), usually 0.0 |
| Turnover counts purchases plus sales; exposure is measured at the close | `a1`, `a8` item 6 |
| Exits free their slot on the same day; holding time is exactly the set number of sessions | `a8` item 3, `a2` item 4 |
| Alpha, beta, Newey-West t (10 lags), Sharpe, CAGR | `a8` item 7: equal to a plain-loop textbook version to 8 decimals or better |

## 8. What to change before an earnings-drift test

1. Use `ref.run` as the simulator, or at least as a second check. It has a switch for each point: missing days, delisting recovery, whole shares, per-share commission, SEC and FINRA fees, fixed USD 1,280 size, no borrowing. `test_ref.py` checks each switch by hand (12 tests pass). It takes one spread per stock, not one per day; that still has to be added.
2. Get prices that include delisted companies, with a delisting return. Without them, report the result at 100%, 70% and 0% recovery of the last price.
3. Define the band relative to the position, or never resize an open position. Put it in the preregistration.
4. Break ties with a registered rule, not by ticker.
5. Count a trade in a segment only if it also closes there, and report open trades separately.
6. Keep announcement time outside the engine but explicit: `W[t]` may use anything known before the open of t+1. A report published after the close of day t is allowed in `W[t]`; the price reaction to it is not, until `W[t+1]`.

## 9. Not checked, and limits

- IBKR's own fee page: it returned 403 and I did not work around that. The schedule used here (0.005 per share, minimum 1.00, maximum 1%; Tiered 0.0035, minimum 0.35; clearing 0.0002) comes from search extracts of IBKR pages: UNCONFIRMED. The venue fee of 0.003 per share is my assumption. The Section 31 rate (20.60 per million, from 2026-04-04) and FINRA's 0.000195 per share are CONFIRMED on finra.org ([notice](https://www.finra.org/rules-guidance/notices/information-notice-20260317), [schedule](https://www.finra.org/rules-guidance/rule-filings/sr-finra-2024-019/fee-adjustment-schedule)).
- Whether this Hong Kong account can trade fractional shares, or use sale money at the same open: UNCONFIRMED.
- Whether Yahoo's opening price equals the auction price a market-on-open order receives: not tested.
- Currency conversion cost (HKD to USD) is not in the engine and I did not size it.
- For the round 4 rerun I used the nine registered price-and-volume rules unchanged, including S01, which is a price proxy for good news. I computed no rule based on earnings data.
- I saw no single-stock price or return dated 2021 or later. The project's own reports, which I read, contain fund results for 2021-2026.
- `holdout.py` was read but not run. E01 has its own return code (`e01_analyse.py`) and was not audited.
- The %/yr sizes in findings 5, 7, 10, 11 and 16 come from random prices with 2 or 3 seeds. They show the order of magnitude, not a forecast. The whole-share figures depend on the assumed upward drift.

## 10. How to reproduce

```
export PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 RESEARCH_RAW=W/data/research/macro/raw     # W = workspace root
cd W/research/agents/B1_engine
W/.venv/Scripts/python.exe a1_match.py            # same for every script below; each runs in under a minute
```
| Script | Findings |
|---|---|
| `a1_match.py`, `test_ref.py` | engine equals reference; reference checked by hand |
| `a2_holes.py` | 1, 2, 3 |
| `a3_band.py`, `a13_band_cases.py` | 4, 10 |
| `a7_costs.py` | 5, 6, 7, 11, 12, 16 |
| `a4_rerun.py` | 8, 17, reproduction of rounds 1-3 |
| `a8_timing.py`, `a9_timing_seeds.py` | timing, 9, 13, 14, 17, statistics |
| `a5_bound.py`, `a6_funds_variants.py` | could a verdict change |
| `a12_round4.py build`, then `cut2000`, then `run` | round 4 rerun |
| `a15_signals.py` | look-ahead in signals, 15 |
| `d0_missing.py`, `a10_data_facts.py`, `a11_zero_volume.py`, `a14_coverage_gap.py`, `a16_small_checks.py` | data facts, 14, 18 |

Saved outputs: `W/data/research/agents/B1_engine/*.out`.
