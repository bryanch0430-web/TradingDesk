# T2: check of the price table panel2 (built by R2)

**Verdict: USABLE WITH FIXES.** The bookkeeping is exact, no opening is missing any more because of the size of the gap,
the running product of splits is right on every row, and nearly all links and company numbers are right.
Wrong are: a small number of openings on the largest news days (the repair put a later price of the day in place of a true first trade),
about 1,400 openings that are an odd first print, about 100 closes in very liquid lines, nine splits that never happened (one in a large stock),
five missed share splits, one company number among the 100 largest, and many large spin-offs that still look like falls.

Exact rows: `data/research/agents/T2_panel/repairs.csv` (1550 rows, 41 of them certain; the rest likely or a rule decision).
I changed nothing in `panel` and `panel2` (SHA-256 before and after are the same) and wrote nothing in R2's folder.

Words used here. "1M line" / "10M line": last close 5 dollars or more and median dollar volume of the 20 sessions before of 1 or 10 million or more
(15,101,067 and 7,479,528 stock-days). All percentages of openings and closes are data errors, not returns of any rule.

## 1. Defects, material first

### 1.1 True first trades replaced by a LATER price of the day (against reading 28)
Reading 28 calls a first trade a misprint only if it is far from both the last close and the rest of the first half hour.
R2's rule throws the half-hour average away as "junk" when the price later moved by more than 25% (`JUNK`, `r1ok` in prices.py) and
never trusts a first trade more than 40% from the last close (`O_MAX`). Then the rest of the day, or the close, becomes the opening.

| Line, day | First trade (09:30) | What confirms it | Opening in panel2 |
|---|---|---|---|
| AIG 2008-09-16 | 1.84 | 48 million shares at 1.63 in five minutes; Yahoo 1.865; the old table was right | 3.94 = the close |
| PSTV 2019-09-23 | 15.17 | 355,000 shares at 15.30 | 6.12 |
| APRN 2020-03-19 | 24.95 | 1.06 million shares at 24.54; half hour 25.62 | 16.55 |
| OCG 2020-12-17 | 17.24 | 560,000 shares at 16.07; half hour 17.06 | 7.33 = the close |
| likely: CARV 2020-06-30 | 15.79 | 1.08 million shares at 13.52 | 6.24 = the close |
| likely: ZEUS 2015-08-06, C.PRI 2009-07-22, AIG.PRA 2008-09-16 | 6.43, 18.98, 4.01 | 0.18 to 0.34 million dollars at 7.23, 18.78, 4.01 in five minutes | 12.25, 30.00, 9.70 = the close |

These are few rows: 4 certain and 6 likely in 1M lines. They matter because they are the largest news gaps, the new price comes from later the same day, and the error always goes toward the last close.
Fix: if the first five minutes (100,000 dollars and more, apart from the first trade) or the half hour after 09:35 agree with a first trade before 09:35, it stays; no limit on the size of the gap.

Corrected after a second look: in `why.py` 1,284 of the 4,072 rows "rest of the day" have a half-hour average within 7% of the first trade, 23 of them in 1M lines.
That number is too high as a count of errors. In 1,168 of them the first trade came at 09:35 or later and is itself part of the average (`strict.py`); only 116 are before 09:35.
Eight of the nine rows of 2020-03-16 that I had listed first (PEGA, OZK, GLIB.A, GLPG, ARCE, ATRO, ANDE, CHW; first trade 09:45 to 09:50 after the market halt) look like one large print far off
while the few other trades of that half hour were near the later price. R2's value is reasonable there and I withdraw them. FFIC 9.28 and C.PRU 2009-02-20 4.34 stay as likely: their other trades lie on the far side.

### 1.2 The same with the average 09:35-10:00, one-sided
90 first trades in 1M lines with 100,000 dollars or more in the first five minutes at nearly the same price were replaced (about 30 of them are real misprints such as 9,999).
Below the last close 37 were raised (median 12%), above it 53 were lowered. Never the other way.
SAGE 2019-12-05: first trade 56.63, five minutes 60.34 on 1.13 million shares, now 63.90 (old table 56.63). BHVN 2017-10-02 26.85, now 30.30. JDST 2020-03-13 12.36, now 20.40.
AMWD 2018-03-09 107.85, now 123.74. The words of reading 28 can be read both ways here (the first trade is 10 to 15% from the half hour), the first five minutes cannot.
In 10M lines with a move of 10% or more, 11 of about 21,900 confirmed first trades are altered, so this is rare. Fix as in 1.1.

### 1.3 Odd first prints were put back ("real print instead of an average")
R2 replaced the old five-minute averages by the raw first print unless it is 10% off. A single odd print of 5 to 10% now is the opening of 2,000 and more liquid stock-days.
`strict.py`: print far from everything while the first five minutes and the half hour stay near the last close:

| Lines | Print off by | Old table | panel2 | per 100,000 stock-days, panel2 |
|---|---|---|---|---|
| 10M | 5% (rest within 2%) | 658 | 981 | 13.1 |
| 10M | 7% (rest within 3%) | 72 | 415 | 5.5 |
| 10M | 10% (rest within 3%) | 1 | 62 | 0.8 |
| 1M | 7% (rest within 3%) | 256 | 1,375 | 9.1 |

Last close / five-minute average / opening now: COP 2005-04-01 107.80 / 108.50 / 116.45; WFC 2006-04-11 64.41 / 64.62 / 70.00; MMM 2004-07-13 87.87 / 87.67 / 80.33; NUVA 2016-02-12 41.82 / 41.89 / 48.50.
It is noise and not a bias (about as many above as below). Yahoo shows the same odd print as its opening in 136 of 215 such cases, so it is often the first print on the tape.
Reading 28 calls a print far from both a misprint, but gives no limit in percent. Decision of the lead: a limit of 5 to 7% in place of 10% when half hour and last close agree with each other. The 1,375 rows of kind C in repairs.csv hold the average 09:35-10:00 for that case.

### 1.4 Splits that never happened (source P2, carried over)
BSC 2008-03-24, factor 0.5. JPMorgan raised its offer that day. Last close 5.96, opening 9.93, close 11.28. The table turns a gain of 67% overnight into a loss of 17%. The line traded 570 million dollars a day. Fix: factor 1.
`splitstep.py` compares the price level of six sessions before and after every factor. It finds 8 more certain ones in thin lines (under 1 million a day), each made by a junk print:
PXF 2007-11-23, BXDC 2010-02-10, CFU 2010-03-16 (also confirmed by hand in R2's shares.csv), AWTM 2019-04-15, BGI 2008-11-28, SRRR 2007-03-16, BELF.A 2016-01-14, EGK 2008-10-14; and 6 likely ones (MLPZ, CYDS, CHNL, CAPB, OVRL, LIBH.B).
In all of them adj is wrong for the rest of the line. TG 2020-12-21 (9 million a day) is a special dividend of 5.97 booked as a 3 for 2 split: value factor 1.4597 in place of 1.5.

### 1.5 Missed share splits
CTHR 2006-01-31 (18.81 to 15.40), TWI 2008-08-18 (39.56 to 31.29, 29 million a day), JOSB 2004-08-19 (34.19 to 28.00), LPHI 2007-09-28 (39.33 to 32.50): all five for four, all shown as falls of about 20%.
AIV 2020-12-01: reverse split 0.80762 (30.35 to 37.83). Bonus shares of depositary receipts: ITU 2008-06-10, WIT 2019-03-15, BBD 2015-03-27 and 2019-04-01, CIG 2009-05-14 and 2012-05-14. CINF 5% in 2004 and 2005.
R2's unresolved list holds most of them. Only AIV and CINF are confirmed by Yahoo; the others rest on my memory and the price step, so they are "likely" until a filing is looked up.

### 1.6 Wrong company number for one of the 100 largest: DWDP
sid 1976, 2017-09-01 to 2019-04-01, carries 29915 (Dow Chemical, by then a subsidiary). DowDuPont filed as 1666700: six 10-Q/10-K from 2017-11-06 to 2019-02-11. Earnings of DowDuPont are therefore missed or taken from the wrong filer. Fix: 1666700.

### 1.7 False 16:00 prints of 3 to 13% in very liquid lines
R2's rule for closes starts at 15%. 10M lines: 254 closes are more than 3% from the last regular price, the rest of the day, the last close and the next opening; 116 more than 4%, 26 more than 7%, 8 more than 10%.
For 46 of them Yahoo has a price: 29 times it is the 16:00 print (official, days of the crisis), 15 times the last regular price, so the 16:00 print is false, 2 times neither.
So about one third, or about 85 closes, 1.1 per 100,000, are false. HCA 2015-08-24 73.92, right 84.55 (Yahoo 84.31). PFE 2007-03-07 23.31, right 25.27. MTD 2012-06-27 157.27, right 151.23.
Fix: 15 certain and 9 likely rows in repairs.csv; for the rest a second source or a rule with the next opening (used only to judge data, not as a signal).

### 1.8 Large spin-offs and special dividends still shown as falls
Reading 29 allows it and R2 says so (known problem 1), but his list of about 20 lacks most of the largest. Surviving stocks in 10M lines, against Yahoo (2,176,394 stock-days):
108 days worth 5% or more (5.1 per 100,000), 42 worth 10% or more (2.0), 12 worth 20% or more. A long position over the day gets a loss that nobody had.
TKR 2014-07-01 (-29%), YUM 2016-11-01 (-30%), CAG 2016-11-10 (-28%), HSIC 2019-02-08 (-26%), DHR 2016-07-05 (-22%), HPE 2017-09-01, XRX 2017-01-03, MSFT 2004-11-15 (-9%).
Names without Yahoo: CVC 2011-07-01, ASD 2007-08-01, FNF 2017-10-02, BEAV 2014-12-17, VMW 2018-12-31. 65 days with a factor are in repairs.csv (kind K). Decision of the lead: add them, or leave out trades that hold over them.

### 1.9 Value factors that rest on an odd first print
29 of 243 value days have a first print more than 5% from the half hour, 27 in 1M lines. LMCA 2016-04-18: first print 27.43, half hour 20.23, close 19.03; the table shows a daytime loss of 31% that did not happen. Also LMCK the same day, CKH 2017-06-02, BWXT 2015-07-01, TWC 2009-03-09.
This follows the words of reading 29 ("first price"). 15 rows of kind J, decision of the lead.

### 1.10 Minor
- The build is not byte for byte repeatable: `changes.parquet` and `excluded.parquet` got another SHA-256 in my build, because their rows were written in another order (6,360,595 of 6,360,966 rows at another place, the same rows). Fix: sort before writing.
- One wrong link left: sid 7348, WBD (Wimm-Bill-Dann, ends 2011-05-27 at 33.79) goes on as DISC.B (Discovery, from 2011-06-08 at 40.92). Cut there; the other DISC.B lines carry 1437107.
- The average 09:35-10:00 can hold a second misprint: RTN 2005-02-14 40.31 (five minutes 37.83), VT 2008-09-19 58.89 (rest of the day 46.34). 9 rows of kind D.
- WM.PRR 2008-09-26: 95.00 carried as the close while real trades ran at 1.00 to 1.39. Nine false closes in lines of 0.2 to 1 million a day (PFA, URE, FXM, DDP, ...); GVT 2009-05-05 also has its false close as opening.
- Share count wrong but price continuous: TWX 2009-03-30 (0.5, should be one third plus Time Warner Cable), RIG 2007-11-27, EXPE 2011-12-21, IACI 2005-08-09 and 2008-08-21.
- ICE uses the number of the new holding from 2014-02-11, the holding changed in November 2013.
- Baby bonds of different issues joined (DTZ to DTY, SCQ to SCA, ...). No effect on stocks.

## 2. What passed

| Check | Command | Result |
|---|---|---|
| Everything not in changes.parquet equals the old table | diff.py | 6,360,966 cells differ, all listed, none listed for nothing; open 2,748,300, close 484, adj 696,986, sid 157,768, flags 2,757,428; high, low, volume 0 |
| 445 rows left out | diff.py | 362 test symbols, 83 without a sound price, all in excluded.parquet |
| Rules against the raw columns | rules.py | "first trade" 2,712,112 of 2,712,112 = raw first trade before 10:00; "real print" 25,751 of 25,751 |
| Missing openings by size and sign of the gap, 1M lines, first trade before 10:00 | opens.py | old 2.95% (up 0-2%) to 13.5% (down 10-20%); new 0.000% in every class but 0.17% for falls of 30% and more |
| True jumps kept | news.py | 1,190 jumps of 15% and more of surviving stocks where Yahoo and the half hour agree: opening = first trade in 1,190; within 1% of Yahoo in 1,156; 169 were missing before. The 30 printed ones all kept |
| Yahoo, openings, 644 surviving stocks | yahoo.py | missing 45,709, now 5,117; off by more than 5%: 498, now 460 (gaps of 5% and more 309, now 212; smaller gaps 189, now 248, worse because of 1.3) |
| Closes by size and sign of the move | news.py | 1M lines: 20 closes changed, none with a move under 20%; no close is missing. Nearer to the next close 391, farther 59 |
| adj | adj.py, splitstep.py | ratio = product of the factors on every row; 3,721 share splits and 243 value days; single value factors = last close / opening; sign and size of the price level fit the factor but for the rows of 1.4 |
| Share classes | classes.py | 131 split days with another line of the same company; 35 with another factor: 32 explained (ADR ratios, thin class trading days later, tracking stocks), 3 thin ones wrong (BELF.A and LIBH.B false splits, TFON.Y lacks the value factor that TMX has on 2008-06-11) |
| About 50 known splits; 498 splits at Yahoo | named.py, steps.py | all in the table but those in 1.5; 4 of ours unknown to Yahoo, all right |
| Cuts and links | links.py, joins.py | all 21 cuts and 89 links right; 206 suspicious letter changes read, one wrong (DISC.B) |
| 60 random liquid common stocks | series60.py | all continuous in letters and name; the only price gap above 5% at a change of letters, CTIC 2008-09-30 (0.74 to 0.58), is a real fall |
| Company numbers | cik.py | 100 largest: 99 right; 100 random: none wrong, 11 foreign ones without a name in the file, not confirmed |
| One-command build | rebuild.log, rebuilt.py | 25 of 27 files the same SHA-256, among them all price tables, splits, chain and cik_periods; two files see 1.10 |

Blind sample, 122 price cells (75 openings, 47 closes; label written before I saw his value). Sure labels agree: closes 30 of 30; first trade 14 of 14; average 09:35-10:00 19 of 23; real print 6 of 10; rest of the day 5 of 13; junk 1 of 1.

60 random moves above 40% in 1M lines that he left: 59 true, 1 false (DKNG.Z 2020-07-07, last close from three junk prints).

## 3. False returns left, price 5 and more, 10 million a day and more
100 random stock-days out of 14,523 with a move above 20% (`sample20.py`): 99 true, 1 false (LMCA 2016-04-18). That is about 145 false, 1.9 per 100,000 stock-days (95% range 0.05 to 10.6).

| Kind | per 100,000 stock-days |
|---|---|
| Overnight and daytime: odd first print above 7% (above 10%) | 5.5 (0.8) |
| Daytime and close to close: false 16:00 print above 3% | about 1.1 |
| Overnight: spin-off or special dividend worth 10% (5%) and more | 2.0 (5.1), surviving stocks |
| Overnight and daytime: true opening replaced (1.1, 1.2) | about 0.2 |
| Overnight: false or missed split | about 0.2 |

Lists: isolated_new_10M.csv, odd_closes_10M.csv, value_days.csv, repairs.csv in my data folder.

## 4. Not checked, and rules bent
- Splits, spin-offs and names were judged from memory, price step and Yahoo. No filing was opened.
- Highs, lows, lines under 1 million a day and prices under 5 dollars were only checked by script. 27 of 243 value days lie in liquid lines with an odd first print; I did not read all 243 one by one against a source.
- Number checks used 10-Q and 10-K rows only, not 8-K.
- The blind sample holds price cells only; sid 4 is left out because I had seen three of its rows. One reader. I had seen the rule names before labelling, and Q2's and P2's reports; R2's report and code only after the first scripts (diff, rules, opens, closes, adj, named, moves) had run. big, ydiv, steps, sample20, oddclose, links, joins, cik, classes, splitstep and news were written after.
- The first run of yahoo.py used an old number map and was thrown away; the second counts.
- To judge closes I used the next opening and close of single days for the whole market. No earnings date, no event return, no rule was used anywhere. No price of 2021 or later was read. No Nasdaq-100 product was loaded (t2.py leaves them out; `strict.py` counts 0 rows in my tables, newest day 2020-12-31).
- In repairs.csv only the rows marked certain should be applied as they are. "likely" is my judgment. Kinds C, J and K need a decision on readings 28 and 29.
