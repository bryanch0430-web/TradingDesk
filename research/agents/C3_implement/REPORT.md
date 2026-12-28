# C3: Can a small long-only account earn PEAD after costs? Literature review

Date checked: 2026-12-28. Agent folder: `research/agents/C3_implement/`.
Labels: CONFIRMED = I read it in the paper, in the paper's own abstract, or ran the code. UNCONFIRMED = a search-tool summary, a secondary source, or my own judgement.
Line references such as `martineau.txt:1090` are to the text copies in `data/research/agents/C3_implement/txt/`.

## 1. Conclusion

1. **The literature does not support a profitable long-only PEAD trade in liquid US stocks after 2005.** The best full-sample test (Martineau) finds no drift from analyst surprises in non-microcap stocks after 2005, and none from random-walk surprises after 1995. A paper with a 2010-2019 sample finds that the long leg of a classic earnings-surprise sort earned only +0.16% in 63 trading days, before costs.
2. **The best-supported signal that free data can build is the stock's own abnormal return on the earnings news.** Its long leg earned about +0.64% gross in 32 trading days and nothing after that (2010-2019, all sizes, equal weight, entry at the first close, no costs).
3. That gross number is about the same size as the project's round-trip cost of 0.25-0.6%. It comes from a universe with many small, expensive stocks, and from an earlier entry than this project can make. So my expected net result is **about zero for 2005-2014 and slightly negative for 2015-2020**.
4. An edge that small cannot be proved with this account's number of trades (section 6). A pass would more likely be luck or data bias than drift.
5. If the test is still run, section 5 gives one specification to register first. "No edge" is the expected outcome.

## 2. What the recommended trade could earn, against cost

No paper I found tests this exact trade. The first four rows are published numbers. The last two are my own range, and are UNCONFIRMED.

| Evidence (long leg only, gross, abnormal return) | Period | First ~20-32 days | ~60 days | Status |
|---|---|---|---|---|
| Top quintile, analyst surprise, all sizes, from close of day 1 (Martineau Fig. 5, read from the chart) | 2006-2010 | +1.39% (d1-20) | +2.24% | CONFIRMED reading of the chart line |
| Same | 2010-2015 as labelled | +0.40% | +0.36% | CONFIRMED reading |
| Same | 2016-2019 | +0.42% | -0.15% | CONFIRMED reading |
| Top quintile, **announcement-day return**, all sizes, first close (PEAD.txt Table 4) | 2010-2019 | **+0.64%** (d1-32) | +0.65% | CONFIRMED |
| **Recommended spec, liquid stocks, next-open entry** | 2005-2014 | range 0 to +0.90%, midpoint **+0.45%** | | UNCONFIRMED (my judgement) |
| **Recommended spec, liquid stocks, next-open entry** | 2015-2020 | range 0 to +0.42%, midpoint **+0.21%** | | UNCONFIRMED (my judgement) |

How I built the range (`cost_power.py`):
- **Lower end, 0:** in non-microcap stocks the drift coefficient is about zero after 2005 (-0.001, 0.000, -0.002; `martineau.txt:1085-1100`). These are the stocks this account would trade, so the truth is more likely near this end, and could be slightly below it.
- **Upper end:** the all-size long leg from the chart. For 2005-2014 it is the mean of +1.39% and +0.40%.
- The midpoint is a convention, not an estimate from data. The +0.64% from PEAD.txt for 2010-2019 falls inside the first range and above the second.
- Entry at the next open is later than in the papers. One day of delay (day 1 to day 2) lost 0.13, 0.13 and 0.17 points in the three chart periods.

**Cost for one round trip of USD 1,280** (`cost_power.py`; spreads from Jahan-Parvar and Zikes, Oct 2003-Dec 2017; commissions from the project's RESEARCH_PLAN):

| Group | Effective spread | Fixed USD 1.00/order | Tiered about USD 0.45/order | Fixed, spread doubled |
|---|---|---|---|---|
| S&P 500 | 0.061% | 0.22% | 0.13% | 0.28% |
| S&P 400 | 0.091% | 0.25% | 0.16% | 0.34% |
| S&P 600 | 0.200% | 0.36% | 0.27% | 0.56% |

- These are day-average spreads. I expect wider spreads at the open and just after earnings, so the doubled column is the safer one for this trade. UNCONFIRMED: I found no primary source that measures this for these groups.
- Net of 0.25-0.6% cost, at the midpoints: **2005-2014 +0.20% to -0.15%; 2015-2020 -0.04% to -0.39%.** At the lower end of the range both are a clear loss. UNCONFIRMED.

## 3. Findings by topic

### 3.1 Trading costs against PEAD profits
- Costs reduce PEAD profits "significantly", and high-cost firms are the ones with the higher abnormal returns (Ng, Rusticus and Verdi 2008, abstract). CONFIRMED.
- Costs take 70-100% of paper profits. The value-weighted long-short return is 0.04% a month in the most liquid stocks and 2.43% in the most illiquid (Chordia et al. 2009, abstract). CONFIRMED.
- 1973-2013 value-weighted long-short: SUE 0.72% a month gross, 0.26% net (t 1.60). CAR3 0.91% gross, 0.34% net (t 2.41) (Novy-Marx and Velikov, `novymarx.txt:740-746`). CONFIRMED.
- **Dissent:** Battalio and Mendenhall (2011) report at least 14% a year after costs for a hedged portfolio. Chung and Hrazdil (2011) find profits survive for less efficient firms. CONFIRMED (abstracts only). The first is not long-only, and I could not see the sample dates or universe of either.
- Across many anomalies, the average earns only a few basis points a month after costs and publication (Chen and Velikov). CONFIRMED.
- Drift is related to arbitrage risk (Mendenhall 2004, abstract). Part of the return may be pay for liquidity risk (Sadka 2006, 1983-2001). CONFIRMED.

### 3.2 Spreads by size, 2004-2020
- Best source: table in section 2 (`feds2019051.txt:1556-1570`). CONFIRMED.
- Small caps, Aug-Sep 2016, mean market value USD 758 million: effective spread about 0.20%, quoted 0.46% (Rindi and Werner). CONFIRMED.
- Spreads estimated from daily prices are 0.25-0.50 points too high after 2003 (Chen and Velikov). Do not use them to set this project's costs. CONFIRMED.
- Not found: a year-by-year table by size group for 2004-2020, or anything for 2018-2020.

### 3.3 Entry delay
Top-quintile gain to day 20, by entry at the close of day N (Martineau Fig. 5, `entry_delay.py`; day 0 = announcement day plus the next trading day):

| Period | day 1 | day 2 | day 5 | day 10 |
|---|---|---|---|---|
| 2006-2010 | 1.39% | 1.26% | 0.78% | 0.50% |
| 2010-2015 | 0.40% | 0.27% | 0.04% | -0.06% |
| 2016-2019 | 0.42% | 0.25% | 0.11% | -0.01% |

- After 2010 almost all of the small gain is gone within a week. A signal that waits for the 10-Q is too late.
- Buying at the open has a hidden cost: opening prices are high relative to the rest of the day in high-attention stocks, and this often exceeds the half-spread (Berkman et al. 2012, abstract). CONFIRMED. Stocks with big earnings moves are high-attention stocks (my inference).

### 3.4 Announcement timing
- 2000-2011: 34.6% just before the open, 45.4% just after the close, 7% in trading hours, 13% at other times (deHaan, Shevlin and Thornock, `dehaan.txt:542-548`). CONFIRMED.
- By year, from the same paper's Figure 1B, which counts only firms present in both 2000 and 2011. I read these by eye, so they are approximate (before/after/during): 2004 48/44/7, 2006 48/46/6, 2008 47/48/4, 2010 48/49/3, 2011 47/50/2.
- 2006-2015: about 96% outside trading hours; 48% before the open and 52% after the close (Lyle et al., `lyle.txt:181-186`). CONFIRMED.
- 99.1% of S&P 1500 announcements in 2011-2015 fell between 16:00 and 09:30. UNCONFIRMED (search summary of the Grégoire and Martineau SSRN page).
- Not found: a year-by-year table for 2012-2020.
- One in four firms (25.6%) changes its timing within a year, so timing must be known per event, not assumed per firm. CONFIRMED.

### 3.5 Overnight against intraday
- All of the SUE return comes overnight (Lou, Polk and Skouras, 1993-2013, value-weighted, no microcaps, `f78239.txt:1670-1684`). CONFIRMED.
- **For the long leg, overnight alpha is +0.60% a month (t 3.74) and intraday alpha is -0.58% (t -2.69).** The sum is about zero (my addition). Holding through the nights is required, and trading in and out intraday would lose.

### 3.6 Holding period
- Value-weighted, 1967-2014: the announcement-return sort earns 0.74% a month held 1 month, 0.30% held 6 and 0.22% held 12. SUE earns 0.47, 0.19 and 0.11% (Hou, Xue and Zhang, `hxz.txt:555-560, 2850-2853`). Long-short, no costs. CONFIRMED.
- 2010-2019, announcement-return top quintile: +0.64% in days 1-32, +0.02% in days 33-63. CONFIRMED.
- Holding into the next announcement is a risk: in stocks with active options, the past winners lost to the past losers by 1.59% at the next announcement (Milian 2015, abstract). CONFIRMED.

### 3.7 Long-only against a benchmark
- Older data: the long side carries much of the analyst-surprise return, 1988-2000 (Doyle, Lundholm and Soliman 2006, abstract), and the top quintile earned a 0.75% monthly alpha, 1995-2004, equal-weighted (Hirshleifer, Lim and Teoh, Table 8). CONFIRMED.
- Newer data: the long leg of SUE is +0.16% in 63 days against -1.36% for the short leg (2010-2019, `peadtxt.txt:1850-1862`). **What is left of PEAD is mostly on the short side, which this account does not trade.** CONFIRMED.

### 3.8 Clustering
- 1995-2004: mean 121 announcements a day, median 71, 10th percentile 20, 90th percentile 290 (`hlt.txt:1400-1430`). The same weeks repeat every quarter. CONFIRMED.
- A small account will have far more signals than slots for a few weeks and few signals at other times. Trades overlap in time, so 100 trades are much less than 100 independent observations.
- Drift was stronger on busy days in that sample (long leg 1.04% against 0.56% a month). CONFIRMED. I do not recommend using this as a filter: it adds a choice and comes from before 2005.
- Friday announcements: 15% lower immediate and 70% higher delayed response (DellaVigna and Pollet 2009, abstract). CONFIRMED. Not a filter here, for the same reason.

### 3.9 SEC filing delay
- Form 8-K Item 2.02 (results of operations) has been in force since **23 August 2004**. The general 8-K deadline is **four business days**. A company that makes a public earnings release must furnish its text (Federal Register, 25 March 2004). CONFIRMED on govinfo.gov. I did not see a sentence that states the deadline for Item 2.02 by name.
- An earnings call is exempt only if it follows a written release already furnished on 8-K within 48 hours, among other conditions. CONFIRMED.
- So the 8-K time is never earlier than the public can act on it, but it can be later than the press release. **Bias:** late filers lose the first part of the reaction. This lowers the measured signal and the drift; it does not create look-ahead.
- For 8-Ks in general, prices move clearly on the event date and between that date and the filing date, and retail attention comes on the filing date (Ben-Rephael et al. 2021, abstract). CONFIRMED. So waiting for the filing can miss part of the move.
- **I found no paper that measures how often the earnings 8-K is late.** The project should measure it: compare the 8-K's date of report with its acceptance time.
- The 10-Q arrives weeks later: about three weeks after the press release in a 2006 presentation (Livnat). CONFIRMED (slides, old data).
- More firms now release earnings together with the 10-K, and drift is greater for them (Arif et al. 2019, abstract). CONFIRMED. The share rose from about 9% in 2002 to 33% by 2013: UNCONFIRMED (search summary).

### 3.10 Errors in announcement dates
- About 10% of dates, and 2-22% of times, differ between databases (deHaan et al., footnote 5). CONFIRMED.
- In hand checks against newswires, 3 of 159 and 3 of 59 dates were wrong, mostly one day too early (`hlt.txt:738-750`). CONFIRMED. A date that is one day early lets a backtest buy before the news. This is the most dangerous error for this project.
- Many I/B/E/S dates were not the announcement dates and disagreed with Worldscope (Acker and Duck 2009, read through a page-reading tool). UNCONFIRMED in detail.
- For after-close news the reaction is one trading day after the database date (Berkman and Truong 2009, abstract). CONFIRMED.
- Databases also replace first-reported earnings with later figures (Livnat). CONFIRMED.

## 4. What the project's own earlier test says

S01 (round 4) bought S&P 500 stocks after a one-day gain of at least 5% against SPY on heavy volume and held 40 days. It is close to the signal below but without earnings dates. It failed: t 1.1 against an equal-weight portfolio of the same stocks in 2000-2014, and -1.4 in 2015-2020 (`research/reports/2026-12-28_round4_stocks.md:9`). CONFIRMED. The PEAD test is therefore a second look at a related idea, and should be counted as such.

Disclosure: I knew S01 had failed before I wrote the specification. I also saw its 20-, 40- and 60-day variants in `research/experiment_registry.csv:292-301` while collecting evidence. I had already chosen the 20-day hold from the papers by then, and did not change it.

## 5. The one specification I recommend

| Item | Setting |
|---|---|
| Event | First 8-K with Item 2.02 per firm and quarter, from 23 Aug 2004. Drop the event if acceptance is more than one trading day after the date of report, and publish the share dropped. Item 2.02 also covers early previews of results, so the first filing may be a preview; count these |
| Surprise | Stock return minus SPY return, from the last close **before the date of report** to the close of the **first full session that opens after the acceptance time** |
| Ranking | Buy if the surprise is above the 90th percentile of **the previous quarter's** events and is positive |
| Entry | Regular open of the next session after that close |
| Exit | Regular open 20 sessions later. No stop, no early exit |
| Positions | 10 slots of USD 1,280 (USD 12,800 in total). The project's earlier default was 5; 10 makes the result depend less on a few trades. If the account cannot fund 10, fix 5 before the test. If signals exceed free slots, take the largest surprise first. Never replace a held stock |
| Universe | Point-in-time S&P 500 plus S&P 400 members, including names later delisted. **If no free point-in-time S&P 400 list exists, use the S&P 500 only; decide this before any result is seen.** Stocks need a trailing 60-day median dollar volume of at least USD 10 million |
| Benchmark | Equal-weight portfolio of the same universe over the same days. SPY as a second comparison |
| Cost | Commission twice, plus twice the group effective spread |

**Why this one**
- It needs only a timestamp and daily prices. It does not need analyst forecasts (not free as point-in-time data) or reported EPS (revised later, and late).
- The announcement return beats SUE in three of the four studies that show both (Hou, Xue and Zhang; Novy-Marx and Velikov; PEAD.txt). In the fourth (Novy-Marx, by size quintile) they are close, and SUE is slightly ahead in the smallest and largest groups.
- 20 days covers the period where the small gain sits, and ends before the next announcement.
- One timing rule covers before-open, after-close and in-hours news. When the time is unclear it waits longer, so it cannot look ahead.
- Dollar volume is not changed by later splits. A USD 5 price filter on split-adjusted prices would look ahead.

**At most four neighbours, one change each**
1. Hold 10 sessions.
2. Hold 40 sessions.
3. Top 20% instead of top 10%.
4. Enter at the close of the entry session instead of its open (tests the opening-price cost).

**Second choice of surprise:** seasonal change in EPS from as-filed XBRL data. I do not recommend it: usable only from about 2009-2011, known only when the 10-Q is filed, and its non-microcap drift is zero or negative after 1995 (`martineau.txt:1395-1435`).

**Data needed, and what stops the test if missing**
- EDGAR 8-K item codes and acceptance times. This needs sec.gov access, which waits for the user's approval of contact details.
- Prices for delisted names. Current free data covers 44% of S&P 500 members in 2000 and 75% in 2015 (round 4 report). With such gaps a positive result would not be trustworthy.
- S&P 400 membership history. I did not check whether a free source exists. With the S&P 500 only, expect a result nearer the lower end of the range.

The USD 10 million filter, the 10 slots and the 90th percentile are my choices for a workable test. No paper supports those exact values.

## 6. Can the test detect the effect?

Assumptions: daily volatility 2.06% (S&P 400, Jahan-Parvar and Zikes), 20 days, independent trades, one-sided 5% test, 80% power (`cost_power.py`). Clustering makes the real numbers worse; subtracting a benchmark makes them somewhat better.

The trade counts are rough and UNCONFIRMED: 900 stocks, four events a year, top 10%, and each of 10 slots used twice a quarter.

| Sample | Trades | Smallest mean per trade it can detect |
|---|---|---|
| 10 slots, 2005-2014 | about 800 | 0.81% |
| 10 slots, 2015-2020 | about 480 | 1.05% |
| Every signal, 2005-2014 | about 3,600 | 0.38% |
| Every signal, 2015-2020 | about 2,160 | 0.49% |

My midpoint net effect is below every number in the last column. **Use the average over all signals as the main test and the 10-slot portfolio as an illustration.** A failure to reject zero will not prove that drift is zero, but it is enough to say there is nothing here to trade.

## 7. Evidence table

"Full" = I had the full text and read the relevant parts. "Abstract" = abstract only. L/S = long minus short. VW/EW = value/equal weight.

| Paper | Published | Sample | Universe | Signal and holding | Reported effect | Costs | Limits | Read |
|---|---|---|---|---|---|---|---|---|
| Martineau, [Rest in Peace Post-Earnings Announcement Drift](https://cfr.ivo-welch.org/published/papers/martineau2021rest.pdf) | Critical Finance Review 11, 2022 | 1973/1984-2019 | US, price above USD 1 | Analyst and random-walk surprise; days 2-60 | Non-microcap rank coefficient after 2005: -0.001, 0.000, -0.002; microcap 0.003, 0.003, 0.002 | None | Charts mix all sizes; firm fixed effects | Full |
| Meursault, Liang, Routledge, Scanlon, [PEAD.txt](https://www.philadelphiafed.org/-/media/frbp/assets/working-papers/2021/wp21-07.pdf) | WP Feb 2021; later JFQA | 2010-2019 | 4,701 firms | SUE and day-0 return quintiles; 32 and 63 days | Long leg at 63 days: SUE +0.16%, day-0 return +0.65% | None | EW, includes small stocks | Full |
| Lou, Polk, Skouras, [A Tug of War](https://conference.nber.org/conf_papers/f78239/f78239.pdf) | Draft Mar 2015; JFE 2019 | 1993-2013 | No microcaps | Analyst SUE deciles, monthly | Long leg: overnight +0.60%, intraday -0.58% a month | None | Draft version | Full |
| Hou, Xue, Zhang, [Replicating Anomalies](https://conference.nber.org/conf_papers/f102921/f102921.pdf) | Draft Jun 2017; RFS 2020 | 1967-2014 | US, NYSE breakpoints, VW | SUE and 4-day return; 1, 6, 12 months | L/S 0.47/0.19/0.11 and 0.74/0.30/0.22% a month | None | L/S only; mostly old data | Full |
| Novy-Marx, Velikov, [A Taxonomy of Anomalies and Their Trading Costs](https://mysimon.rochester.edu/novy-marx/research/ToAatTC.pdf) | Draft Aug 2015; RFS 2016 | 1973-2013 | US, VW | SUE, CAR3; monthly | Net L/S 0.26 and 0.34% a month | Estimated spreads | Spread estimates too high after 2003 | Full |
| Novy-Marx, [Fundamentally, Momentum Is Fundamental Momentum](https://mysimon.rochester.edu/novy-marx/research/FMFM.pdf) | Working paper | 1975-2012 | NYSE size quintiles, VW | SUE, CAR3; monthly | Small to large: SUE 1.50 to 0.26; CAR3 1.29 to 0.20% a month | Noted, not deducted | L/S | Full |
| Chen, Velikov, [Zeroing in on the Expected Returns of Anomalies](https://www.federalreserve.gov/econres/feds/files/2020039pap.pdf) | FEDS 2020-039, May 2020; JFQA 2023 | Ends before May 2020; exact end not noted | US | Many anomalies | About 8 bps a month net after publication | Effective spreads | Not PEAD alone | Full |
| Jahan-Parvar, Zikes, [When Do Low-Frequency Measures Really Measure Transaction Costs?](https://www.federalreserve.gov/econres/feds/files/2019051pap.pdf) | FEDS 2019-051 | Oct 2003-Dec 2017 | S&P 1500 | Spreads only | Effective 6.1, 9.1, 20.0 bps (500/400/600) | - | One average per group | Full |
| Rindi, Werner, [U.S. Tick Size Pilot](https://didattica.unibocconi.it/mypage/upload/48636_20190131_054242_USTICKSIZEPILOT_20190125_COMPLETE.PDF) | Draft Jan 2019 | 2016 | Small caps | Spreads only | Effective about 0.20% | - | Two months | Full |
| Frazzini, Israel, Moskowitz, [Trading Costs of Asset Pricing Anomalies](https://conference.nber.org/conf_papers/f68262/f68262.pdf) | Draft Dec 2012 | 1998-2011 | One manager's trades | Price impact | Large 11, small 21 bps per trade | Real trades | Institution; no PEAD | Full |
| deHaan, Shevlin, Thornock, [Market (In)Attention and the Strategic Scheduling and Timing of Earnings Announcements](https://wallstreethorizon.com/upload/SSRN-id2545966_dehaan.pdf) | JAE 60, 2015 | 2000-2011 | US | Timing | 34.6% just before the open, 45.4% just after the close; 10% of dates mismatch | - | Yearly shares read by eye | Full |
| Lyle, Rigsby, Stephan, Yohn, [The Speed of the Market Reaction to Pre-Open versus Post-Close Earnings Announcements](https://business.columbia.edu/sites/default/files-efs/imce-uploads/LYLE%20LRSY_April_18_2018.pdf) | Apr 2018 | 2006-2015 | US | Timing | 96% outside hours | - | Working paper | Full |
| Hirshleifer, Lim, Teoh, [Driven to Distraction](https://mpra.ub.uni-muenchen.de/3110/1/MPRA_paper_3110.pdf) | JF 64, 2009 | 1995-2004 | US, above USD 1 | Forecast error quintiles; monthly | Long leg 0.75% a month alpha | None | EW; old | Full |
| Sadka, [Momentum and Post-Earnings-Announcement Drift Anomalies: The Role of Liquidity Risk](https://static1.squarespace.com/static/5e6033a4ea02d801f37e15bb/t/5f6297c1b82a6d4d0df5b8de/1600296900077/sadka_liquidity_momentum.pdf) | JFE 80, 2006 | 1983-2001 | NYSE | SUE; monthly | Part of the return is pay for liquidity risk | Not a net-return test | Old; read in part | Full (WP) |
| Fink, [A Review of the Post-Earnings-Announcement Drift](https://doi.org/10.1016/j.jbef.2020.100446) | J. Behav. Exp. Finance, 2021 | Review | - | - | Studies disagree on net profit | - | Secondary | Full (WP) |
| Livnat, slides on date errors (leiq.bus.umich.edu) | Jun 2006 | - | - | - | Restated data; filing about 3 weeks after release | - | Slides | Full |
| Ng, Rusticus, Verdi, [Implications of Transaction Costs for the Post-Earnings Announcement Drift](https://doi.org/10.1111/j.1475-679X.2008.00290.x) | JAR 46, 2008 | 1988-2005 (UNCONFIRMED) | US | PEAD portfolios | Costs cut profits significantly | Yes | No numbers seen | Abstract |
| Battalio, Mendenhall, [Post-Earnings Announcement Drift: Bounds on Profitability for the Marginal Investor](https://doi.org/10.1111/j.1540-6288.2011.00310.x) | Financial Review 46, 2011 | Not in abstract | US | Hedged portfolio | At least 14% a year net | Yes | Sample not seen; not long-only | Abstract |
| Chung, Hrazdil, [Market Efficiency and the Post-Earnings Announcement Drift](https://doi.org/10.1111/j.1911-3846.2011.01078.x) | CAR 28, 2011 | Not seen | US | PEAD | Profits remain in less efficient firms | Yes | No numbers seen | Abstract |
| Chordia, Goyal, Sadka, Sadka, Shivakumar, [Liquidity and the Post-Earnings-Announcement Drift](https://doi.org/10.2469/faj.v65.n4.3) | FAJ 65, 2009 | 1972-2005 | US, VW | SUE; monthly | L/S 0.04% liquid, 2.43% illiquid | 70-100% of profit | L/S | Abstract |
| Mendenhall, [Arbitrage Risk and Post-Earnings-Announcement Drift](https://doi.org/10.1086/422627) | J. Business 77, 2004 | Not seen | US | PEAD | Drift rises with arbitrage risk | Not seen | No numbers seen | Abstract |
| Doyle, Lundholm, Soliman, [The Extreme Future Stock Returns Following I/B/E/S Earnings Surprises](https://doi.org/10.1111/j.1475-679x.2006.00223.x) | JAR, 2006 | 1988-2000 | US | Analyst surprise | Returns mainly on the long side, highest in high-cost stocks | Discussed | Old | Abstract |
| Livnat, Mendenhall, [Comparing the Post-Earnings Announcement Drift for Surprises Calculated from Analyst and Time Series Forecasts](https://doi.org/10.1111/j.1475-679x.2006.00196.x) | JAR, 2006 | Not seen | US | Both surprise types | Drift larger with analyst forecasts | Not seen | No numbers seen | Abstract |
| Green, Hand, Zhang, [The Characteristics that Provide Independent Information about Average U.S. Monthly Stock Returns](https://doi.org/10.1093/rfs/hhx019) | RFS 30, 2017 | Not seen | US | Many characteristics | Non-microcap hedge returns not different from zero since 2003 | Not seen | Not PEAD alone | Abstract |
| Chordia, Subrahmanyam, Tong, [Have Capital Market Anomalies Attenuated in the Recent Era of High Liquidity and Trading Activity?](https://doi.org/10.1016/j.jacceco.2014.06.001) | JAE 58, 2014 | Not seen | US | Several anomalies | Returns about halved after decimal prices | Not seen | Not PEAD alone | Abstract |
| Zhang, Cai, Keasey, [Market Reaction to Earnings News: A Unified Test of Information Risk and Transaction Costs](https://doi.org/10.1016/j.jacceco.2013.08.002) | JAE 56, 2013 | Not seen | Not seen | Earnings surprise | Costs limit the first reaction and raise the drift | As an explanation | No numbers seen | Abstract |
| Berkman, Koch, Tuttle, Zhang, [Paying Attention: Overnight Returns and the Hidden Cost of Buying at the Open](https://doi.org/10.1017/s0022109012000270) | JFQA, 2012 | Not seen | US | Overnight and intraday | Extra cost near the open often exceeds the half-spread in high-attention stocks | Yes | Not PEAD | Abstract |
| Berkman, Truong, [Event Day 0? After-Hours Earnings Announcements](https://doi.org/10.1111/j.1475-679x.2008.00312.x) | JAR 47, 2009 | Not seen | US | Timing | Over 40% after hours; reaction one day later | - | Old | Abstract |
| Milian, [Unsophisticated Arbitrageurs and Market Efficiency](https://doi.org/10.1111/1475-679x.12070) | JAR, 2015 | Not seen | Stocks with active options | Prior announcement return | Top decile loses to bottom by 1.59% at the next announcement | Not seen | L/S | Abstract |
| Grégoire, Martineau, [How Is Earnings News Transmitted to Stock Prices?](https://econpapers.repec.org/RePEc:bla:joares:v:60:y:2022:i:1:p:261-297) | JAR 60, 2022 | 2011-2015 (UNCONFIRMED) | S&P 1500 (UNCONFIRMED) | Price discovery | After-hours prices adjust mostly through quotes | - | No numbers seen | Abstract |
| DellaVigna, Pollet, [Investor Inattention and Friday Earnings Announcements](https://doi.org/10.1111/j.1540-6261.2009.01447.x) | JF 64, 2009 | Not seen | US | Weekday | Friday: 15% lower first response, 70% higher delayed response | Not seen | Old | Abstract |
| Acker, Duck, [On the Reliability of I/B/E/S Earnings Announcement Dates and Forecasts](https://doi.org/10.2139/ssrn.1505360) | WP, 2009 | Not seen | I/B/E/S | Date errors | Many dates are not the announcement dates | - | Read through a page-reading tool | Secondary |
| Ben-Rephael, Da, Easton, Israelsen, [Who Pays Attention to SEC Form 8-K?](https://doi.org/10.2308/tar-2019-0425) | TAR, 2021 | Not seen | US | All 8-Ks | Prices move at the event and before the filing date | - | Not earnings alone | Abstract |
| Arif, Marshall, Schroeder, Yohn, [A Growing Disparity in Earnings Disclosure Mechanisms](https://ideas.repec.org/a/eee/jaecon/v68y2019i1s0165410118301228.html) | JAE 68, 2019 | Not seen | US | Joint release with 10-K | Muted reaction, greater drift | - | No numbers seen | Abstract |
| Li, Ramesh, [Market Reaction Surrounding the Filing of Periodic SEC Reports](https://doi.org/10.2308/accr.2009.84.4.1171) | TAR 84, 2009 | Not seen | US | Periodic reports | 10-Q moves prices only when it is the first earnings news | - | No numbers seen | Abstract |
| SEC rule, [Federal Register, 25 Mar 2004](https://www.govinfo.gov/content/pkg/FR-2004-03-25/html/04-6332.htm) | 2004 | - | - | Item 2.02 | In force 23 Aug 2004 | - | Read through a page-reading tool | Full, in part |

## 8. Caveats

- The Martineau chart numbers are my reading of the lines in the PDF (`digitize_martineau.py`). The axis check passed, but the paper prints no such table.
- The papers' periods (2006-2010, 2011-2015, 2016-2019) do not match the project's (2005-2014, 2015-2020). I found no usable result for 2020.
- Published returns include delisted stocks. This project's free prices mostly do not.
- "Full" means the relevant sections, not every page.
- I left out papers whose samples include 2021 or later, including some that dispute Martineau. This follows the protocol, but it means one side of a current debate is missing here.

## 9. Not checked

- Full text of Ng et al., Battalio and Mendenhall (2006, 2007, 2011), Chung and Hrazdil, Chordia et al. (2009, 2014), Mendenhall, Doyle et al. and Green et al. Several sites refused access and I did not work around it.
- How late 8-K filings are relative to press releases.
- Spreads by size for 2018-2020, and spreads at the open after earnings.
- Announcement timing by year for 2012-2020.
- Whether S&P 400 membership history is free, and anything on sec.gov.

## 10. Protocol disclosure

- **Holdout sighting:** one web search result list showed this headline: "Nvidia shares fall approximately 7% after Semafor report on 10-Q filing" (cryptobriefing.com). It is a single-stock return from after 2021. I did not open it or use it.
- Search result lists also showed titles of papers with samples after 2020. I did not open them and saw no performance figures.
- No request was sent to sec.gov. No stock prices were downloaded. No performance of an earnings rule was computed; the scripts only read published charts and do cost and sample-size arithmetic.

## 11. Files

Scripts and outputs in this folder: `digitize_martineau.py`, `digitize_probe.py`, `ticks.py`, `render.py`, `entry_delay.py`, `cost_power.py`, `openalex.py`, `titles.py`, `fig5_digitised.txt`, `fig8_digitised.txt`, `cost_power_output.txt`. Text copies and page images: `data/research/agents/C3_implement/`.
