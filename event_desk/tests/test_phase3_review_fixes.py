"""Phase 3 review fixes: corroborated "flat", stale ORDER_ENDED, Phase 2 entry rule, recovery order, config name, prompts.

Offline only: tmp SQLite, a fake clock and fake market data (no network, no broker)."""

from __future__ import annotations

import datetime as dt

import pytest

from event_desk import agent, exits, positions, settings
from event_desk import exit_incident as xi
from event_desk import store as store_mod
from event_desk.tests import test_phase1_lease_gate as lg
from event_desk.tests import test_phase3_exit_engine as xe

MON = xe.MON
SYM = xe.SYM
OTHER = "TNA"
GOOD = xe.GOOD


@pytest.fixture
def entry(monkeypatch):
    """The exit monitor's entry for SYM (as test_phase3_exit_engine's fixture)."""
    holder = {"entry": dict(xe.ENTRY)}
    monkeypatch.setattr(exits, "_latest_entry_for_symbol", lambda store, sym: dict(holder["entry"]) if sym == SYM else None)
    return holder


def _cfg(**incident) -> dict:
    return xe._cfg(**incident)


def _fill_epoch(st, at, qty=10):
    """A desk BUY of SYM whose counted fill opens epoch ep:SOXL:1 (source desk_fills)."""
    xe._buy_row(st, "desk:b1:SOXL:BUY", created=at - dt.timedelta(minutes=1))
    xe._fill(st, "desk:b1:SOXL:BUY", "fb1", qty, "100", at)
    st.sync_epochs_from_fills(at)
    assert st.current_epoch(SYM)["source"] == "desk_fills"


def _held(now, *syms, age_s=5):
    return xe._snap(now, positions=[{"symbol": s, "quantity": "10", "avg_cost": "100", "sec_type": "STK"} for s in syms], age_s=age_s)


# ---------------------------------------------------------------- 1. corroborated "flat"


@pytest.mark.parametrize("variant", ["fill_epoch", "snapshot_epoch", "epochless"])
def test_one_empty_connected_snapshot_resolves_nothing_and_closes_no_epoch(tmp_path, entry, variant):
    cfg = _cfg()
    with store_mod.DeskStore(tmp_path / "e.db") as st:
        if variant == "fill_epoch":
            _fill_epoch(st, MON - dt.timedelta(hours=1))
        if variant == "epochless":
            xe._poll(st, xe._MD("94"), cfg, MON, snap=xe._snap(MON, source="unavailable"))  # no epoch known
            assert xe._incident(st)["epoch_id"] is None
        else:
            held = xe._snap(MON)
            st.save_holdings_snapshot(held)
            xe._poll(st, xe._MD("94"), cfg, MON, snap=held)
            assert st.current_epoch(SYM) is not None
        inc = xe._incident(st)
        epoch_before = st.current_epoch_token(SYM)
        later = MON + dt.timedelta(minutes=1)
        empty = xe._snap(later, positions=[])  # CONNECTED, fresh, position sync timed out: nothing listed
        st.save_holdings_snapshot(empty)
        xe._poll(st, xe._MD("94"), cfg, later, snap=empty)
        assert exits.resolve_closed_incidents(st, empty, later, exits.incident_config(cfg)) == []
        assert st.get_exit_incident(inc["incident_id"])["state"] != xi.RESOLVED
        assert st.current_epoch_token(SYM) == epoch_before
        assert st.buy_blocking_incident(SYM) is not None


def test_two_consecutive_flat_snapshots_resolve_and_close_the_epoch(tmp_path, entry):
    cfg = _cfg()
    with store_mod.DeskStore(tmp_path / "two.db") as st:
        held = xe._snap(MON)
        st.save_holdings_snapshot(held)
        xe._poll(st, xe._MD("94"), cfg, MON, snap=held)
        inc = xe._incident(st)
        t1 = MON + dt.timedelta(minutes=1)
        first = xe._snap(t1, positions=[])
        st.save_holdings_snapshot(first)
        xe._poll(st, xe._MD("94"), cfg, t1, snap=first)
        assert st.get_exit_incident(inc["incident_id"])["state"] != xi.RESOLVED  # one poll: not yet
        t2 = t1 + dt.timedelta(seconds=15)
        second = xe._snap(t2, positions=[])
        st.save_holdings_snapshot(second)
        xe._poll(st, xe._MD("94"), cfg, t2, snap=second)
        got = st.get_exit_incident(inc["incident_id"])
        assert got["state"] == xi.RESOLVED and got["resolution"] == xi.POSITION_CLOSED
        assert st.current_epoch_token(SYM) == "flat:SOXL:1" and st.buy_blocking_incident(SYM) is None


def test_one_flat_snapshot_plus_desk_fills_netting_to_zero_resolves(tmp_path, entry):
    cfg = _cfg()
    with store_mod.DeskStore(tmp_path / "fills.db") as st:
        _fill_epoch(st, MON - dt.timedelta(hours=1))
        held = xe._snap(MON)
        st.save_holdings_snapshot(held)
        xe._poll(st, xe._MD("94"), cfg, MON, snap=held)
        inc = xe._incident(st)
        xe._sell_row(st, "desk:s1:SOXL:SELL", created=MON)
        st.update_order_state("desk:s1:SOXL:SELL", status="SUBMITTED")
        xe._fill(st, "desk:s1:SOXL:SELL", "fs1", 10, "94", MON + dt.timedelta(seconds=30))
        later = MON + dt.timedelta(minutes=1)
        flat = xe._snap(later, positions=[])
        st.save_holdings_snapshot(flat)  # one flat snapshot only; the older stored one still shows 10
        xe._poll(st, xe._MD("94"), cfg, later, snap=flat)
        got = st.get_exit_incident(inc["incident_id"])
        assert got["state"] == xi.RESOLVED and got["resolution"] == xi.POSITION_CLOSED
        assert st.current_epoch_token(SYM) == "flat:SOXL:1"


def test_a_partial_snapshot_missing_one_held_symbol_does_not_resolve_it_after_one_poll(tmp_path, monkeypatch):
    cfg = _cfg()
    cfg["etfs"] = list(cfg["etfs"])
    assert {e.symbol for e in cfg["etfs"]} >= {SYM, OTHER}
    entry = dict(xe.ENTRY)
    monkeypatch.setattr(exits, "_latest_entry_for_symbol", lambda store, sym: dict(entry, order_ref=f"desk:e1:{sym}:BUY"))
    with store_mod.DeskStore(tmp_path / "part.db") as st:
        both = _held(MON, SYM, OTHER)
        st.save_holdings_snapshot(both)
        xe._poll(st, xe._MD("94"), cfg, MON, snap=both)
        incs = {i["symbol"]: i for i in st.list_exit_incidents(open_only=True)}
        assert set(incs) == {SYM, OTHER}
        later = MON + dt.timedelta(minutes=1)
        partial = _held(later, SYM)  # OTHER missing: its position sync did not complete
        st.save_holdings_snapshot(partial)
        xe._poll(st, xe._MD("94"), cfg, later, snap=partial)
        assert st.get_exit_incident(incs[OTHER]["incident_id"])["state"] != xi.RESOLVED
        assert st.current_epoch(OTHER) is not None and st.buy_blocking_incident(OTHER) is not None


def test_an_older_flat_snapshot_taken_before_the_buy_fill_does_not_corroborate(tmp_path):
    with store_mod.DeskStore(tmp_path / "trap.db") as st:
        before = MON - dt.timedelta(seconds=40)
        st.save_holdings_snapshot(xe._snap(before, positions=[], age_s=0))  # flat: nothing bought yet
        _fill_epoch(st, MON - dt.timedelta(seconds=30))
        empty = xe._snap(MON, positions=[])  # the next snapshot's position sync timed out
        st.save_holdings_snapshot(empty)
        st.sync_epochs_from_snapshot(empty, MON, max_age_seconds=120)
        assert st.current_epoch_token(SYM) == "ep:SOXL:1"


def test_worker_exit_poll_with_one_empty_snapshot_keeps_the_incident(tmp_path, entry):
    cfg = _cfg()
    clock = lg._Clock(MON)
    with store_mod.DeskStore(tmp_path / "w.db") as st:
        w = xe._worker(st, cfg, clock, tmp_path)
        st.save_holdings_snapshot(xe._snap(MON))
        w.check_exits_once()
        inc = xe._incident(st)
        clock.now = MON + dt.timedelta(minutes=1)
        st.save_holdings_snapshot(xe._snap(clock.now, positions=[]))
        w.check_exits_once()
        assert st.get_exit_incident(inc["incident_id"])["state"] != xi.RESOLVED
        clock.now = MON + dt.timedelta(minutes=1, seconds=15)
        st.save_holdings_snapshot(xe._snap(clock.now, positions=[]))
        w.check_exits_once()
        assert st.get_exit_incident(inc["incident_id"])["state"] == xi.RESOLVED


# ---------------------------------------------------------------- 2. a stale ORDER_ENDED never overwrites a newer SELL


def test_stale_order_ended_of_an_older_sell_does_not_overwrite_a_newer_order_working(tmp_path, entry, monkeypatch):
    cfg = _cfg()
    clock = lg._Clock(MON)
    r1, r2 = "desk:x1:SOXL:SELL", "desk:x2:SOXL:SELL"
    with store_mod.DeskStore(tmp_path / "race.db") as st:
        w = xe._worker(st, cfg, clock, tmp_path)
        xe._working_incident(st, w, cfg, r1)
        iid = xe._incident(st)["incident_id"]
        st.update_order_state(r1, status="CANCEL_REQUESTED", cancel_requested_utc=MON)
        assert st.update_order_state(r1, status="CANCELLED", completed_utc=MON + dt.timedelta(seconds=30))
        xe._sell_row(st, r2, created=MON + dt.timedelta(seconds=40))
        st.update_order_state(r2, status="SUBMITTED")
        icfg = exits.incident_config(cfg)
        orig = st.get_order
        state = {"done": False}

        def racing_get_order(ref):
            row = orig(ref)
            if ref == r1 and not state["done"]:
                state["done"] = True  # meanwhile: R1's end was applied, the incident re-driven and SELL R2 created
                now = MON + dt.timedelta(seconds=45)
                held = xi.IncidentEvent(xi.EV_ORDER_ENDED, order_status="CANCELLED", shares_held=10, cause=xi.CAUSE_ORDER_ENDED)
                assert st.apply_exit_incident_event(iid, held, now, icfg).legal
                assert st.apply_exit_incident_event(iid, xi.IncidentEvent(xi.EV_CLAIMED), now, icfg).legal
                created = st.apply_exit_incident_event(iid, xi.IncidentEvent(xi.EV_SELL_ORDER_CREATED), now, icfg, last_order_ref=r2)
                assert created.legal and st.get_exit_incident(iid)["state"] == xi.ORDER_WORKING
                state["attempts"] = st.get_exit_incident(iid)["attempts"]
            return row

        monkeypatch.setattr(st, "get_order", racing_get_order)
        clock.now = MON + dt.timedelta(minutes=1)
        w.sync_exit_incidents(xe._snap(clock.now, qty="10"))
        assert state["done"]
        got = st.get_exit_incident(iid)
        assert got["state"] == xi.ORDER_WORKING and got["last_order_ref"] == r2
        assert got["attempts"] == state["attempts"]


def test_apply_with_expected_last_order_ref_refuses_a_row_naming_another_order(tmp_path, entry):
    cfg = _cfg()
    clock = lg._Clock(MON)
    with store_mod.DeskStore(tmp_path / "exp.db") as st:
        w = xe._worker(st, cfg, clock, tmp_path)
        xe._working_incident(st, w, cfg, "desk:y1:SOXL:SELL")
        iid = xe._incident(st)["incident_id"]
        ev = xi.IncidentEvent(xi.EV_PARTIAL_FILL, shares_held=4)
        icfg = exits.incident_config(cfg)
        assert st.apply_exit_incident_event(iid, ev, MON, icfg, expected_last_order_ref="desk:other:SOXL:SELL") is None
        assert st.get_exit_incident(iid)["state"] == xi.ORDER_WORKING
        assert st.apply_exit_incident_event(iid, ev, MON, icfg, expected_last_order_ref="desk:y1:SOXL:SELL").legal
        assert st.get_exit_incident(iid)["state"] == xi.PARTIALLY_FILLED


# ---------------------------------------------------------------- 3. entry: the cee5a6b rule when no lot explains a holding


def test_manual_top_up_after_the_desk_sold_its_lots_keeps_the_time_stop(tmp_path, monkeypatch):
    cfg = _cfg()
    t0 = MON - dt.timedelta(days=5)
    with store_mod.DeskStore(tmp_path / "top.db") as st:
        monkeypatch.setattr(
            st, "get_research_detail", lambda rid: {"decisions": [{"symbol": SYM, "action": "BUY", "stop_pct": 5, "holding_days": 1}]}
        )
        xe._buy_row(st, "desk:b1:SOXL:BUY", created=t0)
        xe._fill(st, "desk:b1:SOXL:BUY", "fb1", 10, "100", t0 + dt.timedelta(minutes=1))
        xe._sell_row(st, "desk:s1:SOXL:SELL", created=t0 + dt.timedelta(hours=1))
        st.update_order_state("desk:s1:SOXL:SELL", status="SUBMITTED")
        xe._fill(st, "desk:s1:SOXL:SELL", "fs1", 10, "101", t0 + dt.timedelta(hours=1, minutes=1))
        assert positions.newest_open_lot(st.position_lots(), SYM) is None  # every lot used up by the desk SELL
        e = exits._latest_entry_for_symbol(st, SYM)  # the broker still holds 5 (manual top-up in TWS)
        assert e is not None and e["order_ref"] == "desk:b1:SOXL:BUY" and e["stop_pct"] == 5.0 and e["holding_days"] == 1
        out = xe._poll(st, xe._MD("100"), cfg, MON, snap=xe._snap(MON, qty="5"))
        assert "TIME_STOP" in {x["reason_code"] for x in out}
        plan = exits.position_plan(symbol=SYM, avg_cost="100", store=st, cfg=cfg, now_utc=MON)
        assert plan["time_stop_due"] is True and plan["stop_source"] == "decision"


# ---------------------------------------------------------------- 4. recovery without a lease generation lists every exit event it fails


def test_recovery_without_lease_generation_lists_an_exit_event_whose_run_it_interrupted(tmp_path, entry):
    cfg = _cfg()
    old = MON - dt.timedelta(hours=1)
    with store_mod.DeskStore(tmp_path / "rec.db") as st:
        xe._poll(st, xe._MD("94"), cfg, old, snap=xe._snap(old))
        ev = st.claim_next_pending_event(old)
        assert ev["event_type"] == "POSITION_EXIT"
        st.create_research_run(
            research_id="res_stale",
            event_id=ev["event_id"],
            trigger_type="POSITION_EXIT",
            trigger_source="exit_monitor",
            as_of_utc=old,
            started_utc=old,
            provider="p",
            model="m",
            prompt_version="v",
            target_symbols=[SYM],
            trigger_snapshot={},
            holdings_snapshot={},
        )
        res = st.recover_stale_running_runs(MON, stale_seconds=300)
        assert res["recovered_runs"] == 1 and res["recovered_events"] == 1
        assert res["failed_exit_event_ids"] == [ev["event_id"]]
        assert st.get_event(ev["event_id"])["status"] == "FAILED"


# ---------------------------------------------------------------- 5. one config name: [exit_incidents]


def test_load_config_given_the_full_config_reads_the_exit_incidents_section():
    assert xi.CONFIG_SECTION == "exit_incidents" == exits.INCIDENT_SECTION
    full = settings.load()
    full["exit_incidents"] = {"max_holds": 1, "hold_review_seconds": 77}
    c = xi.load_config(full)
    assert c.max_holds == 1 and c.hold_review_seconds == 77
    with pytest.raises(ValueError, match=r"\[exit_incidents\] max_holds"):
        xi.load_config({"exit_incidents": {"max_holds": 0}}, strict=True)


def test_a_non_default_exit_incidents_value_is_in_effect_through_the_worker(tmp_path, entry):
    text = settings.CONFIG.read_text(encoding="utf-8").replace("max_holds = 3 ", "max_holds = 1 ", 1)
    assert "max_holds = 1 " in text  # the [exit_incidents] table of desk.toml; default is 3 (one HOLD -> HOLD_REASSESS)
    p = tmp_path / "desk.toml"
    p.write_text(text, encoding="utf-8")
    cfg = settings.load(p)
    cfg["profitability"]["eod_exit_minutes_before_close"] = 0
    cfg["profitability"]["default_take_profit_pct"] = 12.0
    clock = lg._Clock(MON)
    with store_mod.DeskStore(tmp_path / "cfgw.db") as st:
        w = xe._worker(st, cfg, clock, tmp_path)
        assert w._incident_cfg().max_holds == 1
        xe._poll(st, xe._MD("94"), cfg, MON)
        ev = st.claim_next_pending_event(MON)
        w._exit_incident_claimed(ev)
        w._exit_incident_outcome(ev, {"status": "OK", "decisions": [{"symbol": SYM, "action": "HOLD"}]}, {"orders": []}, xe._snap(MON), {})
        inc = xe._incident(st)
        assert inc["holds"] == 1 and inc["state"] == xi.ESCALATED


# ---------------------------------------------------------------- 6. prompts: a BUY needs positive stop / days / size


@pytest.mark.parametrize("which", ["system", "event"])
def test_prompts_state_the_buy_field_rule_and_keep_the_phase2_template_values(which):
    p = agent.system_prompt(25, 8, "PAPER_SUBMIT") if which == "system" else agent.event_system_prompt(25, 8, "PAPER_SUBMIT", 300)
    assert "A BUY must carry stop_pct > 0, holding_days >= 1 and size_pct > 0; a BUY without them is discarded." in p
    # the JSON template keeps its Phase 2 placeholder values: a concrete example would anchor the model's sizing
    assert '"stop_pct": 0' in p and '"size_pct": 0' in p
    if which == "event":
        assert "For SELL, size_pct, stop_pct and holding_days are not used; set them to 0." in p


def test_a_partial_desk_sell_in_a_snapshot_opened_epoch_never_corroborates_one_empty_snapshot(tmp_path, entry):
    cfg = _cfg()
    with store_mod.DeskStore(tmp_path / "psell.db") as st:
        held = xe._snap(MON)
        st.save_holdings_snapshot(held)
        xe._poll(st, xe._MD("94"), cfg, MON, snap=held)
        assert st.current_epoch(SYM)["source"] == "broker_snapshot"
        inc = xe._incident(st)
        xe._sell_row(st, "desk:s1:SOXL:SELL", created=MON)
        st.update_order_state("desk:s1:SOXL:SELL", status="SUBMITTED")
        xe._fill(st, "desk:s1:SOXL:SELL", "fs1", 4, "94", MON + dt.timedelta(seconds=30))  # 4 of 10 sold, 6 still held
        later = MON + dt.timedelta(minutes=1)
        empty = xe._snap(later, positions=[])
        st.save_holdings_snapshot(empty)
        xe._poll(st, xe._MD("94"), cfg, later, snap=empty)
        assert st.get_exit_incident(inc["incident_id"])["state"] != xi.RESOLVED
        assert st.current_epoch_token(SYM) == "ep:SOXL:1"
        t2 = later + dt.timedelta(seconds=15)
        second = xe._snap(t2, positions=[])
        st.save_holdings_snapshot(second)
        xe._poll(st, xe._MD("94"), cfg, t2, snap=second)  # a second flat snapshot in a row: now corroborated
        assert st.get_exit_incident(inc["incident_id"])["state"] == xi.RESOLVED
        assert st.current_epoch_token(SYM) == "flat:SOXL:1"
