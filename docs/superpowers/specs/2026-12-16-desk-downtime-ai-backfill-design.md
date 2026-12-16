# event_desk: downtime AI backfill (系統關閉 · AI 模擬補登) — design

Date: 2026-12-16. Status: draft for user review. Not committed.
Scope: `event_desk/` (worker, a new backfill module, store, trades, api) and `frontend/src/event_desk/trades/`.

## 1. Why

The desk is a paper-trading test of the AI's decisions. When the user closes the laptop, the worker stops,
exit triggers are missed, and the real exit happens late (for example 12-15: five positions bought that day,
desk off from 18:10 UTC; after the restart, market-on-open sells were queued for four of them for 12-16 and
TMF had none, because its exit run failed validation). The trade history then measures the outage, not
the AI. The user wants the history to show what the AI would have done had the desk stayed on, clearly
labeled as filled in because the system was closed.

## 2. What the user decided (their words, 2026-12-16)

- "do AI touch the price or not, if touch that do the same research and use the simulated result as the real
  result in 交易記錄" — if an exit would have fired during the outage, run the same AI research as of that
  moment; if it says SELL, that simulated exit is the trade's result in 交易紀錄.
- "need to mention the refill that because the system is close" — the row must say it was filled in because
  the system was closed.
- After every outage, "but when the env is testing mode" — automatic, paper/testing mode only.
- Approved rules (2026-12-16, "Write the design"): time-based exits count as triggers, not only price stops;
  the late real sell is shown under the trade but not counted; nothing is double counted; the simulation
  itself sends no orders.
- After the builder check (2026-12-16):
  - "Fix it first": the "a number is out of range" exit bug (§9.1) is fixed and live before the 12-15
    simulation runs. A simulated run that still fails counts as "no sell", as live.
  - "Sell at the next open … but only when mode is testing": after a filled-in sale, if IBKR still holds those
    shares, the desk sends a real market-on-open sell for them without asking the AI (§5.13), in testing mode
    only.

## 3. Goals, non-goals, anti-goals

Goals
- After an outage, replay the live exit rules over the missed window and, where one fires, ask the same AI
  the same question as of that moment, with only the data it would have had.
- A simulated SELL becomes the trade's exit in 交易紀錄 and counts in 當日損益 / 累計損益, labeled
  **系統關閉 · AI 模擬補登**.
- The later real broker sale is shown under that trade as **實際平倉（系統恢復後）· 不計入損益**.
- Runs automatically after each outage, only in testing (paper) mode; a manual command covers past outages
  (12-15).

Non-goals
- No simulated BUYs and no news replay (exits only).
- The simulation never sends, modifies or cancels an order, and never cancels the 12-16 market-on-open
  sells. The only order this feature adds is the §5.13 close order, sent through the live order path.
- `daily_pnl` / NLV numbers stay broker truth and are not adjusted.
- Fixing the two related bugs in §9 is separate work.

Anti-goals (failure even if it "works")
- A simulation run that sends or cancels anything at the broker, or cancels a live K-line watch.
- A §5.13 close order that sells more than IBKR holds (leaving a short), duplicates a working SELL, ignores
  the kill switch, or runs outside testing mode.
- A backfill event picked up by the live worker queue (it is in `paper_submit`, so it could place an order).
- Consuming a live dedupe key so that a real exit cannot fire after the restart.
- Look-ahead: the AI or the fill price seeing data from after the decision moment.
- The same shares counted twice (simulated exit plus real sale).

## 4. Approaches

- **A. Built into the worker (chosen).** The worker detects the gap when it is connected again, captures the
  pre-outage state, and runs the backfill in the background after the first live exit poll. Results go to
  their own tables; the trades API swaps them in with one pure function. Automatic, which is what the user
  asked for ("after every outage"), and it also covers IB Gateway outages while the worker kept running.
- **B. Separate command only** (`python -m event_desk backfill ...`, run by hand or from
  `start_desk_all.bat`). Simpler isolation, but relies on the start script and misses Gateway-only outages.
  Kept as a manual entry point on top of A, using the same code (needed for 12-15 anyway).
- **C. Write simulated fills into `orders` / `order_fills` (rejected).** Needs fake orders, leaks into the
  `daily_pnl` fill count (store.py:1232), decision detail (store.py:2435), chart markers (store.py:2590) and
  reconcile, and makes the desk's broker records untrue.

Choice: A + B's command, my call (the user decided the outcome, not the mechanism).

## 5. Design

### 5.1 Gate ("testing mode")
New `desk.toml` section `[downtime_backfill]`, `enabled = false` by default, plus `min_gap_minutes = 10`.
The desk has no "testing mode" today; testing mode here means paper: the backfill refuses to run unless
`execution.mode` is `paper_submit` or `log_only` and the port is the paper port (ibkr.py already refuses
non-DU accounts and other ports). If a live mode is ever added, the backfill must stay off there.

### 5.2 Finding the gap
- Add a worker heartbeat: on each exit poll that had a CONNECTED `ibkr_paper` snapshot no older than 120 s,
  record `last_connected_poll_utc` (small table, one row). The API process also writes holdings snapshots
  (api.py:96-97), so snapshots alone are not a worker heartbeat.
- Gap = from `last_connected_poll_utc` to the first exit poll that is CONNECTED again, when longer than
  `min_gap_minutes`. This covers a stopped worker (laptop closed) and a dead IB Gateway.
- No heartbeat row yet (first run after deploy): fall back to the last CONNECTED `ibkr_paper` snapshot.
- Gaps with no RTH minutes and no time-based trigger inside them produce an outage row with status
  `NOTHING_TO_DO` and no AI calls.

### 5.3 State captured at reconnect
In the poll that detects the gap, before `check_position_exits` runs (it rewrites watermarks), read and keep
in memory:
- the last CONNECTED `ibkr_paper` holdings snapshot at or before gap start (positions, avg_cost, values);
- for each held symbol: the entry (as `_latest_entry_for_symbol` would have returned at gap start — orders
  with `first_fill_utc` ≤ gap start), stop_pct, holding_days, side;
- the trailing peak at gap start: the stored watermark if its `updated_utc` ≤ gap start, otherwise the max of
  cost and completed 5m bar highs from the entry fill to gap start;
- live exit events: `events` rows with id `ev_exit_{SYM}_{REASON}_{ny_date}` and their `received_utc`. A
  reason counts as spent for a simulated trigger only if the live event was received before that trigger's
  time (12-15: SPXU `TRAILING_STOP` at 18:07 UTC is spent; the FAZ/ERY `STOP_LOSS` events dated 12-15 but
  received at 04:38 UTC on 12-16 are not spent for a 20:45 UTC trigger).
- real activity during the gap (added in planning): a SELL already working at gap start reduces the simulated
  quantity (all of it → the symbol is not simulated, `REAL_SELL_WORKING`); a real fill inside the gap ends the
  simulation for that symbol at that time; a smaller quantity after the gap that no recorded fill explains →
  not simulated (`REAL_POSITION_CHANGED`). The state is captured after the first reconcile that follows the
  reconnect, so fills made while the desk was off are in `order_fills` when IBKR returns them.
Then the live poll continues as normal, and the backfill job starts in the background. Live exits are never
delayed by the backfill.

### 5.4 Price data for the gap
- 5m RTH bars for each held symbol over the gap, through the existing fetchers (IBKR, then Alpaca IEX, then
  yfinance), upserted to `mtf_bars` with their `source`. Fetchers only take trailing windows (IBKR 5 D,
  Alpaca about 2 sessions, yfinance 5d), so a gap older than that cannot be simulated.
- When a bar exists from more than one source, use the live fetch order: `ibkr_paper`, then `alpaca_iex`,
  then yfinance (my call). As of 12-16 the cache holds 12-15 18:00–20:55 UTC 5m bars for all five symbols.
- Missing or partial bars for a symbol: record that symbol as `NOT_SIMULATED_NO_DATA` (never silently
  nothing); the real exit stands.
- Builder may use 1m bars where a fetcher supports them; 5m is the minimum.

### 5.5 Replaying the exit rules
Per symbol, in time order over completed bars inside the gap, with the same parameters the live monitor uses
(`exits._exit_params`, `_effective_stop_pct`, `_max_holding_days`, `_eod_lead_minutes`):
- A bar's trigger time is its end (bar start + 5 min): that is the first moment the bar is known.
- Within a bar, check in this order, using the peak from before the bar: STOP_LOSS (low ≤ cost × (1 − stop%)),
  TRAILING_STOP (peak > cost and low ≤ peak × (1 − stop%)), TAKE_PROFIT (high ≥ cost × (1 + tp%)). Then raise
  the in-memory peak to the bar high.
- TIME_STOP: at 00:00 New York of each date inside the gap where trading days elapsed ≥ max days (same as live,
  which fires at the first poll of the new date).
- EOD_EXIT: on the last planned day or later, at close − lead minutes (15:45 New York), when the entry was
  before that window. The snapshot-freshness check is not applicable.
- Dedupe as live: one research per (symbol, reason, NY date); reasons spent before the gap are skipped; a
  simulated HOLD spends that reason for that date.
- Several reasons on the same bar: research them in the order above; stop at the first simulated SELL.
- After a simulated SELL, stop simulating that symbol.
- Peaks live in memory only. Nothing is written to `position_watermarks`.
- Excluded symbols (`release_guard.is_excluded`) are skipped entirely.
Expected for 12-15 (from today's read-only replay): no price stop was touched; five EOD_EXIT triggers at
20:45 UTC (FAZ, ERY, SPXU, TZA, TMF).

### 5.6 AI research as of the trigger
- Call `agent.run_research(..., is_replay=True)` with a fixed clock at the decision moment
  (`replay._ReplayClock`), an event dict built in memory (id `ev_bf_{outage_id}_{SYM}_{REASON}_{date}`,
  type `POSITION_EXIT`, `received_utc` = trigger time, payload like the live one with
  `mark_source = "backfill_5m_bar"`), and a holdings fixture = the §5.3 snapshot with `taken_utc` = trigger
  time, minus symbols already simulated-sold. Without the position in the fixture, `llm.validate` drops the
  SELL as not held.
- The event is never inserted into `events` as PENDING (the claim query does not filter `replay_mode`,
  store.py:796-820). If an `events` row is needed for decision links, insert it already DONE with
  `replay_mode = 1` and a `backfill:` dedupe namespace.
- **The same question the live desk would have asked** (the user's "do the same research"). Plain
  `is_replay=True` differs from live in three ways the backfill must undo:
  - the system prompt says no orders are sent (agent.py:175-179, 1216): use the live paper wording, while the
    executor is still never called;
  - the holdings preload drops the exit plan (agent.py:1022): rebuild it from the §5.3 state (stop, trailing
    and take-profit levels, holding days, exit-by time) as of the trigger;
  - `get_quote` is unavailable in replay (market_data.py:211-222) while the prompt asks for a quote before a
    SELL (agent.py:253): serve a quote built from the last closed bar at the decision moment
    (bid = ask = that close, source `backfill_bar`, not delayed).
- Same model routing as a live POSITION_EXIT; record `prompt_version` and model.
- `research_runs` rows carry `is_replay = 1` (agent.py:1254-1270).
- Triggers at the same moment all see the same holdings (live runs them in parallel, 3 at a time, before any
  order fills). Any SELL of a held symbol in a run counts, as live would have sent it, except a second SELL of
  a symbol that already has a simulated SELL (live would block it as a working SELL). Results are therefore
  independent of run order (my call).
- One backfill research at a time, so live research keeps its concurrency.
- `cancel_kline_watch` must be gated for replay runs (today it is not, agent.py:862-866).
- Backfill runs start with `started_utc` hours in the past, so the 300 s stale-run recovery
  (store.py:1118-1126, worker.py:631-632) must skip `is_replay` runs; research time for §5.8 is measured by
  wall clock (the stored duration is 0 under a fixed clock, agent.py:1422-1424).
- Backfill runs are kept out of the live AI's past-decision lookups (`get_past_research_pit`,
  store.py:1082-1085, agent.py:749), so simulated decisions never feed live ones (my call; it slightly changes
  live input, so it is in the safety review).

No look-ahead (the result is counted as P&L):
- 5m/1h bars: only bars that had closed by the decision moment. Today `get_mtf_bars` uses
  `bar_utc <= as_of` (store.py:2004), which includes the forming bar; the replay path must exclude it.
- Daily bars: only sessions closed by the decision moment (the preload today can include the same day's
  close in intraday replay).
- News, macro snapshot, market pulse: only items or snapshots dated at or before the decision moment.

### 5.7 SELL gate
`risk.evaluate_and_reserve` rejects every replay SELL (risk.py:207-209) and reserves state, so do not call
it. Apply the live SELL rules that do not need the broker as a pure check: quantity ≤ simulated held
quantity, `require_tool_before_trade`, and the kill switch (its state at backfill time; its state at the
trigger time is unknown). A SELL the live rules would have rejected is not filled in (status `BLOCKED`).
Rules that need a live quote are skipped and noted.

### 5.8 Simulated fill
- Decision moment = trigger time + that run's wall-clock research duration (at least 60 s).
- During RTH: fill at the open of the first 5m bar that starts at or after the decision moment; if none is
  left in the session, the last bar's close. Basis `next_5m_open` or `last_bar_close`.
- Outside RTH (TIME_STOP at midnight): live sends a market-on-open order, so fill at the next session's first
  5m bar open. Basis `next_session_open`.
- If the fill time is at or after the gap end, do not fill in: the live desk was back by then and its own
  exit is the result (status `SUPERSEDED_BY_LIVE`).
- Commission: none, as for real fills today (fills carry no commission).

### 5.9 Storage
Two new tables in `store._SCHEMA` (created on start like the others):
- `downtime_outages`: outage_id (deterministic from gap start), gap_start_utc, gap_end_utc, detected_utc,
  basis (`heartbeat` | `snapshot`), status (`RUNNING`, `DONE`, `PARTIAL`, `FAILED`, `NOTHING_TO_DO`), note,
  created/updated.
- `downtime_exits`: id, outage_id, symbol, entry_order_ref, quantity, avg_cost, reason_code, ny_date,
  trigger_utc, trigger_detail, research_id, decision (`SELL`, `HOLD`, `NONE`, `FAILED`), status (`APPLIED`,
  `HOLD`, `NO_DECISION`, `BLOCKED`, `NOT_SIMULATED_NO_DATA`, `SUPERSEDED_BY_LIVE`), fill_utc, fill_price,
  fill_basis, bars_source, prompt_version, model, created_utc. Unique on
  (outage_id, symbol, reason_code, ny_date), so re-running an outage does not duplicate.
Nothing is written to `orders`, `order_fills`, `position_watermarks` or `risk_checks`.

### 5.10 Trade history
- One new pure function in `trades.py`, called once in `api._trades_context` right after `split_fills`
  (api.py:402). That list feeds `build_trades` and `day_series`, so everything downstream follows.
  - It adds each `APPLIED` row as a SELL fill (`fill_id = "bf:{id}"`, flagged simulated).
  - It takes real SELL fills of that symbol after the simulated fill time, first in first out, until the
    simulated quantity is matched (splitting a partial fill). Those matched quantities leave the counted
    list and are attached to the backfilled trade as uncounted.
  - Real BUYs after the simulated exit stay counted: in the counted ledger the symbol is flat, so they open a
    new trade. Example: simulated SELL 100 at t1, real BUY 20 at t2, real SELL 120 at t3 → 100 of t3 is
    uncounted, 20 closes the new trade.
  - Matched quantity still short (the broker still holds shares): the trade shows
    "實際仍持有 N 股，待平倉".
  - `build_trades` also receives broker holdings (api.py:408-409) and flags QTY_MISMATCH when they differ from
    the ledger (trades.py:258-269). Pass holdings reduced by the still-unmatched simulated quantity per symbol,
    so the example above shows 20 held, not 120.
- `serialize` adds a `backfill` block to the trade (label, outage window, reason, research_id, fill basis)
  and the uncounted real fills; the summary adds `includes_backfill` and a note.
- Consequences to state on the page: past day rows and cumulative P&L change after the backfill runs; the
  "淨值變化（含利息、佣金）" column (from `daily_pnl`, broker NLV) will not match the trade total.
- The routes stay read-only; the stored rows are only read inside `_trades_context`. No P&L maths in the
  frontend.

### 5.11 What the page shows
交易紀錄 row:
```
FAZ  12-15 11:43 → 12-15 15:50  已平倉  −0.6%  [系統關閉 · AI 模擬補登]
```
Popup timeline (prices illustrative):
```
12-15 11:43  買進 79 @ 40.21                       決策詳情
12-15 15:50  賣出 79 @ 39.99  系統關閉 · AI 模擬補登  決策詳情（模擬）
             原因：收盤前出場（EOD_EXIT），系統 12-15 13:10 至 23:54 關閉
12-16 09:30  實際平倉（系統恢復後）79 @ 40.xx · 不計入損益
```
Tiles (當日損益 / 累計損益, also on 持倉總覽): a one-line note when the period includes filled-in exits:
"含 AI 模擬補登；與 IBKR 帳戶淨值不同". Times are shown in New York time as on the current page; labels go in
`labels.js`.

### 5.12 Manual command
`python -m event_desk backfill --from=<utc> --to=<utc> [--dry-run]` runs §5.3–§5.9 for an explicit window.
`--dry-run` prints triggers and would-be AI calls without calling the AI or writing. Same gate as §5.1. The
command only reads cached bars and never opens its own IBKR connection (the live worker owns port 4002); in
the worker, bars are fetched through the worker's own market-data client.
For 12-15 the window is 2026-12-15T18:10:53Z (last CONNECTED snapshot) to 2026-12-16T04:54:07Z (first
CONNECTED snapshot after the restart; the worker started at 04:36:58Z but IB Gateway was down until then); it must run while the bars are still
fetchable (Alpaca about 2 sessions; yfinance about 5 days; the cache already holds 12-15 5m bars for at least
FAZ, ERY and SPXU).

### 5.13 Closing the real shares (testing mode only)
The user chose this so IBKR ends up matching the history.
- Applies to each `APPLIED` row whose simulated quantity is not yet matched by real SELL fills (§5.10).
- The live worker sends it, not the simulation thread, through the normal order path. On its exit poll, the
  worker creates one real SELL market-on-open order (`MKT`, `OPG`) for the next session, without asking the
  AI.
- Quantity = the unmatched simulated quantity, capped at IBKR's held quantity minus SELL quantity already
  working (desk orders and broker open orders). If that leaves 0, nothing is sent. Tonight's 12-16 sells for
  FAZ, ERY, SPXU and TZA are examples of working SELLs that cover it.
- Order ref keeps the `desk:` prefix that reconciliation relies on: `desk:{research_id}:{SYM}:SELL`, using the
  backfill run's research_id.
- Same gates as any desk order: paper port and DU account, kill switch (on = not sent, logged), MOO cutoff
  (`moo_cutoff_minutes_before_open`). Past the cutoff, it goes to the following session.
- If the reconnect happens during regular hours, the shares stay until the next open unless the live AI sells
  them sooner.
- The `downtime_exits` row records the close order's `order_ref` and status, so the trade can show
  "已排程於下次開盤平倉" until its fill arrives.
- Gate: only when §5.1 is on and the desk is in paper mode. Off → the shares are left to the live AI and show
  as "實際仍持有 N 股".

### 5.14 Logging
`worker.log` INFO lines: gap detected (start, end, basis), each trigger (symbol, reason, time), each result
(decision, status, fill basis), and the outage summary. No prices or headline text, as for existing lines.

## 6. Safety invariants (each gets a test)

1. The simulation path never calls the executor, never inserts into `orders` / `order_fills`, and never
   cancels a K-line watch. The only order is §5.13's, created by the live worker.
2. No backfill event is ever claimable by the live queue.
3. No live dedupe key (`exit:{SYM}:{REASON}:{date}`) is written by the backfill.
4. The research data cut excludes the forming bar and same-day daily closes.
5. The fill swap is quantity-conserving: counted + uncounted real SELL quantity = real SELL quantity.
6. Disabled, or not paper: nothing runs (no simulation and no §5.13 order).
7. The trades routes stay read-only (existing test_trades_api.py:78-92 still passes).
8. The §5.13 close order never exceeds held minus working SELL quantity, is never sent twice for the same row,
   respects the kill switch and MOO cutoff, and is never sent outside testing mode.
`trading-safety-review` is required before this is called done (it changes P&L reporting, runs exit logic and
adds an order path).

## 7. Known limits
- The live monitor polls bid prices every 20 s; the replay uses 5m bar lows and highs (trade prices), so a
  brief dip can trigger here but not live, and the simulated exit can be up to about 10 minutes later.
- Peaks from bar highs run slightly above live bid peaks, so trailing stops trigger slightly earlier.
- The replayed AI gets a quote built from a bar close (no real bid/ask spread), and news that was never
  fetched while the desk was off is missing.
- The AI is not deterministic: a re-run can answer differently. The first stored answer is used.
- The replay uses the current prompt and code, which may be newer than at the time of the outage.

## 8. Rollout
1. First, separately: fix §9.1, run `trading-safety-review`, and the user restarts the desk.
2. Build this feature on a branch in a worktree, with tests on a scratch copy of the database, then run
   `trading-safety-review` (it adds an order path, §5.13).
3. The user restarts the desk with `enabled = true`.
4. Run the manual command for 12-15 (its 5m bars are already cached), then check the 交易紀錄 tab.

## 9. Related bugs (separate decisions, not part of this feature)
1. **"a number is out of range"** (llm.py:135): `size_pct` must be 0–25. Inferred, not confirmed (the raw AI
   answer is not stored): exit SELLs use `size_pct = 100` for "the whole position"; the prompt never defines
   `size_pct` for a SELL (agent.py:192, 252-253). Seen in 8 runs; the run ends OK with no decision and that
   day's exit reason is spent (SPXU 12-15, TMF 12-16). The backfill would hit the same failure.
2. **Stale daily cache:** `update_yfinance` reports any non-empty download as success even when its last bar
   is before the target session (data.py:268-273), so the Massive fallback (worker.py:554-557) never runs.
   Off-hours exit checks then mark against an old close (false FAZ/ERY STOP_LOSS on 12-16).
3. **First exit poll after a restart uses the old snapshot:** the exit check runs before reconcile
   (worker.py:663 vs 678) and reads the newest stored snapshot (worker.py:531), which after an outage is the
   one from before it. On 12-16 at 04:38 UTC it fired FAZ/ERY exits for positions it had not re-read.

## 10. Questions answered by the user
- Fix §9.1 before the 12-15 simulation: yes ("Fix it first").
- Real shares after a filled-in sale: sell at the next open, testing mode only (§5.13).
- Bugs §9.2 (stale daily cache) and §9.3 (old snapshot on the first poll) are not decided; they are separate
  changes.

## 11. Left to the builder
Module and function names, the heartbeat table's shape, threading details within §5.3/§5.6, 1m vs 5m bars,
and SQL. Calls I made and marked as mine: approach A + manual command; `min_gap_minutes = 10`; one backfill
research at a time; fill rules in §5.8; FIFO matching and adjusted holdings in §5.10; kill switch read at
backfill time; bar source priority; same-moment triggers share holdings; backfill runs hidden from the live
AI's past-decision lookups; "spent" means a live event received before the simulated trigger; §5.13
quantity cap, the backfill run's research_id in the close order ref, and "mid-session reconnect waits for the
next open".
