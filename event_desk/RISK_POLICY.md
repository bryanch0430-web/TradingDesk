# Desk Risk & Execution Policy

This document records the exact risk definitions inherited from `event_desk/ibkr.py` and `event_desk/config/desk.toml`, together with the event-driven execution guards added in this refactor. Existing risk formulas are preserved verbatim so strategies are never silently altered.

## 1. Existing Risk Definitions (Preserved)

1. **Single-Symbol Position Cap (`max_position_pct = 25`)**
   - **Denominator**: `NetLiquidation` (`nlv`) from the IBKR account summary (`USD` / `BASE`).
   - **Formula**:
     `existing_long_value + active_reserved_buy_notional_for_symbol + new_buy_notional <= nlv * (max_position_pct / 100)`
   - Existing position value is evaluated at the sizing price (`limit_price` for intraday `LMT`, or daily `close` for `MKT/OPG`).
   - In-flight / active BUY reservations (`PENDING_SEND`, `PRE_SUBMITTED`, `SUBMITTED`, `PARTIALLY_FILLED`, `PENDING_RECONCILE`) and open broker orders count toward the symbol's room.

2. **Total Available Funds Cap (`MAX_TOTAL_BUY_PCT = 100`)**
   - **Formula**:
     `budget = min(AvailableFunds, NetLiquidation * (max_total_buy_pct / 100)) - sum(active_reserved_buy_notional)`
   - Uses IBKR `AvailableFunds` (not `BuyingPower` and not `TotalCashValue`), matching the original `event_desk/ibkr.py:plan_orders`.
   - Concurrent BUY proposals atomically deduct from `budget` inside SQLite `BEGIN IMMEDIATE` transactions so two proposals cannot spend the same dollars.

3. **No Shorting**
   - `BUY` is permitted only for symbols in the configured 26-ETF universe (`event_desk/config/desk.toml`).
   - `SELL` is permitted only up to `held_qty - active_reserved_sell_qty_for_symbol`. Concurrent SELL proposals cannot oversell a holding.
   - `SHORT` is rejected by both schema validation (`event_desk/llm.py`) and the independent risk engine (`event_desk/risk.py`).

4. **30% Drawdown Stop (`max_drawdown_pct = 30`)**
   - **Baseline**: The first-seen `NetLiquidation` recorded once in `data/desk/paper_baseline.json` (delete that file manually to reset the baseline).
   - **Trigger**: `nlv < baseline * (1 - max_drawdown_pct / 100)`.
   - When triggered, **all** order submissions (both `BUY` and `SELL`) are blocked both in `risk.py` and in the pre-submit re-check (`authz.verify_for_submit`) inside `PaperExecutor.submit_order` until the drawdown recovers or the baseline is manually reset.

5. **Kill Switch (`STOP_ORDERS`)**
   - `python -m event_desk kill` writes `data/desk/STOP_ORDERS`; `python -m event_desk unkill` deletes it.
   - Checked both during risk evaluation and immediately before `PaperExecutor.submit_order` connects and again right before `placeOrder`. If enabled after a proposal is approved but before submission, submission is blocked and logged.

6. **Non-USD Base Currency Accounts (e.g., IBHK `HKD`)**
   - When IBKR `accountSummary` reports values in a non-USD base currency, `event_desk/ibkr.py` looks up `$LEDGER-ExchangeRate` (`currency == "USD"`) from `accountValues` and converts `NetLiquidation`, `AvailableFunds`, `TotalCashValue`, `BuyingPower`, and `GrossPositionValue` into USD so all 26 USD-denominated ETF sizing and 25% caps operate in USD.
   - If the USD exchange rate is missing or non-positive, `desk` refuses to treat native currency as USD and blocks new orders.

## 2. Broker & Account Isolation & Single Authorization Gate

- Host is fixed to `127.0.0.1` and port is fixed to `4002` (IB Gateway paper). Any other port raises `BrokerError` before connecting.
- Every managed account must start with `"DU"`, there must be exactly one managed account, and it must match the configured paper account (`DESK_PAPER_ACCOUNT` env var or `execution.paper_account` in `desk.toml`) when submitting orders.
- **Single Execution Authorization Gate (`event_desk/authz.py`)**:
  - `PaperExecutor.submit_order` ONLY accepts an `authz.AuthorizedTradeIntent` issued inside `risk.evaluate_and_reserve` + `store.reserve_and_create_order` (`BEGIN IMMEDIATE` transaction, persisted in `trade_authorizations` and bound via `auth_id` + `source_mode = "live"` on `orders`).
  - Only `source_mode = "live"` can be authorized; `replay`, `backfill`, `manual`, `log_only`, or raw dicts are unconditionally refused.
  - Uncapped `BUY MKT/OPG` (`NEXT_SESSION_MOO` on `BUY`) is permanently forbidden by both `risk.py` and `authz.py`; allowed shapes are `("BUY", "LMT", "DAY")`, `("SELL", "LMT", "DAY")`, and `("SELL", "MKT", "OPG")`.
  - Immediately before connecting to IBKR, `authz.verify_for_submit` re-verifies `STOP_ORDERS`, `drawdown_halted` (fail-closed if unknown), intent expiry, `config_hash` drift, and exact match against the stored `orders` row.
  - Legacy `run` and `step` pipelines are restricted to `LOG_ONLY`; `ibkr.submit()` is disabled and refuses to transmit orders.
- Holdings queries use a read-only connection (`CLIENT_ID_READ = 731`). Only `PaperExecutor` opens a writable connection (`CLIENT_ID_TRADE = 732`).
- The ETF NAV research tool uses its own read-only connection (`CLIENT_ID_NAV = 733`, connect timeout 5 s) under its own lock, so it never blocks or collides with 731 / 732.
- If IB Gateway is configured in Read-Only API mode (error `321`), `desk` reports `CONNECTED_READONLY_ONLY` and refuses submission without altering Gateway settings.
- Live trading is impossible; historical replay (`is_replay=True`) and `--no-submit` never invoke `PaperExecutor`.

## 2A. Single-Machine Stability, Worker Lease & SQLite Safety

- **Cross-Process Worker Lease (`event_desk/lease.py`)**:
  - `DeskWorker` acquires an exclusive lease (`worker_lease` table with `worker_instance_id`, monotonic `lease_generation`, and `lease_expires_utc`, default TTL `90s`, renewed every `15s`) before startup recovery, reconciliation, or event processing. A second concurrent worker refuses to start (`LeaseHeld`).
  - `PaperExecutor.submit_order` enforces `assert_lease_held` right before broker connect and right before `placeOrder`; losing the lease (`LeaseLost`) halts broker writes immediately.
- **Startup Order & Crash Recovery (`event_desk/store.py`, `event_desk/worker.py`)**:
  - On startup, after acquiring the lease, the worker first transitions any non-replay orders left in `PENDING_SEND` to `PENDING_RECONCILE` (never re-sent blindly), marks orphaned `RUNNING` research runs / `PROCESSING` events from prior lease generations as `INTERRUPTED` / `FAILED`, and runs `reconcile_once()` **before** polling news or claiming pending events.
- **SQLite Durability & Online Backup (`event_desk/sqlite_guard.py`, `event_desk/backup.py`)**:
  - `DeskStore` applies `PRAGMA synchronous=FULL`, tracks schema migrations via `PRAGMA user_version` (`SCHEMA_VERSION = 1`, fail-closed on newer versions), and logs a startup warning when the Python runtime's SQLite version lacks the WAL-reset fix (`3.51.3+`, `3.50.7+`, `3.44.6+`).
  - `python -m event_desk backup` uses `sqlite3.Connection.backup()` with `PRAGMA integrity_check`, `PRAGMA foreign_key_check`, and `.sha256` manifest. `python -m event_desk restore` refuses to run while a worker lease is held and unconditionally creates/preserves `STOP_ORDERS` as its first action.

## 3. Event-Driven Execution Policies

1. **Intraday News (`RTH`, 09:30–16:00 ET, adjusted for early closes)**
   - Uses a fresh quote (`available=True`, `is_delayed=False`, age <= `intraday.max_quote_age_seconds`, spread <= `intraday.max_spread_bps`). Missing, stale, or delayed quotes reject the order; yesterday's close is never substituted.
   - Checks proposal freshness (`now - decision_utc <= intraday.proposal_ttl_seconds`).
   - Sends a protective marketable limit order (`LMT`, `tif="DAY"`, `outsideRth=False`):
     - `BUY`: `limit_price = ceil_tick(ask * (1 + limit_slippage_bps / 10000))`
     - `SELL`: `limit_price = floor_tick(bid * (1 - limit_slippage_bps / 10000))`
   - Unfilled intraday orders past `cancel_after_seconds` are cancelled during reconciliation (`cancelOrder` only inside `event_desk/ibkr.py` for `desk:` orders).

2. **Pre-Market / After-Hours / Closed News & Off-Hours `BUY` Signals (`extended_hours_enabled = false`)**
   - AI research runs immediately upon arrival, but no extended-hours order and no uncapped `BUY MKT/OPG` (MOO) order is ever sent.
   - Any off-hours `BUY` proposal (whatever the trigger: `NEWS`, `KLINE_ALERT`, `MTF_SETUP`, `KLINE_WATCH`, `POSITION_EXIT`, `REVALIDATE_RTH`), and any off-hours `SELL` from `NEWS`, `MTF_SETUP`, `KLINE_WATCH` or `REVALIDATE_RTH`, is marked `DEFERRED` (`DEFER_TO_RTH`) and scheduled for RTH re-validation (`REVALIDATE_RTH`) after the next XNYS RTH open (`revalidate_delay_seconds`), where freshness, fresh live quote, holdings, and risk are re-evaluated for a marketable `LMT/DAY`.
   - **Origin survives re-deferral** (`risk._revalidation_payload`): the first deferral writes `original_event_type`, `original_published_utc`, `original_received_utc` into the payload, and a re-deferral (a `REVALIDATE_RTH` handled off-hours again) writes `first_scheduled_rth_utc`. None of these is ever overwritten. A row without `original_event_type` is treated as `NEWS` if its payload has `news_id`, otherwise as unknown origin.
   - **Freshness gate** (`risk.revalidation_expiry_reason`), applied to every `REVALIDATE_RTH` `BUY` and `SELL` reaching `INTRADAY_LMT` / `EXTENDED_LMT`, any origin. Any failure records `EXPIRED` and no order:
     - Age: `now - (event.published_utc or event.received_utc) > pre_post_max_news_age_hours` (the pre-Phase-1 rule, unchanged). The same limit is also measured from the oldest of `original_published_utc`, `original_received_utc`, `published_utc`, `received_utc` in the payload, so a re-deferral never resets the clock. For non-news origins the row's `received_utc` is the deferral time, so the limit runs from the deferral or the original signal, whichever is older. Applies to `NEWS`, `MTF_SETUP`, `KLINE_WATCH` and unknown/legacy origins; not to `KLINE_ALERT` (below).
     - Scheduled day: NY date of `now` later than the NY date of the earliest `scheduled_rth_utc` / `first_scheduled_rth_utc`.
     - Fail closed: `published_utc` and `received_utc` both missing, `scheduled_rth_utc` missing, any of these timestamps unparseable, or a `NEWS` origin with no origin time in its payload.
   - **`KLINE_ALERT` origin exception (only this origin, decided by the user).** A post-close daily K-line alert is deferred around 21:00-22:00Z and revalidated just after the next open (about 14:31Z), about 16.5 h later, so the 16 h news clock would always expire it. Before Phase 1 this signal was an unpriced `MKT/OPG` order, to which the news clock never applied. For a `REVALIDATE_RTH` whose origin is `KLINE_ALERT`:
     - The age limit does not apply. All fail-closed timestamp checks above still apply.
     - Valid only on the first scheduled trading day: the NY date of `now` must equal the NY date of the earliest `scheduled_rth_utc` / `first_scheduled_rth_utc` (a first deferral only writes `scheduled_rth_utc`; `first_scheduled_rth_utc` exists only after a re-deferral), and `now` must not be before that scheduled time. A later day, an earlier day, or a time before the schedule records `EXPIRED`. Missing or unparseable schedule records `EXPIRED`.
     - Never deferred a second time and never sent off-hours (`risk.evaluate_and_reserve`, before the `DEFER_TO_RTH` re-queue): if it is handled outside RTH (pre-market, after the close or an early close, a closed day), or `extended_hours_enabled` would give `EXTENDED_LMT`, it records `EXPIRED`, no new `REVALIDATE_RTH` row is written, and no order is sent. This applies to `BUY` and `SELL` proposals.
     - Inside RTH it goes through the same `INTRADAY_LMT` path as any other trigger: proposal TTL, fresh live quote (never the alert's close), spread and limit caps, kill switch, drawdown and the atomic reservation.
     - **`bar_date` rule** (`risk.kline_alert_valid_session`): the only valid session of a `KLINE_ALERT` is the first XNYS trading session after the alert's payload `bar_date` (exchange calendar: weekends, holidays and half-days included; e.g. a 11-25 bar before the 11-26 holiday is valid only on the 11-27 half day). The schedule is set when the event is deferred, which can be days after the bar if the alert sat `PENDING` (worker down, research retried, manual redo), so the schedule alone is not enough. At revalidation the NY date of `now` must equal that session in addition to the scheduled-day checks above. At the first deferral of a `KLINE_ALERT` `BUY`, if the next RTH open is not that session, it records `EXPIRED` instead of deferring (no `REVALIDATE_RTH` row, no order). `bar_date` missing, unparseable or later than now's NY date records `EXPIRED`. `bar_date` is copied unchanged into every `REVALIDATE_RTH` and redo payload.
     - Known gap (not changed here): a `KLINE_ALERT` first evaluated during RTH goes straight to `INTRADAY_LMT` without the `bar_date` check.

3. **Off-Hours `SELL` via `NEXT_SESSION_MOO` (`POSITION_EXIT`, `KLINE_ALERT`, other triggers; `SELL` only)**
   - Which triggers (`risk.evaluate_and_reserve`): an off-hours `SELL` whose trigger is `POSITION_EXIT`, `KLINE_ALERT`, or any trigger not handled in item 2 (`NEWS`, `REVALIDATE_RTH`, `MTF_SETUP`, `KLINE_WATCH` are deferred instead) gets `NEXT_SESSION_MOO`, i.e. `SELL MKT / OPG`. So a post-close K-line alert that leads the AI to sell a held fund sends a `SELL MKT/OPG` for the next session, not a deferred `LMT`. The `KLINE_ALERT` `bar_date` rule in item 2 is not applied to this `SELL` path.
   - Uses `exchange_calendars` (`XNYS`) to find the next valid trading day (`next_moo_session_date`), skipping weekends and US market holidays, and accounting for early-close sessions.
   - Submits `SELL MKT / OPG` orders only for `SELL` exits before `moo_cutoff_minutes_before_open` and within `moo_proposal_ttl_hours`. Off-hours `BUY` never takes this path.

4. **Idempotency & Disconnect Handling**
   - Every trading intent has a deterministic `intent_key` (`<root_event_id>:<symbol>:<action>`) and `order_ref` (`desk:<research_id>:<symbol>:<action>`).
   - Duplicate news, worker restarts, or event replays never create a second order for the same `intent_key`.
   - If a disconnect or timeout occurs after `placeOrder`, the order is marked `PENDING_RECONCILE` and reconciled with IBKR open orders and executions before any further action — never blindly re-sent.
   - Read-only evidence after `placeOrder` (`ibkr._readonly_rejection_of_this_order`): the row becomes `BLOCKED` (terminal, reservation released) only when the evidence is tied to this order (an error whose `reqId` equals its `orderId`, or the trade's own log) and the trade's own status shows it is not working (`Inactive` / `Cancelled` / `ApiCancelled` / `Rejected`) with no fills. A 321 or a "read-only" text for another request, or any doubt, leaves it `PENDING_RECONCILE` with its reservation held.
   - If processing of an event aborts with an error (not a lost lease), rows of that research never passed to `submit_order` are ended `BLOCKED` if still `PENDING_SEND`; a lost lease (from any thread) stops the worker from claiming further events.

## 4. AI Decision Guards (before the risk engine)

These run inside the research, after the model's final answer and before `event_desk/risk.py`. They can only turn a BUY into a smaller BUY or into HOLD; SELL and HOLD decisions are never changed. They add to the limits in section 1 and replace none of them. A blocked BUY is stored as `action = HOLD`, `size_pct = 0`, with `blocked_reason` and an `errors` line.

1. **Schema validation** (`llm.validate`, unchanged): universe, held symbols, `max_position_pct`.
2. **Evidence grounding** (v2.9, `llm.ground_buy_evidence`):
   - A BUY must cite at least one id-shaped value that appears in this run's data (trigger, preloaded context, tool results), or the name of a tool that returned successfully.
   - Keys, plain tickers, status and verdict words, liquidity flags (`THIN_TOUCH`, `WIDE_SPREAD`, …), source labels (`ibkr_paper`, …), timeframes and the model's own replies do not count.
   - A tool result that is an error (`{"error": …}`) or has no data (`"available": false`, e.g. `get_rebalance_flow` without AUM) counts neither as data nor as a called tool.
   - Separate from this gate, `risk.py`'s `require_tool_before_trade` still counts any tool call stored with status `OK` (unchanged), including one that returned `"available": false`.
3. **Pre-trade risk review** (v3.0, `event_desk/risk_review.py`, `[llm.risk_review]` in `desk.toml`):
   - A second, skeptical LLM call sees only the proposed BUYs plus a compact risk context (holdings, `portfolio_risk`, stats, macro calendar, regime). It answers per symbol `APPROVE`, `REDUCE` (with a smaller `size_pct`) or `VETO`.
   - `REDUCE` can only lower the size. A size ≥ the original counts as `APPROVE`; a size ≤ 0 counts as `VETO`.
   - **Fail-closed** (`fail_closed = true`, the default, also used when the key is missing or unreadable): a reviewer error, a timeout, an unparsable reply, an unknown verdict, a missing review, or a crash while building the prompt all turn that BUY into HOLD.
   - **Time budget:** `remaining = stale-run cutoff − 60 s − time since the research started` (counted from the same moment as `started_utc`, preload included). The cutoff is `max(300, 2 × worker.research_timeout_seconds)`; one function, `agent.stale_cutoff_seconds`, serves both the worker and the review.
     - With `remaining < 10 s`, the review is not called and the BUY becomes HOLD.
     - Otherwise the review's timeout is `min(timeout_seconds = 45, remaining)`.
     - This keeps a run from being marked `INTERRUPTED` mid-review.
   - **Proposal age:** `decision_utc` is stamped before the review, so review time counts toward `intraday.proposal_ttl_seconds = 60` (`risk.py:282`). A slow but approving review can make an RTH proposal `EXPIRED`; it is then rejected, never sent late. Watch for `EXPIRED` rejects after the restart.
   - **Model:** the research's routed model unless `[llm.risk_review].model` is set. An injected caller (tests) is reused and a real one is never built for it.
   - **Legacy and manual paths:** the legacy `run_loop` path reviews with its own caller. The manual `python -m event_desk step` path has no model caller, so the review is skipped there and an `errors` line says so.
   - **Cost:** one extra LLM call per research that has at least one BUY. The prompt is about 2.3k characters of system text plus at most 6000 characters of context.
4. **Model isolation** (v2.9): Claude CLI calls run with `--tools "" --strict-mcp-config` from an empty temporary directory, with secret environment variables removed, so the model cannot reach MCP servers, files or tools outside the desk's own tool list.

## 5. Advisory Research Tools (v3.0)

These are information for the model only. Nothing in `risk.py` enforces them. In particular there is no hard theme or correlation-cluster cap yet; adding one is an open decision for the user.

| Tool | Answers | Data / limits |
|---|---|---|
| preloaded `portfolio_risk`, tool `get_portfolio_risk {candidates}` | Book view: position weights, correlated clusters (60-day Spearman ≥ `cluster_corr = 0.8` = one bet), vol-targeted room per candidate (`candidate_room.vol_target_max_pct`), simple stress loss, drawdown room vs `paper_baseline.json` | Local daily-bar cache, only sessions already closed at `as_of` (no same-day close in an intraday replay). Inverse funds (`side = "SHORT"`) count as negative exposure. Release-guard symbols are dropped from the holdings. Replay ignores the live `paper_baseline.json`. Stress ignores compounding. `data_warnings` flags suspicious bars. |
| `get_implied_move {symbol, horizon_hours?}` | Options-implied 1σ move of the underlying to the next macro event (or the given horizon), times the ETF's leverage, vs HV20 | Same options source as the existing options-sentiment tool. Leverage compounding ignored. |
| `get_rebalance_flow {theme_or_symbol}` | ESTIMATED end-of-day rebalance flow of leveraged and inverse funds in a theme: AUM × (L² − L) × today's return; bull and inverse funds trade the same direction | Needs fund AUM. `fetch_aum = false` by default because Massive's ETF AUM coverage is unverified and shares the 5 calls/min key limit. Without AUM in `[rebalance_flow.aum_usd_override]`, funds are listed as missing. Inverse funds get leverage −L (`side = "SHORT"`). Minutes to close follow the XNYS calendar (holidays, 13:00 early closes). Not available in replay. |
| `get_liquidity {symbol, proposed_notional?}` | Spread bps, touch depth in $ (bid/ask size × price), ADV20 in $, minutes to close, order as % of ADV and × touch; flags `WIDE_SPREAD` (threshold `intraday.max_spread_bps`), `THIN_TOUCH`, `LARGE_VS_ADV`, `NO_ADV`, `NO_LIVE_QUOTE` | ADV uses only sessions already closed. Massive daily volume includes the 23/5 overnight session from 2026-12-07, so ADV20 mixes the two definitions for about 20 sessions. Size units assumed to be shares (not verified live). |
| `get_etf_nav {symbol}` | ETF price vs intraday NAV: premium / discount in bps | `PaperExecutor.fetch_etf_nav`: IBKR generic ticks 576/577/578 on its own read-only client 733 and lock. It streams for at most 3 s, then cancels and disconnects. It never places or cancels orders. Off in replay. Premium is computed only against intraday NAV, never NAV close; with only a NAV close or no live book the result is `available = false`. NAV market-data permission on the IBHK paper login is **not verified**; without it the tool returns `available = false`. |

Operational notes:

- **NAV lock:** `get_etf_nav` holds only its own NAV lock (up to 3 s of streaming plus a 5 s connect timeout); quotes, holdings snapshots, reconcile and `submit_order` do not wait for it. Two NAV calls in one process run one after the other.
- **K-line watch cap:** `[watches].max_active` in `desk.toml` (20; clamped to 1–50; 12 only if the key is missing) limits how many ACTIVE `set_kline_watch` alerts the AI may hold. Updating an existing watch is allowed at the cap. Each 5m/1h watch adds about one IBKR historical-bar request per minute; if `mtf_bars` start coming from `alpaca_iex` / yfinance instead of `ibkr_paper`, lower it to 16. It does not change order sizing or any risk limit.
- **Entry playbooks (prompt `desk-agent-v3.1`):** the event prompt no longer encourages a 0-tool HOLD. It defines three entry playbooks: NEWS_MOMENTUM for NEWS, TREND_PULLBACK for MTF_SETUP / KLINE_ALERT, and WATCH_CONFIRM for a KLINE_WATCH whose note was an entry confirmation. Each decision carries a `playbook` tag (`NONE` if none applies; unknown values become `NONE`), which is a label only. The prompt's sizing advice (at most half of `suggested_max_pct`, same-day by default, never both funds of a pair) is advisory. What is enforced is unchanged: the grounding gate, `require_tool_before_trade`, the LLM risk review, `max_position_pct` 25 per symbol (held + in-flight), total BUYs limited by available funds, the 30% drawdown stop, the kill switch, `max_spread_bps`, the RTH-only marketable LMT, the exits default 6% stop and the 3-day inverse cap. There is no cluster cap in `risk.py`: correlated 3x funds can together reach the cash limit. Expected flow, checked on v3.0 data (12-10 14:34 to 12-11 15:35 UTC): 15 of 40 MTF_SETUP triggers meet TREND_PULLBACK, all of them inverse funds (FAZ 7, SPXU 4), and 10 KLINE_WATCH triggers would reach WATCH_CONFIRM. NEWS_MOMENTUM has not been measured.
- **Volatility forecast (prompt `desk-agent-v3.4`):** each fund's sizing profile also carries `vol_fcst_1d_pct` and `vol_fcst_5d_pct`, the forecast daily volatility for the next 1 and 5 trading days (event_desk/vol_forecast.py: a fixed-weight blend of three moving averages of daily variance from OHLC bars; constants, nothing fitted at runtime). `suggested_max_pct` now uses the HIGHER of the 20-day close-to-close volatility and the 1-day forecast (`size_vol_source` says which), so the forecast can cut a suggested size and can never raise one. Volatility and decay figures are unchanged. No forecast (old number kept) for the Bitcoin and Ethereum funds, for a fund with fewer than 250 daily bars, and whenever the forecast fails. `suggested_max_pct` is advice to the AI; `risk.py` limits are unchanged. On the desk's 2026 cache the suggested size was cut on 22% of fund-days, by 3 points or more on 6%, at most 6 points. Evidence and limits: reports/vol_forecast_confirmation_2026-12-15.md.
- **Market pulse (prompt `desk-agent-v3.3`):** the preload starts with `market_pulse` (event_desk/market_pulse.py, read-only, point-in-time). It contains SPY and IWM moves, VIX level and move, seven sector / credit ETFs ranked (SMH, XLF, XLE, XBI, TLT, HYG, GLD) with leaders and laggards, all from the stored yfinance macro snapshot. It also contains the S&P 500 trend from UPRO's MTF state (1D / 1H / 5m bias, above 5m VWAP). That trend is marked `bars_delayed` when the last 5m bar ended more than 10 minutes before the run: IBKR paper bars lag about 15-20 minutes. `risk_label` is a fixed score. Each of these adds +1, -1 or 0:
  - SPY move, at +/-0.30%;
  - VIX move, at -/+3%;
  - HYG move, at +/-0.15%;
  - S&P 1H bias.
  
  A score of +2 or more is RISK_ON, -2 or less is RISK_OFF, anything else is MIXED. Fewer than two usable inputs, or an RTH snapshot older than 30 minutes, is UNKNOWN (the snapshot's inputs are then not scored). The prompt's MARKET FIRST rule asks for a named reason to BUY a bull fund in RISK_OFF, or an inverse fund in RISK_ON, and to hold against the label. This is advisory: nothing in risk.py reads the label. No Nasdaq-100-linked symbol is used. A failure gives `{available: false, risk_label: UNKNOWN}` and never breaks the run.
- **Held positions (prompt `desk-agent-v3.2`):** each held fund in the preload carries `avg_cost`, `mark_price` / `unrealized_pct`, and the exit plan from `exits.position_plan`: stop, trailing stop, take-profit, `holding_days` and `trading_days_held`. In a replay it carries `avg_cost` only, because the plan reads live orders. `position_plan` is read-only and uses the same helpers as `check_position_exits`. Levels are shown rounded to cents; the monitor compares unrounded values. The K-line chart (`/api/desk/chart` `position`) draws the same levels. The prompt says HOLD on a held fund means keep it. On a POSITION_EXIT trigger it should SELL unless it names a new reason, calling `get_quote` first, because `require_tool_before_trade` also rejects a 0-tool SELL. The exit itself is still the AI's decision: nothing forces a SELL. The plan also carries `last_planned_day` and `exit_by_utc` (see EOD exit below).
- **EOD exit (pre-close, `EOD_EXIT`):** on a position's last planned trading day (`holding_days`, inverse cap included; `holding_days=1` = the entry day), the exit monitor enqueues one POSITION_EXIT `EOD_EXIT` event in the window [XNYS close − `[profitability] eod_exit_minutes_before_close` (15), close − 2 min). The close comes from the exchange calendar, so early closes (e.g. 13:00 on 12-24) are handled. A position past its plan gets the same ask before each close. The value 0 turns it off; a missing or out-of-range value (outside 5–120) means 15. Checks before it fires:
  - not a replay; session RTH; a trading day;
  - the entry was made before today's window (an entry inside the window is left to the next-day TIME_STOP);
  - the holdings snapshot is CONNECTED and at most 120 s old, so the one daily event is not spent while the Gateway is down (it retries on the next 20 s poll);
  - no desk SELL in an active status and no broker open SELL for the symbol;
  - an exception in this branch is logged and never stops STOP_LOSS, TRAILING_STOP or TAKE_PROFIT.
  
  Five minutes after the close, the monitor logs one WARNING if the position is still held. The SELL is still the AI's decision, and the order goes through every risk.py check: `require_tool_before_trade`, `max_spread_bps` 50, the kill switch (which also blocks SELLs) and the RTH marketable LMT/DAY. If the run ends after the close, the SELL becomes a next-session MOO. There is no retry within the day; the next-day TIME_STOP (its own dedupe key) is the backstop. The time stop applies to the whole position, using the latest BUY's `holding_days`.
- **Holdings table price:** the exit monitor stores its last mark (`position_watermarks.last_mark_*`, nullable columns added at startup; a duplicate-column error from the API and the worker starting together is ignored). `/api/desk/overview` shows that live bid when it is at most 120 s old (`price_source` `live_bid`, `price_utc`), else the latest daily close. The API makes no quote call. Release-guard symbols get no price.
- **Quote sizes:** `Quote` now carries `bid_size` / `ask_size` (shares, `None` when IBKR gives none); they feed only the liquidity tool.
- **Restart needed:** prompt version `desk-agent-v3.0`. A running worker and API keep the old code until restarted with `start_desk_all.bat`.

## 6. Downtime backfill (testing mode)

When the desk or IB Gateway was off, exit rules (stop loss, trailing stop, take profit, time stop, end-of-day exit) kept no watch. The backfill replays those missed triggers afterwards, asks the AI what it would have done, and records the result as simulated exits. It is a paper testing aid. Spec: `docs/superpowers/specs/2026-12-16-desk-downtime-ai-backfill-design.md`. Code: `event_desk/backfill_rules.py`, `backfill.py`, `backfill_state.py`, `worker.py`, `trades.py`.

### 6.1 Gate

- `[downtime_backfill] enabled` in `desk.toml` (`true` in current paper/testing config; `min_gap_minutes = 10` is the shortest silence that counts as an outage).
- It also needs `execution.mode` to be `paper_submit` or `log_only`, and the port to be the paper port (4002) (`backfill_rules.backfill_enabled`). Anything else, or a missing key, means nothing runs.
- Live is out of scope by design. Backfill simulations are strictly counterfactual (`source_mode = "backfill"`) and can NEVER authorize or trigger broker orders.

### 6.2 What the simulation does and never does

- For each missed trigger it re-asks the AI the question the live exit monitor would have asked, as of that moment and with only data available then. The replay cut uses closed 5m bars and closed daily sessions, and the quote is the close of the last 5m bar that had ended (bid = ask = last). The research runs as a replay (`is_replay`), one at a time.
- The simulated fill is the open of the next 5m bar after the decision moment (`decision_utc <= fill_utc` strictly enforced; time-travel fills raise `ValueError`). Decision moment = trigger time plus the research's wall-clock time, at least 60 s. A fill at or after the end of the outage is not recorded; the live desk was back and its own exit stands (`SUPERSEDED_BY_LIVE`). When even the earliest possible decision (trigger + 60 s) could only fill at or after the end of the outage (by the same fill rules: the next 5m bar in regular hours, the next session's open outside them), the AI is not asked at all: the row is `SUPERSEDED_BY_LIVE` with decision `NONE` and says so in `trigger_detail` (ruling R30).
- It never sends an order and has no executor. It never writes `orders`, `order_fills`, `position_watermarks`, `risk_checks` or a PENDING `events` row, and it does not touch K-line watches. Its results go only to `downtime_outages` and `downtime_exits` (replay `research_runs` rows are the normal exception).
- One row per (outage, symbol, reason, New York date). A trigger already done in another outage is skipped, so overlapping windows do not double-count (ruling R21). An entry whose simulated SELL is `APPLIED` in another outage is not simulated again; this outage records a `SKIPPED` row with status `EXIT_RECORDED_ELSEWHERE` that names the other outage (ruling R30). A `SUPERSEDED_BY_LIVE` SELL does not end the entry: the live desk was back and may have kept the position, so a later outage still simulates its later exits.
- A SELL of another symbol, decided while the AI researched one symbol's trigger, is recorded under that trigger's reason code when the sold symbol has no trigger of its own at that moment; `trigger_detail` then starts "SELL decided in the <SYM> <REASON> research".
- A partial simulated SELL (`proposed_qty` below the shares held) ends the symbol: its later triggers in that outage are not researched and the remaining shares are not simulated. In later outages an `APPLIED` partial SELL ends that entry as well.
- In the replay research, `get_liquidity`, `get_etf_nav` and `get_rebalance_flow` return "no live quote", as in any replay. The live desk would have had a quote, so the AI decides with less evidence than it would have had live.
- Missing bars (coverage rule, ruling R22): per gap session, at most 1 missing 5m bar at each end and no run of more than 3 missing bars inside. Otherwise the symbol is recorded as `NOT_SIMULATED_NO_DATA` and the real position is left alone.
- Re-running an outage retries only failed researches and symbols that had no data; finished rows are never overwritten.

### 6.3 How outages are found and run

- The worker writes a heartbeat on each exit poll that saw a CONNECTED `ibkr_paper` snapshot at most 120 s old. A gap longer than `min_gap_minutes` between that heartbeat and the next connected poll is stored as a durable PENDING outage row, so a restart does not lose it. The pre-outage trailing peaks are kept before the first exit check can rewrite them.
- No heartbeat row (the first run after deploy, or a database without one) means no gap is found automatically. Spec §5.2 falls back to the last CONNECTED snapshot; this build does not. Use the manual command for such an outage.
- The job starts only after a completed reconcile (no broker error and a fresh CONNECTED snapshot), so fills made while the desk was off are already in `order_fills`. It runs on a single background thread; live exits are never delayed by it.
- Retries (ruling R30). At the worker's first completed reconcile, an outage left `RUNNING` by a previous desk process (a restart mid-run) is set back to `PENDING` and runs again. A `FAILED` or `PARTIAL` outage is re-queued automatically at most 3 times, each at least 1 hour after its last attempt (`retry_count` and `last_retry_utc` on the outage row). A re-run retries only failed researches and symbols that had no bars; finished rows stay. The reconnect snapshot time is kept in `after_from_utc`, so a re-run reads the same after-gap holdings. After the third retry, use the manual command. Outages of the manual command (basis `manual`) are never re-queued by the worker: one still `RUNNING` may be in flight in that process, and a `FAILED` or `PARTIAL` one (cache-only, perhaps `--force`d over up-time) is re-run by hand.
- Manual: `python -m event_desk backfill --from=<utc> --to=<utc> [--dry-run] [--force]`. It reads cached bars only, opens no IBKR connection and builds no executor. `--dry-run` lists the triggers and writes nothing. It refuses (exit 2) a window that has a CONNECTED snapshot or the heartbeat strictly inside it, because simulating over up-time can close a position the live desk chose to keep; `--force` overrides. The check reads only the latest heartbeat, so a false refusal is possible; `--force` is the way through after checking the window by hand.

### 6.4 Automatic Close Orders Disabled (Phase 1 P0 Hardening)

- Automatic broker close-order creation from simulated `downtime_exits` rows (`send_backfill_closes_once`) is **disabled**.
- Simulated outage exits never create or submit real `PaperExecutor` orders. Upon reconnect, any open real position is evaluated solely by the live exit monitor using live quotes/bars and `AuthorizedTradeIntent`.
- `send_backfill_closes_once` only syncs statuses and recovers stuck `PENDING_SEND` / expired `LMT` pre-existing close orders to `PENDING_RECONCILE` so legacy reservations release cleanly.

### 6.5 What counts in 交易紀錄

- The primary `/api/desk/trades` view reflects **observed real IBKR fills only** (`fills` from `order_fills`). Simulated `downtime_exits` rows never replace real SELL fills (real SELLs are never marked `counted: False`) and never close still-held IBKR positions in the observed trade ledger.
- Counterfactual simulation rows remain stored in `downtime_exits` (`source_mode = "backfill"`, `decision_utc`) for offline outage impact review.

### 6.6 Known limits

- Bars: cached bars first, then Alpaca / yfinance, and the IBKR fetch last. A fallback bar never replaces a cached one. Alpaca IEX highs and lows may differ from the consolidated tape and can change whether a stop or target was touched. `bars_source` on each row records the sources used.
- The IBKR fetch has no timeout yet (about 15 s connect plus 60 s for `reqHistoricalData`). It holds the executor lock for up to about 75 s per symbol, so a live stop-loss submit can wait. It runs right after a reconnect and again on an automatic retry of the outage (at most 3, an hour apart), and only when the fallbacks left bars missing (ruling R29). A timeout for `ibkr.fetch_timeframe_bars` is a follow-up outside this branch.
- Simulated P&L is a backtest-style number: a 5m-bar fill, no commission, no slippage, and the AI answers as of a replayed moment. Do not read it as what the account would have earned.
- The same stuck-`PENDING_SEND` risk exists on the normal order path (`process_event`); it was not changed here.
