"""Offline tests for event_desk/exit_incident.py (pure position exit incidents, Phase 3 section A)."""

from __future__ import annotations

import copy
import datetime as dt
import logging
import math
import random
from decimal import Decimal

import pytest

from event_desk import exit_incident as xi
from event_desk.exit_incident import IncidentEvent, apply_event, drive_decision, load_config, new_incident

UTC = dt.timezone.utc
T0 = dt.datetime(2026, 12, 15, 15, 0, tzinfo=UTC)  # 10:00 ET, RTH
DAY = "2026-12-15"
CFG = {"exit_incidents": {}}

ABBR = {
    "TR": xi.TRIGGERED,
    "UR": xi.UNDER_REVIEW,
    "OW": xi.ORDER_WORKING,
    "PF": xi.PARTIALLY_FILLED,
    "HR": xi.HOLD_REASSESS,
    "ES": xi.ESCALATED,
    "RS": xi.RESOLVED,
}
COLS = ("TR", "UR", "OW", "PF", "HR", "ES", "RS")

EVENTS = {
    "DRIVE": IncidentEvent(xi.EV_DRIVE_RECORDED, reasons=("STOP_LOSS",), ny_date=DAY, rth=True),
    "REDRIVE": IncidentEvent(xi.EV_DRIVE_RECORDED, ny_date=DAY, redrive=True, rth=True),
    "CLAIMED": IncidentEvent(xi.EV_CLAIMED),
    "ORDER": IncidentEvent(xi.EV_SELL_ORDER_CREATED),
    "PARTIAL": IncidentEvent(xi.EV_PARTIAL_FILL, shares_held=5),
    "HOLD": IncidentEvent(xi.EV_RESEARCH_HOLD),
    "FAIL": IncidentEvent(xi.EV_ATTEMPT_FAILED, cause=xi.CAUSE_RISK_REJECTED),
    "FAIL_KS": IncidentEvent(xi.EV_ATTEMPT_FAILED, cause=xi.CAUSE_KILL_SWITCH),
    "ENDED": IncidentEvent(xi.EV_ORDER_ENDED, order_status="CANCELLED", shares_held=10),
    "ENDED_FILLED_HELD": IncidentEvent(xi.EV_ORDER_ENDED, order_status="FILLED", shares_held=3),
    "ORPHAN": IncidentEvent(xi.EV_ORPHAN_RECOVERED),
    "CLOSED": IncidentEvent(xi.EV_POSITION_CLOSED, snapshot_connected=True, snapshot_age_seconds=5, broker_qty=0),
    "CLOSED_STALE": IncidentEvent(xi.EV_POSITION_CLOSED, snapshot_connected=True, snapshot_age_seconds=999, broker_qty=0),
    "CLOSED_DISC": IncidentEvent(xi.EV_POSITION_CLOSED, snapshot_connected=False, snapshot_age_seconds=1, broker_qty=0),
    "CLOSED_HELD": IncidentEvent(xi.EV_POSITION_CLOSED, snapshot_connected=True, snapshot_age_seconds=1, broker_qty=10),
    "CLEARED": IncidentEvent(xi.EV_CONDITION_CLEARED, snapshot_connected=True, snapshot_age_seconds=5, sell_active=False, reasons_evaluated=True),
    "CLEARED_STALE": IncidentEvent(
        xi.EV_CONDITION_CLEARED, snapshot_connected=True, snapshot_age_seconds=None, sell_active=False, reasons_evaluated=True
    ),
    "ESC": IncidentEvent(xi.EV_ESCALATE_CHECK),
}

# Literal expected table: event -> to-state per from-state column (TR UR OW PF HR ES RS); "X" = refused.
MATRIX = {
    "DRIVE": "TR UR OW PF TR ES X",
    "REDRIVE": "TR X X X TR ES X",
    "CLAIMED": "UR UR OW PF UR ES X",
    "ORDER": "OW OW OW OW OW ES X",
    "PARTIAL": "PF PF PF PF PF ES X",
    "HOLD": "HR HR OW PF HR ES X",
    "FAIL": "TR TR OW PF TR ES X",
    "FAIL_KS": "TR TR OW PF TR ES X",
    "ENDED": "TR TR TR TR TR ES X",
    "ENDED_FILLED_HELD": "TR TR TR TR TR ES X",
    "ORPHAN": "TR TR OW PF TR ES X",
    "CLOSED": "RS RS RS RS RS RS X",
    "CLOSED_STALE": "X X X X X X X",
    "CLOSED_DISC": "X X X X X X X",
    "CLOSED_HELD": "X X X X X X X",
    "CLEARED": "RS X X X RS RS X",
    "CLEARED_STALE": "X X X X X X X",
    "ESC": "TR UR OW PF HR ES X",
}


def _inc(state: str = xi.TRIGGERED, **kw) -> dict:
    inc = new_incident(incident_id="inc1", symbol="SOXL", epoch_id="ep:SOXL:1", now_utc=T0)
    inc["state"] = state
    inc["reasons"] = ["STOP_LOSS"]
    inc["reasons_by_date"] = {DAY: ["STOP_LOSS"]}
    inc["drives_by_date"] = {DAY: 1}
    inc["drive_seq"] = 1
    inc["last_drive_utc"] = T0.isoformat()
    inc.update(kw)
    return inc


def _facts(**kw) -> dict:
    f = {
        "reasons_true_now": ["STOP_LOSS"],
        "reasons_evaluated": True,
        "ny_date": DAY,
        "broker_qty": 10,
        "snapshot_connected": True,
        "snapshot_age_seconds": 5,
        "active_desk_sell": False,
        "broker_open_sell": False,
        "pending_exit_event": False,
        "kill_switch": False,
        "drawdown_halt": False,
        "lease_held": True,
        "rth": True,
        "session_id": f"rth:{DAY}",
    }
    f.update(kw)
    return f


# --- matrix -----------------------------------------------------------------------------------------------


def test_matrix_covers_every_state_and_event():
    assert {ABBR[c] for c in COLS} == xi.ALL_STATES
    assert {e.kind for e in EVENTS.values()} == xi.EVENT_KINDS
    assert set(MATRIX) == set(EVENTS)


@pytest.mark.parametrize("ev_name", sorted(MATRIX))
def test_state_event_matrix(ev_name, caplog):
    expected = MATRIX[ev_name].split()
    for col, exp in zip(COLS, expected, strict=True):
        state = ABBR[col]
        inc = _inc(state)
        before = copy.deepcopy(inc)
        with caplog.at_level(logging.WARNING, logger="event_desk.exit_incident"):
            caplog.clear()
            r = apply_event(inc, EVENTS[ev_name], T0 + dt.timedelta(seconds=1), CFG)
        assert inc == before, "input incident must never be mutated"
        if exp == "X":
            assert not r.legal, (ev_name, state)
            assert r.new_state == state and r.incident["state"] == state
            assert r.incident.get("attempts") == before.get("attempts") and r.incident.get("holds") == before.get("holds")
            assert "refused" in caplog.text
        else:
            assert r.legal, (ev_name, state, r.reason)
            assert r.new_state == ABBR[exp], (ev_name, state, r.new_state)


def test_unknown_state_and_unknown_event_refused():
    assert not apply_event(_inc("BOGUS"), EVENTS["CLAIMED"], T0).legal
    assert not apply_event(_inc(), IncidentEvent("NOPE"), T0).legal
    assert not apply_event(_inc(), "CLAIMED", T0).legal  # type: ignore[arg-type]
    assert not apply_event(None, EVENTS["CLAIMED"], T0).legal  # type: ignore[arg-type]


# --- counters -----------------------------------------------------------------------------------------------


def test_attempt_counting_and_non_counting_causes():
    for cause in xi.NON_COUNTING_CAUSES:
        r = apply_event(_inc(xi.UNDER_REVIEW), IncidentEvent(xi.EV_ATTEMPT_FAILED, cause=cause), T0, CFG)
        assert r.legal and r.attempts == 0 and not r.attempt_counted and r.new_state == xi.TRIGGERED
        r = apply_event(_inc(xi.ORDER_WORKING), IncidentEvent(xi.EV_ORDER_ENDED, order_status="BLOCKED", shares_held=4, cause=cause), T0, CFG)
        assert r.legal and r.attempts == 0 and r.new_state == xi.TRIGGERED
    for cause in (xi.CAUSE_RESEARCH_FAILED, xi.CAUSE_RISK_REJECTED, None):
        r = apply_event(_inc(xi.UNDER_REVIEW), IncidentEvent(xi.EV_ATTEMPT_FAILED, cause=cause), T0, CFG)
        assert r.attempts == 1 and r.attempt_counted
    for status in ("BLOCKED", "REJECTED", "CANCELLED", "EXPIRED"):
        r = apply_event(_inc(xi.ORDER_WORKING), IncidentEvent(xi.EV_ORDER_ENDED, order_status=status, shares_held=Decimal("2")), T0, CFG)
        assert r.legal and r.new_state == xi.TRIGGERED and r.attempts == 1
    # a SELL that fully filled while shares remain is not a failed attempt
    r = apply_event(_inc(xi.ORDER_WORKING), EVENTS["ENDED_FILLED_HELD"], T0, CFG)
    assert r.attempts == 0 and r.new_state == xi.TRIGGERED


def test_order_ended_or_partial_with_nothing_held_waits_for_snapshot():
    for ev in (
        IncidentEvent(xi.EV_ORDER_ENDED, order_status="FILLED", shares_held=0),
        IncidentEvent(xi.EV_PARTIAL_FILL, shares_held=0),
    ):
        r = apply_event(_inc(xi.ORDER_WORKING), ev, T0, CFG)
        assert r.legal and r.new_state == xi.ORDER_WORKING and r.resolution is None
    assert not apply_event(_inc(xi.ORDER_WORKING), IncidentEvent(xi.EV_ORDER_ENDED, order_status="WHAT", shares_held=1), T0).legal
    assert not apply_event(_inc(xi.ORDER_WORKING), IncidentEvent(xi.EV_ORDER_ENDED, order_status="CANCELLED", shares_held="x"), T0).legal
    assert not apply_event(_inc(xi.ORDER_WORKING), IncidentEvent(xi.EV_PARTIAL_FILL, shares_held=math.nan), T0).legal


def test_orphan_recovery_is_not_an_attempt():
    r = apply_event(_inc(xi.UNDER_REVIEW), EVENTS["ORPHAN"], T0, CFG)
    assert r.new_state == xi.TRIGGERED and r.attempts == 0


def test_hold_sets_next_review_and_counts():
    r = apply_event(_inc(xi.UNDER_REVIEW), EVENTS["HOLD"], T0, {"exit_incidents": {"hold_review_seconds": 900}})
    assert r.new_state == xi.HOLD_REASSESS and r.holds == 1
    assert r.next_review_utc == (T0 + dt.timedelta(seconds=900)).isoformat()


def test_escalation_by_attempts_holds_and_age():
    cfg = {"exit_incidents": {"max_attempts": 2, "max_holds": 2, "max_age_seconds": 3600}}
    r = apply_event(_inc(xi.UNDER_REVIEW, attempts=1), EVENTS["FAIL"], T0, cfg)
    assert r.new_state == xi.ESCALATED and r.escalated and r.attempts == 2
    r = apply_event(_inc(xi.UNDER_REVIEW, holds=1), EVENTS["HOLD"], T0, cfg)
    assert r.new_state == xi.ESCALATED and r.holds == 2
    old = _inc(xi.ORDER_WORKING)
    assert not xi.should_escalate(old, T0 + dt.timedelta(seconds=3599), cfg)
    assert xi.should_escalate(old, T0 + dt.timedelta(seconds=3600), cfg)
    r = apply_event(old, EVENTS["ESC"], T0 + dt.timedelta(seconds=3600), cfg)
    assert r.new_state == xi.ESCALATED
    r = apply_event(old, EVENTS["ESC"], T0 + dt.timedelta(seconds=10), cfg)
    assert r.legal and r.new_state == xi.ORDER_WORKING
    # ESCALATED keeps counting but stays ESCALATED
    r = apply_event(_inc(xi.ESCALATED, attempts=5), EVENTS["FAIL"], T0, cfg)
    assert r.new_state == xi.ESCALATED and r.attempts == 6
    assert not xi.should_escalate(_inc(xi.RESOLVED, attempts=99), T0, cfg)


def test_drive_recorded_updates_counters_and_key():
    inc = new_incident(incident_id="7", symbol="soxl", epoch_id="ep:SOXL:1", now_utc=T0)
    r = apply_event(inc, IncidentEvent(xi.EV_DRIVE_RECORDED, reasons=("STOP_LOSS", "TIME_STOP"), ny_date=DAY, rth=True), T0, CFG)
    inc = r.incident
    assert inc["reasons_by_date"] == {DAY: ["STOP_LOSS", "TIME_STOP"]} and inc["drive_seq"] == 1
    assert inc["drives_by_date"] == {DAY: 1} and inc["redrives_by_date"] == {}
    r = apply_event(inc, IncidentEvent(xi.EV_DRIVE_RECORDED, ny_date=DAY, redrive=True, rth=False, session_id="post:x"), T0, CFG)
    inc = r.incident
    assert inc["drives_by_date"] == {DAY: 2} and inc["redrives_by_date"] == {DAY: 1}
    assert inc["last_redrive_session"] == "post:x" and inc["drive_seq"] == 2
    assert xi.exit_event_key("soxl", "7", inc["drive_seq"]) == "exit:SOXL:7:2"
    assert not apply_event(inc, IncidentEvent(xi.EV_DRIVE_RECORDED, ny_date=DAY), T0, CFG).legal  # rule 1 without a reason


def test_condition_cleared_refused_while_reason_true_or_sell_active():
    base = dict(snapshot_connected=True, snapshot_age_seconds=1)
    assert not apply_event(_inc(), IncidentEvent(xi.EV_CONDITION_CLEARED, reasons=("TIME_STOP",), sell_active=False, **base), T0).legal
    assert not apply_event(_inc(), IncidentEvent(xi.EV_CONDITION_CLEARED, sell_active=True, **base), T0).legal
    assert not apply_event(_inc(), IncidentEvent(xi.EV_CONDITION_CLEARED, sell_active=None, **base), T0).legal
    r = apply_event(_inc(), IncidentEvent(xi.EV_CONDITION_CLEARED, sell_active=False, reasons_evaluated=True, **base), T0)
    assert r.new_state == xi.RESOLVED and r.resolution == xi.CONDITION_CLEARED
    r = apply_event(_inc(xi.ESCALATED), EVENTS["CLOSED"], T0)
    assert r.new_state == xi.RESOLVED and r.resolution == xi.POSITION_CLOSED


# --- config / time ------------------------------------------------------------------------------------------


def test_config_strict_and_lenient():
    c = load_config({"exit_incidents": {"max_attempts": 5}})
    assert c.max_attempts == 5 and c.retry_interval_seconds == xi.DEFAULTS["retry_interval_seconds"]
    for bad in (0, -1, "3", True, 1.5, math.inf, None):
        with pytest.raises(ValueError):
            load_config({"exit_incidents": {"max_attempts": bad}}, strict=True)
        assert load_config({"exit_incidents": {"max_attempts": bad}}).max_attempts == xi.DEFAULTS["max_attempts"]
    with pytest.raises(ValueError):
        load_config({"exit_incidents": 3}, strict=True)
    assert load_config(None) == xi.IncidentConfig()


def test_ny_date_from_utc_dst_edges():
    assert xi.ny_date_from_utc(dt.datetime(2026, 12, 16, 4, 59, tzinfo=UTC)) == "2026-12-15"  # EST
    assert xi.ny_date_from_utc(dt.datetime(2026, 12, 16, 5, 0, tzinfo=UTC)) == "2026-12-16"
    assert xi.ny_date_from_utc(dt.datetime(2026, 7, 1, 3, 59, tzinfo=UTC)) == "2026-06-30"  # EDT
    assert xi.ny_date_from_utc(dt.datetime(2026, 7, 1, 4, 0, tzinfo=UTC)) == "2026-07-01"
    # 2026 DST: starts 2026-03-08 07:00Z, ends 2026-11-01 06:00Z
    assert xi.ny_date_from_utc(dt.datetime(2026, 3, 8, 4, 30, tzinfo=UTC)) == "2026-03-07"  # 23:30 EST
    assert xi.ny_date_from_utc(dt.datetime(2026, 11, 1, 4, 30, tzinfo=UTC)) == "2026-11-01"  # 00:30 EDT


# --- drive_decision: hand cases ---------------------------------------------------------------------------------


def test_no_incident_true_reason_enqueues_new():
    d = drive_decision(None, _facts(), T0, CFG)
    assert d.action == xi.ENQUEUE_NEW_REASON and d.new_reasons == ("STOP_LOSS",) and d.open_new_incident
    assert drive_decision(None, _facts(reasons_true_now=[]), T0, CFG).action == xi.WAIT


def test_same_reason_same_day_does_not_refire_but_next_day_does():
    inc = _inc()
    later = T0 + dt.timedelta(seconds=30)
    assert drive_decision(inc, _facts(), later, CFG).action == xi.WAIT  # retry interval not elapsed
    d = drive_decision(inc, _facts(ny_date="2026-12-16"), later, CFG)
    assert d.action == xi.ENQUEUE_NEW_REASON and not d.open_new_incident
    d = drive_decision(inc, _facts(reasons_true_now=["STOP_LOSS", "TIME_STOP"]), later, CFG)
    assert d.action == xi.ENQUEUE_NEW_REASON and d.new_reasons == ("TIME_STOP",)


def test_resolved_incident_still_dedupes_today_and_opens_successor_on_new_reason():
    res = _inc(xi.RESOLVED, resolution=xi.CONDITION_CLEARED)
    assert drive_decision(res, _facts(), T0 + dt.timedelta(hours=1), CFG).action == xi.WAIT
    d = drive_decision(res, _facts(ny_date="2026-12-16"), T0 + dt.timedelta(days=1), CFG)
    assert d.action == xi.ENQUEUE_NEW_REASON and d.open_new_incident
    assert d.inherit_reasons_by_date == {DAY: ["STOP_LOSS"]}
    succ = new_incident(incident_id="inc2", symbol="SOXL", epoch_id="ep:SOXL:1", now_utc=T0, inherit_reasons_by_date=d.inherit_reasons_by_date)
    assert drive_decision(succ, _facts(), T0, CFG).action != xi.ENQUEUE_NEW_REASON


def test_redrive_when_due_and_all_bounds_hold():
    later = T0 + dt.timedelta(seconds=601)
    assert drive_decision(_inc(), _facts(), later, CFG).action == xi.REDRIVE
    for key, bad in (
        ("active_desk_sell", True),
        ("broker_open_sell", True),
        ("pending_exit_event", True),
        ("kill_switch", True),
        ("drawdown_halt", True),
        ("lease_held", False),
        ("snapshot_connected", False),
        ("snapshot_age_seconds", 121),
        ("rth", None),
        ("drives_today", 6),
    ):
        assert drive_decision(_inc(), _facts(**{key: bad}), later, CFG).action == xi.WAIT, key
    for key in ("active_desk_sell", "broker_open_sell", "pending_exit_event", "kill_switch", "drawdown_halt", "lease_held"):
        f = _facts()
        del f[key]
        assert drive_decision(_inc(), f, later, CFG).action == xi.WAIT, key


def test_redrive_states_and_timers():
    later = T0 + dt.timedelta(seconds=601)
    for st in (xi.UNDER_REVIEW, xi.ORDER_WORKING, xi.PARTIALLY_FILLED):
        assert drive_decision(_inc(st), _facts(), later, CFG).action == xi.WAIT
    hr = _inc(xi.HOLD_REASSESS, next_review_utc=(T0 + dt.timedelta(seconds=1800)).isoformat())
    assert drive_decision(hr, _facts(), later, CFG).action == xi.WAIT
    assert drive_decision(hr, _facts(), T0 + dt.timedelta(seconds=1800), CFG).action == xi.REDRIVE
    es = _inc(xi.ESCALATED)
    assert drive_decision(es, _facts(), later, CFG).action == xi.WAIT
    assert drive_decision(es, _facts(), T0 + dt.timedelta(seconds=3600), CFG).action == xi.REDRIVE


def test_off_hours_one_redrive_per_session():
    f = _facts(rth=False, session_id="post:2026-12-15")
    inc = _inc()
    d = drive_decision(inc, f, T0 + dt.timedelta(seconds=5), CFG)  # interval does not apply off-hours
    assert d.action == xi.REDRIVE
    inc = apply_event(inc, IncidentEvent(xi.EV_DRIVE_RECORDED, ny_date=DAY, redrive=True, rth=False, session_id=f["session_id"]), T0, CFG).incident
    inc["state"] = xi.TRIGGERED
    assert drive_decision(inc, f, T0 + dt.timedelta(hours=2), CFG).action == xi.WAIT
    assert drive_decision(inc, _facts(rth=False, session_id="pre:2026-12-16"), T0 + dt.timedelta(hours=2), CFG).action == xi.REDRIVE
    assert drive_decision(inc, _facts(rth=False, session_id=None), T0 + dt.timedelta(hours=2), CFG).action == xi.WAIT


def test_position_closed_and_condition_cleared_decisions():
    for st in xi.OPEN_STATES:
        assert drive_decision(_inc(st), _facts(reasons_true_now=[], broker_qty=0), T0, CFG).action == xi.RESOLVE_POSITION_CLOSED
        assert drive_decision(_inc(st), _facts(reasons_true_now=[], broker_qty=Decimal("-1")), T0, CFG).action == xi.RESOLVE_POSITION_CLOSED
    for bad in (dict(snapshot_connected=False), dict(snapshot_age_seconds=500), dict(snapshot_age_seconds=None), dict(snapshot_connected="yes")):
        assert drive_decision(_inc(), _facts(reasons_true_now=[], broker_qty=0, **bad), T0, CFG).action == xi.WAIT
    assert drive_decision(_inc(), _facts(reasons_true_now=[], broker_qty=None), T0, CFG).action == xi.WAIT
    assert drive_decision(_inc(), _facts(reasons_true_now=[]), T0, CFG).action == xi.RESOLVE_CONDITION_CLEARED
    assert drive_decision(_inc(), _facts(reasons_true_now=[], active_desk_sell=True), T0, CFG).action == xi.WAIT
    assert drive_decision(_inc(xi.ORDER_WORKING), _facts(reasons_true_now=[]), T0, CFG).action == xi.WAIT


# --- property tests (seeded random) --------------------------------------------------------------------------------

EVENT_NAMES = sorted(EVENTS)


def _random_event(rng: random.Random) -> IncidentEvent:
    name = rng.choice(EVENT_NAMES)
    ev = EVENTS[name]
    if name == "DRIVE":
        return IncidentEvent(xi.EV_DRIVE_RECORDED, reasons=(rng.choice(sorted(xi.KNOWN_REASONS)),), ny_date=DAY, rth=True)
    return ev


def _random_outcome_event(rng: random.Random) -> IncidentEvent:
    """Any event except the monitor's own drive records (those only follow a drive_decision in the loop)."""
    return EVENTS[rng.choice([n for n in EVENT_NAMES if n not in ("DRIVE", "REDRIVE")])]


def test_random_sequences_resolved_absorbing_escalated_only_to_resolved():
    rng = random.Random(20261217)
    cfg = {"exit_incidents": {"max_attempts": 3, "max_holds": 2, "max_age_seconds": 7200}}
    for _ in range(1500):
        inc = _inc(rng.choice(sorted(xi.OPEN_STATES)))
        now = T0
        for _step in range(25):
            now += dt.timedelta(seconds=rng.randint(0, 900))
            prev = inc["state"]
            r = apply_event(inc, _random_event(rng), now, cfg)
            assert r.new_state in xi.ALL_STATES
            if prev == xi.RESOLVED:
                assert not r.legal and r.new_state == xi.RESOLVED
            if prev == xi.ESCALATED:
                assert r.new_state in (xi.ESCALATED, xi.RESOLVED)
            if r.new_state == xi.RESOLVED and prev != xi.RESOLVED:
                assert r.resolution in xi.RESOLUTIONS
            if not r.legal:
                assert r.incident["state"] == prev
            inc = r.incident


def _random_facts(rng: random.Random, *, keep: dict | None = None) -> dict:
    f: dict = {}
    pool = {
        "reasons_true_now": [[], ["STOP_LOSS"], ["TIME_STOP", "EOD_EXIT"], None, "TAKE_PROFIT", 7],
        "broker_qty": [10, 0, -3, None, "x", math.nan, Decimal("4")],
        "snapshot_connected": [True, False, None, "1"],
        "snapshot_age_seconds": [0, 5, 119, 121, 10_000, None, -1, math.inf],
        "active_desk_sell": [True, False, None],
        "broker_open_sell": [True, False, None],
        "pending_exit_event": [True, False, None],
        "kill_switch": [True, False, None],
        "drawdown_halt": [True, False, None],
        "lease_held": [True, False, None],
        "rth": [True, False, None],
        "session_id": ["rth:a", "post:a", None, ""],
        "drives_today": [0, 1, 5, 6, 50, None],
        "last_drive_utc": [None, T0.isoformat(), "garbage"],
    }
    for k, choices in pool.items():
        if rng.random() < 0.85:
            f[k] = rng.choice(choices)
    f.update(keep or {})
    return f


def _random_incident(rng: random.Random) -> dict | None:
    if rng.random() < 0.15:
        return None
    inc = _inc(rng.choice(sorted(xi.ALL_STATES)), attempts=rng.randint(0, 9), holds=rng.randint(0, 9))
    inc["drives_by_date"] = {DAY: rng.randint(0, 40)}
    if rng.random() < 0.5:
        inc["next_review_utc"] = (T0 + dt.timedelta(hours=5)).isoformat()
    return inc


def test_new_reason_for_ny_date_always_enqueues():
    rng = random.Random(7)
    for _ in range(4000):
        inc = _random_incident(rng)
        new = rng.choice(sorted(xi.KNOWN_REASONS - {"STOP_LOSS"}))
        facts = _random_facts(rng)
        facts["reasons_true_now"] = ["STOP_LOSS", new]
        facts["ny_date"] = DAY
        cfg = rng.choice([CFG, {"exit_incidents": {"max_research_runs_per_day": 1, "retry_interval_seconds": 10**9}}, None, "garbage"])
        d = drive_decision(inc, facts, T0 + dt.timedelta(seconds=rng.randint(0, 50)), cfg)
        assert d.action == xi.ENQUEUE_NEW_REASON, (inc and inc["state"], facts, d.reason)
        assert new in d.new_reasons
        assert d.open_new_incident == (inc is None or inc["state"] == xi.RESOLVED)


def test_new_reason_without_ny_date_fact_uses_the_utc_derived_date():
    d = drive_decision(_inc(), {"reasons_true_now": ["STOP_LOSS"]}, dt.datetime(2026, 12, 16, 15, 0, tzinfo=UTC), None)
    assert d.action == xi.ENQUEUE_NEW_REASON and d.ny_date == "2026-12-16"


def test_bad_snapshot_never_changes_state():
    rng = random.Random(11)
    for _ in range(3000):
        inc = _random_incident(rng)
        bad = rng.choice(
            [dict(snapshot_connected=False), dict(snapshot_age_seconds=121), dict(snapshot_age_seconds=None), dict(snapshot_connected=None)]
        )
        facts = _random_facts(rng, keep=bad)
        facts["reasons_true_now"] = []  # no new reason: rule 1 is out of the picture
        d = drive_decision(inc, facts, T0 + dt.timedelta(hours=3), CFG)
        assert d.action == xi.WAIT, d
        if inc is not None:
            for name in ("CLOSED", "CLEARED"):
                ev = EVENTS[name]
                bad_ev = IncidentEvent(
                    ev.kind,
                    snapshot_connected=facts.get("snapshot_connected"),
                    snapshot_age_seconds=facts.get("snapshot_age_seconds"),
                    broker_qty=0,
                    sell_active=False,
                    reasons_evaluated=True,
                )
                if xi.snapshot_fresh(bad_ev.snapshot_connected, bad_ev.snapshot_age_seconds, load_config(CFG)):
                    continue
                r = apply_event(inc, bad_ev, T0, CFG)
                assert not r.legal and r.new_state == inc["state"]


CORRUPT = {
    "reasons_true_now": [[], None],
    "broker_qty": [0, None, "x"],
    "snapshot_connected": [False, None],
    "snapshot_age_seconds": [121, None, -1],
    "active_desk_sell": [True, None],
    "broker_open_sell": [True, None],
    "pending_exit_event": [True, None],
    "kill_switch": [True, None],
    "drawdown_halt": [True, None],
    "lease_held": [False, None],
    "rth": [False, None],
    "session_id": [None, ""],
    "drives_today": [6, 99],
    "reasons_evaluated": [False, None],
}


def test_no_redrive_while_sell_active_or_exit_event_pending():
    """Start from facts that allow a re-drive and corrupt 0-2 of them, so every action is actually reached."""
    rng = random.Random(13)
    seen: dict[str, int] = {}
    for _ in range(4000):
        inc = _inc(rng.choice([xi.TRIGGERED, xi.TRIGGERED, xi.HOLD_REASSESS, xi.ESCALATED, xi.UNDER_REVIEW]))
        facts = _facts()
        for key in rng.sample(sorted(CORRUPT), rng.randint(0, 2)):
            facts[key] = rng.choice(CORRUPT[key])
        d = drive_decision(inc, facts, T0 + dt.timedelta(hours=rng.randint(0, 6)), CFG)
        seen[d.action] = seen.get(d.action, 0) + 1
        if d.action == xi.REDRIVE:
            assert facts.get("active_desk_sell") is False
            assert facts.get("broker_open_sell") is False
            assert facts.get("pending_exit_event") is False
            assert facts.get("kill_switch") is False and facts.get("drawdown_halt") is False
            assert facts.get("lease_held") is True
            assert xi.snapshot_fresh(facts.get("snapshot_connected"), facts.get("snapshot_age_seconds"), load_config(CFG))
            assert _int(facts.get("drives_today")) < 6
        if d.action in (xi.RESOLVE_POSITION_CLOSED, xi.RESOLVE_CONDITION_CLEARED, xi.REDRIVE):
            assert xi.snapshot_fresh(facts.get("snapshot_connected"), facts.get("snapshot_age_seconds"), load_config(CFG))
        if d.action == xi.RESOLVE_CONDITION_CLEARED:
            assert facts.get("reasons_evaluated") is True and facts.get("active_desk_sell") is False
    assert seen.get(xi.REDRIVE, 0) >= 100
    assert seen.get(xi.WAIT, 0) >= 100
    assert seen.get(xi.RESOLVE_POSITION_CLOSED, 0) > 0 and seen.get(xi.RESOLVE_CONDITION_CLEARED, 0) > 0


def _int(v) -> int:
    return v if isinstance(v, int) else 0


def test_daily_cap_from_incident_counters_without_drives_today_fact():
    later = T0 + dt.timedelta(seconds=601)
    f = _facts()
    f.pop("drives_today", None)
    cap = xi.DEFAULTS["max_research_runs_per_day"]
    assert drive_decision(_inc(drives_by_date={DAY: cap}), f, later, CFG).action == xi.WAIT
    assert "daily cap" in drive_decision(_inc(drives_by_date={DAY: cap}), f, later, CFG).reason
    assert drive_decision(_inc(drives_by_date={DAY: cap - 1}), f, later, CFG).action == xi.REDRIVE
    # another day's drives do not count against today
    assert drive_decision(_inc(drives_by_date={"2026-12-14": cap}), f, later, CFG).action == xi.REDRIVE


def test_condition_cleared_needs_evaluated_reasons():
    assert drive_decision(_inc(), _facts(reasons_true_now=[], reasons_evaluated=False), T0, CFG).action == xi.WAIT
    f = _facts(reasons_true_now=[])
    del f["reasons_evaluated"]
    assert drive_decision(_inc(), f, T0, CFG).action == xi.WAIT
    ev = IncidentEvent(xi.EV_CONDITION_CLEARED, snapshot_connected=True, snapshot_age_seconds=1, sell_active=False)
    assert not apply_event(_inc(), ev, T0, CFG).legal


def test_caller_loop_redrives_per_ny_date_never_exceed_cap():
    """Simulate the monitor + worker loop, feeding each decision back through apply_event."""
    rng = random.Random(17)
    cap = 4
    cfg = {"exit_incidents": {"max_research_runs_per_day": cap, "retry_interval_seconds": 60, "escalated_retry_seconds": 120, "max_attempts": 3}}
    stats = {"redrive": 0, "cap_wait": 0}
    for _ in range(300):
        inc: dict | None = None
        now = T0
        day_index = 0
        for _poll in range(200):
            now += dt.timedelta(seconds=rng.randint(10, 400))
            if rng.random() < 0.02:
                day_index += 1
            day = (dt.date(2026, 12, 15) + dt.timedelta(days=day_index)).isoformat()
            rth = rng.random() < 0.7
            facts = _facts(
                ny_date=day,
                rth=rth,
                session_id=f"{'rth' if rth else 'post'}:{day}",
                reasons_true_now=rng.choice([["STOP_LOSS"], ["STOP_LOSS"], ["TIME_STOP"], []]),
                active_desk_sell=rng.random() < 0.2,
                broker_open_sell=rng.random() < 0.1,
                pending_exit_event=rng.random() < 0.2,
                broker_qty=0 if rng.random() < 0.01 else 10,
            )
            d = drive_decision(inc, facts, now, cfg)
            if d.action == xi.REDRIVE:
                assert not facts["active_desk_sell"] and not facts["pending_exit_event"] and not facts["broker_open_sell"]
            if d.action == xi.ENQUEUE_NEW_REASON:
                if d.open_new_incident:
                    inc = new_incident(
                        incident_id="i", symbol="SOXL", epoch_id="ep:SOXL:1", now_utc=now, inherit_reasons_by_date=d.inherit_reasons_by_date
                    )
                inc = apply_event(
                    inc,
                    IncidentEvent(xi.EV_DRIVE_RECORDED, reasons=d.new_reasons, ny_date=d.ny_date, rth=rth, session_id=facts["session_id"]),
                    now,
                    cfg,
                ).incident
            elif d.action == xi.REDRIVE:
                r = apply_event(
                    inc, IncidentEvent(xi.EV_DRIVE_RECORDED, ny_date=d.ny_date, redrive=True, rth=rth, session_id=facts["session_id"]), now, cfg
                )
                assert r.legal
                inc = r.incident
            elif d.action == xi.RESOLVE_POSITION_CLOSED:
                inc = apply_event(
                    inc, IncidentEvent(xi.EV_POSITION_CLOSED, snapshot_connected=True, snapshot_age_seconds=5, broker_qty=0), now, cfg
                ).incident
            elif d.action == xi.RESOLVE_CONDITION_CLEARED:
                inc = apply_event(
                    inc,
                    IncidentEvent(
                        xi.EV_CONDITION_CLEARED, snapshot_connected=True, snapshot_age_seconds=5, sell_active=False, reasons_evaluated=True
                    ),
                    now,
                    cfg,
                ).incident
            if inc is not None and inc["state"] in xi.OPEN_STATES and rng.random() < 0.5:
                inc = apply_event(inc, _random_outcome_event(rng), now, cfg).incident
            if d.action == xi.REDRIVE:
                stats["redrive"] += 1
            if d.action == xi.WAIT and "daily cap" in d.reason:
                stats["cap_wait"] += 1
            if inc is not None:
                for n in inc.get("redrives_by_date", {}).values():
                    assert n <= cap
    assert stats["redrive"] > 0 and stats["cap_wait"] > 0, stats
