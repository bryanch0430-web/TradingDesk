"""Plan update from an AI HOLD on a time exit (user decision 2026-12-18, prompt v3.8).

A HOLD on an EOD_EXIT / TIME_STOP review may carry a new holding period (counted from the review's New York date, day 1)
and a tighter stop. Covers the pure bounds (plan_update.py), every "ignored" case of the worker, the effective plan in the
live monitor / plan view / API / backfill, the schema v4 migration, the incident engine and an end-to-end worker run
with a scripted LLM. Offline only.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import math
import sqlite3
from decimal import Decimal

import pytest

from event_desk import agent, api, backfill, backfill_rules, exits, ibkr, llm, plan_update, settings, worker
from event_desk import exit_incident as xi
from event_desk import store as store_mod
from event_desk.backfill_types import Bar, PositionState
from event_desk.market_data import MarketDataService, Quote
from event_desk.tests import test_backfill_state as bst
from event_desk.tests import test_phase1_lease_gate as lg
from event_desk.tests import test_phase3_exit_engine as xe

UTC = dt.timezone.utc
D = Decimal
SYM = xe.SYM  # SOXL, LONG
KEY = xe.ENTRY["order_ref"]  # desk:e1:SOXL:BUY; entry Monday 2026-12-07, holding_days 2, stop 5, cost 100
WED = dt.datetime(2026, 12, 9, 14, 40, tzinfo=UTC)  # Wednesday 09:40 New York: the entry's TIME_STOP is due (2 days held)
THU = WED + dt.timedelta(days=1)
FRI = WED + dt.timedelta(days=2)


@pytest.fixture
def entry(monkeypatch):
    holder = {"entry": dict(xe.ENTRY)}
    monkeypatch.setattr(exits, "_latest_entry_for_symbol", lambda store, sym: dict(holder["entry"]) if sym == SYM else None)
    return holder


def _upd(
    st, *, sym=SYM, key=KEY, rid="rp1", anchor="2026-12-09", hd=2, stop=None, created="2026-12-09T14:30:00+00:00", reason="TIME_STOP", epoch=None
):
    _n, last_id = st.plan_update_write_basis(sym, key)
    row = {
        "symbol": sym,
        "entry_key": key,
        "epoch_id": epoch,
        "research_id": rid,
        "event_id": f"ev_{rid}",
        "reason_code": reason,
        "anchor_ny_date": anchor,
        "holding_days": hd,
        "stop_pct": None if stop is None else D(str(stop)),
        "prev_holding_days": 2,
        "prev_stop_pct": 5.0,
        "created_utc": created,
    }
    res = st.record_plan_update(row, max_updates=3, expected_latest_id=last_id)
    assert res["written"], res
    return res


def _codes(res) -> list[str]:
    return [e["reason_code"] for e in res]


# ---------------------------------------------------------------- C: pure bounds


TUE_D, WED_D = dt.date(2026, 12, 8), dt.date(2026, 12, 9)


def _last_for(anchor=WED_D):
    return lambda n: exits._last_planned_day_from(anchor, n)


def _ev(reason="TIME_STOP", hd=None, stop=None, cur=5.0, n=0, limits=None, cur_last=TUE_D, last_for=None, anchor=WED_D):
    # default: a TIME_STOP review on Wednesday 12-09 of a plan whose last planned day was Tuesday 12-08
    return plan_update.evaluate(
        reason_code=reason,
        raw_holding_days=hd,
        raw_stop_pct=stop,
        current_stop_pct=cur,
        accepted_so_far=n,
        limits=limits,
        current_last_day=cur_last,
        last_day_for=last_for or _last_for(),
        anchor_day=anchor,
    )


def test_only_absent_or_null_is_no_plan_update():
    d = _ev(hd=None, stop=None)
    assert not d.requested and not d.accepted and d.refusals == ()
    assert plan_update.requested_in({"holding_days": 1, "stop_pct": 0}) is False  # a template-copy HOLD asks for nothing
    assert plan_update.requested_in({"new_holding_days": None, "new_stop_pct": None}) is False
    assert plan_update.requested_in({"new_holding_days": 0}) is True  # 0 is a (refused) request, not "absent"


@pytest.mark.parametrize("hd", [1, 2, 3, 2.0, D("3")])
def test_holding_days_inside_1_to_max_is_accepted_on_a_time_stop(hd):
    d = _ev(hd=hd)
    assert d.accepted and d.holding_days == int(hd) and d.stop_pct is None and d.refusals == ()


@pytest.mark.parametrize("hd", [4, 10])
def test_holding_days_above_the_bound_is_refused(hd):
    d = _ev(hd=hd)
    assert not d.accepted and d.holding_days is None and "outside 1-3" in d.refusals[0]


def test_max_extension_days_comes_from_the_limits():
    lim = plan_update.PlanLimits(max_extension_days=5, max_updates=3)
    assert _ev(hd=5, limits=lim).holding_days == 5
    assert not _ev(hd=6, limits=lim).accepted


def test_r3_a_holding_update_must_move_the_last_planned_day_later():
    # EOD_EXIT on the last planned day (Wednesday): 1 ends the plan today = no update; 2 moves it to Thursday
    d = _ev(reason="EOD_EXIT", hd=1, cur_last=WED_D)
    assert d.requested and not d.accepted and "not later than the current 2026-12-09" in d.refusals[0]
    assert _ev(reason="EOD_EXIT", hd=2, cur_last=WED_D).holding_days == 2
    # TIME_STOP after an already-passed last day (Tuesday): 1 makes today the last day, a real move
    assert _ev(reason="TIME_STOP", hd=1, cur_last=TUE_D).holding_days == 1
    # a second update the same day that gives the same last day is no update
    assert not _ev(reason="TIME_STOP", hd=1, cur_last=WED_D).accepted
    # a capped candidate (any earlier cap kept) that is not later is refused
    assert not _ev(hd=3, cur_last=WED_D, last_for=lambda n: WED_D).accepted


def test_r3_holding_refused_when_a_last_planned_day_cannot_be_computed():
    assert "cannot be computed" in _ev(hd=2, cur_last=None).refusals[0]
    assert "cannot be computed" in _ev(hd=2, last_for=lambda n: None).refusals[0]
    boom = _ev(hd=2, stop=4, last_for=lambda n: (_ for _ in ()).throw(RuntimeError("calendar")))
    assert boom.holding_days is None and boom.stop_pct == D("4")  # the other field still applies


HOSTILE = [0, 0.0, -1, -3, True, False, "2", "", "two", 2.5, math.nan, math.inf, -math.inf, [2], {"d": 2}, D("NaN")]


@pytest.mark.parametrize("bad", HOSTILE, ids=[repr(x)[:12] for x in HOSTILE])
def test_r1_a_hostile_value_refuses_that_field_only(bad):
    d = _ev(hd=bad, stop=4)
    assert d.requested and d.holding_days is None and d.stop_pct == D("4") and len(d.refusals) == 1
    if bad == 2.5:
        return  # a fraction is a valid stop_pct
    d = _ev(hd=2, stop=bad)
    assert d.holding_days == 2 and d.stop_pct is None and len(d.refusals) == 1


def test_a_refusal_never_carries_a_huge_raw_value():
    d = _ev(hd="x" * 100_000)
    assert len(d.refusals[0]) < 200


def test_stop_must_be_strictly_tighter():
    assert _ev(stop=4.5).stop_pct == D("4.5")
    assert _ev(stop=0.5).stop_pct == D("0.5")
    wider = _ev(hd=2, stop=6)
    assert wider.stop_pct is None and wider.holding_days == 2 and "wider" in wider.refusals[0]  # holding still applies
    same = _ev(stop=5)
    assert not same.accepted and "equals the current stop" in same.refusals[0]
    neg = _ev(stop=-2)
    assert not neg.accepted and "must be > 0" in neg.refusals[0]
    off = _ev(stop=3, cur=-1.0)  # a legacy entry whose stop was turned off: nothing to tighten against
    assert not off.accepted


def test_the_total_cap_refuses_the_whole_update():
    d = _ev(hd=2, stop=4, n=3)
    assert d.requested and not d.accepted and "maximum is 3" in d.refusals[0]
    assert _ev(hd=2, n=2).accepted


def test_a_price_exit_or_other_trigger_never_takes_a_plan():
    for reason in ("STOP_LOSS", "TRAILING_STOP", "TAKE_PROFIT", "NEWS", ""):
        d = _ev(reason=reason, hd=2, stop=4)
        assert not d.accepted and d.requested


@pytest.mark.parametrize("bad", [0, -1, "3", 1.5, True, None])
def test_limits_bad_value_uses_the_default_and_is_reported(bad):
    lim, errors = plan_update.load_limits({"max_plan_extension_days": bad, "max_plan_updates": 2})
    assert lim.max_extension_days == 3 and lim.max_updates == 2 and len(errors) == 1
    assert plan_update.load_limits(None) == (plan_update.PlanLimits(), [])


def test_settings_load_logs_an_error_for_a_bad_key_and_still_loads(tmp_path, caplog):
    text = settings.CONFIG.read_text(encoding="utf-8")
    assert "max_plan_updates = 3" in text and "max_plan_extension_days = 3" in text
    bad = tmp_path / "desk.toml"
    bad.write_text(text.replace("max_plan_updates = 3", 'max_plan_updates = "lots"'), encoding="utf-8")
    with caplog.at_level(logging.ERROR, logger="event_desk.settings"):
        cfg = settings.load(bad)
    assert cfg["profitability"]["max_plan_updates"] == "lots"
    assert any("max_plan_updates" in r.getMessage() for r in caplog.records)
    assert plan_update.load_limits(cfg["profitability"])[0].max_updates == 3


VALIDATE_HOSTILE = [0, -1, True, "3", "", 2.5, math.nan, math.inf, [2], {"d": 2}, None]


@pytest.mark.parametrize("bad", VALIDATE_HOSTILE, ids=[repr(x)[:12] for x in VALIDATE_HOSTILE])
def test_r1_llm_validate_carries_the_two_fields_raw_on_a_hold_and_never_drops_it(bad):
    raw = {"symbol": SYM, "action": "HOLD", "holding_days": 1, "stop_pct": 0, "new_holding_days": bad, "new_stop_pct": bad}
    clean, errors = llm.validate({"decisions": [raw]}, {SYM}, {SYM}, 25)
    assert errors == [] and len(clean["decisions"]) == 1
    d = clean["decisions"][0]
    assert d["action"] == "HOLD" and d["holding_days"] == 1 and d["stop_pct"] == 0.0
    for key in ("new_holding_days", "new_stop_pct"):
        if isinstance(bad, (list, dict)) or (isinstance(bad, float) and not math.isfinite(bad)):
            assert d[key] == "<invalid>"
        else:
            assert d[key] is bad
    json.dumps(clean, allow_nan=False)  # always strict JSON
    plain, _ = llm.validate({"decisions": [{"symbol": SYM, "action": "HOLD", "holding_days": 1, "stop_pct": 0}]}, {SYM}, {SYM}, 25)
    assert "new_holding_days" not in plain["decisions"][0] and "new_stop_pct" not in plain["decisions"][0]


def test_r1_llm_validate_drops_the_two_fields_silently_on_buy_and_sell():
    extra = {"new_holding_days": 3, "new_stop_pct": 1}
    clean, errors = llm.validate(
        {
            "decisions": [
                {"symbol": SYM, "action": "BUY", "size_pct": 5, "holding_days": 2, "stop_pct": 4, **extra},
                {"symbol": "SOXS", "action": "SELL", **extra},
            ]
        },
        {SYM, "SOXS"},
        {SYM, "SOXS"},
        25,
    )
    assert errors == [] and len(clean["decisions"]) == 2
    assert all("new_holding_days" not in d and "new_stop_pct" not in d for d in clean["decisions"])
    assert llm.PLAN_FIELDS == plan_update.PLAN_FIELDS


def test_prompt_v38_tells_the_ai_how_to_set_a_plan():
    assert agent.PROMPT_VERSION == "desk-agent-v5.1"  # v5.0 keeps the v3.8 plan text
    p = agent.event_system_prompt(25, 8, "PAPER_SUBMIT", 90)
    assert "On an EOD_EXIT or TIME_STOP HOLD you may set a new plan" in p
    assert "holding_days and stop_pct of a HOLD are never read" in p
    assert "new_holding_days, a whole number 1 to 3 of trading days counted from today" in p and "set 2 or more" in p
    assert "strictly tighter" in p and "Leave both null to change nothing" in p and "Not while a" in p
    assert '"holding_days": 1,' in p and '"new_holding_days": null, "new_stop_pct": null' in p
    assert "Leave both at 0" not in p
    assert "new_holding_days, a whole number 1 to 5" in agent.event_system_prompt(25, 8, "PAPER_SUBMIT", 90, max_plan_days=5)


# ---------------------------------------------------------------- D: storage


def test_store_writes_once_per_research_and_symbol_and_checks_cap_and_concurrent_change(tmp_path):
    with store_mod.DeskStore(tmp_path / "s.db") as st:
        first = _upd(st, rid="r1")
        row = {**st.list_plan_updates()[0], "stop_pct": None}
        dup = st.record_plan_update(row, max_updates=3, expected_latest_id=first["id"])
        assert dup == {"written": False, "reason": "DUPLICATE", "id": None}
        stale = st.record_plan_update({**row, "research_id": "r2"}, max_updates=3, expected_latest_id=None)
        assert stale["reason"] == "PLAN_CHANGED"
        _upd(st, rid="r2")
        _upd(st, rid="r3")
        capped = st.record_plan_update(
            {**row, "research_id": "r4"}, max_updates=3, expected_latest_id=st.plan_update_overlay(SYM, KEY)["latest"]["id"]
        )
        assert capped["reason"] == "CAP" and len(st.list_plan_updates()) == 3


def test_overlay_is_per_field_and_as_of(tmp_path):
    with store_mod.DeskStore(tmp_path / "o.db") as st:
        _upd(st, rid="r1", hd=None, stop=3, created="2026-12-09T14:00:00+00:00")
        _upd(st, rid="r2", hd=2, stop=None, created="2026-12-09T15:00:00+00:00", anchor="2026-12-09")
        ov = st.plan_update_overlay(SYM, KEY)
        assert ov["stop"]["research_id"] == "r1" and ov["time"]["research_id"] == "r2" and ov["count"] == 2  # a later
        # holding-only update never brings back the wider entry stop
        early = st.plan_update_overlay(SYM, KEY, as_of_utc=dt.datetime(2026, 12, 9, 14, 30, tzinfo=UTC))
        assert early["count"] == 1 and early["time"] is None
        assert st.plan_update_overlay(SYM, KEY, as_of_utc=dt.datetime(2026, 12, 9, 13, 0, tzinfo=UTC)) is None
        assert st.plan_update_overlay(SYM, "desk:other:SOXL:BUY") is None


def test_migration_v3_to_v4_backs_up_first_and_creates_no_row(tmp_path):
    path = tmp_path / "v3.db"
    with store_mod.DeskStore(path) as st:
        xe._buy_row(st, "desk:b1:SOXL:BUY", created=xe.MON)
        xe._fill(st, "desk:b1:SOXL:BUY", "fb1", 10, "40", xe.MON + dt.timedelta(minutes=1))
        epochs = [tuple(r) for r in st._conn.execute("SELECT * FROM position_epochs")]
    conn = sqlite3.connect(path)
    conn.execute("DROP TABLE position_plan_updates")
    conn.execute("PRAGMA user_version = 3")
    conn.commit()
    conn.close()
    with store_mod.DeskStore(path) as st:
        assert int(st._conn.execute("PRAGMA user_version").fetchone()[0]) == store_mod.SCHEMA_VERSION == 5
        bk = st.pre_migration_backup
        assert bk is not None and "v3-to-v5" in bk.parent.name
        assert st._conn.execute("SELECT COUNT(*) FROM position_plan_updates").fetchone()[0] == 0
        assert [tuple(r) for r in st._conn.execute("SELECT * FROM position_epochs")] == epochs
        assert len(st.list_fills_raw()) == 1
    old = sqlite3.connect(bk)
    assert int(old.execute("PRAGMA user_version").fetchone()[0]) == 3
    assert "position_plan_updates" not in {r[0] for r in old.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    old.close()
    with store_mod.DeskStore(path) as st:  # reopen: current version, no second backup
        assert st.pre_migration_backup is None


# ---------------------------------------------------------------- E / F: the effective plan


def test_time_stop_counts_from_the_anchor(tmp_path, entry):
    cfg = xe._cfg()
    md = xe._MD("100")
    with store_mod.DeskStore(tmp_path / "base.db") as st:
        assert _codes(xe._poll(st, md, cfg, WED)) == ["TIME_STOP"]  # the entry plan: due Wednesday
    with store_mod.DeskStore(tmp_path / "t.db") as st:
        _upd(st, anchor="2026-12-09", hd=2)
        assert xe._poll(st, md, cfg, WED) == [] and xe._poll(st, md, cfg, THU) == []
        out = xe._poll(st, md, cfg, FRI)
        assert _codes(out) == ["TIME_STOP"] and "新計畫自 2026-12-09 起已 2 交易日" in out[0]["detail"]


def test_r2_inverse_cap_from_the_entry_binds_a_directly_written_update(tmp_path, monkeypatch):
    cfg = xe._cfg()
    cfg["profitability"]["inverse_max_holding_days"] = 1
    ent = {**xe.ENTRY, "order_ref": "desk:e1:SOXS:BUY"}
    monkeypatch.setattr(exits, "_latest_entry_for_symbol", lambda store, sym: dict(ent) if sym == "SOXS" else None)
    snap = xe._snap(THU, positions=[{"symbol": "SOXS", "quantity": "10", "avg_cost": "100", "sec_type": "STK"}])
    with store_mod.DeskStore(tmp_path / "i.db") as st:
        _upd(st, sym="SOXS", key="desk:e1:SOXS:BUY", anchor="2026-12-09", hd=3)
        # cap 1 from the Monday entry: Monday is the last planned day, exactly as without the update
        assert _codes(xe._poll(st, xe._MD("100"), cfg, THU, snap=snap)) == ["TIME_STOP"]
        plan = exits.position_plan(symbol="SOXS", avg_cost="100", store=st, cfg=cfg, now_utc=THU)
        assert plan["holding_days"] == 1 and plan["trading_days_held"] == 3 and plan["time_stop_due"] is True
        eff = exits.effective_plan(
            store=st, symbol="SOXS", entry=ent, avg_cost="100", default_stop=6.0, side="SHORT", inverse_cap_days=1
        )
        assert eff["anchor"] is None and eff["last_day"] == dt.date(2026, 12, 7)


UPRO_ENTRY = {
    "order_ref": "desk:r1:UPRO:BUY",
    "research_id": "r1",
    "entry_utc": "2026-12-11T15:41:06+00:00",
    "entry_price": "110.94",
    "stop_pct": 5.0,
    "holding_days": 1,
    "playbook": "NEWS_MOMENTUM",
}
FRI_CLOSE = dt.datetime(2026, 12, 11, 21, 0, tzinfo=UTC)
MON_CLOSE = dt.datetime(2026, 12, 14, 21, 0, tzinfo=UTC)


def _upro_poll(st, now):
    exits._eod_logged.clear()
    snap = xe._snap(now, positions=[{"symbol": "UPRO", "quantity": "34", "avg_cost": "110.94", "sec_type": "STK"}])
    md = xe._MD("111.00")
    cfg = settings.load()
    return exits.check_position_exits(holdings_snapshot=snap, store=st, market_data=md, cfg=cfg, now_utc=now, guards=xe.GOOD)


def test_eod_exit_not_on_the_old_last_day_but_on_the_new_one(tmp_path, monkeypatch):
    monkeypatch.setattr(exits, "_latest_entry_for_symbol", lambda store, sym: dict(UPRO_ENTRY) if sym == "UPRO" else None)
    with store_mod.DeskStore(tmp_path / "base.db") as st:
        assert _codes(_upro_poll(st, FRI_CLOSE - dt.timedelta(minutes=10))) == ["EOD_EXIT"]  # entry plan: Friday
    with store_mod.DeskStore(tmp_path / "e.db") as st:
        _upd(st, sym="UPRO", key="desk:r1:UPRO:BUY", anchor="2026-12-11", hd=2, reason="EOD_EXIT", created="2026-12-11T20:46:00+00:00")
        assert _upro_poll(st, FRI_CLOSE - dt.timedelta(minutes=10)) == []
        assert _upro_poll(st, dt.datetime(2026, 12, 14, 14, 35, tzinfo=UTC)) == []  # no TIME_STOP Monday morning
        out = _upro_poll(st, MON_CLOSE - dt.timedelta(minutes=10))
        assert _codes(out) == ["EOD_EXIT"] and "新計畫自 2026-12-11 起持有 2 個交易日" in out[0]["detail"]
        assert _codes(_upro_poll(st, dt.datetime(2026, 12, 15, 14, 35, tzinfo=UTC))) == ["TIME_STOP"]
        plan = exits.position_plan(symbol="UPRO", avg_cost="110.94", store=st, cfg=settings.load(), now_utc=FRI_CLOSE)
        assert plan["last_planned_day"] == "2026-12-14" and plan["exit_by_utc"] == "2026-12-14T20:30:00+00:00"


def test_tightened_stop_fires_stop_loss_at_the_new_level(tmp_path, entry):
    cfg = xe._cfg()
    md = xe._MD("97.5")  # cost 100: entry stop 5 % -> 95 (not hit); tightened 2 % -> 98 (hit)
    with store_mod.DeskStore(tmp_path / "base.db") as st:
        assert xe._poll(st, md, cfg, xe.MON) == []
    with store_mod.DeskStore(tmp_path / "s.db") as st:
        _upd(st, hd=None, stop=2, created="2026-12-07T14:50:00+00:00", anchor="2026-12-07")
        out = xe._poll(st, md, cfg, xe.MON)
        assert _codes(out) == ["STOP_LOSS"] and "-2.0%" in out[0]["detail"]
        plan = exits.position_plan(symbol=SYM, avg_cost="100", store=st, cfg=cfg, now_utc=xe.MON)
        assert plan["stop_pct"] == 2.0 and plan["stop_source"] == "update" and plan["stop_level"] == "98.00"
        assert plan["plan_source"] == "update" and plan["plan_update"]["stop_pct"] == "2"


def test_a_wider_stop_never_applies(tmp_path, entry):
    cfg = xe._cfg()
    with store_mod.DeskStore(tmp_path / "w.db") as st:
        _upd(st, hd=None, stop=8)  # cannot pass the bounds; written directly to prove the read side keeps the tighter one
        plan = exits.position_plan(symbol=SYM, avg_cost="100", store=st, cfg=cfg, now_utc=xe.MON)
        assert plan["stop_pct"] == 5.0 and plan["stop_level"] == "95.00"
        assert _codes(xe._poll(st, xe._MD("94.9"), cfg, xe.MON)) == ["STOP_LOSS"]


def test_an_update_of_an_old_entry_never_applies_to_a_new_position(tmp_path, entry):
    cfg = xe._cfg()
    with store_mod.DeskStore(tmp_path / "n.db") as st:
        _upd(st, hd=3, stop=2, anchor="2026-12-09")
        entry["entry"] = {**xe.ENTRY, "order_ref": "desk:e2:SOXL:BUY", "research_id": "e2"}
        plan = exits.position_plan(symbol=SYM, avg_cost="100", store=st, cfg=cfg, now_utc=WED)
        assert "plan_source" not in plan and plan["stop_pct"] == 5.0 and plan["holding_days"] == 2
        assert _codes(xe._poll(st, xe._MD("100"), cfg, WED)) == ["TIME_STOP"]


def test_no_update_rows_leave_the_plan_view_exactly_as_before(tmp_path, entry):
    cfg = xe._cfg()
    with store_mod.DeskStore(tmp_path / "p.db") as st:
        before = exits.position_plan(symbol=SYM, avg_cost="100", store=st, cfg=cfg, now_utc=WED)
        assert "plan_source" not in before and "plan_update" not in before and before["stop_source"] == "decision"
        _upd(st, hd=3, anchor="2026-12-09")
        after = exits.position_plan(symbol=SYM, avg_cost="100", store=st, cfg=cfg, now_utc=WED)
        assert after["plan_source"] == "update" and after["holding_days"] == 3 and after["trading_days_held"] == 0
        assert after["plan_update"]["research_id"] == "rp1" and after["plan_update"]["anchor_ny_date"] == "2026-12-09"
        assert after["time_stop_due"] is False and before["time_stop_due"] is True
        assert {
            k: v
            for k, v in after.items()
            if k not in ("plan_source", "plan_update", "holding_days", "trading_days_held", "time_stop_due", "last_planned_day", "exit_by_utc")
        } == {k: v for k, v in before.items() if k not in ("holding_days", "trading_days_held", "time_stop_due", "last_planned_day", "exit_by_utc")}


def test_unreadable_updates_fall_back_to_the_entry_plan(tmp_path, entry, monkeypatch, caplog):
    cfg = xe._cfg()
    with store_mod.DeskStore(tmp_path / "u.db") as st:
        monkeypatch.setattr(st, "plan_update_overlay", lambda *a, **k: (_ for _ in ()).throw(sqlite3.OperationalError("locked")))
        with caplog.at_level(logging.ERROR, logger="event_desk.exits"):
            assert _codes(xe._poll(st, xe._MD("94"), cfg, WED)) == ["STOP_LOSS", "TIME_STOP"]
        assert any("could not be read" in r.getMessage() for r in caplog.records)


def test_preload_shows_the_effective_plan_and_that_it_was_updated(tmp_path, entry):
    cfg = xe._cfg()
    with store_mod.DeskStore(tmp_path / "pl.db") as st:
        _upd(st, hd=3, stop=4, anchor="2026-12-09")
        ctx = agent._build_preloaded_context(
            event={"event_id": "e", "event_type": "POSITION_EXIT", "symbols": [SYM], "payload": {"symbol": SYM}},
            as_of_utc=WED,
            holdings_for_model=xe._snap(WED),
            market_data=lg._md(st, cfg, lambda: WED),
            store=st,
            cfg=cfg,
            is_replay=False,
        )
        pos = ctx["holdings"]["positions"][0]
        assert pos["stop_pct"] == 4.0 and pos["holding_days"] == 3 and pos["plan_source"] == "update"
        assert pos["plan_update"]["research_id"] == "rp1" and pos["trading_days_held"] == 0


def test_api_shows_the_effective_plan_and_its_source(tmp_path, entry):
    cfg = xe._cfg()
    with store_mod.DeskStore(tmp_path / "a.db") as st:
        st.save_holdings_snapshot(xe._snap(WED))
        ov = api._position_overlay(SYM, st, cfg, WED)
        assert ov["plan_source"] == "entry" and "plan_update" not in ov
        view = api._exit_incidents_view(st, cfg, WED)
        assert view["read_only"] is True
        assert view["effective_plans"] == [
            {
                "symbol": SYM,
                "stop_pct": 5.0,
                "stop_source": "decision",
                "holding_days": 2,
                "trading_days_held": 2,
                "time_stop_due": True,
                "last_planned_day": None,
                "exit_by_utc": None,
                "entry_research_id": "e1",
                "plan_source": "entry",
                "plan_update_research_id": None,
                "plan_update_created_utc": None,
                "plan_update": None,
            }
        ]
        _upd(st, hd=2, stop=3, anchor="2026-12-09", created="2026-12-09T14:30:00+00:00")
        ov = api._position_overlay(SYM, st, cfg, WED)
        assert ov["plan_source"] == "update" and ov["stop_level"] == "97.00"
        ep = api._exit_incidents_view(st, cfg, WED)["effective_plans"][0]
        assert ep["plan_source"] == "update" and ep["plan_update_research_id"] == "rp1"
        assert ep["plan_update_created_utc"] == "2026-12-09T14:30:00+00:00" and ep["stop_source"] == "update"
        assert "avg_cost" not in json.dumps(ep)


# ---------------------------------------------------------------- backfill as of the gap start


def test_backfill_capture_applies_only_updates_created_before_the_gap(tmp_path):
    with store_mod.DeskStore(tmp_path / "bf.db") as st:
        bst._faz_setup(st)  # FAZ entry ord_faz: stop 2.5, holding_days 1, entry 12-15 16:43Z; gap starts 18:10:53Z
        base = bst._capture(st).positions[0]
        assert base.time_anchor is None and base.plan_update is None and base.holding_days == 1 and base.stop_pct == 2.5
        _upd(st, sym="FAZ", key="ord_faz", rid="rA", anchor="2026-12-15", hd=2, stop=2, created="2026-12-15T17:00:00+00:00")
        _upd(st, sym="FAZ", key="ord_faz", rid="rB", anchor="2026-12-15", hd=3, stop=1.5, created="2026-12-15T19:00:00+00:00")
        p = bst._capture(st).positions[0]
        assert p.time_anchor == dt.date(2026, 12, 15) and p.holding_days == 2 and p.stop_pct == 2.0
        assert p.plan_update["research_id"] == "rA"
        gap = {"gap_start": bst.GAP_START, "gap_end": bst.GAP_END}
        t0 = dt.datetime(2026, 12, 15, 18, 10, tzinfo=UTC)
        bars = []
        while t0 < dt.datetime(2026, 12, 15, 20, 55, tzinfo=UTC):
            bars.append(Bar(t0, D("40.2"), D("40.3"), D("39.75"), D("40.1"), "5m"))
            t0 += dt.timedelta(minutes=5)
        cfg = {"profitability": {"default_trailing_stop_pct": 6.0, "default_take_profit_pct": 12.0, "inverse_max_holding_days": 3}}
        assert [t.reason for t in backfill_rules.find_triggers(base, bars, **gap, cfg=cfg, spent={}, peak=D("40.45"))] == ["EOD_EXIT"]
        assert backfill_rules.find_triggers(p, bars, **gap, cfg=cfg, spent={}, peak=D("40.45")) == []  # last day now 12-16
        plan = backfill.exit_plan(p, cfg, dt.datetime(2026, 12, 15, 20, 45, tzinfo=UTC), D("40.45"), D("40.1"))
        assert plan["last_planned_day"] == "2026-12-16" and plan["plan_source"] == "update" and plan["stop_source"] == "update"
        assert "plan_source" not in backfill.exit_plan(base, cfg, dt.datetime(2026, 12, 15, 20, 45, tzinfo=UTC), D("40.45"), D("40.1"))


def test_backfill_time_stop_counts_from_the_anchor():
    pos = PositionState(
        symbol="SOXL",
        qty=D("10"),
        avg_cost=D("40"),
        side="LONG",
        entry_order_ref="o1",
        entry_research_id="r1",
        entry_utc=dt.datetime(2026, 12, 7, 15, 0, tzinfo=UTC),
        stop_pct=6.0,
        holding_days=2,
        peak=D("40"),
        time_anchor=dt.date(2026, 12, 9),
    )
    cfg = {"profitability": {"default_trailing_stop_pct": 6.0, "default_take_profit_pct": 0, "eod_exit_minutes_before_close": 0}}
    gap = {"gap_start": dt.datetime(2026, 12, 9, 4, 0, tzinfo=UTC), "gap_end": dt.datetime(2026, 12, 11, 6, 0, tzinfo=UTC)}
    trig = backfill_rules.find_triggers(pos, [], **gap, cfg=cfg, spent={}, peak=D("40"))
    assert [(t.reason, t.ny_date) for t in trig] == [("TIME_STOP", "2026-12-11")]  # entry plan alone: 12-09 already
    entry_only = PositionState(**{**pos.__dict__, "time_anchor": None})
    days = [t.ny_date for t in backfill_rules.find_triggers(entry_only, [], **gap, cfg=cfg, spent={}, peak=D("40"))]
    assert days == ["2026-12-09", "2026-12-10", "2026-12-11"]


# ---------------------------------------------------------------- B: where it is allowed (worker)


def _exit_event(st, reason="TIME_STOP", *, sym=SYM, codes=None, now=None, **extra_payload) -> dict:
    """A POSITION_EXIT event exactly as the exit monitor's incident drive stores it (W1: its payload names an open
    incident of the symbol's current epoch; the epoch comes from the latest stored snapshot when none is open yet).
    extra_payload / codes are merged into the returned event's payload afterwards."""
    if now is None:
        now = settings.parse_utc(st.latest_holdings_snapshot()["taken_utc"]) + dt.timedelta(seconds=5)
    if st.current_epoch(sym) is None:
        st.sync_epochs_from_snapshot(st.latest_holdings_snapshot(), now, max_age_seconds=120)
    epoch = st.current_epoch(sym)
    base = {"symbol": sym, "reason_code": reason, "entry_order_ref": KEY}
    out = st.record_exit_drive(
        symbol=sym,
        epoch_id=(epoch or {}).get("epoch_id"),
        drive=[(reason, "d", base)],
        redrive=False,
        ny_date=now.astimezone(settings.NY).date().isoformat(),
        rth=True,
        session_id=None,
        now_utc=now,
        market_session="RTH",
    )
    ev = st.get_event(out["inserted"][0][0] if out["inserted"] else out["existing"][0])
    assert ev["payload"]["incident_id"] == out["incident_id"]
    ev["payload"].update(extra_payload)
    if codes is not None:
        ev["payload"]["reason_codes"] = codes
    return ev


def _research(*decisions, status="OK", rid="rp1") -> dict:
    return {"research_id": rid, "status": status, "decisions": list(decisions)}


# a HOLD as a model writes it from the template: the ordinary holding_days 1 / stop_pct 0 are never a plan (R1)
HOLD_PLAN = {"symbol": SYM, "action": "HOLD", "holding_days": 1, "stop_pct": 0.0, "new_holding_days": 2, "new_stop_pct": 4.0}
TEMPLATE_HOLD = {"symbol": SYM, "action": "HOLD", "holding_days": 1, "stop_pct": 0.0, "new_holding_days": None, "new_stop_pct": None}


def _w(st, tmp_path, now=WED):
    clock = lg._Clock(now)
    w = xe._worker(st, xe._cfg(), clock, tmp_path)
    st.save_holdings_snapshot(xe._snap(now))
    return w, clock


def test_worker_accepts_a_valid_plan_and_a_retry_writes_once(tmp_path, entry):
    with store_mod.DeskStore(tmp_path / "ok.db") as st:
        w, _ = _w(st, tmp_path)
        res = w._apply_plan_update(_exit_event(st), _research(HOLD_PLAN), is_replay=False, no_submit=False)
        assert res["accepted"] and res["holding_updated"] and res["stop_updated"]
        rows = st.list_plan_updates()
        assert len(rows) == 1
        r = rows[0]
        assert (r["symbol"], r["entry_key"], r["anchor_ny_date"], r["holding_days"], r["stop_pct"]) == (SYM, KEY, "2026-12-09", 2, "4.0")
        assert (r["prev_holding_days"], r["prev_stop_pct"], r["reason_code"], r["research_id"]) == (2, "5.0", "TIME_STOP", "rp1")
        again = w._apply_plan_update(_exit_event(st), _research(HOLD_PLAN), is_replay=False, no_submit=False)
        # the retry asks for what is now the current plan: R3 refuses both fields before the store's DUPLICATE guard
        assert again["accepted"] is False and len(again["refusals"]) == 2 and len(st.list_plan_updates()) == 1


def test_worker_refuses_a_wider_stop_but_keeps_a_valid_holding_update(tmp_path, entry):
    with store_mod.DeskStore(tmp_path / "wd.db") as st:
        w, _ = _w(st, tmp_path)
        res = w._apply_plan_update(_exit_event(st), _research({**HOLD_PLAN, "new_stop_pct": 7.0}), is_replay=False, no_submit=False)
        assert res["accepted"] and res["holding_updated"] and not res["stop_updated"] and "wider" in res["refusals"][0]
        assert st.list_plan_updates()[0]["stop_pct"] is None
        assert exits.position_plan(symbol=SYM, avg_cost="100", store=st, cfg=xe._cfg(), now_utc=WED)["stop_pct"] == 5.0


def test_worker_cap_of_accepted_updates_per_entry(tmp_path, entry):
    with store_mod.DeskStore(tmp_path / "cap.db") as st:
        w, _ = _w(st, tmp_path)
        for i, stop in enumerate((4.0, 3.0, 2.0)):
            hold = _research({**HOLD_PLAN, "new_stop_pct": stop}, rid=f"r{i}")
            assert w._apply_plan_update(_exit_event(st), hold, is_replay=False, no_submit=False)["accepted"]
        res = w._apply_plan_update(_exit_event(st), _research({**HOLD_PLAN, "new_stop_pct": 1.0}, rid="r9"), is_replay=False, no_submit=False)
        assert res["accepted"] is False and "maximum is 3" in res["refusals"][0] and len(st.list_plan_updates()) == 3


IGNORED = {
    "price exit": (lambda st: _exit_event(st, "STOP_LOSS"), lambda: _research(HOLD_PLAN), {}),
    "take profit": (lambda st: _exit_event(st, "TAKE_PROFIT"), lambda: _research(HOLD_PLAN), {}),
    "re-drive with a price reason": (lambda st: _exit_event(st, codes=["TIME_STOP", "TRAILING_STOP"]), lambda: _research(HOLD_PLAN), {}),
    "BUY decision": (lambda st: _exit_event(st), lambda: _research({**HOLD_PLAN, "action": "BUY", "size_pct": 5}), {}),
    "SELL decision": (lambda st: _exit_event(st), lambda: _research({**HOLD_PLAN, "action": "SELL"}), {}),
    "blocked BUY turned HOLD": (lambda st: _exit_event(st), lambda: _research({**HOLD_PLAN, "blocked_reason": "grounding"}), {}),
    "risk review veto": (lambda st: _exit_event(st), lambda: _research({**HOLD_PLAN, "risk_review": {"verdict": "VETO"}}), {}),
    "other symbol": (lambda st: _exit_event(st), lambda: _research({**HOLD_PLAN, "symbol": "SOXS"}), {}),
    "replay": (lambda st: _exit_event(st), lambda: _research(HOLD_PLAN), {"is_replay": True}),
    "replay mode event": (lambda st: {**_exit_event(st), "replay_mode": 1}, lambda: _research(HOLD_PLAN), {}),
    "backfill": (lambda st: {**_exit_event(st), "source": store_mod.BACKFILL_TRIGGER_SOURCE}, lambda: _research(HOLD_PLAN), {}),
    "manual redo": (lambda st: _exit_event(st, redo_of_event_id="ev_old"), lambda: _research(HOLD_PLAN), {}),
    "no-submit step": (lambda st: _exit_event(st), lambda: _research(HOLD_PLAN), {"no_submit": True}),
    "research failed": (lambda st: _exit_event(st), lambda: _research(HOLD_PLAN, status="FAILED"), {}),
    "entry changed": (lambda st: _exit_event(st, entry_order_ref="desk:old:SOXL:BUY"), lambda: _research(HOLD_PLAN), {}),
    "plain HOLD": (lambda st: _exit_event(st), lambda: _research({**HOLD_PLAN, "new_holding_days": None, "new_stop_pct": None}), {}),
    "template-copy HOLD": (lambda st: _exit_event(st), lambda: _research(TEMPLATE_HOLD), {}),
    "old-style plan in holding_days / stop_pct": (
        lambda st: _exit_event(st),
        lambda: _research({"symbol": SYM, "action": "HOLD", "holding_days": 3, "stop_pct": 2.0}),
        {},
    ),
    "not an exit event": (lambda st: {**_exit_event(st), "event_type": "NEWS"}, lambda: _research(HOLD_PLAN), {}),
}


@pytest.mark.parametrize("case", sorted(IGNORED))
def test_plan_update_is_ignored_outside_its_conditions(tmp_path, entry, case):
    make_event, make_research, kw = IGNORED[case]
    with store_mod.DeskStore(tmp_path / "ig.db") as st:
        w, _ = _w(st, tmp_path)
        res = w._apply_plan_update(make_event(st), make_research(), is_replay=kw.get("is_replay", False), no_submit=kw.get("no_submit", False))
        want = IGNORED_WHY[case]  # each case is refused for its own reason, not by the W1 binding (the event is bound)
        if want is None:
            assert res is None
        else:
            assert res["accepted"] is False and res["holding_updated"] is False and want in res["ignored"], res
        assert st.list_plan_updates() == []


# what each IGNORED case is refused for (None: no plan fields read at all)
IGNORED_WHY = {
    "price exit": "not a time exit",
    "take profit": "not a time exit",
    "re-drive with a price reason": "not a time exit",
    "BUY decision": "not HOLD",
    "SELL decision": "not HOLD",
    "blocked BUY turned HOLD": "blocked BUY",
    "risk review veto": "blocked BUY",
    "other symbol": None,
    "replay": "replay",
    "replay mode event": "replay",
    "backfill": "downtime backfill",
    "manual redo": "manual redo",
    "no-submit step": "--no-submit",
    "research failed": "research status",
    "entry changed": "entry changed",
    "plain HOLD": None,
    "template-copy HOLD": None,
    "old-style plan in holding_days / stop_pct": None,
    "not an exit event": None,
}


@pytest.mark.parametrize("snap_case", ["stale", "disconnected", "not held", "not ibkr", "none"])
def test_plan_update_needs_a_fresh_connected_snapshot_showing_the_symbol_held(tmp_path, entry, snap_case):
    with store_mod.DeskStore(tmp_path / "sn.db") as st:
        w, _ = _w(st, tmp_path)
        ev = _exit_event(st)
        bad = {
            "stale": xe._snap(WED, age_s=121),
            "disconnected": xe._snap(WED, status="DISCONNECTED"),
            "not held": xe._snap(WED, positions=[]),
            "not ibkr": xe._snap(WED, source="unavailable"),
            "none": None,
        }[snap_case]
        if bad is None:
            st._conn.execute("DELETE FROM holdings_snapshots")
        else:
            st.save_holdings_snapshot(bad)
        res = w._apply_plan_update(ev, _research(HOLD_PLAN), is_replay=False, no_submit=False)
        assert res["accepted"] is False and "snapshot" in res["ignored"] and st.list_plan_updates() == []


def test_plan_update_needs_the_lease(tmp_path, entry):
    with store_mod.DeskStore(tmp_path / "ls.db") as st:
        w, _ = _w(st, tmp_path)
        w.release_lease()
        res = w._apply_plan_update(_exit_event(st), _research(HOLD_PLAN), is_replay=False, no_submit=False)
        assert res["accepted"] is False and "lease" in res["ignored"] and st.list_plan_updates() == []


# ---------------------------------------------------------------- G: the incident engine


def test_a_hold_with_an_accepted_plan_update_is_not_counted_and_does_not_escalate():
    inc = {"incident_id": "x", "symbol": SYM, "state": xi.UNDER_REVIEW, "holds": 0, "attempts": 0, "opened_utc": WED.isoformat()}
    cfg = xi.IncidentConfig(max_holds=1)
    plain = xi.apply_event(inc, xi.IncidentEvent(xi.EV_RESEARCH_HOLD), WED, cfg)
    assert plain.new_state == xi.ESCALATED and plain.incident["holds"] == 1  # unchanged behaviour of a plain HOLD
    upd = xi.apply_event(inc, xi.IncidentEvent(xi.EV_RESEARCH_HOLD, plan_updated=True), WED, cfg)
    assert upd.new_state == xi.HOLD_REASSESS and upd.incident["holds"] == 0 and upd.incident["next_review_utc"]
    assert xi.apply_event(inc, xi.IncidentEvent(xi.EV_RESEARCH_HOLD, plan_updated=1), WED, cfg).incident["holds"] == 1


def test_incident_after_an_accepted_holding_update_clears_and_the_reason_returns_on_a_later_date(tmp_path, entry):
    cfg = xe._cfg(hold_review_seconds=1800, max_holds=1)
    md = xe._MD("100")
    with store_mod.DeskStore(tmp_path / "g.db") as st:
        clock = lg._Clock(WED)
        w = xe._worker(st, cfg, clock, tmp_path)
        assert _codes(xe._poll(st, md, cfg, WED)) == ["TIME_STOP"]
        ev = st.claim_next_pending_event(WED)
        w._exit_incident_claimed(ev)
        st.save_holdings_snapshot(xe._snap(WED))
        ctx: dict = {}
        res = w._apply_plan_update(ev, _research({**HOLD_PLAN, "new_stop_pct": None}), is_replay=False, no_submit=False)
        ctx["plan_update_holding_accepted"] = res["holding_updated"]
        w._exit_incident_outcome(ev, _research(HOLD_PLAN), {"orders": []}, xe._snap(WED), ctx)
        st.mark_event_status(ev["event_id"], "DONE", WED)
        inc = xe._incident(st)
        assert inc["state"] == xi.HOLD_REASSESS and inc["holds"] == 0  # (ii) not escalated by max_holds=1
        assert xe._poll(st, md, cfg, WED + dt.timedelta(minutes=29)) == []
        assert st.buy_blocking_incident(SYM) is not None
        clock.now = WED + dt.timedelta(minutes=31)
        assert xe._poll(st, md, cfg, clock.now) == []
        inc = xe._incident(st)
        assert inc["state"] == xi.RESOLVED and inc["resolution"] == xi.CONDITION_CLEARED  # (i) no BUY block for the extension
        assert st.buy_blocking_incident(SYM) is None
        assert xe._poll(st, md, cfg, THU) == []  # day 2 of the new plan
        assert _codes(xe._poll(st, md, cfg, FRI)) == ["TIME_STOP"]  # (iii) the same reason on a later NY date: at once


# ---------------------------------------------------------------- end to end: monitor -> worker -> scripted LLM HOLD


def test_end_to_end_time_stop_hold_with_a_plan_through_the_worker(tmp_path, entry):
    cfg = lg._cfg()
    cfg["profitability"]["eod_exit_minutes_before_close"] = 0
    cfg["exit_incidents"] = {}
    clock = lg._Clock(WED)
    holder: dict = {}

    def snap_now():
        s = lg._snap(clock())
        s["positions"] = [{"symbol": SYM, "quantity": "10", "avg_cost": "100", "sec_type": "STK"}]
        return s

    final = {
        "final": {
            "outcome": "OK",
            "market_view": "trend intact",
            "decisions": [
                {
                    "symbol": SYM,
                    "action": "HOLD",
                    "size_pct": 0,
                    "holding_days": 1,
                    "stop_pct": 0,
                    "new_holding_days": 2,
                    "new_stop_pct": 4.0,
                    "conviction": 0.5,
                    "evidence": ["TIME_STOP"],
                    "rationale": "working; hold one more day with a tighter stop",
                }
            ],
            "no_trade_reason": None,
        }
    }
    calls: list[str] = []

    def caller(system: str, user: str) -> dict:
        calls.append(system)
        return {"text": json.dumps(final), "models": ["test-model"]}

    with store_mod.DeskStore(tmp_path / "e2e.db") as st:
        holder["snap"] = snap_now()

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
        md = MarketDataService(
            store=st,
            quote_fetcher=lambda s: Quote(s, D("100.40"), D("100.50"), D("100.45"), clock(), "ibkr_paper", False, True),
            daily_bars_override={e.symbol: lg._bars(px="100.00") for e in cfg["etfs"]},
        )
        w = worker.DeskWorker(
            cfg=cfg,
            store=st,
            market_data=md,
            executor=ex,
            llm_caller=caller,
            clock=clock,
            kill_switch_path=tmp_path / "STOP_ORDERS",
            baseline_path=tmp_path / "baseline.json",
            lease_ttl_seconds=10**7,
        )
        w.acquire_lease()
        st.save_holdings_snapshot(holder["snap"])

        assert _codes(w.check_exits_once()) == ["TIME_STOP"]
        ev = st.claim_next_pending_event(clock(), worker_instance_id=w.worker_instance_id, lease_generation=w.current_lease_generation())
        out = w.process_event(ev)
        assert calls and "On an EOD_EXIT or TIME_STOP HOLD you may set a new plan" in calls[0]
        assert out["research"]["status"] == "OK" and out["orders"] == [] and ib.placed == []
        rows = st.list_plan_updates()
        assert len(rows) == 1 and rows[0]["holding_days"] == 2 and rows[0]["stop_pct"] == "4.0" and rows[0]["anchor_ny_date"] == "2026-12-09"
        assert rows[0]["research_id"] == out["research"]["research_id"] and rows[0]["event_id"] == ev["event_id"]
        inc = xe._incident(st)
        assert inc["state"] == xi.HOLD_REASSESS and inc["holds"] == 0
        assert st.get_event(ev["event_id"])["status"] == "DONE"

        # a retried run of the same research writes nothing more
        again = w._apply_plan_update(ev, out["research"], is_replay=False, no_submit=False)
        assert again["accepted"] is False and len(st.list_plan_updates()) == 1

        plan = exits.position_plan(symbol=SYM, avg_cost="100", store=st, cfg=cfg, now_utc=clock())
        assert plan["plan_source"] == "update" and plan["stop_pct"] == 4.0 and "last_planned_day" not in plan  # EOD_EXIT off in this cfg
        assert plan["holding_days"] == 2 and plan["trading_days_held"] == 0 and plan["time_stop_due"] is False

        clock.now = THU
        holder["snap"] = snap_now()
        st.save_holdings_snapshot(holder["snap"])
        assert w.check_exits_once() == []  # the old TIME_STOP no longer fires the next day
        clock.now = FRI
        holder["snap"] = snap_now()
        st.save_holdings_snapshot(holder["snap"])
        assert _codes(w.check_exits_once()) == ["TIME_STOP"]  # the new plan's end


def test_end_to_end_a_buy_converted_to_hold_by_the_grounding_gate_writes_no_plan(tmp_path, entry):
    """A BUY on the TIME_STOP run that the grounding gate turns into HOLD keeps the BUY's holding_days / stop_pct and a
    blocked_reason in the stored decision: it is not an AI HOLD and must never become a plan update."""
    cfg = lg._cfg()
    cfg["profitability"]["eod_exit_minutes_before_close"] = 0
    cfg["exit_incidents"] = {}
    clock = lg._Clock(WED)
    snap = lg._snap(clock())
    snap["positions"] = [{"symbol": SYM, "quantity": "10", "avg_cost": "100", "sec_type": "STK"}]
    final = {
        "final": {
            "outcome": "OK",
            "market_view": "add",
            "decisions": [
                {"symbol": SYM, "action": "BUY", "size_pct": 5, "holding_days": 2, "stop_pct": 4, "conviction": 0.5,
                 "new_holding_days": 3, "new_stop_pct": 1,
                 "evidence": ["zzzz_never_seen_anywhere"], "rationale": "add on strength"}
            ],
            "no_trade_reason": None,
        }
    }
    with store_mod.DeskStore(tmp_path / "e2e_buy.db") as st:

        class _Ex(ibkr.PaperExecutor):
            def fetch_snapshot(self, probe_writable=False):
                return {**snap, "taken_utc": clock().isoformat(timespec="seconds")}

        ib = lg._MockIB()
        ex = _Ex(
            port=4002, expected_account="DU1234567", ib_factory=lambda: ib, clock=clock,
            kill_switch_path=tmp_path / "STOP_ORDERS", baseline_path=tmp_path / "baseline.json", cfg=cfg, wait_seconds=0,
        )
        md = MarketDataService(
            store=st,
            quote_fetcher=lambda s: Quote(s, D("100.40"), D("100.50"), D("100.45"), clock(), "ibkr_paper", False, True),
            daily_bars_override={e.symbol: lg._bars(px="100.00") for e in cfg["etfs"]},
        )
        w = worker.DeskWorker(
            cfg=cfg, store=st, market_data=md, executor=ex, llm_caller=lambda *_a, **_k: {"text": json.dumps(final), "models": ["m"]},
            clock=clock, kill_switch_path=tmp_path / "STOP_ORDERS", baseline_path=tmp_path / "baseline.json", lease_ttl_seconds=10**7,
        )
        w.acquire_lease()
        st.save_holdings_snapshot(snap)
        assert _codes(w.check_exits_once()) == ["TIME_STOP"]
        ev = st.claim_next_pending_event(clock(), worker_instance_id=w.worker_instance_id, lease_generation=w.current_lease_generation())
        out = w.process_event(ev)
        stored = st.get_research_detail(out["research"]["research_id"])["decisions"][0]
        assert stored["action"] == "HOLD" and stored["blocked_reason"] and stored["holding_days"] == 2 and stored["stop_pct"] == 4.0
        assert "new_holding_days" not in stored and "new_stop_pct" not in stored  # dropped on the BUY
        assert st.list_plan_updates() == [] and ib.placed == []
        assert xe._incident(st)["holds"] == 1  # a normal, counted HOLD
# ---------------------------------------------------------------- revised rules R1-R6 (independent review 2026-12-18)


def _e2e(tmp_path, decision: dict, name: str) -> dict:
    """monitor TIME_STOP on Wednesday -> worker.process_event -> scripted LLM final with `decision` (the REAL path:
    llm.extract_json -> llm.validate -> store -> worker._apply_plan_update -> incident outcome)."""
    cfg = lg._cfg()
    cfg["profitability"]["eod_exit_minutes_before_close"] = 0
    cfg["exit_incidents"] = {}
    clock = lg._Clock(WED)
    snap = lg._snap(clock())
    snap["positions"] = [{"symbol": SYM, "quantity": "10", "avg_cost": "100", "sec_type": "STK"}]
    final = {"final": {"outcome": "OK", "market_view": "m", "decisions": [decision], "no_trade_reason": None}}
    text = json.dumps(
        final
    )  # a NaN / Infinity is written as the bare literal a model could send; json.loads takes it
    with store_mod.DeskStore(tmp_path / f"{name}.db") as st:

        class _Ex(ibkr.PaperExecutor):
            def fetch_snapshot(self, probe_writable=False):
                return {**snap, "taken_utc": clock().isoformat(timespec="seconds")}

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
        md = MarketDataService(
            store=st,
            quote_fetcher=lambda s: Quote(
                s, D("100.40"), D("100.50"), D("100.45"), clock(), "ibkr_paper", False, True
            ),
            daily_bars_override={e.symbol: lg._bars(px="100.00") for e in cfg["etfs"]},
        )
        w = worker.DeskWorker(
            cfg=cfg,
            store=st,
            market_data=md,
            executor=ex,
            llm_caller=lambda *_a, **_k: {"text": text, "models": ["m"]},
            clock=clock,
            kill_switch_path=tmp_path / "STOP_ORDERS",
            baseline_path=tmp_path / "baseline.json",
            lease_ttl_seconds=10**7,
        )
        w.acquire_lease()
        st.save_holdings_snapshot(snap)
        assert _codes(w.check_exits_once()) == ["TIME_STOP"]
        ev = st.claim_next_pending_event(
            clock(), worker_instance_id=w.worker_instance_id, lease_generation=w.current_lease_generation()
        )
        out = w.process_event(ev)
        assert ib.placed == [] and out["orders"] == []
        return {
            "rows": st.list_plan_updates(),
            "incident": xe._incident(st),
            "stored": st.get_research_detail(out["research"]["research_id"])["decisions"],
            "event": st.get_event(ev["event_id"]),
        }


E2E_BAD_DAYS = ["3", True, 0, -2, 2.5, math.nan, math.inf, [2], {"d": 2}]


@pytest.mark.parametrize("bad", E2E_BAD_DAYS, ids=[repr(x)[:12] for x in E2E_BAD_DAYS])
def test_r1_hostile_new_holding_days_through_the_real_path_refuses_only_that_field(tmp_path, entry, bad):
    dec = {
        **HOLD_PLAN,
        "new_holding_days": bad,
        "new_stop_pct": 4.0,
        "evidence": ["TIME_STOP"],
        "rationale": "r",
    }
    out = _e2e(tmp_path, dec, "bd")
    assert out["stored"][0]["action"] == "HOLD"  # the HOLD itself always stands
    assert (
        len(out["rows"]) == 1
        and out["rows"][0]["holding_days"] is None
        and out["rows"][0]["stop_pct"] == "4.0"
    )
    assert out["incident"]["holds"] == 1  # a stop-only update leaves the HOLD counted
    assert out["event"]["status"] == "DONE"


E2E_BAD_STOP = [True, "1", 0, -1, math.nan, -math.inf, [1], 7.0, 5.0]


@pytest.mark.parametrize("bad", E2E_BAD_STOP, ids=[repr(x)[:12] for x in E2E_BAD_STOP])
def test_r1_hostile_new_stop_pct_through_the_real_path_refuses_only_that_field(tmp_path, entry, bad):
    dec = {
        **HOLD_PLAN,
        "new_holding_days": 2,
        "new_stop_pct": bad,
        "evidence": ["TIME_STOP"],
        "rationale": "r",
    }
    out = _e2e(tmp_path, dec, "bs")
    assert out["stored"][0]["action"] == "HOLD"
    assert (
        len(out["rows"]) == 1 and out["rows"][0]["holding_days"] == 2 and out["rows"][0]["stop_pct"] is None
    )
    assert out["incident"]["holds"] == 0  # an accepted holding update: not counted


def test_r1_template_copy_hold_writes_nothing_and_counts_as_a_hold(tmp_path, entry):
    dec = {
        "symbol": SYM,
        "action": "HOLD",
        "size_pct": 0,
        "holding_days": 1,
        "stop_pct": 0,
        "new_holding_days": None,
        "new_stop_pct": None,
    }
    out = _e2e(tmp_path, {**dec, "conviction": 0.4, "evidence": ["TIME_STOP"], "rationale": "r"}, "tc")
    assert out["rows"] == [] and out["incident"]["holds"] == 1
    old_style = {
        "symbol": SYM,
        "action": "HOLD",
        "holding_days": 3,
        "stop_pct": 2,
        "evidence": ["TIME_STOP"],
        "rationale": "r",
    }
    out = _e2e(tmp_path, old_style, "os")  # holding_days / stop_pct of a HOLD are never a plan
    assert out["rows"] == [] and out["incident"]["holds"] == 1


def test_w3_llm_validate_bounds_the_raw_plan_fields(tmp_path, entry):
    keep = [None, True, 0, 3, -2, 10**30, 2.5, "3", "x" * 40]
    for v in keep:
        clean, _ = llm.validate({"decisions": [{"symbol": SYM, "action": "HOLD", "new_holding_days": v, "new_stop_pct": v}]}, {SYM}, {SYM}, 25)
        assert clean["decisions"][0]["new_holding_days"] is v and clean["decisions"][0]["new_stop_pct"] is v
    replaced = [math.nan, math.inf, -math.inf, [2], {"d": 2}, (1,), "x" * 41, "y" * 100_000, D("2"), object()]
    for v in replaced:
        clean, errors = llm.validate({"decisions": [{"symbol": SYM, "action": "HOLD", "new_holding_days": v, "new_stop_pct": v}]}, {SYM}, {SYM}, 25)
        d = clean["decisions"][0]
        assert errors == [] and d["action"] == "HOLD" and d["new_holding_days"] == d["new_stop_pct"] == "<invalid>"
        json.dumps(clean, allow_nan=False)
    dec = plan_update.evaluate(
        reason_code="TIME_STOP", raw_holding_days="<invalid>", raw_stop_pct="<invalid>", current_stop_pct=5.0, accepted_so_far=0,
        current_last_day=TUE_D, last_day_for=_last_for(), anchor_day=WED_D,
    )
    assert dec.requested and not dec.accepted and len(dec.refusals) == 2  # still a refused request
    # the real path with a bare NaN literal from the model: the stored research detail is strict JSON
    out = _e2e(tmp_path, {**HOLD_PLAN, "new_holding_days": math.nan, "new_stop_pct": math.inf, "evidence": ["TIME_STOP"], "rationale": "r"}, "w3")
    assert out["stored"][0]["new_holding_days"] == "<invalid>" and out["rows"] == [] and out["incident"]["holds"] == 1
    json.dumps(out["stored"], allow_nan=False)
    assert not hasattr(api, "_json_safe")


def _soxs_worker(st, tmp_path, now, ent):
    cfg = xe._cfg()
    clock = lg._Clock(now)
    w = xe._worker(st, cfg, clock, tmp_path)
    st.save_holdings_snapshot(
        xe._snap(now, positions=[{"symbol": "SOXS", "quantity": "10", "avg_cost": "100", "sec_type": "STK"}])
    )
    return w, clock, cfg


@pytest.mark.parametrize("entry_days", [2, 5])
def test_r2_no_sequence_of_updates_holds_an_inverse_fund_longer_than_the_cap_from_its_entry(
    tmp_path, monkeypatch, entry_days
):
    ent = {**xe.ENTRY, "order_ref": "desk:e1:SOXS:BUY", "holding_days": entry_days}
    monkeypatch.setattr(
        exits, "_latest_entry_for_symbol", lambda store, sym: dict(ent) if sym == "SOXS" else None
    )
    cap_day = dt.date(2026, 12, 9)  # inverse_max_holding_days 3 counted from the Monday entry: Wednesday
    with store_mod.DeskStore(tmp_path / f"r2_{entry_days}.db") as st:
        w, clock, cfg = _soxs_worker(st, tmp_path, WED, ent)
        assert cfg["profitability"]["inverse_max_holding_days"] == 3
        k = 0
        for day in (WED, THU, FRI, FRI + dt.timedelta(days=3)):
            clock.now = day
            st.save_holdings_snapshot(
                xe._snap(
                    day,
                    positions=[{"symbol": "SOXS", "quantity": "10", "avg_cost": "100", "sec_type": "STK"}],
                )
            )
            for n in (3, 2, 1, 3):
                k += 1
                ev = _exit_event(st, "TIME_STOP", sym="SOXS", entry_order_ref="desk:e1:SOXS:BUY")
                w._apply_plan_update(
                    ev,
                    _research(
                        {**HOLD_PLAN, "symbol": "SOXS", "new_holding_days": n, "new_stop_pct": None},
                        rid=f"s{k}",
                    ),
                    is_replay=False,
                    no_submit=False,
                )
                eff = exits.effective_plan(
                    store=st,
                    symbol="SOXS",
                    entry=ent,
                    avg_cost="100",
                    default_stop=6.0,
                    side="SHORT",
                    inverse_cap_days=3,
                )
                assert eff["last_day"] <= cap_day
        # due Thursday, as at HEAD at the latest (the bound review events above already hold the monitor's daily keys, so
        # the plan view is asked instead of a poll)
        assert exits.position_plan(symbol="SOXS", avg_cost="100", store=st, cfg=cfg, now_utc=THU)["time_stop_due"] is True
        # a directly written row cannot loosen it either
        _upd(
            st,
            sym="SOXS",
            key="desk:e1:SOXS:BUY",
            rid="direct",
            anchor="2026-12-10",
            hd=3,
            created="2026-12-10T15:00:00+00:00",
        )
        eff = exits.effective_plan(
            store=st,
            symbol="SOXS",
            entry=ent,
            avg_cost="100",
            default_stop=6.0,
            side="SHORT",
            inverse_cap_days=3,
        )
        assert eff["anchor"] is None and eff["max_days"] == 3 and eff["last_day"] == cap_day


def test_r2_a_long_fund_still_extends_from_the_anchor(tmp_path, entry):
    with store_mod.DeskStore(tmp_path / "long.db") as st:
        _upd(st, anchor="2026-12-09", hd=3)
        eff = exits.effective_plan(
            store=st,
            symbol=SYM,
            entry=xe.ENTRY,
            avg_cost="100",
            default_stop=6.0,
            side="LONG",
            inverse_cap_days=3,
        )
        assert eff["anchor"] == WED_D and eff["max_days"] == 3 and eff["last_day"] == dt.date(2026, 12, 11)


TUE_EOD = dt.datetime(2026, 12, 8, 20, 50, tzinfo=UTC)  # Tuesday 15:50 New York: the entry's last planned day


def test_r3_eod_exit_new_holding_days_1_is_no_update_and_the_hold_is_counted(tmp_path, entry):
    with store_mod.DeskStore(tmp_path / "r3e.db") as st:
        w, _ = _w(st, tmp_path, now=TUE_EOD)
        res = w._apply_plan_update(
            _exit_event(st, "EOD_EXIT"),
            _research({**HOLD_PLAN, "new_holding_days": 1, "new_stop_pct": None}),
            is_replay=False,
            no_submit=False,
        )
        assert (
            res["accepted"] is False and res["holding_updated"] is False and "not later" in res["refusals"][0]
        )
        assert st.list_plan_updates() == []
        res = w._apply_plan_update(
            _exit_event(st, "EOD_EXIT"),
            _research({**HOLD_PLAN, "new_holding_days": 2, "new_stop_pct": None}, rid="r2"),
            is_replay=False,
            no_submit=False,
        )
        assert res["holding_updated"] is True and st.list_plan_updates()[0]["anchor_ny_date"] == "2026-12-08"


def test_r3_time_stop_new_holding_days_1_makes_today_the_last_day_once(tmp_path, entry):
    cfg = xe._cfg()
    with store_mod.DeskStore(tmp_path / "r3t.db") as st:
        w, _ = _w(st, tmp_path)
        one = {**HOLD_PLAN, "new_holding_days": 1, "new_stop_pct": None}
        assert (
            w._apply_plan_update(_exit_event(st), _research(one), is_replay=False, no_submit=False)[
                "holding_updated"
            ]
            is True
        )
        again = w._apply_plan_update(
            _exit_event(st), _research(one, rid="r2"), is_replay=False, no_submit=False
        )
        assert (
            again["accepted"] is False and len(st.list_plan_updates()) == 1
        )  # the same day again is no update
        assert xe._poll(st, xe._MD("100"), cfg, WED) == []
        assert _codes(xe._poll(st, xe._MD("100"), cfg, THU)) == ["TIME_STOP"]


def test_r4_stop_loss_and_time_stop_on_one_poll_ignore_the_plan_and_count_the_hold(tmp_path, entry):
    cfg = xe._cfg(hold_review_seconds=1800, max_holds=5)
    with store_mod.DeskStore(tmp_path / "r4.db") as st:
        clock = lg._Clock(WED)
        w = xe._worker(st, cfg, clock, tmp_path)
        out = xe._poll(st, xe._MD("94"), cfg, WED)
        assert sorted(_codes(out)) == ["STOP_LOSS", "TIME_STOP"]
        claimed = [st.claim_next_pending_event(WED), st.claim_next_pending_event(WED)]
        ev = next(e for e in claimed if e["payload"]["reason_code"] == "TIME_STOP")
        assert "STOP_LOSS" not in (ev["payload"].get("reason_codes") or [])  # only the incident knows
        w._exit_incident_claimed(ev)
        st.save_holdings_snapshot(xe._snap(WED))
        res = w._apply_plan_update(ev, _research(HOLD_PLAN), is_replay=False, no_submit=False)
        assert res["accepted"] is False and "STOP_LOSS" in res["ignored"] and st.list_plan_updates() == []
        no_iid = {**ev, "payload": {k: v for k, v in ev["payload"].items() if k != "incident_id"}}
        res = w._apply_plan_update(no_iid, _research(HOLD_PLAN, rid="r2"), is_replay=False, no_submit=False)
        assert res["accepted"] is False and "names no exit incident" in res["ignored"]  # W1: no fallback to another incident
        holds = xe._incident(st)["holds"]
        w._exit_incident_outcome(
            ev, _research(HOLD_PLAN), {"orders": []}, xe._snap(WED), {"plan_update_holding_accepted": False}
        )
        assert xe._incident(st)["holds"] == holds + 1


def test_r4_an_unreadable_incident_ignores_the_plan(tmp_path, entry, monkeypatch):
    with store_mod.DeskStore(tmp_path / "r4u.db") as st:
        w, _ = _w(st, tmp_path)
        monkeypatch.setattr(st, "get_exit_incident", lambda iid: None)
        res = w._apply_plan_update(
            _exit_event(st, incident_id="inc_gone"), _research(HOLD_PLAN), is_replay=False, no_submit=False
        )
        assert (
            res["accepted"] is False and "cannot be read" in res["ignored"] and st.list_plan_updates() == []
        )


def _desk_entry_fill(st):
    xe._buy_row(st, KEY, created=xe.MON - dt.timedelta(minutes=30))
    xe._fill(st, KEY, "fb1", 10, "100", xe.MON - dt.timedelta(minutes=29))
    st.sync_epochs_from_fills(xe.MON)
    assert st.current_epoch(SYM)["epoch_id"] == "ep:SOXL:1"


def test_r5_a_manual_rebuy_after_the_desk_sold_never_inherits_an_old_update(tmp_path, entry):
    cfg = xe._cfg()
    with store_mod.DeskStore(tmp_path / "r5.db") as st:
        _desk_entry_fill(st)
        _upd(st, anchor="2026-12-09", hd=3, stop=2, created="2026-12-09T14:30:00+00:00", epoch="ep:SOXL:1")
        assert (
            exits.position_plan(symbol=SYM, avg_cost="100", store=st, cfg=cfg, now_utc=WED)["plan_source"]
            == "update"
        )
        sold = WED + dt.timedelta(minutes=6)
        xe._sell_row(st, "desk:s1:SOXL:SELL", created=WED + dt.timedelta(minutes=5))
        st.update_order_state("desk:s1:SOXL:SELL", status="SUBMITTED")
        xe._fill(st, "desk:s1:SOXL:SELL", "fs1", 10, "101", sold)
        st.sync_epochs_from_fills(sold)
        # a manual re-buy at the broker: the snapshot still shows shares, so the epoch and the entry key stay the same
        st.sync_epochs_from_snapshot(
            xe._snap(WED + dt.timedelta(minutes=10)), WED + dt.timedelta(minutes=10), max_age_seconds=120
        )
        assert st.current_epoch_token(SYM) == "ep:SOXL:1" and st.last_flat_utc(SYM) == sold
        plan = exits.position_plan(
            symbol=SYM, avg_cost="100", store=st, cfg=cfg, now_utc=WED + dt.timedelta(minutes=15)
        )
        assert "plan_source" not in plan and plan["stop_pct"] == 5.0 and plan["holding_days"] == 2
        assert st.plan_update_overlay(SYM, KEY) is None
        assert (
            st.plan_update_overlay(SYM, KEY, as_of_utc=WED + dt.timedelta(minutes=1))["count"] == 1
        )  # before the sale it applied


def test_r5_the_epoch_must_match_and_an_unknown_epoch_falls_back_to_the_flat_time(tmp_path, entry):
    with store_mod.DeskStore(tmp_path / "r5e.db") as st:
        _desk_entry_fill(st)
        _upd(st, rid="old_epoch", hd=3, created="2026-12-09T14:30:00+00:00", epoch="ep:SOXL:0")
        assert st.plan_update_overlay(SYM, KEY) is None
        _upd(st, rid="unknown_epoch", hd=3, created="2026-12-09T14:31:00+00:00", epoch=None)
        ov = st.plan_update_overlay(SYM, KEY)
        assert ov["count"] == 1 and ov["latest"]["research_id"] == "unknown_epoch" and ov["raw_count"] == 2
        _upd(st, rid="this_epoch", hd=3, created="2026-12-09T14:32:00+00:00", epoch="ep:SOXL:1")
        assert st.plan_update_overlay(SYM, KEY)["count"] == 2
        assert st.plan_update_write_basis(SYM, KEY)[0] == 3  # the cap counts every row of the entry key


def test_r5_the_worker_records_the_open_epoch(tmp_path, entry):
    with store_mod.DeskStore(tmp_path / "r5w.db") as st:
        _desk_entry_fill(st)
        w, _ = _w(st, tmp_path)
        assert w._apply_plan_update(_exit_event(st), _research(HOLD_PLAN), is_replay=False, no_submit=False)[
            "accepted"
        ]
        assert st.list_plan_updates()[0]["epoch_id"] == "ep:SOXL:1" == xe._incident(st)["epoch_id"]


def test_r6_the_open_trade_chart_stop_is_the_effective_stop(tmp_path, entry):
    cfg = xe._cfg()
    trade = {
        "symbol": SYM,
        "status": "OPEN",
        "avg_cost": "100",
        "legs": [{"action": "BUY", "research_id": "e1", "order_ref": KEY}],
    }
    with store_mod.DeskStore(tmp_path / "r6.db") as st:
        st.save_holdings_snapshot(xe._snap(WED))
        assert api._trade_levels(trade, st, cfg)["stop"] == {
            "price": "95.00",
            "pct": 5.0,
            "source": "decision",
        }  # the live entry's stop
        _upd(st, hd=None, stop=3, created="2026-12-09T14:30:00+00:00")
        assert api._trade_levels(trade, st, cfg)["stop"] == {"price": "97.00", "pct": 3.0, "source": "update"}
        plan = exits.position_plan(symbol=SYM, avg_cost="100", store=st, cfg=cfg, now_utc=WED)
        assert plan["stop_level"] == "97.00"  # the line matches the monitor
        closed = api._trade_levels({**trade, "status": "CLOSED"}, st, cfg)["stop"]
        assert (
            closed["source"] == "default"
        )  # a closed trade keeps the entry-decision rule (no decision row here)


def test_r6_eod_followup_names_the_extension_not_the_next_day_time_stop(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(
        exits, "_latest_entry_for_symbol", lambda store, sym: dict(UPRO_ENTRY) if sym == "UPRO" else None
    )
    with store_mod.DeskStore(tmp_path / "r6f.db") as st:
        assert _codes(_upro_poll(st, FRI_CLOSE - dt.timedelta(minutes=10))) == ["EOD_EXIT"]
        with caplog.at_level(logging.WARNING, logger="event_desk.exits"):
            _upro_poll(st, FRI_CLOSE + dt.timedelta(minutes=6))
        plain = [r.getMessage() for r in caplog.records if "still holding" in r.getMessage()]
        assert plain and "the next-day TIME_STOP asks again" in plain[0]
        caplog.clear()
        _upd(
            st,
            sym="UPRO",
            key="desk:r1:UPRO:BUY",
            anchor="2026-12-11",
            hd=2,
            reason="EOD_EXIT",
            created="2026-12-11T20:52:00+00:00",
        )
        with caplog.at_level(logging.WARNING, logger="event_desk.exits"):
            _upro_poll(st, FRI_CLOSE + dt.timedelta(minutes=7))
        msgs = [r.getMessage() for r in caplog.records if "still holding" in r.getMessage()]
        assert (
            msgs and "extended the position to 2026-12-14" in msgs[0] and "next-day TIME_STOP" not in msgs[0]
        )


# ---------------------------------------------------------------- final round W1-W4 (second independent review 2026-12-18)


def test_w1_a_first_time_drive_stores_its_incident_id_and_the_per_day_fallback_none(tmp_path, entry, monkeypatch):
    cfg = xe._cfg()
    with store_mod.DeskStore(tmp_path / "w1p.db") as st:
        out = xe._poll(st, xe._MD("100"), cfg, WED)
        inc = xe._incident(st)
        assert _codes(out) == ["TIME_STOP"] and not out[0].get("redrive") and out[0]["incident_id"] == inc["incident_id"]
        ev = st.get_event(out[0]["event_id"])
        assert ev["payload"]["incident_id"] == inc["incident_id"] and inc["epoch_id"] == st.current_epoch(SYM)["epoch_id"]
    with store_mod.DeskStore(tmp_path / "w1f.db") as st:
        monkeypatch.setattr(exits, "_drive_incident", lambda **_k: (_ for _ in ()).throw(RuntimeError("drive failed")))
        out = xe._poll(st, xe._MD("100"), cfg, WED)
        assert _codes(out) == ["TIME_STOP"] and "incident_id" not in out[0]
        ev = st.get_event(out[0]["event_id"])
        assert "incident_id" not in ev["payload"] and st.list_exit_incidents(symbol=SYM) == []
        w, _ = _w(st, tmp_path)
        res = w._apply_plan_update(ev, _research(HOLD_PLAN), is_replay=False, no_submit=False)
        assert res["accepted"] is False and "names no exit incident" in res["ignored"] and st.list_plan_updates() == []


def _sql(st, sql, *args):
    st._conn.execute(sql, args)


W1_BREAK = {
    "(a) no incident_id": (lambda st, ev: ev["payload"].pop("incident_id"), "names no exit incident"),
    "(a) unknown incident": (lambda st, ev: ev["payload"].update(incident_id="xi_unknown"), "cannot be read"),
    "(a) incident of another symbol": (
        lambda st, ev: _sql(st, "UPDATE position_exit_incidents SET symbol = 'SOXS' WHERE incident_id = ?", ev["payload"]["incident_id"]),
        "cannot be read for SOXL",
    ),
    "(b) resolved": (
        lambda st, ev: _sql(st, "UPDATE position_exit_incidents SET state = 'RESOLVED' WHERE incident_id = ?", ev["payload"]["incident_id"]),
        "not open",
    ),
    "(b) unknown state": (
        lambda st, ev: _sql(st, "UPDATE position_exit_incidents SET state = 'WHATEVER' WHERE incident_id = ?", ev["payload"]["incident_id"]),
        "not open",
    ),
    "(c) incident epoch NULL": (
        lambda st, ev: _sql(st, "UPDATE position_exit_incidents SET epoch_id = NULL WHERE incident_id = ?", ev["payload"]["incident_id"]),
        "not the open epoch",
    ),
    "(c) incident of an older epoch": (
        lambda st, ev: _sql(st, "UPDATE position_exit_incidents SET epoch_id = 'ep:SOXL:0' WHERE incident_id = ?", ev["payload"]["incident_id"]),
        "not the open epoch",
    ),
    "(c) no open epoch": (lambda st, ev: _sql(st, "DELETE FROM position_epochs"), "not the open epoch"),
    "(d) price reason in the event": (lambda st, ev: ev["payload"].update(reason_codes=["TIME_STOP", "STOP_LOSS"]), "not a time exit"),
}


@pytest.mark.parametrize("case", sorted(W1_BREAK))
def test_w1_a_plan_update_binds_only_to_its_open_incident_of_the_current_epoch(tmp_path, entry, case):
    breaker, why = W1_BREAK[case]
    with store_mod.DeskStore(tmp_path / "w1.db") as st:
        w, _ = _w(st, tmp_path)
        ev = _exit_event(st)
        breaker(st, ev)
        res = w._apply_plan_update(ev, _research(HOLD_PLAN), is_replay=False, no_submit=False)
        assert res["accepted"] is False and res["holding_updated"] is False and why in res["ignored"], res
        assert st.list_plan_updates() == []
    with store_mod.DeskStore(tmp_path / "w1ok.db") as st:  # the same event unbroken is accepted
        w, _ = _w(st, tmp_path)
        assert w._apply_plan_update(_exit_event(st), _research(HOLD_PLAN), is_replay=False, no_submit=False)["accepted"] is True


def test_w1_d_a_price_reason_recorded_today_on_the_bound_incident_refuses(tmp_path, entry):
    with store_mod.DeskStore(tmp_path / "w1d.db") as st:
        w, _ = _w(st, tmp_path)
        ev = _exit_event(st)
        _exit_event(st, "TRAILING_STOP")  # a second reason the same day on the same open incident
        assert "TRAILING_STOP" in xe._incident(st)["reasons_by_date"]["2026-12-09"]
        res = w._apply_plan_update(ev, _research(HOLD_PLAN), is_replay=False, no_submit=False)
        assert res["accepted"] is False and "TRAILING_STOP" in res["ignored"] and st.list_plan_updates() == []


def test_w1_e_an_event_from_before_the_symbol_was_last_flat_refuses(tmp_path, entry):
    with store_mod.DeskStore(tmp_path / "w1e.db") as st:
        _desk_entry_fill(st)
        w, clock = _w(st, tmp_path)
        ev = _exit_event(st)  # created WED 14:40, incident of ep:SOXL:1
        sold = WED + dt.timedelta(minutes=6)
        xe._sell_row(st, "desk:s1:SOXL:SELL", created=WED + dt.timedelta(minutes=5))
        st.update_order_state("desk:s1:SOXL:SELL", status="SUBMITTED")
        xe._fill(st, "desk:s1:SOXL:SELL", "fs1", 10, "101", sold)
        st.sync_epochs_from_fills(sold)
        later = WED + dt.timedelta(minutes=10)
        st.sync_epochs_from_snapshot(xe._snap(later), later, max_age_seconds=120)  # a manual re-buy: same epoch, same key
        assert st.current_epoch_token(SYM) == "ep:SOXL:1" == "ep:SOXL:" + xe._incident(st)["epoch_id"].split(":")[-1]
        assert xe._incident(st)["state"] in xi.OPEN_STATES and st.last_flat_utc(SYM) == sold
        clock.now = WED + dt.timedelta(minutes=15)
        st.save_holdings_snapshot(xe._snap(clock.now))
        res = w._apply_plan_update(ev, _research(HOLD_PLAN), is_replay=False, no_submit=False)
        assert res["accepted"] is False and "last flat" in res["ignored"] and st.list_plan_updates() == []
        unparsable = {**ev, "created_utc": "not a time"}
        res = w._apply_plan_update(unparsable, _research(HOLD_PLAN, rid="r2"), is_replay=False, no_submit=False)
        assert res["accepted"] is False and "last flat" in res["ignored"] and st.list_plan_updates() == []


def test_w1_a_refused_binding_leaves_the_hold_counted(tmp_path, entry):
    cfg = xe._cfg(hold_review_seconds=1800, max_holds=5)
    with store_mod.DeskStore(tmp_path / "w1h.db") as st:
        clock = lg._Clock(WED)
        w = xe._worker(st, cfg, clock, tmp_path)
        assert _codes(xe._poll(st, xe._MD("100"), cfg, WED)) == ["TIME_STOP"]
        ev = st.claim_next_pending_event(WED)
        w._exit_incident_claimed(ev)
        st.save_holdings_snapshot(xe._snap(WED))
        _sql(st, "UPDATE position_exit_incidents SET epoch_id = NULL WHERE incident_id = ?", ev["payload"]["incident_id"])
        ctx: dict = {}
        res = w._apply_plan_update(ev, _research(HOLD_PLAN), is_replay=False, no_submit=False)
        ctx["plan_update_holding_accepted"] = res["holding_updated"]
        holds = xe._incident(st)["holds"]
        w._exit_incident_outcome(ev, _research(HOLD_PLAN), {"orders": []}, xe._snap(WED), ctx)
        assert res["accepted"] is False and xe._incident(st)["holds"] == holds + 1 and st.list_plan_updates() == []


def test_w2_an_inverse_fund_past_its_cap_is_never_moved_to_another_past_day(tmp_path, monkeypatch):
    # SOXS bought Monday with holding_days 2 (last day Tuesday), inverse cap 3 from the entry (Wednesday). A Thursday
    # TIME_STOP review asking 3 more days is capped back to Wednesday: later than Tuesday, but still before Thursday.
    ent = {**xe.ENTRY, "order_ref": "desk:e1:SOXS:BUY", "holding_days": 2}
    monkeypatch.setattr(exits, "_latest_entry_for_symbol", lambda store, sym: dict(ent) if sym == "SOXS" else None)
    with store_mod.DeskStore(tmp_path / "w2.db") as st:
        w, clock, cfg = _soxs_worker(st, tmp_path, THU, ent)
        ev = _exit_event(st, "TIME_STOP", sym="SOXS", entry_order_ref="desk:e1:SOXS:BUY")
        hold = {**HOLD_PLAN, "symbol": "SOXS", "new_holding_days": 3, "new_stop_pct": None}
        res = w._apply_plan_update(ev, _research(hold), is_replay=False, no_submit=False)
        assert res["accepted"] is False and res["holding_updated"] is False and "would still be due" in res["refusals"][0]
        assert st.list_plan_updates() == []
        # a valid tighter stop on the same HOLD still applies (the refusal is per field)
        res = w._apply_plan_update(ev, _research({**hold, "new_stop_pct": 4.0}, rid="r2"), is_replay=False, no_submit=False)
        assert res["accepted"] and res["holding_updated"] is False and res["stop_updated"]
        assert st.list_plan_updates()[0]["holding_days"] is None


def test_w2_pure_the_time_reason_must_not_be_due_after_the_update():
    # an overdue EOD_EXIT review (last day Tuesday, review Wednesday): 1 makes Wednesday the last day, so EOD_EXIT is
    # still due today: refused; 2 moves it to Thursday
    late = _ev(reason="EOD_EXIT", hd=1, cur_last=TUE_D)
    assert not late.accepted and "would still be due" in late.refusals[0]
    assert _ev(reason="EOD_EXIT", hd=2, cur_last=TUE_D).holding_days == 2
    # TIME_STOP: the anchor day itself as the last day is enough (TIME_STOP counts from the anchor)
    assert _ev(reason="TIME_STOP", hd=1, cur_last=TUE_D).holding_days == 1
    # capped to a past day that is later than the current one: refused
    capped = _ev(hd=3, cur_last=dt.date(2026, 12, 7), last_for=lambda n: TUE_D)
    assert not capped.accepted and "would still be due" in capped.refusals[0]
    # no anchor day: refused (fail closed)
    assert "anchor day is unknown" in _ev(hd=2, anchor=None).refusals[0]


def test_w4_max_plan_updates_0_is_the_off_switch(tmp_path, entry, caplog):
    assert plan_update.load_limits({"max_plan_updates": 0}) == (plan_update.PlanLimits(max_updates=0), [])
    for bad in (-1, True, "0", 0.5):
        assert plan_update.load_limits({"max_plan_updates": bad})[0].max_updates == 3
    text = settings.CONFIG.read_text(encoding="utf-8")
    off = tmp_path / "desk.toml"
    off.write_text(text.replace("max_plan_updates = 3", "max_plan_updates = 0"), encoding="utf-8")
    with caplog.at_level(logging.ERROR, logger="event_desk.settings"):
        cfg_off = settings.load(off)
    assert cfg_off["profitability"]["max_plan_updates"] == 0 and not [r for r in caplog.records if "max_plan" in r.getMessage()]
    assert plan_update.load_limits(cfg_off["profitability"])[0].max_updates == 0
    cfg = xe._cfg(hold_review_seconds=1800, max_holds=5)
    with store_mod.DeskStore(tmp_path / "w4.db") as st:
        clock = lg._Clock(WED)
        w = xe._worker(st, cfg, clock, tmp_path)
        assert _codes(xe._poll(st, xe._MD("100"), cfg, WED)) == ["TIME_STOP"]
        ev = st.claim_next_pending_event(WED)
        w._exit_incident_claimed(ev)
        st.save_holdings_snapshot(xe._snap(WED))
        before = exits.position_plan(symbol=SYM, avg_cost="100", store=st, cfg=cfg, now_utc=WED)
        w.cfg["profitability"]["max_plan_updates"] = 0
        res = w._apply_plan_update(ev, _research(HOLD_PLAN), is_replay=False, no_submit=False)
        assert res["accepted"] is False and res["holding_updated"] is False and "the maximum is 0" in res["refusals"][0]
        holds = xe._incident(st)["holds"]
        w._exit_incident_outcome(ev, _research(HOLD_PLAN), {"orders": []}, xe._snap(WED), {"plan_update_holding_accepted": res["holding_updated"]})
        assert xe._incident(st)["holds"] == holds + 1 and st.list_plan_updates() == []
        after = exits.position_plan(symbol=SYM, avg_cost="100", store=st, cfg=cfg, now_utc=WED)
        assert after == before and "plan_source" not in after and after["stop_pct"] == 5.0 and after["time_stop_due"] is True
        w.cfg["profitability"]["max_plan_updates"] = 3  # the same HOLD is accepted with the switch on
        assert w._apply_plan_update(ev, _research(HOLD_PLAN, rid="on"), is_replay=False, no_submit=False)["accepted"] is True
