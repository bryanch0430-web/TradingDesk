"""Phase 4 item 6: canonical session / trade-date rule (23/5 trading) and RTH-only ADV. Offline, pure, no orders."""

from __future__ import annotations

import ast
import datetime as dt
import importlib.util
import subprocess
from decimal import Decimal as D
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from event_desk import calendar, liquidity, sessions, trades
from event_desk.data import Bar
from event_desk.sessions import Adv20Reason, Session, SessionScope

NY = ZoneInfo("America/New_York")
UTC = dt.timezone.utc
PKG = Path(__file__).resolve().parents[1]


def ny(y, m, d, hh=0, mm=0, ss=0, us=0, fold=0) -> dt.datetime:
    """A New York wall time as an aware UTC instant."""
    return dt.datetime(y, m, d, hh, mm, ss, us, tzinfo=NY, fold=fold).astimezone(UTC)


def sess(*a, **k) -> Session:
    return sessions.session_of(ny(*a, **k))


def tdate(*a, **k) -> dt.date:
    return sessions.trade_date_of(ny(*a, **k))


# ---------------------------------------------------------------- enums / inputs


def test_enums_and_launch_default():
    assert {s.value for s in SessionScope} == {"RTH", "ALL_SESSIONS"}
    assert {s.value for s in Session} == {"OVERNIGHT", "PRE", "RTH", "POST", "CLOSED"}
    assert sessions.DEFAULT_LAUNCH_UTC == dt.datetime(2026, 12, 7, 2, 0, tzinfo=UTC)
    assert sessions.DEFAULT_LAUNCH_UTC == ny(2026, 12, 6, 21, 0)


def test_naive_datetimes_raise():
    naive = dt.datetime(2026, 12, 8, 15, 0)
    with pytest.raises(ValueError):
        sessions.session_of(naive)
    with pytest.raises(ValueError):
        sessions.trade_date_of(naive)
    with pytest.raises(ValueError):
        sessions.session_of(ny(2026, 12, 8, 15), launch_utc=dt.datetime(2026, 12, 7, 2))


def test_non_utc_aware_input_equals_utc_equivalent():
    t = ny(2026, 12, 8, 21, 30)
    other = t.astimezone(dt.timezone(dt.timedelta(hours=8)))
    assert sessions.session_of(other) == sessions.session_of(t) == Session.OVERNIGHT
    assert sessions.trade_date_of(other) == sessions.trade_date_of(t)


ROLL = dt.time(20, 0)


def test_roll_must_not_be_after_overnight_start():
    with pytest.raises(ValueError):
        sessions.trade_date_of(ny(2026, 12, 8, 12), roll_et=dt.time(21, 30))


def test_launch_earlier_in_the_day_than_roll_is_refused():
    late_tue = ny(2026, 12, 8, 16, 30)  # Tuesday 16:30 ET: before the 20:00 roll
    with pytest.raises(ValueError):
        sessions.trade_date_of(ny(2026, 12, 8, 12), launch_utc=late_tue, roll_et=ROLL)
    assert sessions.trade_date_of(ny(2026, 12, 8, 12), launch_utc=late_tue) == dt.date(2026, 12, 8)  # default rule: no such limit


@pytest.mark.parametrize("roll", [None, ROLL])
@pytest.mark.parametrize("launch", [ny(2026, 12, 8, 20, 30), ny(2026, 12, 8, 16, 30), ny(2026, 12, 6, 21, 0)])
def test_trade_date_monotonic_across_a_midweek_launch(roll, launch):
    if roll is not None and launch.astimezone(NY).time() < roll:
        pytest.skip("refused by design (see test above)")
    start, prev = ny(2026, 12, 6, 12, 0), None
    for i in range(0, 6 * 24 * 60, 5):
        t = start + dt.timedelta(minutes=i)
        td = sessions.trade_date_of(t, launch_utc=launch, roll_et=roll)
        assert prev is None or td >= prev, (t.astimezone(NY), prev, td)
        prev = td


# ---------------------------------------------------------------- boundaries after launch


def test_launch_sunday_boundary():
    assert sess(2026, 12, 6, 20, 59, 59) == Session.CLOSED
    assert sess(2026, 12, 6, 21, 0) == Session.OVERNIGHT
    assert tdate(2026, 12, 6, 21, 0) == dt.date(2026, 12, 7)
    assert tdate(2026, 12, 6, 20, 59, 59) == dt.date(2026, 12, 7)  # pre-launch: still Monday (old rule)
    assert sess(2026, 12, 7, 3, 59, 59, 999999) == Session.OVERNIGHT
    assert tdate(2026, 12, 7, 3, 0) == dt.date(2026, 12, 7)
    assert sess(2026, 12, 7, 4, 0) == Session.PRE  # 04:00 exactly: overnight ends, PRE begins
    assert sess(2026, 12, 7, 9, 29, 59) == Session.PRE
    assert sess(2026, 12, 7, 9, 30) == Session.RTH
    assert sess(2026, 12, 7, 15, 59, 59) == Session.RTH
    assert sess(2026, 12, 7, 16, 0) == Session.POST
    assert sess(2026, 12, 7, 19, 59, 59) == Session.POST
    assert sess(2026, 12, 7, 20, 0) == Session.CLOSED  # 20:00 exactly: POST ends, pause
    assert sess(2026, 12, 7, 20, 59, 59) == Session.CLOSED
    assert sess(2026, 12, 7, 21, 0) == Session.OVERNIGHT  # Monday night -> Tuesday
    assert tdate(2026, 12, 7, 21, 0) == dt.date(2026, 12, 8)


def test_no_session_before_launch_for_the_same_clock_times():
    # Sunday 2026-11-29 21:00 ET and Thursday 2026-12-03 21:00 ET: today's behaviour (CLOSED), trade date rolls at the close
    assert sess(2026, 11, 29, 21, 0) == Session.CLOSED
    assert sess(2026, 12, 3, 21, 0) == Session.CLOSED
    assert sess(2026, 12, 4, 3, 0) == Session.CLOSED
    assert tdate(2026, 12, 3, 21, 0) == dt.date(2026, 12, 4)
    assert tdate(2026, 12, 3, 16, 0, 1) == dt.date(2026, 12, 4)  # old rule: after the close -> next session
    assert tdate(2026, 12, 3, 16, 0) == dt.date(2026, 12, 3)
    # a custom launch moves the switch
    late = dt.datetime(2027, 1, 1, tzinfo=UTC)
    assert sessions.session_of(ny(2026, 12, 8, 21, 30), launch_utc=late) == Session.CLOSED
    assert sessions.session_of(ny(2027, 1, 12, 21, 30), launch_utc=late) == Session.OVERNIGHT


def test_friday_has_no_overnight_into_saturday():
    assert sess(2026, 12, 11, 19, 59) == Session.POST
    assert sess(2026, 12, 11, 20, 0) == Session.CLOSED
    assert sess(2026, 12, 11, 21, 0) == Session.CLOSED
    assert sess(2026, 12, 11, 23, 59) == Session.CLOSED
    assert sess(2026, 12, 12, 2, 0) == Session.CLOSED
    assert sess(2026, 12, 12, 21, 0) == Session.CLOSED  # Saturday night
    assert tdate(2026, 12, 11, 20, 0) == dt.date(2026, 12, 14)
    assert tdate(2026, 12, 11, 21, 0) == dt.date(2026, 12, 14)
    assert tdate(2026, 12, 12, 2, 0) == dt.date(2026, 12, 14)
    assert tdate(2026, 12, 12, 12, 0) == dt.date(2026, 12, 14)
    assert sess(2026, 12, 13, 20, 59) == Session.CLOSED  # Sunday daytime
    assert sess(2026, 12, 13, 21, 0) == Session.OVERNIGHT
    assert tdate(2026, 12, 13, 21, 0) == dt.date(2026, 12, 14)


def test_thursday_night_belongs_to_friday():
    assert sess(2026, 12, 10, 21, 0) == Session.OVERNIGHT
    assert tdate(2026, 12, 10, 21, 0) == dt.date(2026, 12, 11)
    assert sess(2026, 12, 11, 3, 0) == Session.OVERNIGHT
    assert tdate(2026, 12, 11, 3, 0) == dt.date(2026, 12, 11)


def test_night_before_market_holiday():
    # 2026-12-25 (Fri) is a holiday: Thursday 12-24 night has no session; 12-24 closes at 13:00
    assert calendar.is_early_close(dt.date(2026, 12, 24))
    assert sess(2026, 12, 24, 21, 0) == Session.CLOSED
    assert sess(2026, 12, 25, 3, 0) == Session.CLOSED
    assert tdate(2026, 12, 24, 21, 0) == dt.date(2026, 12, 28)
    assert tdate(2026, 12, 25, 10, 0) == dt.date(2026, 12, 28)
    # Sunday night before Monday 2027-01-18 (MLK) has no session
    assert sess(2027, 1, 17, 21, 0) == Session.CLOSED
    assert tdate(2027, 1, 17, 21, 0) == dt.date(2027, 1, 19)
    # Thursday 2026-12-31 night -> Fri 2027-01-01 is a holiday: none
    assert sess(2026, 12, 31, 21, 0) == Session.CLOSED
    assert sess(2027, 1, 1, 2, 0) == Session.CLOSED
    # the night after a holiday day, before a normal session (open decision; pinned to the contract default): Mon holiday night -> Tue
    assert sess(2027, 1, 18, 21, 0) == Session.OVERNIGHT
    assert tdate(2027, 1, 18, 21, 0) == dt.date(2027, 1, 19)
    assert tdate(2027, 1, 18, 12, 0) == dt.date(2027, 1, 19)


def test_half_day_2026_12_24():
    assert sess(2026, 12, 24, 9, 30) == Session.RTH
    assert sess(2026, 12, 24, 12, 59, 59) == Session.RTH
    assert sess(2026, 12, 24, 13, 0) == Session.POST  # early close at 13:00 ET; POST keeps the 20:00 end
    assert sess(2026, 12, 24, 19, 59) == Session.POST
    assert sess(2026, 12, 24, 20, 0) == Session.CLOSED
    assert tdate(2026, 12, 24, 12, 59) == dt.date(2026, 12, 24)
    assert tdate(2026, 12, 24, 13, 30) == dt.date(2026, 12, 28)  # default rule rolls at the regular close (13:00 on a half day)
    assert tdate(2026, 12, 24, 20, 0) == dt.date(2026, 12, 28)
    roll = lambda *a: sessions.trade_date_of(ny(*a), roll_et=ROLL)  # noqa: E731 - opt-in 20:00 rule
    assert roll(2026, 12, 24, 13, 30) == roll(2026, 12, 24, 19, 59) == dt.date(2026, 12, 24)
    assert roll(2026, 12, 24, 20, 0) == dt.date(2026, 12, 28)


def test_half_day_before_launch_rolls_at_early_close():
    assert tdate(2026, 11, 27, 13, 0) == dt.date(2026, 11, 27)
    assert tdate(2026, 11, 27, 13, 0, 1) == dt.date(2026, 11, 30)


def test_dst_spring_forward_2027_03_14():
    # Sunday 2027-03-14 21:00 EDT = 01:00Z (Mon); Sunday 2026-12-06 21:00 EST = 02:00Z
    t = ny(2027, 3, 14, 21, 0)
    assert t == dt.datetime(2027, 3, 15, 1, 0, tzinfo=UTC)
    assert sessions.session_of(t) == Session.OVERNIGHT
    assert sessions.session_of(t - dt.timedelta(seconds=1)) == Session.CLOSED
    assert sessions.trade_date_of(t) == dt.date(2027, 3, 15)
    # the change day itself: Saturday night has no session, the clock jump 02:00 -> 03:00 changes nothing
    assert sess(2027, 3, 13, 21, 0) == Session.CLOSED
    assert sess(2027, 3, 14, 3, 0) == Session.CLOSED
    assert sess(2027, 3, 14, 20, 59) == Session.CLOSED


def test_dst_spring_forward_boundaries_in_utc():
    assert sessions.session_of(dt.datetime(2027, 3, 15, 7, 59, 59, tzinfo=UTC)) == Session.OVERNIGHT
    assert sessions.session_of(dt.datetime(2027, 3, 15, 8, 0, tzinfo=UTC)) == Session.PRE
    assert sessions.session_of(dt.datetime(2027, 3, 15, 13, 30, tzinfo=UTC)) == Session.RTH


def test_dst_fall_back_2027_11_07():
    # Sunday 2027-11-07: clocks go back at 02:00 EDT. Sunday 21:00 is EST = 02:00Z Monday.
    t = ny(2027, 11, 7, 21, 0)
    assert t == dt.datetime(2027, 11, 8, 2, 0, tzinfo=UTC)
    assert sessions.session_of(t) == Session.OVERNIGHT
    assert sessions.session_of(t - dt.timedelta(seconds=1)) == Session.CLOSED
    assert sessions.trade_date_of(t) == dt.date(2027, 11, 8)
    # the repeated hour on Sunday 01:30 (both folds): Saturday night had no session
    assert sessions.session_of(ny(2027, 11, 7, 1, 30, fold=0)) == Session.CLOSED
    assert sessions.session_of(ny(2027, 11, 7, 1, 30, fold=1)) == Session.CLOSED
    assert sessions.trade_date_of(ny(2027, 11, 7, 1, 30, fold=1)) == dt.date(2027, 11, 8)
    # Monday after the change: 04:00 EST = 09:00Z is PRE
    assert sessions.session_of(dt.datetime(2027, 11, 8, 8, 59, 59, tzinfo=UTC)) == Session.OVERNIGHT
    assert sessions.session_of(dt.datetime(2027, 11, 8, 9, 0, tzinfo=UTC)) == Session.PRE
    # Saturday -> Sunday 2027-11-06 21:00 EDT: no session
    assert sess(2027, 11, 6, 21, 0) == Session.CLOSED


def test_trade_date_is_monotonic_and_always_a_trading_day():
    start = ny(2026, 12, 5, 0, 0)
    prev = None
    for i in range(0, 9 * 24 * 60, 7):
        t = start + dt.timedelta(minutes=i)
        td = sessions.trade_date_of(t)
        assert calendar.is_trading_day(td)
        assert prev is None or td >= prev
        prev = td


# ---------------------------------------------------------------- parity with the existing rules


def _hours(start_utc: dt.datetime, days: int, step_min: int = 30):
    t = start_utc
    end = start_utc + dt.timedelta(days=days)
    while t < end:
        yield t
        t += dt.timedelta(minutes=step_min)


FORTNIGHT_START = ny(2026, 12, 7, 0, 0)  # Monday 00:00 ET, after launch


def test_trade_date_default_has_zero_differences_with_fill_session_at_5_minutes():
    n = 0
    for t in _hours(FORTNIGHT_START - dt.timedelta(hours=3), 15, step_min=5):
        assert sessions.trade_date_of(t) == dt.date.fromisoformat(trades.fill_session(t.isoformat())), t.astimezone(NY)
        n += 1
    assert n == 15 * 24 * 12


def test_opt_in_20_00_roll_differs_from_fill_session_only_in_the_post_window():
    differing = []
    for t in _hours(FORTNIGHT_START, 14, step_min=60):
        old = dt.date.fromisoformat(trades.fill_session(t.isoformat()))
        if old != sessions.trade_date_of(t, roll_et=ROLL):
            differing.append(t.astimezone(NY).strftime("%Y-%m-%d %H:%M"))
    expected = [f"{d} {h:02d}:00" for d in _trading_days(dt.date(2026, 12, 7), dt.date(2026, 12, 20)) for h in (17, 18, 19)]
    assert differing == expected
    assert len(expected) == 30


def _trading_days(a: dt.date, b: dt.date):
    out = []
    d = a
    while d <= b:
        if calendar.is_trading_day(d):
            out.append(d.isoformat())
        d += dt.timedelta(days=1)
    return out


def test_half_day_roll_variants_against_fill_session():
    for hh, mm in [(12, 59), (13, 0), (13, 1), (15, 0), (19, 0), (19, 59), (20, 0), (21, 0), (23, 0)]:
        t = ny(2026, 12, 24, hh, mm)
        old = dt.date.fromisoformat(trades.fill_session(t.isoformat()))
        assert sessions.trade_date_of(t) == old
        new = sessions.trade_date_of(t, roll_et=ROLL)
        assert (old != new) == (dt.time(13, 0) < dt.time(hh, mm) < dt.time(20, 0))


def test_session_of_parity_with_calendar_session_info():
    names = {"RTH": Session.RTH, "PRE_MARKET": Session.PRE, "AFTER_HOURS": Session.POST, "CLOSED": Session.CLOSED}
    overnight_hours = []
    for t in _hours(FORTNIGHT_START - dt.timedelta(hours=3), 15, step_min=30):
        mine = sessions.session_of(t)
        theirs = names[calendar.session_info(t)["session"]]
        if mine == Session.OVERNIGHT:
            assert theirs == Session.CLOSED
            overnight_hours.append(t.astimezone(NY).strftime("%a %H:%M"))
        else:
            assert mine == theirs, t.astimezone(NY)
    # only overnight differs; its set is fixed: Sun 21:00-24:00 and Mon-Thu 21:00-04:00 (30-minute grid), 2 weeks
    per_night = [f"{h:02d}:{m:02d}" for h in (21, 22, 23) for m in (0, 30)]
    per_morning = [f"{h:02d}:{m:02d}" for h in (0, 1, 2, 3) for m in (0, 30)]
    expected = []
    for day in ("Sun", "Mon", "Tue", "Wed", "Thu"):
        expected += [f"{day} {x}" for x in per_night]
    for day in ("Mon", "Tue", "Wed", "Thu", "Fri"):
        expected += [f"{day} {x}" for x in per_morning]
    assert sorted(set(overnight_hours)) == sorted(set(expected))


def test_pre_launch_equals_session_info_everywhere():
    names = {"RTH": Session.RTH, "PRE_MARKET": Session.PRE, "AFTER_HOURS": Session.POST, "CLOSED": Session.CLOSED}
    for t in _hours(ny(2026, 11, 22, 0, 0), 14, step_min=30):
        assert sessions.session_of(t) == names[calendar.session_info(t)["session"]]
        assert sessions.trade_date_of(t) == dt.date.fromisoformat(trades.fill_session(t.isoformat()))


# ---------------------------------------------------------------- ADV20 RTH

END = dt.date(2026, 12, 4)


def _bars(n, end=END, close="10", vol="1000"):
    days, d = [], end
    while len(days) < n:
        d = calendar.prev_trading_day(d, inclusive=True)
        days.append(d)
        d -= dt.timedelta(days=1)
    return [{"d": x, "c": D(close), "v": D(vol)} for x in sorted(days)]


def adv(bars, **kw):
    kw.setdefault("volume_basis", "RTH")
    kw.setdefault("as_of_date", END)
    return sessions.adv20_rth_usd(bars, **kw)


def test_adv_as_of_date_is_required_keyword():
    with pytest.raises(TypeError):
        sessions.adv20_rth_usd(_bars(20), volume_basis="RTH")


def test_adv_exact_decimal_mean_of_last_20():
    bars = _bars(25)
    for i, b in enumerate(bars):
        b["c"], b["v"] = D("10") + D(i) / D(4), D("1000") + D(i)
    r = adv(bars)
    assert r.available is True and r.reason == Adv20Reason.OK and r.sessions == 20
    last20 = bars[-20:]
    assert r.adv20_rth_usd == sum(b["c"] * b["v"] for b in last20) / D(20)
    assert isinstance(r.adv20_rth_usd, D) and r.last_date == last20[-1]["d"]


def test_adv_accepts_bar_objects_and_unsorted_input():
    bars = [Bar(b["d"], b["c"], b["c"], b["c"], b["c"], b["v"]) for b in _bars(20)]
    r = adv(list(reversed(bars)))
    assert r.available and r.adv20_rth_usd == D("10000")


@pytest.mark.parametrize("n", [0, 1, 19])
def test_adv_fewer_than_20_is_unavailable(n):
    r = adv(_bars(n))
    assert r.available is False and r.adv20_rth_usd is None
    assert r.reason == Adv20Reason.INSUFFICIENT_SESSIONS and r.sessions == n


def test_adv_as_of_date_excludes_later_bars():
    bars = _bars(21)
    r = adv(bars, as_of_date=bars[-2]["d"])
    assert r.available and r.last_date == bars[-2]["d"]
    r2 = adv(bars, as_of_date=bars[-3]["d"])
    assert r2.reason == Adv20Reason.INSUFFICIENT_SESSIONS and r2.sessions == 19


def test_adv_weekend_bar_is_invalid_and_cannot_displace_a_session():
    bars = _bars(25) + [{"d": dt.date(2026, 12, 5), "c": D("10"), "v": D("1000")}]  # Saturday
    r = adv(bars, as_of_date=dt.date(2026, 12, 7))
    assert r.available is False and r.reason == Adv20Reason.INVALID_BAR
    assert adv([{"d": dt.date(2026, 11, 26), "c": D("10"), "v": D("1")}] + _bars(20)).reason == Adv20Reason.INVALID_BAR


def test_adv_twenty_rows_spread_over_100_days_is_unavailable():
    days, d = [], END
    while len(days) < 20:
        d = calendar.prev_trading_day(d, inclusive=True)
        days.append(d)
        d -= dt.timedelta(days=5)
    bars = [{"d": x, "c": D("10"), "v": D("1000")} for x in days]
    r = adv(bars)
    assert r.available is False and r.adv20_rth_usd is None and r.reason == Adv20Reason.MISSING_SESSION


def test_adv_gap_inside_window_is_missing_session():
    bars = _bars(25)
    del bars[-5]
    r = adv(bars)
    assert r.reason == Adv20Reason.MISSING_SESSION and r.adv20_rth_usd is None


def test_adv_stale_series_is_unavailable_and_staleness_is_parameterised():
    bars = _bars(20, end=dt.date(2026, 12, 2))
    r = adv(bars, as_of_date=dt.date(2026, 12, 4))  # 2 sessions behind
    assert r.available is False and r.reason == Adv20Reason.STALE
    assert adv(bars, as_of_date=dt.date(2026, 12, 3)).available is True  # 1 behind: allowed by default
    assert adv(bars, as_of_date=dt.date(2026, 12, 4), stale_sessions=2).available is True
    assert adv(bars, as_of_date=dt.date(2026, 12, 3), stale_sessions=0).reason == Adv20Reason.STALE
    # a Sunday as_of counts from Friday
    assert adv(_bars(20, end=dt.date(2026, 12, 4)), as_of_date=dt.date(2026, 12, 6)).available is True


@pytest.mark.parametrize("basis", [None, "", "rth ", "UNKNOWN", 7])
def test_adv_unknown_basis_is_unavailable(basis):
    r = adv(_bars(20), volume_basis=basis)
    assert r.available is False and r.adv20_rth_usd is None and r.reason == Adv20Reason.BASIS_UNKNOWN


def test_adv_all_sessions_basis_is_unavailable():
    r = adv(_bars(20), volume_basis="ALL_SESSIONS")
    assert r.available is False and r.reason == Adv20Reason.BASIS_NOT_RTH


def test_adv_mixed_basis_is_unavailable():
    bars = _bars(22)
    mapping = {b["d"]: "RTH" for b in bars}
    mapping[bars[-1]["d"]] = "ALL_SESSIONS"
    r = adv(bars, volume_basis=mapping)
    assert r.available is False and r.adv20_rth_usd is None and r.reason == Adv20Reason.MIXED_BASIS
    mapping2 = {b["d"]: "RTH" for b in bars}
    mapping2[bars[0]["d"]] = "ALL_SESSIONS"  # outside the 20-session window
    assert adv(bars, volume_basis=mapping2).available is True
    mapping3 = {b["d"]: "RTH" for b in bars}
    del mapping3[bars[-1]["d"]]
    assert adv(bars, volume_basis=mapping3).reason == Adv20Reason.BASIS_UNKNOWN


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("c", D("0")), ("c", D("-1")), ("v", D("-1")), ("v", D("NaN")), ("c", D("Infinity")), ("v", None), ("c", "abc"), ("c", True),
        ("c", D("1E+12")), ("v", D("1E+20")),
    ],
)  # fmt: skip
def test_adv_invalid_bar_is_unavailable(field, value):
    bars = _bars(20)
    bars[7][field] = value
    r = adv(bars)
    assert r.available is False and r.adv20_rth_usd is None and r.reason == Adv20Reason.INVALID_BAR


def test_adv_zero_volume_is_valid_and_duplicate_dates_fail_closed():
    bars = _bars(20)
    bars[3]["v"] = D("0")
    r = adv(bars)
    assert r.available and r.adv20_rth_usd == (D("10") * D("1000") * 19) / D(20)
    dup = _bars(20) + [{"d": bars[5]["d"], "c": D("11"), "v": D("1")}]
    assert adv(dup).reason == Adv20Reason.DUPLICATE_DATE


def test_adv_result_is_decimal_only_and_serializable():
    r = adv(_bars(20))
    d = r.to_dict()
    assert d["adv20_rth_usd"] == "10000" and d["available"] is True and d["reason"] == "ok"
    bad = adv(_bars(3)).to_dict()
    assert bad["adv20_rth_usd"] is None and bad["reason"] == "insufficient"
    assert not any(isinstance(v, float) for v in d.values())


# ---------------------------------------------------------------- liquidity.py is additive only


def _load_head_liquidity():
    try:
        src = subprocess.run(
            ["git", "show", "HEAD:event_desk/liquidity.py"], cwd=PKG.parent, capture_output=True, check=True, timeout=30
        ).stdout.decode("utf-8")
    except (OSError, subprocess.SubprocessError):
        pytest.skip("git not available")
    spec = importlib.util.spec_from_loader("liquidity_head_copy", loader=None)
    mod = importlib.util.module_from_spec(spec)
    exec(compile(src, "liquidity_head_copy.py", "exec"), mod.__dict__)  # noqa: S102 - our own committed source
    return mod


RTH_NOW = dt.datetime(2026, 12, 9, 18, 0, tzinfo=UTC)
NEW_KEYS = {"adv_basis", "adv20_rth_usd", "adv20_rth_status"}



def _liq_bars(n=25, end=dt.date(2026, 12, 8)):
    return [Bar(x["d"], x["c"], x["c"], x["c"], x["c"], x["v"]) for x in _bars(n, end=end, close="25", vol="1000000")]


def _quote():
    return {
        "symbol": "SOXL", "bid": "25.10", "ask": "25.12", "bid_size": "2000", "ask_size": "1000",
        "quote_utc": "2026-12-09T17:59:58+00:00", "is_delayed": False, "available": True, "unavailable_reason": "",
    }  # fmt: skip


def _assert_identical(old, new):
    assert set(old) == set(new)
    for k in old:
        assert new[k] == old[k], k
        assert type(new[k]) is type(old[k]), k


def test_liquidity_without_volume_basis_is_identical_to_head():
    head = _load_head_liquidity()
    bars = _liq_bars()
    for now in (RTH_NOW, dt.datetime(2026, 12, 9, 22, 30, tzinfo=UTC), dt.datetime(2026, 12, 10, 4, 0, tzinfo=UTC)):
        _assert_identical(head.adv_view(bars, now), liquidity.adv_view(bars, now))
        _assert_identical(head.adv_view([], now), liquidity.adv_view([], now))
        _assert_identical(head.session_view(now), liquidity.session_view(now))
        for kw in ({}, {"proposed_notional": 300000}, {"proposed_notional": 5_000_000, "max_spread_bps": 5}):
            old = head.liquidity_profile(_quote(), bars, now, **kw)
            new = liquidity.liquidity_profile(_quote(), bars, now, **kw)
            _assert_identical(old, new)
            assert head.summarize(old) == liquidity.summarize(new)
    old = head.liquidity_profile({"symbol": "SOXL", "available": False}, [], RTH_NOW)
    _assert_identical(old, liquidity.liquidity_profile({"symbol": "SOXL", "available": False}, [], RTH_NOW))
    assert head.nav_premium("25.10", "25.00") == liquidity.nav_premium("25.10", "25.00")
    nav = {"symbol": "SOXL", "available": True, "nav_last": "25.00", "bid": "25.10", "ask": "25.12"}
    assert head.etf_nav_report(nav, None, RTH_NOW) == liquidity.etf_nav_report(nav, None, RTH_NOW)
    assert head.ADV_DAYS == liquidity.ADV_DAYS and head.LARGE_VS_ADV_PCT == liquidity.LARGE_VS_ADV_PCT


def test_liquidity_with_volume_basis_adds_only_the_three_keys_and_keeps_old_values():
    head = _load_head_liquidity()
    bars = _liq_bars()
    old = head.liquidity_profile(_quote(), bars, RTH_NOW, proposed_notional=300000)
    new = liquidity.liquidity_profile(_quote(), bars, RTH_NOW, proposed_notional=300000, volume_basis="RTH")
    assert set(new) - set(old) == NEW_KEYS and all(new[k] == old[k] for k in old)
    assert new["adv_basis"] == "rth" and new["adv20_rth_status"] == "ok" and new["adv20_rth_usd"] == "25000000"
    v = liquidity.adv_view(bars, RTH_NOW, volume_basis="RTH")
    assert v["adv20_usd"] == 25_000_000 and v["adv20_rth_usd"] == "25000000"
    assert "LARGE_VS_ADV" in new["flags"]  # legacy flag keeps firing on the legacy ADV


def _reason_cases():
    bars = _liq_bars()
    mixed = {b.d: "RTH" for b in bars}
    mixed[bars[-1].d] = "ALL_SESSIONS"
    dup = bars + [bars[3]]
    gap = bars[:-5] + bars[-4:]
    bad = list(bars)
    bad[-3] = Bar(bars[-3].d, D("0"), D("0"), D("0"), D("0"), D("5"))
    return {
        "ok": (bars, "RTH"),
        "insufficient": (bars[:5], "RTH"),
        "unknown": (bars, "bogus"),
        "notrth": (bars, "ALL_SESSIONS"),
        "mixed": (bars, mixed),
        "invalid": (bad, "RTH"),
        "duplicate": (dup, "RTH"),
        "missing": (gap, "RTH"),
        "stale": (_liq_bars(25, end=dt.date(2026, 12, 2)), "RTH"),
    }


@pytest.mark.parametrize("code", ["ok", "insufficient", "unknown", "notrth", "mixed", "invalid", "duplicate", "missing", "stale"])
def test_liquidity_new_strings_are_not_collected_by_llm_known_ids(code):
    import json

    from event_desk import llm

    head = _load_head_liquidity()
    bars, basis = _reason_cases()[code]
    out = liquidity.liquidity_profile(_quote(), bars, RTH_NOW, volume_basis=basis)
    assert out["adv20_rth_status"] == code
    base = json.dumps(head.liquidity_profile(_quote(), bars, RTH_NOW), default=str)
    assert llm.known_ids([json.dumps(out, default=str)], set()) == llm.known_ids([base], set())
    assert llm.known_ids([json.dumps(liquidity.liquidity_profile(_quote(), bars, RTH_NOW), default=str)], set()) == llm.known_ids([base], set())
    assert llm.known_ids([json.dumps(liquidity.adv_view(bars, RTH_NOW, volume_basis=basis), default=str)], set()) == set()


def test_adv_reason_codes_are_all_known_ids_safe():
    from event_desk import llm

    for r in Adv20Reason:
        assert llm.known_ids([f'{{"status": "{r.value}"}}'], set()) == set(), r


# ---------------------------------------------------------------- nothing on the order / exit path imports these modules


@pytest.mark.parametrize("name", ["risk", "authz", "ibkr", "exits", "exit_incident", "positions", "store", "worker"])
def test_order_and_exit_path_do_not_import_sessions_or_liquidity(name):
    tree = ast.parse((PKG / f"{name}.py").read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {a.name.split(".")[-1] for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            imported |= {a.name for a in node.names}
            if node.module:
                imported.add(node.module.split(".")[-1])
    assert not imported & {"sessions", "liquidity"}, name


def test_sessions_module_is_pure():
    src = (PKG / "sessions.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    mods = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            mods |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            mods.add(node.module or "")
    assert not mods & {"requests", "urllib", "socket", "sqlite3", "ib_async", "time", "event_desk.settings", "event_desk.store"}
    assert "utcnow" not in src and "datetime.now" not in src and ".now(" not in src and "float(" not in src
