# 01 Data Feasibility & Data Gate Report (2026-12-29)

**Data Gate Verdict: PASS — Sufficient for preregistered Discovery (2005-2014) and Validation (2015-2020).**
The 2021+ stock holdout remains closed and no 2021+ single-stock price has been downloaded or loaded. No QQQ/TQQQ/SQQQ or Nasdaq-100 product exists in the frozen dataset.

## 1. Frozen Dataset Summary (`data/research/frozen/`)
26 files, every file listed with exact SHA-256 in `data/research/frozen/checksums.txt` and `research/RESEARCH_PLAN.md` Section 12.

| Component | Source & Pipeline | Independent Verification | Key Numbers |
|---|---|---|---|
| Daily prices (`bars_2004..2020.parquet`) | Hugging Face `mito0o852/OHLCV-1m` (licence unclear, accepted by user; kept git-ignored) -> `panel` (P2) -> `panel2` (R2 + R3 under Readings 28-30, 36-37) | T2 audit + T3 verification (`T3_panel/verify.py`, exit 0); `check.py cells`/`tables`, `judge.py`; `test_r2.py` 35 passed, `ruff` clean | 32,767,544 rows; 6,391,017 changed cells (0 unlisted, 0 `adj` mismatches, 0 `cik_periods` gaps); 41/41 certain T2 repairs applied; 0 Kind K survivor-only spin-offs; `max_d = 2020-12-31`, `banned_rows = 0`; `changes.parquet` & `excluded.parquet` deterministically sorted |
| Events & entities (`events`, `securities`, `delist`, `companies`) | SEC EDGAR `submissions.zip` / `filings.parquet` + `panel2/cik_periods.parquet` + Reading 33 (`N-54A`/`N-54C` BDCs -> `fund`) via `P5_export` (P6) | Q5 verification (`Q5_export/verify_q5.py`, exit 0); `summary.py` exit 0; two consecutive builds identical SHA-256; `test_export.py` 46 passed, `ruff` clean | `events`: 312,253 rows (9,027 companies, 9,800 securities; 288,434 `common`, 2,380 `fund`, 5,541 `partnership`, 2,034 `canadian`, 249 `adr`, 11,248 `no_sid`, 364 `wrong_company`); `securities`: 52,269 (12,473 `common`, 109 `fund`); `delist`: 8,295 (`takeover` 6,648, `cause` 1,101, `bankruptcy` 415, `unknown` 131); 0 foreign symbols on `b`; 0 missing common endings before `2020-12-14`; 0 bars after `last_day` |
| Press releases & EPS (`eps.parquet`) | Rebuilt `press_list.csv` directly from `frozen/events.parquet` (`pead_candidates.py`, Readings 2/3/5, D1 `dv > 0`, top-quarter `SHARE = 0.75` including period ends, Reading 40); fetched via `sec_press.py` (retry recovered HTTP 502 `0001193125-07-229741`, plus 3 filings flagged by E before any calculation: `0001283699-14-000020`, `0001283699-14-000033`, `0001397187-14-000076`); parsed by locked P1 parser (`pead_eps.py`, SHA `25dfbee...`) | P1 sealed sample accuracy (Reading 1): 98.3% vs SEC data (353), 96.0% vs manual reading (101) — above 95% gate | Cross-check vs old P3 table (294,836 shared): `r_diff = 3`, `b_diff = 53` (holiday eves / Hurricane Sandy fixed by XNYS calendar); 77,676 eligible events, 19,482 queued + 3 = 19,485 (100% fetched); 24,073 filings parsed, 0 errors, **21,676 readable (`table:`)**, 1,857 `none`, 291 `text`, 249 `net_income` |
| Costs & macro (`spread.csv`, `factors.parquet`, `irx.json`, `spy.json`) | P4 calibrated spreads (Reading 17-18), Kenneth French daily factors, Yahoo `^IRX` & `SPY` dividends cut at `2020-12-31` | `G_referee/precheck.py` exit 0 (`irx.json` starts `1970-01-02`, all 9 row-count checks `0`) | All 4 files checksummed in `frozen/checksums.txt` |

## 2. Coverage by Year (2004-2020)
| Year | Common undropped filings (`events.parquet`) | Eligible events (`pead_candidates.py`, `close >= 5`, `mdv >= 10M`, `traded >= 55/60`) |
|---|---|---|
| 2004 | 18,946 | 851 (from 2004-08-23 Item 2.02) |
| 2005 | 20,335 | 3,608 |
| 2006 | 19,795 | 4,169 |
| 2007 | 19,216 | 4,709 |
| 2008 | 18,724 | 4,711 |
| 2009 | 17,143 | 3,799 |
| 2010 | 16,601 | 4,130 |
| 2011 | 16,106 | 4,443 |
| 2012 | 15,843 | 4,289 |
| 2013 | 15,623 | 4,592 |
| 2014 | 16,041 | 5,220 |
| 2015 | 16,263 | 5,426 |
| 2016 | 15,777 | 5,210 |
| 2017 | 15,502 | 5,440 |
| 2018 | 15,461 | 5,796 |
| 2019 | 15,267 | 5,587 |
| 2020 | 15,791 | 5,696 |
| **Total** | **288,434** | **77,676** |

## 3. Pre-Run Referee Gate (`G_referee/precheck.py`)
Exit code **0**:
- `ok`: `irx.json` starts on `1970-01-02` (< `2003-06-02`)
- **0** on all 9 data checks (D1-D9).

## 4. Program Agreement Pre-Check (Synthetic Data Only)
- Main program E (`research/experiments/pead/`): **259 passed** (`pytest research/tests`).
- Independent program F (`research/agents/F_replica/`): **258 passed**, `ruff` clean.
- Referee G: `s01` 100.00% identical across all 10 settings (`dt21 ~ 1e-14`), `third_count.py` exact match, `chain.sh` 4x exit 0 (`compare.py` 100.00% identical), D1/D2/D3 probes 0 differences, `section9.py` aligned on Reading 39 tests 2, 3, 4, 5, 6, 8, 11 (test 7 `fake_any` matched 836 vs 836 trades with 2 swapped placebo trades, $17.69 diff).

## 5. Known Limitations (Accepted Before Any Performance Run)
1. **Low power**: Standard error ~0.25-0.35% per trade; a true net edge of 0.3% would likely fail Discovery gates.
2. **Open spread (2008-2017)**: Small/mid-cap open spreads may be underestimated by 2.3x-3.4x; always report 1.5x, 2x, and break-even costs/size.
3. **Unlabelled spin-offs (Reading 37)**: T2's 65 survivor-only Kind K rows were excluded to prevent survivorship bias; unlabelled spin-offs remain as price falls.
4. **Flag bit 4 (`OPEN_BAD`)**: Replaced opening prices use later intraday prints of the same session; Discovery/Validation reports must state how many executed trades use one.
5. **Accepted data gaps (Readings 27, 34)**: NYSE symbols D-F on 2012-08-01; OTC moves; 27 thin common series ending 2020-12-14+ without a filing (incl. GOOGL).
6. **SEC filing timestamps**: Exchange/SEC incorporation and SIC codes are as-of today; acceptance times are from EDGAR filing headers.
7. **Data licence**: Hugging Face `mito0o852/OHLCV-1m` has an unclear licence; raw/derived prices stay strictly git-ignored and are never redistributed.
