"""PATTERNS_SPEC.md v0.5 section 6.3: outcome tracking, every termination (hand-made bars)."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal as D

from patterns_core import sessions, tracking
from patterns_core.bars import Bar, Split
from patterns_core.definitions import DEFAULTS
from patterns_core.events import EventType, Pattern, Stage, TerminalReason
from patterns_core.state import Candidate
from step4_helpers import base_tape, day_after, of_type, run_tape

T0 = dt.date(2025, 3, 3)  # trigger day (a Monday)


def _day(n: int) -> dt.date:
    return sessions.at(sessions.index(T0) + n)


def _bar(n, o, h, low, c) -> Bar:
    return Bar(_day(n), D(str(o)), D(str(h)), D(str(low)), D(str(c)), D(1000))


def _signal(stop="95") -> Candidate:
    return Candidate(
        candidate_id=f"X|1|POCKET_PIVOT|{T0.isoformat()}",
        symbol_key="X|1",
        symbol="X",
        pattern=Pattern.POCKET_PIVOT,
        created=T0,
        window_start=None,
        preexisting=False,
        stage=Stage.SIGNAL,
        stop_loss=D(stop),
        trigger_date=T0,
    )


def _entered(entry="100", stop="95", e=1) -> Candidate:
    c = _signal(stop)
    c.entry_date, c.entry_ref = _day(e), D(entry)
    c.r1 = c.entry_ref - c.stop_loss
    c.tp1, c.tp2 = c.entry_ref + 2 * c.r1, c.entry_ref + 3 * c.r1
    c.stage = Stage.TRACKING
    return c


def _types(actions):
    return [(a.event_type, a.stage, a.terminal_reason) for a in actions]


def test_entry_records_levels_and_checks_day_e():
    acts = tracking.step(_signal(), _bar(1, 100, 101, 99, 100), _day(1), DEFAULTS, 0)
    assert _types(acts) == [(EventType.ENTRY_REF_RECORDED, Stage.TRACKING, None)]
    f = acts[0].fields
    assert (f["entry_ref"], f["tp1"], f["tp2"]) == (D("100.0000"), D("110.0000"), D("115.0000"))
    assert f["risk_pct_actual"] == D("0.050000")


def test_gap_below_stop_at_entry_is_no_entry():
    (a,) = tracking.step(_signal(), _bar(1, 94, 96, 93, 95), _day(1), DEFAULTS, 0)
    assert (a.stage, a.terminal_reason) == (Stage.NO_ENTRY, TerminalReason.GAP_BELOW_STOP)
    assert a.fields.get("realized_r") is None


def test_stop_hit_on_entry_day():
    acts = tracking.step(_signal(), _bar(1, 100, 101, 94, 95), _day(1), DEFAULTS, 0)
    assert _types(acts)[-1] == (EventType.TERMINAL, Stage.FAILED, TerminalReason.STOP_HIT)
    assert acts[-1].fields["exit_price"] == D("95") and acts[-1].fields["realized_r"] == D("-1.000000")
    assert acts[-1].fields["sessions_held"] == 1


def test_gap_through_stop_after_entry_exits_at_open():
    (a,) = tracking.step(_entered(), _bar(2, 93, 94, 92, 93), _day(2), DEFAULTS, 0)
    assert (a.stage, a.terminal_reason) == (Stage.FAILED, TerminalReason.STOP_GAP)
    assert a.fields["exit_price"] == D("93.0000") and a.fields["realized_r"] == D("-1.400000")


def test_same_bar_stop_and_target_is_ambiguous_and_target_not_reached():
    (a,) = tracking.step(_entered(), _bar(2, 100, 111, 94, 100), _day(2), DEFAULTS, 0)
    assert a.terminal_reason == TerminalReason.STOP_HIT
    assert a.fields["same_bar_ambiguous"] is True and a.fields["tp1_reached"] is False


def test_both_targets_on_one_bar_then_stop_later():
    c = _entered()
    acts = tracking.step(c, _bar(3, 101, 116, 100, 112), _day(3), DEFAULTS, 0)
    assert [(a.detail, a.fields["tp_level"]) for a in acts] == [("TP1", 1), ("TP2", 2)]
    assert acts[0].fields["bars_to_tp1"] == 3  # e is day 1
    c.tp1_reached, c.bars_to_tp1, c.tp2_reached, c.bars_to_tp2 = True, 3, True, 3
    (a,) = tracking.step(c, _bar(4, 100, 101, 94, 95), _day(4), DEFAULTS, 0)
    assert a.stage == Stage.FAILED and a.fields["tp1_reached"] is True and a.fields["tp2_reached"] is True


def test_horizon_end_on_last_day_and_rolled_forward_when_missing():
    c = _entered()
    last = 1 + DEFAULTS.outcome_horizon_bars - 1  # e = day 1, so day 40 is the 40th trading day
    assert tracking.step(c, _bar(last - 1, 100, 101, 99, 100), _day(last - 1), DEFAULTS, 0) == []
    (a,) = tracking.step(c, _bar(last, 100, 101, 99, 103), _day(last), DEFAULTS, 0)
    assert (a.stage, a.terminal_reason) == (Stage.HORIZON_END, TerminalReason.HORIZON)
    assert a.fields["exit_price"] == D("103.0000") and a.fields["sessions_held"] == 40
    assert tracking.step(c, None, _day(last), DEFAULTS, 1) == []  # last day has no bar
    (a,) = tracking.step(c, _bar(last + 1, 100, 101, 99, 102), _day(last + 1), DEFAULTS, 0)
    assert a.stage == Stage.HORIZON_END and a.fields["sessions_held"] == 41


def test_five_missing_days_end_tracking():
    c = _entered()
    assert tracking.step(c, None, _day(6), DEFAULTS, 4) == []
    (a,) = tracking.step(c, None, _day(7), DEFAULTS, 5)
    assert (a.stage, a.terminal_reason) == (Stage.DATA_ENDED, TerminalReason.MISSING_BARS)


def test_entry_waits_at_most_five_trading_days():
    c = _signal()
    assert tracking.step(c, None, _day(4), DEFAULTS, 4) == []
    (a,) = tracking.step(c, None, _day(5), DEFAULTS, 5)
    assert (a.stage, a.terminal_reason) == (Stage.DATA_ENDED, TerminalReason.NO_ENTRY_BAR)
    acts = tracking.step(c, _bar(5, 100, 101, 99, 100), _day(5), DEFAULTS, 0)  # bar on the 5th day: entry
    assert acts[0].event_type == EventType.ENTRY_REF_RECORDED


# ---------------------------------------------------------------- engine level


def _breakout_tape():
    t, first = base_tape()
    t.flat(3)
    breakout = t.add(99, 103, 98, 102)  # pivot 101, stop = lowest low of last 10 bars = 95
    return t, first, breakout


def test_delayed_entry_after_missing_day():
    t, first, breakout = _breakout_tape()
    t.skip(2)
    t.add("102.5", 104, 102, 103)
    ev = run_tape(t, first)
    (entry,) = of_type(ev, EventType.ENTRY_REF_RECORDED)
    assert entry.bar_date == day_after(breakout, 3) and entry.entry_ref == D("102.5000")
    assert (entry.tp1, entry.tp2) == (D("117.5000"), D("125.0000"))


def test_split_between_trigger_and_entry_rescales_stop_before_entry():
    t, first, breakout = _breakout_tape()
    e = t.add("51.25", 52, 51, "51.5")  # 2-for-1 executed on the entry day
    split = Split(e, D(1), D(2))
    ev = run_tape(t, first, splits=[split])
    (rescale,) = of_type(ev, EventType.SPLIT_RESCALE)
    assert rescale.bar_date == e and rescale.stop_loss == D("47.5000")
    assert (rescale.split_from, rescale.split_to) == (D(1), D(2))
    (entry,) = of_type(ev, EventType.ENTRY_REF_RECORDED)
    assert entry.entry_ref == D("51.2500") and entry.stop_loss == D("47.5000")
    assert entry.tp1 == D("58.7500")  # 51.25 + 2 x 3.75
    order = [x.event_type for x in ev if x.bar_date == e]
    assert order == [EventType.SPLIT_RESCALE, EventType.ENTRY_REF_RECORDED]
