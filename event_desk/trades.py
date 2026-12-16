"""Round-trip trades and trade-only daily P&L, rebuilt from execution fills.

Pure functions, no I/O (the XNYS calendar is in memory). A trade is one flat-to-flat round trip in one symbol.
P&L is gross of commission and excludes interest, dividends, fees and FX. Money is Decimal throughout and is
quantized only when serialized (P&L and percentages 0.01, prices 0.0001).

Day rows are XNYS sessions. A fill belongs to the first session whose regular close is at or after the fill
time; "today" is the latest session whose regular open has passed. Day rows are valued with the desk's daily
closes (dividend/split adjusted), so they can differ slightly from the NetLiquidation change.
"""

from __future__ import annotations

import datetime as dt
import functools
import re
from decimal import ROUND_HALF_UP, Decimal

from . import calendar, settings

TRADE_ID_RE = re.compile(r"^[A-Z0-9.\-]{1,10}-\d{8}T\d{6}Z$")  # callers use fullmatch (`$` admits a final newline)

NO_MARK = "NO_MARK"
SELL_EXCEEDS_POSITION = "SELL_EXCEEDS_POSITION"
QTY_MISMATCH = "QTY_MISMATCH"
BAD_FILL_TIME = "BAD_FILL_TIME"
DAY_BASIS = "adjusted_close"

_Q2 = Decimal("0.01")
_Q4 = Decimal("0.0001")
_ZERO = Decimal(0)
_HUNDRED = Decimal(100)


def _quant(v: Decimal, q: Decimal) -> str:
    out = v.quantize(q, rounding=ROUND_HALF_UP)
    return str(out.copy_abs() if out.is_zero() else out)  # never "-0.00"


def _q2(v: Decimal) -> str:
    return _quant(v, _Q2)


def _q4(v: Decimal) -> str:
    return _quant(v, _Q4)


def _q2n(v: Decimal | None) -> str | None:
    return None if v is None else _q2(v)


def _pct(num: Decimal | None, den: Decimal | None) -> str | None:
    if num is None or den is None or den <= 0:
        return None
    return _q2(num / den * _HUNDRED)


def _iso_utc(val: str) -> str:
    return settings.parse_utc(val).astimezone(dt.timezone.utc).isoformat()


def _ny_date(val: str) -> str:
    return settings.parse_utc(val).astimezone(settings.NY).date().isoformat()


def trade_id(symbol: str, first_fill_utc: str) -> str:
    stamp = settings.parse_utc(first_fill_utc).astimezone(dt.timezone.utc).strftime("%Y%m%dT%H%M%S")
    return f"{symbol}-{stamp}Z"


def split_fills(fills: list[dict]) -> tuple[list[dict], int]:
    """(fills with a parseable fill_utc, number skipped). Callers report BAD_FILL_TIME when the count is > 0."""
    kept: list[dict] = []
    bad = 0
    for fill in fills:
        try:
            settings.parse_utc(fill["fill_utc"])
        except (KeyError, TypeError, ValueError):
            bad += 1
            continue
        kept.append(fill)
    return kept, bad


def _sorted_fills(fills: list[dict]) -> list[dict]:
    return sorted(fills, key=lambda x: (settings.parse_utc(x["fill_utc"]), x["fill_id"]))


# ---- sessions ----


@functools.lru_cache(maxsize=4096)
def _session_bounds(d: dt.date) -> tuple[dt.datetime, dt.datetime]:
    return calendar.session_bounds_utc(d)


def today_session(now_utc: dt.datetime) -> str:
    """The latest XNYS session whose regular open is at or before now (before the open: the previous session)."""
    now = settings.parse_utc(now_utc)
    cand = calendar.prev_trading_day(now.astimezone(settings.NY).date(), inclusive=True)
    if _session_bounds(cand)[0] > now:
        cand = calendar.prev_trading_day(cand)
    return cand.isoformat()


def fill_session(fill_utc: str) -> str:
    """The first XNYS session whose regular close (early closes included) is at or after the fill time."""
    t = settings.parse_utc(fill_utc)
    d = t.astimezone(settings.NY).date()
    if calendar.is_trading_day(d) and t <= _session_bounds(d)[1]:
        return d.isoformat()
    return calendar.next_trading_day(d).isoformat()


def _session_on_or_before(date: str) -> str:
    return calendar.prev_trading_day(dt.date.fromisoformat(date), inclusive=True).isoformat()


def _sessions(start: str, end: str) -> list[str]:
    out: list[str] = []
    cur = calendar.next_trading_day(dt.date.fromisoformat(start), inclusive=True)
    stop = dt.date.fromisoformat(end)
    while cur <= stop:
        out.append(cur.isoformat())
        cur = calendar.next_trading_day(cur)
    return out


# ---- marks ----


def _mark_parts(mark) -> tuple[Decimal | None, str | None, str | None]:
    """(price, source, NY date) from a `_position_mark` dict or a bare price (source and date unknown)."""
    if mark is None:
        return None, None, None
    if not isinstance(mark, dict):
        return Decimal(str(mark)), None, None
    if mark.get("price") is None:
        return None, None, None
    source = mark.get("source")
    when = mark.get("price_date")
    if source == "live_bid" and mark.get("price_utc"):
        try:
            when = _ny_date(mark["price_utc"])  # price_date stays the last daily bar's date for a live bid
        except (TypeError, ValueError):
            pass
    return Decimal(str(mark["price"])), source, when


def _today_price(mark, today: str) -> Decimal | None:
    """The live mark counts for today only if it is a fresh live bid or dated today (a bare price has no date)."""
    if not isinstance(mark, dict) or mark.get("price") is None:
        return None
    if mark.get("source") == "live_bid" or mark.get("price_date") == today:
        return Decimal(str(mark["price"]))
    return None


# ---- trades ----


class _Row(dict):
    """A serialized trade; `raw` keeps the unrounded Decimals for summarize (never part of the payload)."""

    __slots__ = ("raw",)


class _Trade:
    def __init__(self, symbol: str, first_fill_utc: str) -> None:
        self.symbol = symbol
        self.opened_utc = _iso_utc(first_fill_utc)
        self.closed_utc: str | None = None
        self.qty = 0
        self.avg = _ZERO
        self.cost = _ZERO
        self.proceeds = _ZERO
        self.bought = 0
        self.sold = 0
        self.realized = _ZERO
        self.exceeded = False
        self.live = True
        self.fills: list[dict] = []
        self.legs: list[dict] = []
        self._legs_by_ref: dict[str, dict] = {}

    def _leg(self, fill: dict, role: str) -> dict:
        ref = fill["order_ref"]
        leg = self._legs_by_ref.get(ref)
        if leg is None:
            leg = {
                "order_ref": ref,
                "research_id": fill.get("research_id"),
                "action": fill["action"],
                "role": role,
                "qty": 0,
                "_notional": _ZERO,
                "first_fill_utc": _iso_utc(fill["fill_utc"]),
                "last_fill_utc": _iso_utc(fill["fill_utc"]),
            }
            self._legs_by_ref[ref] = leg
            self.legs.append(leg)
        return leg

    def _add_to_leg(self, fill: dict, role: str) -> None:
        self.fills.append(fill)
        leg = self._leg(fill, role)
        qty = int(fill["filled_qty"])
        leg["qty"] += qty
        leg["_notional"] += qty * Decimal(str(fill["fill_price"]))
        leg["last_fill_utc"] = _iso_utc(fill["fill_utc"])
        leg["role"] = role
        if fill.get("simulated"):
            leg["simulated"] = True

    def buy(self, fill: dict) -> None:
        qty = int(fill["filled_qty"])
        price = Decimal(str(fill["fill_price"]))
        role = "add" if self.bought > 0 and self.legs else "entry"
        ref = fill["order_ref"]
        if ref in self._legs_by_ref:
            role = self._legs_by_ref[ref]["role"]
        self.avg = (self.qty * self.avg + qty * price) / (self.qty + qty)
        self.qty += qty
        self.bought += qty
        self.cost += qty * price
        self._add_to_leg(fill, role)

    def sell(self, fill: dict) -> None:
        qty = int(fill["filled_qty"])
        price = Decimal(str(fill["fill_price"]))
        when = _iso_utc(fill["fill_utc"])
        self.sold += qty
        self.proceeds += qty * price
        if qty > self.qty:
            self.exceeded = True
            matched = self.qty
            self.realized += matched * (price - self.avg)
            self.qty = 0
            self._add_to_leg(fill, "exit")
            self.live = False
            self.closed_utc = when
            return
        self.realized += qty * (price - self.avg)
        self.qty -= qty
        self._add_to_leg(fill, "exit" if self.qty == 0 else "reduce")
        if self.qty == 0:
            self.live = False
            self.closed_utc = when

    def sell_while_flat(self, fill: dict) -> None:
        """A SELL with nothing open: history starts mid-position."""
        self.exceeded = True
        qty = int(fill["filled_qty"])
        self.sold += qty
        self.proceeds += qty * Decimal(str(fill["fill_price"]))
        self._add_to_leg(fill, "exit")
        self.live = False
        self.closed_utc = _iso_utc(fill["fill_utc"])

    def _qty_mismatch(self, holdings: dict[str, Decimal] | None, holdings_utc: str | None) -> bool:
        """Open quantity differs from the broker snapshot. A snapshot older than the last fill cannot know it."""
        if holdings is None:
            return False
        if holdings_utc:
            try:
                last_fill = max(settings.parse_utc(f["fill_utc"]) for f in self.fills)
                if settings.parse_utc(holdings_utc) < last_fill:
                    return False
            except (TypeError, ValueError):
                pass
        return Decimal(str(holdings.get(self.symbol, 0))) != self.qty

    def serialize(self, mark, holdings: dict[str, Decimal] | None = None, holdings_utc: str | None = None) -> _Row:
        reasons: list[str] = []
        status = "OPEN" if self.live else "CLOSED"
        realized: Decimal | None = self.realized
        unrealized: Decimal | None = None
        total: Decimal | None = None
        price: Decimal | None = None
        source: str | None = None
        mark_date: str | None = None
        if self.exceeded:
            status = "INCOMPLETE"
            reasons.append(SELL_EXCEEDS_POSITION)
            realized = None
        elif self.live:
            price, source, mark_date = _mark_parts(mark)
            if price is None:
                reasons.append(NO_MARK)
            if self._qty_mismatch(holdings, holdings_utc):
                reasons.append(QTY_MISMATCH)
            if not reasons:
                unrealized = self.qty * (price - self.avg)
                total = self.proceeds - self.cost + self.qty * price  # == realized + unrealized, without avg rounding
        else:
            realized = self.proceeds - self.cost
            total = realized
        legs = []
        for leg in self.legs:
            vwap = leg["_notional"] / leg["qty"] if leg["qty"] else _ZERO
            legs.append({k: v for k, v in leg.items() if k != "_notional"} | {"price": _q4(vwap)})
        row = _Row(
            {
                "trade_id": trade_id(self.symbol, self.opened_utc),
                "symbol": self.symbol,
                "status": status,
                "opened_utc": self.opened_utc,
                "closed_utc": self.closed_utc,
                "open_qty": self.qty,
                "bought_qty": self.bought,
                "sold_qty": self.sold,
                "avg_entry": _q4(self.cost / self.bought) if self.bought else None,
                "avg_cost": _q4(self.avg) if self.bought else None,
                "avg_exit": _q4(self.proceeds / self.sold) if self.sold else None,
                "cost_usd": _q2(self.cost),
                "proceeds_usd": _q2(self.proceeds),
                "realized_pnl_usd": _q2n(realized),
                "unrealized_pnl_usd": _q2n(unrealized),
                "mark": None if price is None else _q4(price),
                "mark_date": mark_date,
                "mark_source": source,
                "pnl_usd": _q2n(total),
                "pnl_pct": _pct(total, self.cost),
                "legs": legs,
                "reasons": reasons,
            }
        )
        row.raw = {"realized": realized, "unrealized": unrealized, "total": total}
        return row


def _walk(fills: list[dict]) -> list[_Trade]:
    """Group parseable fills into flat-to-flat trades per symbol, in fill order."""
    by_symbol: dict[str, list[dict]] = {}
    for fill in _sorted_fills(fills):
        by_symbol.setdefault(fill["symbol"], []).append(fill)
    out: list[_Trade] = []
    for symbol, sym_fills in by_symbol.items():
        cur: _Trade | None = None
        for fill in sym_fills:
            if fill["action"] == "BUY":
                if cur is None or not cur.live:
                    cur = _Trade(symbol, fill["fill_utc"])
                    out.append(cur)
                cur.buy(fill)
            else:
                if cur is None or (not cur.live and not cur.exceeded):
                    cur = _Trade(symbol, fill["fill_utc"])
                    out.append(cur)
                    cur.sell_while_flat(fill)
                elif cur.live:
                    cur.sell(fill)
                else:  # further SELLs while still flat extend the INCOMPLETE trade
                    cur.sell_while_flat(fill)
    return out


def build_trades(
    fills: list[dict],
    marks: dict,
    *,
    holdings: dict[str, Decimal] | None = None,
    holdings_utc: str | None = None,
    backfill: dict[str, dict] | None = None,
) -> list[dict]:
    """Rebuild round-trip trades, newest first by opened_utc.

    backfill: `apply_backfill` annotations; a trade closed or reduced by a simulated `bf:` fill gets a `backfill` block.
    marks: symbol -> `_position_mark` dict ({price, source, price_date, price_utc}) or a bare Decimal price.
    holdings: symbol -> quantity from a broker holdings snapshot (None: no snapshot, no QTY_MISMATCH check)."""
    good, _ = split_fills(fills)
    rows = []
    for t in _walk(good):
        row = t.serialize(marks.get(t.symbol), holdings, holdings_utc)
        block = _backfill_block(t, backfill) if backfill else None
        if block is not None:
            row["backfill"] = block
        rows.append(row)
    rows.sort(key=lambda r: (settings.parse_utc(r["opened_utc"]), r["trade_id"]), reverse=True)
    return rows


# ---- downtime backfill ----

BACKFILL_LABEL = "系統關閉 · AI 模擬補登"


def _dec_str(v: Decimal) -> str:
    return format(v.normalize(), "f") if v else "0"


def _qty_val(v: Decimal) -> int | Decimal:
    return int(v) if v == v.to_integral_value() else v


def _working_at_gap_start(fill: dict, row: dict, order_created: dict[str, str] | None) -> bool:
    """True when the SELL fill's order was created at or before the row's gap start: it was working when the outage
    began, so the simulation never counted its quantity (backfill_state leaves working SELLs out) and it cannot be
    the late real sell that replaced the simulated one. False when either time is unknown (matched as before)."""
    if not order_created or not row.get("gap_start_utc"):
        return False
    created = order_created.get(str(fill.get("order_ref") or ""))
    if not created:
        return False
    try:
        return settings.parse_utc(created) <= settings.parse_utc(row["gap_start_utc"])
    except (TypeError, ValueError):
        return False


def _match_backfill(fills: list[dict], rows: list[dict], order_created: dict[str, str] | None = None):
    """Match each APPLIED row's quantity FIFO against later real SELLs of its symbol.

    order_created: order_ref -> the order's created_utc; with a row's gap_start_utc it leaves out, for that row only,
    SELLs that were already working at its gap start. Unmatched fills stay counted as real SELLs (quantities conserved).
    Returns (used, results): used[fill_id] = quantity taken from that real SELL; results[row_id] =
    (uncounted pieces, unmatched quantity)."""
    pool: dict[str, list[list]] = {}
    for fill in _sorted_fills([f for f in fills if f["action"] == "SELL" and not f.get("simulated")]):
        pool.setdefault(fill["symbol"], []).append([fill, Decimal(str(fill["filled_qty"]))])
    used: dict[str, Decimal] = {}
    results: dict[int, tuple[list[dict], Decimal]] = {}
    usable = [r for r in rows if r.get("fill_utc") and r.get("fill_price") and r.get("quantity")]
    for row in sorted(usable, key=lambda r: (settings.parse_utc(r["fill_utc"]), r["id"])):
        sim_t = settings.parse_utc(row["fill_utc"])
        need = Decimal(str(row["quantity"]))
        pieces: list[dict] = []
        for item in pool.get(row["symbol"], []):
            if need <= 0:
                break
            fill, left = item
            if left <= 0 or settings.parse_utc(fill["fill_utc"]) <= sim_t:
                continue
            if _working_at_gap_start(fill, row, order_created):
                continue
            take = min(left, need)
            item[1] = left - take
            need -= take
            used[fill["fill_id"]] = used.get(fill["fill_id"], _ZERO) + take
            pieces.append(
                {
                    "fill_id": fill["fill_id"],
                    "qty": _qty_val(take),
                    "price": str(fill["fill_price"]),
                    "fill_utc": _iso_utc(fill["fill_utc"]),
                }
            )
        results[row["id"]] = (pieces, need)
    return used, results


def apply_backfill(
    fills: list[dict],
    rows: list[dict],
    holdings: dict[str, Decimal] | None,
    *,
    order_created: dict[str, str] | None = None,
) -> tuple[list[dict], dict[str, Decimal] | None, dict[str, dict]]:
    """Count each APPLIED simulated outage exit as a SELL and stop counting the late real SELL it replaced.

    order_created: see `_match_backfill`.
    Returns (counted fills, holdings less each row's still-unmatched quantity, annotations by `bf:<id>`)."""
    if not rows:
        return fills, holdings, {}
    used, results = _match_backfill(fills, rows, order_created)
    counted: list[dict] = []
    for fill in fills:
        took = used.get(fill["fill_id"])
        if not took:
            counted.append(fill)
            continue
        left = Decimal(str(fill["filled_qty"])) - took
        if left > 0:
            counted.append({**fill, "filled_qty": _qty_val(left)})
    annotations: dict[str, dict] = {}
    adjusted = None if holdings is None else dict(holdings)
    for row in rows:
        if row["id"] not in results:
            continue
        pieces, unmatched = results[row["id"]]
        key = f"bf:{row['id']}"
        counted.append(
            {
                "fill_id": key,
                "order_ref": f"backfill:{row['id']}",
                "research_id": row.get("research_id"),
                "symbol": row["symbol"],
                "action": "SELL",
                "filled_qty": _qty_val(Decimal(str(row["quantity"]))),
                "fill_price": row["fill_price"],
                "fill_utc": row["fill_utc"],
                "commission": None,
                "simulated": True,
            }
        )
        annotations[key] = {"row": row, "uncounted": pieces, "unmatched_qty": unmatched}
        if adjusted is not None and unmatched > 0:
            have = Decimal(str(adjusted.get(row["symbol"], 0)))
            adjusted[row["symbol"]] = max(_ZERO, have - unmatched)
    return counted, adjusted, annotations


def backfill_unmatched(
    fills: list[dict], rows: list[dict], *, order_created: dict[str, str] | None = None
) -> dict[int, Decimal]:
    """Row id -> quantity of the simulated exit that no later real SELL has covered yet (order_created: see
    `_match_backfill`)."""
    _, results = _match_backfill(fills, rows, order_created)
    return {rid: unmatched for rid, (_, unmatched) in results.items()}


def _backfill_block(trade: _Trade, backfill: dict[str, dict]) -> dict | None:
    ann = [backfill[f["fill_id"]] for f in trade.fills if f.get("simulated") and f["fill_id"] in backfill]
    if not ann:
        return None
    row = ann[-1]["row"]
    closing = [a["row"] for a in ann if a["row"].get("close_order_ref")]
    close_row = closing[-1] if closing else row
    return {
        "label": BACKFILL_LABEL,
        "outage_id": row.get("outage_id"),
        "gap_start_utc": row.get("gap_start_utc"),
        "gap_end_utc": row.get("gap_end_utc"),
        "reason_code": row.get("reason_code"),
        "research_id": row.get("research_id"),
        "fill_basis": row.get("fill_basis"),
        "uncounted": [p for a in ann for p in a["uncounted"]],
        "still_held_qty": _dec_str(sum((a["unmatched_qty"] for a in ann), _ZERO)),
        "close_order_ref": close_row.get("close_order_ref"),
        "close_status": close_row.get("close_status"),
        "close_tif": close_row.get("close_tif"),  # DAY: a working limit sent today; OPG: the next open (R36)
    }


# ---- days ----


def day_series(
    fills: list[dict],
    closes: dict[str, dict[str, Decimal]],
    today_ny: str,
    today_marks: dict,
    nlv_rows: list[dict],
) -> list[dict]:
    """Trade-only mark-to-market P&L per XNYS session, newest first.

    today_marks: symbol -> `_position_mark` dict; it prices today only when it is a live bid or dated today,
    else today's daily close is used.
    cum(D) = sum over symbols of qty_end(D) * mark(D) - net cash out through D; pnl(D) = cum(D) - cum(previous row).
    A held symbol without a mark makes that row null (NO_CLOSE, or STALE_MARK on today) and leaves later rows alone.
    Fills of INCOMPLETE trades are left out (their cost is unknown, as in summarize) and flag their session.
    A non-session today_ny means the previous session; fills after today's close are held in today's row until
    the next session opens."""
    good, _ = split_fills(fills)
    if not good:
        return []
    today = _session_on_or_before(today_ny)
    walked = _walk(good)
    first_day = today
    fills_count: dict[str, int] = {}
    incomplete_days: set[str] = set()
    flows: dict[str, list[tuple[str, int, Decimal]]] = {}
    for t in walked:
        for fill in t.fills:
            d = min(fill_session(fill["fill_utc"]), today)
            first_day = min(first_day, d)
            fills_count[d] = fills_count.get(d, 0) + 1
            if t.exceeded:
                incomplete_days.add(d)
                continue
            q = int(fill["filled_qty"])
            notional = q * Decimal(str(fill["fill_price"]))
            dq, cash = (q, notional) if fill["action"] == "BUY" else (-q, -notional)
            flows.setdefault(d, []).append((t.symbol, dq, cash))

    def mark_for(sym: str, date: str) -> Decimal | None:
        if date == today:
            live = _today_price(today_marks.get(sym), today)
            if live is not None:
                return live
        close = closes.get(sym, {}).get(date)
        return None if close is None else Decimal(str(close))

    nlv_by_date = {}
    earliest: dict | None = None
    for row in nlv_rows:
        d = row.get("trade_date") or row.get("date")
        if d:
            nlv_by_date[d] = row
            if earliest is None or d < (earliest.get("trade_date") or earliest.get("date")):
                earliest = row
    base = Decimal(str(earliest["nlv_usd"])) if earliest and earliest.get("nlv_usd") is not None else None

    qty: dict[str, int] = {}
    cash_out: dict[str, Decimal] = {}
    prev_cum: Decimal | None = _ZERO
    rows: list[dict] = []
    for date in _sessions(first_day, today):
        for sym, dq, cash in flows.get(date, []):
            qty[sym] = qty.get(sym, 0) + dq
            cash_out[sym] = cash_out.get(sym, _ZERO) + cash
        reasons = [SELL_EXCEEDS_POSITION] if date in incomplete_days else []
        cum: Decimal | None = _ZERO
        for sym in sorted(cash_out):
            value = -cash_out[sym]
            if qty[sym] != 0:
                m = mark_for(sym, date)
                if m is None:
                    reasons.append(f"STALE_MARK:{sym}" if date == today else f"NO_CLOSE:{sym}:{date}")
                    cum = None
                    continue
                value += qty[sym] * m
            if cum is not None:
                cum += value
        pnl = None if (cum is None or prev_cum is None) else cum - prev_cum
        prev_cum = cum
        nlv_row = nlv_by_date.get(date)
        prev_nlv = None
        if nlv_row and nlv_row.get("prev_nlv_usd") is not None:
            prev_nlv = Decimal(str(nlv_row["prev_nlv_usd"]))
        rows.append(
            {
                "date": date,
                "pnl_usd": _q2n(pnl),
                "pnl_pct": _pct(pnl, prev_nlv),
                "cum_pnl_usd": _q2n(cum),
                "cum_pnl_pct": _pct(cum, base),
                "fills_count": fills_count.get(date, 0),
                "reasons": reasons,
            }
        )
    rows.reverse()
    return rows


def _raw(t: dict) -> dict:
    raw = getattr(t, "raw", None)
    if raw is not None:
        return raw

    def dec(key: str) -> Decimal | None:
        return None if t.get(key) is None else Decimal(t[key])

    return {"realized": dec("realized_pnl_usd"), "unrealized": dec("unrealized_pnl_usd"), "total": dec("pnl_usd")}


def summarize(
    trades: list[dict],
    days: list[dict],
    today_ny: str,
    *,
    baseline_nlv: Decimal | None = None,
    extra_reasons: list[str] | tuple[str, ...] = (),
) -> dict:
    """Totals over trades (unrounded sums), today's row and every reason code once."""
    today = _session_on_or_before(today_ny)
    realized = _ZERO
    unrealized: Decimal | None = _ZERO
    cumulative: Decimal | None = _ZERO
    reasons: list[str] = []
    open_count = closed_count = win = loss = 0
    closed_pcts: list[Decimal] = []  # each closed trade's shown 損益 %, for the simple per-trade average
    includes_backfill = any("backfill" in t for t in trades)
    for t in trades:
        for r in t["reasons"]:
            if r not in reasons:
                reasons.append(r)
        if t["status"] == "INCOMPLETE":
            continue
        raw = _raw(t)
        realized += raw["realized"]
        if t["status"] == "OPEN":
            open_count += 1
            if raw["unrealized"] is None:
                unrealized = None
            elif unrealized is not None:
                unrealized += raw["unrealized"]
        else:
            closed_count += 1
            if t.get("pnl_pct") is not None:
                closed_pcts.append(Decimal(t["pnl_pct"]))
            shown = Decimal(t["pnl_usd"])  # win/loss follow the rounded figure the user sees
            if shown > 0:
                win += 1
            elif shown < 0:
                loss += 1
        if raw["total"] is None:
            cumulative = None
        elif cumulative is not None:
            cumulative += raw["total"]
    today_row = next((d for d in days if d["date"] == today), None)
    cum_pct = days[0]["cum_pnl_pct"] if days else None
    if baseline_nlv is not None:
        cum_pct = _pct(cumulative, baseline_nlv)
    for d in days:
        for r in d["reasons"]:
            if r not in reasons:
                reasons.append(r)
    for r in extra_reasons:
        if r not in reasons:
            reasons.append(r)
    return {
        "realized_usd": _q2(realized),
        "unrealized_usd": _q2n(unrealized),
        "cumulative_usd": _q2n(cumulative),
        "cumulative_pct": cum_pct,
        "today_date": today,
        "today_usd": today_row["pnl_usd"] if today_row else "0.00",
        "today_pct": today_row["pnl_pct"] if today_row else "0.00",
        "day_basis": DAY_BASIS,
        "open_count": open_count,
        "closed_count": closed_count,
        "win_count": win,
        "loss_count": loss,
        "avg_pnl_pct": _q2(sum(closed_pcts) / len(closed_pcts)) if closed_pcts else None,
        "reasons": reasons,
        "includes_backfill": includes_backfill,
        "gross_of_commission": True,
        "excludes": ["interest", "dividends", "fees", "fx"],
    }
