import datetime as dt
from decimal import Decimal

from event_desk.backfill_rules import sell_gate, simulated_fill
from event_desk.backfill_types import Bar

UTC = dt.timezone.utc


def _session(day, o0, mon=12, first=(14, 30), last=(20, 55)):
    """5m bars from `first` to `last` (UTC), open = o0 + index."""
    out = []
    t = dt.datetime(2026, mon, day, *first, tzinfo=UTC)
    end = dt.datetime(2026, mon, day, *last, tzinfo=UTC)
    i = 0
    while t <= end:
        out.append(Bar(t, Decimal(o0) + i, Decimal(o0) + i, Decimal(o0) + i, Decimal(o0) + i + Decimal("0.5"), "5m"))
        t += dt.timedelta(minutes=5)
        i += 1
    return out


GAP_END = dt.datetime(2026, 12, 18, 12, 0, tzinfo=UTC)


def _d(*a):
    return dt.datetime(*a, tzinfo=UTC)


def _fill(decision, bars, gap_end=GAP_END):
    return simulated_fill(decision - dt.timedelta(minutes=5), decision, bars, gap_end)


def test_rth_fill_next_bar_open():
    f, why = _fill(_d(2026, 12, 15, 20, 45, 55), {"2026-12-15": _session(15, 100)})
    assert why == "" and f.basis == "next_5m_open"
    assert f.fill_utc == _d(2026, 12, 15, 20, 50)
    assert f.price == Decimal(100 + 76)


def test_decision_exactly_at_open_and_last_bar_start():
    bars = {"2026-12-15": _session(15, 100)}
    f, _ = _fill(_d(2026, 12, 15, 14, 30), bars)
    assert f.fill_utc == _d(2026, 12, 15, 14, 30) and f.price == Decimal(100) and f.basis == "next_5m_open"
    f, _ = _fill(_d(2026, 12, 15, 20, 55), bars)
    assert f.fill_utc == _d(2026, 12, 15, 20, 55) and f.price == Decimal(177) and f.basis == "next_5m_open"


def test_rth_fill_after_last_bar_start_uses_close():
    f, why = _fill(_d(2026, 12, 15, 20, 56), {"2026-12-15": _session(15, 100)})
    assert why == "" and f.basis == "last_bar_close"
    assert f.fill_utc == _d(2026, 12, 15, 21, 0)
    assert f.price == Decimal("177.5")


def test_decision_at_close_goes_to_next_session():
    bars = {"2026-12-15": _session(15, 100), "2026-12-16": _session(16, 200)}
    f, why = _fill(_d(2026, 12, 15, 21, 0), bars)
    assert why == "" and f.basis == "next_session_open" and f.fill_utc == _d(2026, 12, 16, 14, 30) and f.price == Decimal(200)


def test_truncated_rth_bars_are_no_data_not_lookback():
    bars = {"2026-12-15": _session(15, 100, last=(19, 0))}
    assert _fill(_d(2026, 12, 15, 20, 10), bars) == (None, "NOT_SIMULATED_NO_DATA")
    assert _fill(_d(2026, 12, 15, 20, 10), {}) == (None, "NOT_SIMULATED_NO_DATA")


def test_offhours_fill_next_session_open():
    bars = {"2026-12-15": _session(15, 100), "2026-12-16": _session(16, 200)}
    f, why = _fill(_d(2026, 12, 16, 5, 0, 40), bars)
    assert why == "" and f.basis == "next_session_open"
    assert f.fill_utc == _d(2026, 12, 16, 14, 30)
    assert f.price == Decimal(200)


def test_utc_midnight_ny_date_split():
    # 2026-12-16 01:00Z is 20:00 NY on 12-15 (after the close) -> next session 12-16
    bars = {"2026-12-15": _session(15, 100), "2026-12-16": _session(16, 200)}
    f, _ = _fill(_d(2026, 12, 16, 1, 0), bars)
    assert f.fill_utc == _d(2026, 12, 16, 14, 30) and f.price == Decimal(200)


def test_weekend_and_holiday_skip():
    gap = GAP_END + dt.timedelta(days=15)
    bars = {"2026-12-21": _session(21, 300), "2026-12-28": _session(28, 400)}
    f, _ = _fill(_d(2026, 12, 19, 12, 0), bars, gap)
    assert f.fill_utc == _d(2026, 12, 21, 14, 30) and f.price == Decimal(300)
    # 12-24 is an early close; after it, 12-25 is a holiday -> 12-28
    f, _ = _fill(_d(2026, 12, 24, 22, 0), bars, gap)
    assert f.fill_utc == _d(2026, 12, 28, 14, 30) and f.price == Decimal(400)


def test_early_close_ignores_bars_after_close():
    # 2026-11-27 closes 18:00Z
    bars = {"2026-11-27": _session(27, 100, mon=11, last=(18, 55))}
    f, why = _fill(_d(2026, 11, 27, 17, 57), bars)
    assert why == "" and f.basis == "last_bar_close" and f.fill_utc == _d(2026, 11, 27, 18, 0)
    assert f.price == Decimal(100 + 41) + Decimal("0.5")  # 17:55 is index 41


def test_missing_or_misaligned_next_session_is_no_data():
    only_prev = {"2026-12-15": _session(15, 1)}
    assert _fill(_d(2026, 12, 16, 5, 0), only_prev) == (None, "NOT_SIMULATED_NO_DATA")
    late_first = {"2026-12-16": _session(16, 200, first=(14, 35))}
    assert _fill(_d(2026, 12, 16, 5, 0), late_first) == (None, "NOT_SIMULATED_NO_DATA")


def test_superseded_cases():
    bars = {"2026-12-15": _session(15, 100)}
    gap_end = _d(2026, 12, 15, 15, 0)
    assert _fill(_d(2026, 12, 15, 15, 2), bars, gap_end) == (None, "SUPERSEDED_BY_LIVE")
    assert _fill(_d(2026, 12, 15, 14, 56), bars, gap_end) == (None, "SUPERSEDED_BY_LIVE")  # fill 15:00 == gap_end
    assert _fill(_d(2026, 12, 15, 14, 56), bars, _d(2026, 12, 15, 15, 1))[0] is not None
    # off-hours, live back before the next open, and no bars at all
    assert _fill(_d(2026, 12, 16, 5, 0), {}, _d(2026, 12, 16, 14, 0)) == (None, "SUPERSEDED_BY_LIVE")
    assert _fill(_d(2026, 12, 16, 5, 0), {}, _d(2026, 12, 16, 14, 30)) == (None, "SUPERSEDED_BY_LIVE")


def test_naive_datetimes_rejected():
    import pytest

    with pytest.raises(ValueError):
        simulated_fill(_d(2026, 12, 15, 20, 0), dt.datetime(2026, 12, 15, 20, 1), {}, GAP_END)
    with pytest.raises(ValueError):
        simulated_fill(_d(2026, 12, 15, 20, 0), _d(2026, 12, 15, 20, 1), {}, dt.datetime(2026, 12, 18))


def test_bar_times_normalised_to_utc_and_sorted_filtered():
    import dataclasses
    from zoneinfo import ZoneInfo

    ny = ZoneInfo("America/New_York")
    bars = _session(15, 100)
    ny_bars = [dataclasses.replace(b, start=b.start.astimezone(ny)) for b in reversed(bars)]  # unsorted, NY tz
    stray = dataclasses.replace(bars[0], start=_d(2026, 12, 14, 15, 0))  # other NY date under this key
    f, why = _fill(_d(2026, 12, 15, 20, 45, 55), {"2026-12-15": [stray, *ny_bars]})
    assert why == "" and f.fill_utc == _d(2026, 12, 15, 20, 50) and f.fill_utc.utcoffset() == dt.timedelta(0)
    assert f.fill_utc.tzinfo is dt.timezone.utc and f.price == Decimal(176)
    f, _ = _fill(_d(2026, 12, 16, 1, 0), {"2026-12-16": [dataclasses.replace(b, start=b.start.astimezone(ny)) for b in _session(16, 200)]})
    assert f.fill_utc.tzinfo is dt.timezone.utc and f.fill_utc == _d(2026, 12, 16, 14, 30)


def test_naive_bar_start_rejected():
    import dataclasses

    import pytest

    bars = _session(15, 100)
    bars[3] = dataclasses.replace(bars[3], start=bars[3].start.replace(tzinfo=None))
    with pytest.raises(ValueError):
        _fill(_d(2026, 12, 15, 20, 45), {"2026-12-15": bars})


def test_sell_gate_reasons():
    held = {"AAA": Decimal(10)}
    base = dict(symbol="AAA", held=held, already_sold=set(), tools_used=1, require_tool=True, kill_switch_on=False)
    assert sell_gate(**base) == (True, "")
    assert sell_gate(**{**base, "symbol": "BBB"}) == (False, "NOT_HELD")
    assert sell_gate(**{**base, "held": {"AAA": Decimal(0)}}) == (False, "NOT_HELD")
    assert sell_gate(**{**base, "already_sold": {"AAA"}}) == (False, "ALREADY_SIMULATED")
    assert sell_gate(**{**base, "tools_used": 0}) == (False, "NO_TOOL")
    assert sell_gate(**{**base, "tools_used": 0, "require_tool": False}) == (True, "")
    assert sell_gate(**{**base, "kill_switch_on": True}) == (False, "KILL_SWITCH")
