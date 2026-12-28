# D2 swing step 1: independent reproduction (2026-12-28)

Source branch `research/swing-v4`, commit 410b080, read only. No AI call, no broker, no paid service. All prices used here are 5-minute
and daily bars of 22 leveraged and commodity funds between July and November 2026. No Nasdaq-100 product was used.

Run: `python -I repro.py <raw replay dir> <swing reports dir> <this folder>` (about 2 seconds), then `python t_limits.py`. Output: `output.txt`, `trades.csv`, `summary.json`.
"L52" below means line 52 of `output.txt`. **Everything in sections 1 to 6 is CONFIRMED by that run unless a line says UNCONFIRMED.**
`repro.py` is new code. It imports nothing from `reports/swing_code`, `reports/pipeline_replay_code` or `event_desk`.

## 1. Answer

- **Every published number I was asked to check reproduces.** All 87 trades match the published per-trade table with zero difference. CONFIRMED.
- **One label in the task is wrong: HK$10,000 is the size of the account, not of a position.** The -0.58% uses positions of USD 64 to 319
  (HK$500 to 2,500), median USD 191 (15% of the account). CONFIRMED.
- **The published conclusion stands:** neither V1 nor V2 passes the gate (t at least 1.65).
- **The gap between +0.33% excess and -0.58% net is not only cost.** It is +0.23 points of benchmark return added back, then 1.145 points of commission taken off.
- **Do not carry the -0.58% over to a USD 1,280 position.** On the same 79 trades the commission would be 0.157%, not 1.145%.
  Net would then be +0.40% (t 1.21), and the excess after commission +0.18% (t 0.73) (L58). Neither is evidence of an edge.

## 2. Published against reproduced

All returns are per trade, equal weight per trade, bought at the next 5-minute open and sold at the same day's close, no stop.
t uses trading days as clusters.

| Item | Published | Mine | Status |
|---|---|---|---|
| Proposals / days / usable | 87 / 20 / 85 | 87 / 20 / 85 | CONFIRMED |
| V1 approved, excess, t | 79, +0.33%, 1.39 | 79, +0.3328%, 1.388 | CONFIRMED |
| V2 approved, excess, t | 78, +0.27%, 1.13 | 78, +0.2720%, 1.128 | CONFIRMED |
| V1 refused / unreadable | 2 / 4 | 2 / 4 | CONFIRMED |
| V2 refused / unreadable | 6 / 1 | 6 / 1 | CONFIRMED |
| Original approved / refused excess | +0.19% / +0.45% | +0.190% / +0.448% | CONFIRMED |
| Asked again approved / refused excess | -0.11% / +1.03%, difference t -2.18 | same | CONFIRMED |
| V1 net at the real position sizes | -0.58% | -0.5838% (t -1.93, median -0.84%) | CONFIRMED |
| V1 minus flat 0.57% | -0.01%, median -0.28% | -0.0087%, median -0.278% | CONFIRMED |
| V1 with that cost doubled | -0.58% | -0.5787% | CONFIRMED |
| Median commission at the real size | 1.04% | 1.044% (mean 1.145%, max 2.00%) | CONFIRMED |
| Same answer when asked again | 61 of 85, chance about 48 | 61 of 85, chance 48.1, kappa 0.35 | CONFIRMED |
| Same-day stop hits, AI stop / V1 stop | 22 / 6 | 22 / 6 | CONFIRMED |
| Excess without the 10 SOXS trades, V1 / V2 | -0.04% / -0.12% | -0.041% / -0.117% | CONFIRMED |
| Unreadable replies counted by content, V1 / V2 t | 1.21 / 1.17 | 1.21 / 1.17 | CONFIRMED |
| Entry 5 minutes later, V1 t | 1.41 | 1.41 | CONFIRMED |

Extra checks that their code did not need:
- The entry price equals the simulated fill on file for all 56 trades that were filled (`done40/*.json`).
- I parsed the raw text of all 255 AI replies with my own parser. No verdict differs from the stored one. All replies name `claude-sonnet-5-5`.
- The prompt asked again has the same SHA-256 as the *rebuilt* original prompt in 85 of 85 cases. That the rebuilt prompt equals the one really sent in the replay is UNCONFIRMED:
  the project shows equal character counts for 83 (I did not check them), and the four proposals of 2026-08-14 are known to lack `market_view`. Without that day the answers agree in 58 of 81 cases, the same 72%.
- The Excel file holds the same V1 and V2 numbers (`xlsx_dump.txt`, lines 135 and 141).
- Four of the 87 trades have a peer fund whose first bar is later than the trade's own (a missing 5-minute bar). Their code treats this the same way, so it does not cause a difference.
- The 20-day volatility from daily bars matches the figure in the reviewer's data within 0.003 points.

## 3. From excess to net, V1 approved (79 trades)

| Step | % per trade | Position size it depends on |
|---|---|---|
| Absolute gross return | **+0.561** (t 1.68, median +0.29) | none |
| Benchmark return | **+0.228** | none |
| Gross excess = gross - benchmark | **+0.333** (t 1.39) | none |
| Commission, fixed plan | **-1.145** | each trade's own size, USD 64 to 319 |
| Net return = gross - commission | **-0.584** (t -1.93) | same |
| Excess minus commission (not published) | -0.812 (t -3.79) | same |

- Benchmark: the average same-day return, from the same entry time, of the other pool funds on the same side (11 for a bull fund, 9 for an inverse fund).
  It is not a hedge the account held. The bull side mixes 3x funds with unleveraged GLD and SLV; without those two the V1 excess is +0.365% (t 1.50).
- From excess to net: -0.584 - 0.333 = -0.917 = +0.228 (benchmark) - 1.145 (commission).
- For V2: gross +0.407%, benchmark +0.135%, excess +0.272%. Its net at real size was not published. I get -0.503% (commission 0.910%).

## 4. Which position size each number uses

| Number | Position size |
|---|---|
| Excess +0.33%, +0.27% and gross returns | none, no cost taken off |
| -0.58% "at the real size" | 5% to 25% of a USD 1,276.57 account, after the V1 stop and the reviewer's REDUCE. Fixed plan: USD 1 an order, at most 1% of the order |
| 0.57% flat cost | the **tiered** plan at an average of about USD 164 a position, from the **original** 59 approvals (`cost_reduction_proposal_2026-12-27.md:7,34`), not from V1. I get 0.59% (L69), close but not exact. The proposal says the tiered plan was not in use; UNCONFIRMED by me |
| -0.58% "cost doubled" | flat 1.14%, no position size |

The two -0.58% figures (-0.5787 and -0.5838) are different calculations that agree by coincidence.

The same 79 trades at other sizes (commission only unless stated):

| Position | Plan | Cost | Net | t | Excess minus cost |
|---|---|---|---|---|---|
| Real sizes, fractional shares (published) | fixed | 1.145% | -0.584% | -1.93 | -0.812% |
| Real sizes, whole shares, 77 trades | fixed | 1.255% | -0.690% | -2.30 | -0.920% |
| USD 319 each | fixed | 0.627% | -0.066% | -0.20 | -0.294% |
| USD 1,277 each | fixed | 0.157% | +0.405% | +1.21 | +0.176% |
| USD 1,277 each, plus an assumed 0.10% spread | fixed | 0.257% | +0.305% | +0.91 | +0.076% |

USD 1,277 each means the whole account in one trade, up to 10 trades a day. It shows the cost effect only and is not something this account could do.
The fee rule (USD 1 or USD 0.005 a share, at most 1% of the order) is the project's; UNCONFIRMED against IBKR. The 0.10% spread is an assumption; UNCONFIRMED.

## 5. Differences and weak points

1. **"HK$10,000 position size" is wrong** (see above). The published report (line 51) says the positions are cut to 5% to 25% of the account, but its next words (照 HK$10,000 的實際倉位) are easy to misread as a HK$10,000 position.
2. **The published net uses fractional shares.** In whole shares two of the 79 BUYs cannot buy one share (TECL 2026-08-05, SOXS 2026-11-05),
   and the other 77 average **-0.69%**, not -0.58%. The conclusion gets slightly worse, not different.
3. **The net leaves out the spread and the stop.** With the V1 stop applied the net is -0.579%. With an assumed 0.10% spread and no stop it is -0.684%. No historical quotes exist to measure the spread.
4. **61 of 85 counts one reply the desk could not read** (ZSL 2026-10-29, original VETO, second answer REDUCE). Counting readable replies only it is 61 of 84. Same conclusion.
   Comparing all three answers (APPROVE, REDUCE, VETO), only 55 of 85 are the same.
5. **The V1 excess is thin.** It is the average over trades. Averaged by day it is +0.105% (t 0.42). One day, 2026-11-04, gives 15.4 of the 26.3 points in total.
   Without the best 3 trades the average is +0.08%. Bull funds average -0.22% (22 trades), inverse funds +0.55% (57 trades).
6. **The gate of t 1.65 is slightly easy for 20 days.** With 19 degrees of freedom the one-sided 5% limit is 1.73. V1 has p 0.09 and V2 p 0.14 (`t_limits.py`, last two lines of `output.txt`), so both fail either way.
   Removing one day lifts V1 above 1.65 in 2 of 20 cases (as published), and above 1.73 in 1.
7. In money, at the real sizes, the 79 trades made +USD 30.60 before commission, paid USD 153.92, and lost USD 123.32. These trades were scored one by one; the account could not have held all of them together.

## 6. Does a stated conclusion change?

No. "Neither version passes", "the reviewer is inconsistent", "the edge comes from SOXS" and "cost fails" all hold.
What must change is how the result is quoted for PEAD: the -0.58% is a small-position commission result (USD 64 to 319, fixed plan).
It says nothing about cost at USD 1,280 a position, or about earnings drift.

## 6b. Backtest check (`backtest-check` skill)

| Item | Result | Evidence |
|---|---|---|
| Look-ahead | PASS for the scoring, UNKNOWN for the replay | entry is the next bar at least 5 minutes after the decision; volatility uses earlier closes only. Entry one bar later: V1 excess +0.353%, t 1.41. I did not test the replay itself |
| Survivorship | limited | 22 funds that still trade, 20 trade days |
| Costs | FAIL | commission doubled: net -1.73% at the real sizes, +0.25% (t 0.74), excess after commission +0.02% at USD 1,277 each. Spread not measured |
| Fills | PASS with a note | bar opens, no quotes, no size limit; positions are tiny |
| Data quality | PASS with a note | 440 fund-days: no duplicate or impossible bar; 65 fund-days miss 1 to 12 of 78 bars; the last bar was present for all 87 trades (L2, L89) |
| Overfitting | PASS with a note | two versions fixed in commit ab21329 (01:27) before the AI answers (file time 01:36). My extra rows in section 4 were made after seeing results and are descriptive only |
| Statistics | weak | 79 trades but only 20 days, and results within a day move together |
| Reproducibility | PASS | stored answers and raw bars give identical numbers; the raw folder is not in git |

Trust level: **HIGH** that the published numbers are calculated correctly, **LOW** as evidence about any trading edge.

## 7. Single-stock information seen (protocol rule 3)

I opened no single-stock price file. `d/daily.json` also holds single stocks: my first look loaded the whole file and printed only the symbol names and two UPRO rows.
`repro.py` cuts out the text of the 22 funds and never parses the rest. Reading the project's own files I came across these 2026 items and used none of them:
- `pipeline_replay_code/pools.py`, comment: SNDK had a 1-to-8 split on 2026-11-20 and "traded near USD 2,274 in June".
- `swing_step1_report_2026-12-28.md`: MSTR fell sharply on 2026-11-17 to 19; 16 refused trades in 2x single-stock and natural gas funds averaged +2.43%, and -0.70% without those days (6 trades).
- `pipeline_replay_results_2026-12-26.md`: average absolute moves of a group of seven stocks (3.4% to the same close, up to 8.5% after three days) and of a group of 2x and 3x funds, six of them on single stocks (5.4% to 14.3%), and 3 "pool B" buys averaging -0.89% after cost.

None of these is an earnings or PEAD result.

## 8. Not checked

- The V1 and V2 prompt text and hashes (that needs `event_desk` code). The V1 sizes quoted in three AI replies agree with mine (13.85, 22.98, and "17%" against 17.09).
- Whether the replay itself saw future data. I started from its stored proposals.
- The raw bars against a second price source.
- The 3-day and 5-day results, and the 21 pair trades (skipped on purpose: some are single-stock funds).
- Real IBKR commissions. The fee rule is the project's. The fixed fee on file for a small order (1% cap) agrees with it, but I did not check IBKR's website.
