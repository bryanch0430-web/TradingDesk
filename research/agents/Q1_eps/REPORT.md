# Q1: independent check of P1_eps (`eps_parser.py`) on the reserved sample

**Verdict: USABLE WITH FIXES.** The sign of the year-on-year EPS change is right in about 96 to 98% of the filings where it can be scored.
For plain quarters that is a little below the builder's figures (98.2% against 99.4 to 99.7%), and exact values are clearly below (95.3% against 98.8%). The errors are few, but five of the eight wrong signs hide bad news.
A cut at confidence 0.9 removes seven of the eight. The parser reads nothing outside the filing.

Research only: no price or return was read or computed, nothing was downloaded, none of the builder's files was changed. File tested:
`eps_parser.py`, sha256 `25dfbee2...51fcf1a`, the same before and after. Sample: all 765 filings of `press_test.csv` (726 companies). None of the
filings is in the dev sample; 87 of the companies are.

## 1. 120 filings read by eye before the parser ran

Seven per year 2004-2020 plus one (seed 20261228, `draw.py`). Labels: `labels120.csv`, sha256 `d19cc56e...7387ced0`, written before any run
on test files. I read 105 pairs; 15 filings print no pair of quarters. Intervals are 95% Wilson.

| | As labelled | One reader error corrected | 2004-2009 | 2010-2020 |
|---|---|---|---|---|
| Pair returned | 103 of 105 | 103 of 105 | 37 of 38 | 66 of 67 |
| Both values exact | 94 of 103 (91.3%) | **95 of 103 (92.2%, 85.4 to 96.0)** | 35 of 37 | 60 of 66 |
| Sign right, ties out | 96 of 101 (95.0%) | **97 of 101 (96.0%, 90.3 to 98.5)** | 36 of 36 | 61 of 65 |
| Sign right, ties counted | 98 of 103 | 99 of 103 (96.1%) | 37 of 37 | 62 of 66 |
| Something returned where I read no pair | 3 of 15 | 3 of 15 | 0 of 5 | 3 of 10 |

The reader error is mine: for TWO 2011 I took the prior quarter (0.60) from the text; the statement prints 0.40, as the parser said. I found it only
because the parser differed. The original label is kept, the change is in `corrections.csv`.

## 2. Whole sample against SEC XBRL, own matching code (`xbrl_ref.py`)

No crash in 765 filings. 662 gave a result (86.5%), 651 an EPS pair. Mean 0.11 s, longest 1.1 s per filing.

| Measure | Right | Interval | Builder, dev sample |
|---|---|---|---|
| Both values exact, plain quarters | 326 of 342 (95.3%) | 92.5 to 97.1 | 98.8% (first pass) |
| Sign, plain quarters, ties out | 327 of 333 (98.2%) | 96.1 to 99.2 | 99.4% first pass, 99.7% final |
| Sign, plain quarters, ties counted | 336 of 342 (98.2%) | 96.2 to 99.2 | 96.0% first pass, 98.0% final (all types) |
| Sign, fourth quarter, derived EPS, change over 0.02 | 20 of 20 | 83.9 to 100 | - |
| Sign, fourth quarter, derived net income | 23 of 23 | 85.7 to 100 | 73.3% first pass (n=15), 87.1% final (n=31) |
| Sign, all with an EPS reference | **347 of 353 (98.3%)** | 96.3 to 99.2 | 96.8% first pass, 97.4% final (held half) |

- Of the 16 pairs that are not exact, 6 have a wrong sign, 2 take nine months for the quarter (RYI, JPM), 2 are continuing operations (AIN, COF).
  The other 6 are differences of 0.01 to 0.02 or a 10-Q/10-K that differs from the release (PKI, MFSF, SOHO, WEN, CASH, LLEX).
- `period_end` agrees with XBRL within 7 days in 313 of 313 cases where a full date is given. It is missing in 54 of 651 and has only the month in 7.
- Extra check before 2010: the current EPS of 15 filings about 2009 quarters against the comparatives in the 10-Qs of 2010: 13 agree, the other two
  (MDR 0.42 against 0.43, FCF -0.04 against -0.07) are later restatements; FCF prints -0.04.

## 3. All confirmed errors

I also looked at the printed row and header of all 255 pairs that have neither a plain-quarter XBRL value nor a label (`audit_rows.py`, `audit_columns.py`).
So every one of the 651 pairs was checked in at least one way. `errors.csv` holds the list, `ledger.py` counts it.

| Confidence at least | Pairs | Wrong sign | No valid pair | Wrong size, sign right |
|---|---|---|---|---|
| any | 651 | 8 (1.2%, 0.6 to 2.4) | 2 | 7 |
| 0.8 | 600 | 4 (0.7%) | 1 | 5 |
| **0.9** | **555** | **1 (0.2%, 0.0 to 1.0)** | 1 | 5 |
| 0.99 | 352 | 0 | 1 | 0 |

The 1.2% is a lower bound, because a look at one row finds less than a second source does. Two more filings return only net income without a valid pair (USAT, GTYH).

| Filing | Parser | Truth | True news | Cause |
|---|---|---|---|---|
| VC 2005 | -0.92 / +5.68 | -0.92 / -6.60 | better | column "2004 over/(under) 2003" taken as the year-ago quarter |
| HRT 2011 | -0.03 / -0.04 | -0.03 / +0.04 | worse | sentence: the loss sign of the first amount is copied to the second |
| CB 2012 | 0.13 / 0.35 | 1.83 / 1.70 | better | row "Realized Investment Gains" taken as total EPS |
| MDW 2013 | +0.05 / +0.03 | -0.05 / -0.03 | worse | "(income) loss per share" prints losses as positive numbers |
| SURG 2014 | +0.01 / +0.05 | -0.01 / -0.05 | better | brackets missing in the typewriter table; the text says loss |
| ROC 2014 | 0.75 / 0.11 | 1.19 / 14.64 | worse | continuing operations in "highlights" preferred to the total |
| PHMD 2014 | -0.62 / -0.80 | -0.80 / +0.04 | worse | columns are companies, not quarters; confidence 0.90 |
| RIG 2018 | -0.28 / -3.62 | -0.28 / +0.64 | worse | sentence compares with the prior quarter |

No valid pair: PFGC 2004 (earnings projections), LBTY 2018 (euro results of a subsidiary, confidence 0.99). Wrong size: RYI, JPM (nine months), WWON (stub
period of a successor, -21.97 against -0.13), AIN, COF, CLF, KNSL (0.01 to 0.13 off; KNSL is a matter of judgement).

## 4. Do errors go with good or bad news?

`groups.py`, filings with an XBRL EPS reference (403), fourth quarters included.

| Group | Pair returned | Sign right, ties out |
|---|---|---|
| Better than a year ago | 196 of 218 (89.9%) | 194 of 196 (99.0%) |
| Worse than a year ago | 157 of 176 (89.2%) | 153 of 157 (97.5%) |
| Profit in both quarters | 205 of 220 (93.2%) | 199 of 201 (99.0%) |
| **Loss now, profit a year ago** | 38 of 39 | **35 of 38 (92.1%, 79.2 to 97.3)** |
| Profit now, loss a year ago | 23 of 30 (76.7%) | 23 of 23 |
| Loss in both quarters | 91 of 109 (83.5%) | 85 of 86 |
| Change of more than 1 dollar | 45 of 55 | 44 of 45 |
| Banks (SIC 6000-6199) | 46 of 49 | 45 of 45 |
| Insurers, REITs, other finance | 38 of 42 | 36 of 38 |
| Drug and biotech | 29 of 35 | 28 of 28 |
| Net income under 5m in size | 104 of 117 | 97 of 99 |

- **Direction.** Five of the eight wrong signs turn bad news into good, three the reverse. Six of eight have a loss in one of the two quarters. The tilt is
  plausible but not proven: the intervals overlap. The weakest group is the swing from profit to loss, the largest bad news.
- **Coverage** is the same for better and worse filings as a whole (89.9 and 89.2%), but not for changes of sign: a pair came back for 38 of 39 filings that went from
  profit to loss and for only 23 of 30 that went from loss to profit. I looked at the seven (EK, ARR 2020 and OPHT at length, UAL 2015, FBP 2012, CLR and CLRB in excerpts): I found none that prints EPS of both
  quarters. They are an investor update, slides, a production update, preliminary or annual figures, and one text with net earnings only (EK: 283m against -366m).
  So the cause seems to be the kind of filing, not a fault in the parser, but a study that uses the output still sees fewer such recoveries. The lead should watch this in the full data.
  A cut at confidence 0.9 keeps 86.7% of the better and 84.7% of the worse pairs, so it does not select on news.
- **The 103 filings without a result.** Classified from my labels (13) or from excerpts found by keywords; I reopened six doubtful ones at greater length (EK, ARR, VRNM, FNET, IHT, UAL 2011). At least 11 print EPS of both quarters
  (`missed.csv`), so at most about 98% of the filings that hold a pair are read. Of these 11, 8 were worse than a year ago; too few to conclude. The others are guidance,
  preliminary figures, slides, delays, call transcripts, annual figures, or compare only with the prior quarter.
- **Splits.** The year-ago value differed by more than 45% from the one first reported in 4 filings (FAST, CERN, FCEL, AMBT). The parser read the three it returned
  correctly, because both values come from the same release. No error from a split or reverse split was found; the evidence is thin.
- **Fourth quarters.** No wrong sign against the derived values here, but two of the eight wrong signs (VC, RIG) are fourth quarters.
- **Method.** Sentences: 2 wrong signs and 1 invalid pair in 20. `net_income:table` (11 filings): 5 of 5 signs agree with net income, but XXII's EPS moved the other
  way and two of the 11 are not valid pairs. Level EPS: 18 pairs; net income decided 9 of 9 right.

## 5. Look-ahead

None found. By reading: the module opens one file, takes the filing date from its header, and has no network call, clock or stored state. By test (`lookahead.py`):
60 filings copied under neutral names to an empty folder and parsed in reverse order gave the same fields, and no other file, connection or process was opened.
Both EPS values are the ones printed in the release, not later corrections (LLEX and CASH differ from the later filing). `period_end` is always before the filing date.

## 6. What to do before use

1. Use only `confidence >= 0.9` (555 of 765 filings), or fix the causes below and test on fresh filings. At this cut: sign 90 of 91 against my blind labels and 302 of 303
   against XBRL; both values exact 89 of 93 and 289 of 296. I chose the cut with the errors in view, so these figures are somewhat optimistic. LBTY still passes.
2. Drop `text:*` and `net_income:table`, or demand that the sentence names the same quarter of the year before (HRT, RIG, PFGC, USAT, GTYH).
3. Refuse when the text gives another sign or a clearly different current value; the parser already writes "text says ..." but still returns the table (JPM at 0.90, MDW, SURG).
   This note occurs in 22 pairs; most of these tables are right.
4. Refuse columns headed over/(under), change or variance, successor/predecessor, or names of companies; do not take a nine-month column (VC, PHMD, WWON, RYI, JPM).
5. Turn the sign for "(income) loss per share"; refuse part rows such as realized gains; prefer the statement total to continuing operations (MDW, CB, ROC).
6. Refuse a release whose company name or currency differs from the filer (LBTY); no internal check can see this error.
7. For a measure based on the size of the surprise, check outliers by hand: seven sizes are wrong, WWON by a factor of over 100.

`press/test` has now been seen. A fixed version needs a new untouched sample; I did not write or test any fix.

## Not checked

- Most of the 103 filings without a result were judged from excerpts, so 11 missed pairs is a lower bound.
- One reader; the 255 rows were judged from the row and its header, not from the whole release. Before 2010 there is almost no second source.
- Whether a filing is the first announcement of the quarter, or at what time of day it was published.
- Six filings that give only net income have neither a label nor an XBRL value (EVR, PBH, KGS, BRNC, GSS, PMACA) and were not read in full. Net income size was not scored.
- Whether the test sample represents all US common stocks (how it was drawn is the lead's work).

## Files and commands

In this folder, with `W/.venv/Scripts/python.exe` and `PYTHONIOENCODING=utf-8`: `draw.py`, `write_labels.py`, `run_parser.py` (4 processes), `xbrl_ref.py`,
`compare_labels.py`, `compare_xbrl.py`, `groups.py`, `ledger.py`, `audit_rows.py 0 255`, `audit_columns.py`, `unparsed_view.py`, `lookahead.py`.
`look.py <accession> full` shows a filing. `python -m pytest -q .` gives 11 passed; `python -m ruff check --line-length 110 .` is clean. The builder's own tests: 28 passed, ruff clean.
Outputs: `W/data/research/agents/Q1_eps/parsed_test.parquet` and `xbrl_ref.parquet`.
