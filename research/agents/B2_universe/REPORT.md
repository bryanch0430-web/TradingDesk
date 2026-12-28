# Universe and stock-data audit (agent B2)

Date: 2026-12-28. Research only. Stock data used: development files that end 2020-12-31. No 2021+ stock price or return was downloaded, opened or computed. No earnings rule was run.

Labels: **CONFIRMED** = I ran the code or saw the primary source. **UNCONFIRMED** = second-hand, from memory, or an inference that needs a check.

## 1. Verdict

The present panel should not be used for PEAD as it is. There are three separate problems.

1. **It is a panel of survivors, and free data cannot repair that.** It holds the right prices for 43% of index member-days in 2000, 63% in 2010, 73% in 2015 and 87% in 2020. Of 279 index exits labelled "acquired" in 2000-2020, one is covered, and that label is wrong (Goodyear). Of 198 "dropped for size" exits, 67 are covered.
2. **The equal-weight (EW) benchmark inherits the bias.** The code's EW beats the published equal-weight index by about **+3.0 points a year in 2000-2014** and **+0.4 in 2015-2020**. On a like-for-like basis (all dividends, quarterly rebalancing, wrong names removed) the gap is **+2.6** and **+0.9**.
3. **Some errors can be fixed in code.** 13 member spans carry another company's prices and are not on the REUSED lists. 17 current symbols were never requested, META among them. 31 member spans have the right file on disk but the code does not link it.

No split-adjustment error of the ordinary kind was found. Spin-off days are the weak point: at least 17 member days carry a false return, off by about 5 to 50 points.

## 2. What was run

| Item | Value |
|---|---|
| Downloader log | `done 578 missing 496 dropped bars 0` (1,074 symbols requested) |
| Missing codes | 404: 415; 400: 75; empty: 6 |
| Files that end after 2020-12-31 | 0 of 578 (asserted on every file read by `scripts/common.py`) |
| Membership file | identical to upstream `fja05680/sp500` apart from line endings; sha256 starts `54641286f5e1f02e` |
| Panel | my copy of the `build()` logic (`scripts/replica.py`), written to my own folder. `stocks.build()` was not called, because it writes into `data/research/sp` |

Second sources: the upstream change log (`inputs/sp500_changes.csv`: every change with a reason) and Wikipedia's change table.

## 3. Findings

### F1. 13 spans hold another company's prices (CONFIRMED, material)
Yahoo keeps one history per symbol: that of the legal survivor or of the present user. The REUSED lists miss these:

| Member span | Company meant | Prices really from | Proof in the file | Was that company in the index then? |
|---|---|---|---|---|
| MNST 2003-05 to 2008-11 | Monster Worldwide | Hansen Natural (Monster Beverage) | volume under USD 0.1M a day in 2003; Hansen's 2:1 and 4:1 splits; price x49 over the span | **No** |
| PLD 2003-07 to 2011-06 | ProLogis | AMB Property | first bar 1997-11-21; no volume spike on joining (1.4x, against a median of 20.6x for 247 joins) | **No** |
| BGEN 2000-01 to 2003-11 | Biogen | IDEC | 3:1 split on 2001-01-18; continues as BIIB | **No** |
| CB 2000-01 to 2016-01 | Chubb Corp | ACE Ltd | first bar 1993-03-25; 3:1 split on 1998-03-03; ACE dividend sizes | Only part of the time (1,020 days not) |
| JCI 2000-01 to 2016-09 | Johnson Controls | Tyco International | 1:4 split 2007-07-02; spin-off 2012-10-01 | Mostly (366 days not) |
| IR 2017-05 to 2020-03 | Ingersoll-Rand plc | Gardner Denver | first bar 2017-05-12 | **No** |
| CNC 2001-12 to 2002-07 | Conseco | Centene | first bar 2001-12-13; volume USD 1.3M a day | **No** |
| DD 2000-01 to 2017-09 | DuPont | Dow Chemical | 3:1 split June 2000; dividend cut by 64% in 2009 | Yes |
| T 2000-01 to 2005-11 | AT&T Corp | SBC | dividend sizes; no exit-day volume | Yes |
| WM 2000-01 to 2008-09 | Washington Mutual | Waste Management | trades on after the bankruptcy | Yes |
| USB 2000-01 to 2001-02 | old U.S. Bancorp | Firstar | dividend 0.163; 3:1 split April 1999 | Yes |
| JPM 2000 | J.P. Morgan & Co | Chase | 3:2 split June 2000 | Yes |
| TT 2007-11 to 2008-06 | Trane (American Standard) | Ingersoll-Rand | trades on after the takeover | Yes |

- The file facts are CONFIRMED (`out/finger.txt`, `out/inherit.txt`).
- Who the other company is: CONFIRMED by the notes in the upstream change log for BGEN, CB, JCI, IR, DD, T, WM, USB, JPM and TT (`out/followup.txt`). The log also shows that Monster Worldwide moved to MWW in 2008 and that MNST joined in 2012 as Monster Beverage; the file is one unbroken series, so it is the latter. The names AMB, Hansen and Centene's early history come from my own knowledge: UNCONFIRMED. That those files are not ProLogis, Monster Worldwide and Conseco does not depend on the names.
- When the other company was itself a member, the EW average is hardly hurt. But any join to **earnings dates by ticker or company would be wrong for all 13**. For PEAD this matters more than the average.
- Series that were never members at the time: about 2.0 names a day in 2000-2010 (0.7-0.9% of the panel), 0.4 in 2011, 0 in 2012-2016, 0.6-1.0 in 2017-2019.
- **Round 4 is very likely affected.** I measured this on my rebuilt panel, not on Round 4's own file; the selection code is the same. The Monster Beverage series, sitting there as Monster Worldwide, is in the 12-1 momentum top 5 at 36 month-ends in 2004-2007. A wrong company is in the top 5 at 46 of 251 month-ends (`out/contam.txt`). The S04 result (+14.4% a year, 2000-2014), and S07, probably held a stock that was not in the index. Round 4 rejected both, so its verdict does not change.

The existing REUSED lists are right: 11 of the 12 symbols are on disk and each was flagged independently by my tests. WEN (Triarc) and GAP (Gap Inc.) are right too. PARA was not requested, so it was not tested.

**54 more downloaded files belong to a later user of the ticker, or to a re-listed company** (COMS, CD, LU, GTE, MIR, WB, SE, TX, UCL, BUD, DELL and others; list at the end of `out/followup.txt`). They do no harm to prices today, because their first bar comes after the membership span. They would do harm if earnings dates were joined by ticker alone. BBT is a similar case: that file is a small bank with about USD 1M volume a day, and the code avoids it only because TFC has more bars.

### F2. 17 current symbols were never requested (CONFIRMED, material)
`tickers.txt` holds only the symbols used in 2000-2020. Companies renamed later are under a new symbol, so they drop out without a warning: **24 member spans, 65,713 member-days, 7 names a day in 2000, 17 in 2020**.

| Request | Old tickers it covers | Linked by the present code? |
|---|---|---|
| META, ELV, COR, CPAY, BBWI, GEN, DOC, MRSH, RVTY, EG, FBIN, BALL, BNY | FB, ANTM, ABC, FLT, LB/LTD, NLOK/SYMC, PEAK/HCP, MMC, PKI, RE, FBHS, BLL, BK | yes |
| VMRK, CTRA, SW, SKYD | EQR, COG, WRK/MWV/W, VIAC/CBS | **no** - add to MAN (`PSKY` in MAN is out of date: it became SKYD on 2026-10-06) |

- WLP -> ELV is also not linked. It is valid only from 2004-12-01: before that date WLP was WellPoint Health Networks, which Anthem bought.
- Worth one request each (UNCONFIRMED that Yahoo has them): WTW, WBD, DINO (HFC), BFH (ADS), VIAV (JDSU), VYX (NCR), FNMA (FNM), FMCC (FRE).
- 65,713 is an **upper bound**, and its recovery is UNCONFIRMED. A successor symbol may not carry the old company's history; doubtful cases are SW (for WRK, MWV, W), SKYD (for CBS, VIAC), VMRK and DOC. Check the first bar and the volume of each file before use.
- The omission probably explains why my 2020 coverage is 87% and the Round 4 report says 90% (UNCONFIRMED: I did not open the Round 4 files).
- Use `fetch_dev.py` for these. Do not use `fetch_stocks.py`.

### F3. The link rules miss most renames (CONFIRMED, material)
- `stocks.py` links a rename only if both names start with the same word, or if the ticker is in MAN. The change log has 78 renames since 2000 that the first-word rule misses. MAN covers 22 of those old tickers.
- **31 member spans (46,627 member-days, 2 to 14 names a day) have the right file on disk and are dropped.** Largest: GPS->GAP 5,284 days, PX->LIN 4,738, IR->TT 4,592, MYL->VTRS 4,172, CBG->CBRE 2,855, MOT->MSI 2,768, LUK->JEF 2,705, FPL->NEE 2,633, HCN->WELL 2,285, FD->M 1,862, SCH->SCHW 1,500, NU->ES 1,492, WPO->GHC 1,490, KFT->MDLZ 1,388, RKY->TAP 1,282, DLPH->APTV 1,246, ARNC->HWM 858. Full list in `out/surv.txt`.
- Links that point at the wrong company: MOT->MMI (should be MSI), KFT->KRFT (should be MDLZ), BGEN->BIIB.
- Replace the first-word rule with the `rename` rows of `sp500_changes.csv`. They carry old ticker, new ticker, date and source. Beware: `related` on non-rename rows names the replacement, not a successor.
- **A rename link alone is not enough.** Two true renames lead to a file of another company: ASD -> TT (the TT file is Ingersoll-Rand, 1,397 days) and TMPW -> MNST (the file is Monster Beverage, 477 days). WLP -> ELV before 2004-12-01 is a third. Following the log blindly would add new errors of the F1 kind.
- The ARNC -> HWM file has zero volume on 35 of its first 42 sessions (November-December 2016). AA is fine: its file is the old Alcoa up to the 2016 split.

### F4. Coverage by year (CONFIRMED)
"Right company" counts a member only if the panel holds that company's own prices. The code's own figure also counts one name twice in 2000-2008 (Waste Management).

| Year | Members | Coverage, code | Coverage, right company | After fixing links | Non-member series in panel |
|---|---|---|---|---|---|
| 2000 | 500 | 43.4% | 42.9% | 45.6% | 1.92 |
| 2001 | 500 | 46.1% | 45.5% | 47.6% | 2.05 |
| 2002 | 500 | 47.5% | 47.0% | 48.9% | 1.63 |
| 2003 | 500 | 49.3% | 48.7% | 50.3% | 2.01 |
| 2004 | 500 | 50.1% | 49.5% | 51.2% | 2.00 |
| 2005 | 500 | 51.2% | 50.6% | 52.2% | 2.00 |
| 2006 | 500 | 54.1% | 53.5% | 54.9% | 2.00 |
| 2007 | 500 | 56.4% | 55.8% | 57.5% | 2.00 |
| 2008 | 500 | 59.1% | 58.5% | 60.4% | 2.32 |
| 2009 | 500 | 61.2% | 60.6% | 62.9% | 2.80 |
| 2010 | 500 | 63.1% | 62.7% | 64.8% | 2.18 |
| 2011 | 500 | 64.6% | 64.5% | 66.5% | 0.42 |
| 2012 | 500 | 67.1% | 67.1% | 69.0% | 0.00 |
| 2013 | 500 | 69.5% | 69.5% | 71.5% | 0.00 |
| 2014 | 501 | 71.1% | 71.1% | 73.1% | 0.00 |
| 2015 | 503 | 73.1% | 73.1% | 75.0% | 0.00 |
| 2016 | 505 | 76.7% | 76.6% | 78.2% | 0.00 |
| 2017 | 505 | 79.6% | 79.5% | 81.4% | 0.64 |
| 2018 | 505 | 82.2% | 82.0% | 83.3% | 1.00 |
| 2019 | 505 | 84.7% | 84.5% | 85.4% | 1.00 |
| 2020 | 505 | 87.0% | 87.0% | 87.4% | 0.16 |

F2 would add about 1.4 points in 2000 and 3.4 points in 2020 on top of the "after fixing links" column, if Yahoo returns those symbols.

### F5. Who is missing, by technical cause (average names per day, CONFIRMED)

| Year | Yahoo returned nothing usable | current symbol never requested | right prices on disk, not linked | only a different company under the symbol | file is a reused ticker, excluded by hand list | file starts too late | total |
|---|---|---|---|---|---|---|---|
| 2000 | 249.6 | 7.0 | 13.8 | 8.9 | 6.4 | 0.0 | 285.7 |
| 2001 | 241.3 | 7.4 | 10.8 | 7.1 | 6.0 | 0.0 | 272.6 |
| 2002 | 233.0 | 9.0 | 9.4 | 6.6 | 7.0 | 0.0 | 265.0 |
| 2003 | 224.6 | 9.8 | 8.0 | 7.0 | 7.0 | 0.0 | 256.4 |
| 2004 | 219.1 | 10.0 | 8.7 | 7.0 | 7.8 | 0.0 | 252.5 |
| 2005 | 214.0 | 10.0 | 8.1 | 6.9 | 8.0 | 0.0 | 247.0 |
| 2006 | 200.2 | 11.0 | 7.1 | 6.0 | 8.2 | 0.0 | 232.5 |
| 2007 | 187.5 | 11.0 | 8.4 | 6.1 | 8.0 | 0.0 | 221.0 |
| 2008 | 172.4 | 12.3 | 9.6 | 6.0 | 7.3 | 0.0 | 207.6 |
| 2009 | 161.6 | 13.0 | 11.2 | 4.0 | 6.0 | 1.0 | 196.8 |
| 2010 | 152.5 | 13.0 | 10.6 | 4.0 | 5.6 | 1.0 | 186.7 |
| 2011 | 146.9 | 13.0 | 10.0 | 3.4 | 3.2 | 1.0 | 177.6 |
| 2012 | 136.7 | 13.0 | 9.8 | 3.0 | 1.2 | 1.0 | 164.6 |
| 2013 | 125.7 | 13.0 | 9.9 | 3.0 | 0.0 | 1.0 | 152.6 |
| 2014 | 116.9 | 14.0 | 9.7 | 3.0 | 0.0 | 1.0 | 144.6 |
| 2015 | 107.6 | 14.0 | 9.1 | 3.0 | 0.0 | 1.3 | 135.0 |
| 2016 | 91.6 | 14.5 | 8.4 | 1.7 | 0.0 | 2.0 | 118.2 |
| 2017 | 76.0 | 15.5 | 9.5 | 0.7 | 0.0 | 2.0 | 103.7 |
| 2018 | 66.0 | 16.5 | 6.6 | 0.0 | 0.0 | 2.0 | 91.1 |
| 2019 | 56.3 | 17.0 | 4.4 | 0.0 | 0.0 | 0.4 | 78.1 |
| 2020 | 46.6 | 17.0 | 2.3 | 0.0 | 0.0 | 0.0 | 65.9 |

### F6. Who is missing, by what became of the company (average names per day, CONFIRMED)

| Year | acquired by 2020 | dropped (size) by 2020 | acquired 2021+ | still a member today | dropped (size) 2021+ | moved abroad by 2020 | bankrupt by 2020 | merged into a renamed member by 2020 | other by 2020 | bankrupt 2021+ | total |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 2000 | 160.7 | 73.6 | 8.5 | 17.8 | 6.0 | 9.0 | 5.0 | 1.0 | 4.1 | 0.0 | 285.7 |
| 2001 | 152.0 | 74.3 | 9.0 | 14.2 | 6.0 | 10.0 | 5.7 | 0.7 | 0.9 | 0.0 | 272.6 |
| 2002 | 152.8 | 69.1 | 9.5 | 14.4 | 6.0 | 6.8 | 6.0 | 0.4 | 0.0 | 0.0 | 265.0 |
| 2003 | 151.9 | 64.8 | 10.0 | 14.2 | 6.0 | 3.0 | 5.5 | 1.0 | 0.0 | 0.0 | 256.4 |
| 2004 | 149.7 | 62.2 | 10.0 | 15.7 | 6.0 | 3.0 | 5.0 | 0.9 | 0.0 | 0.0 | 252.5 |
| 2005 | 147.0 | 59.7 | 10.0 | 17.0 | 5.1 | 3.4 | 4.8 | 0.0 | 0.0 | 0.0 | 247.0 |
| 2006 | 134.5 | 58.1 | 10.6 | 17.1 | 5.0 | 4.0 | 3.2 | 0.0 | 0.0 | 0.0 | 232.5 |
| 2007 | 119.6 | 55.8 | 13.4 | 18.8 | 5.0 | 5.4 | 3.0 | 0.0 | 0.0 | 0.0 | 221.0 |
| 2008 | 107.7 | 52.2 | 14.9 | 19.8 | 5.0 | 5.6 | 2.5 | 0.0 | 0.0 | 0.0 | 207.6 |
| 2009 | 99.5 | 49.3 | 18.0 | 21.7 | 5.0 | 2.9 | 0.4 | 0.0 | 0.0 | 0.0 | 196.8 |
| 2010 | 92.7 | 47.9 | 19.5 | 21.6 | 5.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 186.7 |
| 2011 | 86.5 | 45.7 | 20.0 | 20.4 | 5.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 177.6 |
| 2012 | 80.1 | 39.1 | 20.6 | 19.8 | 5.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 164.6 |
| 2013 | 74.0 | 31.6 | 22.1 | 20.0 | 5.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 152.6 |
| 2014 | 68.7 | 25.8 | 23.4 | 21.0 | 5.7 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 144.6 |
| 2015 | 62.4 | 20.3 | 24.3 | 20.4 | 7.3 | 0.0 | 0.0 | 0.2 | 0.0 | 0.0 | 135.0 |
| 2016 | 45.7 | 16.7 | 27.6 | 19.9 | 7.7 | 0.0 | 0.0 | 0.7 | 0.0 | 0.0 | 118.2 |
| 2017 | 33.8 | 10.4 | 29.6 | 21.0 | 8.8 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 103.7 |
| 2018 | 23.5 | 5.1 | 32.2 | 19.9 | 9.5 | 0.0 | 0.0 | 0.0 | 0.0 | 0.8 | 91.1 |
| 2019 | 11.2 | 2.6 | 34.0 | 17.8 | 10.5 | 0.0 | 0.0 | 0.0 | 0.0 | 2.0 | 78.1 |
| 2020 | 2.4 | 0.9 | 34.3 | 15.3 | 11.0 | 0.0 | 0.0 | 0.0 | 0.0 | 2.0 | 65.9 |

- The reasons are the upstream labels. "Bankrupt" is undercounted: Enron, Kmart, WorldCom and Delta (2005) are filed there under "market cap". Goodyear 2019 is filed as "acquired", but the note speaks of Wabtec buying a GE business; Goodyear's file trades on to the end of 2020.
- **Exits from the index, 2000-2020 (covered in brackets):** acquired 279 (1), size 198 (67), moved abroad 17 (2), bankrupt 7 (1), spin-off 7 (2). Per year: `out/extra.txt`.
- The 66 covered size drop-outs with a full year of data returned on average **-37.6% relative to the EW panel in the 252 sessions before they left** (median -38.8%). That is the sort of stock the panel lacks for the other 131.
- **The universe depends on the future.** 62 of the 505 members on 2020-12-31 have no usable prices. 48 of them left the index in 2021-2026 (bought, dropped or failed); the other 14 were only renamed. Of the 48, four can be repaired (FBHS, LB, COG, GPS), so 44 are lost for good. So a name is in the "development" data partly because it survived to December 2026.

### F7. Delisting (CONFIRMED)
- No series in the panel ends before 2020-12-31. The delisting path is therefore never used: every takeover and failure is simply absent.
- If a series did end, `engine.sim` turns the missing return into 0, holds the position at the last close, and sells it at that price with normal costs at the next rebalance. My toy test shows this (`scripts/delist_toy.py`). There is no takeover payment and no -100% loss. The EW average drops the name the day after its last bar.
- This would be about right for a cash takeover, and too kind for a bankruptcy.

### F8. How much the EW benchmark is inflated (CONFIRMED arithmetic; index side is second-hand)
"EW code" = 70% of dividends, rebalanced every day (as in `round4.py`). "Like-for-like" = all dividends, rebalanced quarterly, non-member series removed. "Index" = RSP fund total return plus its fee. All in % a year.

| Year | Names | EW code | EW like-for-like | Index | Gap like-for-like | Gap code |
|---|---|---|---|---|---|---|
| 2000 | 216 | 21.0 | 18.4 | n/a | n/a | n/a |
| 2001 | 229 | 7.1 | 6.0 | n/a | n/a | n/a |
| 2002 | 237 | -11.7 | -13.0 | n/a | n/a | n/a |
| 2003 | 246 | 38.2 | 38.1 | n/a | n/a | n/a |
| 2004 | 249 | 20.3 | 19.8 | 17.0 | +2.8 | +3.4 |
| 2005 | 255 | 10.9 | 10.5 | 7.8 | +2.7 | +3.1 |
| 2006 | 269 | 16.9 | 16.8 | 16.0 | +0.8 | +0.9 |
| 2007 | 281 | 2.5 | 3.6 | 1.3 | +2.3 | +1.2 |
| 2008 | 295 | -34.3 | -36.1 | -39.9 | +3.8 | +5.5 |
| 2009 | 306 | 45.8 | 44.4 | 45.2 | -0.8 | +0.7 |
| 2010 | 315 | 21.5 | 21.7 | 21.9 | -0.2 | -0.4 |
| 2011 | 323 | 1.1 | 1.6 | -0.3 | +1.9 | +1.4 |
| 2012 | 335 | 18.3 | 19.5 | 17.2 | +2.4 | +1.1 |
| 2013 | 347 | 36.4 | 37.1 | 36.0 | +1.1 | +0.3 |
| 2014 | 357 | 14.0 | 14.7 | 14.6 | +0.2 | -0.6 |
| 2015 | 368 | -2.5 | -1.8 | -2.3 | +0.5 | -0.1 |
| 2016 | 387 | 15.9 | 16.4 | 15.0 | +1.4 | +1.0 |
| 2017 | 402 | 19.9 | 20.3 | 19.0 | +1.3 | +0.9 |
| 2018 | 415 | -7.7 | -7.0 | -7.6 | +0.6 | -0.1 |
| 2019 | 428 | 29.9 | 30.0 | 29.2 | +0.9 | +0.8 |
| 2020 | 439 | 13.4 | 13.6 | 12.9 | +0.7 | +0.5 |

| Period | EW code | Like-for-like | Index | Gap code | Gap like-for-like |
|---|---|---|---|---|---|
| 2000-2003 | 12.2 | 10.8 | 6.3 | +5.9 | +4.5 |
| 2004-2009 | 7.4 | 6.7 | 4.4 | +3.0 | +2.4 |
| 2010-2014 | 17.7 | 18.4 | 17.3 | +0.4 | +1.1 |
| 2015-2020 | 10.7 | 11.2 | 10.3 | +0.4 | +0.9 |
| **2000-2014** | **12.0** | **11.6** | **9.0** | **+3.0** | **+2.6** |
| 2000-2020 | 11.6 | 11.5 | 9.4 | +2.2 | +2.1 |

- Index sources: [chartrow.com](https://chartrow.com/sp500-equal-weight/returns) for RSP 2004-2020 (a vendor page); [First Trust blog](https://www.ftportfolios.com/blogs/MarketBlog/2012/1/12/worth-the-weight) for the index's cumulative +65.1% in 2000-2009. 2000-2003 is what remains after dividing out 2004-2009, so single years are not available. The fund fee (0.40%, then 0.20% from 2018) is from memory: UNCONFIRMED. S&P's own paper returned a block page and I did not work around it.
- The Round 4 report puts EW about 8 points above SPY in 2000-2014 and says "part" is the gap. About 3 of those 8 points are bias. The rest is mostly a real difference between equal and market-value weighting.
- The non-member series of F1 together add about 0.3 points a year in 2004-2009 (`out/ew.txt`, 7.0% with them and 6.7% without).
- Fixing the links (F3) barely changes the bias: +2.5 in 2000-2014. Only data with delisted stocks can remove it.
- "Beat EW" removes the average bias, not the bias of a rule. A long-only rule that would have bought future takeovers or future failures is still mismeasured, and the direction is unknown.

### F9. Splits, dividends and spin-offs (CONFIRMED)
- **Ordinary splits: clean.** 554 split events in 2000-2020 (320 on member days) and no unadjusted jump. Volume is adjusted: at 429 splits of 1.5 or more, the median log volume change is -0.15; unadjusted volume would show about +0.69.
- **Dividends are split-adjusted.** 12 dividends fall on a day without a bar and are lost, 11 of them during the September 2001 closure.
- **Spin-offs are handled in four different ways:**

| Case | Member days | Effect in the code |
|---|---|---|
| Split factor only (most) | ABT 2013, HPQ 2015, EBAY 2015 and others | correct |
| Dividend only | ROK 2001 -18.3%, EFX 2001 -13.0%, MO 2008 -21.5%, FIS 2008 -14.9%, MDLZ 2012 -10.8%, CAH 2009 -7.6%, MO 2007 -4.8% | true return near 0. The 30% "tax" on the spin-off value creates a false fall |
| Factor **and** dividend (counted twice) | DHR 2016 +28.6% (true +3.6%), DLX 2001 +14.2% (-3.3%), ETN 2001 +14.4% (+3.2%), CNP 2002 +13.1% (+6.1%), XRX 2017 +28.9% (+19.8%), ABT 2004 +7.6% (+2.8%) | false rise |
| Wrong size | JCI file 2007-07-02 -49.9%, EXPE 2011 -32.6%, RIG 2007 -14.1%: dividend not rescaled for a reverse split on the same day. VTR 2015-08-18 -23.6%: factor 0.8757 is upside down (it should be 1.142) | false fall. Corrected returns are +0.3%, +1.8%, -1.1% and -0.3% (`out/followup.txt`). That they land near 0 supports the diagnosis |

- Two large real distributions are also cut by the 30% rule: WY 2010 (-17.7%) and BKR 2017 (-14.2%).
- Whether 30% tax applies to a spin-off for this account is a tax question I did not check. US spin-offs are often tax-free (UNCONFIRMED).
- For PEAD this matters if the surprise is measured by the price move, or if a spin-off falls in the holding period. **Rule:** drop any event with a split factor or a dividend above 5% within the window, or repair these days by hand.

### F10. Extreme moves, bad bars, gaps (CONFIRMED)

| Year | Member days with a price move over 25% | over 45% | Zero volume | Open=High=Low=Close | Dividend over 8% |
|---|---|---|---|---|---|
| 2000 | 30 | 1 | 0 | 2 | 1 |
| 2001 | 19 | 1 | 0 | 2 | 5 |
| 2002 | 32 | 5 | 0 | 4 | 1 |
| 2003 | 7 | 0 | 2 | 13 | 0 |
| 2004 | 2 | 0 | 0 | 0 | 1 |
| 2005 | 3 | 0 | 0 | 0 | 0 |
| 2006 | 2 | 0 | 2 | 2 | 0 |
| 2007 | 4 | 1 | 0 | 0 | 5 |
| 2008 | 137 | 21 | 0 | 2 | 5 |
| 2009 | 87 | 7 | 0 | 0 | 1 |
| 2010 | 2 | 2 | 0 | 0 | 2 |
| 2011 | 3 | 1 | 0 | 0 | 2 |
| 2012 | 5 | 0 | 0 | 0 | 1 |
| 2013 | 5 | 1 | 1 | 1 | 0 |
| 2014 | 4 | 0 | 0 | 0 | 1 |
| 2015 | 5 | 0 | 0 | 2 | 0 |
| 2016 | 3 | 0 | 2 | 6 | 3 |
| 2017 | 5 | 0 | 2 | 1 | 2 |
| 2018 | 6 | 0 | 2 | 2 | 1 |
| 2019 | 10 | 1 | 2 | 2 | 1 |
| 2020 | 90 | 2 | 2 | 2 | 1 |

- Missing bars inside a series: 0. High/low inconsistent with open/close: 0. One bar with empty prices in the whole set.
- Most moves over 45% are in the 2002 and 2008-2009 crises and look real. The false ones are the spin-off days above.

### F11. Membership dates (CONFIRMED, good)
- 515 of 547 changes in Wikipedia's table for 2000-2020 match the change log within 3 days; 356 match exactly. 23 differ by 4-10 days and 9 were not matched, several of them because the ticker is written differently (`out/wiki.txt`).
- This is a check of 2007-2018 in practice. Wikipedia lists only 11 changes for 2000-2006, and upstream itself uses Wikipedia from 2019.
- Upstream says the dates of 689 changes before 2013 rest on the original list alone and may be off by a day or more. For PEAD this is harmless.
- `stocks.py` uses `start <= day < end`, as upstream defines it. I found no look-ahead in the membership mask.

### F12. Can the code reveal 2021+ stock data? (CONFIRMED by reading and running the development part)

| Where | Risk |
|---|---|
| `fetch_stocks.py:8` and `:11` | Requests bars to 2026-12 and saves the whole reply, including Yahoo's live price and 52-week fields. It writes into **the same folder** (`data/research/sp/raw`) with the same file names as the development download. `NEXT_ACTIONS.md` still tells the reader to run it. **Highest risk** |
| `stocks.py:52` | Prints up to 60 member moves over 45%, date and ticker included, with no date limit. Only **36** such events exist through 2020 in the development panel. On a file set that runs to 2026, up to about 24 lines from 2021+ would be printed. I did not look for that old output, so whether it was seen is UNCONFIRMED |
| `stocks.py:51` | Prints coverage to 2026. This shows no price |
| `round4.py` | Simulates over all dates in the panel, then reports only 2000-2014 and 2015-2020. `round4.json` has only those two segments (73 rows each) |
| `stocks.py`, choice of price file | Uses bars from the whole span, 2021+ included. Harmless on development files |
| Development files | All bars, dividends and splits stop at 2020-12-31. Two weak leaks remain. (a) Prices are rescaled by later splits: 62 of 443 members on 2020-12-31 have December 2020 closes that are not whole cents. (b) Presence in the panel shows survival to 2026 |

Consequence of (a): for those 62 names the price level is not the price a buyer paid. Whole-share sizing at USD 1,280, per-share fees and any price filter would be wrong for them.

`data/research/raw` in this worktree is empty and `sp/raw` held only development files when I read it.

### F13. Smaller points (CONFIRMED)
- `stocks.py` and `fetch_stocks.py` open `intervals.csv` without an encoding. On this PC that fails (`cp950` UnicodeDecodeError). Set `PYTHONUTF8=1` or add `encoding='utf8'`.
- `stocks.py` never lists the member rows it drops. It prints only a percentage.
- `fetch_dev.py`: after five connection errors a symbol gets neither a file nor an entry in `missing.json`, and the last line does not say so. It did not happen in this run (0 symbols unaccounted for).
- Yahoo coverage seems to shrink with time, as histories go when a company is bought or renamed (UNCONFIRMED in general). Keep the present files and record their checksums. AES, EA, AVB and IPG already return nothing.

## 4. What this means for PEAD

- **2000-2014:** half the members are missing or wrong. Treat any result as exploratory only.
- **2015-2020:** 73-87% covered, bias about +0.9 points a year on a fair basis. Usable for a first look, with the bias stated next to the result.
- An apparent edge smaller than about 3 points a year in 2000-2014, or 1 point a year in 2015-2020, cannot be told apart from missing companies.
- A clean test needs prices that include delisted stocks, with delisting returns. Free Yahoo data cannot give this.

## 5. Suggested order of repair

1. Remove or rename `fetch_stocks.py`'s output folder, cut the print in `stocks.py:52` at 2020-12-31, and fix the command in `NEXT_ACTIONS.md`.
2. Request the 17 symbols in F2 with `fetch_dev.py`.
3. Take links from the change log, **except** ASD -> TT, TMPW -> MNST and WLP -> ELV before 2004-12-01. Add the 13 spans in F1 as exclusions **by date span**, not by symbol. Then check every linked file: first bar before the span starts, and a volume spike on the joining day.
4. Point the freed companies at their real files: ACE->CB, TYC->JCI, IR->TT (to 2020-03-02), PX->LIN, GPS->GAP.
5. Repair or exclude the spin-off days in F9.
6. Add the published equal-weight index (or the RSP fund) as a second benchmark. It has no survivor bias.
7. Print the list of dropped members every time the panel is built.

## 6. Not checked

- Whether Yahoo has the symbols in F2 (I may not call Yahoo).
- Identity of 254 used spans that my volume test cannot reach (members since before 2000 that never left, renames and spin-offs). I read that list by eye and used file fingerprints for the doubtful ones. More errors of the F1 kind are possible.
- Prices against a second vendor. Yahoo closes were tested only for internal consistency.
- Exact equal-weight index returns from S&P for each year.
- The old Round 4 data set and its printed output.
- Taxes on spin-offs.
- The PEAD code being written at the same time (`research/experiments/pead`, empty when I looked).

## 7. Outside sources used

Public pages fetched once each on 2026-12-28, with no project details sent: raw.githubusercontent.com (`fja05680/sp500`: README, change log, intervals), en.wikipedia.org (two list pages), chartrow.com, ftportfolios.com, curvo.eu, wealthmanagement.com, spglobal.com (blocked). The GitHub files are the source of the project's own membership list; Agent A owns dataset mirrors, so the lead should know I fetched them. No request went to Yahoo or sec.gov.

The chartrow page and some search results also showed yearly returns of the equal-weight fund and index after 2020. These are index-level figures and I did not use them. I saw no single-stock price or return for 2021 or later.

## 8. Files

- Scripts: `research/agents/B2_universe/scripts/` (`replica.py`, `entity.py`, `inherit.py`, `finger.py`, `reuse.py`, `ident.py`, `surv.py`, `ew.py`, `dq.py`, `spin.py`, `extra.py`, `contam.py`, `wiki.py`, `delist_toy.py`, `followup.py`). Run with `PYTHONUTF8=1`.
- Printed results: `research/agents/B2_universe/out/`.
- Panel and downloaded reference pages: `data/research/agents/B2_universe/`.
