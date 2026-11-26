"""XNYS trading days (PATTERNS_SPEC.md v0.5 section 2: a half day still counts as a trading day).

Uses exchange_calendars offline; no network. All functions take and return ``datetime.date``.
"""

from __future__ import annotations

import datetime as dt
from functools import lru_cache
from zoneinfo import ZoneInfo

import exchange_calendars as xcals
import pandas as pd

NY = ZoneInfo("America/New_York")
_FIRST, _LAST = "2015-01-01", "2030-12-31"


@lru_cache(maxsize=1)
def _calendar():
    return xcals.get_calendar("XNYS", start=_FIRST, end=_LAST)


def latest_closed(now_utc: dt.datetime) -> dt.date:
    """New York date of the latest XNYS session that has closed at ``now_utc``."""
    return _calendar().previous_close(pd.Timestamp(now_utc)).tz_convert(NY).date()


@lru_cache(maxsize=1)
def _sessions() -> tuple[dt.date, ...]:
    return tuple(ts.date() for ts in _calendar().sessions)


@lru_cache(maxsize=1)
def _index() -> dict[dt.date, int]:
    return {d: i for i, d in enumerate(_sessions())}


def is_session(day: dt.date) -> bool:
    return day in _index()


def index(day: dt.date) -> int:
    """Position of a trading day in the calendar; raises KeyError for a non-trading day."""
    return _index()[day]


def at(i: int) -> dt.date:
    if i < 0:
        raise IndexError(i)
    return _sessions()[i]


def next_session(day: dt.date) -> dt.date:
    """First trading day strictly after ``day`` (``day`` need not be a trading day)."""
    for d in _sessions()[_bisect_right(day) :]:
        return d
    raise ValueError(f"no trading day after {day} in the calendar")


def previous_session(day: dt.date) -> dt.date:
    """Last trading day strictly before ``day``."""
    i = _bisect_left(day) - 1
    if i < 0:
        raise ValueError(f"no trading day before {day} in the calendar")
    return _sessions()[i]


def between(first: dt.date, last: dt.date) -> list[dt.date]:
    """Trading days in [first, last]."""
    return list(_sessions()[_bisect_left(first) : _bisect_right(last)])


def last_n(day: dt.date, n: int) -> list[dt.date]:
    """The n trading days ending at the trading day ``day`` (fewer at the calendar's start)."""
    i = index(day)
    return list(_sessions()[max(0, i - n + 1) : i + 1])


def is_early_close(day: dt.date) -> bool:
    close = _calendar().session_close(pd.Timestamp(day)).tz_convert(NY)
    return close.time() != dt.time(16, 0)


def _bisect_left(day: dt.date) -> int:
    s = _sessions()
    lo, hi = 0, len(s)
    while lo < hi:
        mid = (lo + hi) // 2
        if s[mid] < day:
            lo = mid + 1
        else:
            hi = mid
    return lo


def _bisect_right(day: dt.date) -> int:
    s = _sessions()
    lo, hi = 0, len(s)
    while lo < hi:
        mid = (lo + hi) // 2
        if s[mid] <= day:
            lo = mid + 1
        else:
            hi = mid
    return lo
