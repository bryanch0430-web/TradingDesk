# C2_modern: does PEAD still exist after 2000 and after 2010, in larger and liquid US stocks?

Agent C2_modern, 2026-12-28. Literature reading only. No stock data was used and no trading rule was computed.

## 1. Answer

**For large and liquid US stocks, the classic drift was already weak by the early 2000s, and most evidence says it was gone by about 2006.**
What is left in 2010-2019 sits mainly in microcaps, in the short leg, or in signals built from call text. I found no study that shows a long-only, liquid-stock, after-cost PEAD profit after 2006.

Three things keep this from being a clean "no edge":

1. The announcement-return signal (the price jump itself) is contested. It beats SUE in long value-weighted samples (1972-2016), but those mix strong old years with weak new ones. The tests that look at time show it fading too (section 8).
2. Studies disagree on the long leg. The answer changes with the signal, the weighting and the benchmark.
3. No paper I read models a USD 1,280 order with a minimum commission. The literature cannot answer that part.

**What it means for our test:** the prior should be "zero to very small". The gross long-leg numbers for 2010-2019 are 0.16% (analyst SUE) and 0.65% (announcement-day return) per 63-day trade, in a sample that includes small stocks. On USD 1,280 that is USD 2.05 and USD 8.32 before any cost (my arithmetic, `conversions.py`).

## 2. How to read the labels

Sections 1 and 11 are my synthesis of the labelled rows below. They are not separate findings.

- **CONFIRMED (table):** I read the paper's text or table myself. Most key tables were also checked as page images.
- **CONFIRMED (abstract):** I read the abstract text on a public page. I did not see the paper.
- **UNCONFIRMED:** it came through a search summary or another paper's description.
- CONFIRMED means "the paper says this". It does not mean I reproduced it.

"Microcap" means below the NYSE 20th size percentile unless stated. SUE = standardised unexpected earnings.

## 3. When did it shrink?

| Evidence | Finding | Status |
|---|---|---|
| Martineau Table 3B, analyst surprise, all-but-microcap, days 2-60, coefficient per decile rank | 1984-90: 0.003***; 1991-95: 0.003***; 1996-2000: 0.001; 2001-05: 0.002**; 2006-10: -0.001; 2011-15: 0.000; 2016-19: -0.002** | CONFIRMED (table) |
| Same, microcap | 0.003 to 0.004, all ***, through 2011-15; 2016-19: 0.002, not significant | CONFIRMED (table) |
| Martineau Table 4B, random-walk surprise, all-but-microcap | 1973-90: 0.003***; 1991-95: 0.001*; about zero or negative in every later period (2016-19: -0.003*) | CONFIRMED (table) |
| Same, microcap | Still 0.003*** in 2016-19. His figure puts this drift inside the first five days, and it is absent for microcaps that analysts cover | CONFIRMED (table and text) |
| Kettell, McInnis and Zhao Table 8B, seasonal SUE, non-microcap, long-short, % per quarter | Start 4.719 (t 5.12), trend -0.031 per quarter (t -3.57) | CONFIRMED (table) |
| Novy-Marx Table A3, large caps (above NYSE median), regression slope on announcement return | 1975-93: 5.12 [7.77]; 1994-2012: 1.25 [2.14] | CONFIRMED (table) |
| Same, slope on SUE | 1975-93: 0.09 [4.72]; 1994-2012: 0.04 [1.68] | CONFIRMED (table) |
| Chordia, Subrahmanyam and Tong | Average return of a strategy built on prominent anomalies about halved after decimalisation (2001) | CONFIRMED (abstract) |
| Green, Hand and Zhang | Non-microcap return predictability from 94 characteristics fell sharply in 2003; hedge returns since then not different from zero | CONFIRMED (abstract) |
| Meursault et al. Figure 2, analyst SUE long-short, about one year | 2010-2014 cohorts: 5.36%, 5.87%, 7.23%, 8.06%, 12.41%. 2015-2018: 2.85%, 0.29%, 0.76%, 1.22% | CONFIRMED (figure) |

Notes:

- The Martineau numbers are regression slopes with firm and quarter fixed effects. They are not portfolio returns. They are rounded to three decimals. Times nine ranks, 0.002 is about 1.8% between decile 10 and decile 1 over 59 days (my arithmetic).
- **The 2016-19 sign is wrong for a buyer.** Large-stock drift after good surprises was slightly negative against bad surprises.
- Martineau's text says random-walk surprise fails for larger stocks "after 1990"; his table note says "since 1996". The 1991-95 slope is significant only at 10%.
- The Kettell fitted line for non-microcaps is about 1.5% per quarter in 2000 and reaches zero around 2012 (my arithmetic). That is a straight line fitted to noisy data, not an observed date.
- The Meursault 2019 curve stops near day 100, so I leave out its label.

## 4. Why did it shrink?

These explanations compete. None is settled.

1. **Cheaper, faster trading and more arbitrage.** Chordia et al. link the decline to hedge fund assets, short interest and turnover. CONFIRMED (abstract).
2. **The reaction moved into the announcement itself.** Martineau Table 3A: the day 0-1 slope for all-but-microcap stocks rose from 0.002 (1984-90) to 0.012 (2016-19), and R2 from 1.7% to 11.7%. CONFIRMED (table). Gregoire and Martineau (2022) report that quotes, not trades, carry most of the move, largely after hours. UNCONFIRMED (search summary).
3. **Earnings surprises became less persistent.** Kettell et al.: once lower SUE persistence is included, the overall downtrend loses significance. For non-microcaps a trend remains at the 10% level. CONFIRMED (table).
4. **Publication.** McLean and Pontiff: 97 predictors fall 26% out of sample and 58% after publication (sample to 2013). CONFIRMED (text). This is an average, not a PEAD number.
5. **Crowding.** Milian: in firms with active options, the top decile of prior announcement return now does 1.59% *worse* than the bottom decile at the next announcement. CONFIRMED (abstract).

## 5. Which size groups?

| Study | Larger or liquid | Small or illiquid | Status |
|---|---|---|---|
| Chordia, Goyal et al. 2009, long-short, value-weighted, per month | 0.04% (most liquid) | 2.43% (most illiquid) | CONFIRMED (abstract) |
| Novy-Marx Table A4, 1975-2012, long-short, value-weighted, per month | SUE 0.27 [2.77]; CAR3 0.26 [2.95] | SUE 0.91 [9.69]; CAR3 0.80 [12.7] | CONFIRMED (table) |
| Daniel, Hirshleifer and Sun, 1972-2014, per month | 0.38% | 0.94% | CONFIRMED (text) |
| Subrahmanyam 2026, Feb 2001-Dec 2024 as one block | without microcaps: 0.19, t 1.43 | with microcaps: 0.28, t 2.18 | CONFIRMED (table on the page); units not stated |
| Martineau Figure 7 | since 2011 no drift in the top four size quintiles | bottom quintile only, days 2-5 | CONFIRMED (text and figure) |

All agree on the ranking: the smaller and less liquid the stock, the larger the drift. The large-cap averages above are pulled up by years before 2000.

## 6. Long leg versus short leg

This is the point where studies disagree most, and it matters most for a long-only account.

| Study | Long leg | Short leg | Status |
|---|---|---|---|
| Meursault Table 3, analyst SUE, 2010-19, 63 days, vs matched portfolios | **+0.16%** | -1.36% | CONFIRMED (table) |
| Meursault Table 4, announcement-day return, 2010-19, 63 days | **+0.65%** (0.64% of it by day 32) | -0.99% | CONFIRMED (table) |
| Meursault Table 3, call text, 2010-19, 63 days | +1.31% | -1.52% | CONFIRMED (table) |
| Meursault Table 8, analyst SUE, factor alpha, % per day | +0.013 (s.e. 0.007), not significant at 5% | -0.014 (s.e. 0.006) | CONFIRMED (table) |
| Novy-Marx Table A4, large caps, 1975-2012, alpha per month | +0.13 [2.80] SUE; +0.13 [2.54] CAR3 | -0.11 [-1.98]; -0.08 [-1.49] | CONFIRMED (table) |
| Kettell Table 1, seasonal SUE, 1974-2020, equal-weighted, all sizes, per quarter | +3.6% | -0.7% | CONFIRMED (table) |
| Doyle, Lundholm and Soliman, analyst surprise, 1988-2000 | returns concentrated in the long side; extreme-surprise firms tend to be neglected stocks | | CONFIRMED (abstract) |

- The two studies where the long leg dominates (Kettell; Doyle et al.) include small stocks. Kettell is equal-weighted and Doyle et al. end in 2000.
- In Novy-Marx's large caps, value-weighted, the two legs are about equal in size and both are small.
- In the only sample here that is both recent (2010-19) and split by leg, the classic long leg is close to nothing.
- Within that paper, 0.16% per 63 days and 0.013% per day (about 0.8% per 63 days) do not match. The benchmarks differ. The long-leg result is therefore sensitive to the benchmark.

## 7. Before and after costs

| Study | Gross | Cost | Net | Status |
|---|---|---|---|---|
| Novy-Marx and Velikov Table 3, SUE, value-weighted deciles, 1973-2012, % per month | 0.72 [4.52] | 0.46 | 0.26 [1.60] | CONFIRMED (table) |
| Same, CAR3 (three-day announcement return) | 0.91 [6.54] | 0.57 | 0.34 [2.41] | CONFIRMED (table) |
| Table 6, with a buy/hold band, SUE | 0.66 | 0.32 | 0.35 [2.26] | CONFIRMED (table) |
| Table 6, with a buy/hold band, CAR3 | 0.82 | 0.47 | 0.35 [2.58] | CONFIRMED (table) |
| Novy-Marx Table A2, net annual Sharpe, long-short | | | SUE 0.87 (1975-93), 0.34 (1994-2012); CAR3 0.75, then 0.19 | CONFIRMED (table) |
| Chordia, Goyal et al. 2009 | | costs take 70-100% of paper profit | | CONFIRMED (abstract) |
| Ng, Rusticus and Verdi 2008 | | profits "significantly reduced"; the drift is highest where costs are highest | | CONFIRMED (abstract) |
| Chen and Velikov, average of 120 anomalies, after publication and after 2005 | | | 8 bps/month (2020 draft); published version, 204 anomalies: 4 bps | CONFIRMED (text; abstract). Not PEAD-specific |
| Ke and Ramalingegowda 2005, short-term institutions | | | 5.1%, or 22% a year, after costs | UNCONFIRMED (search summary of the abstract) |

- These costs are bid-ask spreads for institutions trading both legs. They leave out price impact, short fees and minimum commissions.
- The two net-of-cost samples with full tables end in 2012. (The Novy-Marx and Velikov draft gives December 2012 in its table notes and December 2013 in some of its text.) I found no PEAD-specific net figure for a sample that starts after 2006.

## 8. Does the signal matter?

- **Random-walk SUE is weakest in larger stocks.** Hou, Xue and Zhang, 1967-2016, NYSE breakpoints, value-weighted, % per month: 0.46 (t 3.48) at 1 month, 0.16 (t 1.44) at 6 months, 0.08 (t 0.73) at 12 months. Equal-weighted over all stocks, the 1-month figure is 1.34 (t 10.33), so microcaps drive the famous number. CONFIRMED (table).
- **Announcement return is stronger over the long run.** Same table, from 1972: 0.70 (t 5.45), 0.33 (t 3.41), 0.23 (t 2.99). CONFIRMED (table). I found no split at 2000 in the paper.
- **But it has faded too, and in larger stocks it may be gone.**
  - Martineau section 5, Figure 10: he regresses the day 0-60 return on the day 0-1 return. A slope of one means no drift. For all-but-microcap stocks it fell from 1.6 in 1990 to almost one in recent years. For microcaps there is no trend, so some drift remains there. CONFIRMED (text).
  - Novy-Marx Table A2: the net Sharpe ratio fell more for CAR3 (0.75 to 0.19) than for SUE (0.87 to 0.34). Table A3: the large-cap slope fell by about three quarters but was still significant in 1994-2012 (1.25 [2.14]). CONFIRMED (table).
  - Milian: in firms with active options, stocks with the best prior announcement return do worse at the next announcement. CONFIRMED (abstract).
- **Analyst SUE** gives a larger drift than random-walk SUE in older data (Livnat and Mendenhall 2006). CONFIRMED (abstract). For larger stocks it has not worked since 2006 (Martineau).
- **Text of the call** gave the largest 2010-19 drift (2.87% long-short over 63 days, against 1.54% for analyst SUE). CONFIRMED (table). It needs transcripts and a trained model. The sample is equal-weighted, has no cost estimate, and I found no large-stock split in the parts I read.
- **Timing.** Most of what remains comes early. Hou et al. show the return falling fast after month 1. In Meursault, nearly all of the announcement-return long leg comes by day 32. In Kettell, the day 2-6 drift *grew* over time (t 3.92) while the later drift faded (t -4.68), for all sizes together. Martineau sees days 2-5 drift only in microcaps since 2011.

## 9. Dissenting findings

1. **Daniel, Hirshleifer and Sun.** A PEAD factor earns 0.65% a month, t 7.91, 1972-2014. CONFIRMED (table, 2017 draft). It averages small and big halves equally, and most of the sample is before 2000.
2. **Meursault et al.** Call-text drift stayed sizeable to 2019. CONFIRMED (table).
3. **Kettell et al.** The equal-weighted all-stock drift stayed positive for decades, and the first days got stronger. CONFIRMED (text). They also say it was indistinguishable from zero after 2017.
4. **Ali, Chen, Yao and Yu 2020.** Some mutual funds still profit from PEAD, but only those that avoid competition by buying illiquid stocks. CONFIRMED (abstract). This supports the size story.
5. **Jensen, Kelly and Pedersen 2023.** Factors in general replicate in the largest US stocks (77.3% of factors in the mega group). CONFIRMED (text). Not PEAD-specific. I did not check how it treats costs.
6. **Dickerson, Julliard and Mueller; Hirshleifer, Peng and Wang 2025.** Both are said to find strong PEAD. Subrahmanyam replies that they did not remove microcaps. UNCONFIRMED (UCLA Anderson brief; I did not read either paper).
7. **Bathke, Mason and Morton 2019.** Drift *reverses* for firms whose earnings changes are uncorrelated. CONFIRMED (abstract).
8. **Fink (review).** Does not call it dead. Says the effect was about 4% a quarter and is weakening, and that papers split on after-cost profit. CONFIRMED (text).

## 10. Evidence table

L/S = long-short. "Full" = full text available to me; I read the PEAD parts, not every page.

| Paper | Date, link | Sample | Universe | Signal | Holding | Main effect | Costs | Limits | Read |
|---|---|---|---|---|---|---|---|---|---|
| Martineau, Rest in Peace PEAD | CFR 11(3-4), 2022. [draft](https://cfr.ivo-welch.info/published/papers/martineau2021rest.pdf) | 1973/1984-2019 | US, price > $1, cap > $5m | analyst and random-walk | days 2-60 | gone since 2006 above microcap | none | slopes, not a portfolio; announcement return tested by regression only (Figure 10) | Full, CFR draft |
| Chordia, Goyal, Sadka, Sadka, Shivakumar, Liquidity and PEAD | FAJ 65(4), 2009. [abstract](https://rpc.cfainstitute.org/research/financial-analysts-journal/2009/liquidity-and-the-post-earnings-announcement-drift) | not on the page | US, by liquidity | earnings surprise | monthly | 0.04% vs 2.43% a month | 70-100% of profit | no years seen | Abstract |
| Chordia, Subrahmanyam, Tong, Have Anomalies Attenuated | JAE 58(1), 2014. [abstract](https://econpapers.repec.org/RePEc:eee:jaecon:v:58:y:2014:i:1:p:41-58) | 1976-2011 per Kettell | US | 12 anomalies incl. PEAD per Kettell | monthly | about halved | not seen | I have no SUE-specific number | Abstract |
| McLean, Pontiff, Does Academic Research Destroy Predictability | JF 71(1), 2016. [copy](https://www.gwern.net/doc/economics/2016-mclean.pdf) | to 2013 | US | 97 predictors | monthly | -26% / -58% | gross | not PEAD-specific | Full |
| Hou, Xue, Zhang, Replicating Anomalies | RFS 33(5), 2020. [author copy](https://theinvestmentcapm.com/uploads/1/2/2/6/122679606/houxuezhang2020rfs.pdf) | 1967-2016; announcement return from 1972 | US, NYSE breaks | SUE, Abr, revisions | 1, 6, 12 months | see section 8 | gross | no split at 2000; L/S | Full |
| Novy-Marx, Velikov, Taxonomy of Anomalies | RFS 29(1), 2016. [draft](https://mysimon.rochester.edu/novy-marx/research/ToAatTC.pdf) | PEAD 7/1973-12/2012 | US, NYSE breaks | SUE, CAR3 | monthly | see section 7 | effective spread | L/S; no post-2000 split | Full, draft |
| Novy-Marx, Fundamentally Momentum is Fundamental Momentum | NBER WP 20984, 2015. [pdf](https://mysimon.rochester.edu/novy-marx/research/FMFM.pdf) | 1975-2012 | US, large and small | SUE, CAR3 | monthly | large-cap long alpha 0.13% a month | gross and net versions | long-leg split not given for the late years | Full |
| Meursault, Liang, Routledge, Scanlon, PEAD.txt | JFQA 58(6), 2023. [Fed WP](https://www.philadelphiafed.org/-/media/FRBP/Assets/working-papers/2021/wp21-07.pdf) | 2010-2019 | 4,701 firms with calls | text, analyst SUE, day-0 return | 63-252 days | see section 6 | none | equal-weighted; model-based | Full, WP dated June 2022 (Fed cover August 2022) |
| Kettell, McInnis, Zhao, Why Has PEAD Declined | WP, April 2022. [pdf](https://business.columbia.edu/sites/default/files-efs/imce-uploads/CEASA/Events%20Page/PEAD_Declined_over_time.pdf) | 1974-2020 | US, price > $1, cap > $5m | seasonal SUE | day 2 to next report | downtrend, t -3.06 | none | equal-weighted; last windows run into 2021 | Full |
| Daniel, Hirshleifer, Sun, Behavioral Factors | RFS 33(4), 2020. [2017 draft](https://aeaweb.org/conference/2018/preliminary/paper/68Zh7B9E) | 1972-2014 | US, no financials | 4-day return | monthly | 0.65%, t 7.91 | gross | half weight on small stocks | Full, draft |
| Fink, Review of PEAD | JBEF, 2021. [2020 WP](https://static.uni-graz.at/fileadmin/sowi/Working_Paper/2020-04_Fink.pdf) | review | global | all | - | weakening | mixed | no new data | Full, WP |
| Subrahmanyam, Keeping It Simple | J. Investment and Management 15(1), 2026. [page](https://www.sciencepublishinggroup.com/article/10.11648/j.jim.20261501.11) | 2/2001-12/2024, one block | US | 4-day return | monthly | t 1.43 without microcaps | none | four pages; journal quality unknown; includes 2021+ | Page text and Table 1 |
| Ke, Ramalingegowda, Do Institutions Exploit PEAD | JAE 39(1), 2005. [record](https://econpapers.repec.org/RePEc:eee:jaecon:v:39:y:2005:i:1:p:25-53) | not seen | institutions | not seen | not seen | 5.1% / 22% a year | said to be net | abstract not on the pages I could open | Search summary only |
| Ng, Rusticus, Verdi, Transaction Costs and PEAD | JAR 46(3), 2008. [abstract](https://econpapers.repec.org/RePEc:bla:joares:v:46:y:2008:i:3:p:661-696) | 1988-2005 per Kellogg article | US | not seen | not seen | highest where costs are highest | yes | no numbers in abstract | Abstract |
| Livnat, Mendenhall, Analyst vs Time-Series | JAR 44(1), 2006. [abstract](https://econpapers.repec.org/RePEc:bla:joares:v:44:y:2006:i:1:p:177-205) | not seen | US | both SUEs | not seen | analyst larger | not seen | old data | Abstract |
| Doyle, Lundholm, Soliman, Extreme Returns | JAR 44(5), 2006. [abstract](https://econpapers.repec.org/RePEc:bla:joares:v:44:y:2006:i:5:p:849-887) | 1988-2000 | US | analyst | not in the abstract | long side dominates | highest where costs are highest | ends 2000 | Abstract |
| Milian, Unsophisticated Arbitrageurs | JAR 53(1), 2015. [abstract](https://econpapers.repec.org/RePEc:bla:joares:v:53:y:2015:i:1:p:175-220) | not seen | firms with active options | prior announcement return | next announcement | -1.59% | not seen | one event window | Abstract |
| Green, Hand, Zhang, Characteristics | RFS 30(12), 2017. [abstract](https://econpapers.repec.org/RePEc:oup:rfinst:v:30:y:2017:i:12:p:4389-4436.) | 1980-2014 | non-microcap | 94 characteristics | monthly | about zero since 2003 | gross | the two survivors are not named | Abstract |
| Jensen, Kelly, Pedersen, Replication Crisis | JF 78(5), 2023. [DOI](https://doi.org/10.1111/jofi.13249) | not checked | US and global | many factors | monthly | 77.3% replicate in mega caps | not checked | not PEAD-specific | Full text held; one section read |
| Ali, Chen, Yao, Yu, Can Mutual Funds Profit from PEAD | JBF 114, 2020. [abstract](https://ideas.repec.org/a/eee/jbfina/v114y2020ics037842662030042x.html) | not seen | mutual funds | PEAD trading | not seen | only funds avoiding competition win, via illiquid stocks | not seen | no numbers | Abstract |
| Bathke, Mason, Morton, Overreaction and Reversals | CAR 36(4), 2019. [abstract](https://ideas.repec.org/a/wly/coacre/v36y2019i4p2069-2092.html) | not seen | firms with uncorrelated earnings changes | seasonal change | next quarter | reversal | not seen | special subset | Abstract |
| Gregoire, Martineau, How Is Earnings News Transmitted | JAR 60(1), 2022 | not seen | not seen | earnings news | after-hours | quotes carry the move | not seen | UNCONFIRMED | Search summary only |
| Dickerson, Julliard, Mueller, Co-pricing Factor Zoo | JFE, in press. [brief](https://anderson-review.ucla.edu/is-post-earnings-announcement-drift-a-thing-again) | not seen | not seen | PEAD factor | not seen | said to find strong PEAD | not seen | UNCONFIRMED | Third-party brief |
| Hirshleifer, Peng, Wang, News Diffusion | RFS 38(3), 2025. [same brief](https://anderson-review.ucla.edu/is-post-earnings-announcement-drift-a-thing-again) | not seen | not seen | not seen | not seen | said to find strong PEAD | not seen | UNCONFIRMED | Third-party brief |
| Chen, Velikov, Zeroing In | JFQA 58(3), 2023. [2020 draft](https://www.federalreserve.gov/econres/feds/files/2020039pap.pdf) | not one common end date found; its post-2005 checks use 2006-2016 | US | 120 / 204 anomalies | varies | 8 / 4 bps net | effective spread | not PEAD-specific | Full draft; abstract of final |

## 11. Advice for the test design (opinion, not evidence)

1. Test the announcement return first. It has the best long-run support in value-weighted tests. Expect little: the evidence since the mid-1990s is weak, and outside microcaps it points to about zero in recent years.
2. Judge the long leg alone, against a size-matched benchmark. A long-short result does not transfer.
3. Report 2006-2020 separately. A 1990-2020 average can look good and still be dead.
4. Report results with microcaps removed. If the effect needs them, it does not suit this account.
5. A short hold (about 5 to 30 trading days) fits the evidence better than 60 days. That support comes mostly from equal-weighted samples of all sizes, not from large stocks.
6. The expected effect is small, so a test on a few hundred events will probably not be able to tell it from zero. Check the power before running it.

## 12. Holdout and access log

- **Post-2020 result seen by accident.** Search summaries contained two PEAD conclusions measured on 2021+ data. One held a number. The other had words only and appeared in two searches. I did not open the sources or use them. The exact text is in `INCIDENT_POST2020.md`, kept apart so that the lead can choose not to read it. After seeing the number I stopped searching for new papers.
- No single-stock price or return was seen.
- Subrahmanyam's figures cover 2001-2024 as one block and cannot be split. They are the only quoted figures with substantial 2021+ data. The last Kettell windows run a few weeks or months into 2021.
- One search summary quoted an arXiv paper on call text in larger stocks with no sample dates. Not used.
- A paper by Wang, Yan and Zheng (sample to 2021) was downloaded. I saw its first page only and deleted it.
- Blocked, failing or missing, and not bypassed: nber.org, SSRN, core.ac.uk, the SMU library, the UEA library, the publisher's appendix for Martineau, archive.nyu.edu and link.springer.com (503), one london.edu page (404).
- No request was made to sec.gov. PDFs and a PDF renderer (pymupdf) sit in `data/research/agents/C2_modern/`. The shared `.venv` was not changed. Four small throwaway scripts were written to the session scratchpad, outside my two folders.

## 13. Not checked

- Full text of: Chordia 2009, Chordia 2014, Ke and Ramalingegowda, Ng, Livnat, Doyle, Milian, Green, Ali, Bathke, Dickerson, Hirshleifer 2025, Gregoire and Martineau.
- Richardson, Tuna and Wysocki 2010 and Battalio and Mendenhall 2011 (which Fink cites as finding profit after costs): not obtained.
- Brandt et al. on announcement returns: seen only through a third-party site, so not quoted.
- Final published versions, where I read a draft. Numbers may differ.
- Martineau's online appendix, which holds the day 2-15 results.
- I did not replicate any result.
- Commissions, spreads and tax for this account: outside this task.
