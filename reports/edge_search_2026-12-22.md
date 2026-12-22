# Edge search for the desk AI (2026-12-22)

Rules and candidates were fixed first: `edge_search_preregistration_2026-12-22.md`. 52 ideas in two rounds; all results below are simulated.

## Answer
1. **One solid effect: bull funds earn their return overnight, mainly when the index is above its 200-day mean.** It is worth about +0.16% a night on a position that is already open. It does not pay for a separate round trip.
2. **One lead, not proven: a broad weak close** (5 or more of 7 sectors close in the bottom 20% of the day's range).
3. **1% of the pool every day is not reachable with anything found.** The solid effect at full investment averages +0.14% a day before costs, loses on 40% of days and had a 49% drawdown.

## 1. Overnight hold of bull funds
Return from the close to the next open. No cost is charged, because the position is sold once either way.

| Real leveraged funds | 2009-2019 | 2020 to 2025-10 | 2025-10 to 2026-12 | All |
|---|---|---|---|---|
| Bull, index above 200-day mean | +0.141% (t 4.4) | +0.190% (t 3.2) | +0.155% (t 1.3) | **+0.158% (t 5.5)** |
| Bull, index below | +0.184% (t 1.7) | +0.050% (t 0.3) | +0.400% (t 0.5) | +0.135% (t 1.4) |
| Inverse, index above | -0.081% (t -2.5) | -0.143% (t -2.4) | -0.111% (t -0.9) | -0.103% (t -3.6) |
| Bull, next day's session (index above) | -0.019% | -0.023% | +0.037% | -0.016% (t -0.4) |

- New data, 2000-2008 (3 x index funds): +0.219% (t 6.2).
- Positive in 25 of 27 years (2011 flat, 2022 -0.23%) and in all 7 funds. Unchanged when the trend is known a day earlier.
- Selling at 15:30 instead of the close gives the same answer (2024-2026 hourly bars: +0.243% from 15:30, +0.249% from the close).
- The gain is over by the open, so the matching exit is the next open.
- **Risk:** one night has a standard deviation of 2.2%; 1 in 100 loses more than 6%; the worst was -23.5%. Stops do not protect overnight.
- **As a separate trade it fails:** +0.001% a day after 15 bps, -0.138% after 30 bps.
- **Size:** about $7 a night on the desk's average position of $4,356.

## 2. Broad weak close (lead)
| Version, net of 15 bps, real funds | 2009-2019 | 2020 to 2025-10 | 2025-10 to 2026-12 | All |
|---|---|---|---|---|
| Buy next open, sell that close | +0.253% (t 1.2) | +0.640% (t 2.2) | +0.095% (t 0.1) | +0.391% (t 2.3) |
| Buy at the close, sell next close | +0.500% (t 1.8) | +1.076% (t 2.8) | +2.584% (t 2.1) | +0.806% (t 3.6) |

- The first version missed the discovery gate (t 1.7, needed 2). The second passed the round 2 limit by a hair (p 0.00095, needed 0.00096), but it overlaps with the first version, which had already been seen. It is not independent proof.
- Half of the next-open profit comes from the 10 best days. Without 2008, 2009 and 2020 it falls to +0.28% (t 1.9).
- About 33 days a year. The desk's ban on buying in the last 30 minutes blocks the better version.
- With the signal taken at 15:30 (2024-2026, 69 days): +0.92% (t 1.1), too few days to confirm.

## 3. Useful things to avoid
- **Buying yesterday's strongest sector the next day** (after a move over 1 standard deviation): -0.45% (t -3.6) in 2009-2019 and -0.42% (t -3.3) in the other periods, after 15 bps. About flat since 2025-10.
- **Buying inverse funds at a 20-day low in a downtrend, 3 days:** negative in all four periods (-1.0% to -1.6%), each within noise.
- **Following the day's move at 10:30, 12:30 or 14:30 until the close:** nothing before costs in 2024-2026, a loss after.

## 4. What failed
Trend pullbacks (RSI2, three lower closes), breakouts, sector momentum, gaps, turn of month, pre-holiday, down Mondays, VIX spikes, gold and silver nights, bond month-end. The Fed-meeting trade passed discovery in both versions; the open-to-close version failed confirmation (t 1.6). The overnight version was positive in all periods (+0.53%, t 2.4) but missed the limit for 52 ideas; it is about 8 nights a year.

## 5. The 1% a day target
1% a day compounds to 12.3 times the money in a year. Whole pool spread over the bull funds in an uptrend, 2009-2026:

| | Average day | Days at +1% or more | Losing days | Worst drawdown |
|---|---|---|---|---|
| Overnight, no cost | +0.139% | 27% | 40% | -49% |
| Overnight, 15 bps | +0.001% | 24% | 44% | -76% |
| Day after a broad weak close, 15 bps | +0.050% | 5% | 6% | -32% |
| Hold all 7 funds, no cost | +0.165% | 39% | 46% | -83% |

Searching until something shows 1% every day would select a rule that fits the past by luck.

## 6. How the AI could use this (proposal, nothing changed)
1. **End-of-day review of a bull fund with its index above the 200-day mean:** lean to HOLD overnight and sell at the next open, unless a stop fired, the catalyst broke or a major release is due before the open. From reading `exits.py`, a HOLD without a new plan leads to a TIME_STOP review the next trading day, and an off-hours SELL goes out as a market-on-open order. This path has not been tested for this use.
2. **Inverse funds:** lean to SELL before the close.
3. **Caution flag** on buying yesterday's strongest sector.
4. **Broad weak close:** log it in the no-AI comparison first; do not trade it.

Items 1 to 3 need a new prompt version, tests and a trading-safety review. The desk must also be running and connected in the last 30 minutes, which it was not on the six sessions that ended with a position.

**Update, same day:** the user chose to add the overnight rule. Items 1 and 2 are built (prompt v4.0, `event_desk/overnight.py`; see `event_desk/RISK_POLICY.md`). The market-on-open path in item 1 is confirmed in the desk's records: past `TIME_STOP` reviews ran around midnight New York and their SELLs filled at the open. Items 3 and 4 are not built.

## 7. Trust level (`backtest-check`)
| Check | Result |
|---|---|
| Look-ahead | PASS for next-open entries. CAVEAT: gap rules use the open they trade at; close-to-close versions need the signal a few minutes early |
| Costs | 15 and 30 bps a round trip; no financing or tax |
| Fills | CAVEAT: official open and close prices assumed |
| Survivorship | CAVEAT: only funds and sectors that exist today; biotech uses IBB to 2008, XBI after |
| Overfitting | 52 ideas counted; confirmation limit 0.05/52. IBS, overnight returns and the trend filter were partly seen before on data from 2009 |
| Data | Index funds: 0 duplicates, 0 bad bars. QQQ, TQQQ and SQQQ not used |
| Reproducibility | Scripts in `edge_search_2026-12-22_code/`; price files are not in the repo (`getidx.py`, `get2.py` download the index, VIX and hourly data; Fed dates come from federalreserve.gov; the leveraged-fund history is the same as for the profit research) |
