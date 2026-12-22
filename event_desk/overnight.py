"""Overnight lean: a research fact shown to the AI when it reviews a position whose planned time is over.

Leveraged equity bull funds whose index is above its 200-day mean earned about +0.15% from the close to the next open
(2009-2026, t about 5) and nothing in the next day's session; their inverse funds lost about 0.10% over the same nights.
Below the 200-day mean there was no reliable effect. Evidence: reports/edge_search_2026-12-22.md.

Pure: no database, broker or network access. It never decides, sizes or places anything: the AI still chooses SELL or
HOLD, and stops, take-profit and risk checks are untouched. No lean is given while a price exit is true.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable, Mapping, Sequence
from decimal import Decimal, InvalidOperation

from event_desk import calendar, settings
from event_desk.data import Bar

HOLD_TO_NEXT_OPEN = "HOLD_TO_NEXT_OPEN"
SELL_AT_OPEN = "SELL_AT_OPEN"
SELL_BEFORE_CLOSE = "SELL_BEFORE_CLOSE"
LEANS = (HOLD_TO_NEXT_OPEN, SELL_AT_OPEN, SELL_BEFORE_CLOSE)

# the seven themes the effect was tested on; gold, silver and Treasury funds were not
THEMES = frozenset({"S&P 500", "Semiconductors", "Technology", "Financials", "Biotech", "Small caps", "Energy"})
TREND_DAYS = 200

_BASIS = {
    HOLD_TO_NEXT_OPEN: "2009-2026: about +0.15% per night, 57% of nights up; 1 night in 100 lost over 6%, worst -23.5%",
    SELL_AT_OPEN: "2009-2026: the gain was over by the open; the day session after it averaged about 0%",
    SELL_BEFORE_CLOSE: "2009-2026: inverse funds lost about 0.10% per night while their index was in an uptrend",
}


def index_trend(bars: Sequence[Bar], leverage: int) -> str | None:
    """UP / DOWN: the bull fund's unlevered index (its daily returns / leverage, compounded) against its 200-day mean."""
    closes = [float(b.c) for b in bars]
    if len(closes) < TREND_DAYS or leverage <= 0 or min(closes) <= 0:
        return None
    index = [1.0]
    for prev, cur in zip(closes, closes[1:], strict=False):
        index.append(index[-1] * (1 + (cur / prev - 1) / leverage))
    return "UP" if index[-1] > sum(index[-TREND_DAYS:]) / TREND_DAYS else "DOWN"


def _dec(value: object) -> Decimal | None:
    try:
        d = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return d if d.is_finite() else None


def _price_exit_clear(position: Mapping) -> bool:
    """True only when the mark is known and no stop, trailing stop or take-profit level is reached."""
    mark = _dec(position.get("mark_price"))
    if mark is None:
        return False
    for key in ("stop_level", "trailing_stop_level"):
        level = _dec(position.get(key))
        if level is not None and mark <= level:
            return False
    target = _dec(position.get("take_profit_level"))
    return target is None or mark < target


def lean_for(
    *,
    symbol: str,
    payload: Mapping,
    position: Mapping,
    cfg: Mapping,
    now_utc: dt.datetime,
    load_bars: Callable[[str], Sequence[Bar]],
) -> dict | None:
    """The lean for one held position under an EOD_EXIT / TIME_STOP review, or None (no lean: decide as usual)."""
    if (cfg.get("profitability") or {}).get("overnight_lean") is not True or payload.get("sell_review_retry"):
        return None
    reasons = {payload.get("reason_code"), *(payload.get("reason_codes") or [])}
    in_session = calendar.session_info(now_utc)["session"] == "RTH"
    if reasons == {"TIME_STOP"} and not in_session:
        before_close = False
    elif "EOD_EXIT" in reasons and reasons <= {"EOD_EXIT", "TIME_STOP"} and in_session:
        before_close = True
    else:
        return None
    etfs = list(cfg.get("etfs") or [])
    fund = next((e for e in etfs if e.symbol == symbol), None)
    if fund is None or fund.theme not in THEMES or not _price_exit_clear(position):
        return None
    bull = next((e for e in etfs if e.theme == fund.theme and settings.side_sign(e.side) > 0 and e.leverage > 1), None)
    if bull is None:
        return None
    bars = load_bars(bull.symbol)
    today = now_utc.astimezone(settings.NY).date()
    if not bars or bars[-1].d < calendar.prev_trading_day(calendar.prev_trading_day(today)):
        return None  # stale: the trend may have changed
    if index_trend(bars, bull.leverage) != "UP":
        return None
    if settings.side_sign(fund.side) > 0:
        lean = HOLD_TO_NEXT_OPEN if before_close else SELL_AT_OPEN
    elif before_close:
        lean = SELL_BEFORE_CLOSE
    else:
        return None
    return {"lean": lean, "index_trend": "UP", "trend_asof": bars[-1].d.isoformat(), "basis": _BASIS[lean]}
