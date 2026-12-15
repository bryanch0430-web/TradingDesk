"""Round-trip trades and trade-only daily P&L, rebuilt from execution fills.

Pure functions, no I/O. A trade is one flat-to-flat round trip in one symbol. P&L is gross of
commission and excludes interest, dividends, fees and FX. Money is Decimal throughout and is
quantized only when serialized (P&L and percentages 0.01, prices 0.0001).
"""

from __future__ import annotations

import datetime as dt
import re
from decimal import ROUND_HALF_UP, Decimal

from . import settings

TRADE_ID_RE = re.compile(r"^[A-Z0-9.\-]{1,10}-\d{8}T\d{6}Z$")

NO_MARK = "NO_MARK"
SELL_EXCEEDS_POSITION = "SELL_EXCEEDS_POSITION"

_Q2 = Decimal("0.01")
_Q4 = Decimal("0.0001")
_ZERO = Decimal(0)
_HUNDRED = Decimal(100)


def _q2(v: Decimal) -> str:
    return str(v.quantize(_Q2, rounding=ROUND_HALF_UP))


def _q4(v: Decimal) -> str:
    return str(v.quantize(_Q4, rounding=ROUND_HALF_UP))


def _q2n(v: Decimal | None) -> str | None:
    return None if v is None else _q2(v)


def _pct(num: Decimal | None, den: Decimal | None) -> str | None:
    if num is None or den is None or den <= 0:
        return None
    return _q2(num / den * _HUNDRED)


def _iso_utc(val: str) -> str:
    return settings.parse_utc(val).astimezone(dt.timezone.utc).isoformat()


def trade_id(symbol: str, first_fill_utc: str) -> str:
    stamp = settings.parse_utc(first_fill_utc).astimezone(dt.timezone.utc).strftime("%Y%m%dT%H%M%S")
    return f"{symbol}-{stamp}Z"


def _sorted_fills(fills: list[dict]) -> list[dict]:
    return sorted(fills, key=lambda x: (settings.parse_utc(x["fill_utc"]), x["fill_id"]))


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
        leg = self._leg(fill, role)
        qty = int(fill["filled_qty"])
        leg["qty"] += qty
        leg["_notional"] += qty * Decimal(str(fill["fill_price"]))
        leg["last_fill_utc"] = _iso_utc(fill["fill_utc"])
        leg["role"] = role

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

    def serialize(self, mark: Decimal | None) -> dict:
        reasons: list[str] = []
        status = "OPEN" if self.live else "CLOSED"
        realized: Decimal | None = self.realized
        unrealized: Decimal | None = None
        pnl: Decimal | None = None
        mark_s: str | None = None
        if self.exceeded:
            status = "INCOMPLETE"
            reasons.append(SELL_EXCEEDS_POSITION)
            realized = None
        elif self.live:
            if mark is None:
                reasons.append(NO_MARK)
            else:
                mark_s = _q4(mark)
                unrealized = self.qty * (mark - self.avg)
                pnl = self.realized + unrealized
        else:
            realized = self.proceeds - self.cost
            pnl = realized
        legs = []
        for leg in self.legs:
            vwap = leg["_notional"] / leg["qty"] if leg["qty"] else _ZERO
            legs.append({k: v for k, v in leg.items() if k != "_notional"} | {"price": _q4(vwap)})
        avg_entry = self.cost / self.bought if self.bought else _ZERO
        return {
            "trade_id": trade_id(self.symbol, self.opened_utc),
            "symbol": self.symbol,
            "status": status,
            "opened_utc": self.opened_utc,
            "closed_utc": self.closed_utc,
            "open_qty": self.qty,
            "bought_qty": self.bought,
            "sold_qty": self.sold,
            "avg_entry": _q4(avg_entry),
            "avg_exit": _q4(self.proceeds / self.sold) if self.sold else None,
            "cost_usd": _q2(self.cost),
            "proceeds_usd": _q2(self.proceeds),
            "realized_pnl_usd": _q2n(realized),
            "unrealized_pnl_usd": _q2n(unrealized),
            "mark": mark_s,
            "pnl_usd": _q2n(pnl),
            "pnl_pct": _pct(pnl, self.cost),
            "legs": legs,
            "reasons": reasons,
        }


def build_trades(fills: list[dict], marks: dict[str, Decimal | None]) -> list[dict]:
    """Rebuild round-trip trades, newest first by opened_utc."""
    by_symbol: dict[str, list[dict]] = {}
    for fill in _sorted_fills(fills):
        by_symbol.setdefault(fill["symbol"], []).append(fill)
    out: list[tuple[_Trade, Decimal | None]] = []
    for symbol, sym_fills in by_symbol.items():
        mark = marks.get(symbol)
        cur: _Trade | None = None
        for fill in sym_fills:
            if fill["action"] == "BUY":
                if cur is None or not cur.live:
                    cur = _Trade(symbol, fill["fill_utc"])
                    out.append((cur, mark))
                cur.buy(fill)
            else:
                if cur is None or (not cur.live and not cur.exceeded):
                    cur = _Trade(symbol, fill["fill_utc"])
                    out.append((cur, mark))
                    cur.sell_while_flat(fill)
                elif cur.live:
                    cur.sell(fill)
                else:  # further SELLs while still flat extend the INCOMPLETE trade
                    cur.sell_while_flat(fill)
    rows = [t.serialize(m) for t, m in out]
    rows.sort(key=lambda r: (settings.parse_utc(r["opened_utc"]), r["trade_id"]), reverse=True)
    return rows


def _ny_date(fill_utc: str) -> str:
    return settings.parse_utc(fill_utc).astimezone(settings.NY).date().isoformat()


def day_series(
    fills: list[dict],
    closes: dict[str, dict[str, Decimal]],
    today_ny: str,
    today_marks: dict[str, Decimal | None],
    nlv_rows: list[dict],
) -> list[dict]:
    """Trade-only mark-to-market P&L per NY date, newest first."""
    by_symbol: dict[str, list[dict]] = {}
    for fill in _sorted_fills(fills):
        by_symbol.setdefault(fill["symbol"], []).append(fill)

    day_pnl: dict[str, Decimal | None] = {}
    day_reasons: dict[str, list[str]] = {}
    day_fills: dict[str, int] = {}

    def add_reason(date: str, reason: str) -> None:
        lst = day_reasons.setdefault(date, [])
        if reason not in lst:
            lst.append(reason)

    for symbol, sym_fills in by_symbol.items():
        per_day: dict[str, list[dict]] = {}
        for fill in sym_fills:
            per_day.setdefault(_ny_date(fill["fill_utc"]), []).append(fill)
        for date, lst in per_day.items():
            day_fills[date] = day_fills.get(date, 0) + len(lst)
        sym_closes = closes.get(symbol, {})
        first = min(per_day)
        candidates = sorted(set(per_day) | {d for d in sym_closes if first <= d <= today_ny} | {today_ny})

        def mark_for(date: str, _symbol: str = symbol, _closes: dict = sym_closes) -> Decimal | None:
            if date == today_ny:
                m = today_marks.get(_symbol)
                return m if m is not None else _closes.get(date)
            return _closes.get(date)

        qty = 0
        prev: tuple[str, int] | None = None  # (date, qty_end)
        for date in candidates:
            fills_today = per_day.get(date, [])
            cash_out = _ZERO
            overshoot = False
            for fill in fills_today:
                q = int(fill["filled_qty"])
                notional = q * Decimal(str(fill["fill_price"]))
                if fill["action"] == "BUY":
                    qty += q
                    cash_out += notional
                else:
                    if q > qty:
                        overshoot = True
                        qty = 0
                    else:
                        qty -= q
                    cash_out -= notional
            if not fills_today and qty == 0:
                prev = (date, 0)
                continue
            value: Decimal | None = _ZERO
            if overshoot:
                value = None
                add_reason(date, SELL_EXCEEDS_POSITION)
            end_term = _ZERO
            if qty != 0:
                m = mark_for(date)
                if m is None:
                    value = None
                    add_reason(date, f"NO_CLOSE:{symbol}:{date}")
                else:
                    end_term = qty * m
            prev_term = _ZERO
            if prev is not None and prev[1] != 0:
                pm = mark_for(prev[0])
                if pm is None:
                    value = None
                    add_reason(date, f"NO_CLOSE:{symbol}:{prev[0]}")
                else:
                    prev_term = prev[1] * pm
            if value is not None:
                value = end_term - prev_term - cash_out
            prev = (date, qty)
            cur = day_pnl.get(date, _ZERO) if date in day_pnl else _ZERO
            day_pnl[date] = None if (value is None or cur is None) else cur + value

    nlv_by_date = {}
    earliest: dict | None = None
    for row in nlv_rows:
        d = row.get("trade_date") or row.get("date")
        if d:
            nlv_by_date[d] = row
            if earliest is None or d < (earliest.get("trade_date") or earliest.get("date")):
                earliest = row
    base = Decimal(str(earliest["nlv_usd"])) if earliest and earliest.get("nlv_usd") is not None else None

    rows: list[dict] = []
    cum: Decimal | None = _ZERO
    for date in sorted(day_pnl):
        pnl = day_pnl[date]
        cum = None if (cum is None or pnl is None) else cum + pnl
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
                "fills_count": day_fills.get(date, 0),
                "reasons": day_reasons.get(date, []),
            }
        )
    rows.reverse()
    return rows


def summarize(
    trades: list[dict], days: list[dict], today_ny: str, *, baseline_nlv: Decimal | None = None
) -> dict:
    realized = _ZERO
    unrealized: Decimal | None = _ZERO
    reasons: list[str] = []
    open_count = closed_count = win = loss = 0
    for t in trades:
        for r in t["reasons"]:
            if r not in reasons:
                reasons.append(r)
        if t["status"] == "INCOMPLETE":
            continue
        realized += Decimal(t["realized_pnl_usd"])
        if t["status"] == "OPEN":
            open_count += 1
            if t["unrealized_pnl_usd"] is None:
                unrealized = None
            elif unrealized is not None:
                unrealized += Decimal(t["unrealized_pnl_usd"])
        else:
            closed_count += 1
            pnl = Decimal(t["pnl_usd"])
            if pnl > 0:
                win += 1
            elif pnl < 0:
                loss += 1
    cumulative = None if unrealized is None else realized + unrealized
    today_row = next((d for d in days if d["date"] == today_ny), None)
    cum_pct = days[0]["cum_pnl_pct"] if days else None
    if baseline_nlv is not None:
        cum_pct = _pct(cumulative, baseline_nlv)
    for d in days:
        for r in d["reasons"]:
            if r not in reasons:
                reasons.append(r)
    return {
        "realized_usd": _q2(realized),
        "unrealized_usd": _q2n(unrealized),
        "cumulative_usd": _q2n(cumulative),
        "cumulative_pct": cum_pct,
        "today_usd": today_row["pnl_usd"] if today_row else "0.00",
        "today_pct": today_row["pnl_pct"] if today_row else "0.00",
        "open_count": open_count,
        "closed_count": closed_count,
        "win_count": win,
        "loss_count": loss,
        "reasons": reasons,
        "gross_of_commission": True,
        "excludes": ["interest", "dividends", "fees", "fx"],
    }
