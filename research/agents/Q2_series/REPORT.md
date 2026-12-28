# Q2_series: independent check of P2_series (daily panel, 2004-01-02 to 2020-12-31)

Verdict: USABLE WITH FIXES. The raw numbers are carried over exactly, the split table is good in liquid stocks and the
opening price uses nothing after 09:35. What must be fixed before the study: false single prints accepted as opening
price, a rule that deletes true opening prices on large gaps, company numbers that belong to another company, spin-offs
written into `adj` as splits, and a list of splits and links that are missing.

W = `C:/Users/Bryan/Documents/S3-event-research/.claude/worktrees/pead`. Commands run in
`W/research/agents/Q2_series/` with `W/.venv/Scripts/python.exe`. Logs are in
`W/data/research/agents/Q2_series/logs/`, tables one folder up. "Liquid" means last close of 5 dollars or more and a
20-day median dollar volume of one million or more, both from earlier days. Dead means that the series ends before
2020-12-01. Nothing here measures prices after earnings events. No price row from 2021 on was read (asserted in `q2.py`); three filing dates were, see section 8.

I would have called the panel NOT USABLE if: raw numbers were lost or changed, the opening price used later prices, more
than 5% of the splits in liquid stocks were missing, or joined companies were a common fault and not single cases.
None of these holds. The identity faults are the closest call. I wrote these four criteria down after I had the results, not
before.

## 0. Whole panel (`full.py rows|counts|match|open|adj`)
| | builder | mine |
|---|---|---|
| rows in the panel | 32,767,989 | 32,767,989; raw 32,818,250 less 50,261 excluded, nothing missing in any year |
| securities, sessions | 52,492, 4,280 | the same; no double (sid, d) |
| splits | 3,621 | 3,621 (1,946 forward and 1,675 reverse; 2,266 at 5 dollars and up) |
| links | 1,689 | 1,618 in the published table; his number is before the cuts |

- vol, dv, n, hi, lo equal the raw row on every one of 32.77 million rows. 17,491 rows were respelled, all correctly.
- `open_ok` is always the first price or the 5-minute VWAP and never set when the first trade is after 09:34.
- `adj` equals the running product of the split table up to the day, on every row.
- I re-computed the opening rule from data up to 09:35 and earlier days: 46 rows of 32.77 million differ, 44 of them first
  rows of a series. **No information after 09:35 is in `open_ok`.**
- But `adj` on an ex-date, and the start of a new sid on a cut day, are decided with that day's close. `open_ok * adj` on
  those days is not known at 09:35 from the panel alone (a live trader knows the ex-date from the announcement).

## 1. 200 random security-years (`years200.py`), by year, dead and alive
39,400 days. Volume equal on all. My plain prices (first price; 16:00 price or last price) against his:
open more than 1% apart on 38 days, close on 237 days, more than 5% on 38 days for each. The ones I read were
raw misprints that he had repaired. 848 days sit in another sid of the same symbol: thin names (PDL.A, KINS, MTSL) fall
into many series because of the 10-session rule. Four splits in the panel, all true; none missing.

## 2. Splits
### My list and the sample of 150 (`moves.py`, `strata.py`, `labels150.csv`, `judge.py`)
3,709 overnight moves in liquid plain and class lines. 150 judged without seeing the verdict, weighted back:
| | precision | recall |
|---|---|---|
| all | 0.981 (0.953 to 1.000) | 0.944 (0.874 to 0.996) |
| dead | 0.933 (0.833 to 1.000) | 0.925 (0.800 to 1.000) |
| alive | 1.000 | 0.950 (0.878 to 0.994) |

Factor right in 53 of 53 true splits. The recall interval is wide because one miss stands for 35 to 49 rows, so I read
all candidates. (Factors 5/4 and 4/3 are smaller than the limits of this list.)

### Census (`census.py`, `census_labels.csv`)
I read the 353 undetected moves that held all day on ordinary volume. The other 1,643 went through restated share counts
and Yahoo events, which have next to no hits before 2011-10. Of the 884 among them without a restated figure I read the 176 that held
their new level with no filing on the days around, and the 68 next to a filing within 1.2% of a usual factor. I read every
panel split at 5 dollars and up that filings deny or that looks odd.
| | detected | true | precision | missed | recall |
|---|---|---|---|---|---|
| all | 1,681 | 1,639 | 0.975 | 44 | 0.974 |
| dead | 471 | 454 | 0.964 | 20 | 0.958 |
| alive | 1,210 | 1,185 | 0.979 | 24 | 0.980 |

**Both columns are upper bounds.** Before 2010 no filing can deny a split and I read only the odd ones. A split on a day of heavy
volume with a filing next to it and an uneven factor can still hide in the rows I did not read; a second pass over the busy days
found eight more. The unbiased figures are those of the sample above: recall 0.944 (0.874 to 0.996), precision 0.981.

Builder: precision 0.972 and recall 0.957 above 10 dollars, survivors only, on a list he had tuned on.

- **At least 35 splits or share exchanges missed in liquid stocks**, most of them not named in his report: BEBE 2004-05-06, SFCC 2004-05-20,
  TIE 2004-08-27, HANS 2005-08-09, UL 2006-05-25 (9:5), IFO 2006-06-20, UIL 2006-07-05 (5:3), LFC 2006-12-29,
  NGA 2007-06-11, LFL 2007-08-16, SDA 2008-02-06, GHM 2008-10-07, BKE 2008-10-31, CAGC 2010-02-08 (likely), WIT 2010-06-23,
  TSU 2011-08-09, QSII 2011-10-27, BSAC 2012-10-22, DDD 2013-02-25, DUST 2013-08-20, MLU 2013-09-12, SNN 2014-10-15,
  SH 2016-06-24, MRTN 2017-07-10, GOL 2017-11-22, ODFL 2020-03-25, GASX 2020-03-27; from the second pass MGAM 2004-03-01 (likely), HCBK 2005-06-07 (3.206),
  EXP.B 2006-02-27 (3:1; EXP itself has it on the same day), PZE 2009-09-30 (0.359, false +179%), SFUN 2011-02-18 (4:1), MLU 2012-10-11,
  LIVE 2014-02-12 (3:1), ISBC 2014-05-08 (2.55). Nine more are a split and a
  spin-off on one day (TYC 2007, TWC 2009, ITT 2011, NRF 2015, TWO 2017 and others).
- 13 more in thin names or with factors 5/4 and 4/3, found from restated share counts (`restated.py`): NEOG 2018-01-02,
  BF.B 2018-03-01, HBNC 2016-11-15, SGA 2013-01-17, EDUC 2018-08-23, MBCN 2019-11-12 and others.
- **At least 122 "splits" at 5 dollars and up are spin-offs, special dividends or exchanges** (ABT 2013, HPQ 2015, EBAY 2015,
  BAX 2015, COP 2012, MO 2007, FOXA 2019 ...): 6% of all forward factors, 48% of those with 5/4 and 4/3, 23% of those in
  2018. The return across the day is roughly right, but **`adj` is then not a share factor**. Scaling EPS, share
  counts or an old price level with it is wrong by 1.25 to 6 times. Ten more have a factor that mixes both. No column marks them.
- **4 false splits erase a real move**: TYHT 2016-09-29, KELY.B 2016-10-05, WINS 2018-09-05, XBIT 2020-02-13 (doubtful). 11 unclear.
- **False large returns that stay:** in liquid lines 44 from missed splits and 82 from spin-offs and special
  dividends that read as losses (MO 2008-03-31, DUK 2007-01-03, WY 2010-07-20, PENN 2013-11-04, KAR 2019-06-28, NLOK 2020-02-03,
  six ProShares funds 2008-12-23 ...). Near one half there are 298 falls in the liquid lines, 7 of them missed splits and 16
  other actions; the rest I take for news. `UNRESOLVED` marks only 14 of the 35, 5 of the 9 and 40 of the 82 (`remain.py`).
- **Below 5 dollars:** of 629 reverse splits that filings can check, 62% carry the right factor; 218 are more than 10%
  off, 116 more than 25%. In 2011 to 2020, 41 restated reverse or forward splits were not found at all against 194 right and
  35 with another factor. Each miss is a false gain of +100% to over +1,000%.

## 3. Symbol changes (`links.py`, `early.py`, `identity.py`)
- **Renames:** 83 from memory, 71 pinned in the raw files. 63 joined. The 8 not joined are mergers or split-ups on the same day
  (AWA/LCC, SLE/HSH, PCS/TMUS, LCC/AAL, WSH/WLTW, WYN/WYND, GXP/EVRG, UTX/RTX); of these only LCC/AAL is one share for one. All plain renames
  are joined, also LTR/L, SRP/NVE, AOC/AON, STD/SAN and IHP/DIN, which my date window had missed.
- **Survivors:** among 644 Yahoo files mapped, one-for-one successions that the panel breaks: PX/LIN 2018-10-31 (164.43 to 165.00),
  LCC/AAL 2013-12-09, CSC/DXC 2017-04-03 (69.05 to 69.32), AVZ/IVZ 2007-05-24 (24.28 to 23.85), WR/EVRG 2018-06-05 (53.87 to 54.25); also the funds TYH/TECL and
  TYP/TECS 2012-06-29. The stock looks dead on that day.
- **Reuses:** 33 symbols used by two companies: 32 are kept apart, **IGT is not** (old International Game Technology and
  IGT PLC are one sid across 2015-04-07, false return of +13.5%; the real predecessor GTK ends).
- **Same letters, another company the next day**, one sid although it should be two: DOW 2019-04-02 (DWDP runs on as the new
  Dow Inc, and DWDP gets a new sid), AA 2016-11-01 (the old Alcoa is ARNC; false return of -20%), FAF 2010-06-02 (-56%, flagged),
  FOXA and FOX 2019-03-19 (new Fox Corp joined with a "5/4 split"), IGT. On 2013-07-01 the News Corp classes are crossed
  (NWS runs on as FOXA, NWSA as FOX). SBB is a fund and a bank. I found these by eye; there may be more.
- **Wrong company number (`cik`)**: one number per symbol stretch, taken from the later owner of the letters. Clear cases of
  another company, only CGT and CU flagged by `id_conflict`: S 2004-01 to 2005-03 is Sears and has Sprint's number (FON has it at the same time);
  MGM to 2005-04 (Metro-Goldwyn-Mayer) has MGM Resorts'; EYE to 2005-05 (VISX), GPT 2004 (GreenPoint), IN (Infonet),
  ION (Ionics), GL (Great Lakes REIT), SAF, EF, BLU (funds), CGT (CAE Inc has Cascade's), CU, FMO. Earnings of one company would be put on
  the price of another.
- **70 of 6,239 liquid common lines have a number whose first filing is more than 400 days after the series starts**: ORCL
  before 2005-10, DUK before 2005-05, ETN before 2012, ACN before 2009, BK before 2007, BLK, ESRX, RIG, PRGO, PSA, GME.
  Earnings filed under the earlier number are lost if events are joined by `cik`.

## 4. Opening price (`opens.py`, `openbad.py`, `falseopen.py`, `badclose.py`)
### Against Yahoo, 2,392,123 days of 644 surviving stocks and funds
| | days | over 1% | over 5% | over 20% |
|---|---|---|---|---|
| open, S&P files | 2,041,297 | 0.44% | 0.024% | 33 |
| open, funds | 304,861 | 0.19% | 0.013% | 1 |
| close, S&P files | 2,074,720 | 0.17% | 0.009% | 19 |

Worst year 2008: open 1.98% over 1%, 0.157% over 5%. From 2010 on 0.05% to 0.46% over 1%. In 369 of the 527 cases over 5% ours is
nearer to the average of the first half hour than Yahoo's. 6,419 days were left out (JCI is another company in Yahoo).
I have no second source for dead stocks.

### False opening prices that pass
If the first five minutes hold one misprint, the first price and the VWAP agree and the rule accepts it. The dollar-volume test is
done with the false price itself (100 shares at 9,999 count as a million dollars). In liquid lines 104 opening prices are over 20%
from the last close while trading after 09:35 is within 6% of it; **42 are over 50% off, 21 over three times**: BIO 2007-03-08
689.95 (last close 69.80), CRH 2007-05-09 9,999, EXH 2007-09-27 999.99, SAN 2007-11-05, NC 2008-08-29 (999), MWW 2008-11-10,
TW 2010-01-04 9,998.99, WSBC 2014-01-27 95.20, PIH 2014-04-07. 35 of the 42 are before 2009. 15 of the 42 carry no flag at all; the only warnings on the others (CLOSE_SUSPECT, UNRESOLVED) come at the close.
In thin or cheap lines there are 2,952 over 20%. A buy at such a price is a false loss of 90% and more.

### True opening prices that are deleted
`OPEN_BAD` sets the price to null when the gap is over 10% on little volume. Of 420 such days with a Yahoo price, 85% of the deleted
first prices were within 1% of Yahoo's open; in 2020 93% of 242. In liquid lines 2,126 days are affected, 724 in 2020 (382 on 2020-03-16).
Share of missing opens by size of the gap, liquid lines with trades by 10:00, 2009 to 2020: 0.87% under 3%, 1.1% at 3 to 10%, **6.7%
at 10 to 20%**, 6.4% at 20 to 35%; 1.9 to 2.2 points of it are deleted, the rest had no trade by 09:35. Before 2009: 8% to 13%.
This is a selection on the size of the overnight move. A study of overnight moves would inherit it.

### False closes
In liquid lines 56 closes are over 50% off the closes before and after; most are real. Plain misprints: CEPH 2008-05-06 0.01,
SPNC 2008-09-04 0.01, PTIE 2008-11-13 0.01, PRF 2008-01-22 0.16, SJW 2019-11-29 0.04, HNBC 2009-11-27 386.31, EEH 2007-08-06 199,999.99,
MSZ 2007-08-17 1,000, TWB 2007-06-27 89, TGIC 2007-11-23 18, PIZ 2007-12-31 70.54, VV 2008-09-19 148.60, MLU 2012-12-24 14.58.

## 5. The market (`market.py`), price returns in percent
| year | SPY | French market with dividends | panel, by dollar volume | panel, equal, cut at 50% a day |
|---|---|---|---|---|
| 2004 | 9.0 | 11.9 | 11.9 | 17.4 |
| 2005 | 2.9 | 5.8 | 8.1 | 7.1 |
| 2006 | 13.6 | 15.8 | 11.8 | 16.8 |
| 2007 | 3.5 | 5.8 | 9.9 | 0.1 |
| 2008 | -38.4 | -36.5 | -45.2 | -40.7 |
| 2009 | 23.5 | 28.4 | 41.9 | 42.4 |
| 2010 | 12.9 | 17.3 | 17.9 | 24.0 |
| 2011 | -0.2 | 0.6 | -8.2 | -8.1 |
| 2012 | 13.4 | 16.3 | 10.3 | 14.2 |
| 2013 | 29.6 | 35.0 | 30.7 | 35.8 |
| 2014 | 11.4 | 11.7 | 6.3 | 2.6 |
| 2015 | -0.8 | 0.2 | -5.2 | -8.0 |
| 2016 | 9.6 | 13.4 | 10.2 | 15.2 |
| 2017 | 19.4 | 21.4 | 19.3 | 16.1 |
| 2018 | -6.3 | -4.4 | -9.8 | -12.9 |
| 2019 | 28.7 | 31.2 | 29.9 | 22.5 |
| 2020 | 16.1 | 24.3 | 37.1 | 18.7 |

Liquid common stocks, chosen by earlier days. The daily correlation with the French market is 0.983 by dollar volume and 0.959 equal.
The size is plausible; dollar-volume weights lean to volatile stocks. In liquid common stocks one false close (HNBC) is the only
fault large enough to be seen: the equal-weight return of 2009 falls from 46.2 to 42.4 when daily moves are cut at 50%. **Without
the filters the average means nothing** (2007: 44,702,891%), because of false prices in thin lines. Between 74 and 276 liquid common series end per year.

## 6. Smaller faults
- Symbols that are no securities: ZYST.F, ZX in 2007, and ZEXI.T, ZIEX.T, ZXIE.T (known to the builder).
- `finalize.py tables_step` writes into the live panel folder whatever `P2_SUB` says: a test run would overwrite the product.
- Series cut on the day of a move lose a true return: NTLI 2006-03-06, PBCT 2007-04-16, AGII 2007-08-07, MDRX 2008-10-13,
  CFFN 2010-12-22, VIAV 2015-08-04, AROC 2015-11-04.
- `name` is wrong for reused letters, as `cik` is.

## 7. Not checked
- Splits on days of heavy volume before 2011 beyond the rows named in section 2.
- Splits below 5 dollars before 2010, and 5/4 and 4/3 splits without share counts: no source.
- Opening and closing prices of dead stocks against a second source: none here.
- The sids of preferreds, warrants, units and notes. The over-the-counter exclusion beyond its count.
- Identity faults with no price step and the same letters: only those I know.
- I did not run the builder's scripts, so I did not test that the build can be repeated.
- My labels rest on general knowledge, prices, filings dates and share counts; one reader, no second opinion.

## 8. Disclosure
- I opened `W/data/research/agents/A3_prices/vendor/shar_tickers_stocks.csv` (3 lines, column names, category counts). It is not among
  my inputs. I stopped using it. I listed, but did not open, file names in other agents' data folders, and read part of Q4_costs/REPORT.md.
- I read the builder's report before labelling. It names HANS, ODFL, BF.B and SIG as missed, so for those my labels are not blind.
- Single rows on sessions with an earnings 8-K were read to tell news from splits, and the days around splits to confirm the new level.
  The three `*_evidence.parquet` files in my data folder hold each large move next to the offsets and item numbers of the filings around it.
  I read them row by row for labels. I made no count, average or other statistic of moves by filing or earnings date.
- A first version of `identity.py` printed three filing dates after 2020 (AU, CIB, DMYD; dates of company filings, no prices). It now drops
  every date from 2021 on, and the counts did not change.
- An early version of `moves.py` held the next day's close; it was removed before use. `badclose.py` and `falseopen.py` use later prices
  on purpose, to judge prices, market-wide.
- Raw rows were read from the lead's files and the panel only. No network. Nothing of the builder was changed.

Tests: `python -m pytest -q test_q2.py -o addopts=""` gives 7 passed. `ruff check .` is clean (line length 110).
Order: `full.py`, `years200.py`, `moves.py`, `strata.py`, `evidence.py`, `judge.py`, `census.py screen|rest|splits|verdict|count|falls`, `restated.py`, `remain.py`, `opens.py`,
`openbad.py`, `falseopen.py`, `badclose.py`, `links.py`, `early.py`, `identity.py`, `market.py`.
Labels are in `labels150.csv` and `census_labels.csv`; both were typed from reading, no script makes them.
