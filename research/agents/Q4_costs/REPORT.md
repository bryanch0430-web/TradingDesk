# Check of module P4_costs (cost of one order, 2004-2020)

Agent Q4_costs, 2026-12-28. W = `C:/Users/Bryan/Documents/S3-event-research/.claude/worktrees/pead`.
No price of a stock on or after an earnings announcement was computed or looked at. On event days I counted SHARES traded only.

## 1. Answer: USABLE WITH FIXES

- **The arithmetic is right.** 60 random orders: 59 agree to 1e-6 USD. The other (a sale on 2009-04-02) differs by 0.039 USD, stress factor 1.5 included, because the start day of one SEC rate is
  not known and the builder took the dearer day. A grid of 26,112 orders and all 16,128 rows of `cost_table.csv` agree.
- **SEC and TAF rates are right.** Every rate of 2004-2020 is in the Federal Register text saved by K. Open start days cost at most 0.026 USD per 1,280 sold.
- **The all-day spread for 2004-2017 is about right, slightly high.** The module charges 0.9 to 1.4 times my own estimate at USD 5 to 25 million a day (2012-2016).
- **The spread at the open is not settled by any source.** For stocks below about USD 25 million a day the module probably charges too little, and more so in later years.
  For stocks above USD 50 million a day it is about right or too high.
- **The default setting for 2018-2020 is wrong for a study over time.** It adds 0.25 points to a typical round trip from one day to the next, on 1 January 2018.

**Do this before the preregistration:** set `model='in_period'`; do not trade at 09:30-09:35, or test it at 2 to 3 times the spread; add an uplift for the days after earnings (1.2 suggested).

## 2. The 60 orders

`own_fees.py` computes fees with exact fractions from K sections 3-5 and 10 and V section 3, and never calls the builder's module. `compare.py` draws the orders
(seed 20261228: side, plan, fill, model, schedule, `mult`, `k_spread`, price 1.20 to 900, volume 0.1 million to 2 billion, every year 2004-2020). Result table: `cases60.csv`.

| Set | Orders | Differ by more than 1e-6 USD | Reason |
|---|---:|---:|---|
| Random | 60 | 1 (0.039 USD) | SEC rate between 2009-04-01 and 2009-05-06 |
| Day before and day of every rate change, year ends | 172 | 8 (at most 0.026 USD) | same, and 2010-10-01 to 2011-05-06 |
| Grid of price, volume, year and all options | 26,112 | 0 | |
| Builder's `cost_table.csv` | 16,128 | 0 | |

**What this proves for the spread:** K and V do not contain the builder's spread model. I typed the printed tables again and followed section 4 of his report. A match shows that code
and report agree. It does not show that the model is right; sections 4 and 5 deal with that.

Two differences from the text of K are improvements by the builder: pass-through 0.000563 (K rounded to 0.00056; the page says 0.000563), and 0.0016 for every auction (K: 0.0015 at the open, 0.0016 at the close).

## 3. SEC and TAF rates by date

- All 23 SEC rates from 46.80 (2003) to 22.10 (2020) are in the orders in `W/data/research/agents/K_costs/fr/`. The start days of the eight changes from 2013 to 2020 are written there word for word ("effective on ...").
  Those of 2004-02-22, 2005-01-07, 2008-01-25, 2010-01-15 and 2012-02-21 follow from a stated date or fee period in a later order.
- Four start days are known only as a range (2005/06, 2006/07, 2009, 2010/11). The largest possible error is 0.026 USD per 1,280 sold (2009: 5.60 against 25.70 per million).
- **TAF, late 2004: probably one month off.** The proposal says "first day of the month following 30 days after approval". Approval was on 1 October 2004, so I read 1 November; K and the module use 1 December.
  Effect: 0.006 USD on 256 shares, too dear, for sales in November 2004. The three dates of 2011 and 2012 are in the texts (2012-07-01 as an intention); the 2003 start lies before the sample.
- Commission: read again on the saved broker pages. **One miss in `schedule='historical'`:** the page of 2006-01-01 caps the Fixed price at 0.2% of the value, the module uses 0.5% from 2006.
  With the 1.00 minimum it matters only below a share price of 2.50, and the module is dearer.

## 4. Is the all-day spread right?

**The dollar volumes behind the curve.** The builder could not sort stocks by market value and guessed the middle point. I could: share counts from the SEC filings give market value (`size_check.py`).
My sort reproduces the paper: smallest fifth 0.59 million a day in 2017 (paper 0.61), largest 124 (111.7), market value 0.27 and 20.1 billion (0.23 and 17.8).

- His open question is answered: the smallest fifth did not match only because he sorted by dollar volume.
- **His middle point is too low.** Measured median volume of the middle fifth: 7.4, 9.6, 10.5 and 11.3 million in 2012, 2014, 2016 and 2017, against 6.1, 6.9, 7.8 and 8.3 used. Alone this makes the curve too cheap.
- Two other choices push the other way: the mean spread of a group is set at its median volume, and the dearer of two curves counts.

**Net effect.** I fitted a curve whose average over the real stocks of each fifth equals the printed mean (`own_curve.py`). All-day half-spread, bps, mine / module (`in_period`):

| Year | 2 | 5 | 10 | 25 | 50 | 100 USD million a day |
|---|---:|---:|---:|---:|---:|---:|
| 2012 | 11.7 / 12.8 | 7.2 / 7.7 | 5.1 / 7.0 | 3.3 / 3.9 | 2.4 / 3.1 | 1.8 / 2.6 |
| 2014 | 16.1 / 16.3 | 10.8 / 9.8 | 7.8 / 8.9 | 3.7 / 5.0 | 2.1 / 3.9 | 1.2 / 3.3 |
| 2016 | 15.2 / 16.9 | 9.8 / 9.8 | 7.1 / 8.2 | 4.6 / 4.6 | 3.3 / 3.6 | 2.4 / 3.0 |

Above 100 million my curve is an extrapolation and should not be used. Before 2010 there are no share counts, so 2004-2010 could not be tested this way.

**2018-2020.** SEC Table 9 is indeed a half-spread (note under Table 7), and all nine figures were typed correctly. My refit on dollar-weighted cells: 18-19 bps at USD 10 million, power -0.41 to -0.55 (module 19.1 and -0.38),
so the level holds and the line is somewhat too flat, that is too dear for liquid stocks. But the line does not belong in 2018-2019:
- At USD 5 million a day it gives 24.9 bps. Small caps in the 2016 tick pilot (Rindi and Werner, Table 1) paid 16.8 to 18.3 bps full (average dollar spread over average price), about 9 a side, at the same volume.
- The volatility index averaged 16.6 and 15.4 in 2018 and 2019 and 15.8 in 2016 (my calculation), so there is no reason for a jump.
- It is charged to S&P 500 stocks too. About 27% of ordinary stock-days belong to the 500 largest companies. There the default charges 6.8 bps all day, `in_period` 2.7, and the same SEC table 1.3 to 2.5.
- In 2020 the default gives the same all-day figure as in 2018 and 2019 for every volume from 2 to 500 million. The crisis factor never shows.

Typical round trip of USD 1,280, Fixed, own sample of 3,000 ordinary stock-days a year (`judge.py`, part D):

| Year | default | `in_period` | `in_period`, opening multiple of large stocks (section 5) for every stock |
|---|---:|---:|---:|
| 2006 | 0.44% | 0.44% | 0.46% |
| 2008 | 0.44% | 0.44% | 0.57% |
| 2012 | 0.37% | 0.37% | 0.52% |
| 2016 | 0.43% | 0.43% | 0.69% |
| 2018 | 0.67% | 0.42% | 0.65% |
| 2019 | 0.69% | 0.43% | 0.70% |
| 2020 | 0.71% | 0.61% | 0.98% |

The first two columns agree with the builder's own table to 0.02 points.

## 5. Too low or too high at the open on the day after the reaction?

**The only measurement** (Figure 9 of Bogousslavsky and Collin-Dufresne, chart read again by me, large stocks): spread as a multiple of the all-day median

| | 09:30-09:35 | 09:35-09:40 |
|---|---:|---:|
| 2006 | 2.2 | 1.4 |
| 2016 | 5.8 | 1.9 |

**The gap in the module.** `open`, `after0935` and `auction` return the same spread, twice the all-day figure, for every stock in 2004-2006, below USD 37 million a day in 2007-2009, below 9 to 17 million in 2010-2017, and below 79 million in 2018-2019 (default). So the module says the first five minutes cost no more than
later, although its only source shows 1.5 times more in 2006 and 3.1 times more in 2016. For large stocks the extra is added as a fixed number of bps, for small ones it is swallowed.

**The day after earnings.** The module has no uplift. The same paper gives an elasticity of the spread to realised volatility of 0.25 to 0.45 (Table 3a, large stocks, 2004-2017; I use 0.40).
If volatility is 1.25, 1.5 or 2 times normal, the spread is 9%, 18% or 32% wider. How much higher volatility is on that day was not measured (it is a price outcome). Share volume, which I did count, is
1.3 to 1.7 times normal on the day after the reaction, and 1.6 to 2.5 times in the first five minutes. In small stocks more volume lowers the spread, so 1.2 is a fair round figure, not a measured one.

**Ranges.** Low = my all-day curve x the 09:35 multiple. High = my curve x the 09:30 multiple x 1.18. Half-spread of one side in bps, `in_period` for the module (2006 and 2008 use the builder's curve). The range shows how little the sources fix; it is not a confidence interval.

| Year | | 2 | 5 | 10 | 25 | 50 | 100 USD million a day |
|---|---|---:|---:|---:|---:|---:|---:|
| 2006 | range | 17-31 | 16-28 | 14-26 | 8-14 | 6-11 | 5-10 |
| | module | 24.2 | 22.1 | 20.1 | 11.3 | 8.8 | 7.4 |
| 2008 | range | 27-62 | 21-47 | 19-43 | 11-24 | 8-19 | 7-16 |
| | module | 36.2 | 27.4 | 25.0 | 14.0 | 11.4 | 10.5 |
| 2012 | range | 20-60 | 12-37 | 9-26 | 6-17 | 4-12 | 3-9 |
| | module | 25.7 | 15.4 | 14.0 | 10.1 | 9.2 | 8.7 |
| 2016-2019 | range | 29-104 | 19-67 | 13-48 | 9-31 | 6-23 | 5-16 |
| | module | 33.7 | 19.6 | 17.0 | 13.4 | 12.4 | 11.8 |
| | module, default 2018-19 | 70.4 | 49.7 | 38.2 | 27.0 | 20.7 | 16.7 |

**Direction of the error**

| USD million a day | 2004-2007 | 2008-2009 | 2010-2017 | 2018-2019, default | 2020, default |
|---|---|---|---|---|---|
| below 5 | roughly right | probably too low | probably too low, at most 3 times (2016) | inside the range, for the wrong reason: all-day part too high, opening part missing | same |
| 5 to 25 | roughly right | probably too low | probably too low, at most 2.3 to 3.4 times (2016) | same | same |
| 25 to 50 | roughly right | roughly right | uncertain, too low more likely | upper part of the range | upper part of the range |
| 50 and more | roughly right or too high | roughly right | roughly right or too high | too high | probably too high |

- 2007 is likely too high: it takes the 2008 table, 1.24 to 1.5 times 2006, while the volatility index points to about 1.13.
- **Crisis months are averaged away.** Volatility in October-November 2008 and March 2020 points to spreads about 1.3 times the average of their year.
- **2020 with `in_period`** (factor 1.74) fits March 2020 (1.68 by volatility) and is too dear for the year as a whole (1.28).
- The first five-minute bar probably contains the opening auction, so 5.8 may overstate what an order pays. This pulls towards the low end of the ranges.
- The default of 2018-2019 lands near the 0.65-0.70% of the opening multiple by accident. It is right for the wrong reason and only in those years.
- USD 1,280 is 3 to 4% of a normal first five minutes for stocks of USD 1 to 5 million a day, and below 1% above that. Extra price impact should be small above USD 5 million.

**If the order fills in the opening auction** (`fill='auction'`): the impact model of Goyal, Jegadeesh and Wu, recomputed for USD 1,280, gives for Nasdaq stocks 18.2 bps at 5 million a day and 28.8 to 40.2 at 2 million; the module has 15.4 and 25.7 (2012).
For NYSE stocks it gives 2.7 and 4.3 to 8.4. Large Nasdaq stocks: 4.8 at 25 million against 7.9. So the module is somewhat low for Nasdaq stocks below 5 million a day, and between equal and 10 times too high for the rest. As an upper case it is fair.

**New fact for the lead's choice:** the first price of the minute set (`o`) equals Yahoo's open within one cent on 90 to 99% of days (2006, 2012, 2016, 2019; survivors only). It is the published opening price, so with `o` the matching option is `auction`.
In 2006 about 39% of stock-days above USD 1 million have their first trade after 09:30 (2012: 3-10%, 2018: 2-4%), so the 09:30-09:35 average is not a fair stand-in for the open there; 5 to 10% of those stock-days have no trade at all before 09:35.

## 6. Trailing volume (`adv.py`)

400 random symbol-days recomputed: 399 identical. The other has fewer rows (52 instead of 60) because each yearly file starts reading in August of the year before; it is a stock with USD 0.02 million a day.
Above USD 5 million a day 0.95% of the rows have fewer than 40 days in the window, and 0.07% span more than 100 days. Set the minimum of 40 rows and the 100-day limit in the rules.

## 7. Defects

| # | Severity | What | Fix |
|---|---|---|---|
| 1 | material | Default `model='dearest'` creates a step of 0.25 points per round trip on 2018-01-01 and overcharges the largest stocks 2.5 to 5 times all day | Make `in_period` the default; show `dearest` as a stress case only |
| 2 | material | `fill='open'` equals `after0935` for mid and small stocks (section 5) | Use the ratio of Figure 9 for every size as a second case, or forbid entries at 09:30-09:35 |
| 3 | material | No uplift after earnings | `k_spread=1.2` as base, 2 and 3 as stress |
| 4 | minor | Crisis months averaged; 2020 factor for the whole year | Report results without 2008-09 to 2009-05 and 2020-03 to 2020-05 as well |
| 5 | minor | 2005 and 2007 take the dearer neighbour | Keep, but name it |
| 6 | minor | Middle point of the curve 1.2 to 1.4 times too low in volume | Use the measured volumes of section 4, or keep: other choices offset it |
| 7 | minor | TAF start in 2004 one month late; cap of 2006 | No action needed |
| 8 | minor | An array for `mult` fails; one missing volume rejects the whole batch | Filter rows first |

## 8. Not checked

- Any real fill, and which plan the account has. Whether the Fixed price includes exchange fees is still open.
- Spread at the open for mid and small stocks, and after earnings: no source in the project. My ranges carry large-stock multiples over to small stocks.
- 2004-2010: no share counts, so the curve was not tested on its own.
- Membership of the S&P 500 at each date: I used the 500 largest by market value.
- The first quarter of 2022 was a more volatile period than 2018-2019 as far as I remember; no data on it are in the project.
- Yahoo's open was taken as the published open. Whether it is the auction price of the listing exchange was not proven.

## 9. Conduct

- I read text copies of two papers in agent C3's data folder (Jahan-Parvar and Zikes; Rindi and Werner) because the builder cites them, and searched C3's report for "spread" and "cost".
- A listing of `W/data/research/agents/P*` showed file names of P1, P2 and P3. I opened none of those files.
- The builder's folder was not changed: his tests ran on a copy (41 passed), without cache files. `ruff check` on his folder is clean. Nothing was downloaded.

## 10. Files

`own_fees.py`, `compare.py` (sections 2, 3), `size_check.py`, `own_curve.py` (4), `judge.py` (4, 5), `checks.py` (5, 6), `test_q4.py` (7 tests). Outputs: `W/data/research/agents/Q4_costs/`.

```
P=W/.venv/Scripts/python.exe ; cd W/research/agents/Q4_costs ; O=W/data/research/agents/Q4_costs
P -B -m pytest -q -p no:cacheprovider .          P -m ruff check --no-cache .
P -B compare.py W O/cases60.csv                  P -B size_check.py W 2010 2012 2014 2016 2017 2018 2019 2020
P -B own_curve.py W O/own_curve.csv              P -B judge.py W R|D|G|S <years>          P -B checks.py W A|T|X|V|O|F <years>
```
