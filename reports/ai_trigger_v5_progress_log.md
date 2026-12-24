# AI trigger v5: progress log

Branch `event-desk/ai-trigger-v5`, started 2026-12-24 from `bdf2021`. Paper only. Newest iteration last.
Each iteration records: hypothesis, change, evidence, decision. QQQ, TQQQ and SQQQ are never used.

## Known before the first iteration
- 52 signal ideas were already tested (`edge_search_2026-12-22.md`). Any new idea counts on top of these.
- Practice account: USD 1,276.57. The minimum commission is about USD 1 an order, so a round trip costs about 0.63% of a 25% position and about 2% of a 7% position (the first practice BUY: 2 TMV, USD 0.90 on USD 89.74).
- First practice session (2026-12-22): 97 AI runs, 1 BUY filled, 163 HOLD decisions.
- The next restart also puts prompt v4.1 live. This is a confound for any before/after comparison.

## Iteration 1: does ML beat simple rules after costs? (rules fixed before running)

**Hypothesis.** A model using daily features can pick, among 7 bull equity funds, a 5-day trade whose return clears the practice account's cost.

**Data.** yfinance adjusted daily bars to 2026-12-23. Features from the 1x index funds SPY, SMH, XLK, XLF, IBB (XBI from 2009), IWM, XLE, plus VIX and the 10-year yield. Outcomes from the real funds UPRO, SOXL, TECL, FAS, LABU, TNA, ERX.
**Timing.** Features up to the close of day t. Entry at the open of t+1, exit at the open of t+6.
**Cost.** 0.63% commission + 0.10% spread = 0.73% a round trip.
**Training.** Labels are 3 x the index fund's return over the same 5 days. Walk-forward, expanding window from 2000, a gap of 6 trading days between the last training label and the test block. Tests cover 2010-01 to 2026-12.
**Features (fixed).** Returns over 1, 5, 20, 63 and 252 days divided by volatility; distance from the 200-day mean; IBS; RSI(2); 20-day volatility; volatility against its 252-day median; VIX; VIX against its 10-day mean; 20-day change of the 10-year yield; breadth (share of the 7 above their 200-day mean); rank by 63-day return.

| Id | Policy |
|---|---|
| M1 | Ridge regression |
| M2 | Gradient-boosted trees (depth 3, 200 rounds, learning rate 0.03, minimum leaf 200) |
| M3 | Deep learning: one GRU (24 units) on 20 days of returns, range and volume ratio, average of 3 seeds |
| R4 | No model: hold UPRO while SPY is above its 200-day mean, checked every 5 days; pay cost only on a switch |

M1 to M3 choose every 5 trading days: buy the fund with the highest forecast if that forecast is above the cost, else stay in cash.

**Controls.** Average of the 7 funds over the same 5 days; UPRO held all the time.

**Pass rule (M1 to M3).** Net mean per trade above zero AND above the average fund on the same dates, with one-sided p below 0.05/56 for the second, positive in 2010-2015, 2016-2020 and 2021-2026. The five possible start days are all reported, to show how much depends on the calendar.
**R4** is market exposure, not a prediction. It is judged on yearly return, drawdown and ratio against UPRO held all the time.
**Use if it passes.** Shadow arm only: there is no untouched holdout left. If it fails, no reshaping of features on the same data.

### Result (simulated, 2010-01 to 2026-12): all three models FAIL
Range over the five possible start days, 514 to 586 trades each, after 0.73% cost:

| Model | Net per trade | Against the average fund | Best t against the average fund (3.1 needed) |
|---|---|---|---|
| M1 ridge | -0.32% to +0.31% | -0.33% to +0.07% | 0.3 |
| M2 trees | -0.40% to +0.16% | -0.18% to +0.09% | 0.3 |
| M3 GRU (deep learning) | -0.16% to +0.91% | -0.39% to +0.44% | 1.7 |

- M1 ranked the funds slightly the wrong way round (correlation -0.028, t -2.5).
- M3 looks good on one start day (+0.91%, t 2.0) and not on the others. That is what chance looks like.
- At double cost only that one case stays above zero.
- **R4 trend rule:** 15.6% a year, ratio 0.58, worst drawdown -58%. UPRO held all the time: 27.2%, 0.74, -75%. The rule cuts drawdown but gives a lower ratio.
- The average fund gained 0.72% gross over 5 days, about one round trip of cost.

**Decision.** No ML or DL model goes into the desk, not even as a shadow arm. Ideas spent: 56. Features will not be reshaped on this data.
**Lesson for the trigger.** At this account size, cost decides the result: fewer trades, not too small, held longer.

**Trust (`backtest-check`): MEDIUM for the failure.** Look-ahead: features end at close t, entry at the next open, training labels end before the test block. Survivorship: only funds alive today. Costs: x2 reported. Fills: official open assumed. Data check: 0 duplicates, 0 bad bars, 1 missing LABU day, no difference above 20 bps from the earlier archive. Scripts: `ai_trigger_v5_code/` (price files are not in the repo; `getd.py` downloads them).
