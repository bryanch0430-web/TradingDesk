# S3 Stage 1 — progress report (2026-11-14)

Label for every historical number below: **open-gap conditional event study / proxy signal simulation**.
Passing the program checks does not show any edge. No post-09:30 announcement-day value was computed, printed or written.

## What the user can check (row 1 of table 1.11: data and program acceptance)

| Item | Result | File |
|---|---|---|
| Audit log (R3) | One record per run, including inline checks and the back-filled preflight checks | `logs/trial_and_data_access_log.jsonl` |
| Raw files (R4) | SHA-256 plus download time; browser downloads labelled as such | `logs/raw_download_manifest.jsonl` |
| Frozen files | C4 stress, event list (parquet + csv), C5 counts, monthly skeleton | `logs/freeze_archive_sha256.txt` |
| Reproducibility | Re-running 1.3 gives a byte-identical cleaned table (SHA-256 `76a3af036d15…`) | log |
| Tests | `pytest`: 39 passed (corrected 2026-11-25; this row previously said 38); `ruff check`: clean | — |

## 1.2 Release calendar (1999-03-10 to 2026-11-13)
- BLS archive: CPI and Employment releases from 1994. Release date = the date code in each file name (`archives/*_MMDDYYYY`, `history/*_MMDDYY(YY).txt`).
- CPI: 332 matched, 19 only in ALFRED (all in February; probably seasonal-factor revisions).
- Employment: 330 matched, 1 only in BLS (2000-01-19, excluded), 4 only in ALFRED.
- 663 announcement days. No day had both CPI and Employment releases. R2 mask = 686 dates (BLS ∪ ALFRED).
- Mismatch list: `logs/test_1_3_a_calendar_mismatches.csv`.

## 1.3 QQQ daily data (yfinance primary, Stooq check from a user browser download)
- yfinance: 6,965 rows. No missing sessions, no duplicates, no OHLC violations, no zero volume.
- Stooq: 6,964 rows; one session missing (1999-11-16).
- One outlier (|z| > 8): 2001-01-03, +16.8% in both sources (not an announcement day).
- Stooq is dividend-adjusted backwards; yfinance Close is not.
- Two sources differ by more than 0.5% on 6 days, which are flagged EXCLUDE_DATA_ERROR:
  - 5 are non-announcement days: 2009-07-24, 07-27, 07-28, 07-29 and 2012-12-21 (an ex-dividend day; the flag is probably caused by the adjustment difference).
  - 1 is an announcement day or the day after one (count only).
- QQQQ / QQQ continuity: 31 sessions either side of 2004-12-01 and of 2011-03-23. No gaps or duplicates in either source. Largest gap on non-announcement days: 0.8% and 2.9%.
- Dividends: 90 ex-dates. No declaration-date source was found, so every ex-date is DIV_UNKNOWN and not adjusted (spec rule).
- First date with full 250-day warm-up: 2000-03-07.

## 1.4 C4 (frozen)
- H_max = 10.89%, on 2010-05-06 (down side). stress = 10.89%.
- Based on 4,528 development non-announcement days; overlap with announcement days = 0.

## 1.5
- **C1** (descriptive only; only minute bars before 09:30 loaded):
  - All 500 trading days have a 09:24 bar. 45 days are hidden by R2 (day after an announcement).
  - Of 455 usable days: 18 differ on whether the signal triggers; 0 flip direction.
  - Mean |δ| = 6.96 bps. On the 45 announcement days: 3 differ on triggering, mean |δ| = 7.94 bps.
- **C2 / C3**: code only, tested on synthetic data. Not run on real data; stop_slippage not frozen (user instruction).

## Official price source test (non-announcement days only; differences only, no verdict)
- 455 days per source.
- Massive daily vs Nasdaq website: 0.000 bps on every day, which suggests they are not independent.
- Each of them vs yfinance: open max 0.093 bps, close max 0.001 bps. 100% of days within 1 bp.
- None of the three flags which print is the auction.
- IBKR ticks, attempt 1 (2026-11-12, windows from 09:29:55 / 15:59:55 ET): data arrived without a subscription, but the 1,000-tick limit meant neither window reached the cross: open stopped at 09:30:00, close at 15:59:59. No O / Q / M / 6 condition codes were seen.
- IBKR ticks, attempt 2 (user-approved, run 2026-11-15, same day, windows from 09:30:00 / 16:00:00 ET; one run, not retried). No subscription error; only data-farm notices (codes 2104 / 2106 / 2158).
  - **Close: identifiable.** At 16:00:00 there is a NASDAQ tick with conditions `6 X` (closing print), size 617,679, plus an ARCA `6` tick of size 112.
  - **Open: not identified.** All 1,017 ticks are stamped 09:30:00, and none has O / Q / M / 6. The 1,000-tick cap was reached inside that one second, before the opening cross appeared.
  - Raw file: `data/raw/official_price/ibkr_QQQ_ticks_2026-11-12_attempt2.json` (SHA-256 in the manifest).
- IBKR ticks, attempt 3 (user-approved; run 2026-11-15; open only; endDateTime 09:30:01 ET; one run, not retried):
  - Returned the same 1,017 ticks as attempt 2 (identical set). So this is the complete 09:30:00 second.
  - That second contains no `O` or `Q` tick. The largest size is 800 shares, so no cross-sized print appears in it.
  - The opening cross is either stamped 09:30:01 or later (not examined), or not carried in IBKR historical TRADES. Which one is unknown.
  - Raw file: `..._attempt3.json`.
- IBKR ticks, attempt 4. User-approved as the final attempt; run 2026-11-15; open only.
  - Request: one request from 09:30:01 ET. Only ticks up to 09:30:10 were examined; no prices printed.
  - **Opening print found:** NASDAQ `O X` at 09:30:01, size 163,570.
  - The 1,210 returned ticks covered only 09:30:01–09:30:02. No further attempts.
- User decision (2026-11-15): no Massive Developer subscription (over the USD 20/month cap).
- **One-page summary for B:** `reports/official_price_source_summary_for_B_2026-11-15.md`.
- **Waiting for the user.**

## Item 2 (frozen; proxy_event_count)

| | Development H0 2004-12-01 to 2024-11-14 | Amex H1 1999-03-10 to 2004-11-30 |
|---|---|---|
| Announcement days (after dedup) | 480 | 137 |
| Excluded | 11 (MARKET_CLOSED 8, EARLY_CLOSE 2, DATA_ERROR 1) | 26 (WARMUP 22, EARLY_CLOSE 2, MARKET_CLOSED 1, CALENDAR_MISMATCH 1) |
| N_triggered (long / short) | 146 (85 / 61) | 45 (23 / 22) |
| N_settled | not computed | not computed |
| months_with_events / months | 118 / 240 | 36 / 69 |
| DIV_UNKNOWN among triggered | 3 | 0 |

- SSR descriptive column only; event statuses are unchanged.
- 2.3: empty forward flow table plus lock file (PENDING_PREREQUISITES).

## Items 3, 4, 7 (code + tests only)
- Monthly aggregation and conservation checks.
- Cost ledger: both Appendix A examples pass.
- The 21-line test.
- Outer-calibration framework: timing trial ≈ 13 ms per outer replicate, so about 0.19 h for 5 × 10,000 (TIMING_ONLY, not a calibration result).

## Open items for the user
1. Official price source: the three daily sources are probably not independent and cannot identify the auction. IBKR attempt 2 identifies the NASDAQ closing print (`6`) but not the opening cross (still capped inside 09:30:00). Which source to adopt, and whether the open needs another method, is your call.
   - User answer (2026-11-15): research on the web first. Done; see `reports/official_price_source_research_2026-11-15.md`. No source chosen.
2. ~~Two-source flag on 2012-12-21~~ — user answer (2026-11-15): keep EXCLUDE_DATA_ERROR per spec. No data change.
3. C2 / C3 parameters (A) and IBKR cutoff offset: still open.
   - Commission plan: user answer (2026-11-15) — undetermined, so both plans stay parameterised.
   - Opening entity: user answer (2026-11-15) — Interactive Brokers Hong Kong.
4. Paper auction-order test (`scripts/paper_auction_order_test.py`):
   - **MOO:** done 2026-11-16. Accepted (PreSubmitted, info code 399); filled 1 share at 09:30:05 ET (paper simulation).
   - **MOC:** first try 2026-11-16 (`close --early`) stayed `PendingSubmit` with no reject. User could not keep the PC on, so it was cancelled at the user's request (code 202).
   - **MOC re-test:** Wed 2026-11-18 via two one-time Windows scheduled tasks (user-approved): `S3_paper_close` Wed 22:45 Taipei, `S3_paper_reconcile` Thu 05:30 Taipei. See `reports/paper_close_test_selfrun_2026-11-18.md`. Results to be read from the audit log. Delete both tasks afterwards.
   - **Result (checked 2026-11-24): NOT TESTED.**
     - Both tasks ran on time (Wed 22:45 and Thu 05:30 Taipei).
     - Both failed with ConnectionRefused: TWS API port 7497 was not open, so **no order was sent**. Audit records FAILED.
     - No sleep events were logged in between; the PC restarted at Thu 06:51.
     - Both tasks deleted 2026-11-24.
     - The paper account should still hold 1 QQQ share with no open order. Not yet verified: TWS is not running.
     - Likely cause: TWS auto-logoff is set to 09:00 daily, so TWS sits at the login screen (process running, port closed). Same state seen 2026-11-25 17:40.
   - **MOC re-test 2 (scheduled 2026-11-25, user-approved):**
     - Pre-check at 17:45 Taipei, after the user logged in: port 7497 open, paper account, QQQ position 1, no open orders.
     - Tasks: `S3_paper_close` Wed 2026-11-25 22:45 Taipei (09:45 ET); `S3_paper_reconcile` Thu 2026-11-26 05:30 Taipei.
     - Outputs: `logs/sched_close_2026-11-25.txt`, `logs/sched_reconcile_2026-11-25.txt`.
     - Command form dry-run tested; it aborted outside the window, as designed.
     - Delete both tasks afterwards.
     - **Result (checked 2026-11-26 09:35 Taipei): NOT TESTED again.**
       - Both tasks ran on time; both failed at connect with TimeoutError.
       - TWS replied "Error 438: The application is now locked" and closed the API connection. TWS had locked itself, probably by its inactivity lock (Lock and Exit settings).
       - **No order was sent:** the connection failed before any order step. Audit records FAILED.
       - Both tasks deleted.
       - Paper position not re-verified: TWS was logged off at 09:00 as configured.
       - Unattended runs need the TWS auto-lock turned off (user setting; not changed by Claude), or the step run attended.
   - **Switch to IB Gateway (user decision 2026-11-26).** IBKR docs say IB HK users cannot pick "Never lock Trader Workstation", while IB Gateway does not lock when idle.
     - The order script now connects to **4002 (IB Gateway paper) by default**. `--port` accepts only the paper ports 4002 / 7497; live ports 4001 / 7496 are rejected.
     - The `DU` paper-account check is unchanged.
     - Checks: trading-safety-review done (paper yes, live blocked); `pytest` 40 passed; `ruff` clean.
     - Read-only check via Gateway 4002 (2026-11-26 09:45 Taipei): paper account, QQQ position 1, no open orders.
     - Next possible MOC date: ET 2026-11-30.
   - **MOC re-test 3 (scheduled 2026-11-30, via IB Gateway 4002, user-approved):**
     - Pre-check at 17:40 Taipei: port 4002 open, paper account, QQQ position 1, no open orders.
     - Tasks: `S3_paper_close` Mon 2026-11-30 22:45 Taipei (09:45 ET); `S3_paper_reconcile` Tue 2026-12-01 05:30 Taipei.
     - Outputs: `logs/sched_close_2026-11-30.txt`, `logs/sched_reconcile_2026-11-30.txt`.
     - Command form dry-run tested; it aborted outside the window, as designed.
     - Read-Only API was switched off by the user on 2026-11-26. This cannot be verified without sending an order.
     - **Result (checked 2026-12-03): MOC accepted and executed (paper).**
       - The 22:45 Taipei run (09:45 ET, 2026-11-30) sent MOC SELL 1 QQQ through Gateway 4002. Status was `PendingSubmit` with no error code, which means it was not rejected (Read-Only was off). See the audit record.
       - The reconcile task did not run at 05:30. Task Scheduler result 0x800710E0; it ran late at 11:00 and wrote no output. So the fill time and price were not captured by the script.
       - Read-only check on 2026-12-03: paper QQQ position **0**, no open orders. The MOC sell executed, at the 2026-11-30 close presumably (paper simulation).
       - Paper test summary: **MOO accepted and filled (2026-11-16); MOC accepted and filled (2026-11-30).** Neither was rejected.
       - Both scheduled tasks deleted 2026-12-03.
