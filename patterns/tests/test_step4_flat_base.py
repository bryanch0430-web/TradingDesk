"""PATTERNS_SPEC.md v0.10 section 6.1: Flat Base state machine, every path (hand-made bars).

Creation (v0.9/v0.10): p = the highest high of the last base_max_bars bars (ties: the most recent), window
[p, t], t - p + 1 >= base_min_bars, depth <= max; the re-creation limits are checked on p afterwards.
The standard shape (``flat_base_tape``): uptrend to 100, pivot bar high 101 (low 96), then 24 bars
o 99 h 100.5 l 95 c 99, so the candidate is created on the 25th bar with base_low 95.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal as D

import pytest

from patterns_core import flat_base, sessions
from patterns_core.definitions import DEFAULTS
from patterns_core.events import EventType, Pattern, Stage, TerminalReason
from patterns_core.state import Candidate
from step4_helpers import day_after, flat_base_tape, of_type, run_tape
from synthetic import Tape

# ---------------------------------------------------------------- creation (v0.9 / v0.10)


def test_created_when_the_pivot_high_is_exactly_base_min_bars_old_and_near_pivot_at_once():
    t, first = flat_base_tape()
    ev = run_tape(t, first)
    (created,) = of_type(ev, EventType.CREATED)
    assert created.bar_date == day_after(first, 2) == t.last_day  # not on the two days before (24, 23 bars)
    assert created.stage == Stage.NEAR_PIVOT  # 99 >= 101 x 0.97 on the creation day itself
    assert created.window_start == t.bars[-25].date  # the pivot bar
    assert created.raw_features["base_bars"] == 25 == created.raw_features["pivot_age_bars"]
    assert created.base_high == D("101.0000") and created.base_low == D("95.0000")
    assert created.raw_features["base_depth_pct"] == D("0.059406")
    assert created.raw_features["tight_range"] is False
    assert created.stop_loss == D("95.0000")  # lowest low of the last 10 bars incl. t
    assert created.risk_pct_planned == D("0.059406")  # (101 - 95) / 101
    assert (created.tp1, created.tp2) == (D("113.0000"), D("119.0000"))  # pivot + 2R / 3R
    assert of_type(ev, EventType.STAGE_CHANGE) == []  # creation day: no daily update


def test_no_candidate_while_the_stock_keeps_making_new_highs_every_few_days():
    t = Tape()
    t.uptrend()
    start = t.next_day
    level = D(100)
    for k in range(90):  # a new high every 5th bar, sideways in between: never 25 bars without a new high
        if k % 5 == 4:
            level = level * D("1.02")
            t.add(level, level * D("1.01"), level * D("0.99"), level)
        else:
            t.add(level, level * D("1.004"), level * D("0.985"), level * D("0.995"))
    ev = run_tape(t, start)
    assert of_type(ev, EventType.CREATED) == []


def test_a_rally_followed_by_a_short_pause_is_not_a_base():
    """The old rule (longest window with depth <= 15%) took this as a base; v0.9 needs 25 bars after p."""
    t = Tape()
    t.uptrend(n=300, rate="1.004")
    start = t.next_day
    t.flat(10, o="99.5", h="100.2", low="98", c="99.5")  # pause 10 bars below the last uptrend high
    assert of_type(run_tape(t, start), EventType.CREATED) == []


def test_equal_highs_take_the_most_recent_bar_as_pivot():
    t = Tape()
    t.uptrend()
    t.pivot_base(after=4)  # pivot high 101
    second_pivot = t.add(99, 101, 96, 99)  # the same high again: p moves here
    t.flat(23, o="99", h="100.5", low="95", c="99")  # 24 bars after the first pivot, 23 after the second
    assert of_type(run_tape(t, sessions.at(sessions.index(t.last_day) - 3)), EventType.CREATED) == []
    t.add(99, "100.5", 95, 99)  # now 25 bars counted from the second (most recent) pivot
    (created,) = of_type(run_tape(t, sessions.at(sessions.index(t.last_day) - 3)), EventType.CREATED)
    assert created.window_start == second_pivot and created.bar_date == t.last_day


def test_too_deep_window_from_the_pivot_is_not_a_base():
    t = Tape()
    t.uptrend()
    t.pivot_base(low="85")  # (101 - 85) / 101 = 0.158416 > 0.15
    assert of_type(run_tape(t, sessions.at(sessions.index(t.last_day) - 2)), EventType.CREATED) == []


def test_created_as_forming_when_close_is_far_from_pivot():
    t, first = flat_base_tape(c="97")  # 97 < 101 x 0.97 = 97.97
    (created,) = of_type(run_tape(t, first), EventType.CREATED)
    assert created.stage == Stage.FORMING


# ---------------------------------------------------------------- daily update (unchanged rules)


def test_pivot_moves_up_then_stage_follows_updated_pivot_and_pivot_age_restarts():
    t, first = flat_base_tape()
    # high 101.2 > 101 keeps depth (101.2 - 95) / 101.2 <= 0.15; close 98 < 101.2 x 0.97 = 98.1640 -> FORMING
    upd_day = t.add(99, "101.2", 96, 98)
    t.add(99, "100.5", 96, 98)
    ev = run_tape(t, first)
    (upd,) = of_type(ev, EventType.PIVOT_UPDATED)
    assert upd.base_high == upd.pivot_price == D("101.2000") and upd.bar_date == upd_day
    assert upd.raw_features["pivot_age_bars"] == 1  # restarts on the update day
    assert upd.raw_features["base_depth_pct"] == D("0.061265")  # (101.2 - 95) / 101.2: the new pivot
    assert upd.raw_features["base_bars"] == 26  # still counted from the window start
    (sc,) = of_type(ev, EventType.STAGE_CHANGE)
    assert sc.stage == Stage.FORMING and sc.detail == "FORMING" and sc.raw_features["pivot_age_bars"] == 1
    assert [e.event_type for e in ev] == [EventType.CREATED, EventType.PIVOT_UPDATED, EventType.STAGE_CHANGE]


def test_breakout_uses_pivot_as_of_t_minus_1_and_wins_over_same_bar_breakdown():
    t, first = flat_base_tape()
    t.add(99, 103, 85, 102)  # close 102 > 101 and low 85 < base_low 95 on the same bar
    ev = run_tape(t, first)
    (bo,) = of_type(ev, EventType.BREAKOUT)
    assert bo.pivot_price == D("101.0000") and bo.stop_loss == D("85.0000")
    assert bo.raw_features["pivot_age_bars"] == 26
    assert of_type(ev, EventType.TERMINAL) == []


def test_breakdown_invalidates():
    t, first = flat_base_tape()
    t.add(96, 97, "94.9", 95)  # low 94.9 < 95
    (term,) = of_type(run_tape(t, first), EventType.TERMINAL)
    assert (term.stage, term.terminal_reason) == (Stage.INVALIDATED, TerminalReason.BASE_LOW_BROKEN)


def test_depth_exceeded_after_pivot_update():
    t, first = flat_base_tape()
    t.add(99, 112, 96, 99)  # base_high 112: (112 - 95) / 112 = 0.151786 > 0.15, close 99 < 101
    ev = run_tape(t, first)
    assert [e.event_type for e in ev][-2:] == [EventType.PIVOT_UPDATED, EventType.TERMINAL]
    assert ev[-1].terminal_reason == TerminalReason.DEPTH_EXCEEDED


def _long_base(extra_after_created: int, bump_at: int | None = None):
    t, first = flat_base_tape()
    created = t.last_day
    for k in range(extra_after_created):  # alternate closes so the stage flips but never breaks out
        high = "100.8" if k == bump_at else "100.5"  # a lower local high: no PIVOT_UPDATED
        t.add(99, high, 95, 97 if k % 2 else 99)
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
    t.add(99, "100.5", 95, 99)
    (term,) = of_type(run_tape(t, first), EventType.TERMINAL)
    assert missing == [day_after(created, 66)]
    assert term.stage == Stage.EXPIRED and term.bar_date == day_after(created, 67)


def test_live_candidate_with_missing_bar_in_stop_lookback_uses_bars_that_exist():
    t, first = flat_base_tape()
    t.add(99, "100.5", "95.5", 99)
    t.skip(1)
    t.add(99, "100.5", 96, 99)
    t.add(99, 103, 97, 102)  # breakout
    ev = run_tape(t, first)
    (bo,) = of_type(ev, EventType.BREAKOUT)
    assert bo.stop_loss == D("95.0000")  # last 10 bars that exist: base bars at 95 and the three above


def test_five_missing_days_end_a_forming_candidate():
    t, first = flat_base_tape()
    t.skip(5)
    t.add(99, "100.5", 95, 99)
    (term,) = of_type(run_tape(t, first), EventType.TERMINAL)
    assert (term.stage, term.terminal_reason) == (Stage.DATA_ENDED, TerminalReason.MISSING_BARS)
    assert term.raw_features["tt"] is None  # no bar that day: features left empty


# ---------------------------------------------------------------- re-creation limits (v0.10 item 2)


def test_recreated_after_expiry_from_the_next_day_without_window_limit():
    t, first, created = _long_base(66, bump_at=40)
    expired_on = t.last_day
    t.add(99, "100.5", 95, "100.3")
    ev = run_tape(t, first)
    created_events = of_type(ev, EventType.CREATED)
    assert len(created_events) == 2
    second = created_events[1]
    assert second.bar_date == day_after(expired_on)
    assert second.window_start == day_after(created, 41)  # the 100.8 bar, inside the expired window
    assert second.window_start <= expired_on  # EXPIRED: no restriction on the window start


def test_after_a_breakout_the_breakout_bar_itself_may_be_the_new_pivot():
    t, first = flat_base_tape()
    breakout_day = t.add(99, 103, 98, 102)
    t.flat(24, o="101.5", h="102.5", low="97", c="101.5")  # below the breakout high 103, stop 95 never hit
    ev = run_tape(t, first)
    created_events = of_type(ev, EventType.CREATED)
    assert len(created_events) == 2
    second = created_events[1]
    assert second.window_start == breakout_day  # "p not before the breakout day" allows p = breakout day
    assert second.bar_date == day_after(breakout_day, 24)  # first day with 25 bars from p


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


D33, D34, D35 = dt.date(2025, 3, 3), dt.date(2025, 3, 4), dt.date(2025, 3, 5)


@pytest.mark.parametrize(
    ("previous", "expected"),
    [
        (None, flat_base.PivotLimit()),
        (_cand(Stage.TRACKING, trigger=D33), flat_base.PivotLimit(pivot_on_or_after=D33)),
        (  # broke out, then FAILED in tracking: the breakout rule still applies (P7)
            _cand(Stage.FAILED, trigger=D33, terminal=D35),
            flat_base.PivotLimit(pivot_on_or_after=D33),
        ),
        (_cand(Stage.DATA_ENDED, trigger=D33, terminal=D35), flat_base.PivotLimit(pivot_on_or_after=D33)),
        (_cand(Stage.INVALIDATED, terminal=D34), flat_base.PivotLimit(pivot_after=D34)),
        (_cand(Stage.EXPIRED, terminal=D34), flat_base.PivotLimit(create_after=D34)),
        (_cand(Stage.DATA_ENDED, terminal=D34), flat_base.PivotLimit(create_after=D34)),
    ],
)
def test_three_recreation_restrictions(previous, expected):
    assert flat_base.creation_limits(previous) == expected


# ---------------------------------------------------------------- unit level


def _bars(rows):
    t = Tape()
    for r in rows:
        t.add(*r)
    return t.bars


def _shape(after: int = 30, pivot_index: int = 5):
    """Pivot (high 101) at ``pivot_index`` followed by ``after`` bars with high 100.5; lows 95."""
    rows = [(99, "100.5", 95, 99)] * (pivot_index + 1 + after)
    rows[pivot_index] = (99, 101, 96, 99)
    return _bars(rows)


def test_find_base_starts_at_the_pivot_high():
    bars = _shape()
    base = flat_base.find_base(bars, DEFAULTS)
    assert base.start == bars[5].date and base.length == 31 and base.base_high == D("101.0000")
    assert base.base_low == D("95.0000")


def test_find_base_needs_base_min_bars_from_the_pivot():
    assert flat_base.find_base(_shape(after=23), DEFAULTS) is None  # 24 bars from p
    assert flat_base.find_base(_shape(after=24), DEFAULTS).length == 25


def test_find_base_only_looks_back_base_max_bars():
    rows = (
        [(99, 120, 96, 99)] + [(99, "100.5", 95, 99)] * 4 + [(99, 101, 96, 99)] + [(99, "100.5", 95, 99)] * 64
    )
    bars = _bars(rows)  # 70 bars: the 120 high is 70 bars back, outside the 65-bar look-back
    base = flat_base.find_base(bars, DEFAULTS)
    assert base.start == bars[5].date and base.base_high == D("101.0000")


def test_pivot_limit_is_checked_after_p_is_found_and_no_other_bar_is_tried():
    bars = _shape()
    p = bars[5].date
    after_p, before_p = bars[6].date, bars[4].date
    assert flat_base.find_base(bars, DEFAULTS, flat_base.PivotLimit(pivot_on_or_after=p)) is not None
    assert flat_base.find_base(bars, DEFAULTS, flat_base.PivotLimit(pivot_on_or_after=after_p)) is None
    assert flat_base.find_base(bars, DEFAULTS, flat_base.PivotLimit(pivot_after=p)) is None  # strictly after
    assert flat_base.find_base(bars, DEFAULTS, flat_base.PivotLimit(pivot_after=before_p)) is not None


def test_tight_range_label_is_strictly_below_five_percent():
    assert flat_base.tight_range(D("0.049999"), D("0.02")) is True
    assert flat_base.tight_range(D("0.050000"), D("0.02")) is False  # v0.11: atr_pct part false too
    assert flat_base.tight_range(None) is None


def test_tight_range_on_a_very_narrow_base():
    t, first = flat_base_tape(low="97")  # (101 - 96) / 101 = 0.049505: pivot bar low 96 is the window low
    (created,) = of_type(run_tape(t, first), EventType.CREATED)
    assert created.raw_features["base_depth_pct"] == D("0.049505")
    assert created.raw_features["tight_range"] is True


def test_expiry_boundary_counts_trading_days():
    c = _cand(Stage.FORMING)
    i = sessions.index(c.created)
    assert not flat_base.expiry_due(c, sessions.at(i + 65), DEFAULTS)
    assert flat_base.expiry_due(c, sessions.at(i + 66), DEFAULTS)
