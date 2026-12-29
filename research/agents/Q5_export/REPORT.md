# Q5: independent verification of frozen tables on `panel2` (2026-12-29)

**Verdict: USABLE.** Every format invariant, date bound, Nasdaq-100 ban, `delist.parquet` completeness rule, Reading 33 BDC rule, `cik_periods.parquet` join (`DWDP` = `1666700`), and deterministic two-build checksum equality passed with zero critical or material defects.

## Verification Summary (`verify_q5.py`, exit 0; `P5_export/summary.py`, exit 0)
| Check | Result |
|---|---|
| Counts | `events` 312,253 (9,027 companies, 9,800 securities; 288,434 `common`, 2,380 `fund`, 5,541 `partnership`, 2,034 `canadian`, 249 `adr`, 2,003 `other`, 11,248 `no_sid`, 364 `wrong_company`); `securities` 52,269 (12,473 `common`, 109 `fund`); `delist` 8,295 (`takeover` 6,648, `cause` 1,101, `bankruptcy` 415, `unknown` 131); `companies` 11,099 (92 without SIC) |
| Symbol match on base day `b` | 296,107 bars on `b`, **0 under another symbol** (`summary.py`) |
| `delist.parquet` completeness | `bars_after_last_day = 0`, `last_day_neq_last_bar = 0`, `missing_common_before_2020_12_14 = 0` |
| Reading 33 BDCs (`N-54A` / `N-54C`) | 233 SEC `N-54A` filers; 64 in `events.parquet` (2,655 rows: 2,304 `fund`, 246 `other`, 105 `common` before election or after `N-54C` withdrawal); 86 BDC securities marked `fund` |
| `DWDP` (`cik_periods.parquet` spot check) | All 9 `DWDP` filings from 2017-10-26 to 2019-05-02 correctly assigned to DowDuPont CIK `1666700` |
| Top 300 non-other liquid stocks | 2006: 280 common / 13 adr / 7 canadian; 2012: 275 / 17 / 8; 2018: 283 / 15 / 2 |
| Funds/warrants/units/preferreds marked `common` | **0** (`summary.py`) |
| 20 random common events (seed `20261229`) | 20/20 match their exact SEC legal company name |
| Hard rules | `bars max_d = 2020-12-31`, `events` max filing/acceptance `< 2021-01-01`, `delist` max `<= 2020-12-31`, `banned_rows = 0` |
| Deterministic rebuild | Two consecutive `P5_export/build.py` runs produced **identical** `checksums.txt` across all 21 exported files (`True`) |
| Tests & lint | `pytest test_export.py`: 46 passed; `ruff check .`: clean |

## Exported Checksums (`frozen/`)
- `events.parquet`: `cf0711d93b63e6e6351eaa99aef1e1253f6563b5ece9b6a25300509277872ed8`
- `securities.parquet`: `b273429dbea1d603dca974ecbc511009cdb0ea4f6988beee1261b84afdcc7289`
- `delist.parquet`: `1685055fa318ab9a9c1b8449fb1e8e97d0f71fffda3944ba9f425a3cbbb57a0f`
- `companies.parquet`: `e5ab1c9a19cd5b7ab221c79b7b9a308d64a7812c286d97e0287020ec8780d2b6`
