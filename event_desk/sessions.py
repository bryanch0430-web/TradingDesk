"""Canonical market-session and trade-date rule for 23/5 US equity trading, and an RTH-only ADV.

Pure functions: timezone-aware UTC in, `America/New_York` wall times via zoneinfo, no clock reads (a time is always an
argument), no network, no I/O. Holidays, half days and DST come from `calendar.py` (XNYS); there is no second holiday table.

Nothing on the order or exit path imports this module (a test enforces it). It is advice for display and advisory output.

Rules
-----
New York 2026-12-06 21:00 (`DEFAULT_LAUNCH_UTC`) is the first overnight session. Before it, every function here equals the
behaviour of today's code (`calendar.session_info`, `trades.fill_session`).

`session_of` (half-open intervals, New York wall time):
  trading day: [04:00, open) PRE, [open, close) RTH (close = 13:00 on a half day), [close, 20:00) POST;
  [20:00, 21:00) CLOSED (maintenance pause);
  [21:00, 04:00) OVERNIGHT iff the calendar day after the night's start date is an XNYS session. So Sunday to Thursday nights
  only; none Friday or Saturday night and none before a market holiday. A night that starts on a holiday and ends before a
  normal session (a Monday holiday night before Tuesday) is OVERNIGHT: this is an open decision, pinned to the contract default.

`trade_date_of` (instant -> XNYS trading date the instant is booked to):
  default (`roll_et=None`): exactly `trades.fill_session` - the first session whose regular close (13:00 on a half day) is at or
  after the instant. Overnight and weekend instants belong to the next trading day (Sunday 22:00 -> Monday).
  opt-in `roll_et=dt.time(20, 0)`: from `launch_utc` the date rolls at that New York time instead of at the close (the TRF /
  CAT 8 PM convention). Whether to adopt it is an OPEN USER DECISION; nothing uses it. It differs from the default only
  between the regular close and 20:00 on trading days, where the desk never fills (`outsideRth=False`; OPG fills at the open).
  `launch_utc` must not fall earlier in the day than `roll_et`, or the date could step backwards across it (ValueError).
  `data.bar_date` is a vendor-label decoder (see `BAR_LABEL_ROLL_HOUR_NY`); it is not an instant rule and stays unchanged.

WIRING HAZARD (third existing rule, not changed here): `store.py` writes `daily_pnl.trade_date` as the New York CALENDAR date
of the snapshot time, and `trades.py` matches those rows against `fill_session` dates. An overnight fill on Sunday 22:00 ET
belongs to Monday here (and in `fill_session`) but a snapshot keyed by NY calendar date would be filed under Sunday. Whoever
wires `trade_date_of` into store or trades must re-key `daily_pnl` first.
"""

from __future__ import annotations

import datetime as dt
import enum
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

from event_desk import calendar

NY = ZoneInfo("America/New_York")
UTC = dt.timezone.utc

DEFAULT_LAUNCH_UTC = dt.datetime(2026, 12, 7, 2, 0, tzinfo=UTC)  # Sunday 2026-12-06 21:00 New York (EST)
PRE_START_ET = dt.time(4, 0)
POST_END_ET = dt.time(20, 0)
OVERNIGHT_START_ET = dt.time(21, 0)
OVERNIGHT_END_ET = dt.time(4, 0)
DEFAULT_ROLL_ET = dt.time(20, 0)
BAR_LABEL_ROLL_HOUR_NY = 17  # documentation of `data.bar_date`: a vendor daily-bar label at/after 17:00 New York means the next day
ADV_DAYS = 20
RTH_BASIS = "RTH"
ALL_SESSIONS_BASIS = "ALL_SESSIONS"
MAX_CLOSE = Decimal("10000000")  # absurd-magnitude guards for one daily bar
MAX_VOLUME = Decimal("100000000000000")


class SessionScope(str, enum.Enum):
    RTH = "RTH"
    ALL_SESSIONS = "ALL_SESSIONS"


class Session(str, enum.Enum):
    OVERNIGHT = "OVERNIGHT"
    PRE = "PRE"
    RTH = "RTH"
    POST = "POST"
    CLOSED = "CLOSED"


def _aware(ts: dt.datetime, what: str = "timestamp") -> dt.datetime:
    if not isinstance(ts, dt.datetime) or ts.tzinfo is None or ts.utcoffset() is None:
        raise ValueError(f"{what} must be a timezone-aware datetime, got {ts!r}")
    return ts.astimezone(UTC)


def _wall(d: dt.date, t: dt.time) -> dt.datetime:
    return dt.datetime.combine(d, t, tzinfo=NY).astimezone(UTC)


def _night_start_date(ny_now: dt.datetime) -> dt.date | None:
    """The New York date on which the overnight window containing this instant starts, or None outside any 21:00-04:00 window."""
    t = ny_now.time()
    if t >= OVERNIGHT_START_ET:
        return ny_now.date()
    if t < OVERNIGHT_END_ET:
        return ny_now.date() - dt.timedelta(days=1)
    return None


def overnight_exists_after(d: dt.date) -> bool:
    """True iff an overnight session starts at 21:00 New York on calendar date d (the next calendar day is an XNYS session)."""
    return calendar.is_trading_day(d + dt.timedelta(days=1))


def session_of(ts_utc: dt.datetime, *, launch_utc: dt.datetime = DEFAULT_LAUNCH_UTC) -> Session:
    ts = _aware(ts_utc)
    launch = _aware(launch_utc, "launch_utc")
    ny_now = ts.astimezone(NY)
    if ts >= launch:
        start = _night_start_date(ny_now)
        if start is not None and overnight_exists_after(start):
            return Session.OVERNIGHT
    d = ny_now.date()
    if not calendar.is_trading_day(d):
        return Session.CLOSED
    open_utc, close_utc = calendar.session_bounds_utc(d)
    if open_utc <= ts < close_utc:
        return Session.RTH
    if _wall(d, PRE_START_ET) <= ts < open_utc:
        return Session.PRE
    if close_utc <= ts < _wall(d, POST_END_ET):
        return Session.POST
    return Session.CLOSED


def trade_date_of(ts_utc: dt.datetime, *, launch_utc: dt.datetime = DEFAULT_LAUNCH_UTC, roll_et: dt.time | None = None) -> dt.date:
    ts = _aware(ts_utc)
    launch = _aware(launch_utc, "launch_utc")
    ny_now = ts.astimezone(NY)
    d = ny_now.date()
    if roll_et is not None:
        if roll_et > OVERNIGHT_START_ET:
            raise ValueError("roll_et must not be later than the overnight start (21:00 ET)")
        if launch.astimezone(NY).time() < roll_et:
            raise ValueError("launch_utc must be at or after roll_et on its New York date (the trade date would step backwards)")
    if roll_et is not None and ts >= launch:
        cand = d + dt.timedelta(days=1) if ny_now.time() >= roll_et else d
        return calendar.next_trading_day(cand, inclusive=True)
    # default, and before launch: trades.fill_session: the first session whose regular close is at or after the instant
    if calendar.is_trading_day(d) and ts <= calendar.session_bounds_utc(d)[1]:
        return d
    return calendar.next_trading_day(d)


# ---------------------------------------------------------------- ADV20 over regular-trading-hours volume


class Adv20Reason(str, enum.Enum):
    # values are single lower-case words without an underscore: llm.known_ids would collect "basis_unknown" as citable evidence
    OK = "ok"
    INSUFFICIENT_SESSIONS = "insufficient"
    BASIS_UNKNOWN = "unknown"
    BASIS_NOT_RTH = "notrth"
    MIXED_BASIS = "mixed"
    INVALID_BAR = "invalid"
    DUPLICATE_DATE = "duplicate"
    MISSING_SESSION = "missing"
    STALE = "stale"


@dataclass(frozen=True)
class Adv20Result:
    available: bool
    adv20_rth_usd: Decimal | None
    sessions: int
    last_date: dt.date | None
    reason: Adv20Reason
    detail: str = ""

    def to_dict(self) -> dict:
        return {
            "available": self.available,
            "adv20_rth_usd": None if self.adv20_rth_usd is None else str(self.adv20_rth_usd),
            "sessions": self.sessions,
            "last_date": None if self.last_date is None else self.last_date.isoformat(),
            "reason": self.reason.value,
            "detail": self.detail,
        }


def _no(reason: Adv20Reason, n: int = 0, last: dt.date | None = None, detail: str = "") -> Adv20Result:
    return Adv20Result(False, None, n, last, reason, detail)


def _fields(bar) -> tuple[object, object, object]:
    if isinstance(bar, Mapping):
        return bar.get("d", bar.get("date")), bar.get("c", bar.get("close")), bar.get("v", bar.get("volume"))
    return getattr(bar, "d", None), getattr(bar, "c", None), getattr(bar, "v", None)


def _date(val) -> dt.date | None:
    if isinstance(val, dt.datetime):
        return val.date()
    if isinstance(val, dt.date):
        return val
    if isinstance(val, str):
        try:
            return dt.date.fromisoformat(val[:10])
        except ValueError:
            return None
    return None


def _dec(val) -> Decimal | None:
    """Finite Decimal or None (bool, None, NaN, Inf and garbage give None)."""
    if val is None or isinstance(val, bool):
        return None
    try:
        d = val if isinstance(val, Decimal) else Decimal(str(val).strip())
    except (InvalidOperation, ValueError, TypeError):
        return None
    return d if d.is_finite() else None


def adv20_rth_usd(
    bars: Iterable,
    *,
    volume_basis,
    days: int = ADV_DAYS,
    as_of_date: dt.date,
    stale_sessions: int = 1,
) -> Adv20Result:
    """Mean of close * volume over the last `days` (default 20) daily bars, only if every one of them has RTH-basis volume.

    `bars`: dicts (`d`/`date`, `c`/`close`, `v`/`volume`) or objects with `d`, `c`, `v` (e.g. `data.Bar`). `volume_basis` declares
    what the volume is: the string "RTH" (all bars), or a mapping date -> "RTH"/"ALL_SESSIONS" (only dates in the window are
    read). Anything else is an unknown basis. `as_of_date` (required; no clock is read) is the last session the caller treats as
    complete: later bars are ignored.

    The window must be exactly the last `days` consecutive XNYS sessions ending at the latest bar on or before `as_of_date`, and
    that bar may be at most `stale_sessions` sessions behind the latest session at `as_of_date`. Returns an unavailable result,
    never a number, with: fewer than `days` bars, a missing session in the window, a stale series, an unknown or mixed basis, a
    duplicate date, a bar dated on a non-session day, or a bar in the window with a non-positive/non-finite/absurd close or a
    negative/non-finite/absurd/missing volume. Zero volume is valid.
    """
    if isinstance(volume_basis, str):
        if volume_basis not in (RTH_BASIS, ALL_SESSIONS_BASIS):
            return _no(Adv20Reason.BASIS_UNKNOWN, detail=f"volume_basis {volume_basis!r}")
        if volume_basis != RTH_BASIS:
            return _no(Adv20Reason.BASIS_NOT_RTH, detail=volume_basis)
    elif not isinstance(volume_basis, Mapping):
        return _no(Adv20Reason.BASIS_UNKNOWN, detail="volume_basis missing")
    try:
        n_days = int(days)
    except (TypeError, ValueError):
        return _no(Adv20Reason.INVALID_BAR, detail="days")
    if n_days < 1:
        return _no(Adv20Reason.INVALID_BAR, detail="days < 1")

    by_date: dict[dt.date, tuple[object, object]] = {}
    for bar in bars or []:
        d_raw, c_raw, v_raw = _fields(bar)
        d = _date(d_raw)
        if d is None or not calendar.is_trading_day(d):
            return _no(Adv20Reason.INVALID_BAR, detail="bar date is not an XNYS session")
        if d > as_of_date:
            continue
        if d in by_date:
            return _no(Adv20Reason.DUPLICATE_DATE, detail=d.isoformat())
        by_date[d] = (c_raw, v_raw)
    if len(by_date) < n_days:
        last = max(by_date) if by_date else None
        return _no(Adv20Reason.INSUFFICIENT_SESSIONS, len(by_date), last, f"{len(by_date)}<{n_days}")
    latest = max(by_date)
    ref = calendar.prev_trading_day(as_of_date, inclusive=True)
    behind, cur = 0, ref
    while cur > latest:
        behind += 1
        cur = calendar.prev_trading_day(cur)
    if behind > stale_sessions:
        return _no(Adv20Reason.STALE, len(by_date), latest, f"{behind} sessions behind")
    dates = [latest]
    while len(dates) < n_days:
        dates.append(calendar.prev_trading_day(dates[-1]))
    dates.sort()
    if any(d not in by_date for d in dates):
        return _no(Adv20Reason.MISSING_SESSION, len(by_date), latest, "the last sessions are not all present")

    if isinstance(volume_basis, Mapping):
        seen = {volume_basis.get(d) for d in dates}
        if seen == {RTH_BASIS}:
            pass
        elif not seen <= {RTH_BASIS, ALL_SESSIONS_BASIS}:
            return _no(Adv20Reason.BASIS_UNKNOWN, n_days, dates[-1], "a session in the window has no declared basis")
        elif seen == {ALL_SESSIONS_BASIS}:
            return _no(Adv20Reason.BASIS_NOT_RTH, n_days, dates[-1])
        else:
            return _no(Adv20Reason.MIXED_BASIS, n_days, dates[-1])

    total = Decimal(0)
    for d in dates:
        c, v = _dec(by_date[d][0]), _dec(by_date[d][1])
        if c is None or v is None or c <= 0 or v < 0 or c > MAX_CLOSE or v > MAX_VOLUME:
            return _no(Adv20Reason.INVALID_BAR, n_days, dates[-1], d.isoformat())
        total += c * v
    try:
        mean = total / Decimal(n_days)
    except (InvalidOperation, ArithmeticError):
        return _no(Adv20Reason.INVALID_BAR, n_days, dates[-1], "arithmetic range")
    return Adv20Result(True, mean, n_days, dates[-1], Adv20Reason.OK)
