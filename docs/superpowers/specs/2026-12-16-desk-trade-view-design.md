# Desk trade view and trade-only P&L — design

Date: 2026-12-16. Status: approved in conversation (user: "Yes, flat to flat"; P&L counts trades only, IB interest excluded).
Branch: `desk-trade-view` (worktree `.claude/worktrees/desk-ui-refresh`), from `main` b21667e.

## Why

The orders table shows one order per row, so the user cannot see when a trade opened, when it closed, or what it
made. They want each trade's start and end, the fills, the profit or loss, a link to every decision behind it
(決策詳情), and a popup window with a chart that shows all of it. They also count profit from trades only:
the current 當日損益 / 累計損益 come from the change in NetLiquidation, which includes IB's interest (利息).

## Decided by the user

- **One trade = flat to flat, per symbol.** A trade starts when the position leaves 0 shares and ends when it is
  back to 0. Adds (a second BUY while open) stay inside the same trade; the popup lists every fill.
- **Popup window** on click, with a K-line chart of the trade's own window, fill markers and decision links.
- **Profit = trade profit only.** IB interest is not counted. 當日損益 and 累計損益 on the P&L card change to
  trade-based figures.

## Approaches considered

1. **Server builds trades from stored fills (chosen).** A new read-only module in `event_desk` groups
   `order_fills` into trades and computes P&L with `Decimal`; a new GET endpoint serves it through
   `release_guard`. Fits CLAUDE.md §4 (the frontend does no market-value maths).
2. Frontend groups the orders it already receives — ruled out: §4 forbids money maths in the frontend.
3. The worker writes a trades table at fill time — ruled out for now: changes the live worker's write path for
   something a pure read can do.

## Data facts (read-only checks, 2026-12-16)

- `order_fills` rows carry `symbol, action, filled_qty, fill_price (TEXT), fill_utc, research_id, order_ref`.
  One order can have several fills; every BUY and every exit SELL has its own `research_id`.
- `commission` is NULL on every fill. Trade P&L is therefore **gross** and labelled 未扣佣金 (IBKR ≈ $1/order).
- Rebuilt from fills: 6 closed trades (TNA −144.76, FAZ +440.63, ERY +31.50, UPRO −61.88, TMF −47.50,
  FAZ +57.27; realized total +275.26) and 3 open (TZA, SPXU, TMF).
- `daily_pnl` (NetLiquidation-based) is read only by `GET /api/desk/daily-pnl`; the drawdown stop reads
  `paper_baseline.json`. Neither is changed.

## Design

### Trade rules (server)

- Per symbol, walk fills in `fill_utc` order with a running quantity. Qty goes 0 → >0: a trade opens.
  Back to 0: it closes. A fill that would take the position below 0 (history starts mid-position, or a
  short) marks the trade `incomplete` with a reason; its P&L is not computed.
- Cost basis is the trade's average cost. Realized P&L of a SELL = qty × (sell price − average cost at that
  moment). Closed trade P&L = Σ sell proceeds − Σ buy cost. Percent = P&L ÷ Σ buy cost × 100.
- Open trade: unrealized = open qty × (mark − average cost), where mark is the same live price the positions
  table uses; no mark → unrealized `null` with a reason.
- Legs are grouped by order (one row per order, summed fills, volume-weighted price, first/last fill time),
  each with its `research_id` and a role: `entry`, `add`, `reduce`, `exit`.
- All money as strings from `Decimal`, quantized to 0.01; times as UTC ISO strings (the UI shows Taipei).

### Trade-only P&L (server)

- **Cumulative** = Σ realized (all trades) + Σ current unrealized (open trades).
- **Per NY trading day D** (mark-to-market): Σ over symbols of
  `qty_end(D) × close(D) − qty_end(D−1) × close(D−1) − net_cash_out(D)` where `net_cash_out(D)` = buy cost −
  sell proceeds of fills on D. `close(D)` is the daily bar close; for the current, unfinished day it is the live
  mark. A missing mark makes that day `null` with a reason (never a silent substitute).
- Day % = day P&L ÷ previous day's NetLiquidation from `daily_pnl` (account return, as today); cumulative % =
  cumulative ÷ the first `daily_pnl` NetLiquidation. Missing denominator → % `null`.
- Excluded by construction: interest, dividends, fees and FX — anything that is not a fill.

### API

- `GET /api/desk/trades?limit=N` (default 100, max 500): `{ summary, days, items }` — summary has realized,
  unrealized, cumulative, today (+ % and reasons), labels; `days` is the per-day series (newest first);
  `items` are trades newest first (no bars).
- `GET /api/desk/trades/<trade_id>`: one trade with legs, decisions (id, role, one-line summary), and a bar
  window covering open − padding to close (or now) + padding, timeframe picked from the trade's length.
  Bars come from the desk's existing cached bar sources only; the endpoint never triggers a refresh or fetch.
- `trade_id` is deterministic (symbol + first fill time), safe for a URL path (validated on input).
- Both responses pass `release_guard.scrub` explicitly (the API has no global guard) and excluded symbols are
  dropped before any maths. Pure reads: no writes (the trades endpoint does not call
  `backfill_daily_pnl_from_snapshots`), no broker connection (the overview's `executor.fetch_snapshot` fallback is
  not used), no bar fetch (cached bars only).
- Marks: the overview's price rule (daily close, replaced by a fresh live mark) moves into one helper used by both
  the overview and the trades endpoint, so the trade view and the positions table never disagree.

### Frontend

- New tab 交易紀錄 at `#/trades`: summary tiles (已實現, 未實現, 交易損益合計), then the trades table (opened,
  symbol, qty, avg in, closed / 持倉中, avg out, holding time, P&L $ and % with ▲/▼). Scrolling table with sticky
  first column, like the other tables.
- Popup at `#/trades/<trade_id>` (back button closes it): title with symbol, state and P&L; the K-line chart with
  ▲/▼ fill markers and the average-cost line; a timeline of legs, each with its decision link
  (`#/decisions/<research_id>`); stats (avg in/out, holding time). `role="dialog"`, `aria-modal`, Esc and ✕ close,
  focus trapped and returned; full screen below 768 px.
- P&L card: 當日損益 and 累計損益 tiles show the trade-based figures, labelled 不含利息・未扣佣金. The daily chart
  and table P&L columns switch to the trade-based day series. NetLiquidation stays visible, with a
  「淨值變化（含利息、佣金）」 column so the two can be reconciled.
- Loading / error / empty / stale states reuse `useFetch`, `StateBlock` and the API banner.

## Non-goals

MAE/MFE, commission backfill from IBKR, editing or annotating trades, changing the worker, orders, sizing, risk
limits or the drawdown stop, changing the stored `daily_pnl` table.

## Constraints

Live desk: never run `python -m event_desk`, never POST, `desk.db` only `mode=ro`, never open `data/desk/.env`;
desk tests on a scratch copy with `DESK_REPO_ROOT`. The new endpoint needs a desk API restart, done by the user.
No new dependencies. LF line endings. UI copy in Traditional Chinese. Release-guard rules apply (sample symbols
in fixtures: TNA, FAZ, UPRO, TMF, ERY). Desk backend code is not sent to outside models (agy works on frontend only).

## Left to the builder

Padding and timeframe thresholds for the bar window; the decision one-line summary field; table column widths;
exact Chinese tile labels beyond those above.
