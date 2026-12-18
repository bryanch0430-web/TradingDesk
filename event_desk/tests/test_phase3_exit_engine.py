"""Phase 3 integration step 1: schema v3, the exit incident engine in the exit monitor and the worker.

Offline only: tmp SQLite, a fake clock, fake market data, fake research and a fake IB gateway (no network)."""

from __future__ import annotations

import datetime as dt
import json
import logging
import sqlite3
from decimal import Decimal
from types import SimpleNamespace

import pytest

from event_desk import exit_incident as xi
from event_desk import exits, ibkr, positions, settings, worker
from event_desk import store as store_mod
from event_desk.tests import test_phase1_lease_gate as lg

UTC = dt.timezone.utc
D = Decimal
MON = dt.datetime(2026, 12, 7, 15, 0, tzinfo=UTC)  # Monday 10:00 New York, regular session
GOOD = {"kill_switch": False, "drawdown_halt": False, "lease_held": True}
SYM = "SOXL"


# ---------------------------------------------------------------- helpers


def _cfg(**incident) -> dict:
    cfg = settings.load()
    cfg["profitability"]["eod_exit_minutes_before_close"] = 0  # EOD_EXIT parity is covered by test_eod_exit.py
    cfg["profitability"]["default_take_profit_pct"] = 12.0
    cfg["exit_incidents"] = dict(incident)
    return cfg


def _snap(now, *, qty="10", avg="100", status="CONNECTED", age_s=5, open_orders=None, source="ibkr_paper", positions=None) -> dict:
    pos = [{"symbol": SYM, "quantity": qty, "avg_cost": avg, "sec_type": "STK"}] if positions is None else positions
    return {
        "source": source,
        "taken_utc": (now - dt.timedelta(seconds=age_s)).isoformat(),
        "connection_status": status,
        "values": {"NetLiquidation": "100000", "AvailableFunds": "50000"},
        "positions": pos,
        "open_orders": open_orders or [],
    }


def _flat_pair(st, now, **kw) -> dict:
    """Store two CONNECTED snapshots in a row that show nothing held (taken 15 s and 5 s before `now`): the corroboration
    a runtime POSITION_CLOSED / epoch close needs. Returns the newer one."""
    st.save_holdings_snapshot(_snap(now, positions=[], age_s=15, **kw))
    newer = _snap(now, positions=[], **kw)
    st.save_holdings_snapshot(newer)
    return newer


class _MD:
    """No live quote; the mark is the latest daily close held in `price`."""

    def __init__(self, price="100"):
        self.price = D(price)

    def get_quote(self, *a, **k):
        return SimpleNamespace(available=False, is_delayed=True, bid=None)

    def get_daily_bars(self, sym, as_of_date=None):
        return [SimpleNamespace(c=self.price, d=as_of_date)]


ENTRY = {
    "order_ref": "desk:e1:SOXL:BUY",
    "research_id": "e1",
    "entry_utc": "2026-12-07T14:35:00+00:00",
    "entry_price": "100",
    "stop_pct": 5.0,
    "holding_days": 2,
    "playbook": None,
}


@pytest.fixture
def entry(monkeypatch):
    holder = {"entry": dict(ENTRY)}
    monkeypatch.setattr(exits, "_latest_entry_for_symbol", lambda store, sym: dict(holder["entry"]) if sym == SYM else None)
    return holder


def _poll(st, md, cfg, now, *, snap=None, guards=GOOD) -> list[dict]:
    return exits.check_position_exits(
        holdings_snapshot=snap if snap is not None else _snap(now), store=st, market_data=md, cfg=cfg, now_utc=now, guards=guards
    )


def _rule1(res) -> set[str]:
    return {e["reason_code"] for e in res if not e.get("redrive")}


def _redrives(res) -> list[dict]:
    return [e for e in res if e.get("redrive")]


def _incident(st) -> dict:
    incs = st.list_exit_incidents(symbol=SYM)
    assert incs, "no incident"
    return incs[0]


def _finish_events(st, now):
    for ev in st.list_events_by_type("POSITION_EXIT"):
        if ev["status"] in ("PENDING", "PROCESSING"):
            st.mark_event_status(ev["event_id"], "DONE", now)


def _apply(st, kind, now, cfg, **kw):
    return st.apply_exit_incident_event(_incident(st)["incident_id"], xi.IncidentEvent(kind, **kw), now, exits.incident_config(cfg))


def _rth_polls(day: dt.date, every_min=10):
    t = dt.datetime.combine(day, dt.time(14, 40), UTC)
    end = dt.datetime.combine(day, dt.time(20, 50), UTC)
    while t <= end:
        yield t
        t += dt.timedelta(minutes=every_min)


# ---------------------------------------------------------------- parity with cee5a6b (rule 1)

PRICES = [D(x) for x in ("100", "94", "96", "113", "108", "101", "99", "120", "113", "90", "100", "97", "112.5", "104")]


def _oracle_reasons(price: D, peak: D, ny_date: dt.date) -> set[str]:
    """The trigger rules of cee5a6b for ENTRY (cost 100, stop 5 %, take profit 12 %, 2 trading days held from Monday)."""
    out = set()
    if price <= D("95"):
        out.add("STOP_LOSS")
    elif peak > D("100") and price <= peak * D("0.95"):
        out.add("TRAILING_STOP")
    if price >= D("112"):
        out.add("TAKE_PROFIT")
    if ny_date >= dt.date(2026, 12, 9):  # Monday entry, 2 trading days elapsed on Wednesday
        out.add("TIME_STOP")
    return out


@pytest.mark.parametrize("variant", ["good", "kill_switch", "no_lease", "broker_sell_open", "daily_cap_1", "escalated", "disconnected"])
def test_parity_every_first_time_reason_is_enqueued_on_the_same_poll(tmp_path, entry, variant):
    cfg = _cfg(max_research_runs_per_day=1) if variant == "daily_cap_1" else _cfg(max_age_seconds=1) if variant == "escalated" else _cfg()
    guards = {**GOOD, "kill_switch": True} if variant == "kill_switch" else None if variant == "no_lease" else GOOD
    md = _MD()
    seen: set[tuple[str, str]] = set()
    peak = D("100")
    i = 0
    redrive_count = 0
    with store_mod.DeskStore(tmp_path / "p.db") as st:
        for day in (dt.date(2026, 12, 7), dt.date(2026, 12, 8), dt.date(2026, 12, 9)):
            for now in _rth_polls(day):
                md.price = PRICES[i % len(PRICES)]
                i += 1
                peak = max(peak, md.price)
                expected = {r for r in _oracle_reasons(md.price, peak, day) if (r, day.isoformat()) not in seen}
                seen |= {(r, day.isoformat()) for r in expected}
                snap = _snap(
                    now,
                    open_orders=[{"symbol": SYM, "action": "SELL", "quantity": "10"}] if variant == "broker_sell_open" else None,
                    status="DISCONNECTED" if variant == "disconnected" else "CONNECTED",
                )
                res = _poll(st, md, cfg, now, snap=snap, guards=guards)
                assert _rule1(res) == expected, (variant, now, md.price)
                redrive_count += len(_redrives(res))
                _finish_events(st, now)  # the worker processed them; the incident is left as the monitor sees it
        if variant in ("kill_switch", "no_lease", "broker_sell_open", "disconnected"):
            assert redrive_count == 0
        if variant == "escalated":
            assert _incident(st)["state"] in (xi.ESCALATED, xi.RESOLVED)
    assert seen  # the price path exercised the triggers


def test_parity_rule1_dedupes_against_daily_events_stored_before_v3(tmp_path, entry):
    md = _MD("94")
    with store_mod.DeskStore(tmp_path / "l.db") as st:
        ins, ev_id = st.ingest_exit_event(
            symbol=SYM, reason_code="STOP_LOSS", detail="old", payload={"symbol": SYM}, now_utc=MON, market_session="RTH"
        )
        assert ins and ev_id == "ev_exit_SOXL_STOP_LOSS_2026-12-07"
        assert _poll(st, md, _cfg(), MON + dt.timedelta(minutes=1)) == []  # already enqueued today by the old code
        assert _incident(st)["reasons_by_date"] == {"2026-12-07": ["STOP_LOSS"]}
        assert len(st.list_events_by_type("POSITION_EXIT")) == 1


def test_a_failing_incident_store_falls_back_to_the_daily_enqueue(tmp_path, entry, monkeypatch):
    md = _MD("94")
    with store_mod.DeskStore(tmp_path / "f.db") as st:
        monkeypatch.setattr(st, "record_exit_drive", lambda **_k: (_ for _ in ()).throw(sqlite3.OperationalError("locked")))
        res = _poll(st, md, _cfg(), MON)
        assert _rule1(res) == {"STOP_LOSS"} and st.get_event("ev_exit_SOXL_STOP_LOSS_2026-12-07") is not None


# ---------------------------------------------------------------- re-drives (rule 2)


def test_refused_exit_is_redriven_after_the_interval_and_not_before(tmp_path, entry):
    cfg = _cfg(retry_interval_seconds=600)
    md = _MD("94")
    with store_mod.DeskStore(tmp_path / "r.db") as st:
        assert _rule1(_poll(st, md, cfg, MON)) == {"STOP_LOSS"}
        ev = st.get_event("ev_exit_SOXL_STOP_LOSS_2026-12-07")
        assert ev["payload"]["incident_id"] == _incident(st)["incident_id"]
        _apply(st, xi.EV_CLAIMED, MON, cfg)
        res = _apply(st, xi.EV_ATTEMPT_FAILED, MON + dt.timedelta(minutes=1), cfg, cause=xi.CAUSE_RISK_REJECTED)
        assert res.new_state == xi.TRIGGERED and res.attempts == 1
        _finish_events(st, MON)
        assert _poll(st, md, cfg, MON + dt.timedelta(minutes=9)) == []
        out = _poll(st, md, cfg, MON + dt.timedelta(minutes=10, seconds=1))
        assert len(_redrives(out)) == 1 and out[0]["reason_code"] == "STOP_LOSS"
        inc = _incident(st)
        rd = st.get_event(out[0]["event_id"])
        assert rd["dedupe_key"] == f"exit:SOXL:{inc['incident_id']}:2" and rd["status"] == "PENDING"
        assert rd["payload"]["redrive"] is True and rd["payload"]["quantity"] == "10"


def test_blocked_sell_order_is_redriven_after_the_interval(tmp_path, entry):
    cfg = _cfg(retry_interval_seconds=600)
    md = _MD("94")
    clock = lg._Clock(MON)
    with store_mod.DeskStore(tmp_path / "b.db") as st:
        w = _worker(st, cfg, clock, tmp_path)
        _poll(st, md, cfg, MON)
        ev = st.claim_next_pending_event(MON)
        w._exit_incident_claimed(ev)
        ref = "desk:rs:SOXL:SELL"
        _sell_row(st, ref, created=MON)
        w._exit_incident_outcome(ev, {"status": "OK", "decisions": []}, {"orders": [{"order_ref": ref}]}, _snap(MON), {})
        assert _incident(st)["state"] == xi.ORDER_WORKING and _incident(st)["last_order_ref"] == ref
        st.update_order_state(ref, status="BLOCKED", completed_utc=MON, messages=["refused"])
        st.mark_event_status(ev["event_id"], "DONE", MON)
        clock.now = MON + dt.timedelta(minutes=1)
        w.sync_exit_incidents(_snap(clock.now))
        inc = _incident(st)
        assert inc["state"] == xi.TRIGGERED and inc["attempts"] == 1
        assert _poll(st, md, cfg, MON + dt.timedelta(minutes=5)) == []
        assert len(_redrives(_poll(st, md, cfg, MON + dt.timedelta(minutes=11)))) == 1


def test_no_redrive_while_a_sell_is_active_or_an_exit_event_is_pending(tmp_path, entry):
    cfg = _cfg(retry_interval_seconds=60)
    md = _MD("94")
    with store_mod.DeskStore(tmp_path / "a.db") as st:
        _poll(st, md, cfg, MON)
        later = MON + dt.timedelta(minutes=30)
        assert _poll(st, md, cfg, later) == []  # the rule-1 event is still PENDING
        _finish_events(st, later)
        _sell_row(st, "desk:act:SOXL:SELL", created=later)  # PENDING_SEND counts as an active desk SELL
        assert _poll(st, md, cfg, later + dt.timedelta(minutes=1)) == []
        st.update_order_state("desk:act:SOXL:SELL", status="BLOCKED", completed_utc=later, messages=["x"])
        snap = _snap(later, open_orders=[{"symbol": SYM, "action": "SELL", "quantity": "10"}])
        assert _poll(st, md, cfg, later + dt.timedelta(minutes=2), snap=snap) == []  # broker lists an open SELL
        assert len(_redrives(_poll(st, md, cfg, later + dt.timedelta(minutes=3)))) == 1


@pytest.mark.parametrize(
    "case",
    [
        "kill_switch",
        "drawdown",
        "disconnected",
        "stale",
        "no_lease",
    ],
)
def test_guards_stop_redrives(tmp_path, entry, case):
    cfg = _cfg(retry_interval_seconds=60)
    md = _MD("94")
    with store_mod.DeskStore(tmp_path / "g.db") as st:
        _poll(st, md, cfg, MON)
        _finish_events(st, MON)
        later = MON + dt.timedelta(minutes=30)
        guards = dict(GOOD)
        snap = _snap(later)
        if case == "kill_switch":
            guards["kill_switch"] = True
        elif case == "drawdown":
            guards["drawdown_halt"] = True
        elif case == "disconnected":
            snap = _snap(later, status="DISCONNECTED")
        elif case == "stale":
            snap = _snap(later, age_s=600)
        else:
            guards = {**GOOD, "lease_held": False}
        assert _poll(st, md, cfg, later, snap=snap, guards=guards) == []
        assert _incident(st)["drive_seq"] == 1
        assert len(_redrives(_poll(st, md, cfg, later + dt.timedelta(minutes=1)))) == 1  # the bound lifted: re-driven


@pytest.mark.parametrize("cause_case", ["kill_switch", "drawdown", "disconnected"])
def test_failed_attempt_caused_by_a_guard_is_not_counted(tmp_path, entry, cause_case):
    cfg = _cfg()
    clock = lg._Clock(MON)
    with store_mod.DeskStore(tmp_path / "c.db") as st:
        w = _worker(st, cfg, clock, tmp_path)
        _poll(st, _MD("94"), cfg, MON)
        ev = st.claim_next_pending_event(MON)
        w._exit_incident_claimed(ev)
        snap = _snap(MON)
        if cause_case == "kill_switch":
            (tmp_path / "STOP_ORDERS").write_text("stop", encoding="utf-8")
        elif cause_case == "drawdown":
            (tmp_path / "baseline.json").write_text(json.dumps({"net_liquidation": "200000"}), encoding="utf-8")
        else:
            snap = _snap(MON, status="DISCONNECTED")
        research = {"status": "OK", "decisions": [{"symbol": SYM, "action": "SELL"}]}
        w._exit_incident_outcome(ev, research, {"orders": []}, snap, {})
        inc = _incident(st)
        assert inc["state"] == xi.TRIGGERED and inc["attempts"] == 0
    with store_mod.DeskStore(tmp_path / "c2.db") as st:  # the same rejection without a guard counts
        w = _worker(st, cfg, clock, tmp_path / "x")
        _poll(st, _MD("94"), cfg, MON)
        ev = st.claim_next_pending_event(MON)
        w._exit_incident_claimed(ev)
        w._exit_incident_outcome(ev, {"status": "OK", "decisions": [{"symbol": SYM, "action": "SELL"}]}, {"orders": []}, _snap(MON), {})
        assert _incident(st)["attempts"] == 1


def test_daily_cap_counts_first_time_drives_and_resets_next_ny_date(tmp_path, entry):
    cfg = _cfg(max_research_runs_per_day=2, retry_interval_seconds=60)
    md = _MD("94")
    with store_mod.DeskStore(tmp_path / "d.db") as st:
        drives = 0
        for k in range(12):
            res = _poll(st, md, cfg, MON + dt.timedelta(minutes=2 * k))
            drives += len(res)
            _finish_events(st, MON)
        assert drives == 2  # one rule-1 + one re-drive, then the cap
        md.price = D("113")  # a new reason is never held back by the cap
        assert _rule1(_poll(st, md, cfg, MON + dt.timedelta(minutes=40))) == {"TAKE_PROFIT"}
        md.price = D("94")
        _finish_events(st, MON)
        tue = MON + dt.timedelta(days=1)
        assert _rule1(_poll(st, md, cfg, tue)) == {"STOP_LOSS"}  # next NY date: first time again


def test_outside_rth_at_most_one_redrive_per_session(tmp_path, entry):
    cfg = _cfg(retry_interval_seconds=60)
    md = _MD("94")
    after = dt.datetime(2026, 12, 7, 21, 30, tzinfo=UTC)  # 16:30 New York, after hours
    with store_mod.DeskStore(tmp_path / "o.db") as st:
        assert _rule1(_poll(st, md, cfg, after)) == {"STOP_LOSS"}
        _finish_events(st, after)
        got = []
        for k in range(1, 8):
            got += _redrives(_poll(st, md, cfg, after + dt.timedelta(minutes=15 * k)))
            _finish_events(st, after)
        assert len(got) == 1
        closed = dt.datetime(2026, 12, 8, 2, 0, tzinfo=UTC)  # 21:00 New York: the overnight session
        assert len(_redrives(_poll(st, md, cfg, closed))) == 1


def test_hold_reassess_review_and_escalation_after_max_holds(tmp_path, entry):
    cfg = _cfg(hold_review_seconds=1800, max_holds=2, retry_interval_seconds=60, escalated_retry_seconds=3600)
    md = _MD("94")
    clock = lg._Clock(MON)
    with store_mod.DeskStore(tmp_path / "h.db") as st:
        w = _worker(st, cfg, clock, tmp_path)
        _poll(st, md, cfg, MON)
        for n in (1, 2):
            ev = st.claim_next_pending_event(clock.now)
            w._exit_incident_claimed(ev)
            w._exit_incident_outcome(ev, {"status": "OK", "decisions": [{"symbol": SYM, "action": "HOLD"}]}, {"orders": []}, _snap(clock.now), {})
            st.mark_event_status(ev["event_id"], "DONE", clock.now)
            inc = _incident(st)
            if n == 1:
                assert inc["state"] == xi.HOLD_REASSESS and inc["holds"] == 1
                assert _poll(st, md, cfg, clock.now + dt.timedelta(minutes=29)) == []  # before next_review_utc
                clock.now = clock.now + dt.timedelta(minutes=31)
                assert len(_redrives(_poll(st, md, cfg, clock.now))) == 1
                assert _incident(st)["state"] == xi.TRIGGERED
            else:
                assert inc["state"] == xi.ESCALATED and inc["holds"] == 2


def test_attempts_escalate_and_escalated_is_still_redriven_at_the_slow_cadence(tmp_path, entry):
    cfg = _cfg(max_attempts=1, retry_interval_seconds=60, escalated_retry_seconds=3600)
    md = _MD("94")
    with store_mod.DeskStore(tmp_path / "e.db") as st:
        _poll(st, md, cfg, MON)
        _apply(st, xi.EV_CLAIMED, MON, cfg)
        assert _apply(st, xi.EV_ATTEMPT_FAILED, MON, cfg, cause=xi.CAUSE_RISK_REJECTED).new_state == xi.ESCALATED
        _finish_events(st, MON)
        assert _poll(st, md, cfg, MON + dt.timedelta(minutes=30)) == []  # slow cadence not elapsed
        out = _poll(st, md, cfg, MON + dt.timedelta(minutes=61))
        assert len(_redrives(out)) == 1 and _incident(st)["state"] == xi.ESCALATED
        assert st.buy_blocking_incident(SYM) is not None  # ESCALATED keeps blocking BUYs


@pytest.mark.parametrize("state", [xi.TRIGGERED, xi.UNDER_REVIEW, xi.ORDER_WORKING, xi.HOLD_REASSESS, xi.ESCALATED])
def test_manual_close_in_tws_resolves_from_any_state(tmp_path, entry, state):
    cfg = _cfg(max_attempts=1)
    with store_mod.DeskStore(tmp_path / "m.db") as st:
        _poll(st, _MD("94"), cfg, MON)
        if state != xi.TRIGGERED:
            _apply(st, xi.EV_CLAIMED, MON, cfg)
        if state == xi.ORDER_WORKING:
            _apply(st, xi.EV_SELL_ORDER_CREATED, MON, cfg)
        elif state == xi.HOLD_REASSESS:
            _apply(st, xi.EV_RESEARCH_HOLD, MON, cfg)
        elif state == xi.ESCALATED:
            _apply(st, xi.EV_ATTEMPT_FAILED, MON, cfg, cause=xi.CAUSE_RISK_REJECTED)
        assert _incident(st)["state"] == state
        later = MON + dt.timedelta(minutes=5)
        flat = dict(positions=[])
        # disconnected, stale or not-ibkr snapshots resolve nothing
        for bad in (_snap(later, status="DISCONNECTED", **flat), _snap(later, age_s=121, **flat), _snap(later, source="unavailable", **flat)):
            _poll(st, _MD("94"), cfg, later, snap=bad)
            assert _incident(st)["state"] == state
        _poll(st, _MD("94"), cfg, later, snap=_flat_pair(st, later))  # two flat snapshots in a row (corroborated)
        inc = _incident(st)
        assert inc["state"] == xi.RESOLVED and inc["resolution"] == xi.POSITION_CLOSED
        assert st.buy_blocking_incident(SYM) is None


def test_recovered_stop_resolves_condition_cleared(tmp_path, entry):
    cfg = _cfg(retry_interval_seconds=60)
    md = _MD("94")
    with store_mod.DeskStore(tmp_path / "cc.db") as st:
        _poll(st, md, cfg, MON)
        _finish_events(st, MON)
        md.price = D("99")
        assert _poll(st, md, cfg, MON + dt.timedelta(minutes=5)) == []
        inc = _incident(st)
        assert inc["state"] == xi.RESOLVED and inc["resolution"] == xi.CONDITION_CLEARED
        md.price = D("94")  # the same reason the same day stays deduped, as before
        assert _poll(st, md, cfg, MON + dt.timedelta(minutes=10)) == []


def test_orphaned_processing_exit_event_goes_back_to_triggered(tmp_path, entry):
    cfg = _cfg()
    clock = lg._Clock(MON)
    with store_mod.DeskStore(tmp_path / "or.db") as st:
        _poll(st, _MD("94"), cfg, MON)
        ev = st.claim_next_pending_event(MON, worker_instance_id="old", lease_generation=0)
        w = _worker(st, cfg, clock, tmp_path)
        w._exit_incident_claimed(ev)
        assert _incident(st)["state"] == xi.UNDER_REVIEW
        res = st.recover_stale_running_runs(MON, stale_seconds=300, active_lease_generation=w.current_lease_generation())
        assert res["failed_exit_event_ids"] == [ev["event_id"]]
        w._orphaned_exit_incidents(res)
        inc = _incident(st)
        assert inc["state"] == xi.TRIGGERED and inc["attempts"] == 0


def test_process_event_exception_sends_the_incident_back_to_triggered(tmp_path, entry, monkeypatch):
    cfg = _cfg()
    clock = lg._Clock(MON)
    with store_mod.DeskStore(tmp_path / "pe.db") as st:
        w = _worker(st, cfg, clock, tmp_path)
        _poll(st, _MD("94"), cfg, MON)
        ev = st.claim_next_pending_event(MON)
        monkeypatch.setattr(worker.agent, "run_research", lambda **_k: (_ for _ in ()).throw(RuntimeError("llm down")))
        with pytest.raises(RuntimeError):
            w.process_event(ev)
        inc = _incident(st)
        assert inc["state"] == xi.TRIGGERED and inc["attempts"] == 1


def test_exit_monitor_poll_that_raises_does_not_stop_the_worker(tmp_path, monkeypatch):
    cfg = _cfg()
    clock = lg._Clock(MON)
    with store_mod.DeskStore(tmp_path / "x.db") as st:
        st.save_holdings_snapshot(_snap(MON))
        w = _worker(st, cfg, clock, tmp_path)
        calls = {"n": 0}

        def boom(**_k):
            calls["n"] += 1
            raise ValueError("bad bar")

        monkeypatch.setattr(worker.exits, "check_position_exits", boom)
        assert w.check_exits_once() == [] and w.check_exits_once() == []
        assert w.exit_poll_failures == 2 and calls["n"] == 2
        health = st.get_exit_monitor_health()
        assert health["ok"] is False and health["consecutive_failures"] == 2 and "bad bar" in health["last_error"]
        view = exits.incident_view(st, cfg, _snap(MON))
        assert view["monitor_health"]["consecutive_failures"] == 2
        monkeypatch.setattr(worker.exits, "check_position_exits", lambda **_k: [])
        w.check_exits_once()
        assert w.exit_poll_failures == 0 and st.get_exit_monitor_health()["ok"] is True


def test_incident_view_lists_unmonitored_held_positions_read_only(tmp_path, entry):
    cfg = _cfg()
    with store_mod.DeskStore(tmp_path / "v.db") as st:
        snap = _snap(MON, positions=[{"symbol": SYM, "quantity": "10", "sec_type": "STK"}, {"symbol": "AAPL", "quantity": "3", "sec_type": "STK"}])
        _poll(st, _MD("94"), cfg, MON, snap=snap)
        assert st.list_exit_incidents(symbol="AAPL") == []  # never watched, never an incident
        view = exits.incident_view(st, cfg, snap)
        assert view["unmonitored_positions"] == [{"symbol": "AAPL", "quantity": "3"}]
        assert view["open_count"] == 1 and view["incidents"][0]["symbol"] == SYM
        assert "avg_cost" not in json.dumps(view)


# ---------------------------------------------------------------- epochs, lots, migration


def _buy_row(st, ref, *, created, sym=SYM):
    lg._create_pending(st, ref, created=created, sym=sym)
    assert st.update_order_state(ref, status="SUBMITTED", sent_utc=created)


def _sell_row(st, ref, *, created, sym=SYM):
    lg._create_pending(st, ref, created=created, sym=sym)
    st._conn.execute("UPDATE orders SET action = 'SELL' WHERE order_ref = ?", (ref,))


def _fill(st, ref, fid, qty, px, at):
    assert st.record_fill(fill_id=fid, order_ref=ref, filled_qty=qty, fill_price=px, fill_utc=at)


def test_no_entry_when_the_phase2_rule_finds_none_even_with_an_open_lot(tmp_path, monkeypatch):
    # the held lot's own BUY ended CANCELLED after a partial fill and 25 newer BUY rows never reached the broker
    # (PENDING_SEND): the Phase 2 rule finds no entry and, unchanged from Phase 2, there is none (default stop)
    t0 = MON - dt.timedelta(days=3)
    with store_mod.DeskStore(tmp_path / "lots.db") as st:
        decisions = {
            "res_desk:old:SOXL:BUY": [{"symbol": SYM, "action": "BUY", "stop_pct": 7, "holding_days": 3, "playbook": "pb"}],
        }
        monkeypatch.setattr(st, "get_research_detail", lambda rid: {"decisions": decisions.get(rid, [])})
        _buy_row(st, "desk:old:SOXL:BUY", created=t0)
        _fill(st, "desk:old:SOXL:BUY", "f1", 4, "40", t0 + dt.timedelta(minutes=1))
        st.update_order_state("desk:old:SOXL:BUY", status="CANCEL_REQUESTED", cancel_requested_utc=t0)
        st.update_order_state("desk:old:SOXL:BUY", status="CANCELLED", completed_utc=t0 + dt.timedelta(minutes=2))
        for k in range(25):  # more than the Phase 2 20-order window of newer rows, none in an entry status
            lg._create_pending(st, f"desk:n{k}:SOXL:BUY", created=t0 + dt.timedelta(hours=1, minutes=k))
        assert positions.newest_open_lot(st.position_lots(), SYM)["order_ref"] == "desk:old:SOXL:BUY"  # display view only
        assert exits._latest_entry_for_symbol(st, SYM) is None
        plan = exits.position_plan(symbol=SYM, avg_cost="40", store=st, cfg=_cfg(), now_utc=MON)
        assert plan.get("entry_research_id") is None and plan["stop_source"] == "default"


def test_epochs_follow_fills_and_fresh_snapshots_only(tmp_path):
    t0 = MON - dt.timedelta(hours=3)
    with store_mod.DeskStore(tmp_path / "ep.db") as st:
        _buy_row(st, "desk:b1:SOXL:BUY", created=t0)
        _fill(st, "desk:b1:SOXL:BUY", "fb1", 10, "40", t0 + dt.timedelta(minutes=1))
        st.sync_epochs_from_fills(MON)
        assert st.current_epoch_token(SYM) == "ep:SOXL:1"
        later = MON + dt.timedelta(minutes=5)
        flat = _snap(later, positions=[])
        st.sync_epochs_from_snapshot(_snap(later, positions=[], status="DISCONNECTED"), later, max_age_seconds=120)
        st.sync_epochs_from_snapshot(_snap(later, positions=[], age_s=500), later, max_age_seconds=120)
        assert st.current_epoch_token(SYM) == "ep:SOXL:1"
        st.save_holdings_snapshot(_snap(later, positions=[], age_s=15))  # manual close in TWS: two flat snapshots in a row
        st.save_holdings_snapshot(flat)
        st.sync_epochs_from_snapshot(flat, later, max_age_seconds=120)
        assert st.current_epoch_token(SYM) == "flat:SOXL:1"
        st.sync_epochs_from_fills(later)
        assert st.current_epoch_token(SYM) == "flat:SOXL:1"  # an old fill transition never reopens it
        st.sync_epochs_from_snapshot(_snap(later + dt.timedelta(minutes=1), qty="5"), later + dt.timedelta(minutes=1), max_age_seconds=120)
        assert st.current_epoch_token(SYM) == "ep:SOXL:2"
        assert st.list_position_epochs(SYM)[1]["source"] == "broker_snapshot"


def test_v2_database_migrates_epochs_from_fills_without_incidents_and_reopen_changes_nothing(tmp_path):
    path = tmp_path / "v2.db"
    t0 = MON - dt.timedelta(days=2)
    with store_mod.DeskStore(path) as st:
        _buy_row(st, "desk:b1:SOXL:BUY", created=t0)
        _fill(st, "desk:b1:SOXL:BUY", "fb1", 10, "40", t0 + dt.timedelta(minutes=1))
        _sell_row(st, "desk:s1:SOXL:SELL", created=t0 + dt.timedelta(hours=1))
        st.update_order_state("desk:s1:SOXL:SELL", status="SUBMITTED")
        _fill(st, "desk:s1:SOXL:SELL", "fs1", 10, "41", t0 + dt.timedelta(hours=1, minutes=1))
        _buy_row(st, "desk:b2:SOXL:BUY", created=t0 + dt.timedelta(hours=2))
        _fill(st, "desk:b2:SOXL:BUY", "fb2", 5, "42", t0 + dt.timedelta(hours=2, minutes=1))
    conn = sqlite3.connect(path)
    conn.execute("DROP TABLE position_epochs")
    conn.execute("DROP TABLE position_exit_incidents")
    conn.execute("PRAGMA user_version = 2")
    conn.commit()
    conn.close()
    with store_mod.DeskStore(path) as st:
        assert int(st._conn.execute("PRAGMA user_version").fetchone()[0]) == 4
        assert st.pre_migration_backup is not None
        eps = st.list_position_epochs(SYM)
        assert [(e["epoch_id"], e["closed_utc"] is not None, e["source"]) for e in eps] == [
            ("ep:SOXL:1", True, "desk_fills"),
            ("ep:SOXL:2", False, "desk_fills"),
        ]
        assert st.list_exit_incidents() == []
        dump1 = [tuple(r) for r in st._conn.execute("SELECT * FROM position_epochs ORDER BY symbol, n")]
    with store_mod.DeskStore(path) as st:
        assert st.pre_migration_backup is None
        assert [tuple(r) for r in st._conn.execute("SELECT * FROM position_epochs ORDER BY symbol, n")] == dump1
        assert st.list_exit_incidents() == []


def test_successor_incident_in_the_same_epoch_keeps_the_daily_dedupe_and_a_new_epoch_gets_its_own(tmp_path, entry):
    cfg = _cfg(retry_interval_seconds=60)
    md = _MD("94")
    with store_mod.DeskStore(tmp_path / "s.db") as st:
        _poll(st, md, cfg, MON)
        first = _incident(st)
        _finish_events(st, MON)
        md.price = D("99")
        _poll(st, md, cfg, MON + dt.timedelta(minutes=1))  # recovered: CONDITION_CLEARED
        assert st.get_exit_incident(first["incident_id"])["state"] == xi.RESOLVED
        md.price = D("113")
        assert _rule1(_poll(st, md, cfg, MON + dt.timedelta(minutes=2))) == {"TAKE_PROFIT"}
        incs = st.list_exit_incidents(symbol=SYM)
        assert len(incs) == 2 and incs[0]["state"] == xi.TRIGGERED and incs[0]["epoch_id"] == first["epoch_id"]
        assert incs[0]["reasons_by_date"]["2026-12-07"] == ["STOP_LOSS", "TAKE_PROFIT"]
        # manual close, then a new position: a new epoch, whose first STOP_LOSS today is enqueued again
        _poll(st, md, cfg, MON + dt.timedelta(minutes=3), snap=_flat_pair(st, MON + dt.timedelta(minutes=3)))
        md.price = D("94")
        out = _poll(st, md, cfg, MON + dt.timedelta(minutes=4))
        assert _rule1(out) == {"STOP_LOSS"} and st.current_epoch_token(SYM) == "ep:SOXL:2"
        assert st.get_event(out[0]["event_id"])["payload"]["epoch_id"] == "ep:SOXL:2"


# ---------------------------------------------------------------- end to end


def _worker(st, cfg, clock, tmp_path, executor=None):
    w = worker.DeskWorker(
        cfg=cfg,
        store=st,
        market_data=_MD("94"),
        executor=executor,
        llm_caller=lambda *_a, **_k: {"text": "{}", "models": ["m"]},
        clock=clock,
        kill_switch_path=tmp_path / "STOP_ORDERS",
        baseline_path=tmp_path / "baseline.json",
        lease_ttl_seconds=10**7,
    )
    w.acquire_lease()
    return w


def test_end_to_end_monitor_research_risk_submit_fill_resolved(tmp_path, monkeypatch):
    cfg = lg._cfg()
    cfg["profitability"]["eod_exit_minutes_before_close"] = 0
    cfg["exit_incidents"] = {}
    clock = lg._Clock(MON)
    holder: dict = {}
    with store_mod.DeskStore(tmp_path / "e2e.db") as st:
        _buy_row(st, "desk:rb:SOXL:BUY", created=MON - dt.timedelta(hours=2))
        _fill(st, "desk:rb:SOXL:BUY", "fb1", 10, "45", MON - dt.timedelta(hours=2) + dt.timedelta(minutes=1))

        def snap_now(qty):
            s = lg._snap(clock())
            s["positions"] = [{"symbol": SYM, "quantity": qty, "avg_cost": "45", "sec_type": "STK"}] if qty else []
            return s

        holder["snap"] = snap_now("10")

        class _Ex(ibkr.PaperExecutor):
            def fetch_snapshot(self, probe_writable=False):
                return dict(holder["snap"])

        ib = lg._MockIB()
        ex = _Ex(
            port=4002,
            expected_account="DU1234567",
            ib_factory=lambda: ib,
            clock=clock,
            kill_switch_path=tmp_path / "STOP_ORDERS",
            baseline_path=tmp_path / "baseline.json",
            cfg=cfg,
            wait_seconds=0,
        )
        w = worker.DeskWorker(
            cfg=cfg,
            store=st,
            market_data=lg._md(st, cfg, clock),
            executor=ex,
            llm_caller=lambda *_a, **_k: {"text": "{}", "models": ["m"]},
            clock=clock,
            kill_switch_path=tmp_path / "STOP_ORDERS",
            baseline_path=tmp_path / "baseline.json",
            lease_ttl_seconds=10**7,
        )
        w.acquire_lease()
        st.save_holdings_snapshot(holder["snap"])

        out = w.check_exits_once()  # live bid 39.98 <= cost 45 less 6 %: STOP_LOSS
        assert [e["reason_code"] for e in out] == ["STOP_LOSS"]
        inc_id = _incident(st)["incident_id"]
        assert st.current_epoch_token(SYM) == "ep:SOXL:1" and _incident(st)["epoch_id"] == "ep:SOXL:1"

        research = {
            "research_id": "res_exit",
            "status": "OK",
            "started_utc": clock().isoformat(timespec="seconds"),
            "decisions": [{"symbol": SYM, "action": "SELL", "rationale": "stop"}],
            "tool_calls": [],
        }
        monkeypatch.setattr(worker.agent, "run_research", lambda **_k: dict(research))
        ev = st.claim_next_pending_event(clock(), worker_instance_id=w.worker_instance_id, lease_generation=w.current_lease_generation())
        res = w.process_event(ev)
        assert [o["order_ref"] for o in res["orders"]] == ["desk:res_exit:SOXL:SELL"], res["risk"]["risk_checks"]
        assert ib.placed and ib.placed[0][0] == SYM and ib.placed[0][1].action == "SELL"
        inc = st.get_exit_incident(inc_id)
        assert inc["state"] == xi.ORDER_WORKING and inc["last_order_ref"] == "desk:res_exit:SOXL:SELL"

        clock.now = MON + dt.timedelta(minutes=1)
        _fill(st, "desk:res_exit:SOXL:SELL", "fs1", 10, "39.98", clock.now)
        assert st.get_order("desk:res_exit:SOXL:SELL")["status"] == "FILLED"
        clock.now = MON + dt.timedelta(minutes=2)
        holder["snap"] = snap_now(None)
        st.save_holdings_snapshot(holder["snap"])
        w.check_exits_once()
        inc = st.get_exit_incident(inc_id)
        assert inc["state"] == xi.RESOLVED and inc["resolution"] == xi.POSITION_CLOSED
        assert st.current_epoch_token(SYM) == "flat:SOXL:1" and st.buy_blocking_incident(SYM) is None


@pytest.mark.parametrize("bad", ["0", "-5", '"ten"', "1.5", "true"])
def test_a_bad_exit_incidents_value_is_logged_and_never_stops_an_exit(tmp_path, bad, entry, caplog):
    # settings.load must not raise for this Phase 3 key (agent.py loads the config in every research run): it logs an
    # ERROR naming the key, the incident engine uses the default, and the exit monitor still enqueues the STOP_LOSS
    text = settings.CONFIG.read_text(encoding="utf-8").replace("max_attempts = 3 ", f"max_attempts = {bad} ", 1)
    assert f"max_attempts = {bad} " in text
    p = tmp_path / "desk.toml"
    p.write_text(text, encoding="utf-8")
    with caplog.at_level(logging.ERROR, logger="event_desk.settings"):
        cfg = settings.load(p)
    assert any(r.levelno == logging.ERROR and "max_attempts" in r.getMessage() for r in caplog.records)
    assert exits.incident_config(cfg).max_attempts == 3
    cfg["profitability"]["eod_exit_minutes_before_close"] = 0
    cfg["profitability"]["default_take_profit_pct"] = 12.0
    with store_mod.DeskStore(tmp_path / "bad_cfg.db") as st:
        assert "STOP_LOSS" in _rule1(_poll(st, _MD("94"), cfg, MON))
    assert exits.incident_config(settings.load()).max_attempts == 3


# ---------------------------------------------------------------- additional coverage of the integration choices


def test_entry_is_the_newest_buy_row_in_an_entry_status_as_at_cee5a6b(tmp_path, monkeypatch):
    t0 = MON - dt.timedelta(hours=5)
    with store_mod.DeskStore(tmp_path / "fb.db") as st:
        monkeypatch.setattr(st, "get_research_detail", lambda rid: None)
        _buy_row(st, "desk:a:SOXL:BUY", created=t0)
        _fill(st, "desk:a:SOXL:BUY", "fa", 10, "40", t0 + dt.timedelta(minutes=1))
        _buy_row(st, "desk:b:SOXL:BUY", created=t0 + dt.timedelta(hours=1))  # the broker reported a fill, executions not read yet
        st.update_order_state("desk:b:SOXL:BUY", status="PARTIALLY_FILLED", filled_qty=5, avg_fill_price="41")
        assert exits._latest_entry_for_symbol(st, SYM)["order_ref"] == "desk:b:SOXL:BUY"
        _buy_row(st, "desk:c:SOXL:BUY", created=t0 + dt.timedelta(hours=2))  # SUBMITTED, zero fills: the entry, as at cee5a6b
        assert exits._latest_entry_for_symbol(st, SYM)["order_ref"] == "desk:c:SOXL:BUY"


def test_snapshot_not_newer_than_the_last_fill_never_changes_the_epoch(tmp_path):
    with store_mod.DeskStore(tmp_path / "sn.db") as st:
        t1 = MON - dt.timedelta(minutes=1)
        _buy_row(st, "desk:b1:SOXL:BUY", created=MON - dt.timedelta(minutes=5))
        _fill(st, "desk:b1:SOXL:BUY", "fb1", 10, "40", t1)
        st.sync_epochs_from_fills(MON)
        old_flat = _snap(MON, positions=[], age_s=90)  # taken before the fill: it cannot show it yet
        st.sync_epochs_from_snapshot(old_flat, MON, max_age_seconds=120)
        assert st.current_epoch_token(SYM) == "ep:SOXL:1"


def test_desk_fills_netting_to_zero_do_not_close_the_epoch_a_fresh_snapshot_does(tmp_path):
    with store_mod.DeskStore(tmp_path / "nz.db") as st:
        t0 = MON - dt.timedelta(hours=1)
        _buy_row(st, "desk:b1:SOXL:BUY", created=t0)
        _fill(st, "desk:b1:SOXL:BUY", "fb1", 10, "40", t0)
        st.sync_epochs_from_fills(MON)
        _sell_row(st, "desk:s1:SOXL:SELL", created=t0 + dt.timedelta(minutes=5))
        st.update_order_state("desk:s1:SOXL:SELL", status="SUBMITTED")
        _fill(st, "desk:s1:SOXL:SELL", "fs1", 10, "41", t0 + dt.timedelta(minutes=6))
        st.sync_epochs_from_fills(MON)
        assert st.current_epoch_token(SYM) == "ep:SOXL:1"  # the broker may still hold a manual top-up
        st.sync_epochs_from_snapshot(_snap(MON, qty="3"), MON, max_age_seconds=120)
        assert st.current_epoch_token(SYM) == "ep:SOXL:1"
        st.sync_epochs_from_snapshot(_snap(MON + dt.timedelta(minutes=1), positions=[]), MON + dt.timedelta(minutes=1), max_age_seconds=120)
        assert st.current_epoch_token(SYM) == "flat:SOXL:1"


def test_an_incident_opened_without_an_epoch_adopts_it_and_keeps_blocking(tmp_path, entry):
    cfg = _cfg()
    with store_mod.DeskStore(tmp_path / "ad.db") as st:
        _poll(st, _MD("94"), cfg, MON, snap=_snap(MON, source="unavailable"))  # no epoch known yet
        assert _incident(st)["epoch_id"] is None and st.buy_blocking_incident(SYM) is not None
        _poll(st, _MD("94"), cfg, MON + dt.timedelta(minutes=1))  # a fresh snapshot opens the epoch
        inc = _incident(st)
        assert inc["epoch_id"] == "ep:SOXL:1" and len(st.list_exit_incidents(symbol=SYM)) == 1
        assert st.buy_blocking_incident(SYM)["incident_id"] == inc["incident_id"]


def _working_incident(st, w, cfg, ref):
    _poll(st, _MD("94"), cfg, MON)
    ev = st.claim_next_pending_event(MON)
    w._exit_incident_claimed(ev)
    _sell_row(st, ref, created=MON)
    st.update_order_state(ref, status="SUBMITTED")
    w._exit_incident_outcome(ev, {"status": "OK", "decisions": []}, {"orders": [{"order_ref": ref}]}, _snap(MON), {})
    st.mark_event_status(ev["event_id"], "DONE", MON)
    assert _incident(st)["state"] == xi.ORDER_WORKING


def test_sync_delivers_partial_fill_and_a_filled_sell_with_shares_left(tmp_path, entry):
    cfg = _cfg()
    clock = lg._Clock(MON)
    ref = "desk:pf:SOXL:SELL"
    with store_mod.DeskStore(tmp_path / "pf.db") as st:
        w = _worker(st, cfg, clock, tmp_path)
        _working_incident(st, w, cfg, ref)
        _fill(st, ref, "p1", 4, "94", MON + dt.timedelta(seconds=30))
        clock.now = MON + dt.timedelta(minutes=1)
        w.sync_exit_incidents(_snap(clock.now, qty="6"))
        assert _incident(st)["state"] == xi.PARTIALLY_FILLED
        rest = int(st.get_order(ref)["quantity"]) - 4
        _fill(st, ref, "p2", rest, "94", MON + dt.timedelta(seconds=40))  # order FILLED, but a manual top-up keeps 3 shares
        assert st.get_order(ref)["status"] == "FILLED"
        w.sync_exit_incidents(_snap(clock.now, qty="3", age_s=30))  # taken before the order ended: no move
        assert _incident(st)["state"] == xi.PARTIALLY_FILLED
        w.sync_exit_incidents(_snap(clock.now, qty="3"))
        inc = _incident(st)
        assert inc["state"] == xi.TRIGGERED and inc["attempts"] == 0


def test_under_review_without_an_outcome_is_swept_back_to_triggered(tmp_path, entry):
    cfg = _cfg()
    clock = lg._Clock(MON)
    with store_mod.DeskStore(tmp_path / "sw.db") as st:
        w = _worker(st, cfg, clock, tmp_path)
        _poll(st, _MD("94"), cfg, MON)
        ev = st.claim_next_pending_event(MON)
        w._exit_incident_claimed(ev)
        w.sync_exit_incidents(_snap(MON))
        assert _incident(st)["state"] == xi.UNDER_REVIEW  # still PROCESSING: left alone
        st.mark_event_status(ev["event_id"], "FAILED", MON, error="x")
        w.sync_exit_incidents(_snap(MON))
        inc = _incident(st)
        assert inc["state"] == xi.TRIGGERED and inc["attempts"] == 0


def test_a_worker_without_the_lease_moves_no_incident_and_a_redo_never_does(tmp_path, entry):
    cfg = _cfg()
    clock = lg._Clock(MON)
    with store_mod.DeskStore(tmp_path / "nl.db") as st:
        _poll(st, _MD("94"), cfg, MON)
        ev = st.claim_next_pending_event(MON)
        w = worker.DeskWorker(
            cfg=cfg,
            store=st,
            market_data=_MD("94"),
            llm_caller=lambda *_a, **_k: {"text": "{}", "models": ["m"]},
            clock=clock,
            kill_switch_path=tmp_path / "STOP_ORDERS",
            baseline_path=tmp_path / "baseline.json",
        )
        w._exit_incident_claimed(ev)
        w._exit_incident_outcome(ev, {"status": "OK", "decisions": [{"symbol": SYM, "action": "HOLD"}]}, {"orders": []}, _snap(MON), {})
        w.sync_exit_incidents(_snap(MON, positions=[]))
        assert _incident(st)["state"] == xi.TRIGGERED and _incident(st)["holds"] == 0
        w.acquire_lease()
        redo = {**ev, "event_id": "ev_redo_x", "payload": {**ev["payload"], "redo_of_event_id": ev["event_id"]}}
        w._exit_incident_claimed(redo)
        assert _incident(st)["state"] == xi.TRIGGERED


def test_drawdown_check_for_redrives_never_writes_the_baseline(tmp_path):
    base = tmp_path / "baseline.json"
    assert exits.drawdown_halted(_snap(MON), 30, base) is False and not base.exists()
    base.write_text(json.dumps({"net_liquidation": "200000"}), encoding="utf-8")
    assert exits.drawdown_halted(_snap(MON), 30, base) is True
    assert exits.drawdown_halted({"values": {}}, 30, base) is True  # unreadable: fail closed for re-drives
    base.write_text(json.dumps({"net_liquidation": "100000"}), encoding="utf-8")
    assert exits.drawdown_halted(_snap(MON), 30, base) is False
