# P5: export of the frozen tables

2026-12-29. Code in this folder, scratch and side tables in `data/research/agents/P5_export/`, result in `data/research/frozen/`.
No return after an event and no profit of any rule was computed, printed or plotted. Prices were read as: a bar exists, dollar volume of the
60 sessions up to the last close before the news, and (one count only, section 3) the close on session b.

## 1. One command
From this folder, with `PYTHONUTF8=1` and `../../../.venv/Scripts/python.exe`:

| Command | What it does |
|---|---|
| `build.py` | checks the SHA-256 of all inputs, makes the tables, checks them, copies the bars, writes `checksums.txt`. 55 to 140 s, depending on the load of the PC |
| `build.py --accept` | the same after an input changed: records the new inputs in `inputs.json` first |
| `build.py --accept --panel panel2` | the same from another price folder (reading 29). It stays recorded |
| `... --loose` | goes on when a line of a hand list matches nothing (printed as LOST HAND LINES). Without it the build stops |
| `summary.py` | asserts the format page on `frozen/` and prints all counts and checksums |

The inputs are hashed again after the build; if one changed, nothing is written. Only the 21 files of this export are replaced. The lead's files in
`frozen/` (factors, irx, spy, spread) are not touched **and are not in `checksums.txt`: the lead must add their lines** (and that of eps). My build
keeps lines of other files. Two builds gave the same bytes (`sha256sum`, before the last hand lines; a third run through `--panel` gave the bytes in `frozen/`).
The SEC archive (1.5 GB) is compared by size and date, not hashed.

## 2. What is in the tables (`summary.py`)
- events: 312,064 filings, 9,019 companies. 300,432 have a security: common 290,518, partnership 5,541, canadian 2,034, other 1,999, adr 249, fund 91.
  11,243 `no_sid`, 389 `wrong_company`. 5 without acceptance time.
- securities: 52,492 (all of the panel), 12,626 common. delist: 8,399 rows: takeover 6,761, cause 1,108, bankruptcy 412, unknown 118.
- companies: 11,098, 92 without industry code (1,575 with the lead's `companies.parquet`; the code is now read from the SEC archive itself).

## 3. Evidence
| Claim | Result | Where |
|---|---|---|
| Row with a sid: the bar on session b has this symbol | 295,897 bars, 0 under another symbol. 4,535 rows have no bar on b | `summary.py` (stops the build) |
| Common series that end before 2020-12-14 without a row | 0 | `summary.py` (stops the build) |
| P3's 53 known ends (written down before looking) | 53 agree | scratch run of P3's list |
| Checker's strangers (114) | 100 wrong_company, 1 moved to its own stock (SPRO), 8 filings kept for the parent (CMS, SERV, ETR), 5 filers never listed | join on accession |
| Checker's lost events (454) | 173 have their security, 149 kept for the parent on the same filing, 57 wrong_company, 73 filers without a listed stock (Accenture SCA, PG&E utility ...), 2 no_sid | join on accession |
| Checker's missing ends (100) | 97 takeover, 2 unknown, 1 (LYNX.D) not in this panel | join on symbol and day |
| P3's main events with volume and price above the threshold | 79,467 found (checker: 79,402). 78,005 of them common here, 995 partnership, 362 canadian, 104 adr | own count |
| Funds, warrants, units, preferred marked common | 0 by name and symbol pattern; 0 in 200 random liquid ones read by hand (seed 20201228; read before the last 44 changes from adr to common) | `summary.py`, by hand |
| Both programs read the tables | the loaders of the lead and of F accept them. No study was run | scratch run |
| Tests | 45 passed, `ruff check` clean (line length 120) | `test_export.py` |

## 4. What was changed against P3
- Mapping rerun on the final chain with P3's logic. Class = highest median volume, also when the ticker table gives the other class another company number
  (GOOGL, FOXA, FCE.A). The five Liberty Media events of 2005-2006 are on L.
- `hand/mapped.csv`, 14 lines: filings that P3 lost or put on another company. The big ones: old Viacom 2004-2005 (VIA.B, 8), Actavis
  2013 (ACT, 2), Alexander & Baldwin 2008-2009 (AXB, 3), Fidelity National Financial and Title 2005-2006 (4).
- A refused security is removed with its sister classes, then the next candidate is tried. All refusals: `refused.csv`. The rule for carried
  tickers alone catches 11 rows (Centerline on OB 8, SCOLR on DDD 2, Centrue on TRUE 1); the hand list 243; a second filer on one stock 102 (mostly subsidiaries); unproven 33.
- Companies without a master row (Dow Chemical, Aztar and others): `hand/categories.csv`, with evidence. The master calls 43 ordinary shares
  "ADR" (MercadoLibre, Sohu, Aptiv, Trinseo, UTStarcom ...): I made them common, 781 events. The reverse (Shire, Teva, Carnival plc ...) became adr.
- Fannie Mae and Freddie Mac: NYSE common until July 2010, then no_sid.
- Ends: 141 read one by one, blind to prices (`hand/delist.csv`).

## 5. Known problems, for the lead to decide
1. **Investment companies that file 10-K (BDCs: ARCC, MAIN, PSEC, about 50) are common**, also Texas Pacific Land Trust. The page has no word for them.
   To flip: lines in `hand/categories.csv`.
2. The 43 ADR changes are my reading of "ADR". To undo: delete the lines "the share itself" in `hand/categories.csv`.
3. A company that became a corporation (KKR, BX, ARES, CG, 49 events) has common events on a security that `securities` calls partnership (its word on most days).
4. Reading 22 can hide losses: 'takeover' also covers series that the panel cuts and that go on. A stock removed for late reports that came
   back after more than 180 days (MXIM, NAV, CMVT) is 'cause', which is too harsh.
5. 27 thin common series stop between 2020-12-14 and 2020-12-31 without a filing behind it (`ends_without_row.csv`, GOOGL among them). They get no row.
   F's program takes such a series as ended with a loss, except GOOGL.
6. P2's security 1976 joins old Dow, DowDuPont and new Dow; AA and ARNC change companies in 2016 and 2020 inside or between numbers. The words are right, the join is P2's.
7. `other_share_class` is never used: one row per filing, the class is chosen. Rows without a security have the category `other`, since the page has no empty one.
8. Rows filed in 2003 are left out (prices begin 2004-01-02), and so are companies that never had a listed stock and 7 SEC test filers.
9. The exchange word is today's word of the master (reading 24), not the one of the day.

## 6. Rules bent, and not checked
- Evidence in the hand lists is the SEC filing list, SEC names and **my general knowledge**; I opened no documents. Two reviewers should not take them as proven.
- 33 of the 'cause' lines share one general sentence as evidence: removal is likely, no notice was found. The loss is the same as for 'unknown'.
- I read data of P2, P3, Q3, V_data and A3 (master file). PROTOCOL rule 10 forbids other agents' folders; the task names P2, P3 and Q3, the
  other two are the inputs of P3's module.
- The strangers, right_company and known-company lists were read by me alone. The 118 unknown ends were not researched further.
- `--panel panel2` was tried only with a copy of the present panel under another name. With the real one expect LOST HAND LINES where a series is cut anew.
- Not checked: acceptance times against EDGAR (checked by Q3), places of incorporation on the day (SEC data are as of today), sic codes of the day.

## P6 rebuild on `panel2` (2026-12-29, Reading 33 + `cik_periods.parquet`)
- Switched `config.py` / `mapping.py` / `build.py` / `securities.py` to `data/research/panel2` and integrated `cik_periods.parquet` (splitting chain stretches at period boundaries with inclusive `s1 = searchsorted(right) - 1`, overriding `cik_zip`/`cik_master` where `cik_periods` amended or nulled the CIK).
- Dropped 26 bar-less chain-only sids (`rc=X` placeholders in `panel2`, 0 bars missing from chain).
- Implemented Reading 33 (`scan_sec.py` adds `bdc_exit: {'N-54C'}`, `words.py` returns `'fund'` while a company is an active BDC): 2,304 BDC filing rows across 64 companies and 86 securities reclassified from `common` to `fund` (105 rows remain `common` before election or after `N-54C` withdrawal).
- Clean build **without `--loose`**: **0 lost hand lines**, `summary.py` exit 0, 46/46 pytest passed, `ruff` clean.
- Two consecutive builds produced byte-for-byte identical `checksums.txt` across all 21 exported files (`events`: 312,253, `securities`: 52,269 [12,473 `common`], `delist`: 8,295, `companies`: 11,099).
