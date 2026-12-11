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
   - `BUY` is permitted only for symbols in the configured 16-ETF universe (`event_desk/config/desk.toml`).
   - `SELL` is permitted only up to `held_qty - active_reserved_sell_qty_for_symbol`. Concurrent SELL proposals cannot oversell a holding.
   - `SHORT` is rejected by both schema validation (`event_desk/llm.py`) and the independent risk engine (`event_desk/risk.py`).

4. **30% Drawdown Stop (`max_drawdown_pct = 30`)**
   - **Baseline**: The first-seen `NetLiquidation` recorded once in `data/desk/paper_baseline.json` (delete that file manually to reset the baseline).
   - **Trigger**: `nlv < baseline * (1 - max_drawdown_pct / 100)`.
   - When triggered, all new orders are blocked until the drawdown recovers or the baseline is manually reset.

6. **Non-USD Base Currency Accounts (e.g., IBHK `HKD`)**
   - When IBKR `accountSummary` reports values in a non-USD base currency, `event_desk/ibkr.py` looks up `$LEDGER-ExchangeRate` (`currency == "USD"`) from `accountValues` and converts `NetLiquidation`, `AvailableFunds`, `TotalCashValue`, `BuyingPower`, and `GrossPositionValue` into USD so all 16 USD-denominated ETF sizing and 25% caps operate in USD.
   - If the USD exchange rate is missing or non-positive, `desk` refuses to treat native currency as USD and blocks new orders.

5. **Kill Switch (`STOP_ORDERS`)**
   - `python -m event_desk kill` writes `data/desk/STOP_ORDERS`; `python -m event_desk unkill` deletes it.
   - Checked both during risk evaluation and immediately before `PaperExecutor.submit_order` connects/transmits. If enabled after a proposal is approved but before submission, submission is blocked and logged.

## 2. Broker & Account Isolation

- Host is fixed to `127.0.0.1` and port is fixed to `4002` (IB Gateway paper). Any other port raises `BrokerError` before connecting.
- Every managed account must start with `"DU"`, there must be exactly one managed account, and it must match the configured paper account (`DESK_PAPER_ACCOUNT` env var or `execution.paper_account` in `desk.toml`) when submitting orders.
- Holdings queries use a read-only connection (`CLIENT_ID_READ = 731`). Only `PaperExecutor` opens a writable connection (`CLIENT_ID_TRADE = 732`).
- The ETF NAV research tool uses its own read-only connection (`CLIENT_ID_NAV = 733`, connect timeout 5 s) under its own lock, so it never blocks or collides with 731 / 732.
- If IB Gateway is configured in Read-Only API mode (error `321`), `desk` reports `CONNECTED_READONLY_ONLY` and refuses submission without altering Gateway settings.
- Live trading is impossible; historical replay (`is_replay=True`) and `--no-submit` never invoke `PaperExecutor`.

## 3. Event-Driven Execution Policies

1. **Intraday News (`RTH`, 09:30–16:00 ET, adjusted for early closes)**
   - Uses a fresh quote (`available=True`, `is_delayed=False`, age <= `intraday.max_quote_age_seconds`, spread <= `intraday.max_spread_bps`). Missing, stale, or delayed quotes reject the order; yesterday's close is never substituted.
   - Checks proposal freshness (`now - decision_utc <= intraday.proposal_ttl_seconds`).
   - Sends a protective marketable limit order (`LMT`, `tif="DAY"`, `outsideRth=False`):
     - `BUY`: `limit_price = ceil_tick(ask * (1 + limit_slippage_bps / 10000))`
     - `SELL`: `limit_price = floor_tick(bid * (1 - limit_slippage_bps / 10000))`
   - Unfilled intraday orders past `cancel_after_seconds` are cancelled during reconciliation (`cancelOrder` only inside `event_desk/ibkr.py` for `desk:` orders).

2. **Pre-Market / After-Hours / Closed News (`extended_hours_enabled = false`)**
   - AI research runs immediately upon news arrival, but no extended-hours order is sent.
   - Actionable proposals are marked `DEFERRED` and scheduled for RTH re-validation (`REVALIDATE_RTH`) after the next XNYS RTH open (`revalidate_delay_seconds`), where news age (`<= pre_post_max_news_age_hours`), fresh quote, holdings, and risk are re-evaluated.

3. **Post-Close Daily K-Line Alerts**
   - Uses `exchange_calendars` (`XNYS`) to find the next valid trading day (`next_moo_session_date`), skipping weekends and US market holidays, and accounting for early-close sessions.
   - Submits `MKT / OPG` orders only before `moo_cutoff_minutes_before_open` and within `moo_proposal_ttl_hours`.

4. **Idempotency & Disconnect Handling**
   - Every trading intent has a deterministic `intent_key` (`<root_event_id>:<symbol>:<action>`) and `order_ref` (`desk:<research_id>:<symbol>:<action>`).
   - Duplicate news, worker restarts, or event replays never create a second order for the same `intent_key`.
   - If a disconnect or timeout occurs after `placeOrder`, the order is marked `PENDING_RECONCILE` and reconciled with IBKR open orders and executions before any further action — never blindly re-sent.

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
- **Quote sizes:** `Quote` now carries `bid_size` / `ask_size` (shares, `None` when IBKR gives none); they feed only the liquidity tool.
- **Restart needed:** prompt version `desk-agent-v3.0`. A running worker and API keep the old code until restarted with `start_desk_all.bat`.
