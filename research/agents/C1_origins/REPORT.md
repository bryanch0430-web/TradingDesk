# C1. Origins and signal definition of Post-Earnings Announcement Drift (PEAD)

Agent C1_origins. All sources checked on 2026-12-28. Reading only: no price was downloaded and no performance was computed.

**How to read the evidence.** `P` = `C:/Users/Bryan/Documents/S3-event-research/.claude/worktrees/pead/data/research/agents/C1_origins/pdf`. A reference such as `lm2006_resubmit:1376` means line 1376 of `P/lm2006_resubmit/lm2006_resubmit.txt`, the text of the PDF I downloaded. Web links are in the evidence table (section 9).

**Labels.** CONFIRMED = I read the number in the paper itself, or in the paper's own abstract. UNCONFIRMED = I have it only second hand, and the second-hand source is named. CONFIRMED means "the paper says this". It does not mean the effect was re-tested.

---

## 1. Conclusion

1. PEAD is real in the historical literature, but it is not one signal. There are three families: a seasonal random-walk surprise (this quarter's EPS minus the same quarter last year), an analyst surprise (actual minus consensus), and the announcement return (the stock's own abnormal return over about three days). They select partly different stocks and behave differently.
2. The gross long leg over about one quarter, against a size or size/book-to-market benchmark, lies between about +0.1% and +3.6% in most papers read. The exceptions are +5.4% and +7.3% in one paper, for stocks extreme on both random-walk and analyst surprise, with low-priced stocks included. The result depends on the signal and the universe. Most of the well-known numbers (4% to 5% a quarter) are long-short, and a long-only account cannot earn the short side.
3. For the signal that is easiest to rebuild without a licence (random-walk EPS) in stocks that analysts follow, the long leg was +0.2% a quarter in one study (top decile, size/book-to-market benchmark, extreme returns removed, 1987-2002) and +2.2% in another (top quintile, size benchmark, nothing removed, 1993-2002). The designs differ in several ways at once, so I cannot say which difference causes the gap. In stocks without analysts, mostly very small, it was +2.9%.
4. The effect weakened long before 2021, but papers disagree on how far. In Martineau's regressions, random-walk drift in non-microcap stocks is significant at 1% only for 1973-1990. In Novy-Marx's long-short factors it was still there gross in 1994-2012 (SUE 0.46%/month, t 3.53; announcement return 0.43%, t 4.26) but no longer significant after costs (0.22%, t 1.47; 0.11%, t 0.84).
5. Costs decide the matter. In the only paper I read that measures a long leg net of real quoted spreads, the average trade made +4.6%, but the median trade lost 1.6% and only 47.4% of trades were positive. That result needs a licensed analyst signal and includes stocks priced from $1. Their long-short net result falls only from 4.18% to 3.61% when stocks under $10 are dropped, but they do not give the long leg or the median for that group in the text I read.
6. The announcement return needs only prices and a correct announcement date and time. That makes it the cheapest signal to test honestly. One working paper (Brandt et al., 1987-2004) finds that nearly all of its drift arrives in the three days around the NEXT announcements. A published paper (Milian 2015) finds the opposite sign there for stocks with active options. The two disagree on exactly the liquid stocks this project could trade.
7. On this evidence alone, the prior for a USD 1,280, long-only, non-microcap PEAD position being profitable after costs is low. "No edge" is the outcome the literature makes most likely for liquid stocks. The literature does not settle small stocks, where spreads are large.

---

## 2. What precisely is the signal

### 2.1 Seasonal random-walk surprise (SRW SUE)

| Item | Definition in the literature | Evidence | Label |
|---|---|---|---|
| Numerator | EPS this quarter minus EPS in the same quarter last year, split-adjusted | `hxz2019:3202-3206`; `lm2006_resubmit` Table 5 note 7 | CONFIRMED |
| Numerator with drift | As above, minus the average of the last 8 seasonal changes | `ear08` eq. 2-3, about line 285 | CONFIRMED |
| Numerator in Bernard-Thomas 1989 | A seasonal model with an autoregressive term and drift, following Foster 1977, estimated on 16 to 24 past quarters | `hhs_diss:2022` for the 16/24; Gow and Ding textbook page for the model | UNCONFIRMED (second hand) |
| Scaling A | Standard deviation of the last 8 seasonal changes (at least 6) | `hxz2019:3205-3207`; `nm15` data section | CONFIRMED |
| Scaling B | Stock price at quarter end | `lm2006_resubmit` Table 5 note 4 | CONFIRMED |

Scaling A gives a t-statistic-like number. Scaling B gives a yield-like number and gives large values to low-priced stocks. They are not interchangeable, so one must be fixed before any test.

### 2.2 Analyst surprise

- Actual EPS minus the mean or median of each analyst's latest forecast in the 90 days before the announcement, divided by price. CONFIRMED (`lm2006_resubmit` Table 5 note 7; `martineau:282`, median and price 5 days before).
- It needs dated, individual analyst forecasts and an "actual" on the same basis, in practice licensed I/B/E/S data. A consensus shown on a free website today is not a point-in-time record of what was expected then.
- Livnat and Mendenhall's draft contradicts itself on scaling: the text says price and a Table 2 note says dispersion. The published version should be checked before copying the recipe.

### 2.3 Announcement return (EAR, CAR3, Abr)

| Paper | Window (day 0 = announcement) | Benchmark | Evidence |
|---|---|---|---|
| Brandt et al., June 2007 | -1 to +1 | Matching one of 6 size/book-to-market portfolios | `ear08` eq. 4, about line 292 |
| Hou, Xue, Zhang | -2 to +1 | Value-weighted market | `hxz2019:3221-3233` |
| Novy-Marx | 3 days | Market | `nm15` data section |

All CONFIRMED. A conflict to know about: the abstract of Foster, Olsen and Shevlin 1984 says expectation models based on security returns show no drift (CONFIRMED, abstract). Later papers do find it (1972-2016). Brandt et al. note that the 1984 paper scaled the announcement return by its own volatility (`ear08` introduction; second hand). So the scaling of this signal matters too.

### 2.4 How stocks are ranked

- Deciles or quintiles are standard. The cut-offs should come from the PREVIOUS quarter's distribution, because the current quarter's distribution is not known until every firm has reported. CONFIRMED (`ear08:305`; `martineau:498`; `caltech_peads` Table 2 note). Using current-quarter ranks was the known look-ahead error in early work (`hhs_diss`, methodology section, citing Holthausen 1983; second hand).
- Livnat and Mendenhall 2006 do use current-quarter ranks (`lm2006_resubmit` Table 5 note 4). They cite Bernard and Thomas 1990 that it makes little difference, but the rule cannot be traded as written.
- Monthly calendar-time versions rank on the most recent surprise, require the fiscal quarter to have ended within 6 months, and use NYSE cut-offs (`hxz2019:3207-3215`).

---

## 3. Long leg versus short leg

This is the central table for a long-only project. Every row is GROSS except the last one. "Long" is the top bucket's abnormal return against the paper's benchmark, not against cash.

| Source | Sample | Signal and universe | Holding | Long | Short | Hedge | Evidence |
|---|---|---|---|---|---|---|---|
| Ball and Brown 1968 | 1957-65 | Annual EPS change, sign only, 261 NYSE firms | Month 0 to +2 | about +0.3% | about -1.0% | about 1.3% | `ballbrown68:691,693` (1.056 to 1.059; .887 to .878) |
| Livnat-Mendenhall draft | 1987-2002 | SRW, firms WITHOUT analysts, decile | Day +2 to next announcement +1 | +2.90% | -1.65% | 4.55% | `lm2006_resubmit:1358,1376` |
| same | 1987-2002 | SRW, firms WITH analysts, decile | same | **+0.21%** | -2.84% | 3.05% | same lines |
| same | 1987-2002 | Pure I/B/E/S analyst surprise, decile | same | +0.56% | -4.10% | 4.66% | same lines |
| Brandt et al. 2007 draft | 1987-2004 | SRW SUE, quintile | 60 trading days from +2 | +1.76% | -1.18% | 2.95% | `ear08` Table 2A |
| same | 1987-2004 | EAR, quintile | 60 trading days | +1.66% | -1.17% | 2.84% | same |
| same | 1987-2004 | Top quintile of both | 60 trading days | **+3.61%** | -2.07% | about 5.7% | `ear08` Table 3A |
| Katz et al. 2018 | 1985-2014 Q2 | Analyst surprise, decile | Day +2 to +92 | +3.3% | -1.8% | 5.1% | `caltech_peads` Table 2 (lines 1565-1582) |
| Hirshleifer et al. 2009 | 1995-2004 | Analyst surprise, quintile, equal weight | Monthly, up to 3 months | +0.75%/month alpha (s.e. 0.26) | -0.57% (s.e. 0.36) | 1.32% | `hlt09uci` Table VII, "All" row |
| Novy-Marx 2015 | 1975-2012 | SUE, LARGE half of NYSE, value weight | Monthly | **+0.13%/month alpha (t 2.80)** | -0.11% | 0.24% | `nm15` Table A4 (about lines 1600-1606) |
| same | 1975-2012 | SUE, SMALL half | Monthly | +0.55%/month (t 9.05) | -0.25% | 0.79% | `nm15` about line 1627 |
| same | 1975-2012 | CAR3, LARGE / SMALL | Monthly | +0.13% (t 2.54) / +0.38% (t 7.83) | -0.08% / -0.36% | 0.21% / 0.74% | same |
| Battalio-Mendenhall 2006 draft | 1993-2002 Q1 | SRW, quintile, analyst-covered, size benchmark, untrimmed | Day +1 close to next announcement | **+2.2% (t 8.39)** | -1.0% | 3.2% | `battalio:1083-1108` (Table 2, column "All") |
| same | same | Analyst surprise, quintile | same | +3.3% | -1.8% | 5.1% | `battalio:1116` (Table 2, row "All") |
| same | same | Top quintile of BOTH | same | +5.4% (+3.8% when the extreme 0.5% of returns is trimmed) | -2.3% | 7.7% | `battalio:482-489` |
| same | same | Extreme decile on BOTH SRW and analyst, price at least $1 | First tradable close to next announcement | +7.30% gross (median +1.05%, sd 51%) | -3.19% | 10.49% | `battalio:1140-1175`, scenario 3 |
| same, NET of full quoted spread | same | same (2,637 long trades) | same | **mean +4.61% (t 4.63), median -1.56%, 47.4% positive** | about zero for short sellers (stock +0.43%) | 4.18% | `battalio:1240-1264`, scenario 7 |

All rows CONFIRMED from the named document.

### What the table says

1. **It is wrong to say simply "the long leg is weak" or "the long leg is strong".** It depends on the signal.
   - Random-walk surprise in analyst-followed firms: the long leg is close to zero in Livnat and Mendenhall, where the short leg carries the result. In Battalio and Mendenhall it is +2.2% and larger than the short leg. The studies differ in benchmark, bucket width and trimming, and I cannot say how much each contributes.
   - Analyst surprise: the long side is the larger side in Battalio, Katz and Hirshleifer. The abstract of Doyle, Lundholm and Soliman 2006 also says returns are more concentrated in the long portion. Livnat and Mendenhall's pure I/B/E/S row (+0.56% long, -4.10% short) goes the other way, so papers disagree even within this family.
   - Bernard and Thomas 1989: about +2% long and -2% short over 60 days, contributing about equally (`fink2020:160`, `hhs_diss:363`; UNCONFIRMED, second hand).
2. **The benchmark matters as much as the signal.** In Livnat and Mendenhall the AVERAGE firm had an abnormal return of -1.20% (with analysts) or -0.94% (without) (`lm2006_resubmit:1384`). Their long leg of +0.21% is therefore about +1.4 points better than an average sample firm, but only +0.21% better than the size/book-to-market portfolio an investor could hold instead. A test that compares only with "the average reporting stock" would look better than what an investor gains.
3. **The average is not the typical trade.** In Katz et al., 51.8% of top-decile firm-quarters were positive, with a standard deviation of 29.9% around a mean of 3.3%. In Battalio and Mendenhall the median long trade is negative after spreads. The profit sits in a few large winners.
4. **Sample size needed (my arithmetic on the published figures).** For a mean to reach t = 2 with independent trades, n = (2 x sd / mean) squared.
   - Katz long leg, 3.3% mean and 29.9% sd: about 330 trades, gross.
   - Livnat-Mendenhall SRW long leg, 0.21% mean and about 22.3% sd (sd of all firms, `lm2006_resubmit:1267`): about 45,000 trades.
   - Real trades cluster in earnings seasons, so the true need is higher.

---

## 4. Size split

| Finding | Evidence | Label |
|---|---|---|
| Long-short SUE spread by NYSE size quintile, small to large: 1.50, 0.76, 0.53, 0.26, 0.26 %/month. CAR3: 1.29, 0.76, 0.46, 0.32, 0.20 | `nm15:523,549` (Table 3) | CONFIRMED |
| Stocks WITH active options, 1996-2010: at the next announcement the top decile of past announcement return earns +0.14% (not significant, median +0.08%) and the bottom decile +1.43%, so the spread is -1.29% (significant at 1%). Stocks WITHOUT active options: top -0.16% (not significant), bottom -0.81%, spread +0.65% (+1.02% in 1996-2003, +0.28% and not significant in 2003-2010) | `aea2014` Table 4, panels A and B (about lines 1505-1545) | CONFIRMED (draft) |
| Same signal, value weight with NYSE cut-offs against equal weight with all stocks: Sue1 0.46 against 1.34 %/month; Abr1 0.70 against 1.52; Sue6 0.16 (t 1.44) against 0.64 | `hxz2019:1062-1072` | CONFIRMED |
| Top 1,000 firms: three-day return at the next announcement of the top EAR quintile is +0.71% to +1.07% across SUE groups, and the EAR spread is 0.89% to 1.40%. The SUE spread is mostly insignificant and often negative | `ear08` Table 7, one quarter ahead, and section 4.4.2 | CONFIRMED |
| Value-weighted long-short: 0.04%/month in the most liquid stocks and 2.43%/month in the most illiquid | Chordia et al. 2009, abstract | CONFIRMED (abstract) |
| Size explained 61% of the variation in drift in 1974-81 | Foster, Olsen, Shevlin 1984, abstract | CONFIRMED (abstract) |
| About half of random-walk announcements have no analyst; since 2000 about 80% of those firms are microcaps | `martineau:368-374` | CONFIRMED |

A headline number based on equal weighting of all stocks is mostly a microcap number.

---

## 5. Did it survive to 2020

No figure in this report uses data after 2019.

| Finding | Evidence | Label |
|---|---|---|
| SRW drift by period (analyst-followed): 4.51% (1987-92), 3.59% (1993-98), 2.77% (1999-2002) per quarter. These are regression slopes from bottom to top decile, not portfolio returns | `lm2006_resubmit` Table 9 (line 1827 for the middle period) | CONFIRMED |
| Novy-Marx, long-short, GROSS, 1994-2012: SUE 0.46%/month (t 3.53), CAR3 0.43%/month (t 4.26). Early half: 0.71% and 0.63% | `nm15:391-394` and Table 2, panels B and C | CONFIRMED |
| Novy-Marx, long-short, net of costs with turnover control, 1994-2012: SUE 0.22%/month (t 1.47), CAR3 0.11%/month (t 0.84) | `nm15` Table A1, panels B and C | CONFIRMED |
| Martineau, random-walk surprise, all but microcaps: slope significant at 1% in 1973-1990, at 10% in 1991-95, and never positive and significant in any later period to 2019 | `martineau` Table 4B | CONFIRMED |
| Martineau, analyst surprise, all but microcaps: positive and significant in 1984-95 and 2001-05; not significant in 1996-2000 or 2006-15; significantly NEGATIVE (5%) in 2016-19 | `martineau` Table 3B | CONFIRMED |
| Martineau, microcaps: random-walk slope still significant at 1% in 2016-19 over days 2-60, though the text says it is concentrated in days 2-5. The analyst slope is not significant in 2016-19 | `martineau` Tables 3B and 4B; `martineau:630-641` | CONFIRMED |
| In 2006-10 drift remained only in the TOP analyst-surprise quintile, and was gone from 2011 | `martineau:443-447` | CONFIRMED |
| Brandt et al. report the opposite for EAR up to 2004: the spread at the next announcement rose from 2.67% (1987-95) to 3.14% (1996-2004) | `ear08` Table 5B | CONFIRMED |

Cautions on Martineau:
- The slopes are per decile rank, with firm and quarter fixed effects. They are not a tradable portfolio return.
- The paper's text dates the end of random-walk drift for larger stocks to 1990, while its table note says 1996.
- He did not test EAR, so his "drift is gone" does not cover the announcement-return signal. Novy-Marx (1994-2012: positive gross, not significant net) and Milian (1996-2010: reversed for optionable stocks) do cover it.

---

## 6. Holding period and entry timing

### 6.1 Holding period: two designs that look alike and are not

- **Design A:** day +2 to day +60 or +61 (Bernard-Thomas style; Hirshleifer; Martineau; Brandt).
- **Design B:** day +2 to one day after the NEXT announcement (Livnat-Mendenhall; Battalio).

A quarter has about 63 trading days, so Design A often stops just before the next announcement. For EAR that is costly. The top quintile earns +1.66% over 60 days, and then +1.65% in only THREE days around the next announcement (+1.85%, +1.96% and +1.81% at the three after that). The paper reports that nearly all EAR drift arrives in those windows and that part of the rest reverses (`ear08` Table 2, section 4.1). CONFIRMED.

**This is disputed.** Milian's draft, with a two-day window (0 to +1) and a market-index adjustment, finds the top decile earning only +0.14% (with active options) or -0.16% (without) at the next announcement, against Brandt's +1.65%. Samples, windows, benchmarks and cut-offs differ, and I could not reconcile them. Milian's paper was published in the Journal of Accounting Research in 2015, and its abstract gives an even larger reversal: -1.59% for the return signal and -1.43% for the surprise signal. I found no journal version of Brandt et al. So the central claim for holding EAR through the next announcement rests on one working paper and is contradicted, for optionable stocks, by a published one. CONFIRMED that both papers say this; which one is right is UNCONFIRMED.

The random-walk SUE drift is spread more evenly: +0.61% in the next announcement window out of a 60-day drift of +1.76%. CONFIRMED (same table).

Drift is mostly within 60 trading days, with some up to 240 days (`hhs_diss:360-362` on Bernard-Thomas; UNCONFIRMED, second hand). In Hou, Xue and Zhang, value-weighted SUE is significant for one month but not for a 6-month or 12-month hold (t 3.48, then 1.44 and 0.73), while Abr stays significant (5.45, 3.41, 2.99) (`hxz2019:1062-1074`). CONFIRMED.

### 6.2 Entry timing

Evidence from Battalio and Mendenhall (`battalio`, all CONFIRMED):
- At the close of the database's announcement date, 29.5% of good-news and 37.2% of bad-news announcements were not yet public. Buying at that close is look-ahead (lines 464-468).
- That error overstates the hedge return by 2.66% a quarter. Waiting for the next day's close is safe in over 99% of cases and understates it by 1.12% (lines 105-109).
- For the long leg the average is 8.80% (biased date), 7.30% (true first tradable close) and 7.01% (next day's close) (Table 3).
- Announcements after the close rose from 15% (an early-1980s study) to 42.3% in 2000 and 48.8% in 2004 (lines 254-256, citing other studies).

**Consequence:** without a time stamp, enter at the close of day +1 at the earliest. For the EAR signal, whose window ends on day +1, the first honest entry is after the day +1 close: the day +2 open or later, or the day +1 close only if the rank is computed before it. Papers start counting on day +2.

---

## 7. Gross, net and point-in-time data

### 7.1 Costs

| Finding | Evidence | Label |
|---|---|---|
| Quoted spread of the good-news firms, 1993-2002: mean 2.69%, median 1.97%; mean 3.39% at the event | `battalio:589-590,1197` | CONFIRMED |
| Conventional long-short factors cost about 35 bp/month (SUE) and 50 bp/month (CAR3), enough to remove most of the return | `nm15:1187-1203` | CONFIRMED |
| Net with turnover control, 1975-2012: SUE 0.32%/month (t 3.40), CAR3 0.19%/month (t 2.50); later half not significant | `nm15` Table A1 | CONFIRMED |
| Costs take 70% to 100% of the paper profit | Chordia et al. 2009, abstract | CONFIRMED (abstract) |
| Costs significantly reduce profit, and the high-return firms are the high-cost firms | Ng, Rusticus, Verdi 2008, abstract | CONFIRMED (abstract) |
| Ball and Brown saw no abnormal profit unless costs were within about 1% | `ballbrown68:890` | CONFIRMED |

None of these papers includes a per-order minimum commission. For a USD 1,280 position that minimum is a separate drag, to be measured by whoever covers costs. Spreads have fallen since 1993-2002, and the drift appears to have fallen too, so old gross drift must not be paired with modern spreads.

### 7.2 Original versus restated earnings

- The Compustat quarterly file is continuously restated, unlike the annual one (`lm2006_resubmit:360-371`). A surprise computed from it may never have been visible to an investor.
- Using as-first-reported EPS lowers the hedge drift by 20 to 54 bp a quarter (`lm2006_resubmit:936-948`). The difference is significant at 5% when special items are excluded and at 10% otherwise. The authors call it small next to a drift of 3% to 5%.
- On the long leg alone the change is 0.24% to 0.11% (all items) and 0.29% to 0.26% (excluding special items) (Table 5). This is small in points and not tested separately. Do not read it as "restatement halves the long leg".
- The published abstract says restatement does not explain why analyst-based drift is larger. That is a different question from whether restated data bias a backtest.

All CONFIRMED.

**What must be point-in-time for each signal:**

| Need | SRW SUE | Analyst SUE | Announcement return |
|---|---|---|---|
| EPS as first reported | Yes | Yes | No |
| Share count or split factor known then | Yes | Yes | Only for the price series |
| Dated analyst forecasts | No | Yes (licensed) | No |
| Correct announcement DATE | Yes | Yes | **Critical, because it defines the signal** |
| Announcement TIME (before or after market) | For entry | For entry | For entry and for the window |
| Dead and delisted companies | Yes | Yes | Yes |

A wrong date hurts EAR most, because the window would then miss the news. Livnat and Mendenhall kept only firms whose Compustat and I/B/E/S dates agreed within one day.

---

## 8. Economic mechanisms, and which are testable

"Prices + EPS" means daily prices, volume, announcement dates and as-reported EPS, without licensed data.

| Mechanism | Idea | Evidence | Testable with prices + EPS? |
|---|---|---|---|
| Naive earnings expectations | Seasonal EPS changes are autocorrelated (about 0.34, 0.19, 0.06, -0.24 at lags 1-4) and investors ignore it, so reactions at the next four announcements are predictable: 1.32%, 0.70%, 0.04%, -0.66% | Bernard and Thomas 1990, via `klw06:149-154`. UNCONFIRMED second hand; Kothari et al. replicate the autocorrelations as 0.34, 0.18, 0.05, -0.29, CONFIRMED (`klw06:463`) | **Yes, best test.** Signs should be +, +, about 0, - |
| Partial underestimation | The market uses the pattern but underestimates it by about 50% | Ball and Bartov 1996, abstract, CONFIRMED | Yes, same test |
| The pattern was learned and overshot | With active options, last quarter's winners underperform last quarter's losers at the next announcement, by 1.29% (return signal) or 0.73% (analyst surprise), 1996-2010 | Milian 2013 draft, `aea2014:18-22,88-92`, CONFIRMED (published 2015 abstract: 1.59% and 1.43%) | Yes, with dollar volume as a stand-in for active options |
| Limited attention | Drift is larger after busy announcement days: good-minus-bad 7.18% on the busiest decile of days, 2.66% on the quietest. Friday announcements have 15% less immediate and 70% more delayed response | `hlt09uci` Table II; DellaVigna and Pollet 2009, abstract. Both CONFIRMED | Yes: weekday and number of same-day announcements. The pattern is not monotonic across deciles |
| Trading costs and illiquidity | Drift survives where it is expensive to remove | Chordia 2009 and Ng 2008, abstracts, CONFIRMED | Yes: split by price, size, dollar volume. If drift exists only in costly stocks, the long-only investor cannot have it |
| Arbitrage risk | Drift is larger where idiosyncratic volatility is high | Mendenhall 2004, abstract, CONFIRMED | Yes |
| Risk premium | Higher return as pay for risk | Beta shifts are too small and the hedge gained in each of the 13 years 1974-86 (`lm2006_resubmit:184-190` on Bernard-Thomas 1989; UNCONFIRMED, second hand). Liquidity risk remains debated (Sadka 2006, not read) | Partly: beta, size, value, momentum controls |
| Announcement premium | Stocks tend to rise around announcements whatever the news | `wharton2011` (Savor and Wilson), CONFIRMED | Yes. **It is a confounder:** the control must be same-date announcers with middling surprise, not only an index |
| Price momentum | Winners overlap with positive surprises (rank correlation 29% for SUE, 14% for CAR3) | `nm15:144-146`, CONFIRMED | Yes, control needed |
| Analyst underreaction | Analysts adjust too slowly, explaining at most half of the drift | Abarbanell and Bernard 1992, abstract, CONFIRMED | No (needs forecast history) |
| Disposition effect | Holders sell winners too early and slow the rise | Frazzini 2006, abstract, CONFIRMED | No (needs fund holdings); a price-based proxy is weaker |

---

## 9. Evidence table

"Read" column: FULL = the document's text is on disk and I read the relevant sections. ABSTRACT = the paper's own abstract only (via OpenAlex, no key). SECOND HAND = only as described by another paper.

| # | Title | Authors | Publication date | Link | Sample | Universe | Signal | Holding | Reported effect | Costs | Limitations | Read |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | An Empirical Evaluation of Accounting Income Numbers | Ball, Brown | Autumn 1968, J. Accounting Research 6(2) 159-178 | https://doi.org/10.2307/2490232 | Fiscal 1957-65 | 261 NYSE firms, December year-end | Sign of annual income change | Monthly, -12 to +6 | Most of the move comes before the report; after it about +0.3% long and -1.0% short in two months | Discussed only: no profit unless costs within about 1% | Survivors, annual data, monthly prices | FULL |
| 2 | Earnings Releases, Anomalies, and the Behavior of Security Returns | Foster, Olsen, Shevlin | Oct 1984, Accounting Review 59(4) 574-603 | https://doi.org/10.2308/tar-4483133 | 1974-81 | US firms (details not seen) | SUE from time-series models; also return-based | About 60 days (not verified) | Surprise explains 81% and size 61% of drift variation; no drift for return-based models | Not seen | Return-based result contradicted later | ABSTRACT |
| 3 | Post-Earnings-Announcement Drift: Delayed Price Response or Risk Premium? | Bernard, Thomas | 1989, J. Accounting Research 27, from p. 1 | https://doi.org/10.2307/2491062 | 1974-86 | NYSE/AMEX | Time-series SUE, prior-quarter deciles | 60 days, up to 240 | About +2% long, -2% short, 4.2% hedge (18% annualised) | Authors judge 4% probably within costs for the average firm (via `battalio:533`) | Long-short; report-date close entry | SECOND HAND (rows 8, 16, 17) |
| 4 | Evidence that stock prices do not fully reflect the implications of current earnings for future earnings | Bernard, Thomas | Dec 1990, J. Accounting and Economics 13(4) 305-340 | https://doi.org/10.1016/0165-4101(90)90008-r | 1974-86 | US firms (details not seen) | Time-series SUE | Next 4 announcements | 1.32%, 0.70%, 0.04%, -0.66% | Not seen | Long-short | SECOND HAND (row 15) |
| 5 | Momentum Strategies | Chan, Jegadeesh, Lakonishok | Dec 1996, J. Finance 51(5) 1681-1713 | https://doi.org/10.1111/j.1540-6261.1996.tb05222.x | Not verified | US | SUE, announcement return, analyst revision | 6 and 12 months | Hedge SUE 6.8% and 7.5%; announcement return 5.9% and 8.3% (via `hxz2019:1017,1026`) | Not seen | Long-short; long leg not seen | ABSTRACT, numbers SECOND HAND |
| 6 | Comparing the Post-Earnings Announcement Drift for Surprises Calculated from Analyst and Time Series Forecasts | Livnat, Mendenhall | 2006, J. Accounting Research 44(1) 177-205; draft of 9 Apr 2004 | https://doi.org/10.1111/j.1475-679X.2006.00196.x ; draft https://pages.stern.nyu.edu/~jlivnat/jar%20resubmit.pdf | 1987-2002 | NYSE, AMEX, NASDAQ, price above $1 | SRW and analyst, scaled by price | +2 to next announcement +1 | See section 3 | Gross | Current-quarter ranks, extreme returns deleted, draft may differ from print | FULL draft; published version ABSTRACT |
| 7 | Earnings Announcements are Full of Surprises | Brandt, Kishore, Santa-Clara, Venkatachalam | June 2007 version read; SSRN 909563 has a later one | https://www.anderson.ucla.edu/documents/areas/fac/finance/ear.pdf | 1987-2004 | Compustat and CRSP firms | EAR (-1 to +1) and SRW SUE, prior-quarter quintiles | 60 to 360 days; next 4 announcements | EAR 6.3% a year, SUE 5.6%, both together about 11%; 60-day long leg +1.66% EAR, +1.76% SUE, +3.61% both | Gross | Working paper; benchmark is only 6 portfolios. The later version's 7.55% and about 12.5% were seen in search snippets only: UNCONFIRMED | FULL (June 2007) |
| 8 | Post-Earnings Announcement Drift: Timing and Liquidity Costs | Battalio, Mendenhall | Draft 10 Oct 2006 | http://home.business.utah.edu/finea/Trading%20the%20SUE%20Manuscript.pdf | 1993-2002 Q1 | Price at least $1, analyst-covered | Extreme on both SRW and analyst | First tradable close to next announcement | Long net mean +4.61%, median -1.56% | Quoted spreads, no commission | Outliers not trimmed; needs analyst data; low-priced stocks | FULL |
| 9 | The Extreme Future Stock Returns Following I/B/E/S Earnings Surprises | Doyle, Lundholm, Soliman | 2006, J. Accounting Research 44(5) 849-887 | https://doi.org/10.1111/j.1475-679x.2006.00223.x | 1988-2000 | Analyst-covered | Analyst surprise | Up to 3 years (search snippet, UNCONFIRMED) | Larger, longer, more concentrated in the long side; firms tend to be neglected | Not seen | Neglected, low-coverage stocks | ABSTRACT |
| 10 | Implications of Transaction Costs for the Post-Earnings Announcement Drift | Ng, Rusticus, Verdi | 2008, J. Accounting Research 46(3) 661-696 | https://doi.org/10.1111/j.1475-679x.2008.00290.x | 1988-2005 (Kellogg article) | US | SUE | 12 months (search snippet) | Profit significantly reduced; concentrated in high-cost firms | Yes, spreads and commission | Net numbers not seen | ABSTRACT |
| 11 | Liquidity and the Post-Earnings-Announcement Drift | Chordia, Goyal, Sadka, Sadka, Shivakumar | July 2009, Financial Analysts Journal 65(4) 18-32 | https://doi.org/10.2469/faj.v65.n4.3 | Not verified | US by liquidity | SUE | Monthly | 0.04%/month most liquid, 2.43%/month most illiquid | Costs take 70% to 100% | Long-short | ABSTRACT |
| 12 | Driven to Distraction: Extraneous Events and Underreaction to Earnings News | Hirshleifer, Lim, Teoh | Oct 2009, J. Finance 64(5) | https://cpb-us-e2.wpmucdn.com/sites.uci.edu/dist/c/362/files/2011/02/Driven-to-Distraction-Extraneous-Events-and-Underreaction-to-Earnings-News.pdf | 1995-2004 | Analyst-covered with controls | Analyst surprise and same-day count | +2 to +61; monthly | Long leg alpha 0.75%/month; hedge 1.64% on busy days, 0.77% on quiet days | Gross | Equal weight, 10 years | FULL (relevant sections) |
| 13 | Fundamentally, Momentum is Fundamental Momentum | Novy-Marx | Feb 2015, NBER WP 20984 | https://mysimon.rochester.edu/novy-marx/research/FMFM.pdf | 1975-2012 | All, large and small split at NYSE median | SUE (8-quarter sd) and CAR3 | Monthly rebalance | Long-leg alpha: large 0.13%/month, small 0.55% (SUE) and 0.38% (CAR3) | Gross and net | Factor portfolios of 30%, not extreme deciles; long leg is gross | FULL |
| 14 | Replicating Anomalies | Hou, Xue, Zhang | 2020, Review of Financial Studies 33(5) 2019-2133 | https://global-q.org/uploads/1/2/2/6/122679606/houxuezhang2019rfs.pdf | 1967-2016 (announcement return from 1972) | NYSE, AMEX, NASDAQ | SUE, Abr, Re | 1, 6, 12 months | Value weight: Sue1 0.46%, Abr1 0.70%/month; Sue6 not significant | Gross | Long-short only | FULL (PEAD sections) |
| 15 | Stock Returns, Aggregate Earnings Surprises, and Behavioral Finance | Kothari, Lewellen, Warner | Draft revised Nov 2004; J. Financial Economics 2006 | https://web.mit.edu/lewellen/www/Documents/Earnings.pdf | Own data plus review | US | Seasonal EPS change | Quarterly | Autocorrelations 0.34, 0.18, 0.05, -0.29 | Gross | Main topic is aggregate earnings | FULL (relevant sections) |
| 16 | A Review of the Post-Earnings-Announcement Drift | Fink | 20 Nov 2020, Univ. Graz WP 2020-04 | https://static.uni-graz.at/fileadmin/sowi/Working_Paper/2020-04_Fink.pdf | Review | - | All | - | Catalogue of mechanisms | - | Secondary source | FULL |
| 17 | The Pricing of Earnings: Essays on the Post-Earnings Announcement Drift and Earnings Quality Risk | Setterberg | 2011, doctoral thesis, Stockholm School of Economics | https://ex.hhs.se/dissertations/478678-FULLTEXT02.pdf | Review and Swedish data | - | Time-series SUE | - | Used only for Bernard-Thomas 1989 and methodology | - | Secondary source | Relevant sections |
| 18 | Rest in Peace Post-Earnings Announcement Drift | Martineau | Draft 20 Aug 2021; Critical Finance Review 2022 | https://osf.io/z7k3p/download ; https://doi.org/10.1561/104.00000122 | 1973-2019 | Compustat 593,654 and I/B/E/S 312,462 announcements | Analyst and random walk | +2 to +60 | See section 5 | Gross | Slopes, not portfolios; no EAR | FULL draft |
| 19 | The Post-Earnings Announcement Drift: An Anomalous Anomaly | Katz, McCubbins, McMullin | 3 Nov 2018 | https://jkatz.caltech.edu/documents/28622/peads.pdf | 1985-2014 Q2 | 250,186 firm-quarters | Analyst surprise, prior-quarter deciles | Day +2 to +92 | Long +3.3%, short -1.8%; 51.8% of long positive | Gross | Pools 30 years; microcaps included | FULL |
| 20 | Investor Inattention and Friday Earnings Announcements | DellaVigna, Pollet | 2009, J. Finance | https://doi.org/10.1111/j.1540-6261.2009.01447.x | Not verified | US | Analyst surprise and weekday | Not verified | Friday: 15% less immediate, 70% more delayed response | Not seen | Author copy returned 404 | ABSTRACT |
| 21 | How naive is the stock market's use of earnings information? | Ball, Bartov | June 1996, J. Accounting and Economics | https://doi.org/10.1016/0165-4101(96)00420-x | Not verified | US | Time-series SUE | Next announcements | Autocorrelation underestimated by about 50% | Not seen | - | ABSTRACT |
| 22 | Tests of Analysts' Overreaction/Underreaction to Earnings Information... | Abarbanell, Bernard | July 1992, J. Finance | https://doi.org/10.1111/j.1540-6261.1992.tb04010.x | Not verified | US | Analyst errors | - | At most about half the needed size | - | - | ABSTRACT |
| 23 | The Disposition Effect and Underreaction to News | Frazzini | 2006, J. Finance | https://doi.org/10.1111/j.1540-6261.2006.00896.x | Not verified | US | News and holders' gains | Monthly | Alpha above 200 bp/month | Not seen | Long-short; needs holdings | ABSTRACT |
| 24 | Arbitrage Risk and Post-Earnings-Announcement Drift | Mendenhall | Oct 2004, J. Business 77(4) 875-894 | https://doi.org/10.1086/422627 | Not verified | US | Analyst surprise | Quarter | Drift strongly related to arbitrage risk | Not seen | - | ABSTRACT |
| 25 | Earnings Announcements and Systematic Risk | Savor, Wilson | Draft, Dec 2011 | https://faculty.wharton.upenn.edu/wp-content/uploads/2012/04/Draft20111215p_edited.pdf | Not extracted | NYSE, AMEX, NASDAQ | Being a scheduled announcer | Around announcements | Announcers earn high returns, persistent across stocks | Not checked | Not PEAD; a confounder | Partly read |
| 26 | Unsophisticated Arbitrageurs and Market Efficiency: Overreacting to a History of Underreaction? | Milian | Draft March 2013; J. Accounting Research 53(1) 175-220, Jan 2015, https://doi.org/10.1111/1475-679X.12070 | https://benny.aeaweb.org/conference/2014/retrieve.php?pdfid=731 | 1996 to Oct 2010 | 23,684 announcements with active options, 78,896 without | Previous announcement return and previous analyst surprise, deciles | Two days at the next announcement | With options: top minus bottom -1.29% (return), -0.73% (surprise). Without: +0.65%, -0.03%. Published abstract: -1.59% and -1.43% with options | Gross | Draft and print differ in size; looks only at the announcement window, not the full quarter | FULL draft (relevant sections); published version ABSTRACT |

Data-cleaning recipe with no performance figure used: Gow and Ding textbook page on PEAD, https://iangow.github.io/far_book/pead.html (Bernard-Thomas method). It confirms two scalings (absolute actual EPS, and standard deviation of forecast errors) and prior-quarter cut-offs.

---

## 10. What this means for a preregistration (suggestions, not results)

1. **Choose ONE primary signal, scaling and holding rule in advance.** The literature offers at least 3 signals x 2 scalings x 2 holding designs x 2 weightings, or 24 versions. Picking the best afterwards would make a pass meaningless.
2. **Judge the long leg alone, net, against two controls:** (a) a size-matched portfolio and (b) firms that announced at the same time with a middling signal. Report the median and the share of positive trades beside the mean.
3. **Use prior-quarter cut-offs.** Enter no earlier than the first close after the news is certainly public (day +1 close; day +2 for EAR).
4. **If EAR is chosen, state whether the position is held THROUGH the next announcement, and why.** Brandt et al. say most of the effect is there. Milian says it reverses there for optionable stocks. That window also carries the announcement premium.
5. **If SRW SUE is chosen,** EPS must be as first reported, and the published range for the long leg in analyst-followed stocks is +0.2% to +2.2% a quarter, gross, in samples that end in 2002.
6. **Fix the universe by price and dollar volume first.** Expect a visible drift mainly where costs are high, and report by size group.
7. **Split by period.** A pooled 1990s-2020 average can pass on old data alone.
8. **Mechanism check that cannot be faked by market direction:** the sign pattern +, +, about 0, - at the next four announcements for SRW SUE.

---

## 11. Not checked, and problems met

- **Not read in full:** Bernard and Thomas 1989 and 1990; Foster, Olsen and Shevlin 1984; Chan, Jegadeesh and Lakonishok 1996; the PUBLISHED Livnat-Mendenhall; Doyle et al. 2006; Ng et al. 2008; Chordia et al. 2009; Mendenhall 2004; DellaVigna and Pollet 2009; Foster 1977; Rendleman, Jones and Latane 1982; Jegadeesh and Livnat 2006; Sadka 2006; Bhushan 1994. Open copies were blocked (403 or a bot check at NBER, CORE, Deep Blue, Wiley, SSRN, Semantic Scholar and SMU), down (503 at the NYU archive) or missing (404). No block was bypassed. For the record: my first download round sent a browser-like User-Agent string, and later rounds used curl's default. Where a site refused, I looked for a copy hosted openly by an author or university instead.
- **Not found:** the long-leg returns of Chan, Jegadeesh and Lakonishok; Ng et al.'s net profit; a long-leg-only, net-of-cost result for the announcement-return signal in any paper I read. That last gap matters most for this project.
- **OpenAlex:** my first lookup returned the wrong paper for four entries (Mendenhall 2004, Doyle et al. 2006, Bhushan 1994, Foster 1977), and Ke and Ramalingegowda 2005 returned 404. Those entries in `openalex.json` must be ignored. The correct Doyle and Mendenhall records were found by later lookups.
- **PDF tables:** text extraction shifted rows in several tables. The rows quoted for `ear08` Table 2, `lm2006_resubmit` Table 5 and `caltech_peads` Table 3 were re-read with a second extraction mode, and long minus short was compared with the printed hedge. In `lm2006_resubmit` Table 5 the legs do not add exactly to the hedge in the paper itself (0.24 + 2.86 = 3.10 against 3.11; 1.53 + 3.02 = 4.55 against 4.31).
- **Holdout discipline:** no price or return dated 2021 or later was seen, and no PEAD performance figure measured on 2021+ data. Two sources might contain such data, so I stopped at the method or title page: a UCLA thesis of 2022 (`P/escholar2r7980f3`, header only) and https://www.fredasongdrechsler.com/data-crunching/pead (method only; its sample runs into 2026). **Other agents should not open their results.**
- This report covers origins and definition. It does not judge data vendors, IBKR fees or modern spreads.
