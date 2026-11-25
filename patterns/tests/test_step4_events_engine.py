"""PATTERNS_SPEC.md v0.5 sections 3.6, 4, 8, 9.1, 10: identifiers, late test, identity table, definitions,
universe membership and engine-wide behaviour (hand-made bars only)."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal as D

import pytest

from helpers import PATTERNS
from patterns_core import definitions, engine, events, identity, sessions, universe
from patterns_core.events import EventType, Stage, TerminalReason
from step4_helpers import FIXED_CLOCK, base_tape, ctx, of_type, run_tape
from synthetic import Tape

UTC = dt.UTC

# ---------------------------------------------------------------- identifiers


def test_candidate_id_formats():
    assert events.flat_base_candidate_id("ABC|1", dt.date(2026, 1, 2), dt.date(2026, 2, 3)) == (
        "ABC|1|FLAT_BASE|2026-01-02|2026-02-03"
    )
    assert events.pocket_pivot_candidate_id("ABC|1", dt.date(2026, 2, 3)) == "ABC|1|POCKET_PIVOT|2026-02-03"


def test_event_id_differs_for_two_targets_on_one_bar_and_same_window_recreated():
    cid = "ABC|1|FLAT_BASE|2026-01-02|2026-02-03"
    d = dt.date(2026, 3, 2)
    assert events.make_event_id(cid, EventType.TP_REACHED, d, "TP1") != events.make_event_id(
        cid, EventType.TP_REACHED, d, "TP2"
    )
    again = "ABC|1|FLAT_BASE|2026-01-02|2026-02-20"  # same window start, later creation day
    assert events.make_event_id(cid, EventType.CREATED, d, "") != events.make_event_id(
        again, EventType.CREATED, d, ""
    )


def test_event_ids_unique_in_a_full_scenario():
    t, first = base_tape()
    t.flat(3)
    t.add(99, 103, 98, 102)
    t.add(102.5, 104, 102, 103.5)
    t.add(104, 126, 103, 125)  # both targets (117.5, 125) on one bar
    ev = run_tape(t, first)
    assert len({e.event_id for e in ev}) == len(ev)
    tps = of_type(ev, EventType.TP_REACHED)
    assert [e.detail for e in tps] == ["TP1", "TP2"] and tps[0].bar_date == tps[1].bar_date


# ---------------------------------------------------------------- forward / late


@pytest.mark.parametrize(
    ("bar_date", "cutoff"),
    [
        (dt.date(2026, 3, 6), dt.datetime(2026, 3, 9, 13, 30, tzinfo=UTC)),  # DST starts Sun 8 Mar: EDT
        (dt.date(2026, 10, 30), dt.datetime(2026, 11, 2, 14, 30, tzinfo=UTC)),  # DST ends Sun 1 Nov: EST
        (dt.date(2026, 11, 25), dt.datetime(2026, 11, 27, 14, 30, tzinfo=UTC)),  # next day is a half day
        (dt.date(2026, 11, 27), dt.datetime(2026, 11, 30, 14, 30, tzinfo=UTC)),  # bar on the half day
    ],
)
def test_late_cutoff_is_0930_new_york_next_trading_day(bar_date, cutoff):
    assert events.forward_cutoff_utc(bar_date) == cutoff
    assert events.is_late(cutoff - dt.timedelta(seconds=1), bar_date) is False
    assert events.is_late(cutoff, bar_date) is True


def test_half_day_flag():
    assert sessions.is_early_close(dt.date(2026, 11, 27)) and not sessions.is_early_close(
        dt.date(2026, 11, 25)
    )


def test_written_at_and_late_on_events():
    t, first = base_tape()
    t.flat(3)
    created_day = t.last_day
    early = dt.datetime.combine(created_day, dt.time(23, 0), tzinfo=UTC)
    ev = run_tape(t, first, clock=lambda: early)
    (c,) = of_type(ev, EventType.CREATED)
    assert c.written_at == early and c.late is False
    (c,) = of_type(run_tape(t, first), EventType.CREATED)  # FIXED_CLOCK is years later
    assert c.written_at == FIXED_CLOCK and c.late is True


# ---------------------------------------------------------------- run / idempotency


def test_rerunning_a_day_adds_nothing():
    t, first = base_tape()
    t.flat(5)
    t.add(99, 103, 98, 102)
    sd = engine.SymbolData("TEST|1", "TEST", tuple(t.bars))
    c = ctx(first)
    ev = engine.run([sd], [], c, t.last_day)
    for d in sessions.between(first, t.last_day):
        assert engine.run_day(d, [sd], ev, c) == []
    assert engine.run([sd], ev, c, t.last_day) == ev


def test_run_refuses_days_before_go_live():
    t, first = base_tape()
    sd = engine.SymbolData("TEST|1", "TEST", tuple(t.bars))
    with pytest.raises(ValueError, match="before go-live"):
        engine.run_day(sessions.previous_session(first), [sd], [], ctx(first))


def test_events_ordered_by_symbol_then_processing_order():
    t, first = base_tape()
    t.flat(3)
    a = engine.SymbolData("BBB|1", "BBB", tuple(t.bars))
    b = engine.SymbolData("AAA|1", "AAA", tuple(t.bars))
    ev = engine.run([a, b], [], ctx(first), t.last_day)
    assert [e.symbol for e in of_type(ev, EventType.CREATED)] == ["AAA", "BBB"]


def test_versions_and_raw_hash_are_recorded_prev_hash_is_step_6():
    t, first = base_tape()
    t.flat(3)
    ev = run_tape(t, first, raw_sha256={t.last_day: "ab" * 32}, ops_version="ops-1", code_version="c0ffee")
    (c,) = of_type(ev, EventType.CREATED)
    assert (c.definition_version, c.universe_version, c.ops_version, c.code_version) == (
        "v1",
        "universe_v1_pilot",
        "ops-1",
        "c0ffee",
    )
    assert c.raw_file_sha256 == "ab" * 32 and c.prev_hash is None
    assert set(c.raw_features) == set(events.RAW_FEATURE_KEYS)


# ---------------------------------------------------------------- identity (section 3.6)


def test_identity_first_assignment_is_stable():
    tab = identity.IdentityTable()
    r = tab.assign_first("ABC", dt.date(2025, 1, 2))
    assert (r.symbol_key, r.seq, r.effective_from) == ("ABC|1", 1, dt.date(2025, 1, 2))
    assert tab.assign_first("ABC", dt.date(2025, 6, 2)) == r


def test_identity_figi_rules():
    tab = identity.IdentityTable()
    tab.assign_first("ABC", dt.date(2025, 1, 2))
    tab.assign_first("XYZ", dt.date(2025, 1, 2))
    assert tab.observe_snapshot(dt.date(2025, 3, 7), {"ABC": None, "XYZ": "BBG000XYZ"}) == []
    assert (
        tab.observe_snapshot(dt.date(2025, 3, 14), {"ABC": "BBG000ABC", "XYZ": None}) == []
    )  # none->some, gap
    assert tab.observe_snapshot(dt.date(2025, 3, 21), {"ABC": "BBG000ABC", "XYZ": "BBG000XYZ"}) == []
    (rec,) = tab.observe_snapshot(dt.date(2025, 3, 28), {"ABC": "BBG999NEW", "XYZ": "BBG000XYZ"})
    assert (rec.symbol_key, rec.reason) == ("ABC|2", identity.FIGI_CHANGED)
    assert rec.effective_from == dt.date(2025, 3, 24)  # first trading day after the 21 Mar snapshot
    assert (
        tab.key_on("ABC", dt.date(2025, 3, 21)) == "ABC|1"
        and tab.key_on("ABC", dt.date(2025, 3, 24)) == "ABC|2"
    )
    assert identity.retirements(tab.records) == {"ABC|1": dt.date(2025, 3, 24)}


def test_identity_reuse_after_delisting():
    tab = identity.IdentityTable()
    tab.assign_first("OLD", dt.date(2025, 1, 2))
    tab.assign_first("GONE", dt.date(2025, 1, 2))
    bars = {
        "OLD": [dt.date(2025, 1, 2), dt.date(2025, 1, 3), dt.date(2025, 2, 3), dt.date(2025, 2, 4)],
        "GONE": [dt.date(2025, 1, 2), dt.date(2025, 1, 3)],
    }
    new = tab.apply_delistings({"OLD": dt.date(2025, 1, 10), "GONE": dt.date(2025, 1, 3)}, bars)
    (rec,) = new
    assert (rec.symbol_key, rec.effective_from, rec.reason) == (
        "OLD|2",
        dt.date(2025, 2, 3),
        identity.REUSED_AFTER_DELISTING,
    )
    assert tab.apply_delistings({"OLD": dt.date(2025, 1, 10)}, bars) == []  # already recorded
    outside = identity.IdentityTable()
    outside.assign_first("OLD", dt.date(2025, 1, 2))
    assert outside.apply_delistings({"OLD": dt.date(2024, 6, 1)}, bars) == []  # before local history


def test_engine_ends_live_items_of_a_retired_key():
    t, first = base_tape()
    t.flat(3)
    retire = t.add(99, 101, 95, 99)
    ev = run_tape(t, first, retired={"TEST|1": retire})
    term = of_type(ev, EventType.TERMINAL)[-1]
    assert (term.bar_date, term.stage, term.terminal_reason) == (
        retire,
        Stage.DATA_ENDED,
        TerminalReason.IDENTITY_CHANGED,
    )


# ---------------------------------------------------------------- definitions and universe


def test_definitions_file_matches_spec_defaults(_sandbox_root):
    target = _sandbox_root / "patterns" / "config" / "definitions"
    target.mkdir(parents=True)
    text = (PATTERNS / "config" / "definitions" / "v1.yaml").read_text(encoding="utf-8")
    (target / "v1.yaml").write_text(text, encoding="utf-8")
    assert definitions.load("v1") == definitions.DEFAULTS


def test_definitions_refuse_floats():
    data = {
        "definition_version": "v1",
        "base_min_bars": 25,
        "base_max_bars": 65,
        "max_base_depth_pct": 0.15,
        "near_pivot_pct": "0.03",
        "stop_lookback_bars": 10,
        "breakout_vol_mult": "1.4",
        "outcome_horizon_bars": 40,
        "swing_k": 5,
    }
    with pytest.raises(TypeError):
        definitions.parse(data)


def test_universe_membership_rules():
    t = Tape()
    t.uptrend()
    day_ = t.last_day
    dates = frozenset(b.date for b in t.bars)
    preset = universe.PRESETS["universe_v1_pilot"]
    m = universe.membership("ABC", t.bars, dates, day_, preset, frozenset({"QQQ"}))
    assert m.member and m.adv50_usd >= preset.min_adv_usd
    assert not universe.membership("QQQ", t.bars, dates, day_, preset, frozenset({"QQQ"})).member
    holed = dates - {t.bars[-100].date}  # one missing day within the last 252
    assert not universe.membership("ABC", t.bars, holed, day_, preset, frozenset()).member
    cheap = [b.__class__(b.date, b.open, b.high, b.low, D("9.99"), b.volume * 20) for b in t.bars]
    assert not universe.membership("ABC", cheap, dates, day_, preset, frozenset()).member
    thin = [b.__class__(b.date, b.open, b.high, b.low, b.close, D(1000)) for b in t.bars]
    assert not universe.membership("ABC", thin, dates, day_, preset, frozenset()).member
