import datetime as dt
from decimal import Decimal

from event_desk.backfill_rules import sell_gate, simulated_fill
from event_desk.backfill_types import Bar

UTC = dt.timezone.utc


def _bar(h, m, o, day=15, mon=12):
    return Bar(dt.datetime(2026, mon, day, h, m, tzinfo=UTC), Decimal(o), Decimal(o), Decimal(o), Decimal(o) + 1, "5m")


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


def test_rth_fill_next_bar_open():
    bars = {"2026-12-15": _session(15, 100)}
    f = simulated_fill(_d(2026, 12, 15, 20, 40), _d(2026, 12, 15, 20, 45, 55), bars, GAP_END)
    assert f.basis == "next_5m_open"
    assert f.fill_utc == _d(2026, 12, 15, 20, 50)
    assert f.price == Decimal(100 + 76)  # 20:50 is index 76


def test_decision_exactly_on_bar_start_fills_that_bar():
    bars = {"2026-12-15": _session(15, 100)}
    f = simulated_fill(_d(2026, 12, 15, 20, 40), _d(2026, 12, 15, 20, 50), bars, GAP_END)
    assert f.fill_utc == _d(2026, 12, 15, 20, 50)


def test_rth_fill_after_last_bar_uses_close():
    bars = {"2026-12-15": _session(15, 100)}
    f = simulated_fill(_d(2026, 12, 15, 20, 50), _d(2026, 12, 15, 20, 56), bars, GAP_END)
    assert f.basis == "last_bar_close"
    assert f.fill_utc == _d(2026, 12, 15, 21, 0)
    assert f.price == Decimal(100 + 77) + Decimal("0.5")  # 20:55 is index 77


def test_offhours_fill_next_session_open():
    bars = {"2026-12-15": _session(15, 100), "2026-12-16": _session(16, 200)}
    f = simulated_fill(_d(2026, 12, 16, 5, 0), _d(2026, 12, 16, 5, 0, 40), bars, GAP_END)
    assert f.basis == "next_session_open"
    assert f.fill_utc == _d(2026, 12, 16, 14, 30)
    assert f.price == Decimal(200)


def test_after_close_goes_to_next_day_and_weekend_to_monday():
    bars = {"2026-12-16": _session(16, 200), "2026-12-21": _session(21, 300)}
    f = simulated_fill(_d(2026, 12, 15, 21, 5), _d(2026, 12, 15, 21, 6), bars, GAP_END + dt.timedelta(days=5))
    assert f.fill_utc == _d(2026, 12, 16, 14, 30) and f.price == Decimal(200)
    sat = simulated_fill(_d(2026, 12, 19, 12, 0), _d(2026, 12, 19, 12, 1), bars, GAP_END + dt.timedelta(days=5))
    assert sat.fill_utc == _d(2026, 12, 21, 14, 30) and sat.price == Decimal(300)


def test_early_close_session_last_bar_close():
    # 2026-11-27 closes 18:00Z (13:00 NY)
    bars = {"2026-11-27": _session(27, 100, mon=11, last=(17, 55))}
    f = simulated_fill(_d(2026, 11, 27, 17, 40), _d(2026, 11, 27, 17, 57), bars, GAP_END)
    assert f.basis == "last_bar_close"
    assert f.fill_utc == _d(2026, 11, 27, 18, 0)


def test_missing_session_returns_none():
    assert simulated_fill(_d(2026, 12, 15, 20, 40), _d(2026, 12, 15, 20, 45), {}, GAP_END) is None
    assert simulated_fill(_d(2026, 12, 16, 5, 0), _d(2026, 12, 16, 5, 1), {"2026-12-15": _session(15, 1)}, GAP_END) is None


def test_fill_after_gap_end_is_superseded():
    bars = {"2026-12-15": _session(15, 100)}
    gap_end = _d(2026, 12, 15, 15, 0)
    assert simulated_fill(_d(2026, 12, 15, 14, 50), _d(2026, 12, 15, 15, 2), bars, gap_end) is None
    # fill exactly at gap_end is also superseded
    assert simulated_fill(_d(2026, 12, 15, 14, 50), _d(2026, 12, 15, 14, 56), bars, _d(2026, 12, 15, 15, 0)) is None
    assert simulated_fill(_d(2026, 12, 15, 14, 50), _d(2026, 12, 15, 14, 56), bars, _d(2026, 12, 15, 15, 1)) is not None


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
