# S3 official auction-price source test — one-page summary for B's ruling (2026-11-15)

Scope:
- Main-text E note, Stage 1, item 1.
- **Non-announcement days only**: announcement days are removed before any difference is computed. No announcement-day value was touched.
- Differences only; no pass/fail verdict.
- The 1 bp criterion is reported, not applied.

## Candidates and whether each can identify the auction print

| Candidate | Opening auction identifiable? | Closing auction identifiable? | Evidence |
|---|---|---|---|
| (a) IBKR historical trade ticks (TWS API `reqHistoricalTicks`, TRADES) | **Yes** — NASDAQ tick with conditions `O X` at 09:30:01 ET, size 163,570 | **Yes** — NASDAQ tick with conditions `6 X` at 16:00:00 ET, size 617,679 | Probe of 2026-11-12, 4 attempts (below) |
| (b) Massive daily bars (`/v2/aggs`, free tier) | No (no flag) | No (no flag) | Docs give no auction statement |
| (c) Nasdaq.com historical table | No (no flag) | No (no flag) | Meaning of its Open/Close columns is UNCONFIRMED |
| (d) yfinance daily | No (no flag) | No (no flag) | — |

Code meanings were checked against Massive's `/v3/reference/conditions`:
- UTP `O` = Opening Prints, `6` = Closing Prints, `X` = Cross Trade.
- `Q` / `M` = Market Center Official Open / Close. No `Q` or `M` was seen in any IBKR tick.

## Between-source differences, |A − B| / B, in bps

**(b), (c), (d)**: 455 non-announcement days in 2024-11-15 .. 2026-11-13.

| Pair | Open: mean / median / max | Close: mean / median / max | Share of days ≤ 1 bp (open, close) |
|---|---|---|---|
| (b) Massive vs (c) Nasdaq | 0.000 / 0.000 / 0.000 | 0.000 / 0.000 / 0.000 | 100%, 100% |
| (b) Massive vs (d) yfinance | 0.003 / 0.000 / 0.093 | 0.000 / 0.000 / 0.001 | 100%, 100% |
| (c) Nasdaq vs (d) yfinance | 0.003 / 0.000 / 0.093 | 0.000 / 0.000 / 0.001 | 100%, 100% |

**(a) IBKR auction print vs each daily source**: one day only (2026-11-12, non-announcement).

| vs | Open | Close |
|---|---|---|
| (b) Massive | 0.220 | 0.000 |
| (c) Nasdaq | 0.220 | 0.000 |
| (d) yfinance | 0.294 | 0.000 |

## Facts B may want to weigh (no recommendation)
1. **(b) and (c) look non-independent.** They are identical on every one of the 455 days. (d) is within 0.1 bp of both.
2. **Close.** On the one test day, all three daily closes equal the IBKR NASDAQ closing print.
3. **Open.** On the one test day, the daily opens differ from the IBKR NASDAQ opening print by 0.22–0.29 bp. The daily "Open" may be a different print (for example the official open `Q`, or the first consolidated trade). Which one is UNCONFIRMED.
4. **(a) covers one day only.** Finding the opening print took 4 requests: IBKR returns at most 1,000 ticks per request, padded to the end of a whole second. The 09:30:00 second alone held 1,017 ticks and no opening print. Doing this for every day is possible but slow, and it was not done.
5. **Paid sources were not tested.** Massive `/v3/trades`, with per-trade conditions, needs the Developer plan; the user declined it (over the USD 20/month cap). Nasdaq NOOP/NOCP feeds are also paid.
6. **Labels.** Until a source is ruled acceptable, all historical results stay labelled **proxy**.

## IBKR probe log (2026-11-12, QQQ, TRADES, read-only, no subscription errors)

| Attempt | Request | Result |
|---|---|---|
| 1 | From 09:29:55 and from 15:59:55 ET | Hit the 1,000-tick cap before either cross |
| 2 | From 09:30:00 and from 16:00:00 ET | Close `6 X` found; open window = 1,017 ticks, all 09:30:00, no `O` / `Q` |
| 3 | Ending at 09:30:01 ET | Same 1,017 ticks as attempt 2 (complete 09:30:00 second), no `O` / `Q` |
| 4 (final) | From 09:30:01 ET; only ticks up to 09:30:10 examined | 1,210 ticks (09:30:01–09:30:02); **`O X` found**; 09:30:03–09:30:10 not covered |

Raw files (SHA-256 and download time in `logs/raw_download_manifest.jsonl`):
`data/raw/official_price/ibkr_QQQ_ticks_2026-11-12*.json`.
Audit records are in `logs/trial_and_data_access_log.jsonl`.
