# Holding time vs cost: rules, written 2026-12-24 BEFORE any return was computed
(Only a data-quality pass, dq.py, was run before this file.) Tested idea number 57. One specification; no variants are searched.
Question: exit policy only. There is no entry signal: every fund-day is an entry, so nothing here measures skill.

Data: adjusted daily bars. Bull funds UPRO/SPY SOXL/SMH TECL/XLK FAS/XLF LABU/XBI TNA/IWM ERX/XLE. LABU starts 2015-05, so its index is
XBI throughout (it tracks biotech select, IBB not used). No inverse-fund files exist: inverse funds are NOT studied and NOT synthesised.
ERX is 3x to 2020-03 and 2x after; it is kept as it traded.
Entry: open of t, for every fund-day from 2010-01-04 with a defined state, a 20-day volatility and a bar on t+19 (same sample for all exits).
State: index close(t-1) > or <= mean of its 200 closes t-200..t-1. Nothing from day t is used.
Exits: C0 close t; O1 open t+1; C1 C2 C4 C9 C19 closes of t+1, 2, 4, 9, 19.
Gross = exit/entry-1. Net = gross - cost, cost 0.75%, 1.10%, 2.00% of the position. 1.10% is the main one.
Mean: equal weight per fund-day. SE: residuals summed by calendar date (cluster by date), then Newey-West (Bartlett) over the full
SPY calendar, lag = max(5, 2h), h = nights held. Check: circular block bootstrap of dates, block 40 days, 2000 draws, seed 1.
Also: share of trades with net > 0, 5th percentile and worst single gross trade.
Periods by entry date: 2010-2015, 2016-2020, 2021-2026.
"Statistically solid" (fixed now): net mean at 1.10% > 0 with t >= 2 in EACH period AND pooled t >= 3.33 (two-sided 0.05/57).
(a) Break-even: smallest close exit k in 0..60 with mean gross >= cost; also smallest k where mean - 2 SE >= cost. Pooled and per period.
    Descriptive only. For k > 19 the sample needs a bar on t+k.
(b) Stop: level = entry*(1 - m*s), m = 1, 2; s = std of the fund's 20 close-to-close returns to t-1. Fixed, not trailing. Day t: low <= level
    fills at the level. Later days to the exit day: open <= level fills at the open, else low <= level fills at the level. No extra slippage
    (favourable to the stop). O1: exit at the open t+1 unless stopped on t.
(c) Net per session of capital = mean net / sessions used (C0 1, O1 1, Ck k+1).
(d) Market exposure: basket = equal-weight mean, over ALL funds with data that day, of the same open-to-exit trade on the same dates.
    d1 same windows: excess = trade - b*basket, b = pooled OLS slope (exposure); mean excess with SE as above.
    d2 state timing: mean in the state minus mean over all fund-days for the same exit.
    d3 always-hold: mean daily close-to-close basket return over all days, times nights held, as the plain-exposure yardstick.
Checks: state recomputed from data truncated at t-1; slow loop recomputation of random trades; duplicates; bad bars; |daily move| > 40% listed.

## Amended before any return was computed (2026-12-24)
(a) By state too. First k with mean gross >= cost AND whether it stays above for every later k to 60. k > 19 uses a different sample.
(c) With stops, divide by the sessions actually held.
(d) d1 is close to zero by construction (every fund-day is a trade): footnote only. d2 gets the same date-clustered Newey-West SE.
    d3 yardstick = sessions held * basket mean open-to-close + nights held * basket mean close-to-open, over all days of the same
    period (2010+), state ignored. Share explained = yardstick / gross.
Tails: gross, before cost, also for the stop rows. Bootstrap only for net at 1.10%, no stop, pooled.
