"""PATTERNS_SPEC.md v0.6 section 8 additions: window_start and r1 fields, TERMINAL detail (hand-made bars)."""

from __future__ import annotations

from decimal import Decimal as D

from patterns_core.bars import Split
from patterns_core.events import EventType, Pattern, TerminalReason
from patterns_core.state import rebuild
from step4_helpers import PP_ONLY, base_tape, of_type, run_tape


def _breakout_tape():
    t, first = base_tape()
    t.flat(3)
    breakout = t.add(99, 103, 98, 102)  # pivot 101, stop = lowest low of last 10 bars = 95
    return t, first, breakout


def test_window_start_on_every_flat_base_event():
    t, first, _ = _breakout_tape()
    ev = [e for e in run_tape(t, first) if e.pattern == Pattern.FLAT_BASE]
    assert ev
    for e in ev:
        assert e.window_start is not None
        assert e.window_start.isoformat() == e.candidate_id.rsplit("|", 2)[1]


def test_pocket_pivot_events_have_no_window_start():
    t, first, _ = _breakout_tape()
    ev = run_tape(t, first, patterns=PP_ONLY)
    for e in ev:
        assert e.window_start is None


def test_r1_written_at_entry_and_carried_afterwards():
    t, first, _ = _breakout_tape()
    t.add(102, 103, 101, 102)  # entry day: entry_ref = 102, stop 95 -> R1 = 7
    t.add(102, 104, 101, 103)
    ev = run_tape(t, first)
    (entry,) = of_type(ev, EventType.ENTRY_REF_RECORDED)
    assert entry.r1 == D("7.0000") == entry.entry_ref - entry.stop_loss
    later = [e for e in ev if e.candidate_id == entry.candidate_id and e.bar_date > entry.bar_date]
    assert all(e.r1 == entry.r1 for e in later)
    assert rebuild(ev)[entry.candidate_id].r1 == D("7.0000")


def test_split_after_entry_rescales_r1():
    t, first, _ = _breakout_tape()
    t.add(102, 103, 101, 102)  # entry: R1 = 7, tp1 = 116, tp2 = 123
    split_day = t.add("51", "52", "50.5", "51.5")  # 2-for-1 executed here; stop 95 -> 47.5
    ev = run_tape(t, first, splits=[Split(split_day, D(1), D(2))])
    (rescale,) = of_type(ev, EventType.SPLIT_RESCALE)
    assert rescale.bar_date == split_day
    assert (rescale.r1, rescale.stop_loss, rescale.entry_ref) == (D("3.5000"), D("47.5000"), D("51.0000"))
    assert (rescale.tp1, rescale.tp2) == (D("58.0000"), D("61.5000"))
    assert rebuild(ev)[rescale.candidate_id].r1 == D("3.5000")


def test_terminal_detail_is_the_terminal_reason():
    t, first, _ = _breakout_tape()
    t.add(94, 96, 93, 95)  # opens below the stop of 95: NO_ENTRY / GAP_BELOW_STOP
    ev = run_tape(t, first)
    terminals = of_type(ev, EventType.TERMINAL)
    assert terminals
    for e in terminals:
        assert e.detail == str(e.terminal_reason)
    assert any(e.terminal_reason == TerminalReason.GAP_BELOW_STOP for e in terminals)


def test_non_terminal_details_unchanged():
    t, first, _ = _breakout_tape()
    ev = run_tape(t, first)
    for e in ev:
        if e.event_type in (EventType.CREATED, EventType.BREAKOUT, EventType.ENTRY_REF_RECORDED):
            assert e.detail == ""
        if e.event_type == EventType.STAGE_CHANGE:
            assert e.detail == str(e.stage)
