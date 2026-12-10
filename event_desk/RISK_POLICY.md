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
