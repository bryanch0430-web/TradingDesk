# V_literature: check of the literature agents (C1_origins, C2_modern, C3_implement)

Date: 2026-12-28. Role: skeptic. I tried to refute 44 findings. No performance was computed. No stock price was downloaded or opened.

## 1. Result

- 34 findings UPHELD, 6 PARTLY, 4 COULD_NOT_CHECK, 0 REFUTED outright.
- The quoted numbers are real. Every table figure I looked up in a paper matched. The errors are in what the agents concluded from the numbers.
- The main conclusion survives: the literature gives no evidence of a long-only, liquid-stock, after-cost PEAD profit in the US after 2005. I found no such study either. That is a gap in the evidence, not proof of zero.
- The prior for the announcement-return signal is slightly better than C3 states, and the power of the test is worse than C3 states. Section 4 gives both.

How to read the verdicts:
- UPHELD: I saw the number or statement in the source, or reproduced it. A weak "impact" sentence is noted but does not change the verdict unless it is what a designer would act on.
- PARTLY: the numbers hold, but part of the claim or its stated impact does not, or I checked only part of it.
- COULD_NOT_CHECK: I did not see the source.
- CONFIRMED / UNCONFIRMED in this report: I saw the primary source or ran the code / I did not.

## 2. How I checked

- I downloaded 22 papers again from public pages. 17 files are byte-identical to the agents' copies (`hash_mine.txt`, `hash_theirs.txt` in my data folder). Two different hashes for the same paper mean another version or host.
- I read tables from page images or word coordinates (`pdftool.py rows` / `render`), not from the agents' text files.
- Two figures have no printed table, so I read the vector lines with my own code: `fig5_read.py` (Martineau Figure 5) and `fig10_read.py` (Martineau Figure 10).
- Abstracts came from OpenAlex, Crossref, EconPapers and the CFA page.
- Exceptions: Ball and Brown 1968 was read from an image of C1's own PDF copy. ScienceDirect and SSRN answered 403 and I did not work around it.

## 3. Verdicts

### C1_origins

| Id | Verdict | Reason |
|---|---|---|
| C1-01 | UPHELD | Hou-Xue-Zhang appendix: change from four quarters ago, 8-quarter standard deviation, minimum 6; announcement return days -2 to +1. Brandt: -1 to +1. Martineau: previous-quarter cut-offs. Addition: Livnat-Mendenhall Table 2 note says the I/B/E/S surprise there is scaled by forecast dispersion, so there is a fourth scaling. |
| C1-02 | UPHELD | Livnat-Mendenhall Table 2: +0.21 (not significant), -2.84; no analysts +2.90. Battalio-Mendenhall Table 2: +2.2% (t 8.39, N 17,373). The gap can be partly explained, see 4.1. |
| C1-03 | UPHELD | Table 5 scenario 7 is exact (2,637 trades, 4.61%, t 4.63, median -1.56%, 47.4%, sd 51.17%; 4.18 to 3.61 above $10). The signal needs BOTH an extreme random-walk and an extreme analyst surprise. "A few large winners" is partly right: trimming 0.5% from each tail cuts their double-top cell from 5.4% to 3.8% (footnote 17), so most of the mean survives. A median below the mean is normal for these returns: in Katz only 47.38% of ALL firm-quarters are positive. |
| C1-04 | PARTLY | The quoted numbers are right. "Usually the larger side" is not. See 4.2. |
| C1-05 | UPHELD | Novy-Marx Table A4 exact. The alpha already removes momentum, and the portfolios are the top 30%, not an extreme decile. |
| C1-06 | UPHELD | Novy-Marx Table 2 (0.46 [3.53], 0.43 [4.26]) and Table A1 (0.22 [1.47], 0.11 [0.84]) exact; Martineau Tables 3 and 4 as stated. |
| C1-07 | UPHELD | Brandt Table 2 and Milian Table 4 exact. Refinement in 4.3. |
| C1-08 | UPHELD | 29.5%, 37.2%, 2.66 (13.15 less 10.49), 1.12 (10.49 less 9.37), over 99%. For the long leg alone the figures are 8.80 / 7.30 / 7.01: look-ahead adds 1.50, waiting for the day +1 close costs only 0.29. |
| C1-09 | UPHELD | Livnat-Mendenhall Table 5: 0.24 to 0.11, 0.29 to 0.26, hedge falls 20 to 54 bp. Their regressions give a smaller drop, 6 to 20 bp. |
| C1-10 | UPHELD | Both abstracts say this. Abstract level only. |
| C1-11 | COULD_NOT_CHECK | Originals not obtained. The second-hand quotes match Fink p.5 and Kothari-Lewellen-Warner p.6. |
| C1-12 | UPHELD | Sampled: Hirshleifer-Lim-Teoh Table II 7.18% and 2.66% (the second is significant at 10% only); correlations 29.1% and 13.7%; the +, +, about 0, - pattern in Kothari et al. |
| C1-13 | UPHELD | Table 5 image: naive model 1.056 to 1.059 and .887 to .878 in the two months after; cost remark on pp.173-174. By month 6 the good-news index is back to 1.051. |

### C2_modern

| Id | Verdict | Reason |
|---|---|---|
| C2-01 | UPHELD | Table 3 Panel B image. It is an imprecise zero, see 4.5. |
| C2-02 | UPHELD | Table 4 Panel B image; the text says "after 1990", the Figure 9 note "since 1996"; microcap drift within days 2 to 5 since 2016. |
| C2-03 | UPHELD | Table 8: 4.719 (5.12), -0.031 (-3.57); day 2-6 trend 0.006 (3.92). I did not re-check the "after 2017" sentence, because that window reaches 2021. |
| C2-04 | UPHELD | Tables 3, 4, 8 exact; USD 2.05 and 8.32 reproduced. 0.013% a day is 0.82% over 63 days, so the +0.16% depends strongly on the benchmark. |
| C2-05 | UPHELD | Same table as C1-05. |
| C2-06 | UPHELD | Table 3 p.2038 exact. Equal-weighted announcement return is even higher than SUE (1.52 against 1.34). |
| C2-07 | UPHELD | Text p.33 "from 1.6 to almost one"; Sharpe ratios in Novy-Marx Table A2 exact. "Almost one" is not one, see 4.4. |
| C2-08 | UPHELD | Tables 3 and 6 exact. One relevant table of the same paper was missed, see 4.6. |
| C2-09 | UPHELD | Abstract says this. |
| C2-10 | UPHELD | Both abstracts say this. No PEAD number. |
| C2-11 | PARTLY | Daniel-Hirshleifer-Sun confirmed (0.65%, t 7.91, 1972-2014, 0.38 large, 0.94 small). I did not open the Subrahmanyam page because its sample runs to 2024. |
| C2-12 | UPHELD | 2.87 against 1.54, long +1.31. |
| C2-13 | UPHELD | 0.002 to 0.012; R2 1.7% to 11.7%; Kettell trend -0.019 at the 10% level; McLean-Pontiff 26% and 58%. |
| C2-14 | PARTLY | The abstract says 1.59% and 1.43%. The advice to close a long before the next report does not follow, see 4.3. |
| C2-15 | COULD_NOT_CHECK | Crossref confirms the paper exists (J. Accounting and Economics 39, 25-53, 2005). No open abstract; ScienceDirect 403. Fink p.9 supports only the direction. |
| C2-16 | COULD_NOT_CHECK | The disclosure file exists. I did not open it on purpose, so I cannot confirm what was seen or that nothing was used. |

### C3_implement

| Id | Verdict | Reason |
|---|---|---|
| C3-01 | UPHELD | Same tables as C2-01 and C2-02. |
| C3-02 | PARTLY | Numbers exact (4,701 firms, first close). The impact line rests on point estimates only: the paper prints no standard error for the +0.64%, and the +0.16% for SUE depends on the benchmark (the same leg has a factor alpha of about 0.82% over 63 days). See 4.4. |
| C3-03 | UPHELD | My separate reading: day 1-20 1.34 / 0.38 / 0.40, day 5-20 0.75 / 0.04 / 0.11. The 3.5% difference comes from my scale (label centres), C3's tick scale is better. The 95% half-band at day 20 is about 0.35 to 0.44, so the last two are not clearly above zero. |
| C3-04 | UPHELD | Table VIII: +0.60 (3.74) and -0.58 (-2.69). |
| C3-05 | UPHELD | Table 4 exact. Dollar-volume weighted and winsorised, so a small order in a quiet stock may pay more. |
| C3-06 | UPHELD | Recomputed 0.217 / 0.247 / 0.356 and 0.278 / 0.338 / 0.556. |
| C3-07 | PARTLY | The upper end is not an upper bound, and one argument behind it is wrong, see 4.7. |
| C3-08 | UPHELD | Arithmetic reproduced (0.38 / 0.49 / 0.81 / 1.05). It is a best case, see 4.8. |
| C3-09 | UPHELD | Abstracts say this. Same source as C1-10 and C2-09. |
| C3-10 | PARTLY | Abstracts right, but the first is not new evidence, see 4.9. |
| C3-11 | UPHELD | deHaan footnote 5; Hirshleifer et al. p.19 (3 of 159 and 3 of 59, all early). The check covers 1984-2003 dates. |
| C3-12 | UPHELD | deHaan pp.15-16, sample 2000-2011; Lyle pp.5-6. |
| C3-13 | UPHELD | I closed its open point: the rule text gives four business days and exempts only Items 7.01, 8.01 and certain exhibits, so Item 2.02 falls under four days. "August 23, 2004" is in the text. C3's stored copy `txt/fr2004.html` is a "Request Access" block page, not the rule. |
| C3-14 | UPHELD | Report line 9: t 1.1 and -1.4. The same report says (line 26) that S01 is not a true earnings-drift test. "Failed" means it missed the threshold. |
| C3-15 | COULD_NOT_CHECK | Process disclosure. I did not repeat the search. |

## 4. Corrections and additions

### 4.1 Why the random-walk long leg is +0.2% in one paper and +2.2% in the other (C1 left this open)
CONFIRMED inputs, my arithmetic:
- The average firm earns -1.20% in the Livnat-Mendenhall table and +0.1% in Battalio-Mendenhall. About 1.3 of the 2.0 points is a shift of the whole table, not a difference in the signal. Against its own sample average the top group earns +1.4 and +2.1.
- Battalio-Mendenhall footnote 17: trimming 0.5% from each tail alone moves their double-top cell from +5.4% to +3.8% and the double-bottom cell from -2.3% to -3.2%. Livnat-Mendenhall trim; Battalio-Mendenhall do not.
- Design consequence: fix the benchmark and the outlier rule in advance, do not trim a long-only result, and always report the average of all announcing stocks next to the signal group.

### 4.2 Which leg is larger (C1-04)
- Long larger: Katz Table 2 (+3.3 / -1.8; the same rounded pair as Battalio, but a different paper, sample and N, so not a copying error), Hirshleifer et al. (+0.75 / -0.57), Battalio Table 2 (+3.3 / -1.8), Doyle et al. abstract.
- Short larger: Livnat-Mendenhall I/B/E/S (+0.56 / -4.10), PEAD.txt 2010-2019 (+0.16 / -1.36), and Martineau Figure 5, days 1-60, analyst surprise quintiles, my reading:

| Period | Top | Bottom |
|---|---|---|
| 1984-90 | +1.44 | -2.66 |
| 1991-95 | +1.42 | -3.12 |
| 1996-2000 | +1.24 | -2.60 |
| 2001-05 | +1.33 | -1.30 |
| 2006-10 | +2.15 | -0.17 |
| 2010-15 | +0.34 | -1.15 |
| 2016-19 | -0.15 | -0.76 |

In the two most recent samples the short leg is larger. A long-only account keeps the weaker side.

### 4.3 The next announcement (C1-07, C2-14)
- Milian's 2013 draft, Table 4, stocks with options (I did not see the split by leg in the printed 2015 paper): past winners earn +0.14% (not significant), past losers +1.43%. The -1.29% spread comes from losers bouncing. In 2003Q3-2010 winners earn -0.08%, also not significant.
- So holding a winner through the next report is about zero against the market, with extra risk. It is not a measured loss. Against the average of the ten groups (about +0.43%, my arithmetic) winners lag by about 0.3 point, so the answer depends on the control group.
- Milian Panel B, stocks WITHOUT options: the spread is +0.65% (significant), the same sign as Brandt. The two papers conflict mainly in optionable stocks. The long leg still differs (+1.65% against -0.16%), with different windows, benchmarks and groups.
- Brandt et al. is a working paper. The abstract in the Crossref record of SSRN 909563 gives 7.55% a year for the announcement return and 12.5% for both signals, against 6.3% in the 2007 version. It does not contain the sentence that the return is concentrated at the next announcements. I assume it is the later version, but the record gives no revision date, and I did not see its full text. Whether the result was withdrawn is UNCONFIRMED.

### 4.4 How good is the announcement-return signal?
- PEAD.txt gives a long leg of +0.64% by day 32 for the announcement return and +0.16% over 63 days for SUE, but no standard error for the first, and the second changes with the benchmark. That paper alone does not prove that the announcement return is better.
- Its regressions show no extra power for the announcement-day return (-0.01, +0.01, -0.02 for days 1-63, 1-32, 33-63). This is weak evidence, because the call-text signal in the same regression was itself fitted to predict the one-day return.
- Other papers do support the ranking: Hou-Xue-Zhang (0.70 against 0.46 a month, longer-lived) and Novy-Marx and Velikov (4.6). Both are long-short and mostly old data.
- C1 says in its caveats that Martineau "did not test the announcement-return signal". That is wrong. His section 5 and Figure 10 regress the day 0-60 return on the day 0-1 return (C2 is right). My reading of Figure 10 for non-microcaps:

| Years | Mean slope |
|---|---|
| 1990-2004 | 1.30 |
| 2005-2014 | 1.12 |
| 2015-2019 | 1.08 |

- The shaded band (its level is not stated in that caption) stays above 1.00 in 2011-2014, 2017 and 2018, and touches 1.00 in 2015, 2016 and 2019. Drift is small, not shown to be zero.
- My reasoning, UNCONFIRMED: compounding alone gives a slope of about 1.02 to 1.04, because the later return multiplies the first. That leaves about 0.05 in 2015-2019, or roughly +0.5% over 59 days after a +10% reaction, gross. It is a linear slope over winners and losers, not a top-10% long leg.
- This fits the PEAD.txt long leg (+0.64% by day 32) and is about the size of one round trip at C3's costs.

### 4.5 "No drift" is an imprecise zero
Martineau's 2006-10 slope is -0.001 with a standard error of 0.002. The 95% range for top minus bottom decile is about -4.4% to +2.6% (my arithmetic from rounded numbers), and about -1.8% to +1.8% in 2011-15. These are relative slopes, not long-leg returns. Correct wording: "not detectable".

### 4.6 A table the agents missed
Novy-Marx and Velikov, Table A2 (page 53 of the draft): only the cheapest third of stocks to trade within each NYSE size decile, value-weighted long-short, % a month.

| Signal | Gross | Cost | Net | Net four-factor alpha |
|---|---|---|---|---|
| SUE | 0.51 [2.53] | 0.41 | 0.10 [0.48] | 0.05 [0.26] |
| Announcement return (CAR3) | 1.20 [5.73] | 0.58 | 0.62 [2.97] | 0.69 [3.22] |

So "drift lives only where trading is expensive" holds for SUE in this table but not for the announcement return. Limits: long-short, 1973-2012, no split by period, no commission. Trading cost was not lower than in the full universe (0.58 against 0.57); the authors say the gain comes from a larger gross spread. It is one of nine rows in that panel, so luck is possible. It is still the best evidence I saw in favour of testing the announcement return.

### 4.7 C3's expected effect (C3-07)
- C3 says its entry at the next open is later than in the papers. For Martineau that is wrong. His day 0 already includes the next trading day (p.18), so C3's rule enters at the end of his day 0 or one session earlier.
- On C3's own scale, day 0-20 is 1.57 / 0.63 / 0.59 and day 1-20 is 1.39 / 0.40 / 0.42. The proxy for the upper end therefore lies between 0.90% and 1.10% (2005-14) and between 0.42% and 0.59% (2015-20). The figure cannot say where, because for after-close reports part of the first step may be the overnight gap before the next open.
- Midpoints become 0.45-0.55% and 0.21-0.30%. Net of 0.25-0.6% that is about +0.30 to -0.15, then +0.05 to -0.39.
- C3's cap for 2015-20 (+0.42%) is also below its own quoted +0.64% for 2010-2019.
- The proxy is the top quintile by analyst surprise, not the top 10% by announcement return. No paper read gives the long leg of the proposed trade.
- The overall reading stays: about zero after costs, with a wide margin.

### 4.8 Power is worse than C3 says (C3-08)
The figures assume independent trades. Script: `power_check.py`. Announcements cluster in a few weeks, so they are not independent. My arithmetic, 20-day hold, 80% power, one-sided 5%; the correlations are assumptions:

| Universe (sd per trade) | Period | Correlation 0 | 0.01 | 0.02 |
|---|---|---|---|---|
| 900 stocks (9.2%) | 2005-14 | 0.38 | 0.52 | 0.64 |
| 900 stocks (9.2%) | 2015-20 | 0.49 | 0.68 | 0.82 |
| S&P 500 only (8.2%) | 2005-14 | 0.46 | 0.56 | 0.64 |
| S&P 500 only (8.2%) | 2015-20 | 0.59 | 0.72 | 0.83 |

Missing prices of delisted stocks reduce the counts further. A plausible gross effect of 0.2% to 0.6% is at or below what the test can detect. A "no edge found" result would not prove there is none, and "cannot be tested with this data" is a realistic outcome.

### 4.9 Fewer independent sources than it looks
- Battalio-Mendenhall 2011 (C3-10) is the published version of the 2006 draft in C1-03: same authors, same "at least 14% per year after trading costs". The draft states 1993-2002 and needs analyst forecasts. It is one old study, not modern dissent.
- C1-10, C2-09 and C3-09 are one abstract (Chordia et al. 2009). C1-06, C2-01, C2-02, C2-07, C3-01 and C3-03 are all Martineau. C1-05 and C2-05 are one table. C2-04 and C3-02 are one paper.
- The evidence on non-microcap drift after 2005 by event time rests mainly on Martineau, with Kettell et al. as a second study. Agreement between the agents is not independent confirmation.
- C3's evidence table gives "1972-2005" as the Chordia 2009 sample without a source. The CFA page shows no years. UNCONFIRMED.

## 5. Holdout and safety

- The full text of a 2022 UCLA thesis that may hold post-2020 PEAD results is on disk twice: `data/research/agents/C1_origins/pdf/escholar2r7980f3/` and `data/research/agents/C3_implement/txt/esch_2r79.txt` (same size, 120,832 bytes). C1 discloses its copy. C3's report does not mention its copy. I opened neither. Nobody who designs or judges the test should search those folders. I suggest the lead moves or deletes both.
- C2-11 quotes a PEAD result over Feb 2001-Dec 2024. That block includes holdout years, which the protocol does not allow even with disclosure. It is now in the lead's findings and in my task text, so I saw it. Do not use it for design.
- I saw no other post-2020 performance figure, no single-stock price or return, and sent no request to sec.gov or Yahoo.
- My scripts read files with the pymupdf copy in `data/research/agents/C2_modern/tools`. My first runs may have added `__pycache__` files there. I changed nothing else outside my two folders.

## 6. Not checked

- Originals of Bernard-Thomas 1989 and 1990, Ke-Ramalingegowda 2005, the later Brandt et al. text, printed Milian 2015, printed Livnat-Mendenhall 2006.
- Full text behind every "abstract only" claim (C1-10, C2-09, C2-10, C3-09, C3-10).
- Kettell et al. "after 2017" sentence; Subrahmanyam 2026; C2's incident file; C3's search headline.
- Whether a free point-in-time S&P 400 list exists, and spreads at the open after earnings (other agents' area).

## 7. Files

In this folder: `pdftool.py`, `find_pages.py`, `rot.py`, `abstracts.py`, `fig5_read.py`, `fig10_read.py`, `power_check.py`.
Run with `C:/Users/Bryan/Documents/S3-event-research/.claude/worktrees/pead/.venv/Scripts/python.exe -B <script>`.
Large files: `C:/Users/Bryan/Documents/S3-event-research/.claude/worktrees/pead/data/research/agents/V_literature/` (`pdf/`, `img/`, `web/`, hash lists).
