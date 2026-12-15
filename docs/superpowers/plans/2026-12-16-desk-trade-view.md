# Desk Trade View and Trade-Only P&L Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Show each round-trip trade (flat to flat) with its fills, P&L and decisions, in a 交易紀錄 tab with a popup chart, and switch 當日損益 / 累計損益 to trade-only figures (no IB interest).

**Architecture:** A pure module `event_desk/trades.py` rebuilds trades and a per-day mark-to-market series from `order_fills` with `Decimal`. Two read-only GET routes in `event_desk/api.py` serve it through `release_guard.scrub`. The React frontend adds a `#/trades` view, a popup at `#/trades/<id>`, and feeds the P&L card from the new summary.

**Tech Stack:** Python 3 (stdlib, `Decimal`, pytest, ruff), React 19 + Vite 8, `node:test`, oxlint.

**Spec:** `docs/superpowers/specs/2026-12-16-desk-trade-view-design.md`

## Global Constraints

- LIVE desk: never run `python -m event_desk`, never POST to 8003, never request `refresh=1`, never connect to 4002, never open `data/desk/.env`; `desk.db` only with `?mode=ro`.
- Run Python from the worktree root with the main tree's venv: `../../../.venv/Scripts/python.exe -m pytest <path> -q -p no:cacheprovider` (the worktree has no `data/`, so `settings.ROOT` is a scratch root). Lint: `../../../.venv/Scripts/ruff.exe check event_desk`.
- Frontend: `npm --prefix frontend test`, `npx --prefix frontend oxlint` (run inside `frontend/`), `npm --prefix frontend run build`. Lint baseline: exactly one warning, `DecisionsView.jsx` set-state-in-effect.
- Money and prices are `Decimal` in Python, serialized as strings; P&L quantized to `0.01`, average prices to `0.0001`. The frontend does no money maths (CLAUDE.md §4): it formats and joins only.
- All times UTC ISO in the API; the UI shows Taipei (`Asia/Taipei`) except trading dates, which are NY (`美東`).
- Trade P&L is gross of commission and excludes interest, dividends, fees and FX. UI copy says `不含利息・未扣佣金`.
- No new dependencies. LF line endings in every touched file. UI copy Traditional Chinese; code and comments English.
- Excluded tickers (the Nasdaq-100 fund family) never appear in `frontend/src`; fixture symbols only TNA, FAZ, UPRO, TMF, ERY.
- Do not change: order placement, sizing, risk limits, the drawdown stop, the worker, the stored `daily_pnl` table, `/api/desk/daily-pnl`.
- Desk backend code (`event_desk/`) is never sent to outside models; agy may work on `frontend/` only.

## Review Focus

1. A partly sold, still-open trade — must show realized and unrealized separately and a correct total (Task 1 test `test_partial_sell_keeps_trade_open`).
2. Fills with the same timestamp, or `Z` vs `+00:00` timestamps — order by parsed time then `fill_id`, never by raw string (Task 1 test `test_fill_order_uses_parsed_time`).
3. History that starts mid-position (a SELL with nothing open) — trade marked INCOMPLETE with P&L null, no crash, later trades unaffected (Task 1 test `test_sell_without_position_is_incomplete`).
4. A missing live mark or a missing daily close — null plus a reason code, never 0 (Task 1 tests `test_open_trade_without_mark`, `test_day_series_missing_close_on_fill_day`).
5. A tampered trade id in the URL (`../x`, lowercase, encoded slash) — 404 from the server, `tradeId: null` in the client route (Task 2 `test_api_trade_detail_rejects_bad_ids`, Task 3 route tests).

---

### Task 1: Trade and day-series core

**Files:**
- Create: `event_desk/trades.py`
- Modify: `event_desk/store.py` (add `list_fills` next to `list_orders`, ~line 1857)
- Test: `event_desk/tests/test_trades.py`

**Interfaces:**
- Consumes: `settings.parse_utc(str) -> datetime`, `settings.NY` (zoneinfo).
- Produces:
  - `DeskStore.list_fills(self, symbol: str | None = None) -> list[dict]` — rows of `order_fills` as dicts (`fill_id, order_ref, research_id, symbol, action, filled_qty:int, fill_price:str, fill_utc:str, commission`), any order.
  - `trades.TRADE_ID_RE` = `re.compile(r"^[A-Z0-9.\-]{1,10}-\d{8}T\d{6}Z$")`
  - `trades.trade_id(symbol: str, first_fill_utc: str) -> str` → `"TNA-20261211T160700Z"`.
  - `trades.build_trades(fills: list[dict], marks: dict[str, Decimal | None]) -> list[dict]` — newest first by `opened_utc`. Trade keys: `trade_id, symbol, status ("OPEN"|"CLOSED"|"INCOMPLETE"), opened_utc, closed_utc|None, open_qty:int, bought_qty:int, sold_qty:int, avg_entry:str, avg_exit:str|None, cost_usd:str, proceeds_usd:str, realized_pnl_usd:str|None, unrealized_pnl_usd:str|None, mark:str|None, pnl_usd:str|None, pnl_pct:str|None, legs:list, reasons:list[str]`. Leg keys: `order_ref, research_id, action, role ("entry"|"add"|"reduce"|"exit"), qty:int, price:str (VWAP, 4 dp), first_fill_utc, last_fill_utc`.
  - `trades.day_series(fills: list[dict], closes: dict[str, dict[str, Decimal]], today_ny: str, today_marks: dict[str, Decimal | None], nlv_rows: list[dict]) -> list[dict]` — newest first. Row keys: `date, pnl_usd:str|None, pnl_pct:str|None, cum_pnl_usd:str|None, cum_pnl_pct:str|None, fills_count:int, reasons:list[str]`.
  - `trades.summarize(trades: list[dict], days: list[dict], today_ny: str) -> dict` — keys `realized_usd, unrealized_usd, cumulative_usd, cumulative_pct, today_usd, today_pct, open_count, closed_count, win_count, loss_count, reasons, gross_of_commission: True, excludes: ["interest", "dividends", "fees", "fx"]`.
  - Reason codes (strings): `NO_MARK`, `SELL_EXCEEDS_POSITION`, `NO_CLOSE:<SYM>:<YYYY-MM-DD>`.

**Rules the tests pin:** per symbol, walk fills ordered by `(parse_utc(fill_utc), fill_id)`; qty 0 → >0 opens a trade, back to 0 closes it. Average-cost basis: BUY updates the average; each SELL realizes `qty × (price − avg)`. Closed P&L equals proceeds − cost. `pnl_pct = pnl_usd ÷ cost_usd × 100`. Open trade: `unrealized = open_qty × (mark − avg)`; `pnl_usd = realized + unrealized`. A SELL larger than the open qty ends the trade as INCOMPLETE (`SELL_EXCEEDS_POSITION`, P&L fields null, excess ignored); the next BUY opens a new trade. Legs group fills by `order_ref` in first-fill order. Roles: first BUY `entry`, later BUY `add`, SELL leaving qty > 0 `reduce`, SELL reaching 0 `exit`.

**Day series rule:** a fill's day is the NY date of `fill_utc`. For symbol `s`, its dates are its fill dates, plus every date in `closes[s]` from its first fill date while it is held, plus `today_ny` if it is held now. For consecutive dates `prev → d`: `pnl_s(d) = qty_end(d) × mark(d) − qty_end(prev) × mark(prev) − net_cash_out(d)` with `net_cash_out(d)` = buy cost − sell proceeds of `s` on `d` and the `prev` term 0 on the first date. `mark(d)` = `closes[s][d]`, except on `today_ny`, where it is `today_marks[s]` (falling back to `closes[s][today_ny]`). A mark is needed only when its qty is non-zero; a needed but missing mark makes that symbol-day null with `NO_CLOSE:<s>:<d>`. Day total = sum over symbols; any null part → `pnl_usd` null. `cum_pnl_usd` is the running sum oldest → newest, null from the first null day on. `pnl_pct` = pnl ÷ that date's `prev_nlv_usd` in `nlv_rows` × 100; `cum_pnl_pct` = cum ÷ the earliest row's `nlv_usd` × 100; missing row → null. `summarize`: `today_usd` is today's row (`"0.00"` when there is none), `cumulative_usd` = realized + unrealized (null if any open trade has no mark).

- [ ] **Step 1: Write the failing tests** in `event_desk/tests/test_trades.py` (helper `f(sym, action, qty, price, utc, rid, ref, fid)` builds a fill dict):

```python
def test_trade_id_format():
    assert trades.trade_id("TNA", "2026-12-11T16:07:00+00:00") == "TNA-20261211T160700Z"
    assert trades.TRADE_ID_RE.match("TNA-20261211T160700Z")
    assert not trades.TRADE_ID_RE.match("tna-20261211T160700Z")

def test_closed_trade_single_entry():  # real TNA round trip
    t, = trades.build_trades([f("TNA","BUY",94,"47.48","2026-12-11T16:07:00+00:00","res_a","o1","f1"),
                              f("TNA","SELL",94,"45.94","2026-12-14T18:24:00+00:00","res_b","o2","f2")], {})
    assert (t["status"], t["pnl_usd"], t["pnl_pct"]) == ("CLOSED", "-144.76", "-3.24")
    assert [l["role"] for l in t["legs"]] == ["entry", "exit"]

def test_closed_trade_with_add_groups_fills_by_order():  # real FAZ round trip, 6 fills / 3 orders
    # o1: BUY 100 + 39 @36.65 (2026-12-11T17:40Z); o2: BUY 139 @36.58 (18:27Z); o3: SELL 153+47+78 @38.20 (2026-12-14T18:25Z)
    assert t["pnl_usd"] == "440.63" and t["pnl_pct"] == "4.33" and t["avg_entry"] == "36.6150"
    assert [(l["role"], l["qty"]) for l in t["legs"]] == [("entry",139), ("add",139), ("exit",278)]

def test_partial_sell_keeps_trade_open():  # BUY 100 @10, SELL 40 @11, mark 12
    assert (t["status"], t["open_qty"], t["realized_pnl_usd"], t["unrealized_pnl_usd"], t["pnl_usd"], t["pnl_pct"]) == \
           ("OPEN", 60, "40.00", "120.00", "160.00", "16.00")
    assert t["legs"][1]["role"] == "reduce"

def test_open_trade_without_mark():  # BUY 69 @54.94, marks {}
    assert t["unrealized_pnl_usd"] is None and t["pnl_usd"] is None and "NO_MARK" in t["reasons"]

def test_sell_without_position_is_incomplete():  # SELL 10 @5, then BUY 5 @6
    old, new = sorted(result, key=lambda t: t["opened_utc"])
    assert old["status"] == "INCOMPLETE" and old["pnl_usd"] is None and "SELL_EXCEEDS_POSITION" in old["reasons"]
    assert new["status"] == "OPEN"

def test_fill_order_uses_parsed_time():  # SELL at "2026-12-11T17:00:00Z", BUY at "2026-12-11T16:00:00+00:00"
    assert t["status"] == "CLOSED"   # buy sorted first despite the raw strings

def test_day_series_mark_to_market_matches_cumulative():
    # X: BUY 10 @100 on 2026-12-10 (15:00Z); SELL 4 @104 on 2026-12-14 (15:00Z, today)
    # closes {"2026-12-10": 102, "2026-12-11": 99}; today_marks {"X": 105}
    # nlv_rows: 2026-12-10 nlv 100000.00 prev 100000.00; 2026-12-11 nlv 99970.00 prev 100000.00
    assert [(r["date"], r["pnl_usd"]) for r in days] == [("2026-12-14","56.00"), ("2026-12-11","-30.00"), ("2026-12-10","20.00")]
    assert days[0]["cum_pnl_usd"] == "46.00" and days[2]["pnl_pct"] == "0.02" and days[1]["pnl_pct"] == "-0.03"
    assert days[0]["pnl_pct"] is None   # no daily_pnl row for 12-14
    s = trades.summarize(trades.build_trades(fills, {"X": D("105")}), days, "2026-12-14")
    assert (s["realized_usd"], s["unrealized_usd"], s["cumulative_usd"], s["today_usd"]) == ("16.00", "30.00", "46.00", "56.00")

def test_day_series_missing_close_on_fill_day():
    # same as above plus BUY 1 @99 on 2026-12-11 and closes without "2026-12-11"
    assert day_1211["pnl_usd"] is None and "NO_CLOSE:X:2026-12-11" in day_1211["reasons"]
    assert days[0]["cum_pnl_usd"] is None

def test_list_fills_returns_inserted_fills(tmp_path):
    # create an order with store.reserve_and_create_order(...) and store.record_fill(...) exactly as
    # test_event_driven_acceptance.py:1329-1370 does; assert list_fills() returns that fill with fill_price "50.00"
```

- [ ] **Step 2: Run** `../../../.venv/Scripts/python.exe -m pytest event_desk/tests/test_trades.py -q -p no:cacheprovider` — expected: FAIL (`ModuleNotFoundError: event_desk.trades`).
- [ ] **Step 3: Implement** `list_fills` (lock, `SELECT * FROM order_fills [WHERE symbol=?]`, dict rows) and `event_desk/trades.py` (pure functions, no I/O, `Decimal` throughout, quantize only when serializing).
- [ ] **Step 4: Run** the same command — expected: all pass. Then `../../../.venv/Scripts/ruff.exe check event_desk` — expected: `All checks passed!`
- [ ] **Step 5: Commit** `git add event_desk/trades.py event_desk/store.py event_desk/tests/test_trades.py && git commit -m "event_desk: rebuild round-trip trades and trade-only day P&L from fills"`

### Task 2: Read-only trades API

**Files:**
- Modify: `event_desk/api.py` (extract mark helper from `_build_overview` lines ~101-114; add two routes before the final 404)
- Modify: `event_desk/store.py` (add `get_decision_briefs`)
- Test: `event_desk/tests/test_trades_api.py`

**Interfaces:**
- Consumes: Task 1 functions; `release_guard.is_excluded`, `release_guard.scrub`; `market_data.get_daily_bars(sym) -> list[data.Bar]` (`.d` date, `.o .h .lo .c .v` Decimal); `store.list_daily_pnl(limit)`; `store.get_latest_mark(sym)`; `LIVE_MARK_MAX_AGE_S`.
- Produces:
  - `api._position_mark(sym: str, store, market_data, now_utc) -> dict` with keys `price: Decimal|None, source: str|None, price_date: str|None, price_utc: str|None` — exactly the overview's current rule (daily close, replaced by a `live_bid` mark aged −60..`LIVE_MARK_MAX_AGE_S` s). `_build_overview` calls it; its output must not change.
  - `DeskStore.get_decision_briefs(self, research_ids: list[str], symbol: str) -> dict[str, dict]` — for ids found in `research_runs`: `{research_id, trigger_type, started_utc, action, size_pct, rationale}` where action/size_pct/rationale come from the first `decisions_json` entry whose `symbol` equals `symbol` (else None); `rationale` cut to 140 chars. Missing ids are absent.
  - `GET /api/desk/trades?limit=N` → `200, {summary, days, items}` (limit default 100, 1..500, non-digit → 100; `items` keep `legs`).
  - `GET /api/desk/trades/<trade_id>` → `200, {trade, decisions: [{research_id, found: bool, ...brief}], markers, bars, timeframe, timezone, available, reasons}` or `404, {"detail": "trade not found"}`.
    - `markers`: one per leg `{kind: "FILL_FULL", symbol, time_utc: leg.first_fill_utc, action, fill_price: leg.price, filled_qty: leg.qty, research_id, order_ref, label}`.
    - `position`: `{"avg_cost": trade.avg_entry}` (only the cost line).
    - Bar window: `span = (closed_utc or now) − opened_utc`; timeframe `5m` if span ≤ 2 days, `1h` if ≤ 20 days, else `1d`; padding = max(span × 0.15, 30 min / 6 h / 3 days for 5m / 1h / 1d). Intraday bars come from the cache only — read `market_data.py` `get_timeframe_bars` (lines ~391-446) and reuse its cache-only path (`is_replay=True`) only if that path has no other side effect; otherwise call `store.get_mtf_bars` / `store.get_intraday_bars` the way that path does. Keep bars inside the window. Daily bars from `get_daily_bars`. Bar shape and `timezone` value as `_build_chart` returns them. No bars → `bars: []`, `available: False`, reason `NO_CACHED_BARS`.
- Both routes: drop fills whose symbol `release_guard.is_excluded`; marks via `_position_mark` for open symbols; `closes[sym] = {bar.d.isoformat(): bar.c}`; `today_ny = now_utc.astimezone(settings.NY).date().isoformat()`; `nlv_rows = store.list_daily_pnl(limit=365)`; never call `backfill_daily_pnl_from_snapshots`, never use `executor`; wrap the payload in `release_guard.scrub(...)`. Detail route validates the id with `trades.TRADE_ID_RE` after `urllib.parse.unquote`.

- [ ] **Step 1: Write the failing tests** (`tmp_path` store `store_mod.DeskStore(tmp_path / "t.db")`, `cfg = settings.load()`, `MarketDataService(store=store, daily_bars_override={...})`, fixed `clock`; fills injected with `monkeypatch.setattr(store, "list_fills", lambda symbol=None: FILLS)`; follow `test_kline_watches.py:378-405`):

```python
def test_api_trades_list_summary_and_excluded_symbol_dropped(...):
    # FILLS: the FAZ round trip from Task 1 + one BUY of "QQQ"
    code, p = get("/api/desk/trades")
    assert code == 200 and [t["symbol"] for t in p["items"]] == ["FAZ"]
    assert p["summary"]["realized_usd"] == "440.63" and p["summary"]["gross_of_commission"] is True
    assert "QQQ" not in json.dumps(p)

def test_api_trades_does_not_write_or_touch_broker(monkeypatch, ...):
    monkeypatch.setattr(store, "backfill_daily_pnl_from_snapshots", lambda *a, **k: pytest.fail("wrote"))
    code, _ = get("/api/desk/trades", executor=Boom())   # Boom raises on any attribute access
    assert code == 200

def test_api_trade_detail_legs_markers_and_window(...):
    tid = "FAZ-20261211T174000Z"
    code, p = get(f"/api/desk/trades/{tid}")
    assert code == 200 and p["trade"]["trade_id"] == tid
    assert len(p["markers"]) == 3 and p["timeframe"] == "1h"
    assert p["bars"] == [] and p["available"] is False and "NO_CACHED_BARS" in p["reasons"]
    assert all(d["found"] is False for d in p["decisions"])

def test_api_trade_detail_rejects_bad_ids(...):
    for bad in ["..%2Fx", "faz-20261211T174000Z", "FAZ-2026", "FAZ-20991231T000000Z"]:
        assert get(f"/api/desk/trades/{bad}")[0] == 404

def test_api_trades_limit_clamped(...):
    assert len(get("/api/desk/trades", query={"limit": ["abc"]})[1]["items"]) <= 100
```

- [ ] **Step 2: Run** `../../../.venv/Scripts/python.exe -m pytest event_desk/tests/test_trades_api.py -q -p no:cacheprovider` — expected: FAIL (404 from the router).
- [ ] **Step 3: Implement** `_position_mark` (and switch `_build_overview` to it), `get_decision_briefs`, the two routes.
- [ ] **Step 4: Run** the new tests, then the whole desk suite `../../../.venv/Scripts/python.exe -m pytest event_desk/tests -q -p no:cacheprovider` — expected: all pass (the overview tests prove the helper changed nothing). `ruff check event_desk` clean.
- [ ] **Step 5: Commit** `git commit -m "event_desk: read-only GET /api/desk/trades and /api/desk/trades/<id>"`

### Task 3: Trades tab, route, stub data

**Files:**
- Modify: `frontend/src/route.js`, `frontend/src/App.jsx`, `frontend/src/labels.js`, `frontend/src/format.js`, `frontend/devtools/stub_api.py`
- Create: `frontend/src/event_desk/TradesView.jsx`, `frontend/src/event_desk/trades/TradesTable.jsx`, `frontend/src/event_desk/trades/TradeSummary.jsx`
- Create (git-ignored, main tree): `data/ui-fixtures/trades.json`, `data/ui-fixtures/trade-<id>.json` (synthetic; symbols TNA, FAZ, UPRO, TMF, ERY)
- Test: `frontend/tests/route.test.js`, `frontend/tests/labels.test.js` (create if missing), `frontend/tests/format.test.js`

**Interfaces:**
- Consumes: Task 2 payload shapes; `useFetch`, `StateBlock`, `TableScroll`, `KpiTile`, `signed`, `pct`, `num`, `show`, `formatTaipei`.
- Produces:
  - Route: `VIEWS` gains `'trades'`; route object gains `tradeId: null`. `#/trades` → `{view:'trades', tradeId:null}`; `#/trades/<id>` → `tradeId` only if it matches `/^[A-Z0-9.\-]{1,10}-\d{8}T\d{6}Z$/` after decoding, else null. `formatHash` emits `#/trades` or `#/trades/${encodeURIComponent(tradeId)}`.
  - `labels.js`: `TRADE_STATUS = {OPEN:'持倉中', CLOSED:'已平倉', INCOMPLETE:'紀錄不完整'}`, `LEG_ROLE = {entry:'進場', add:'加碼', reduce:'減碼', exit:'出場'}`, `reasonText(code)`: `NO_MARK`→`缺少即時價格`, `SELL_EXCEEDS_POSITION`→`賣出數量超過持倉（成交紀錄不完整）`, `NO_CLOSE:SYM:DATE`→`SYM DATE 缺少收盤價`, `NO_CACHED_BARS`→`沒有快取的 K 線資料`, other → the code.
  - `format.js`: `formatDuration(fromIso, toIso, nowMs = Date.now())` → `'N 分'` (< 60 min), `'N 小時'` (< 48 h), `'N 天'`; `toIso` null → measured to `nowMs`; invalid → `'—'`.
  - App tab 交易紀錄 after 持倉總覽; `TradesView({ autoRefresh, onOpenTrade })` with `useFetch('/api/desk/trades?limit=200', {pollMs: 30000, enabled: autoRefresh})`.
  - Summary tiles: 已實現損益, 未實現損益, 交易損益合計, 今日交易損益, with caption `不含利息、股息・未扣佣金`.
  - Table: 開倉 (台北) | 標的 | 狀態 | 股數 | 進場均價 | 平倉 (台北) | 出場均價 | 持有 | 損益 (USD) | 損益 % (▲/▼). The first cell holds a `<button>` that opens the popup; `reasons` render via `reasonText`.
  - Stub: `/api/desk/trades` and `/api/desk/trades/<id>` served from the fixtures, under the same fault modes as other endpoints.

- [ ] **Step 1: Failing tests**: route parse/format round trip for `#/trades/TNA-20261211T160700Z`; `#/trades/..%2Fx` and `#/trades/tna-20261211T160700Z` → `tradeId === null`; `reasonText('NO_CLOSE:TNA:2026-12-11') === 'TNA 2026-12-11 缺少收盤價'`; `formatDuration('2026-12-15T02:27:00Z','2026-12-15T22:32:00Z') === '20 小時'`, 3-day span → `'3 天'`, 45 min → `'45 分'`, `('x', null)` → `'—'`.
- [ ] **Step 2: Run** `npm --prefix frontend test` — expected: the new tests fail.
- [ ] **Step 3: Implement** the route, labels, formatter, tab, view, table, summary, stub routes, fixtures.
- [ ] **Step 4: Run** tests, oxlint (baseline), build — all green; LF check `tr -cd '\r' < <file> | wc -c` is 0 for every touched file.
- [ ] **Step 5: Commit** `git commit -m "frontend: 交易紀錄 tab with trade list, summary and #/trades route"`

### Task 4: Trade popup

**Files:**
- Create: `frontend/src/event_desk/trades/TradeModal.jsx`, `frontend/src/event_desk/trades/timeline.js`
- Modify: `frontend/src/event_desk/TradesView.jsx`, `frontend/src/App.jsx` (pass `openDecision`), `frontend/src/index.css`
- Test: `frontend/tests/timeline.test.js`

**Interfaces:**
- Consumes: `GET /api/desk/trades/<id>` payload; `KlineChart` props `symbol, bars, placed, position, timeframe, zone, crosshairIdx, onCrosshairChange, highlightedKeys, onSelectMarker, stats`; `placeMarkers(bars, markers, timeframe, zone)`; route `tradeId`.
- Produces: `buildTimeline(legs, decisions) -> [{key, timeUtc, roleLabel, arrow ('▲'|'▼'), text, researchId, linkable}]` — `text` like `買 139 @ 36.65`, `linkable` true only when the decision is `found`; the decision line adds `action size_pct% · rationale` when present. `TradeModal({ tradeId, onClose, onOpenDecision })`.
- Behaviour: opens when `route.tradeId` is set; closing navigates to `{view:'trades', tradeId:null}`. `role="dialog"`, `aria-modal="true"`, `aria-labelledby` the title. Esc, ✕ and a backdrop click close it. Focus moves into the dialog on open, Tab is trapped, and focus returns to the row button on close. Full screen below 768 px. Title shows symbol · `TRADE_STATUS` · P&L $ (%) ▲/▼ · `未扣佣金`. Then the chart (fill markers, avg-cost line; `onSelectMarker` opens the decision), the timeline (linkable rows call `onOpenDecision(researchId)`), and stats (進場均價, 出場均價, 持有, 股數). States: loading, error, 404 `找不到這筆交易`, `available:false` → `reasonText` of the reasons instead of the chart.

- [ ] **Step 1: Failing test** `buildTimeline`: 3 FAZ legs with decisions `[{research_id:'res_1', found:true, action:'BUY', size_pct:'4', rationale:'x'}, {research_id:'res_2', found:false}]` → roles `['進場','加碼','出場']`, arrows `['▲','▲','▼']`, `linkable` `[true,false,false]`, first text `買 139 @ 36.65`.
- [ ] **Step 2: Run** tests — fail. **Step 3: Implement.** **Step 4: Run** tests, oxlint, build — green; LF.
- [ ] **Step 5: Commit** `git commit -m "frontend: trade popup with chart, fills timeline and decision links"`

### Task 5: Trade-only 當日損益 / 累計損益

**Files:**
- Create: `frontend/src/event_desk/positions/dailyRows.js`
- Modify: `frontend/src/event_desk/PositionsView.jsx`, `frontend/src/event_desk/positions/PnlCard.jsx`
- Test: `frontend/tests/dailyRows.test.js`

**Interfaces:**
- Consumes: `/api/desk/trades` (`summary`, `days`) and the existing `/api/desk/daily-pnl` items.
- Produces: `mergeDailyRows(days, nlvItems) -> [{date, nlvUsd, tradePnlUsd, tradePnlPct, tradeCumUsd, tradeCumPct, nlvChangeUsd, fillsCount, updatedUtc, reasons}]`. It joins the two lists by date (`days.date` with `nlvItems.trade_date`), newest first; a missing side gives null fields. It is a join only, with no arithmetic.
- Tiles: `當日損益` = `summary.today_usd` (`today_pct`), `累計損益` = `summary.cumulative_usd` (`cumulative_pct`), each with the subtitle `僅計交易・不含利息・未扣佣金`. The latest NetLiquidation tile and the 已記錄交易日數 tile stay.
- Chart: plots `tradePnlUsd` per day.
- Table: 日期 (美東) | 淨清算價值 | 交易損益 | 交易 % | 累計交易損益 | 累計 % | 淨值變化（含利息、佣金） | 成交筆數 | 更新時間 (台北). A null trade value shows `—` with `reasonText` as a tooltip.

- [ ] **Step 1: Failing test**: `mergeDailyRows([{date:'2026-12-15', pnl_usd:'214.07', ...}], [{trade_date:'2026-12-15', daily_pnl_usd:'250.10', nlv_usd:'129000.00'}, {trade_date:'2026-12-12', ...}])` → 2 rows, newest first; the 12-15 row has `tradePnlUsd '214.07'` and `nlvChangeUsd '250.10'`; the 12-12 row has `tradePnlUsd null`.
- [ ] **Step 2–4:** run (fail) → implement → tests, oxlint, build green; LF.
- [ ] **Step 5: Commit** `git commit -m "frontend: 當日損益 and 累計損益 count trades only (no interest)"`

### Task 6: Verification

- [ ] Desk suite in the worktree: `../../../.venv/Scripts/python.exe -m pytest event_desk/tests -q -p no:cacheprovider` (all pass); `ruff check event_desk` clean.
- [ ] Release-guard static scan: `DESK_REPO_ROOT=<worktree> ../../../.venv/Scripts/python.exe -m pytest event_desk/tests/test_release_guard.py -k static_scan -q -p no:cacheprovider` → `1 passed`.
- [ ] Frontend: tests, oxlint baseline, build; LF on every changed file.
- [ ] Read-only check against the live DB: run `trades.build_trades` + `day_series` on `list_fills()` from a `mode=ro` connection (scratch script, no writes). Expected: FAZ 12-12 trade +440.63, TNA −144.76, realized total +275.26 plus later trades.
- [ ] Stub walkthrough (stub 8013 + vite 5174, headless Edge `--dump-dom`): `#/trades` and `#/trades/<fixture id>` in modes ok, http500, malformed, empty, nullsnap, missing. Expected: no `NaN`, `undefined`, `+-`, or crash text.
- [ ] Whole-branch review; one fix wave; scoped re-review.
