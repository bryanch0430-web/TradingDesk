"""US equity market trading calendar (XNYS) using exchange_calendars."""

from __future__ import annotations

import datetime as dt
import functools
import math
from typing import NamedTuple
from zoneinfo import ZoneInfo

import exchange_calendars as xcals
import pandas as pd

NY = ZoneInfo("America/New_York")


@functools.lru_cache(maxsize=1)
def _cal():
    return xcals.get_calendar("XNYS")


def _ts_utc(val) -> dt.datetime:
    ts = pd.Timestamp(val)
    if ts.tzinfo is None:
        ts = ts.tz_localize("UTC")
    else:
        ts = ts.tz_convert("UTC")
    return ts.to_pydatetime()


def is_trading_day(d: dt.date) -> bool:
    return bool(_cal().is_session(pd.Timestamp(d)))


def session_bounds_utc(d: dt.date) -> tuple[dt.datetime, dt.datetime]:
    """Return (rth_open_utc, rth_close_utc) for an XNYS session date."""
    cal = _cal()
    day = pd.Timestamp(d)
    if not cal.is_session(day):
        raise ValueError(f"{d.isoformat()} is not an XNYS trading session")
    return _ts_utc(cal.session_open(day)), _ts_utc(cal.session_close(day))


def is_early_close(d: dt.date) -> bool:
    if not is_trading_day(d):
        return False
    _, close_utc = session_bounds_utc(d)
    return close_utc.astimezone(NY).time() < dt.time(16, 0)


def next_trading_day(d: dt.date, inclusive: bool = False) -> dt.date:
    cur = d if inclusive else d + dt.timedelta(days=1)
    cal = _cal()
    while not cal.is_session(pd.Timestamp(cur)):
        cur += dt.timedelta(days=1)
    return cur


def prev_trading_day(d: dt.date, inclusive: bool = False) -> dt.date:
    cur = d if inclusive else d - dt.timedelta(days=1)
    cal = _cal()
    while not cal.is_session(pd.Timestamp(cur)):
        cur -= dt.timedelta(days=1)
    return cur


def latest_closed_session(now_utc: dt.datetime, grace_minutes: int = 60) -> dt.date:
    """Last XNYS trading day whose regular close is at least grace_minutes before now_utc."""
    ny_date = now_utc.astimezone(NY).date()
    cand = prev_trading_day(ny_date, inclusive=True)
    for _ in range(10):
        _, close_utc = session_bounds_utc(cand)
        if now_utc >= close_utc + dt.timedelta(minutes=grace_minutes):
            return cand
        cand = prev_trading_day(cand, inclusive=False)
    return cand


def moo_cutoff_utc(session_date: dt.date, cutoff_minutes_before_open: int = 5) -> dt.datetime:
    open_utc, _ = session_bounds_utc(session_date)
    return open_utc - dt.timedelta(minutes=cutoff_minutes_before_open)


def session_info(now_utc: dt.datetime, moo_cutoff_minutes: int = 5) -> dict:
    """Classify current market session (RTH, PRE_MARKET, AFTER_HOURS, CLOSED) and next MOO target."""
    if now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=dt.timezone.utc)
    ny_now = now_utc.astimezone(NY)
    ny_date = ny_now.date()
    trading_today = is_trading_day(ny_date)

    rth_open_utc = None
    rth_close_utc = None
    early_close = False

    if trading_today:
        rth_open_utc, rth_close_utc = session_bounds_utc(ny_date)
        early_close = rth_close_utc.astimezone(NY).time() < dt.time(16, 0)
        pre_open_utc = dt.datetime.combine(ny_date, dt.time(4, 0), tzinfo=NY).astimezone(dt.timezone.utc)
        after_end_utc = dt.datetime.combine(ny_date, dt.time(20, 0), tzinfo=NY).astimezone(dt.timezone.utc)
        if rth_open_utc <= now_utc < rth_close_utc:
            session = "RTH"
        elif pre_open_utc <= now_utc < rth_open_utc:
            session = "PRE_MARKET"
        elif rth_close_utc <= now_utc < after_end_utc:
            session = "AFTER_HOURS"
        else:
            session = "CLOSED"
    else:
        session = "CLOSED"

    if trading_today and rth_open_utc is not None and now_utc < rth_open_utc:
        next_rth_date = ny_date
        next_rth_open_utc = rth_open_utc
    else:
        next_rth_date = next_trading_day(ny_date, inclusive=False)
        next_rth_open_utc, _ = session_bounds_utc(next_rth_date)

    # Next session eligible for MOO/OPG orders before its open cutoff
    cand_moo = ny_date if trading_today else next_trading_day(ny_date, inclusive=False)
    cutoff = moo_cutoff_utc(cand_moo, moo_cutoff_minutes)
    if now_utc > cutoff:
        cand_moo = next_trading_day(cand_moo, inclusive=False)
        cutoff = moo_cutoff_utc(cand_moo, moo_cutoff_minutes)

    return {
        "session": session,
        "ny_date": ny_date.isoformat(),
        "is_trading_day": trading_today,
        "is_early_close": early_close,
        "rth_open_utc": rth_open_utc.isoformat(timespec="seconds") if rth_open_utc else None,
        "rth_close_utc": rth_close_utc.isoformat(timespec="seconds") if rth_close_utc else None,
        "next_rth_date": next_rth_date.isoformat(),
        "next_rth_open_utc": next_rth_open_utc.isoformat(timespec="seconds"),
        "next_moo_session_date": cand_moo.isoformat(),
        "moo_cutoff_utc": cutoff.isoformat(timespec="seconds"),
    }


class CutoffResult(NamedTuple):
    in_cutoff: bool
    close_utc: dt.datetime | None
    cutoff_utc: dt.datetime | None
    reason: str


def new_position_cutoff(now_utc: dt.datetime, minutes) -> CutoffResult:
    """True inside [regular close - minutes, regular close) of an XNYS session; fail closed (True) if the calendar cannot answer."""
    if isinstance(minutes, bool) or not isinstance(minutes, (int, float)) or not math.isfinite(minutes) or minutes < 0:
        raise ValueError(f"new_position_cutoff minutes must be a finite number >= 0, got {minutes!r}")
    try:
        if now_utc.tzinfo is None:
            now_utc = now_utc.replace(tzinfo=dt.timezone.utc)
        d = now_utc.astimezone(NY).date()
        if not is_trading_day(d):
            return CutoffResult(False, None, None, "not a trading session")
        _, close_utc = session_bounds_utc(d)
        cutoff_utc = close_utc - dt.timedelta(minutes=minutes)
        if cutoff_utc <= now_utc < close_utc:
            return CutoffResult(True, close_utc, cutoff_utc, "inside new-position cutoff")
        return CutoffResult(False, close_utc, cutoff_utc, "outside new-position cutoff")
    except Exception:
        return CutoffResult(True, None, None, "calendar unavailable")
