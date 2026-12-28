# P1: reading quarterly EPS from earnings press releases

Module `eps_parser.py`, function `parse(path) -> dict`. Research only: no price or return was read or computed, nothing was
downloaded, `press/test` and `press_test.csv` were not opened.

## Result

| Test | Sample | Parsed | EPS pair exact | Sign of the change right |
|---|---|---|---|---|
| **First pass, held half** (parser frozen before; the honest score) | 373 filings | 89.0% | 169 of 171 (98.8%) | **184 of 190 (96.8%, 95% interval 93.3 to 98.5%)** |
| Final version, same held half (no longer untouched) | 373 filings | 89.0% | 170 of 170 | 184 of 189 (97.4%) |
| Final version, tune half (used while writing) | 392 filings | 88.3% | 174 of 176 | 197 of 198 (99.5%) |
| First pass, read by eye, 2004-2009 | 64 random held-half filings | 50 of 50 statements | 51 of 54 | 47 of 48 (97.9%, interval 89.1 to 99.6%) |
| Final version, read by eye | the same 64 filings | 50 of 50 statements | 54 of 55 | 49 of 49 |

The fixes after the first pass did not raise the number of right signs in the held half (184 both times): FE was corrected, EFC, right by
luck, is now refused. They did help the exact values and the filings read by eye.

**Aim of 97% sign accuracy: not shown to be met.** The first pass gave 96.8%, one filing short, and the interval reaches down to 93.3%. Of the six
disagreements, I judge two to be parser faults (AGO, FE), which would give 188 of 190 (98.9%). That judgement is mine and was made after
seeing the misses. The other four:
- OI: the release printed a net loss of 131; the later 10-K implies about 200. The release is what traders saw.
- CYNI and AMID: loss per share and net loss moved in opposite directions because the share count changed or income is allocated
  between partners. The parser returned the EPS as printed.
- ROX: net loss to common holders grew, net loss before preferred dividends shrank.

The reference was also changed after the first run. It had matched two late filers (TPNL, KATY) to a quarter only 3 days old.
Such cases now have no reference. Before this change the first pass read 185 of 192 (96.4%) and 0.977 exact.

**Aim of 80% parsed among filings that hold a quarterly income statement: met.** 87 of 765 filings gave nothing, 21 were
read from a sentence and 657 from a table. Even if all 87 held a statement, 657 of 744 (88.3%) would have been read. I looked at excerpts of
all 87 with a viewer that does not use the parser (`unparsed_labels.csv`): seven hold a statement with both quarters, which gives 657 of 664
(98.9%). Diamond Foods and EFC hold a statement without comparable year-ago earnings and are not counted. The 657 takes every table result
as a statement; I did not read all of them.

## By type of reference: the fourth quarter is the weak spot of the evidence

| Reference | First pass, held | Final, held | Final, all |
|---|---|---|---|
| EPS of both quarters in one 10-Q/10-K | 0.994 (167) | 0.994 (166) | 0.997 (339) |
| Net income of both quarters | 0.875 (8) | 0.875 (8) | 0.941 (17) |
| Q4: annual minus nine months of net income | **0.733 (15)** | 0.800 (15) | 0.871 (31) |

Q4 is only 15 of the 190 scored filings but about a quarter of real quarters, so the pooled score is too kind to it. The Q4 reference is net
income while the parser's sign is EPS, and the annual figure can hold later corrections. Of the four Q4 disagreements on the first pass, one
was a parser fault (FE); the others are CYNI, ROX and OI, explained above.

## By year, final version, all dev filings

`bash run.sh all` (parsed, exact, sign); statements = read from a table / that plus the seven misses.

| Year | Filings | Parsed | Statements read | Exact (n) | Sign (n) |
|---|---|---|---|---|---|
| 2004 | 46 | 76.1% | 33 of 33 | eye: 10 of 10 | eye: 7 of 7 |
| 2005 | 42 | 90.5% | 35 of 35 | eye: 12 of 12 | eye: 10 of 10 |
| 2006 | 48 | 79.2% | 37 of 38 | eye: 5 of 5 | eye: 4 of 4 |
| 2007 | 48 | 100% | 47 of 47 | eye: 11 of 12 | eye: 12 of 12 |
| 2008 | 44 | 88.6% | 38 of 39 | eye: 10 of 10 | eye: 10 of 10 |
| 2009 | 45 | 84.4% | 37 of 37 | XBRL 3 of 3; eye: 6 of 6 | XBRL 3 of 3; eye: 6 of 6 |
| 2010 | 48 | 87.5% | 39 of 39 | 1.000 (8) | 1.000 (12) |
| 2011 | 48 | 91.7% | 40 of 40 | 1.000 (27) | 1.000 (35) |
| 2012 | 42 | 88.1% | 35 of 35 | 1.000 (32) | 0.971 (34) |
| 2013 | 42 | 83.3% | 35 of 36 | 1.000 (34) | 1.000 (32) |
| 2014 | 46 | 97.8% | 43 of 43 | 1.000 (35) | 0.952 (42) |
| 2015 | 46 | 91.3% | 42 of 43 | 0.974 (39) | 0.974 (38) |
| 2016 | 41 | 95.1% | 38 of 38 | 1.000 (31) | 0.974 (38) |
| 2017 | 51 | 90.2% | 46 of 46 | 1.000 (38) | 1.000 (43) |
| 2018 | 49 | 87.8% | 43 of 44 | 0.973 (37) | 0.977 (43) |
| 2019 | 40 | 85.0% | 34 of 35 | 1.000 (29) | 1.000 (32) |
| 2020 | 39 | 89.7% | 35 of 36 | 1.000 (33) | 1.000 (35) |

First pass by eye, exact and sign: 2004 10 of 10 and 7 of 7; 2005 11 of 11 and 9 of 9; 2006 5 of 5 and 4 of 4; 2007 11 of 12 and 12 of 12;
2008 8 of 10 and 9 of 10; 2009 6 of 6 and 6 of 6. Ties are left out of the sign count.

By method (final, all): EPS from a table 643 filings, from a sentence 21, net income only 14. **Net income only is weak: 7 of 10 signs
right.** Confidence 0.9 and above: 591 filings, sign 0.994 (n=344). Confidence 0.7 to 0.8: 58 filings, 0.871 (n=31), pulled down by the
net income group. The score ranks results; it is not a probability.

## How it was tested

- The dev list was split once by `sha1(accession) % 2`: tune (392, used while writing) and held (373). `eps_parser_v1_before_held.py`
  is the version frozen before the held half was opened (sha256 `f247bbd5...`).
- Reference for 2010 on (`truth.py`): SEC XBRL values, both quarters from the first 10-Q/10-K that reports the quarter. Fourth quarters
  use annual minus nine months of net income, sign only.
- Ties (EPS level in either source) are left out of "sign". Counting them strictly gives 0.960 on the first pass and 0.980 in the final run.
- 2004-2009: 64 filings drawn at random (seed 20261228) from the held half, read and written to `hand_labels.csv` before the parser saw them.
  A few filings of 2009 also have an XBRL reference.

## Changes made after the first pass (all general rules)

1. Skip "LTM", trailing and "EPS effect" rows (QCRH, FE).
2. "EPS including discontinued operations" is the total (BGP).
3. A dash in the diluted row takes the basic figure (SYMX).
4. A sentence whose comparison quarter ended under 11 months before the filing is refused (EFC took the prior quarter).
5. "$0.75 diluted earnings per share"; "for the year earlier period"; dividends on preferred stock allowed in a sentence (BANF, CEMI).
6. Labels broken over two lines; running text with wide gaps is no longer a header (QCRH, SSTR).
7. The net income row must agree in sign with EPS; rows such as "net loss on sale of ..." are not net income. This does not alter EPS.

## Failures left

| Class | Cases seen in 765 | Effect |
|---|---|---|
| Exhibit holds a subsidiary's statements, not the parent's | AGO | wrong sign, method `net_income:table` |
| Quarters as columns and years as rows or as separate tables | HBB, NC, TRS | nothing read |
| Statement only in slide text without cells | FCPT, CF | nothing read |
| Header misplaced or quarter never named in the table | MCVE, UTK | nothing read |
| Both quarters given only in loose text or bullets | SLS, CEU | nothing read |
| Release contradicts itself (0.11 in one sentence, 0.16 in another) | BKRS | sign right, size wrong |
| No diluted or total GAAP EPS printed | a few | basic or continuing, named in `method` |
| Release differs from the later 10-K | TMST, JOE, OI | the release value is returned |

Most other filings without a result are sales reports, guidance, delays, call transcripts, slides or annual figures.

## Facts the lead should know

- EPS and net income moved in opposite directions in 25 of 653 filings where both were read (3.8%).
- EPS was level in 27 of 653 (4.1%). Net income then decides in `change_sign()`; 15 of 15 agree with the reference.
- A quarter of 10 to 17 weeks is taken as one quarter, so 16 or 17 week fiscal quarters count as three months.
- "Item 2.02" does not mean an earnings release: about one filing in ten holds none.
- Both EPS values come from one document, so a split between the two quarters is already in both.

## Not checked

- Signs before 2009 rest on 64 filings read by one reader, not on an independent source.
- No filing from `press/test`. That folder is the only untouched sample left for the final version.
- `period_end` was not scored. Net income size was not scored; its unit is as printed and is not returned.
- Whether a filing is the first announcement: a release about an old quarter, or a second release, is read like any other.

## Files and commands

Run in this folder with `W/.venv/Scripts/python.exe`:
- `bash run.sh all|tune|held` writes `result_<which>.parquet` and prints the tables.
- `python misses.py <result.parquet>` lists every difference and the intervals.
- `python hand_check.py <press_dir or result.parquet>` compares with the labels, also by year.
- `python view.py <file.gz>` shows a filing without using the parser.
- `python -m pytest -q .` gives 28 passed; `python -m ruff check .` is clean.

Outputs are in `W/data/research/agents/P1_eps/`: `truth_dev.parquet`, `result_*.parquet`, `held_first_pass.txt`,
`held_first_pass_corrected_ref.txt`, `hand_first_pass.txt`, `misses_*.txt`, `*_final.txt`.
Speed: 0.11 to 0.13 s per filing on average, 1.1 s at most, with 4 processes.
