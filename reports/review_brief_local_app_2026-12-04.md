# Review brief: local status app (S3 API, patterns API, frontend) — 2026-12-04

You are asked to review the code below independently. Read the repo's `CLAUDE.md` first (sections 5 and 6 are the hard rules). Report findings ranked by severity, with `file:line`, a concrete failure scenario, and a suggested fix. Do not edit code. Do not run `patterns run`, anything under `scripts/`, or anything that connects to IBKR.

## What was built

- Repo: `C:\Users\Bryan\Documents\S3-event-research`, branch `main`, no remote.
- The app is read-only and local-only. It shows process status for two independent work lines:
  - **S3**, a pre-registered event study. Stage 1 is done; stages 2–4 are locked.
  - **patterns**, a daily watchlist tool that has been live since 2026-11-30.

| Commit | Content |
|---|---|
| `5d1c48e` | `s3/guard.py`: new `check_api_payload` output gate + `tests/test_guard_api_payload.py` |
| `dbf72ae` | `s3api/` (FastAPI, 127.0.0.1:8001) + `frontend/` (React 19 + Vite 8) with the S3 tab |
| `d3d174c` | `patternsapi/` (FastAPI, 127.0.0.1:8002), read-only watchlist/status |
| `af61b6d` | `frontend/src/PatternsTab.jsx`, `start_app.ps1`, `.claude/launch.json`, `.gitignore`, `CLAUDE.md` |
| `f7277de` (earlier, optional) | `scripts/paper_auction_order_test.py`: default port 4002, `--port` limited to paper ports 4002/7497, `--early` close window |

Diff to review: `git diff 7a7c1df..af61b6d`. For the optional item, `git show f7277de`.

## Hard rules the code must satisfy (check each one)

1. **S3 announcement-day rule (R2).**
   - No API output may contain, for a CPI or Employment Situation release day, QQQ prices after 09:30, the high, low or close, any return or P&L, or any field from which the close can be inferred.
   - The S3 tab shows process status only.
   - Every `/api/s3/*` response must pass `s3.guard.check_api_payload`.
2. **S3 environment.** The root `.venv` and `requirements.lock` must be unchanged. `s3api` uses its own `s3api/.venv` and `s3api/requirements.lock`.
3. **patterns isolation (CLAUDE.md §6).**
   - patterns code must not import `s3`, and `s3` code must not import patterns.
   - patterns reads only `data/patterns/` and `logs/patterns/`, plus `patterns/config/` read-only.
   - patterns never contacts TWS or IB Gateway.
   - `patternsapi/` is outside `patterns/`, so `patterns run` is not refused for a dirty tree (`patterns/src/patterns_core/daily.py:118-134, 309-310`).
4. **patterns display rules (PATTERNS_SPEC.md).**
   - P3: no win rate, expectancy, R distribution or average return. Result fields (`report.RESULT_FIELDS`) are never shown.
   - P5: no cross-ticker, by-date price aggregates.
   - The exclusion list `QQQ, QQQM, TQQQ, SQQQ, QLD, QID, PSQ` never appears in any output.
   - 2R, 3R and the 8% `max_risk_pct` must be labelled as arithmetic references.
5. **Local only.** Every service binds 127.0.0.1. Nothing places orders. The S3 paper status endpoint checks ports with `netstat` only.
6. **Secrets.** No API keys, tokens or account numbers in code, logs or responses.

## Specific things to scrutinise

- `s3/guard.py` `check_api_payload`:
  - **Key-name matching only.** Can a price or return leak through a key that avoids the forbidden words (e.g. `"o"`, `"c"`, `"value"`) or inside a string value (e.g. the progress-report markdown served by `/api/s3/checklist`)? Is the report markdown itself R2-safe?
  - **Bool-flag allowlist.** `post_event_returns_touched` is allowlisted only when its value is a bool. Is that exception tight enough?
- `s3api/app.py`:
  - `/api/s3/audit` drops the `results` field. Can `purpose` or `script` text carry numbers that matter?
  - `/api/s3/paper` reads `results` internally to build `order_status` / `accepted`. Confirm no price or fill value can reach the response.
  - Calendar data only goes to 2026-11-13 (`forward_loaded: false`).
- `patternsapi/app.py`:
  - CSV parsing and header tolerance: reports from before `tight_range` existed have 18 columns.
  - Ticker gate: whole-word match on string values. Check false negatives, e.g. a ticker embedded in another string.
  - Error responses must not echo input (422 / 404 / 500).
  - `sys.dont_write_bytecode` is set before importing `patterns_core`. Confirm nothing is written under `patterns/`.
- `frontend/src/*.jsx`:
  - Confirm nothing is computed from market values. Only sort-by-symbol is allowed.
  - Check how `null` and the boolean flags are rendered.
  - Check that the Asia/Taipei time conversion is correct.
- `start_app.ps1`:
  - Quoting and paths with spaces.
  - Behaviour when a port is already in use.
  - `npm ci` on the first run.
  - It was syntax-checked but **never executed end to end**.
- Optional, `scripts/paper_auction_order_test.py`:
  - Paper-only port allowlist plus the `DU` account check.
  - `--early` lets the MOC SELL only sell an existing long-1 position. It must never buy or short.

## How to verify

Run from the repo root (PowerShell):

```
.venv\Scripts\python.exe -m pytest -p no:warnings                                        # S3: expect 49 passed
s3api\.venv\Scripts\python.exe -m pytest s3api\tests -o addopts="" -q                  # expect 8 passed
patternsapi\.venv\Scripts\python.exe -m pytest patternsapi\tests -o addopts="" -q      # expect 33 passed
cd patterns; .venv\Scripts\python.exe -m pytest -p no:cacheprovider; cd ..             # expect 636 passed, 1 skipped (~4 min)
.venv\Scripts\ruff.exe check s3 tests s3api patternsapi                                 # expect clean
npm --prefix frontend run build                                                         # expect success
git status --porcelain --untracked-files=normal -- patterns                             # expect empty
```

To see the app, run `powershell -ExecutionPolicy Bypass -File start_app.ps1`, or start the three servers listed in `.claude/launch.json`. Then open http://127.0.0.1:5173.

## Known limitations (already accepted, no need to report)

- The S3 calendar has no forward dates after 2026-11-13.
- The MOC fill price and time were not captured: the reconcile task did not run. The paper table shows `accepted = false` for the 2026-11-30 MOC because the script saw `PendingSubmit`, but the position later went to 0.
- PATTERNS_SPEC.md puts a frontend tab in phase 2 under a separate spec. This tab is a viewer of the existing report only. A spec mismatch is worth noting, but is not a bug.

## Report format

A table `severity (BLOCKER / HIGH / MEDIUM / LOW) | file:line | issue | failure scenario | fix`, then one line: **Rules 1–6 satisfied: yes / no (which)**.
