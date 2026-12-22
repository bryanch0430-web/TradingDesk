# Edge search: candidates and pass rules, fixed before any result was seen (2026-12-22)

**Goal.** Find effects the desk AI could use. Long-only, 3x equity funds (S&P 500, semiconductors, technology, financials, biotech, small caps, energy); QQQ, TQQQ, SQQQ excluded.
**Signals** come from the 1x index fund (SPY, SMH, XLK, XLF, IBB to 2008 then XBI, IWM, XLE), daily bars up to the close of day t. Entry is the open of day t+1. Returns are in 3x units (3 x the index fund's return); inverse = -3x.
**Costs.** 15 bps a round trip in 3x units; stress 30 bps.
**Windows.** Discovery 2009-2019. Confirmation A 2000-2008, B 2020-01 to 2025-10-15, C 2025-10-16 to 2026-12-18. Already partly seen: IBS on B and C, trend filter on B. A is new.
**Statistics.** Pooled mean per trade; standard error clustered by day, Newey-West over the holding period.

## Entry candidates (h = trading days held, exit at the close of day t+h)
Trend up = close above its 200-day mean. Vol = 20-day standard deviation. High vol = above its own 252-day median. IBS = (C-L)/(H-L).

| Id | Buy bull unless stated | h |
|---|---|---|
| E1 | IBS < 0.2 | 1 |
| E2 | IBS < 0.2, trend up | 1 |
| E3 | IBS < 0.2, high vol | 1 |
| E4 | IBS < 0.2 in 5 or more of the 7 sectors | 1 |
| E5 | IBS < 0.2, opens below the close (gap down) | 1 |
| E6 | RSI(2) < 10, trend up | 3 |
| E7 | Three lower closes in a row, trend up | 3 |
| E8 | Day return below -2 vol | 1 |
| E9 | 20-day closing high, trend up | 5 |
| E10 | Top 2 of 7 by 63-day return, trend up | 5 |
| E11 | Trend up, vol below its 252-day median | 5 |
| E12 | Last trading day of the month to the third of the next | 4 |
| E13 | Day before an exchange holiday | 1 |
| E14 | Monday closed lower: buy Tuesday | 1 |
| E15 | VIX closes 10% or more above its 10-day mean | 3 |
| E16 | Day before a scheduled FOMC decision (open) to the decision-day close | 2 |
| E17 | Gap up over 0.5 vol at the open: bull | 1 |
| E18 | Gap down over 0.5 vol at the open: bull (reversal) | 1 |
| E19 | Inverse: IBS > 0.8, trend down | 1 |
| E20 | Inverse: 20-day closing low, trend down | 3 |

## Free decisions (position already held at the close: sell at the close, or at the next open)
No extra trade, so no cost is charged. Return = close t to open t+1.
X1 bull always; X2 bull trend up; X3 bull trend down; X4 bull IBS < 0.2; X5 bull IBS > 0.8; X6 bull high vol; X7 bull before a weekend; X8 inverse always; X9 inverse trend down; X10 inverse IBS < 0.2; X11 inverse IBS > 0.8.

## Hourly candidates (about 2 years of 1-hour bars; first half discovery, second half confirmation; exit at the close)
Move = return since the prior close in units of vol; buy bull if > +0.5, inverse if < -0.5.
H1 at 10:30; H2 at 12:30; H3 at 14:30; H4 at 10:30, first hour reverses the gap: follow the first hour; H5 at 10:30, first hour extends the gap: follow it.

## Pass rules
1. Discovery: net mean > 0 with t >= 2, and mean above the average same-length trade in the same funds.
2. Confirmation (only for those that pass 1): net mean > 0 in A, B and C, and pooled A+B+C one-sided p below 0.05 after Holm over the promoted ideas.
3. Pass at 30 bps means "strong"; only at 15 bps means "thin".
For free decisions replace "net mean" by the return itself. All candidates are reported, also the failures.

# Round 2, fixed after round 1 was seen and before round 2 was run

Same windows, costs, statistics and pass rules. Because round 1 had 36 ideas and this adds 16, a pass here also needs a one-sided confirmation p below 0.05/52.
Partly seen already: N1, N2, N3 and N8 reuse signals whose overnight return was seen in round 1.
"Night" = buy at close t, sell at open t+1, cost charged (the desk would buy just before its cutoff 30 minutes before the close). "Night+day" = buy at close t, sell at close t+1. h = as in round 1 (next open).

| Id | Rule | Holding |
|---|---|---|
| N1 | IBS < 0.2, trend up | night |
| N2 | IBS < 0.1 | night |
| N3 | IBS < 0.2 in 5 or more sectors | night |
| N4 | VIX 10% above its 10-day mean | night |
| N5 | Night before a scheduled FOMC decision day | night |
| N6 | Last trading night of the month | night |
| N7 | Day return below -1 vol, trend up | night |
| N8 | Top 2 of 7 by 63-day return, trend up | night |
| N9 | IBS < 0.2 in 5 or more sectors | night+day |
| N10 | RSI(2) < 10, trend up | night+day |
| N11 | Lowest 5-day return of the 7 sectors, trend up | h=5 |
| N12 | Best day return of the 7 sectors, above +1 vol | h=1 |
| N13 | Gold (2x units), trend up | night |
| N14 | Silver (2x units), trend up | night |
| N15 | Treasury bonds (3x units), last 5 trading days of the month | h=5 |
| N16 | Gold (2x units), 20-day high, trend up | h=5 |

**Pool check.** What the passing rules earn on the whole account at full investment, and the share of days at or above +1%.
