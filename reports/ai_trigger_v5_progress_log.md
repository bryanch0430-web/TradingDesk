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
