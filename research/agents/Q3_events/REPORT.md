# Check of module P3 (earnings events and series ends)

Checker's report, 2026-12-28. Code in this folder, data in `data/research/agents/Q3_events/`. Every figure names the script that prints it;
run them here with `.venv/Scripts/python.exe -B <script>`. Nothing in P3's folders was changed. **No price or return after an event was computed**:
prices were read only at or before the base session; later sessions were read as "a bar exists" or as a date.

## 1. Verdict: usable with fixes
- **The dates are right.** My own table gives the same acceptance time, R and entry for all 325,595 filings. Entry is always after acceptance and the
  close of R is always after acceptance: 0 violations. No look-ahead was found in the dates.
- **The table cannot be joined to the published panel by `sid`.** P2 renumbered the securities after P3 ran. A raw join puts thousands of events on
  another company. P3's report warned of this; it has now happened.
- The rest are small losses, some wrong companies in unimportant corners, and format differences to the lead's `adapter.py`.

Files checked (SHA-256, first 16): events `d8db871558bd2382`, delist `5d07e553b8457bd9`, chain used by P3 `3e2092a0acde7555`. P2's files:
`symbol_chain_final.parquet` `29589bdce2e69a6a`, panel `symbol_chain.parquet` `22017f5b91e28558`, bars written 22:30:36 to 22:31:22 (`bars_2004` `c701556f2af08f09`, `bars_2012`
`5b130708a6b3b470`). The panel was rewritten twice while I worked. `join_panel`, `volume`, `loss`, `join_delist`, `near_end`, `strangers`, `kinds` and `country` were run again on the
22:31 version and gave the same figures; `holes` and `lost` read the raw price files. If the panel is written again, run them once more.

"Eligible" below means the plan's rule recomputed by me: main set, median dollar volume of 60 sessions >= USD 10 million, >= 55 traded days, close >= USD 5.

## 2. Independent numbers
| What | P3 | Mine | How | Script |
|---|---|---|---|---|
| 8-K filings with Item 2.02 | 325,595 | 325,595 | own query on filings.parquet | claims |
| Acceptance (UTC, New York), report date, R, entry | - | 0 differ of 325,595 | asof joins on exchange_calendars | own_events, diff_dates |
| Base session | - | 61 differ, 38 kept, 8 eligible | same | diff_dates, loss |
| The same with hand-written holiday, half-day and clock rules | - | base 61, R 0, entry 0 of 322,553 | loop per filing, no library calendar | slow, hand |
| Hand cases (12 strata plus Sandy / Good Friday, seed 20261228) | - | 61 of 63 agree | table in `hand60.csv` | hand |
| Stale filings (without test filers) | 37,580 | 37,580 | own distance | flags |
| Repeats within 45 days, 8-K only | 35,714 | 35,714, 0 differ | own look-back | flags |
| Repeats when 8-K/A count (plan, reading 4) | - | 35,935 | same | flags |
| Kept, main set | 218,737 | 218,737 | count | claims |
| Mean volume >= 10m and 55 days | 86,219 | 86,219 | own volume from the panel, same within 0.1% for 219,343 of 219,605 | volume |
| Median volume rule; with close >= 5; without partnerships | not given | 80,626; 79,402; 78,517 | own calculation | volume |
| Domestic series ends | 8,322 (5,477 ended) | same rows; same last day in the panel for 8,321 | through the new chain | claims, join_delist |
| Reasons, 80 random cases | - | 70 same class, 71 same payoff class | filings read by eye, labels written before P3's were opened | delist80, judge80 |

Eligible events by year (volume): 2004 848, 2005 3,606, 2006 4,189, 2007 4,738, 2008 4,747, 2009 3,829, 2010 4,181, 2011 4,512, 2012 4,364, 2013 4,733,
2014 5,405, 2015 5,611, 2016 5,397, 2017 5,630, 2018 5,996, 2019 5,748, 2020 5,868.

## 3. Every date difference explained
Causes confirmed in P3's `timing.py` after my table was finished.
1. **59 of the 61 base differences**: accepted on a weekday without a session (Good Friday, 29 and 30 October 2012), report date the session before.
   No session lies after the report date, so the plan (distance 0) takes the last close before acceptance. P3 compares calendar dates
   (`safe < ad`) and takes the close before the report date. P3's choice is safer, but it is not the plan's text and its own `lag` says 0. 37 kept, 8 of them eligible. Example: PBCT 0001193125-19-111930, report date Thursday
   2019-04-18, accepted Good Friday 2019-04-19 09:14:14: P3 base 2019-04-17, plan 2019-04-18, R 2019-04-22 in both (loss). The lead's program derives b and R itself,
   so this column matters only if somebody uses P3's `base_date`.
2. **2 of the 61**: accepted at exactly 16:00:00. The plan asks for a close strictly before acceptance; P3 uses the close of the same second. 1 kept
   (ATRO 2015-11-10).
3. `lag`: 1,928 differ in coding only. P3 writes -1 for evening filings dated the next day (1,260 rows, 931 of them kept); the rest are very old report dates.
4. **3 events dropped that reading 2 keeps** (BRK.B 2016-02-26, LPSB 2012-10-26, TMST 2017-04-13): the report date after acceptance is not a session,
   so P3's test `lag == -1` fails.
5. SEC zip time against header time: 365 differ by 4 or 5 hours. P3 uses the header. The rush after 16:00 stands at the same New York minute in
   summer and winter, so the header is right (proofs).

## 4. Order proofs, all 325,595 rows in UTC (proofs)
0 violations of: dates are sessions; close(R) > acceptance; R is the first such session; entry = R + 1; open(entry) > acceptance; base < R; no kept R or
entry in 2021. close(base) = acceptance: 2 rows (the two above); close(base) > acceptance: 0. Acceptance to entry on kept rows: at least 17.5 hours, median
40.3, at most 137.5. Calendar against SPY bars: 4,280 sessions, none missing or extra, 36 half days.
Two kept events have no header time and use the SEC zip time (loss): AIG 0001104659-09-003850, stamped 2009-01-23 00:00:00, a placeholder that is read as before the open (not eligible),
and DGX 0001022079-19-000007, 2019-02-14 06:50:33, which looks genuine (eligible). The plan (line 151, reading 5) treats a missing header time as after the close, one session later.

## 5. Security numbers (critical)
`join_panel`: 44,557 of the 53,779 chain pieces have another `sid` in the panel, 255 are not found with the same dates.

| Main set | Kept | Eligible |
|---|---|---|
| Events | 218,737 | 79,402 |
| Need another number | 79,016 | 20,544 |

Joined by the raw `sid`, 17,309 main events hit **another company's symbol** and 61,707 hit nothing. Mapped through
`agents/P2_series/symbol_chain_final.parquet` (`sid0` = P3's sid, plus symbol and date) all 219,605 kept events are found, with a close at base for all and at R for all but
one illiquid event. 969 eligible events have no usable opening price at entry (`open_ok` empty): "no trade". The three eligible figures of this section are printed by `loss`.

`delist.parquet` has the same problem: 4,866 of its 8,322 domestic rows have another number (join_delist).

## 6. Series ends
- **100 domestic series end in the panel without a row in delist.parquet** (join_delist, `ends_missing.parquet`). P2 cut them afterwards. Most are renames, spin-offs
  or class changes, not failures: PBCT 2007, DISC.A 2008, MDRX 2008, GPRE 2008. 372 eligible events lie on them, 7 within 62 days before the cut: SLE 2012, PCS 2013 (2),
  ATK 2015, EXH 2015, WYN 2018, DVMT 2018 (near_end). By reading 10 an unexplained end is a loss of 30% or 55%.
- 2,845 rows are not real ends (gap 2,682, renamed 121, class_ended 42). The adapter reads only sid, last_day, reason and exchange, so it cannot tell.
- Random cases by group: acquisition 19 of 20, acquisition_docs 12 of 13, bankruptcy 13 of 13, delisting_notice 14 of 15, form_25_15 2 of 4, unknown 2 of 6, not ended 9 of 9
  have the right payoff class. Weighted by group size 94.8%.
- Disagreements: AANB and VIST (banks taken over, cut 55%); LBY 2009 (moved from NYSE to NYSE Amex, cut 30%); ALAN and FZN (removed or gone dark, paid in full);
  DNJR, DRJ, FFCO, RURL.C (renames or gaps called unknown); HOTJ (notice, not unknown; same cut).
- Read in the whole list (delist_pop, alive_after), judged from filings and general knowledge: MYCC 2017, DEXO 2013 and SPMD 2013 were mergers but count as
  bankruptcy because any Item 1.03 wins. My estimate by eye, not a count: roughly 30 of the 52 `form_25_15` series with events look like takeovers (Agere, NeighborCare) and are cut. Of 213
  "takeovers" that go on reporting, 46 show insider forms and a proxy later (alive_after); by eye perhaps 25 to 30 of them were not takeovers (Forest Oil 2014, STR Holdings 2015, Horizon Lines 2011).
- **Weight on the main test is small.** Eligible events whose series ends within 62 calendar days after entry: 548, of them 543 takeovers paid 1.00, 3 bankruptcies (NEW, LEH, PCX),
  1 notice (MXIM 2007, which relisted in 2008, so a cut of 55% is harsh), 1 unknown (the wrong N event below) (near_end). False cuts matter more for a
  benchmark of all stocks: they lower it.

## 7. Wrong company
8,939 filer-series pairs were compared by name and SEC number; I read the 99 whose names do not match and the 83 whose numbers do not (names).
Wrong: **18 main events, 1 eligible** (First Century Bancorp on Inco, N 2006-11), 62 ADR events (0 eligible), 34 Canadian events (6 eligible) (strangers).
Cause: private companies with public debt keep an old ticker (`carried_forward`, `carried_back`), and a carried ticker counts as evidence when nothing better is there.
Largest: Clear Channel on a Chilean brewer (33), ServiceMaster on Silvercorp (25), Avaya on Aviva (13), Trinity Capital on Reuters (9), Station Casinos on Stantec (9).
Second checks: Yahoo price level at the base date within 10% for 98.5% of 27,327 events, the rest being other companies' Yahoo files or spin-offs (yahoo_level); tickers in the filings' own document names
2019-2020 show no wrong company (doc_names).

## 8. Lost events and rules that differ from the plan
"Liquid" in this table: at least USD 10 million traded on the base day itself, because these events have no 60-day figure.

| Problem | Size | Script |
|---|---|---|
| 8-K/A not counted in the 45-day rule (reading 4) | 150 kept main events should go, 36 eligible | flags, loss |
| Fannie Mae and Freddie Mac dropped as `2_other_exchange` although on the NYSE until 2010: the exchange is today's | 46 liquid events | lost |
| No row in the master: Dow Chemical 47, San Juan Royalty 16, Aztar 7 and others | 102 liquid events | lost |
| Vendor hole on 2012-08-01: NYSE symbols from D to F have no bar | 38 events, 19 liquid (EXC, DVN, D, EPD, ECL) | holes |
| Liberty Media 2005-06 on the small class LMC.B instead of L | 5 events | volume |
| Share lost by missing bars or symbols: living companies 3.3%, gone ones 7.3%, unknown 12.2% (as P3 says) | 11,257 events | loss |
| Stale filings: 27,692 in the main set; 22.8% of kept plus stale in 2004, 5.6% in 2020. Not random over time | by design | flags |
| Partnerships flagged but kept | 885 eligible; by the legal name of the day 110 more (BX 46, KKR 29, CG 17) | kinds |
| Canadian companies in the main set (place of incorporation) | 329 eligible events, 22 companies | country |

## 9. Format against the lead's `adapter.py` (as of 22:07)
- No columns `form`, `filing_date`, `acceptance` (P3: `accepted_utc`). 8-K/A rows are absent, although the adapter's comment says they count for the 45-day rule.
- `category` is "Domestic Common Stock ..."; the adapter knows only "common" and "common stock". The loader would stop.
- `exchange`: NYSEMKT (68 eligible), TXSE (196), BATS (35), NYSEARCA (8) are unknown words: 307 eligible events (Dillard's, Cullen/Frost, Energy Transfer, CBOE) would drop out
  silently as "not on NYSE, AMEX, NASDAQ". TXSE is an exchange of today, not of the day.
- 160 kept main rows share an accession number (CCL/CUK, CMS, ESRT; 102 eligible). The loader stops on a duplicate.
- `reason` words of delist.parquet (acquisition, acquisition_docs, delisting_notice, form_25_15, no_company_number) are not the adapter's (takeover, bankruptcy, cause, unknown).

## 10. What to do, in this order
1. When P2 is final, rerun P3 on that chain (P3 says about three minutes) or map by `sid0`, symbol and date. Then assert: the symbol found at the base date equals the
   event's symbol for 100% of kept events. Freeze the chain checksum beside the table.
2. Export for the adapter: form, filing_date, acceptance, 8-K/A rows, one row per accession, category and exchange words, partnership rule, reason words; leave out the "not ended" rows.
3. Give the 100 missing series ends a reason (rename or spin-off: go on with the successor at full value).
4. Decide on 8-K/A, Fannie Mae / Freddie Mac, Dow Chemical, and refuse carried tickers when neither the name nor the SEC number of the series fits.
5. Optional: takeover before bankruptcy when merger papers and a Form 25 exist; form_25_15 with Item 2.01-type evidence as takeover.

## 11. Tests
`-m pytest -q -p no:cacheprovider --rootdir . test_q3.py`: 14 pass (both derivations on 10 synthetic cases, clock changes, holidays, amendments, names). `ruff check` clean, line length 110.
P3's own tests: 43 pass, its `ruff check` is clean.

## 12. Not checked, and disclosures
- Not checked: every single mapping (only those that looked odd), the content of the filings (whether Item 2.02 is really quarterly earnings), reasons of series
  outside the 80 cases one by one, earlier press releases, the ADR and Canadian sets beyond names.
- My labels for the 80 cases and the "wrong company" list rest on filing types, names and general knowledge; SmartPros on PED is uncertain.
- I read P3's REPORT.md, the plan and the lead's `sessions.py` and `signals.py` before I built my table, but not P3's code. So the reading of the rules is not fully blind.
- In P2's folders I listed the file names, read `symbol_chain_final.parquet` for the mapping of numbers, and searched `clean.py` for the meaning of `open_ok`.
- Also read: part of `V_data/REPORT.md`, `V_data/events_joined.parquet` (its last-price DATES run past 2020; used only to tell living from dead companies), and the lead's
  `adapter.py`, `loaders.py` and `market.py` for section 9.
- Yahoo files of the lead were read at base dates only; they end before 2021.
- No price of 2021 or later was seen. submissions.zip was read with a cut at 2020-12-31, except for addresses, which are today's.
- P3's folders: its tests were run without writing; no cache folder and no file newer than its REPORT.md is there.
- The median rule, the volume check and the panel joins use P2's panel, so an error of P2 in dollar volume would not show here.
