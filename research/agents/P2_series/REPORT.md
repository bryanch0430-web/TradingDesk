# P2_series: clean per-security series from the unadjusted minute-set bars, 2004-01-02 to 2020-12-31

Data facts only. No average, count by sign or other statistic of price moves after earnings events was made. Single
rows on earnings sessions were read, only to tell splits from falls, and one test of the split rule uses the DATE of
earnings 8-Ks (section 4). No row from 2021 on was read for a stock (asserted in `yahoo.py` and `finalize.py`; `check_panel.py` counts 0 such rows and 0 rows of QQQ, TQQQ, SQQQ).
Logs named below are in `W/data/research/agents/P2_series/logs/`; `bash run_all.sh` rebuilds everything and rewrites them. Commands run from this folder with
`W/.venv/Scripts/python.exe`.

## 1. Result

`W/data/research/panel/`: 32,767,989 rows, 52,492 securities, 4,280 sessions (equal to the NYSE calendar).
Every input row is in the panel or in `excluded.parquet` (asserted per year).

Fit for the study in liquid stocks, with four limits the design must respect:
1. About a third of the reverse splits below 5 dollars that SEC filings can check carry a neighbouring factor
   (1/8 for 1/10). Returns across the ex-date of a reverse split are wrong by that ratio.
2. The series ends when the exchange listing ends. No delisting return, no over-the-counter tail.
3. Spin-offs and special dividends are not repaired. Some are taken for a split, some are listed.
4. Before 2009 many stocks have no price by 09:35 (section 5).

## 2. Files

`bars_YYYY.parquet`, one row per security and session, sorted by sid, d

| column | meaning |
|---|---|
| sid | security number (int). New number after a break that cannot be explained |
| symbol | symbol of the day, as in the minute set after respelling (`CMCS.A`, `BRK.B`, `JPM.PRC`) |
| d | session |
| open_ok | first price or 5-minute VWAP, known by 09:35 New York; null if there is none |
| close_ok | robust close; never null |
| hi, lo | raw regular-session extremes, not cleaned (flags HI_BAD, LO_BAD) |
| vol, dv, n | shares, dollars, minutes with trades; all unadjusted, false prints included |
| adj | shares held per share bought on the first day of the series; a split counts from its ex-date on |
| flags | bits, `series.decode(flags)` gives the names |

Price return between two days of one sid: `close_ok * adj` over `close_ok * adj`. Shares: `vol / adj`.
`adj` is only comparable inside one sid. It never uses a later split. Dividends are not included.

| table | content |
|---|---|
| symbol_chain | sid, symbol, first_d, last_d, link (evidence), kind, permaticker, cik, category, exchange, name, id_conflict |
| splits | sid, symbol, d (ex-date), factor (new shares per old), lowconf, share and the measures used |
| split_evidence | the same splits with the ratio of share counts in SEC filings. NOT point in time |
| unresolved | 3,355 breaks that look like a corporate action but fit no factor; tier 1 (664) is liquid and above 5 dollars |
| excluded | every row left out, with the reason |
| spikes_not_point_in_time | closes undone by the next session. Reads the next day; for checks only |
| sessions | session number |

Flags: OPEN_LATE 1, OPEN_VWAP 2, OPEN_BAD 4, OPEN_THIN 8, CLOSE_LAST 16, CLOSE_NO16 32, CLOSE_ONLY16 64,
HALF_DAY 128, HI_BAD 256, LO_BAD 512, THIN 1024, GAP 2048, EXDATE 4096, EX_LOWCONF 8192, LINK_DAY 16384,
JUMP 32768, FIRST 65536, UNRESOLVED 131072, CLOSE_SUSPECT 262144, CLOSE_VWAP 524288.
All flags are known at the close of their day. OPEN_LATE, OPEN_VWAP, OPEN_BAD, OPEN_THIN, GAP, FIRST and
LINK_DAY are known at the open.

Do not drop events because of UNRESOLVED, JUMP, CLOSE_SUSPECT or `spikes`: those depend on the size of the
move, so dropping them would select on the outcome.

Functions: `series.load(years, columns=None, where='true')`, `series.chain()`, `series.splits()`,
`series.decode(flags)`. Build: `python series.py build` (about 6 minutes, one process at a time).

## 3. The source changes its spelling three times (`spelling.py`)

Anything that reads the raw files `d_*.parquet` directly is affected. My corrected copies are
`W/data/research/agents/P2_series/d_{2017-10,2017-11,2020-04,2020-12}_fixed.parquet`.

| days | what happens | effect if ignored | done |
|---|---|---|---|
| 2017-10-19 to 2017-11-03 (12 sessions, earnings season) | dots lost: HEI.A is HEIA, ABR.PRA is ABRPR.A | HEI.A, LEN.B, CBS.A, PBR.A, CENT.A each fall into three securities | 8,665 rows respelled |
| 2020-04-29, 2020-04-30 | CMCS.A and CMCSA both present, same numbers | double rows | 509 rows excluded |
| from 2020-12-15 | CMCSA for CMCS.A, JPMpC for JPM.PRC | series end on 2020-12-14 | 8,883 rows respelled |
| 2020-12-18 and 2020-12-28 to 31 | about 6,300 over-the-counter stocks a day appear | false new listings | 31,672 rows excluded |

The lead's `W/data/research/hf_symbol_fix.csv` (498 names) covers only the change of 2020-12-15: 497 of its last
prices are those of 2020-12-14. The stretch of October 2017 is not in it.

Lost with the last item: true new listings and renames first seen on those five days (MASS, STIC, RMO, DNMR,
GNOG, RSI seen by eye). The source has no GOOGL row from 2017-10-19 to
2017-11-03 and none after 2020-12-14, so GOOGL is sid 30716 and then 41624 (same permaticker); GOOG is complete. No other day of the 4,280 shows a comparable
break in the number of dotted, lower-case or five-letter symbols, or in simultaneous starts and ends.

## 4. Rules

### Symbol changes (`runs.py`, `chain.py`, `finalize.py cut`)
A symbol's stretch ends after 10 sessions without a trade. Nasdaq letters D, E, Q are folded into the root
(except WHLR.D and GLAD.D, separate securities). Two stretches are joined only with evidence of identity AND a
first price within 25% of the last close (or a usual split factor). Evidence: M one id of the security master,
Z one SEC company number, S share classes of one company by spelling, F class letter replaced by a status
letter, T symbol taken over while in use, P by elimination. 1,689 links: MZ 831, M 683, S/MS/MSZ/SZ/FS 80, T 34,
Z 26, P 25, F 10. 151 named pairs were refused on price. 402 series were cut: 304 at a gap followed by a move
of more than 50%, 69 at a symbol change with a jump, 29 at a D marker without a usual factor. The cut depends on the size of the move and
the return across it is lost: 101 of the 402 cuts are in securities with an SEC company number, 48 of those at 5
dollars and up (`cuts.csv` in the data folder). Treat them as ended series, and count them.
`name`, `category` and `exchange` come from a master dated 2026 (`exchange` is the last one, dead companies included).
They are not point in time.
17 known cases (`check_panel.py`) all come out as expected, among them ACE/CB, GDI/IR/TT, UA/UAA/UA.C,
SBC/T, and GM, T and WM/WMI kept apart.
GOOG continues as class C after a 2-for-1 on 2014-04-03 and GOOGL starts that day without history.

### Splits (`splits.py`, limits with comments in class `Rule`)
Searched for in common stocks, class shares and funds (`kind` plain 3,559 and class 62 of the 3,621), dead ones
included; not in preferreds, warrants, units, rights and notes. Only data up to and including the close of the ex-date. log R is the middle of three log ratios of the last
close to the first price, the half-hour VWAP and the close. The nearest usual factor is taken by weight; then
18 tests must hold: size of the miss, dollar volume near normal, level held at the VWAP, half hour and close,
the move large against the stock's own noise, no wide market gap, enough trades, and stricter limits for calm
large falls and on the session of or after an earnings 8-K. The last test uses the DATE of the 8-K only.
Forward factors 5/4, 4/3, 3/2, 2, 5/2, 3 to 8, 10, 20, 50; reverse 1/1.5 to 1/150.
Not detectable: 6:5, 5:3, 9:5, stock dividends of 20% and less.

### Prices (`clean.py`)
open_ok: the first price if it lies between the last close and the 5-minute VWAP, widened by 7%; else the VWAP
if it is within 10% of the last close or on solid volume; else null.
close_ok: the first price of 16:00 to 16:15 if near the last regular price and on at least 0.05% of the day's
volume, or on 2% of it inside the day's range; else the last regular price. On half days thin prints after
13:00 far from the VWAP are replaced by the VWAP (3,179 rows).

## 5. Checks

### Splits against Yahoo (`vsyahoo.py splits`, yahoo_splits.txt), large survivors and funds, usual factors
| | Yahoo | found | right factor | detected | confirmed | recall | precision |
|---|---|---|---|---|---|---|---|
| price up to 5 | 15 | 15 | 14 | 15 | 15 | 1.000 | 1.000 |
| 5 to 10 | 24 | 24 | 24 | 25 | 25 | 1.000 | 1.000 |
| above 10 | 345 | 330 | 330 | 356 | 346 | 0.957 | 0.972 |

By factor (rows with one Yahoo event or detection only are in the log):
| factor | Yahoo | found | right factor | detected | confirmed |
|---|---|---|---|---|---|
| 1/20 | 2 | 2 | 2 | 2 | 2 |
| 1/10 | 9 | 9 | 8 | 8 | 8 |
| 1/6 | 2 | 2 | 2 | 2 | 2 |
| 1/5 | 17 | 17 | 17 | 17 | 17 |
| 1/4 | 22 | 22 | 22 | 23 | 23 |
| 1/3 | 4 | 4 | 4 | 5 | 5 |
| 1/2 | 8 | 5 | 5 | 7 | 7 |
| 5/4 (and 1.248, 1.252) | 4 | 1 | 1 | 11 | 8 |
| 4/3 (and 1.335) | 2 | 2 | 2 | 7 | 3 |
| 3/2 | 47 | 46 | 46 | 49 | 47 |
| 2 | 212 | 211 | 211 | 215 | 214 |
| 3 | 22 | 22 | 22 | 23 | 23 |
| 4 | 11 | 11 | 11 | 12 | 12 |
| 5, 7, 10, 50 | 9 | 9 | 9 | 9 | 9 |

Weak: 5/4 and 4/3, where most false ones are spin-offs and special dividends, and 1/2, where combined actions are missed.

By year recall / precision: 2004 1.00/1.00, 2005 .98/1.00, 2006 1.00/1.00, 2007 1.00/.97, 2008 .85/1.00,
2009 1.00/.86, 2010 1.00/1.00, 2011 .90/1.00, 2012 1.00/.96, 2013 .96/1.00, 2014 .86/.87, 2015 1.00/.97,
2016 .95/.91, 2017 .89/1.00, 2018 .92/1.00, 2019 1.00/.78, 2020 .84/1.00.
Missed (16): nine are spin-offs or combined actions, one is a wrong Yahoo date (GOOG). True splits missed:
BF.B 2008-10-28 and 2018-03-01, HANS/MNST 2005-08-09 (earnings day), ODFL 2020-03-25 (panic), SIG 2008-09-11;
ERX 2020-03-24 found with 1/12 for 1/10. "No Yahoo event" (10): spin-offs and special dividends (CAH, EWM,
MDLZ, KLAC, MO, FOX, FOXA, LDOS, FCPT) and the GOOG date.

These numbers are in-sample: the limits were set while looking at this list.

### Splits against share counts in SEC filings (`vsfacts.py`, `validate.py evidence`), mostly 2010 and later
| | agree | denied | other factor | no filing |
|---|---|---|---|---|
| all | 744 | 113 | 251 | 509 |
| price 5 and up | 336 | 79 | 28 | 194 |
| price below 5 | 408 | 34 | 223 | 315 |
| dead companies | 211 | 33 | 74 | 225 |
| factor marked uncertain | 68 | 9 | 102 | 80 |

"Denied" at 5 dollars and up are mostly spin-offs and special dividends (A 2014, ABT 2013, BAX 2015, ALV 2018):
the adjustment then keeps the holder's value roughly constant, which is what a return needs. "Other factor" is
mostly the neighbour of a reverse factor.
The other way round (share counts restated in a filing, was the split found?): 2011 71 of 72, 2012 100/112,
2013 159/182, 2014 191/208, 2015 137/147, 2016 138/152, 2017 132/151, 2018 96/116, 2019 76/102, 2020 79/93.

### 60 splits of dead companies (`validate.py sample`, sample.txt)
17 agree with share counts, 4 show another factor, 1 is denied, 38 have no usable count (mostly before 2009).
Reading the list, the factors I could recognise match known splits. That is a reading, not a proof.

### Falls taken for splits
Each time I read a period not used before, I found some: 1 of 725 forward and reverse splits in 2014-06 to
2017-10 (DATA 2016-02-05), and 7 to 9 of 226 forward splits in 2012 and 2017-11 to 2020-12 (LK 2020-04-02, PDCE,
BRZU, RWT, GPMT, REML, a NYMT preferred; XBIT and DVMT doubtful, still in). The clear ones are fixed; most were days of the
March 2020 panic. No period is left unread, so I cannot give a clean error rate. A fair guess is that forward
splits still hold a few percent of false ones, concentrated in market panics, thin names and factors 5/4, 4/3.
47 of 2,490 splits of companies with earnings 8-Ks fall on the session of or after one.

### Prices against Yahoo (`validate.py prices`, prices.txt), S&P 500 files, share within 10 and 50 basis points
| year | open 10 | open null % | close 10 | close 50 | close off > 1% |
|---|---|---|---|---|---|
| 2004 | 95.8 | 7.5 | 81.9 | 99.2 | 156 |
| 2005 | 97.3 | 5.7 | 86.6 | 99.6 | 60 |
| 2006 | 97.5 | 4.2 | 89.0 | 99.8 | 67 |
| 2007 | 94.2 | 4.7 | 88.5 | 99.5 | 129 |
| 2008 | 91.0 | 2.0 | 79.2 | 96.7 | 1,578 |
| 2009 | 89.6 | 0.5 | 83.6 | 98.2 | 713 |
| 2010 | 93.8 | 0.4 | 92.1 | 99.6 | 74 |
| 2011 | 94.1 | 0.4 | 95.4 | 99.8 | 50 |
| 2012 | 94.0 | 0.3 | 96.7 | 99.8 | 62 |
| 2013 | 93.7 | 0.7 | 98.3 | 99.8 | 59 |
| 2014 | 96.6 | 0.7 | 98.8 | 99.9 | 60 |
| 2015 | 97.7 | 0.7 | 98.6 | 99.8 | 63 |
| 2016 | 96.5 | 0.6 | 98.9 | 99.9 | 37 |
| 2017 | 96.4 | 0.4 | 98.7 | 99.9 | 22 |
| 2018 | 97.6 | 0.3 | 98.6 | 99.8 | 87 |
| 2019 | 97.4 | 0.4 | 98.8 | 99.8 | 100 |
| 2020 | 93.2 | 0.7 | 97.7 | 99.6 | 210 |

The median difference is 0 in every year. About 106,000 to 139,000 rows a year.

No price by 09:35 (open_ok null), all securities, by 20-day median dollar volume:
| | < 0.1M | 0.1-1M | 1-10M | 10-100M | > 100M |
|---|---|---|---|---|---|
| 2004-2008 | 68% | 33% | 10.8% | 6.3% | 1.6% |
| 2009-2020 | 57% | 18% | 2.3% | 0.26% | 0.08% |

### SPY and early 2004 (`validate.py spy`, `check_panel.py`)
SPY trades on every session, adj is 1, no open is missing. Mean absolute difference of the daily close change
from Yahoo's SPY: 13.2 bp in 2004, 11.0, 10.7, 14.2, 29.0 in 2008, 6.2 in 2009, 1.6 to 3.6 from 2010 on.
The early gap is Yahoo's: against the index itself ours is off by 5.4 bp in 2004 and 13.4 in 2008, Yahoo's by
13.8 and 32.4 (a 16:15 close would explain it). SPY closes at 111.00 and IBM at 91.49 on 2004-01-02, with 390
and 389 traded minutes: normal.

### Coverage (`validate.py coverage`, `eventcover`)
Common stocks of the security master found in the panel: 95.0% of the living, 93.5% of the dead; by year of death
75% (2004), 85%, 91%, then 92% to 99.5%. The missing ones traded over the counter. Sessions with an earnings
8-K that have a panel row of the same company: 95.3% (2004) to 97.9% (2015), 97.3% (2020). These are counts only.

### Dividends of 7% and more, spin-offs (`validate.py spinoffs`)
Of 63 such dividends in the Yahoo files 24 are listed as unresolved and 7 were taken for a split. Of 93 odd Yahoo
factors (spin-offs) 13 are listed and 17 were taken for a split. The rest (32 and 63) are neither: the panel
shows a price fall that was not a loss. `unresolved` is therefore a sample, not a complete list.

### Excluded rows
Over the counter 31,672 (9,282 symbols), exchange test symbols 18,073, spelled twice 509, double form 7.

Tests: `python -m pytest -q test_series.py -o addopts=""` gives 53 passed. `ruff check .` is clean.

## 6. Other known faults
- hi and lo contain false prints. dv and the VWAP can too (G 2013-04-30). Do not use hi and lo for stops.
- Three exchange test symbols (ZEXI.T, ZIEX.T, ZXIE.T, 12 rows each in December 2020) are still in the panel.
- 22,399 closes are more than 20% off the day's VWAP (CLOSE_SUSPECT). Most are real.
- A false close is possible in thin names; about 100 to 1,100 a year are undone the next day, 0 to 28 of them in liquid stocks.
- An ex-date is known to these rules only at that day's close. A live trader knows it before the open.
- 14,726 of 35,925 common-type series carry a master id; the rest are mostly funds and short stretches of thin
  names. 225 have two sources naming different companies (`id_conflict`).
- Identity errors seen and not fixed: MGM 2004-05, the fund SBB, TWX 2009-03-30 (reverse split with a spin-off).
- TDS: on 2012-01-24 the special shares carry on as TDS and the old common series ends.
- Thin class shares (STZ.B, BIO.B) fall into many series because of gaps longer than 10 sessions.

## 7. Disclosure
- The security master is a csv in agent A3's data folder. PROTOCOL rule 10 forbids other agents' folders; the task
  names the master as an input, so I read that one file. I also listed (did not open) file names of the P folders.
- The closing rule was set on Yahoo's S&P files; two halves of the stocks by symbol gave the same gain (within 10 bp:
  92.8% to 93.6% in each). In the same trial the fund files got slightly worse (91.4% to 90.9%).
- The run of 2026-12-28 22:24 to 22:33 made the present files. Four earlier builds were replaced because of faults
  found in review: UA/UAA, the 2017 spelling, class letters, the 16:00 volume rule, half days.
