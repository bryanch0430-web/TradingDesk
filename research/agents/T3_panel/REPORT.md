# T3: independent verification of repaired `data/research/panel2` (2026-12-29)

**Verdict: USABLE.** Every critical and material defect identified by T2 (and the 3 two-times opening misprints caught in `sweep.py` after relaxing `O_MAX`) is repaired, verified by rule and cell-by-cell audit, with zero survivor-only Kind K spin-offs added, zero 2021+ rows, zero Nasdaq-100 rows, and deterministic ordering on `changes.parquet` and `excluded.parquet`.

## Verification Summary (`verify.py`, exit 0; `check.py`, `judge.py`)
| Check | Result |
|---|---|
| `check.py cells` | 32,767,989 -> 32,767,544 rows (-445: 362 test symbols, 83 no sound price); 6,391,017 changed cells, **0 unlisted**, **0 listed for nothing**, **0 `adj` mismatches**, 3,965/3,965 splits have a row that day, **0 days not covered by `cik_periods.parquet`** |
| 41 `certain` rows of T2's `repairs.csv` | **All 41 applied**: Kind A (2: `APRN`, `OCG`), Kind B (2: `AIG` 1.84, `PSTV` 15.17), Kind D (9: `AYE`, `EPP`, `JKJ`, `MGK`, `RTN`, `SDS`, `VT` 49.14, `VXF` 48.63, `XLI`), Kind E (15 false 16:00 prints + `WM.PRR 2008-09-26` = 1.00), Kind F (9 false splits removed: `BSC`, `PXF`, `BXDC`, `CFU`, `AWTM`, `BGI`, `SRRR`, `BELF.A`, `EGK`), Kind G (`AIV 2020-12-01` = 0.80762), Kind H (`DWDP` sid 1976 CIK `1666700` from `2017-09-01`), Kind I (`WBD` 7348 ends `2011-05-27`, `DISC.B` 52510 starts `2011-06-08` CIK `1437107`) |
| 54 `likely` rows | 18 Kind E `close_ok` applied (verified vs next session), 6 Kind F false splits set to 1 + `TG 2020-12-21` value day, 12 Kind G verified factors applied (`CINF` x2, `CTHR`, `TWI`, `JOSB`, `LPHI`, `BBD` x2, `CIG` x2 from SEC 20-F, `ITU` from SEC 20-F, `WIT`); A (2) and B (14) governed uniformly by Reading 36 |
| Kind K (65 survivor-only spin-offs, Reading 37) | **0 added as value days** |
| Kind J (value-day odd first print, Reading 37) | 33 value days adjusted uniformly; 14 of T2's 15 named rows match T2's `should_be` to 6 decimals (`BWXT 2015-07-01` retained `open_ok = 28.00` and factor `1.171607`) |
| Sweep check (`sweep.py`) | 368 moves: 362 news, **3 OPEN** (`BSC 2008-03-24`, `AIG 2008-09-16`, `OCG 2020-12-17` — all genuine), 3 unclear; 2x misprints `MHS 2004-02-12` (38.94), `AMG 2007-01-25` (112.70), `VXF 2008-09-19` (48.63) all repaired |
| Yahoo validation (`check.py tables`) | Gaps >= 5%: off by >5% dropped 215 -> 174 (>10%: 57 -> 40); 210 first prices judged misprints: 151 nearer, 59 farther (all 59 show the same print in Yahoo) |
| Q2 false opens (104) | 59 repaired within 5% of later price |
| `judge.py` closes | Liquid `A` 12/12 nearer, liquid `B` 3/3 nearer, liquid `C` 2/2 nearer, middle `H` 5/5 nearer (4 farther in liquid `H` are Yahoo-confirmed false 16:00 prints `FHN`, `HBAN`, `L`, `NKTR`) |
| Hard rules | `max_d = 2020-12-31`, `banned_rows = 0` (no QQQ/Nasdaq-100) |
| Determinism (T2 1.10) | `changes.parquet` out_of_order = 0; `excluded.parquet` out_of_order = 0 |
| Tests & lint | `pytest test_r2.py`: 35 passed; `ruff check research/agents/R2_panel`: clean |

## Key Checksums (`panel2/`)
- `bars_2004.parquet`: `5dc8064287848617a811b4fa72ef4b8298d526d81232c579e7c1940b6a3fcfd4`
- `bars_2010.parquet`: `9e0bcd9f862bdc0b424de6406638351d3fe44bf9f8446ebc09ae8b5301432651`
- `bars_2014.parquet`: `09bf6af54f3355b34d38d8f8a5625f7a8b164cf0f1df7899febd90b76fc75215`
- `bars_2020.parquet`: `696aa59e0d45d776e61ff4008b769362c9eb39e98bac3b063b5939e859c5e8eb`
- `splits.parquet`: `6b1e6af407deda8d817bc0e72bb34e82928898b92ee17e20103c9552832f3bda`
- `cik_periods.parquet`: `dda1155a6b2d13d281ae168169c7ae9179ceb93002a60e9bbbe7fc2d8e77e5d0`
- `changes.parquet`: `71cae62cceaa4e9da4f55d971d40f1c4e30ff42ac98227ec094782c1b088b583`
- `excluded.parquet`: `513c66f70cb7e475c340fa27866a9ff88d461939f52a69e83ddb078da2719319`
