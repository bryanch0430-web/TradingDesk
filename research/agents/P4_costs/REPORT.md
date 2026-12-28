# costs.py: cost of one order in a US stock, 2004-2020

Agent P4_costs, 2026-12-28. W = `C:/Users/Bryan/Documents/S3-event-research/.claude/worktrees/pead`.
No price reaction to any earnings event was computed or looked at. Only dollar volume, price level and cost.

## 1. Answer

- `costs.py` is ready: 41 tests pass, `ruff check` is clean, one million orders take about half a second.
- **Fees are solid.** They reproduce the broker's published examples and the fee tables of both earlier cost reports.
- **The spread is an estimate.** It is built from published averages by dollar volume and year, not from quotes of the stock itself.
- Round trip of USD 1,280 on Fixed, buy and sell at the open, 1x, typical stock (median over stock-days above
  USD 5 and USD 5 million a day): **0.36-0.52% in 2004-2017, 0.67% in 2018-2019, 0.71% in 2020**. On Tiered: 0.28-0.45%, 0.59% and 0.63%.
- **The step up in 2018 is not a market fact.** No printed table covers 2018-2020. By the rule "prefer the more expensive figure"
  the module takes the SEC table of early 2022 there. With the 2016 table (`model='in_period'`) the median is 0.42-0.43% in 2018-2019.
  A test that splits at 2018 would mistake this step for a fading edge. **The lead must choose one before any result is seen** (section 7, choice 1).

## 2. Interface

```python
from costs import cost, half_spread_bps
cost(side, shares, price, date, adv_usd, plan='fixed', mult=1.0, k_spread=1.0, *,
     schedule='2026', fill='open', model='dearest') -> dict(commission, exchange, regulatory, spread, total)
half_spread_bps(price, date, adv_usd, fill='open', model='dearest') -> array of bps, one side, before multipliers
```

- USD for one order. A round trip is one 'buy' call plus one 'sell' call. Scalars or arrays, numpy or pandas columns.
- `price` = real price of that day (not split-adjusted), `shares` = whole shares, `adv_usd` = trailing 60-day median dollar volume.
- `mult` multiplies every part, `k_spread` the spread only. The returned parts are already multiplied and add up to `total`.
- An error is raised for dates outside 2004-01-01 to 2020-12-31, part shares, a price or volume that is zero or missing, and unknown options.
- `adv.py`: `trailing_adv(con, source, first, last, window=60)` gives `adv_usd` for each symbol and day from the 60 rows before that day.
  Run for all years: `W/data/research/agents/P4_costs/adv60_YYYY.parquet` with columns ticker, d, adv60 (USD), n60 (rows in the window),
  first_day (first date in the window). Windows are short until March 2004: the data start on 2004-01-02.

| Option | Value | Meaning | Tiered exchange fee per share |
|---|---|---|---:|
| fill | `open` (default) | market order in the first minutes | 0.0030 |
| | `auction` | filled in an opening or closing auction | 0.0016 |
| | `after0935` | market order from 09:35 | 0.0030 |
| | `day` | market order at an average time of the day | 0.0030 |
| model | `dearest` (default) | 2018-2020: dearer of the 2016 and Q1 2022 tables | |
| | `in_period` | 2018-2020: the 2016 table | |
| schedule | `2026` (default) | today's broker fees in every year | |
| | `historical` | the broker's archived pages | |

## 3. Fees and their sources

| Item | Fixed | Tiered | Source |
|---|---|---|---|
| Commission | 0.005 a share, min 1.00, max 1% of value | 0.0035, min 0.35, max 1% | IBKR HK stock page, read 2026-12-28 by two agents. The maximum beats the minimum (note on the page) |
| Exchange | included | 0.0030, or 0.0016 in an auction | IBKR HK exchange pages: dearest listing exchange (Nasdaq) |
| Clearing | included | 0.0002 a share, max 0.5% of value | same stock page |
| Pass-through | none | commission x 0.000738 | same page: 0.000175 + 0.000563 (the first report rounded the second to 0.00056) |
| Audit trail | 0.000003 a share, both sides | same | same page; sits in `exchange`, so `regulatory` is zero for a purchase |
| SEC Section 31 | by trade date, sales only | same | Federal Register, `K_costs/sec31_rates.csv`; 5.60 to 41.80 per million in 2005-2020 |
| FINRA TAF | by trade date, sales only | same | Federal Register, `K_costs/taf_rates.csv` |

- Where only a range of start days is known, a lower rate starts on the last and a higher rate on the first possible day (dearer). Effect below 0.3 bps.
- **Still open: does the Fixed price really include exchange fees?** One footnote of the IBKR page can be read either way (V_costs section 3). If it does not, a round trip
  costs 0.12 points more at a price of 5, 0.06 at 10, 0.02 at 25 and 0.01 at 50 (0.0030 a share, both sides). The first real fill will show it.
- **Historical schedule.** Fixed: 2004-2005 0.01 up to 500 shares then 0.005; from 2006 0.005; minimum 1.00 throughout. Tiered: minimum 0.70 until
  2015-08-16, then 0.35. Between two archived pages the dearer terms are kept. 2004 has no page and takes the terms of 2005.
  The maximum was 0.2% (2005) and 0.5% (2011-2017 pages); for USD 1,280 it binds only below a price of 5 (2005) or 1 (later).
  There was no Tiered plan on the 2005 page: 2004-2005 take the terms of 2006. **Only the commission changes with this option**; exchange, clearing,
  pass-through and audit-trail fees stay at their 2026 values, because no older figures were collected.
  Regulatory fees are charged on both plans, although the older Fixed price included them (at most 0.6 bps too much above a price of 5).

## 4. Spread

`half-spread of one side = max(all-day figure, half of a one-cent tick) + opening surcharge`

**All-day figure, by dollar volume and year.** Full spreads were halved. Means were used, not medians (dearer).

| Source | What it gives | Use |
|---|---|---|
| Bogousslavsky and Collin-Dufresne, draft of Dec 2019, Table 1 | mean effective spread of the smallest, middle and largest fifth, even years 2004-2016. Median dollar volume of the outer fifths: 0.28 and 41.34 million (2002), 0.61 and 111.68 (2017) | Curve of each year through three points, straight lines in logs, flat above the largest |
| Jahan-Parvar and Zikes, FEDS 2019-051, Table 4 | mean dollar volume and full spread, Oct 2003-Dec 2017: 8.6 million / 19.98 bps, 30.1 / 9.07, 150.3 / 6.07, 609.8 / 4.29 | Second curve, moved to each year by the first source. The dearer of the two counts |
| SEC, Federal Register 2022-27617, Table 9, Q1 2022 | nine half-spreads by price group and share volume, not S&P 500 | 2018-2020 only, `model='dearest'` |

- The SEC table has no dollar volumes. I measured them for the same nine groups on the 2020 daily bars. **The nine figures then fall on one line**
  (R2 0.88): 19.1 bps x (dollar volume / 10 million)^-0.38. So its price groups are mostly volume groups, and no separate price rule is needed.
  Single cells miss the line by a factor of 0.63 to 1.47. The dollar volumes are dollar-weighted medians of 2020 (the sample year is 2022, which is closed to this study),
  and S&P 500 members were removed with the project's list of 578 large companies, which is not a list of members at that date.
- **The SEC line is too dear for S&P 500 stocks.** It was fitted without them and is charged to every stock: 8.0 bps at USD 100 million a day, while the same
  SEC table shows 1.3 to 2.5 bps for S&P 500 stocks. The module has no index membership, so it cannot tell them apart.
- Odd years take the dearer of the two printed neighbours; 2017-2019 have only one, 2016. For 2007 the rule takes 2008. The evidence is mixed: Figure 1 of the draft
  shows the median spread of 2007 no higher than in 2006, while the volatility index rose from 12.8 to 17.5.
- 2020 has no table: the 2016 curve times 1.74 (2008 over the 2010-2016 mean, largest fifth). My assumption. The volatility index points the same way:
  yearly mean 29.3 in 2020 against 15.8 in 2016, a ratio of 1.85.

**Opening surcharge** (`fill='open'`): the larger of
- the all-day figure once more (factor 2; confirmed only for large stocks at 09:35-09:40, 1.4x in 2006 and 1.9x in 2016), and
- the extra that large stocks paid from 09:30 to 09:35 in Figure 9 of the draft (chart read again by me: 11.7 bps full in 2006, 21.1 in 2016):
  3.2 bps a side in 2006, 6.1 in 2012, 8.7 in 2016. Its ratio to the all-day median is interpolated between 2006 and 2016, held flat outside, and added for every size.

The second part binds for stocks above roughly USD 10 to 20 million a day from 2010 on. It may be too high: that first bar probably contains the opening auction print.
`auction` and `after0935` use factor 2 only.

## 5. Checks on real data

`check_volume.py`, outputs `check_A.txt` to `check_E.txt` in `W/data/research/agents/P4_costs/`.

- **Dollar volume in the minute set is complete enough.** Against Yahoo close x volume for 455 to 644 surviving stocks and funds the yearly median ratio is
  0.962 to 0.986, stable from 2004 to 2020 (IBM 0.958-0.990, SPY 0.918-0.980). No tier shift. It covers 09:30 to 16:15.
- **Early 2004 looks normal.** January, February and March: 20, 19 and 23 sessions for both SPY and IBM, 390 one-minute bars a day (median), every day starts at 09:30.
  Monthly median of dollar volume against Yahoo: SPY 0.982, 1.007, 1.000; IBM 1.000, 0.998, 1.005. Lowest single day: SPY 0.79 in January.
- **All 204 monthly files hold exactly the sessions of the exchange calendar**, including the months whose download was resumed.
- **The dollar-volume scale is right for liquid stocks and uncertain below.** My own sort of operating companies gives 133 million for the largest fifth in 2017
  (published: 112). For the smallest it gives 2.2 against 0.61, because I can only sort by dollar volume and the paper sorted by market value.
  The middle point (8.3 million in 2017) is the geometric mean of the published outer two; my sort gives 15.4.
- **One independent check of the middle:** small caps in the 2016 tick pilot (Rindi and Werner, Table 1) traded about USD 5 million a day with a full
  effective spread of 17-20 bps. The module gives 19.6 at that volume in 2016.
- **Auction impact model** (Goyal, Jegadeesh and Wu, Nasdaq, small stocks, my calculation for USD 1,280): coefficients read from a table that the text extraction scrambled (V_costs section 4), far below the order sizes it was fitted on:
  28.8 bps at 2 million a day, 18.2 at 5, 12.9 at 10, 8.2 at 25,
  5.8 at 50. `fill='auction'` gives 25.7, 15.4, 14.0, 7.9, 6.2 in 2012. Same order; slightly lower below 5 million a day.

**What the module charges in practice.** Operating companies, price 5 to 1,280, trailing volume of USD 5 million or more from at least 40 rows, 5% sample of stock-days. No events involved.

| Year | Stock-days | Volume, USD million: p25 p50 p75 | Fixed %, p25 p50 p75 | Tiered %, p50 | Fixed %, p50, in_period |
|---|---:|---|---|---:|---:|
| 2004 | 12946 | 8.4 16.5 39.5 | 0.39 0.52 0.71 | 0.45 | 0.52 |
| 2005 | 17896 | 8.9 17.0 41.7 | 0.39 0.52 0.70 | 0.44 | 0.52 |
| 2006 | 20616 | 9.5 18.7 47.9 | 0.34 0.44 0.58 | 0.36 | 0.44 |
| 2007 | 22012 | 10.2 21.3 56.4 | 0.39 0.47 0.65 | 0.40 | 0.47 |
| 2008 | 20502 | 11.1 25.3 72.8 | 0.38 0.44 0.63 | 0.38 | 0.44 |
| 2009 | 16596 | 11.2 25.5 72.3 | 0.38 0.44 0.63 | 0.38 | 0.44 |
| 2010 | 17981 | 11.5 26.5 75.2 | 0.33 0.36 0.44 | 0.28 | 0.36 |
| 2011 | 19036 | 11.4 26.2 73.3 | 0.35 0.37 0.44 | 0.29 | 0.37 |
| 2012 | 18242 | 11.0 25.6 71.1 | 0.34 0.37 0.43 | 0.29 | 0.37 |
| 2013 | 20087 | 10.8 25.6 68.2 | 0.38 0.40 0.50 | 0.32 | 0.40 |
| 2014 | 22208 | 11.4 25.9 70.9 | 0.38 0.40 0.49 | 0.32 | 0.40 |
| 2015 | 23087 | 11.5 26.0 74.4 | 0.41 0.44 0.50 | 0.35 | 0.44 |
| 2016 | 22335 | 11.8 27.9 78.0 | 0.40 0.43 0.49 | 0.35 | 0.43 |
| 2017 | 22211 | 12.2 28.1 79.2 | 0.40 0.43 0.48 | 0.34 | 0.43 |
| 2018 | 23346 | 12.8 29.4 86.1 | 0.51 0.67 0.86 | 0.59 | 0.42 |
| 2019 | 22973 | 12.8 28.7 87.7 | 0.51 0.67 0.86 | 0.59 | 0.43 |
| 2020 | 23122 | 13.4 32.4 92.9 | 0.63 0.71 0.85 | 0.63 | 0.61 |

## 6. Tables

USD 1,280, whole shares, buy and sell at the same price on 1 July of the year, percent of the value bought, `mult=1`, `fill='open'`, `model='dearest'` and the 2026 schedule unless stated.

**Fixed, 2006, round trip in %**

| Price \ USD million a day | 2 | 5 | 10 | 25 | 50 | 100 | 500 |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 5 | 0.69 | 0.65 | 0.61 | 0.52 | 0.49 | 0.48 | 0.47 |
| 10 | 0.64 | 0.60 | 0.56 | 0.39 | 0.35 | 0.33 | 0.33 |
| 25 | 0.64 | 0.60 | 0.56 | 0.39 | 0.34 | 0.31 | 0.29 |
| 50 | 0.65 | 0.60 | 0.57 | 0.39 | 0.34 | 0.31 | 0.30 |
| 100 | 0.65 | 0.61 | 0.57 | 0.40 | 0.35 | 0.32 | 0.30 |
| 400 | 0.65 | 0.61 | 0.57 | 0.40 | 0.35 | 0.32 | 0.30 |

**Fixed, 2008, round trip in %**

| Price \ USD million a day | 2 | 5 | 10 | 25 | 50 | 100 | 500 |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 5 | 0.93 | 0.75 | 0.70 | 0.54 | 0.52 | 0.52 | 0.52 |
| 10 | 0.88 | 0.71 | 0.66 | 0.44 | 0.39 | 0.38 | 0.38 |
| 25 | 0.88 | 0.71 | 0.66 | 0.44 | 0.39 | 0.37 | 0.36 |
| 50 | 0.88 | 0.71 | 0.66 | 0.44 | 0.39 | 0.37 | 0.36 |
| 100 | 0.89 | 0.72 | 0.67 | 0.45 | 0.40 | 0.38 | 0.37 |
| 400 | 0.89 | 0.72 | 0.67 | 0.45 | 0.40 | 0.38 | 0.37 |

**Fixed, 2012, round trip in %**

| Price \ USD million a day | 2 | 5 | 10 | 25 | 50 | 100 | 500 |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 5 | 0.72 | 0.56 | 0.55 | 0.53 | 0.53 | 0.53 | 0.53 |
| 10 | 0.67 | 0.47 | 0.44 | 0.38 | 0.38 | 0.38 | 0.38 |
| 25 | 0.67 | 0.47 | 0.44 | 0.36 | 0.34 | 0.33 | 0.33 |
| 50 | 0.68 | 0.47 | 0.44 | 0.36 | 0.35 | 0.34 | 0.33 |
| 100 | 0.68 | 0.48 | 0.45 | 0.37 | 0.35 | 0.34 | 0.34 |
| 400 | 0.68 | 0.48 | 0.45 | 0.37 | 0.35 | 0.34 | 0.34 |

**Fixed, 2018, round trip in %**

| Price \ USD million a day | 2 | 5 | 10 | 25 | 50 | 100 | 500 |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 5 | 1.61 | 1.20 | 0.97 | 0.74 | 0.62 | 0.58 | 0.58 |
| 10 | 1.57 | 1.15 | 0.92 | 0.70 | 0.57 | 0.49 | 0.43 |
| 25 | 1.57 | 1.15 | 0.92 | 0.70 | 0.57 | 0.49 | 0.42 |
| 50 | 1.57 | 1.16 | 0.93 | 0.70 | 0.58 | 0.50 | 0.42 |
| 100 | 1.58 | 1.16 | 0.93 | 0.71 | 0.58 | 0.50 | 0.43 |
| 400 | 1.58 | 1.16 | 0.93 | 0.71 | 0.58 | 0.50 | 0.43 |

**Tiered, 2006, round trip in %**

| Price \ USD million a day | 2 | 5 | 10 | 25 | 50 | 100 | 500 |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 5 | 0.76 | 0.71 | 0.68 | 0.59 | 0.56 | 0.55 | 0.54 |
| 10 | 0.62 | 0.58 | 0.54 | 0.36 | 0.33 | 0.31 | 0.30 |
| 25 | 0.57 | 0.53 | 0.49 | 0.31 | 0.26 | 0.23 | 0.22 |
| 50 | 0.56 | 0.51 | 0.47 | 0.30 | 0.25 | 0.22 | 0.21 |
| 100 | 0.55 | 0.51 | 0.47 | 0.29 | 0.24 | 0.22 | 0.20 |
| 400 | 0.55 | 0.50 | 0.47 | 0.29 | 0.24 | 0.21 | 0.20 |

**Tiered, 2008, round trip in %**

| Price \ USD million a day | 2 | 5 | 10 | 25 | 50 | 100 | 500 |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 5 | 0.99 | 0.82 | 0.77 | 0.61 | 0.59 | 0.59 | 0.59 |
| 10 | 0.86 | 0.68 | 0.64 | 0.42 | 0.36 | 0.35 | 0.35 |
| 25 | 0.81 | 0.63 | 0.58 | 0.36 | 0.31 | 0.29 | 0.28 |
| 50 | 0.79 | 0.62 | 0.57 | 0.35 | 0.30 | 0.28 | 0.27 |
| 100 | 0.79 | 0.61 | 0.57 | 0.35 | 0.29 | 0.28 | 0.27 |
| 400 | 0.78 | 0.61 | 0.56 | 0.34 | 0.29 | 0.27 | 0.26 |

**Tiered, 2012, round trip in %**

| Price \ USD million a day | 2 | 5 | 10 | 25 | 50 | 100 | 500 |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 5 | 0.79 | 0.63 | 0.61 | 0.60 | 0.60 | 0.60 | 0.60 |
| 10 | 0.65 | 0.45 | 0.42 | 0.36 | 0.36 | 0.36 | 0.36 |
| 25 | 0.60 | 0.39 | 0.36 | 0.28 | 0.27 | 0.26 | 0.25 |
| 50 | 0.58 | 0.38 | 0.35 | 0.27 | 0.26 | 0.25 | 0.24 |
| 100 | 0.58 | 0.38 | 0.35 | 0.27 | 0.25 | 0.24 | 0.24 |
| 400 | 0.58 | 0.37 | 0.34 | 0.26 | 0.25 | 0.24 | 0.23 |

**Tiered, 2018, round trip in %**

| Price \ USD million a day | 2 | 5 | 10 | 25 | 50 | 100 | 500 |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 5 | 1.68 | 1.27 | 1.04 | 0.81 | 0.69 | 0.65 | 0.65 |
| 10 | 1.54 | 1.13 | 0.90 | 0.68 | 0.55 | 0.47 | 0.41 |
| 25 | 1.49 | 1.08 | 0.85 | 0.62 | 0.50 | 0.42 | 0.34 |
| 50 | 1.48 | 1.06 | 0.83 | 0.61 | 0.48 | 0.40 | 0.33 |
| 100 | 1.47 | 1.06 | 0.83 | 0.61 | 0.48 | 0.40 | 0.33 |
| 400 | 1.47 | 1.06 | 0.83 | 0.60 | 0.48 | 0.40 | 0.32 |

**Fixed, 2018, model='in_period', round trip in %**

| Price \ USD million a day | 2 | 5 | 10 | 25 | 50 | 100 | 500 |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 5 | 0.88 | 0.60 | 0.58 | 0.58 | 0.58 | 0.58 | 0.58 |
| 10 | 0.83 | 0.55 | 0.50 | 0.43 | 0.43 | 0.43 | 0.43 |
| 25 | 0.83 | 0.55 | 0.50 | 0.43 | 0.41 | 0.39 | 0.38 |
| 50 | 0.84 | 0.55 | 0.50 | 0.43 | 0.41 | 0.40 | 0.38 |
| 100 | 0.84 | 0.56 | 0.51 | 0.44 | 0.42 | 0.40 | 0.39 |
| 400 | 0.84 | 0.56 | 0.51 | 0.44 | 0.42 | 0.40 | 0.39 |

**Fixed, 2018, price 50: all-day, auction, 09:35 and open fills, both models, round trip in %**

| Fill, model | 2 | 5 | 10 | 25 | 50 | 100 | 500 |
|---:|---:|---:|---:|---:|---:|---:|---:|
| day, in_period | 0.50 | 0.36 | 0.33 | 0.25 | 0.23 | 0.22 | 0.21 |
| day, dearest | 0.87 | 0.66 | 0.54 | 0.43 | 0.37 | 0.32 | 0.25 |
| auction, in_period | 0.84 | 0.55 | 0.49 | 0.35 | 0.31 | 0.28 | 0.26 |
| auction, dearest | 1.57 | 1.16 | 0.93 | 0.70 | 0.58 | 0.48 | 0.33 |
| after0935, in_period | 0.84 | 0.55 | 0.49 | 0.35 | 0.31 | 0.28 | 0.26 |
| after0935, dearest | 1.57 | 1.16 | 0.93 | 0.70 | 0.58 | 0.48 | 0.33 |
| open, in_period | 0.84 | 0.55 | 0.50 | 0.43 | 0.41 | 0.40 | 0.38 |
| open, dearest | 1.57 | 1.16 | 0.93 | 0.70 | 0.58 | 0.50 | 0.42 |

**Half-spread of one side at the open, bps, price 50**

| Year | 2 | 5 | 10 | 25 | 50 | 100 | 500 |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 2004 | 29.3 | 27.4 | 24.9 | 14.0 | 10.9 | 9.2 | 8.3 |
| 2005 | 29.3 | 27.4 | 24.9 | 14.0 | 10.9 | 9.2 | 8.3 |
| 2006 | 24.2 | 22.1 | 20.1 | 11.3 | 8.8 | 7.4 | 6.7 |
| 2007 | 36.2 | 27.4 | 25.0 | 14.0 | 11.4 | 10.5 | 10.1 |
| 2008 | 36.2 | 27.4 | 25.0 | 14.0 | 11.4 | 10.5 | 10.1 |
| 2009 | 36.2 | 27.4 | 25.0 | 14.0 | 11.4 | 10.5 | 10.1 |
| 2010 | 23.1 | 16.5 | 15.1 | 9.6 | 8.6 | 8.1 | 7.8 |
| 2011 | 25.7 | 16.5 | 15.1 | 10.4 | 9.4 | 8.9 | 8.6 |
| 2012 | 25.7 | 15.4 | 14.0 | 10.1 | 9.2 | 8.7 | 8.5 |
| 2013 | 32.7 | 19.5 | 17.8 | 12.0 | 11.0 | 10.3 | 9.4 |
| 2014 | 32.7 | 19.5 | 17.8 | 12.0 | 11.0 | 10.3 | 9.4 |
| 2015 | 33.7 | 19.6 | 17.8 | 13.7 | 12.6 | 12.0 | 11.1 |
| 2016 | 33.7 | 19.6 | 17.0 | 13.4 | 12.4 | 11.8 | 11.1 |
| 2017 | 33.7 | 19.6 | 17.0 | 13.4 | 12.4 | 11.8 | 11.1 |
| 2018 | 70.4 | 49.7 | 38.2 | 27.0 | 20.7 | 16.7 | 13.1 |
| 2019 | 70.4 | 49.7 | 38.2 | 27.0 | 20.7 | 16.7 | 13.1 |
| 2020 | 70.4 | 49.7 | 38.2 | 28.7 | 25.6 | 23.2 | 19.5 |

**All-day half-spread, bps, price 50**

| Year | 2 | 5 | 10 | 25 | 50 | 100 | 500 |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 2004 | 14.6 | 13.7 | 12.5 | 7.0 | 5.5 | 4.6 | 4.1 |
| 2005 | 14.6 | 13.7 | 12.5 | 7.0 | 5.5 | 4.6 | 4.1 |
| 2006 | 12.1 | 11.0 | 10.1 | 5.6 | 4.4 | 3.7 | 3.3 |
| 2007 | 18.1 | 13.7 | 12.5 | 7.0 | 5.5 | 4.6 | 4.1 |
| 2008 | 18.1 | 13.7 | 12.5 | 7.0 | 5.5 | 4.6 | 4.1 |
| 2009 | 18.1 | 13.7 | 12.5 | 7.0 | 5.5 | 4.6 | 4.1 |
| 2010 | 11.5 | 8.3 | 7.5 | 4.2 | 3.3 | 2.8 | 2.5 |
| 2011 | 12.8 | 8.3 | 7.5 | 4.2 | 3.3 | 2.8 | 2.5 |
| 2012 | 12.8 | 7.7 | 7.0 | 3.9 | 3.1 | 2.6 | 2.3 |
| 2013 | 16.3 | 9.8 | 8.9 | 5.0 | 3.9 | 3.3 | 2.3 |
| 2014 | 16.3 | 9.8 | 8.9 | 5.0 | 3.9 | 3.3 | 2.3 |
| 2015 | 16.9 | 9.8 | 8.9 | 5.0 | 3.9 | 3.3 | 2.4 |
| 2016 | 16.9 | 9.8 | 8.2 | 4.6 | 3.6 | 3.0 | 2.4 |
| 2017 | 16.9 | 9.8 | 8.2 | 4.6 | 3.6 | 3.0 | 2.4 |
| 2018 | 35.2 | 24.9 | 19.1 | 13.5 | 10.4 | 8.0 | 4.3 |
| 2019 | 35.2 | 24.9 | 19.1 | 13.5 | 10.4 | 8.0 | 4.3 |
| 2020 | 35.2 | 24.9 | 19.1 | 13.5 | 10.4 | 8.0 | 4.3 |

**Parts of a round trip in USD, 2012, USD 25 million a day**

| Plan, price | commission | exchange | regulatory | spread | total | % |
|---:|---:|---:|---:|---:|---:|---:|
| fixed, 5 | 2.56 | 0.00 | 0.06 | 4.13 | 6.75 | 0.53 |
| fixed, 10 | 2.00 | 0.00 | 0.04 | 2.85 | 4.90 | 0.38 |
| fixed, 25 | 2.00 | 0.00 | 0.03 | 2.57 | 4.60 | 0.36 |
| fixed, 50 | 2.00 | 0.00 | 0.03 | 2.52 | 4.55 | 0.36 |
| fixed, 100 | 2.00 | 0.00 | 0.03 | 2.42 | 4.44 | 0.37 |
| fixed, 400 | 2.00 | 0.00 | 0.03 | 2.42 | 4.44 | 0.37 |
| tiered, 5 | 1.79 | 1.64 | 0.06 | 4.13 | 7.62 | 0.60 |
| tiered, 10 | 0.90 | 0.82 | 0.04 | 2.85 | 4.61 | 0.36 |
| tiered, 25 | 0.70 | 0.33 | 0.03 | 2.57 | 3.63 | 0.28 |
| tiered, 50 | 0.70 | 0.16 | 0.03 | 2.52 | 3.41 | 0.27 |
| tiered, 100 | 0.70 | 0.08 | 0.03 | 2.42 | 3.22 | 0.27 |
| tiered, 400 | 0.70 | 0.02 | 0.03 | 2.42 | 3.16 | 0.26 |

**Stress: Fixed, 2012, price 25, round trip in %**

| mult | 2 | 5 | 10 | 25 | 50 | 100 | 500 |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 1.0 | 0.67 | 0.47 | 0.44 | 0.36 | 0.34 | 0.33 | 0.33 |
| 1.5 | 1.01 | 0.70 | 0.66 | 0.54 | 0.52 | 0.50 | 0.49 |
| 2.0 | 1.35 | 0.93 | 0.88 | 0.72 | 0.69 | 0.67 | 0.66 |

## 7. Choices the lead should fix in the preregistration

1. **`model` for 2018-2020.** `dearest` follows the instruction to prefer the dearer figure. `in_period` is the better estimate in my view: the volatility index averaged 16.6 and
   15.4 in 2018 and 2019 against 15.8 in 2016. The 2016 table and the 2016 tick-pilot figures agree with each other, and the S&P 1500 average for 2003-2017 is close to them. The all-day
   figure from the 2016 table is 34 to 55% of the SEC line (price 50, USD 2 to 500 million). Whichever is chosen, use it for the whole study.
2. **`fill`.** It must match the price the back-test uses: `auction` for the official opening print, `open` for the 09:30-09:35 average, `after0935` for a later one. The first regular price in the minute
   set (`o`) was not checked against the official auction price.
3. **Plan.** Fixed or Tiered. Which plan the account has was not checked. Tiered saves about 0.1 points per round trip at prices of 25 and above.
4. **SEC fee and TAF by trade date**, also under the 2026 schedule. The alternative is today's rate (20.60 per million and 0.000195). Effect: below 0.005% of the trade at a price of 5 or more.
5. **`mult` scales fees as well**, as asked. Both earlier reports advise scaling the spread only (`k_spread`).
6. **Volume floor of the universe.** Below USD 5 million a day the cost is both high and least certain.
7. Exit at the open (assumed in the tables) or in the closing auction (`fill='auction'` for the sale).
8. What to do when one share costs more than USD 1,280, and with cash left over by whole shares.
9. Rules inside the code, marked [A] there; each can be kept as it is, but should be named:
   - the middle point of each yearly curve lies at the geometric mean of the outer two dollar volumes;
   - dollar volumes of the points move in a straight line in logs from 2002 to 2017 (2016 is the last one used);
   - below the smallest point the curve continues with its slope, above the largest it is flat;
   - the S&P 1500 curve is moved to a year by the dearer change of the middle and largest fifths;
   - factor 2 at the open for every size; first-minute surcharge as in section 4;
   - 2020 = 2016 x 1.74 for the whole year;
   - odd years take the dearer neighbour, including 2007;
   - between two archived broker pages the dearer terms apply.

## 8. Known problems

- **No source measures the spread at the open for mid and small stocks, or on the day after earnings.** Factor 2 is an assumption there. PEAD trades enter exactly then, so the true cost may be higher.
- The figures are group averages. Two stocks with the same dollar volume get the same spread, although a volatile one costs more. Stocks with large earnings moves are more volatile.
- Conservative choices are stacked: means instead of medians, the dearer of two curves, the first-minute surcharge. The 1x case is therefore already on the high side for liquid stocks in 2004-2017.
- Price impact beyond the spread is not modelled. USD 1,280 is 0.03% of a day at USD 5 million.
- The curve steps at 1 January of each table year.
- Below about USD 0.3 to 0.7 million a day (the smallest printed group) the curve is extended by its slope.
- Outside the module: currency conversion, interest on a USD loan, 30% tax on dividends, and the 10% tax withheld on sales of partnerships.
- Figure 9 was read off a chart, and it covers two years and large stocks only.
- `adv60` counts 60 rows, not 60 sessions. It restarts when a symbol changes and skips days without a trade. A long halt or a symbol used again by another company
  pulls in old rows: 0.07% of the full windows above USD 5 million a day span more than 100 calendar days. Use `first_day` to drop them.
- One test compares the fee rates with the CSV files in `K_costs` and is skipped when that folder is missing.
- Protocol rule 10: I listed the file names in the folders P1_eps, P2_series, P3_events and F_replica once. I opened none of them.

## 9. Files and commands

| File | Content |
|---|---|
| `costs.py`, `test_costs.py` | the module, 40 tests |
| `adv.py`, `test_adv.py` | trailing dollar volume, 1 test |
| `make_tables.py` | the tables above and `W/data/research/agents/P4_costs/cost_table.csv` (16,128 rows: plan, fill, model, schedule, mult, year, price, volume, then USD parts and `pct`) |
| `check_volume.py` | the checks of section 5 and the SEC line |

```
P=W/.venv/Scripts/python.exe ; D=W/research/agents/P4_costs
P -m pytest -q -p no:cacheprovider D
P -m ruff check D
P D/make_tables.py W/data/research/agents/P4_costs
P D/adv.py W/data/research/hf W/data/research/agents/P4_costs 2004 2020
P D/check_volume.py W A 2004 ... 2020        (also B, C, D, E)
```
