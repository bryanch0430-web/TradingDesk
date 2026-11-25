"""PATTERNS_SPEC.md v0.5 section 6.2: Pocket Pivot single-step signal (hand-made bars)."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal as D

from patterns_core import pocket_pivot, sessions
from patterns_core.events import EventType, Pattern
from step4_helpers import base_tape, day_after, of_type, run_tape
from synthetic import Tape


def _closes(closes, volumes):
    t = Tape()
    for c, v in zip(closes, volumes, strict=True):
        t.add(c, D(str(c)) + 1, D(str(c)) - 1, c, v)
    return t.bars


def test_needs_twelve_bars():
    assert pocket_pivot.is_signal(_closes([10] * 11, [100] * 11)) is None


def test_no_down_day_in_lookback_counts_as_satisfied():
    closes = list(range(10, 22))  # 12 rising closes
    assert pocket_pivot.is_signal(_closes(closes, [100] * 12)) is True


def test_volume_must_beat_every_down_day_in_previous_ten():
    closes = [10, 11, 10, 11, 12, 13, 12, 13, 14, 15, 16, 17]  # down days at index 2 and 6
    vols = [100, 100, 500, 100, 100, 100, 300, 100, 100, 100, 100, 400]
    assert pocket_pivot.is_signal(_closes(closes, vols)) is False  # 400 is not > 500
    vols[-1] = 501
    assert pocket_pivot.is_signal(_closes(closes, vols)) is True


def test_close_must_rise():
    closes = list(range(10, 21)) + [20]
    assert pocket_pivot.is_signal(_closes(closes, [100] * 12)) is False


def test_recent_signal_is_null_during_first_horizon_days_after_start():
    start = dt.date(2025, 3, 3)  # a trading day
    t = sessions.at(sessions.index(start) + 39)
    assert pocket_pivot.recent_signal([start], t, start, 40) is None
    t = sessions.at(sessions.index(start) + 40)
    assert pocket_pivot.recent_signal([start], t, start, 40) is True  # start is exactly 40 days back
    t = sessions.at(sessions.index(start) + 41)
    assert pocket_pivot.recent_signal([start], t, start, 40) is False


def test_engine_signal_inside_flat_base_and_flags():
    t, first = base_tape()
    t.flat(3)
    t.add(99, 101, 98, 100, v=3_000_000)  # close up, volume above every down-day volume
    ev = run_tape(t, first, patterns=frozenset({Pattern.FLAT_BASE, Pattern.POCKET_PIVOT}))
    signals = [e for e in of_type(ev, EventType.SIGNAL) if e.bar_date == t.last_day]
    (sig,) = signals
    assert sig.candidate_id == f"TEST|1|POCKET_PIVOT|{t.last_day.isoformat()}"
    assert sig.stop_loss == D("98.0000")
    assert sig.raw_features["in_flat_base"] is True
    assert sig.raw_features["recent_signal"] is None  # within 40 trading days of the start
    assert sig.preexisting is False


def test_in_flat_base_is_null_when_flat_base_disabled():
    t, first = base_tape()
    t.flat(3)
    t.add(99, 101, 98, 100, v=3_000_000)
    ev = run_tape(t, first, patterns=frozenset({Pattern.POCKET_PIVOT}))
    sig = [e for e in of_type(ev, EventType.SIGNAL) if e.bar_date == t.last_day][0]
    assert sig.raw_features["in_flat_base"] is None


def test_signals_on_consecutive_days_are_all_recorded_and_start_day_is_preexisting():
    t, first = base_tape()
    start = day_after(first, -5)  # start inside the uptrend, which signals every day
    ev = run_tape(t, start, patterns=frozenset({Pattern.POCKET_PIVOT}))
    dates = [e.bar_date for e in of_type(ev, EventType.SIGNAL)]
    assert dates == sessions.between(start, t.last_day)
    assert [e.preexisting for e in of_type(ev, EventType.SIGNAL)][:2] == [True, False]
