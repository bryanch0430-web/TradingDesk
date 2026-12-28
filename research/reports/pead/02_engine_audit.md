# 02 Engine audit

Agents B1 (engine), B2 (universe), B3 (statistics); checked blind by V_engine: 54 claims, 38 upheld, 16 upheld in part, 0 refuted.
Full evidence: `research/agents/{B1_engine,B2_universe,B3_stats,V_engine}/REPORT.md`.

## Verdict
The old engine is right about formulas and wrong about single-stock events. It was not used for PEAD. A new event simulator replaces it.
No past FAIL becomes a PASS after any of the corrections, so rounds 1-4 keep their verdicts and were not rerun.

## What was confirmed as correct
- Alpha and Newey-West t match statsmodels. Trades use the next open. No look-ahead found. Earlier delay test is a real delay.
- The accounting fix of 2026-12-28 (average trade divided by money really invested) is right.

## Faults that block PEAD in the old engine
| Fault | Effect |
|---|---|
| A price move across a missing day is booked as zero | Halts and gaps vanish |
| No loss when a stock is delisted | Flatters bankruptcies |
| Sells on days without a price | Impossible trade |
| No trade when a weight differs by less than 5% of equity | Entries can be skipped |
| Fractional shares, flat 4 bp slippage, no per-share fee | Costs wrong for cheap and thin stocks |
| Ties in the ranking broken by an unstable sort | Not reproducible |
| Drawdown ignores a loss on the first day | Slightly too small |

Each of these has a regression test in the new simulator (`research/experiments/pead/`).

## Survivor bias of the old stock panel (Yahoo, S&P 500)
Only 52% (2005) to 88% (2020) of S&P 500 earnings events have a price file of the right company. The equal-weight group of the survivors earned about
3 points a year too much in 2000-14 and 0.5-1 in 2015-20. 13 member periods carried another company's prices. This panel is not used.

## Holdout integrity
- The single-stock holdout has no registry row and no strategy result. It is treated as unopened.
- One leak: round 4 stored the average trade and the win rate of its 73 validation rows by **entry** date, so exits after 2020-12-31 were included.
  Those 146 values are now blank in `results/round4.json` and `experiment_registry.csv`. They were averages over S01-S09, never a PEAD result, and were not used here.
- `fetch_stocks.py` and `stocks.py` could show 2021+ stock prices. Both now stop with a message unless the lead sets an explicit override.
- The old "one look" lock was only a reminder in a text file. New protection: 2021+ prices are never downloaded (`fetch_dev.py`, `hf_daily.py`).

## Trial count
| Block | Recorded | Recount |
|---|---:|---:|
| Ideas before this branch | 57 | 52 documented, 5 not |
| Alert codes (E01) | 220 | 240 cells, 220 without totals |
| Fund portfolios | 73 | 73 |
| Stock rules (round 4) | 55 | 55 |
| Seen but not recorded (E14, alert totals, holdout side runs) | - | 34 |
| **Total** | **405** | **439** |

The larger number, 439, is used from here on. Ten of the stock trials (S01) were a price-and-volume stand-in for PEAD on the same years. They failed.
