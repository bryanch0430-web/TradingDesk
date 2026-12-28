# P3: table of earnings events and table of series ends

Run date 2026-12-28. Code in this folder, data in `data/research/agents/P3_events/`. Commands run in this folder with
`.venv/Scripts/python.exe`. Figures without a named source come from `checks.py`.

**No price or return after an event was computed.** After the base session the module reads only facts that are not prices:
whether a bar exists at R, whether an opening price exists at entry, the dates on which series end, and the dates of later
filings. `checks.py` prints one price range, SPY and IBM in 2004, because the task asks for it.

## 1. Result
- `events.parquet`: 325,595 filings, each with its first drop reason. Kept: **218,737** events of domestic common stock
  (8,395 companies, 8,709 securities), and as separate sets 652 of ADRs and 216 of Canadian stocks.
- 86,219 of the kept events have a mean dollar volume of USD 10 million a day and 55 traded days in the 60 sessions up to the base.
- `delist.parquet`: 27,343 series that end before 2020-12-15. 8,322 are domestic common stock; 2,845 of these did not really end
  (gaps, renames, another class), 5,477 did.

## 2. Needs attention first
1. **P2 was still publishing.** I saw four different complete versions of `symbol_chain.parquet` in one evening, with changing `sid`
   numbers. This run uses SHA-256 `3e2092a0acde7555...` (copy: `symbol_chain_used.parquet`). Between the last versions the number of kept events moved
   by fewer than 20. If P2's file has another checksum, rerun section 7 (about three minutes). Join on `sid` only with the same version.
2. **The vendor changes the spelling of share classes.** CMCS.A is written CMCSA from 2017-10-19 to 2017-11-03 (symbols with a dot fall from 723
   to 380 a day), partly on 2020-04-29/30, and from 2020-12-15 on. P2's latest chain joins the ids, but **the raw price files still need
   both spellings**. A lookup by the chain's symbol alone finds no bar for Comcast on those days. `series_bars.parquet` lists which
   spelling holds which days. GOOGL has no rows at all in the 2017 window and after 2020-12-14; its id is still cut in P2's chain and joined
   here as `series_id`.
3. **The present-day security master puts strangers under a company.** CDL and RCD (funds, by general knowledge) stand under Reading and
   Ready Capital, NRC beside NRCI, ARNC and HWM as preferred stock of Howmet. 281 pairs of stretches share one master number on the
   same days (some are real classes, such as GOOG and GOOGL). My rules in section 4 deal with those that touched events.
4. **"Domestic Common Stock" in the master is not nationality.** Potash, Open Text, Alcan, Cognos and Shire are in the main set. If "not
   Canadian" is meant literally, a country rule is needed. I did not build one.
5. **Partnerships are "common stock" in the master.** 4,251 kept events of 148 companies carry `partnership = True`, by the company's present
   name. Names such as "Partners LLC" are not caught. Funds were not looked for.
6. **Dow Chemical (47 events) and Aztar are lost** because their symbol has no row in the master, with 123 smaller names, mostly small companies
   and royalty trusts. 84 of these events trade USD 10 million a day or more. They are marked `2_symbol_without_master_row`.

## 3. Removals by step and year (main set, first failed rule)
Before these steps: 3,042 filings of the seven test filers, 31,041 without a listed common stock, 2,760 without a master row (125 companies).

| drop_reason | 2004 | 2005 | 2006 | 2007 | 2008 | 2009 | 2010 | 2011 | 2012 | 2013 | 2014 | 2015 | 2016 | 2017 | 2018 | 2019 | 2020 | all |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 2_other_exchange | 2 | 7 | 9 | 10 | 10 | 12 | 12 | 12 | 12 | 12 | 12 | 11 | 8 | 8 | 8 | 8 | 8 | 161 |
| 3_repeat_45d | 780 | 3165 | 2703 | 2362 | 2401 | 1921 | 1602 | 1460 | 1542 | 1499 | 1544 | 1508 | 1374 | 1410 | 1367 | 1215 | 1875 | 29728 |
| 4_report_after_acceptance | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 1 | 0 | 0 | 0 | 1 | 1 | 0 | 0 | 0 | 3 |
| 4_stale | 1056 | 3459 | 3195 | 2908 | 2553 | 2137 | 1811 | 1606 | 1458 | 1261 | 1142 | 1049 | 928 | 842 | 756 | 726 | 805 | 27692 |
| 5_entry_after_2020 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 2 | 2 |
| 5_no_bar_at_base | 66 | 335 | 263 | 258 | 297 | 336 | 237 | 201 | 224 | 149 | 154 | 176 | 176 | 115 | 104 | 112 | 64 | 3267 |
| 5_no_bar_at_entry | 27 | 95 | 97 | 77 | 139 | 131 | 98 | 96 | 93 | 73 | 72 | 83 | 76 | 55 | 48 | 61 | 35 | 1356 |
| 5_no_bar_at_reaction | 27 | 108 | 108 | 114 | 131 | 144 | 105 | 85 | 97 | 68 | 61 | 80 | 66 | 63 | 47 | 41 | 37 | 1382 |
| 5_no_symbol_in_price_files | 142 | 457 | 409 | 402 | 368 | 367 | 357 | 287 | 268 | 277 | 246 | 224 | 196 | 175 | 150 | 147 | 176 | 4648 |
| 5_repeat_other_cik_45d | 1 | 4 | 1 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 2 | 0 | 1 | 0 | 0 | 9 |
| 5_symbol_of_another_filer | 3 | 24 | 24 | 25 | 24 | 26 | 41 | 49 | 38 | 33 | 25 | 26 | 24 | 25 | 29 | 37 | 37 | 490 |
| 5_symbol_unproven | 0 | 0 | 3 | 10 | 4 | 8 | 8 | 10 | 5 | 7 | 3 | 1 | 1 | 7 | 9 | 15 | 12 | 103 |
| 9_kept | 3575 | 13301 | 13605 | 13702 | 13488 | 12840 | 13002 | 12994 | 12874 | 13145 | 13736 | 14043 | 13832 | 13698 | 13747 | 13654 | 13501 | 218737 |

Loss through missing bars or symbols (step 5), of events that passed steps 1 to 4: 3.3% for companies that still had prices after 2020-12-15,
7.3% for those gone by then, 12.2% for 5,405 events without such a date. So **the loss is about twice as large among dead companies**. Most of it has no
symbol in the files (4,648; for only 11 the symbol of the filing was alive that day). Whether these traded over the counter was not checked one by one.
Among events with a known volume of USD 10 million a day, step 5 removes 331. 288 of them belong to a second filer whose symbol is better proven for
another one: mostly subsidiaries (Pacific Gas & Electric beside PG&E), some wrong tickers in the SEC-side table (ServisFirst with
the symbols of Agilent and NetSuite). I read that list; I saw no main filer of a liquid stock on it except Protective Insurance (6).

## 4. Rules as built
| Step | Rule |
|---|---|
| Time | Acceptance from the filing header (UTC), converted to New York. Two kept events have no header time and use the SEC zip time |
| Session class | Before 09:30:00 before open; from 09:30:00 in session; from 16:00:00 (13:00:00 on half days) after close; a day without session is its own class |
| R | First session whose close is later than the acceptance. Accepted at 16:00:00 exactly: next session |
| Report date | More than one session before the acceptance: `4_stale`. After it: dropped, except evening filings dated and filed on the next session (`next_day_date`, 931 kept) |
| Base | Report date in the same session step: last close before the acceptance. One session earlier: last close before the report date. `base_d0_date` is always the close before the report date |
| Entry | Session after R |
| First news | Any 8-K with Item 2.02 of the same SEC number in the 45 calendar days before, day 45 included, kept or not (29,728 removed). Counting only kept ones would remove 27,335 (`repeat_greedy`) |
| Symbol | Best evidence wins: ticker observed that day (weight 20); filer seen with this security on another day; filer's history in the master; master alone |
| Share class | Highest mean dollar volume over 60 sessions ending at base, among symbols that differ by a class letter only (A, B, C, K, L) |
| `5_symbol_unproven` | The filer's observed ticker is another one and only the master's present lists tie it to the symbol. 103 dropped, some of them right (HNGR, KRI) |
| `5_symbol_of_another_filer` | Another filer has better evidence for the same security near that date |

## 5. Checks
- Early 2004: SPY and IBM have 252 bars each. Closing prices: SPY 106.82 to 121.29, IBM 82.23 to 100.19. Normal for that year.
- Calendar against SPY bars: 4,280 of 4,280 sessions 2004-2020, none missing, none extra.
- Nine ordering rules (`validate.py`): 0 violations.
- Special clock cases, main set before drops (`validate.py`): 5 at 09:30:00, 2 at 16:00:00, 22 on half days after 13:00, 428 on days without a session.
- Second mapping without P2's links and without the master (`crosscheck.py`): the symbol differs in 811 of 279,668 events (0.3%), 595 of
  them kept, mostly share classes and renames. Both mappings use the same SEC-side ticker table, so this is not a fully independent check.
- 43 tests pass, `ruff check` is clean.
- Six announcements that I know from memory (Apple 2012-01-24, JPMorgan 2012-07-13, IBM 2008-10-08, Lehman 2008-09-10, GE 2008-04-11,
  Netflix 2011-10-24) have the expected time class and dates.

## 6. Series ends (domestic common stock)
| reason | 2004 | 2005 | 2006 | 2007 | 2008 | 2009 | 2010 | 2011 | 2012 | 2013 | 2014 | 2015 | 2016 | 2017 | 2018 | 2019 | 2020 | All |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| acquisition | 53 | 61 | 102 | 186 | 143 | 102 | 171 | 180 | 168 | 168 | 151 | 189 | 219 | 211 | 185 | 186 | 115 | 2590 |
| acquisition_docs | 199 | 190 | 191 | 188 | 102 | 56 | 52 | 29 | 12 | 16 | 14 | 19 | 17 | 19 | 15 | 14 | 8 | 1141 |
| bankruptcy | 16 | 21 | 11 | 13 | 35 | 71 | 25 | 22 | 20 | 17 | 14 | 23 | 31 | 18 | 11 | 25 | 51 | 424 |
| delisting_notice | 24 | 84 | 56 | 73 | 108 | 120 | 75 | 70 | 59 | 37 | 27 | 45 | 56 | 45 | 43 | 44 | 27 | 993 |
| form_25_15 | 22 | 13 | 11 | 8 | 5 | 9 | 1 | 0 | 4 | 3 | 0 | 1 | 0 | 1 | 1 | 3 | 0 | 82 |
| no_company_number | 9 | 3 | 9 | 12 | 19 | 9 | 9 | 2 | 3 | 4 | 4 | 7 | 4 | 1 | 1 | 0 | 0 | 96 |
| not_ended_class_ended | 3 | 4 | 4 | 2 | 2 | 5 | 3 | 3 | 1 | 1 | 2 | 4 | 1 | 1 | 1 | 2 | 3 | 42 |
| not_ended_gap | 160 | 112 | 121 | 120 | 166 | 199 | 132 | 117 | 107 | 118 | 143 | 216 | 233 | 207 | 175 | 216 | 140 | 2682 |
| not_ended_renamed | 13 | 5 | 0 | 1 | 7 | 6 | 2 | 4 | 4 | 9 | 4 | 4 | 10 | 6 | 17 | 17 | 12 | 121 |
| unknown | 45 | 9 | 11 | 15 | 9 | 8 | 4 | 10 | 15 | 4 | 2 | 3 | 3 | 4 | 3 | 3 | 3 | 151 |
| All | 544 | 502 | 516 | 618 | 596 | 585 | 474 | 437 | 393 | 377 | 361 | 511 | 574 | 513 | 452 | 510 | 359 | 8322 |

- Reason = first match among filings 120 days before to 30 days after the last day. Two changes to the lead's list:
  - `acquisition_docs`: merger proxy, tender offer or going-private filing within 365 days before, or Form 425 with a Form 25 or 15. 1,141 series.
  - Item 2.01 or 5.01 alone, beside a delisting notice and without merger papers, counts as notice, unless both came on one day, 0 to 4 days after the
    last trade. The simple rule paid 97 series in full, for example TOUSA and Tronox, which failed.
- `gap`: same company and symbol trade again within 180 days. Mostly thin stocks.
- **Known cases: 51 of 53 agree, but this is not an independent score.** The cases were written from memory before looking. The first complete run
  gave 45. I changed three rules after seeing the misses (180-day limit; a bankruptcy is an end even if the symbol trades later; a
  takeover is an end even if another class is listed). Left: Northwest (no Item 1.03 in the window) and Hertz (bankruptcy more than
  120 days before the last day). Both get the haircut anyway.
- Proposed payoff for the 5,407 series with events: 1.00 for 4,068 (3,343 takeovers, 725 not really ended), 0.70 for 452 (NYSE, AMEX), 0.45
  for 887 (Nasdaq). The 30% and 55% come from the task text; I did not open the papers. For a stock that goes on trading over the counter
  (Super Micro, 2018) the cut is harsh. `payoff_high` cuts only bankruptcies and notices.
- 773 kept events have the end of the series within 31 calendar days after entry: 607 takeovers, 110 notices, 46 bankruptcies, 10 other. At USD 10
  million a day: 286, of which 280 takeovers and 5 bankruptcies.

## 7. Files and commands
`scan_items.py 0..3`, `scan_items.py join`, `events.py [fallback]`, `delist.py`, `known_cases.py`, `validate.py`, `crosscheck.py`, `checks.py`,
`-m pytest -p no:cacheprovider --rootdir . .` in this order. `scan_items.py` need not be repeated.

- `events.parquet`: event_id (cik_accession), cik, accession, stock_set (main, adr, canadian), symbol (chain spelling), sid (P2), series_id, partnership,
  accepted_utc, accepted_ny, session, report_date, lag, base_date, base_d0_date, r_date, entry_date (empty if in 2021), dv60 (mean dollar volume, missing days
  count as 0), n60, evidence columns, one flag per rule, drop_reason ('' = kept), keep.
- `series_map.parquet`: sid (= series_id), sid_p2, symbol, first_d, last_d, facts. `series_bars.parquet`: sid (= series_id), symbol as written in the price
  files, s0 and s1 (positions in `cal.days()`).
- `delist.parquet`: one row per series_id: sid, symbol, cik, category, exchange, first_day, last_day, n_events, reason, end_type, next_series_id, resumes_on,
  days from the last day to each kind of filing (d_103 and so on), payoff, payoff_high, window_cut (filing window passes 2020-12-31).

## 8. Known problems
- **Companies that announce first and file later.** A morning press release with an 8-K after the close puts the news inside the base price. After-close
  filings by companies that usually file before the open: 11.6% (2004), 5.0% (2011), 3.5% (2020) (`validate.py`). `base_d0_date` avoids it, but differs from
  `base_date` in 47.1% of kept events, because it adds a day to after-close events.
- **The 45-day rule keeps previews and drops full reports.** For 39.0% of the removed repeats a 10-Q or 10-K lies within 10 days while the event before
  was further from it (example: Netflix 2011-10-24). 6.9% to 12.8% of kept events a year are followed by another Item 2.02 within 45 days (`validate.py`).
- The exchange is the present or last one, not that of the day: 414 kept events carry TXSE, 57 NYSEARCA, 43 BATS. It also sets the haircut.
- Mappings are weaker early: evidence rank below 6 for 10.6% of kept events in 2004, 6.5% in 2005, 1.1% in 2006, at most 0.6% later.
- 1.8% to 5.8% of kept events a year have fewer than 55 traded days in the window.
- Liberty Media 2004-2006: its liquid class had the symbol L; six events are put on the small class LMC.B.
- Not checked: country of the company, funds, and most single mappings (I read lists of the odd ones).

## 9. Disclosures
- Of P2's folder only `symbol_chain.parquet` was opened; I listed file names there. The security master of A3 was not opened.
- I read the lead's `research/RESEARCH_PLAN.md` (definitions), decisions log and `hf_symbol_fix.py` after most of this module was built.
- `events_joined.parquet` holds last-price DATES up to 2026. They were used only to tell dead from living companies. No price of 2021 or later was seen.
- Symbol and ending rules were tuned by looking at names, dates and filing types of mismatches, never at prices or returns.
