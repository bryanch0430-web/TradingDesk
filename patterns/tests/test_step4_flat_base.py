"""PATTERNS_SPEC.md v0.5 section 6.1: Flat Base state machine, every path (hand-made bars)."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal as D

import pytest

from patterns_core import flat_base, sessions
from patterns_core.definitions import DEFAULTS
from patterns_core.events import EventType, Pattern, Stage, TerminalReason
from patterns_core.state import Candidate
from step4_helpers import base_tape, day_after, of_type, run_tape
from synthetic import Tape

# ---------------------------------------------------------------- engine-level scenarios


def _created_base():
    """Uptrend to 100, then base bars (o 99, h 101, l 95, c 99). The 22 last uptrend bars have lows >= 85.85
    = 101 x 0.85, so the first window of >= 25 bars appears on the third base day."""
    t, first = base_tape()
    t.flat(3)
    return t, first


def test_created_on_third_base_day_with_longest_window_and_near_pivot_at_once():
    t, first = _created_base()
    ev = run_tape(t, first)
    (created,) = of_type(ev, EventType.CREATED)
    assert created.bar_date == day_after(first, 2)
    assert created.stage == Stage.NEAR_PIVOT  # 99 >= 101 x 0.97 on the creation day itself
    assert created.raw_features["base_bars"] == 25  # longest L that satisfies the depth
    assert created.base_high == D("101.0000") and created.base_low == D("86.1100")
    assert created.raw_features["base_depth_pct"] <= D("0.15")
    assert created.stop_loss == D("95.0000")  # lowest low of the last 10 bars incl. t
    assert created.risk_pct_planned == D("0.059406")  # (101 - 95) / 101
    assert (created.tp1, created.tp2) == (D("113.0000"), D("119.0000"))  # pivot + 2R / 3R
    assert of_type(ev, EventType.STAGE_CHANGE) == []  # creation day: no daily update


def test_created_as_forming_when_close_is_far_from_pivot():
    t, first = base_tape()
    t.flat(3, c="96")
    (created,) = of_type(run_tape(t, first), EventType.CREATED)
    assert created.stage == Stage.FORMING


def test_pivot_moves_up_then_stage_follows_updated_pivot():
    t, first = _created_base()
    # high 101.2 > 101 keeps depth (101.2 - 86.11) / 101.2 = 0.149111 <= 0.15;
    # close 98 < 101.2 x 0.97 = 98.1640 -> FORMING
    t.add(99, "101.2", 96, 98)
    ev = run_tape(t, first)
    (upd,) = of_type(ev, EventType.PIVOT_UPDATED)
    assert upd.base_high == upd.pivot_price == D("101.2000")
    (sc,) = of_type(ev, EventType.STAGE_CHANGE)
    assert sc.stage == Stage.FORMING and sc.detail == "FORMING"
    assert [e.event_type for e in ev] == [EventType.CREATED, EventType.PIVOT_UPDATED, EventType.STAGE_CHANGE]


def test_breakout_uses_pivot_as_of_t_minus_1_and_wins_over_same_bar_breakdown():
    t, first = _created_base()
    t.add(99, 103, 85, 102)  # close 102 > 101 and low 85 < base_low 86.11 on the same bar
    ev = run_tape(t, first)
    (bo,) = of_type(ev, EventType.BREAKOUT)
    assert bo.pivot_price == D("101.0000") and bo.stop_loss == D("85.0000")
    assert of_type(ev, EventType.TERMINAL) == []


def test_breakdown_invalidates():
    t, first = _created_base()
    t.add(90, 92, 86, 87)  # low 86 < 86.11
    (term,) = of_type(run_tape(t, first), EventType.TERMINAL)
    assert (term.stage, term.terminal_reason) == (Stage.INVALIDATED, TerminalReason.BASE_LOW_BROKEN)


def test_depth_exceeded_after_pivot_update():
    t, first = _created_base()
    t.add(99, "101.5", 96, 99)  # base_high 101.5: (101.5 - 86.11) / 101.5 = 0.151626 > 0.15
    ev = run_tape(t, first)
    assert [e.event_type for e in ev][-2:] == [EventType.PIVOT_UPDATED, EventType.TERMINAL]
    assert ev[-1].terminal_reason == TerminalReason.DEPTH_EXCEEDED


def _long_base(extra_after_created: int):
    t, first = _created_base()
    created = day_after(first, 2)
    for k in range(extra_after_created):  # alternate closes so the stage flips but never breaks out
        t.add(99, 101, 95, 97 if k % 2 else 99)
    return t, first, created


def test_expiry_on_first_day_after_base_max_bars_and_not_before():
    t, first, created = _long_base(65)
    ev = run_tape(t, first)
    assert of_type(ev, EventType.TERMINAL) == []  # day created + 65: still alive
    t, first, created = _long_base(66)
    (term,) = of_type(run_tape(t, first), EventType.TERMINAL)
    assert (term.stage, term.terminal_reason) == (Stage.EXPIRED, TerminalReason.MAX_AGE)
    assert term.bar_date == day_after(created, 66)


def test_expiry_day_without_bar_rolls_forward_to_next_bar():
    t, first, created = _long_base(65)
    missing = t.skip(1)
    t.add(99, 101, 95, 99)
    (term,) = of_type(run_tape(t, first), EventType.TERMINAL)
    assert missing == [day_after(created, 66)]
    assert term.stage == Stage.EXPIRED and term.bar_date == day_after(created, 67)


def test_recreated_after_expiry_from_the_next_day_without_window_limit():
    t, first, created = _long_base(66)
    expired_on = t.last_day
    t.add(99, 101, 95, "100.9")  # close above SMA50 so tt holds; no breakout (100.9 < 101)
    ev = run_tape(t, first)
    created_events = of_type(ev, EventType.CREATED)
    assert len(created_events) == 2
    second = created_events[1]
    assert second.bar_date == day_after(expired_on)
    window_start = dt.date.fromisoformat(second.candidate_id.rsplit("|", 2)[1])
    assert window_start <= expired_on  # EXPIRED: no restriction on the window start


def test_recreated_after_breakout_only_with_window_after_breakout_day():
    t, first = _created_base()
    breakout_day = t.add(99, 103, 98, 102)
    t.flat(30, o=103, h=104, low=100, c=103)
    ev = run_tape(t, first)
    created_events = of_type(ev, EventType.CREATED)
    assert len(created_events) == 2
    second = created_events[1]
    window_start = dt.date.fromisoformat(second.candidate_id.rsplit("|", 2)[1])
    assert window_start > breakout_day
    assert second.bar_date == day_after(breakout_day, 25)  # first day with 25 bars after the breakout


def test_live_candidate_with_missing_bar_in_stop_lookback_uses_bars_that_exist():
    t, first = _created_base()
    t.add(99, 101, "95.5", 99)
    t.skip(1)
    t.add(99, 101, 96, 99)
    t.add(99, 103, 97, 102)  # breakout
    ev = run_tape(t, first)
    (bo,) = of_type(ev, EventType.BREAKOUT)
    # last 10 bars that exist: 7 bars at low 95 / 95.5 / 96 / 97 and 3 uptrend bars -> 95
    assert bo.stop_loss == D("95.0000")


def test_five_missing_days_end_a_forming_candidate():
    t, first = _created_base()
    t.skip(5)
    t.add(99, 101, 95, 99)
    (term,) = of_type(run_tape(t, first), EventType.TERMINAL)
    assert (term.stage, term.terminal_reason) == (Stage.DATA_ENDED, TerminalReason.MISSING_BARS)
    assert term.raw_features["tt"] is None  # no bar that day: features left empty


# ---------------------------------------------------------------- unit level


def _bars(rows):
    t = Tape()
    for r in rows:
        t.add(*r)
    return t.bars


def test_find_base_respects_start_after():
    bars = _bars([(99, 101, 95, 99)] * 40)
    full = flat_base.find_base(bars, DEFAULTS, None)
    assert full.length == 40 and full.start == bars[0].date
    limited = flat_base.find_base(bars, DEFAULTS, bars[9].date)
    assert limited.length == 30 and limited.start == bars[10].date
    assert flat_base.find_base(bars, DEFAULTS, bars[20].date) is None  # only 19 bars left


def _cand(stage, trigger=None, terminal=None):
    return Candidate(
        candidate_id="X|1|FLAT_BASE|2025-01-02|2025-02-10",
        symbol_key="X|1",
        symbol="X",
        pattern=Pattern.FLAT_BASE,
        created=dt.date(2025, 2, 10),
        window_start=dt.date(2025, 1, 2),
        preexisting=False,
        stage=stage,
        trigger_date=trigger,
        terminal_date=terminal,
    )


@pytest.mark.parametrize(
    ("previous", "expected"),
    [
        (None, (None, None)),
        (_cand(Stage.TRACKING, trigger=dt.date(2025, 3, 3)), (dt.date(2025, 3, 3), None)),
        (
            _cand(Stage.FAILED, trigger=dt.date(2025, 3, 3), terminal=dt.date(2025, 3, 5)),
            (dt.date(2025, 3, 3), None),
        ),
        (_cand(Stage.INVALIDATED, terminal=dt.date(2025, 3, 4)), (dt.date(2025, 3, 4), None)),
        (_cand(Stage.EXPIRED, terminal=dt.date(2025, 3, 4)), (None, dt.date(2025, 3, 4))),
    ],
)
def test_three_recreation_restrictions(previous, expected):
    assert flat_base.creation_limits(previous) == expected


def test_expiry_boundary_counts_trading_days():
    c = _cand(Stage.FORMING)
    i = sessions.index(c.created)
    assert not flat_base.expiry_due(c, sessions.at(i + 65), DEFAULTS)
    assert flat_base.expiry_due(c, sessions.at(i + 66), DEFAULTS)
