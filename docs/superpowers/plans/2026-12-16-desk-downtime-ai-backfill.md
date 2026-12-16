# Desk Downtime AI Backfill Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Phase 0 stops exit SELLs from being thrown away by validation; Phase 1 adds the paper-only downtime backfill: after an outage the desk replays missed exit triggers, re-asks the AI as of each trigger, counts a simulated SELL in 交易紀錄 (labeled), and closes leftover real shares at the next open.

**Architecture:** Pure rules (gap, triggers, fills, SELL gate) in `event_desk/backfill_rules.py`; point-in-time state capture in `event_desk/backfill_state.py`; the orchestrator (bars, AI runs, rows, CLI) in `event_desk/backfill.py`; shared dataclasses in `event_desk/backfill_types.py`. The worker detects the gap on its exit poll, captures state before `check_position_exits`, runs the orchestrator on its own single thread, and sends the §5.13 close order through the normal order path. `trades.apply_backfill` swaps simulated exits into the fill list once in `api._trades_context`.

**Tech Stack:** Python 3 (root `.venv`), SQLite via `event_desk/store.py`, pytest; React + Vite frontend with `node --test`.

**Spec:** `docs/superpowers/specs/2026-12-16-desk-downtime-ai-backfill-design.md` (approved 2026-12-16). Section refs (§) below point there.

## Global Constraints

- The desk is live (paper, port 4002). Never run `python -m event_desk ...` against `data/desk/`, never open `data/desk/.env`, never connect to 4002 from tests. Tests use `DeskStore(tmp_path / "desk.db")`, fake callers and fake executors.
- Phase 0 and Phase 1 are separate branches and merges. Phase 0: branch `desk-exit-sell-fix`, worktree `.claude/worktrees/desk-exit-sell-fix`. Phase 1: branch `desk-downtime-backfill`, worktree `.claude/worktrees/desk-downtime-backfill`, created from main **after** Phase 0 is merged.
- Before cutting either worktree: the spec and this plan are committed on main (a checkpoint commit the user approves), and `git status --short event_desk frontend` on main is empty.
- IBKR access: the backfill never opens its own connection to 4002. In the worker it fetches bars only through the worker's own `MarketDataService` (shared client and lock). The manual command is cache-only: missing bars → `NOT_SIMULATED_NO_DATA`.
- Backfill research runs are tagged `trigger_source = "downtime_backfill"`; filters added for the backfill key on that tag, so the historical `replay` command is unchanged.
- Run Python from the worktree root with the main tree's venv: `../../../.venv/Scripts/python.exe -m pytest <path> -q -p no:cacheprovider`. Lint: `../../../.venv/Scripts/ruff.exe check event_desk`.
- Frontend: `npm --prefix frontend test`, `npx --prefix frontend oxlint` (run inside `frontend/`), `npm --prefix frontend run build`. Lint baseline: exactly one warning, `DecisionsView.jsx` set-state-in-effect.
- Release-guard static scan: `DESK_REPO_ROOT=<worktree> ../../../.venv/Scripts/python.exe -m pytest event_desk/tests/test_release_guard.py -k static_scan -q -p no:cacheprovider`. New `event_desk/*.py` and `frontend/src/**` files must not contain any `release_guard.EXCLUDED_SYMBOLS` token; tests may.
- Gate: `[downtime_backfill] enabled = false` by default, `min_gap_minutes = 10`. Nothing in Phase 1 runs unless enabled **and** `execution.mode` is `paper_submit` or `log_only` **and** `execution.port == 4002`.
- The simulation path never calls an executor, never writes `orders`, `order_fills`, `position_watermarks`, `risk_checks`, or a live `events` row that is PENDING, and never cancels a K-line watch. The only order is §5.13's, created by the live worker.
- Order refs keep the `desk:` prefix: close orders use `desk:{research_id}:{SYM}:SELL`.
- Money and prices are `Decimal`; times are UTC `datetime` internally, New York only for display.
- Excluded symbols (`release_guard.is_excluded`) are skipped everywhere in Phase 1.
- Exact UI copy: `系統關閉 · AI 模擬補登`, `實際平倉（系統恢復後）· 不計入損益`, `實際仍持有 {n} 股，待平倉`, `已排程於下次開盤平倉`, `含 AI 模擬補登；與 IBKR 帳戶淨值不同`, `決策詳情（模擬）`.
- No P&L arithmetic in the frontend; it formats API strings only.
- `trading-safety-review` runs at the end of each phase before merge. Merges and the desk restart are the user's call.

## Review Focus

1. **Outage across a weekend, holiday or several days:** one TIME_STOP per trading date, none on non-trading days; EOD_EXIT only on trading days. Test: Task 5 `test_time_stop_skips_weekend`.
2. **Early-close session (13:00 New York):** EOD window comes from the calendar close, not 16:00. Test: Task 5 `test_eod_window_on_early_close`.
3. **Reconnect in the middle of a regular session:** simulated fills at or after the gap end are `SUPERSEDED_BY_LIVE`; the live desk's own exit stands. Test: Task 6 `test_fill_after_gap_end_is_superseded`.
4. **IB Gateway flapping:** gaps shorter than `min_gap_minutes` do nothing; two separate long gaps make two outages with different ids. Test: Task 3 `test_short_gaps_ignored_two_long_gaps_two_outages`.
5. **Shares added after the restart before the real sell:** FIFO matching uncounts only the simulated quantity; holdings passed to `build_trades` are reduced so no QTY_MISMATCH. Test: Task 10 `test_real_add_after_sim_exit_opens_new_trade`.

---

## Phase 0 — exit SELL validation fix (separate change, must be live before Phase 1 runs)

### Task 0: SELL decisions survive out-of-range sizing fields

Facts (read-only check, 2026-12-16): a SELL's quantity is `proposed_qty` or the full sellable position (`store.reserve_and_create_order`, store.py:1557-1564); `size_pct` is ignored for SELL. `llm.validate` (llm.py:83, check at 124-135) still rejects a SELL whose `size_pct` is outside 0–25. The raw AI answers are not stored, so the exact failing field is inferred, not confirmed. 3 of 13 live exit runs on 12-15/12-16 ended with no decision this way.

**Files:**
- Modify: `event_desk/llm.py:115-135` (`validate`)
- Modify: `event_desk/agent.py:47` (`PROMPT_VERSION`), `event_desk/agent.py:192-193` and `:252-253` (`event_system_prompt` text)
- Create: `event_desk/tests/test_sell_validate.py`

**Interfaces:**
- Produces: `llm.validate(obj, universe, held, max_pct) -> tuple[dict, list[str]]` (unchanged signature). For `SELL`: `size_pct`, `stop_pct`, `holding_days` outside their ranges are set to `0` and a line starting `note: ` is appended to the errors list; `conviction` outside 0–1 is clamped into 0–1 with a `note: `; non-numeric or non-finite values and `proposed_qty < 0` still reject. BUY/HOLD checks unchanged. Every rejection message names the field and value: `decision {i} ({sym}): {field} {value} is out of range {lo}-{hi}`.
- Produces: `agent.PROMPT_VERSION == "desk-agent-v3.5"`; the event prompt's decision schema says: `For SELL, size_pct, stop_pct and holding_days are not used; set them to 0. The desk sells all held shares unless you give proposed_qty.`

- [ ] **Step 1: Create the worktree** from main: `git worktree add .claude/worktrees/desk-exit-sell-fix -b desk-exit-sell-fix`.
- [ ] **Step 2: Write the failing tests** in `test_sell_validate.py`:
  - `test_sell_size_100_kept_as_zero`: `validate({"decisions":[{"symbol":"TMF","action":"SELL","size_pct":100,"conviction":0.7,"holding_days":1,"stop_pct":0,"evidence":["get_quote"],"rationale":"x"}]}, {"TMF"}, {"TMF"}, 25)` → one clean decision, `action == "SELL"`, `size_pct == 0.0`; errors has exactly one item and it starts with `note: decision 0 (TMF): size_pct 100`.
  - `test_sell_conviction_clamped`: conviction `70` → kept, `conviction == 1.0`, one `note: `.
  - `test_sell_negative_proposed_qty_rejected`: `proposed_qty: -5` → no decisions; error names `proposed_qty -5`.
  - `test_buy_size_over_max_still_rejected_with_field`: BUY UPRO `size_pct 100` → no decisions; errors == `["decision 0 (UPRO): size_pct 100.0 is out of range 0-25"]`.
  - `test_event_prompt_defines_sell_fields`: `"For SELL, size_pct, stop_pct and holding_days are not used" in agent.event_system_prompt(25, 8, "PAPER_SUBMIT", 90)`.
  - `test_prompt_version_bumped`: `agent.PROMPT_VERSION == "desk-agent-v3.5"`.
- [ ] **Step 3: Run** `../../../.venv/Scripts/python.exe -m pytest event_desk/tests/test_sell_validate.py -q -p no:cacheprovider` → FAIL (6 failures).
- [ ] **Step 4: Implement** the `validate` change, the prompt line and the version bump. Update any existing test that asserts the old text `a number is out of range` to the new message. Before adding `note:` lines, grep every reader of `errors_json` / the validate errors list (worker status and logging, `risk`, API decision detail, `frontend/src/event_desk/DecisionsView.jsx`) and confirm a non-empty list with only `note:` lines does not mark a run FAILED or show it as an error; if one does, return notes in a separate list instead. Add `test_note_only_run_is_ok`: `run_research` with a fake caller answering SELL TMF `size_pct 100` → status `OK`, one SELL decision.
- [ ] **Step 5: Run** the new file → PASS; then the whole desk suite `../../../.venv/Scripts/python.exe -m pytest event_desk/tests -q -p no:cacheprovider` → all pass; `ruff check event_desk` → clean.
- [ ] **Step 6: Commit** `event_desk/llm.py event_desk/agent.py event_desk/tests/` with message `event_desk: keep exit SELLs whose sizing fields are out of range (prompt v3.5)`.
- [ ] **Step 7: Run `trading-safety-review`** on the branch diff; fix blockers; report to the user. Merge and restart are the user's call; Phase 1 starts only after this is merged.

---

## Phase 1 — downtime backfill (branch `desk-downtime-backfill`)

### Task 1: Types, config gate and storage

**Files:**
- Create: `event_desk/backfill_types.py`
- Create: `event_desk/backfill_rules.py` (gate only in this task)
- Modify: `event_desk/config/desk.toml` (new section after `[profitability]`)
- Modify: `event_desk/store.py` (`_SCHEMA` 19-311, new methods)
- Create: `event_desk/tests/test_backfill_store.py`

**Interfaces:**
- Produces (`backfill_types.py`, frozen dataclasses):
  - `PositionState(symbol: str, qty: Decimal, avg_cost: Decimal, side: str, entry_order_ref: str, entry_research_id: str, entry_utc: datetime, stop_pct: float, holding_days: int, peak: Decimal | None)` — `peak` None means "derive from bars".
  - `OutageState(outage_id: str, gap_start: datetime, gap_end: datetime, basis: str, snapshot: dict, positions: tuple[PositionState, ...], spent: dict[tuple[str, str, str], datetime], stop_at: dict[str, datetime], skipped: dict[str, str])` — `spent[(sym, reason, ny_date)] = live event received_utc`; `stop_at[sym]` = time of the first real fill of that symbol inside the gap (simulate only before it); `skipped[sym]` = status for a symbol not simulated at all (`REAL_SELL_WORKING`, `REAL_POSITION_CHANGED`).
  - `Bar(start: datetime, o: Decimal, h: Decimal, l: Decimal, c: Decimal, source: str)` (5m unless stated).
  - `Trigger(symbol: str, reason: str, ny_date: str, trigger_utc: datetime, mark_price: Decimal, peak: Decimal | None, detail: str)`.
  - `SimFill(fill_utc: datetime, price: Decimal, basis: str)`; `basis` ∈ `next_5m_open`, `last_bar_close`, `next_session_open`.
  - `BackfillContext(exit_plans: dict[str, dict], quote_fn: Callable[[str], object | None])`.
- Produces (`backfill_rules.py`): `backfill_enabled(cfg: dict) -> bool` (enabled flag and paper mode and port 4002); `outage_id_for(gap_start: datetime) -> str` = `"out_" + gap_start.strftime("%Y%m%dT%H%M%SZ")`.
- Produces (`store.py`), tables in `_SCHEMA`:
  - `desk_heartbeat(name TEXT PRIMARY KEY, last_connected_poll_utc TEXT NOT NULL)`
  - `downtime_outages(outage_id TEXT PRIMARY KEY, gap_start_utc, gap_end_utc, detected_utc, basis, status, note, created_utc, updated_utc)`
  - `downtime_exits(id INTEGER PRIMARY KEY AUTOINCREMENT, outage_id, symbol, entry_order_ref, quantity TEXT, avg_cost TEXT, reason_code, ny_date, trigger_utc, trigger_detail, research_id, decision, status, fill_utc, fill_price TEXT, fill_basis, bars_source, prompt_version, model, close_order_ref, close_status, created_utc, updated_utc, UNIQUE(outage_id, symbol, reason_code, ny_date))`
  - methods: `set_heartbeat(self, now_utc: datetime) -> None`; `get_heartbeat(self) -> datetime | None`; `last_connected_snapshot_at_or_before(self, utc: datetime) -> dict | None` (source `ibkr_paper`, status CONNECTED); `upsert_outage(self, row: dict) -> None`; `insert_downtime_exit(self, row: dict) -> int | None` (None on duplicate key); `update_downtime_exit(self, row_id: int, **fields) -> None`; `list_downtime_exits(self, statuses: tuple[str, ...] | None = None) -> list[dict]`.

- [ ] **Step 1: Create the worktree** `.claude/worktrees/desk-downtime-backfill` on branch `desk-downtime-backfill` from main (after Phase 0 merge).
- [ ] **Step 2: Write failing tests** `test_backfill_store.py`:
  - `test_backfill_enabled_requires_flag_paper_and_port`: `{"downtime_backfill":{"enabled":True},"execution":{"mode":"paper_submit","port":4002}}` → True; flag False → False; port 4001 → False; mode `"live"` → False; section missing → False.
  - `test_heartbeat_roundtrip`: unset → None; set twice → latest.
  - `test_insert_downtime_exit_is_idempotent`: same (outage, symbol, reason, ny_date) twice → second returns None; `list_downtime_exits(("APPLIED",))` filters.
  - `test_last_connected_snapshot_at_or_before`: three snapshots (CONNECTED 18:10, DISCONNECTED 04:38, CONNECTED 04:54) → asking at 04:40 returns the 18:10 one.
- [ ] **Step 3: Run** → FAIL. **Step 4: Implement** types, gate, schema, methods; add to desk.toml: `[downtime_backfill]` / `enabled = false` / `min_gap_minutes = 10`. **Step 5: Run** → PASS, plus full suite. **Step 6: Commit** `event_desk: downtime backfill types, gate and tables`.

### Task 2: Point-in-time state capture

**Files:** Create `event_desk/backfill_state.py`; Test `event_desk/tests/test_backfill_state.py`.

**Interfaces:**
- Consumes: Task 1 store methods and types; `exits._exit_params`, `_effective_stop_pct`, `_max_holding_days` (exits.py:41-59).
- Produces: `entry_as_of(store, symbol: str, as_of_utc: datetime) -> dict | None` — same result shape as `exits._latest_entry_for_symbol` (exits.py:181) but only orders with `first_fill_utc <= as_of_utc`.
- Produces: `capture_outage_state(store, cfg: dict, *, gap_start: datetime, gap_end: datetime, basis: str) -> OutageState` — positions from `last_connected_snapshot_at_or_before(gap_start)` (STK, qty > 0, not excluded, symbol in `cfg["etfs"]`); `peak` = stored watermark `high_price` for the entry key only if its `updated_utc <= gap_start`, else None; `spent` from `events` rows with `event_type='POSITION_EXIT'` for those symbols.
  - Real activity in the gap (live `_sell_working` holds exits back the same way): a SELL working at gap start (desk orders in `ACTIVE_ORDER_STATUSES` created before gap start, plus the snapshot's open orders) reduces the simulated qty; if it covers the whole position the symbol is `skipped = REAL_SELL_WORKING`. A real fill of the symbol in `order_fills` inside the gap sets `stop_at`. If the first CONNECTED snapshot at or after gap end shows a smaller qty and no fill explains it (IBKR may not return executions from earlier days), the symbol is `skipped = REAL_POSITION_CHANGED`.
  - Called after the first reconcile that follows the reconnect (Task 9), so fills made while the desk was off are already in `order_fills` when IBKR returns them.

- [ ] **Step 1: Failing tests:**
  - `test_capture_uses_snapshot_before_gap`: snapshot at 18:10:53Z with FAZ 79 @ 40.22266125, later DISCONNECTED rows → one position, `qty == Decimal("79")`, `avg_cost == Decimal("40.22266125")`.
  - `test_entry_as_of_ignores_later_orders`: BUY filled 16:43Z and another BUY at 20:00Z, as_of 18:10Z → the 16:43Z order's ref; decision `stop_pct 2.5`, `holding_days 1` read from its research.
  - `test_peak_none_when_watermark_updated_after_gap`: watermark updated 04:38Z (after gap start) → `peak is None`; updated 18:09Z → `peak == Decimal("40.45")`.
  - `test_spent_records_received_time`: live event `ev_exit_SPXU_TRAILING_STOP_2026-12-15` received 18:07:43Z → `spent[("SPXU","TRAILING_STOP","2026-12-15")] == 18:07:43Z`.
  - `test_excluded_symbols_skipped`: a release-guard symbol in the snapshot is not in `positions` (use `release_guard.EXCLUDED_SYMBOLS` first element in the test).
  - `test_working_sell_at_gap_start_skips_symbol`: FAZ 79 held, desk SELL MKT/OPG 79 PRE_SUBMITTED created before gap start → `skipped["FAZ"] == "REAL_SELL_WORKING"`.
  - `test_real_fill_inside_gap_sets_stop_at`: real SELL fill of ERY at 14:30Z inside the gap → `stop_at["ERY"] == 14:30Z`.
  - `test_position_changed_without_fill_record_skips`: TZA 69 at gap start, 0 in the first CONNECTED snapshot after gap end, no fill row → `skipped["TZA"] == "REAL_POSITION_CHANGED"`.
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS. **Step 5: Commit** `event_desk: capture pre-outage positions, entries, peaks and spent exits`.

### Task 3: Gap detection

**Files:** Modify `event_desk/backfill_rules.py`; Test `event_desk/tests/test_backfill_rules.py`.

**Interfaces:**
- Produces: `find_gap(last_connected_utc: datetime | None, now_utc: datetime, min_gap_minutes: int) -> tuple[datetime, datetime] | None` — `(last_connected_utc, now_utc)` when the difference is greater than `min_gap_minutes`, else None; None when `last_connected_utc` is None.

- [ ] **Step 1: Failing tests:** `test_gap_found_over_threshold` (18:10:53Z → 04:54:07Z, 10 min → that pair); `test_short_gaps_ignored_two_long_gaps_two_outages` (9-minute gap → None; two 30-minute gaps → two pairs whose `outage_id_for` differ); `test_no_heartbeat_returns_none`.
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS. **Step 5: Commit** `event_desk: downtime gap detection`.

### Task 4: Replay data cut and isolation fixes (live path)

**Files:**
- Modify: `event_desk/market_data.py:391` (`get_timeframe_bars`, replay branch 414-439) and `:193-200` (`get_daily_bars`)
- Modify: `event_desk/agent.py:862-866` (`cancel_kline_watch` handler)
- Modify: `event_desk/store.py:1110` (`recover_stale_running_runs`), `:1077` (`get_past_research_pit`)
- Test: `event_desk/tests/test_backfill_isolation.py`

**Interfaces:**
- Produces: in replay, `get_timeframe_bars(..., as_of_utc=t, is_replay=True)` returns only bars with `bar_utc + timeframe <= t` (5m → 5 min, 1h → 60 min). Live behaviour unchanged.
- Produces: `get_daily_bars(symbol, as_of_date=d, limit=None, *, as_of_utc: datetime | None = None)` — when `as_of_utc` is given and is before session `d`'s close, the bar dated `d` is excluded. `agent._build_preloaded_context` passes `as_of_utc` in replay.
- Produces: `cancel_kline_watch` returns `{"skipped": "replay"}` and writes nothing when `is_replay`.
- Produces: `recover_stale_running_runs` and `get_past_research_pit` skip runs with `trigger_source = "downtime_backfill"` (other replay runs keep today's behaviour).
- Produces: in replay, every other read the AI can reach is cut at `as_of_utc`: news items (published ≤ as_of), the macro snapshot and market pulse (taken ≤ as_of), portfolio risk and `analytics.universe_diagnostics` (daily bars of sessions closed by as_of). Find each read from `_build_preloaded_context` (agent.py:997) and `_run_event_tool` (agent.py:618); where a read does not filter, add the filter, or give the backfill a `MarketDataService` whose `daily_bars_override` is already truncated (check that the override reaches all of these paths).

- [ ] **Step 1: Failing tests:**
  - `test_replay_excludes_forming_5m_bar`: cached bars at 20:40Z and 20:45Z, as_of 20:46Z → last bar 20:40Z.
  - `test_replay_daily_excludes_same_day_before_close`: daily bars for 12-14 and 12-15, `as_of_utc` 12-15T20:46Z → last bar 12-14; at 12-15T21:05Z → 12-15.
  - `test_cancel_kline_watch_noop_in_replay`: active watch stays active after the tool runs with `is_replay=True`.
  - `test_stale_recovery_skips_backfill_runs`: a `downtime_backfill` run with `started_utc` 10 h ago stays RUNNING; a plain replay run is still recovered as today.
  - `test_past_research_pit_excludes_backfill`.
  - `test_replay_news_and_macro_cut`: a news item published 20:50Z and a macro snapshot taken 21:10Z are not visible to a replay at 20:46Z.
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS, full suite. **Step 5: Commit** `event_desk: replay data cut excludes forming bars and same-day closes; replay runs isolated`.

### Task 5: Trigger replay (pure)

**Files:** Modify `event_desk/backfill_rules.py`; Test `event_desk/tests/test_backfill_triggers.py`.

**Interfaces:**
- Consumes: `PositionState`, `Bar`, `Trigger`; `calendar.session_bounds_utc`, `is_trading_day`; `exits._eod_lead_minutes`, `_last_planned_day`, `_eod_window`, `_trading_days_elapsed`, `_max_holding_days`, `_exit_params`.
- Produces: `initial_peak(pos: PositionState, bars_before_gap: list[Bar]) -> Decimal` — `pos.peak` if set, else max(avg_cost, highs of bars from entry to gap start).
- Produces: `find_triggers(pos: PositionState, bars: list[Bar], *, gap_start: datetime, gap_end: datetime, cfg: dict, spent: dict[tuple[str, str, str], datetime], peak: Decimal) -> list[Trigger]` — chronological, at most one per (reason, ny_date). Rules exactly as spec §5.5: bars considered are RTH bars whose `start >= gap_start` and `start + 5 min <= gap_end`; trigger time = bar end; per bar order STOP_LOSS, TRAILING_STOP (peak > cost), TAKE_PROFIT, then raise peak to bar high; TIME_STOP at New York midnight of each trading date inside the gap where elapsed ≥ max days; EOD_EXIT at `_eod_window(day, lead)[0]` when `day >= _last_planned_day(entry_utc, max_days)` and entry is before the window. A (reason, date) is skipped if `spent` has it with a time earlier than the trigger. Excluded symbols never reach here.

- [ ] **Step 1: Failing tests** (values from the 12-15 case):
  - `test_1215_faz_only_eod`: FAZ cost `40.22266125`, stop `2.5`, holding_days 1, side SHORT, peak `40.45`, entry 16:43:35Z; 5m bars 18:10Z–20:55Z with lows ≥ `39.75`; gap 18:10:53Z→04:54:07Z (next day) → exactly `[Trigger(reason="EOD_EXIT", trigger_utc=2026-12-15T20:45Z, ...)]`.
  - `test_stop_triggers_at_bar_end`: a bar 19:00Z with low ≤ stop level → STOP_LOSS at 19:05Z, mark = that low.
  - `test_trailing_uses_peak_before_bar`: bar high raises peak only after the bar's own checks.
  - `test_spent_reason_skipped_only_if_before_trigger`: SPXU TRAILING_STOP spent at 18:07:43Z → not emitted; FAZ STOP_LOSS spent at 12-16T04:38Z → still emitted for a 12-15 19:05Z touch.
  - `test_time_stop_skips_weekend` (Review Focus 1): entry Friday, holding_days 1, gap Fri 18:00Z → Tue 15:00Z → one TIME_STOP at Monday 00:00 New York (05:00Z), none Saturday/Sunday.
  - `test_eod_window_on_early_close` (Review Focus 2): an early-close date from the calendar → EOD at 12:45 New York.
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS. **Step 5: Commit** `event_desk: replay exit triggers over 5m bars`.

### Task 6: Simulated fill and SELL gate (pure)

**Files:** Modify `event_desk/backfill_rules.py`; Test `event_desk/tests/test_backfill_fill.py`.

**Interfaces:**
- Produces: `simulated_fill(trigger_utc: datetime, decision_utc: datetime, bars_by_session: dict[str, list[Bar]], gap_end: datetime) -> SimFill | None` — spec §5.8: decision during RTH → open of the first bar with `start >= decision_utc` in that session, else last bar close at session close (`last_bar_close`); decision outside RTH → first bar open of the next session (`next_session_open`); None when the fill time is at or after `gap_end` (caller records `SUPERSEDED_BY_LIVE`). `decision_utc` is computed by the caller as `trigger_utc + max(60 s, wall-clock research seconds)`.
- Produces: `sell_gate(*, symbol: str, held: dict[str, Decimal], already_sold: set[str], tools_used: int, require_tool: bool, kill_switch_on: bool) -> tuple[bool, str]` — reasons `NOT_HELD`, `ALREADY_SIMULATED`, `NO_TOOL`, `KILL_SWITCH`, or `""`.

- [ ] **Step 1: Failing tests:** `test_rth_fill_next_bar_open` (decision 20:45:55Z → bar 20:50Z open, basis `next_5m_open`); `test_rth_fill_after_last_bar_uses_close` (decision 20:56Z → last bar close, fill_utc 21:00Z); `test_offhours_fill_next_session_open` (decision 05:00:40Z → 14:30Z bar open); `test_fill_after_gap_end_is_superseded` (Review Focus 3: gap end 15:00Z, decision 15:02Z → None); `test_sell_gate_reasons` (one assertion per reason).
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS. **Step 5: Commit** `event_desk: simulated fill pricing and SELL gate`.

### Task 7: Research as the live desk would have asked

**Files:** Modify `event_desk/agent.py` (`run_research` 1192, `_build_preloaded_context` 997/1022, `_run_event_tool` 618/639-643, execution wording 1216); Test `event_desk/tests/test_backfill_research.py`.

**Interfaces:**
- Consumes: `BackfillContext` (Task 1).
- Produces: `run_research(*, event, store, market_data, holdings_snapshot, cfg, caller, clock=settings.utcnow, is_replay=False, review_caller_factory=None, backfill: BackfillContext | None = None) -> dict`. `backfill` is only honoured with `is_replay=True`; then: the system prompt uses the `PAPER_SUBMIT` wording (no order is ever created: research never calls the executor); the preload's held positions carry `backfill.exit_plans[sym]` where the live path would call `exits.position_plan`; the `get_quote` tool returns `backfill.quote_fn(sym)` serialized like a live quote (`source == "backfill_bar"`, not delayed; bid = ask = last = bar close). With `backfill=None` behaviour is byte-identical to today.

- [ ] **Step 1: Failing tests** (fake caller that records the prompt and returns a canned JSON with one tool call to `get_quote` then a SELL):
  - `test_backfill_prompt_uses_paper_wording`: captured system prompt equals the live one for `PAPER_SUBMIT` (compare with `event_system_prompt(..., "PAPER_SUBMIT", ...)`).
  - `test_backfill_preload_has_exit_plan`: preload JSON for FAZ includes `stop_level` from the context.
  - `test_backfill_quote_tool`: tool result `source == "backfill_bar"`, `bid == "39.99"`.
  - `test_backfill_none_unchanged`: replay without `backfill` still has `LOG_ONLY` wording and unavailable quote.
  - `test_backfill_research_row_is_replay`: `research_runs.is_replay == 1`, and no rows in `orders`.
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS, full suite. **Step 5: Commit** `event_desk: backfill research matches the live question`.

### Task 8: Orchestrator

**Files:** Create `event_desk/backfill.py`; Test `event_desk/tests/test_backfill_run.py`.

**Interfaces:**
- Consumes: Tasks 1-7; `llm.select_model(cfg, trigger_type="POSITION_EXIT", market_session=..., trigger_source="exit_monitor")` (llm.py:431); `replay._ReplayClock` (replay.py:18); `market_data.get_timeframe_bars(..., refresh=True)` for live fetch; `store.upsert_mtf_bars`.
- Produces: `run_backfill(*, store, cfg, market_data, caller_factory: Callable[[str], Callable], state: OutageState, clock=settings.utcnow, dry_run: bool = False, out: Callable[[str], None] | None = None) -> dict` — returns `{"outage_id", "status", "rows": [ {symbol, reason, status, decision, fill_price, fill_basis} ]}`. Steps: gate (`backfill_enabled`) → upsert outage `RUNNING`; ensure 5m bars per symbol (cache first; only in the worker, fetch through the worker's `MarketDataService`; the CLI never fetches; source priority `ibkr_paper` > `alpaca_iex` > yfinance); research gets a cache-only `MarketDataService` (no fetchers) whose `daily_bars_override` holds only sessions closed before the trigger; `skipped` symbols get their status row and no AI call; triggers at or after `stop_at[sym]` are dropped; the event dict carries `trigger_source = "downtime_backfill"`; no or partial bars → row `NOT_SIMULATED_NO_DATA`; triggers per symbol; group triggers by `trigger_utc`; every trigger in a group sees the same fixture (state snapshot minus symbols with an `APPLIED` row, `taken_utc` = trigger time); event dict id `ev_bf_{outage_id}_{SYM}_{REASON}_{date}` never inserted as PENDING; `run_research(is_replay=True, backfill=ctx, clock=_ReplayClock(trigger_utc), caller=caller_factory(model))`; wall-clock duration; for each SELL decision of a held symbol → `sell_gate` → `simulated_fill` → row `APPLIED` / `BLOCKED` / `SUPERSEDED_BY_LIVE`; trigger symbol without SELL → `HOLD` or `NO_DECISION`; outage → `DONE` / `PARTIAL` / `FAILED` / `NOTHING_TO_DO`. `dry_run` prints triggers and writes nothing. One research at a time.
- Produces: `backfill_cmd(argv: list[str], out=print) -> int` for `--from=<utc> --to=<utc> [--dry-run]` (registered in Task 9).

- [ ] **Step 1: Failing tests** (tmp store; cached bars; fake caller factory with canned answers):
  - `test_1215_eod_sell_applied`: FAZ state from Task 2's fixture, caller returns SELL FAZ → one `APPLIED` row, `fill_basis == "next_5m_open"`, fill 20:50Z.
  - `test_hold_spends_reason`: caller returns HOLD → row `HOLD`; no second EOD_EXIT run that date.
  - `test_failed_validation_counts_as_no_decision`: caller returns `decisions: []` with an error → `NO_DECISION`.
  - `test_sell_of_other_symbol_in_same_run_counts`: FAZ trigger run also SELLs ERY (held) → ERY `APPLIED`, its own ERY trigger later sees ERY removed from the fixture.
  - `test_same_moment_triggers_share_fixture`: two 20:45Z triggers; both captured fixtures contain both symbols.
  - `test_no_bars_not_simulated`: empty bars → `NOT_SIMULATED_NO_DATA`.
  - `test_rerun_is_idempotent`: second run adds no rows.
  - `test_dry_run_writes_nothing`.
  - `test_disabled_does_nothing`: gate off → returns status `DISABLED`, no rows, caller never called.
  - `test_no_executor_and_no_live_events`: no `orders` rows; no `events` row with status PENDING.
  - `test_backfill_run_sees_nothing_after_as_of` (end to end): a recording caller captures the system prompt, preload and every tool result of a 20:45Z trigger; the 12-15 daily close value and any bar stamped at or after 20:45Z appear nowhere in the captured text.
  - `test_skipped_and_stop_at_respected`: `skipped` symbols get a row with that status and no AI call; triggers at or after `stop_at[sym]` are dropped.
  - `test_cli_is_cache_only`: `backfill_cmd` with an empty cache never calls a fetcher and records `NOT_SIMULATED_NO_DATA`.
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS. **Step 5: Commit** `event_desk: downtime backfill orchestrator and CLI handler`.

### Task 9: Worker integration, CLI registration and logging

**Files:** Modify `event_desk/worker.py` (`check_exits_once` 530, `run_forever` 573-683), `event_desk/__main__.py` (`main` 496-533, usage docstring 13); Test `event_desk/tests/test_backfill_worker.py`.

**Interfaces:**
- Consumes: `find_gap`, `capture_outage_state`, `run_backfill`, store heartbeat methods.
- Produces: in `check_exits_once`, when the latest snapshot is CONNECTED `ibkr_paper` and ≤ 120 s old: (1) `gap = find_gap(store.get_heartbeat(), now, min_gap)` (no heartbeat yet → no gap; the first deploy just starts the heartbeat, and 12-15 uses the manual command); (2) if `gap` and `backfill_enabled(cfg)`: read the watermarks and other pre-outage state needed by Task 2 **before** `check_position_exits` and keep the gap as pending; (3) run exits as today; (4) after the next completed `reconcile_once`, call `capture_outage_state(...)` and submit `run_backfill(state=...)` to a new single-thread `ThreadPoolExecutor` owned by the worker, using the worker's own `MarketDataService` for fetches; (5) `store.set_heartbeat(now)`.
- Produces: `python -m event_desk backfill --from=<utc> --to=<utc> [--dry-run]` → `backfill.backfill_cmd`.
- Produces: `worker.log` INFO lines: `downtime gap detected: start=… end=… basis=…`, `backfill trigger SYM REASON at …`, `backfill result SYM REASON status=… decision=… basis=…`, `backfill outage … status=… rows=n`. No prices or headlines.

- [ ] **Step 1: Failing tests:** `test_gap_detected_captures_before_exits` (spy order: watermark read before `check_position_exits`); `test_backfill_starts_after_reconcile` (no `run_backfill` submit until a `reconcile_once` completes after the gap); `test_no_heartbeat_no_gap`; `test_backfill_runs_off_main_thread` (main poll returns before the fake caller finishes); `test_heartbeat_set_only_when_connected`; `test_disabled_no_capture`; `test_cli_backfill_registered` (`main(["backfill"])` without args → usage, exit 2).
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS, full suite. **Step 5: Commit** `event_desk: worker runs downtime backfill after reconnect`.

### Task 10: Trade history swap and API fields

**Files:** Modify `event_desk/trades.py` (`build_trades` 356, `_Trade.serialize` 271-327, `summarize` 485), `event_desk/api.py` (`_trades_context` 399-423, detail route markers 722-735); Test `event_desk/tests/test_trades_backfill.py`.

**Interfaces:**
- Produces: `trades.apply_backfill(fills: list[dict], rows: list[dict], holdings: dict[str, Decimal] | None) -> tuple[list[dict], dict[str, Decimal] | None, dict[str, dict]]` — adds one SELL fill per `APPLIED` row (`fill_id = f"bf:{row_id}"`, `order_ref = f"backfill:{row_id}"`, `research_id`, `filled_qty`, `fill_price`, `fill_utc`, `simulated = True`); removes FIFO the real SELL quantity of that symbol after the simulated fill time until the row's quantity is matched (partial fills split; the remainder keeps its fill_id); returns counted fills, holdings reduced by each row's still-unmatched quantity, and `annotations[f"bf:{row_id}"] = {"row": row, "uncounted": [{fill_id, qty, price, fill_utc}], "unmatched_qty": Decimal}`.
- Produces: `trades.backfill_unmatched(fills: list[dict], rows: list[dict]) -> dict[int, Decimal]` (row id → unmatched qty; used by Task 11).
- Produces: `build_trades(fills, marks, *, holdings=None, holdings_utc=None, backfill: dict[str, dict] | None = None)`; a trade whose exit is a `bf:` fill gets `backfill = {"label": "系統關閉 · AI 模擬補登", "outage_id", "gap_start_utc", "gap_end_utc", "reason_code", "research_id", "fill_basis", "uncounted": [...], "still_held_qty": str}`; that leg gets `simulated: True`. `summarize(...)` adds `includes_backfill: bool`.
- Produces: `_trades_context` reads `store.list_downtime_exits(("APPLIED",))`, drops excluded symbols, calls `apply_backfill` right after `split_fills`, and feeds the counted fills and adjusted holdings to `build_trades` and `day_series`. Detail markers: simulated fill `{"kind": "FILL_SELL", "simulated": True}`; uncounted fills `{"kind": "FILL_SELL", "counted": False}`.

- [ ] **Step 1: Failing tests:**
  - `test_sim_exit_replaces_real_sell`: BUY 79 @ 40.21, sim SELL 79 @ 39.99 at 12-15T20:50Z, real SELL 79 @ 40.30 at 12-16T14:30Z → one CLOSED trade, `pnl_usd == "-17.38"` (79 × (39.99 − 40.21)), `backfill.uncounted` has the 79 real shares.
  - `test_real_add_after_sim_exit_opens_new_trade` (Review Focus 5): sim SELL 100 at t1, real BUY 20 at t2, real SELL 120 at t3, broker holds 0 → two trades, the second closed by 20 of t3; no `QTY_MISMATCH`.
  - `test_unmatched_reduces_holdings`: no real SELL yet, broker holds 105 → adjusted holdings 0; `still_held_qty == "105"`.
  - `test_quantity_conserved`: counted real SELL qty + uncounted == original real SELL qty.
  - `test_api_trades_route_still_read_only` (extend test_trades_api.py:78-92 pattern) and `test_api_marks_simulated_markers`.
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS, full suite. **Step 5: Commit** `event_desk: count simulated exits in trade history, uncount the late real sell`.

### Task 11: Close leftover real shares at the next open (testing mode only)

**Files:** Modify `event_desk/worker.py` (new method, called from `check_exits_once` after exits); Test `event_desk/tests/test_backfill_close.py`.

**Interfaces:**
- Consumes: `trades.backfill_unmatched`, `store.list_downtime_exits(("APPLIED",))`, `store.reserve_and_create_order` (store.py:1444; it already caps a SELL at held − reserved and rejects duplicate intents), `self.executor.submit_order(order_req, store)` (ibkr.py:824), `calendar.moo_cutoff_utc`, the kill-switch check used at risk.py:213.
- Produces: `DeskWorker.send_backfill_closes_once(self) -> list[dict]` — only when `backfill_enabled(cfg)` **and** `execution.mode == "paper_submit"` **and** the worker was not started with `no_submit` (store the flag on `self` in `run_forever`), snapshot CONNECTED ≤ 120 s and not `readonly_only`, kill switch off; submission happens under `self._exec_lock`; for each APPLIED row with `close_order_ref` null and unmatched qty > 0: qty = min(unmatched, held − working SELLs); 0 → skip; else one `MKT`/`OPG` SELL for the next session (past `moo_cutoff_utc` → the following session), intent key `backfill_close:{row_id}`, order ref `desk:{research_id}:{SYM}:SELL`, a `risk_checks` row with `decision_status APPROVED` and reason `BACKFILL_CLOSE`; then submit; store `close_order_ref` / `close_status` on the row. Logs `backfill close SYM qty=… session=…`.

- [ ] **Step 1: Failing tests** (fake executor): `test_close_sent_for_unmatched` (held 105, no working SELL → one MKT/OPG order qty 105, ref `desk:{rid}:TMF:SELL`); `test_close_capped_by_working_sells` (working SELL 79 for FAZ held 79 → nothing sent); `test_close_not_sent_twice`; `test_close_respects_kill_switch`; `test_close_after_cutoff_targets_following_session`; `test_close_disabled_outside_testing_mode`; `test_close_not_sent_in_log_only`; `test_close_not_sent_with_no_submit`; `test_close_not_sent_on_readonly_snapshot`.
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS, full suite. **Step 5: Commit** `event_desk: close leftover shares of filled-in exits at the next open (testing mode)`.

### Task 12: Frontend labels and notes

**Files:** Modify `frontend/src/labels.js` (after `LEG_ROLE` 241-246), `frontend/src/event_desk/trades/timeline.js` (`buildTimeline` 37), `trades/TradesTable.jsx` (chip 70-73), `trades/TradeModal.jsx` (timeline 337-377, link 359-366), `trades/TradeSummary.jsx` (note 57-61), `event_desk/positions/PnlCard.jsx` (tiles 155-178); Tests `frontend/tests/timeline.test.js`, `frontend/tests/labels.test.js`.

**Interfaces:**
- Consumes: Task 10 fields (`trade.backfill`, leg `simulated`, `summary.includes_backfill`).
- Produces: `labels.js` exports `BACKFILL_LABEL = '系統關閉 · AI 模擬補登'`, `BACKFILL_UNCOUNTED = '實際平倉（系統恢復後）· 不計入損益'`, `backfillStillHeld(n) => \`實際仍持有 ${n} 股，待平倉\``, `BACKFILL_CLOSE_SCHEDULED = '已排程於下次開盤平倉'`, `BACKFILL_NOTE = '含 AI 模擬補登；與 IBKR 帳戶淨值不同'`, `DECISION_SIM = '決策詳情（模擬）'`.
- Produces: `buildTimeline(legs, decisions, backfill = null)` — a simulated leg's row gets `badge: BACKFILL_LABEL` and link text `DECISION_SIM`; each `backfill.uncounted` item adds a row `{roleLabel: BACKFILL_UNCOUNTED, counted: false}` sorted by time; a non-zero `still_held_qty` adds a final row with `backfillStillHeld(n)` (and `BACKFILL_CLOSE_SCHEDULED` when `backfill.close_status` is set).

- [ ] **Step 1: Failing tests:** `buildTimeline marks simulated exit` (badge and link text exact), `buildTimeline adds uncounted real sell row`, `buildTimeline still-held row`, `labels export exact copy` (string equality for all six).
- [ ] **Step 2: Run** `npm --prefix frontend test` → FAIL. **Step 3: Implement** the exports, `buildTimeline`, the table chip (render `BACKFILL_LABEL` when `trade.backfill`), modal rows, and the `BACKFILL_NOTE` line in TradeSummary and PnlCard when `summary.includes_backfill`. **Step 4: Run** tests → PASS; oxlint → baseline only; build → OK; static scan → PASS. **Step 5: Commit** `frontend: show AI backfill exits and uncounted real sells`.

### Task 13: Phase 1 verification, safety review and docs

**Files:** Modify `event_desk/RISK_POLICY.md` (new section "Downtime backfill (testing mode)": gate, no-order simulation, §5.13 close order, what counts in 交易紀錄).

- [ ] **Step 1: Run** the full desk suite, ruff, frontend test/lint/build and the static scan (commands in Global Constraints) → all pass; paste outputs.
- [ ] **Step 2: Run `trading-safety-review`** on `git diff main...desk-downtime-backfill`; fix blockers in a follow-up commit; re-run Step 1.
- [ ] **Step 3: Write the RISK_POLICY.md section; commit** `event_desk: document downtime backfill`.
- [ ] **Step 4: Hand to the user** (their calls): merge; set `[downtime_backfill] enabled = true`; restart the desk; then run `python -m event_desk backfill --from=2026-12-15T18:10:53Z --to=2026-12-16T04:54:07Z --dry-run`, read its triggers (expected: five EOD_EXIT at 20:45Z), then the same without `--dry-run`, and check the 交易紀錄 tab.
- [ ] **Step 5: Run `backtest-check`** on the first 12-15 backfill output (the simulated P&L is a backtest-style number), or record that the user waived it.
