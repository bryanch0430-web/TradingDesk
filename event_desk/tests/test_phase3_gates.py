"""Phase 3 integration step 2: the BUY gates at risk and at the submit gate (exit incident block, epoch token,
BUY parameters, new-position cutoff), section G withdrawn (Inactive broker orders are not working), and the read-only
exit incident API view.

Offline only: tmp SQLite, a fake clock, fake market data and fake IB gateways that behave like ib_async 2.1.0
(openTrades() hides the DoneStates, Inactive included; trades() lists every trade of the session)."""

from __future__ import annotations

import datetime as dt
import json
import logging
import math
import re
from decimal import Decimal
from pathlib import Path

import pytest

from event_desk import api, authz, exits, ibkr, risk, settings
from event_desk import calendar as cal
from event_desk.market_data import MarketDataService
from event_desk.tests import test_phase1_lease_gate as lg
from event_desk.tests import test_phase2_broker_state as bs
from event_desk.tests import test_phase3_exit_engine as xe

UTC = dt.timezone.utc
NOW = lg.NOW  # Monday 2026-12-07 10:00 ET, regular session (close 16:00 ET = 21:00 UTC)
SYM = "SOXL"
PKG = Path(__file__).resolve().parent.parent
GOOD_BUY = {"symbol": SYM, "action": "BUY", "size_pct": 5, "holding_days": 5, "stop_pct": 5}


# ---------------------------------------------------------------- helpers


def _risk(st, cfg, now, *, proposal=None, event=None, snap=None):
    snap = snap if snap is not None else lg._snap(now)
    st.save_holdings_snapshot(snap)
    clock = lg._Clock(now)
    return risk.evaluate_and_reserve(
        research_run={"research_id": f"res_{now.timestamp():.0f}", "status": "OK", "started_utc": now.isoformat(timespec="seconds")},
        event=event or {"event_id": f"ev_{now.timestamp():.0f}", "event_type": "NEWS", "source": "cnbc_top", "payload": {}},
        proposals=[dict(proposal or GOOD_BUY)],
        holdings_snapshot=snap,
        market_data=lg._md(st, cfg, clock),
        store=st,
        cfg=cfg,
        now_utc=now,
        baseline_path=Path(st.db_path).parent / "baseline.json",
    )


def _only_check(rk) -> dict:
    assert len(rk["risk_checks"]) == 1, rk["risk_checks"]
    return rk["risk_checks"][0]


def _open_epoch(st, now, qty="10"):
    st.sync_epochs_from_snapshot(xe._snap(now, qty=qty), now, max_age_seconds=120)
    assert st.current_epoch(SYM) is not None


def _open_incident(st, now, monkeypatch):
    """An open STOP_LOSS incident of SOXL in its current epoch, opened by the exit monitor (entry 100, mark 94)."""
    monkeypatch.setattr(exits, "_latest_entry_for_symbol", lambda store, sym: dict(xe.ENTRY) if sym == SYM else None)
    xe._poll(st, xe._MD("94"), xe._cfg(), now, snap=xe._snap(now))
    inc = st.buy_blocking_incident(SYM)
    assert inc is not None and inc["state"] != "RESOLVED"
    return inc


def _submit(st, cfg, clock, tmp_path, ib, intent):
    return lg._executor(ib, clock, cfg, tmp_path, lease_checker=lambda _n: None).submit_order(intent, st)


# ---------------------------------------------------------------- B: BUY block while an exit incident is open


def test_buy_rejected_at_risk_while_an_incident_of_the_current_epoch_is_open(tmp_path, monkeypatch):
    cfg = lg._cfg()
    with bs._db(tmp_path) as st:
        _open_epoch(st, NOW)
        _open_incident(st, NOW, monkeypatch)
        rk = _risk(st, cfg, NOW)
        chk = _only_check(rk)
        assert chk["decision_status"] == "REJECTED" and ibkr.EXIT_INCIDENT_BUY_CODE in chk["reasons"][0]
        assert rk["orders"] == [] and st.list_orders() == [] and st.active_reserved_notional() == 0


def test_buy_block_comes_before_any_deferral(tmp_path, monkeypatch):
    sat = dt.datetime(2026, 12, 5, 15, 0, tzinfo=UTC)  # Saturday: an off-hours BUY would be DEFER_TO_RTH
    cfg = lg._cfg()
    with bs._db(tmp_path) as st:
        monkeypatch.setattr(st, "buy_blocking_incident", lambda sym: {"incident_id": "inc_x", "state": "TRIGGERED", "epoch_id": "ep:SOXL:1"})
        rk = _risk(st, cfg, sat)
        assert _only_check(rk)["decision_status"] == "REJECTED" and rk["deferred"] is False
        assert [e for e in st.list_events_by_type("REVALIDATE_RTH")] == []


def test_buy_allowed_after_the_incident_is_resolved(tmp_path, monkeypatch):
    cfg = lg._cfg()
    with bs._db(tmp_path) as st:
        _open_epoch(st, NOW)
        _open_incident(st, NOW, monkeypatch)
        later = NOW + dt.timedelta(minutes=1)
        flat = xe._flat_pair(st, later)
        assert exits.resolve_closed_incidents(st, flat, later, exits.incident_config(xe._cfg()))
        assert st.buy_blocking_incident(SYM) is None
        rk = _risk(st, cfg, later)
        assert rk["intents"] and _only_check(rk)["approved"]


def test_an_old_epochs_open_incident_never_blocks(tmp_path, monkeypatch):
    cfg = lg._cfg()
    with bs._db(tmp_path) as st:
        _open_epoch(st, NOW)
        inc = _open_incident(st, NOW, monkeypatch)
        t1, t2 = NOW + dt.timedelta(minutes=1), NOW + dt.timedelta(minutes=2)
        st.sync_epochs_from_snapshot(xe._flat_pair(st, t1), t1, max_age_seconds=120)  # epoch 1 closed (two flat snapshots)
        st.sync_epochs_from_snapshot(xe._snap(t2, qty="4"), t2, max_age_seconds=120)  # epoch 2 opened
        assert st.current_epoch_token(SYM) == "ep:SOXL:2"
        assert {i["incident_id"] for i in st.list_exit_incidents(open_only=True)} == {inc["incident_id"]}
        assert st.buy_blocking_incident(SYM) is None
        rk = _risk(st, cfg, t2)
        assert rk["intents"] and rk["intents"][0].position_epoch == "ep:SOXL:2"


def test_buy_refused_at_the_submit_gate_when_an_incident_opens_after_approval(tmp_path, monkeypatch):
    cfg, clock = lg._cfg(), lg._Clock(NOW)
    with bs._db(tmp_path) as st:
        _open_epoch(st, NOW)
        intent = lg._approve(st, cfg, clock, tmp_path)  # no incident yet
        assert st.active_reserved_notional() > 0
        _open_incident(st, NOW, monkeypatch)  # same epoch: the token does not change
        assert st.current_epoch_token(SYM) == intent.position_epoch
        ib = lg._MockIB()
        res = _submit(st, cfg, clock, tmp_path, ib, intent)
        assert ib.placed == [] and res["status"] == "BLOCKED" and ibkr.EXIT_INCIDENT_BUY_CODE in res["messages"][-1]
        assert st.active_reserved_notional() == 0


def test_buy_refused_right_before_place_order_when_the_incident_opens_during_connect(tmp_path, monkeypatch):
    cfg, clock = lg._cfg(), lg._Clock(NOW)
    with bs._db(tmp_path) as st:
        _open_epoch(st, NOW)
        intent = lg._approve(st, cfg, clock, tmp_path)
        ib = lg._MockIB(on_qualify=lambda: _open_incident(st, NOW, monkeypatch))
        res = _submit(st, cfg, clock, tmp_path, ib, intent)
        assert ib.placed == [] and res["status"] == "BLOCKED" and ibkr.EXIT_INCIDENT_BUY_CODE in res["messages"][-1]


def test_unreadable_incident_table_refuses_a_buy_but_never_a_sell(tmp_path, monkeypatch):
    cfg, clock = lg._cfg(), lg._Clock(NOW)

    def boom(_sym):
        raise RuntimeError("table locked")

    with bs._db(tmp_path) as st:
        monkeypatch.setattr(st, "buy_blocking_incident", boom)
        chk = _only_check(_risk(st, cfg, NOW))
        assert chk["decision_status"] == "REJECTED" and "fail closed" in chk["reasons"][0]
    with bs._db(tmp_path / "sell") as st:
        intent = bs._sell_intent(st, cfg, clock, tmp_path, held=100)
        monkeypatch.setattr(st, "buy_blocking_incident", boom)
        ib = bs._PosIB(100)
        res = _submit(st, cfg, clock, tmp_path, ib, intent)
        assert [int(o.totalQuantity) for _c, o in ib.placed] == [100] and res["status"] != "BLOCKED"


def test_sell_is_never_blocked_by_an_open_incident_at_risk_or_at_the_gate(tmp_path, monkeypatch):
    cfg, clock = lg._cfg(), lg._Clock(NOW)
    (tmp_path / "s").mkdir()
    with bs._db(tmp_path / "s") as st:
        _open_epoch(st, NOW, qty="100")
        _open_incident(st, NOW, monkeypatch)
        intent = bs._sell_intent(st, cfg, clock, tmp_path, held=100)
        assert intent.action == "SELL" and intent.position_epoch == "ep:SOXL:1"
        ib = bs._PosIB(100)
        res = _submit(st, cfg, clock, tmp_path, ib, intent)
        assert [int(o.totalQuantity) for _c, o in ib.placed] == [100] and res["status"] != "BLOCKED"


# ---------------------------------------------------------------- C: epoch token at issue and at submit


def test_buy_refused_at_submit_when_the_position_epoch_changed(tmp_path):
    cfg, clock = lg._cfg(), lg._Clock(NOW)
    with bs._db(tmp_path) as st:
        intent = lg._approve(st, cfg, clock, tmp_path)
        assert intent.position_epoch == "flat:SOXL:0"
        _open_epoch(st, NOW)  # e.g. a manual buy in TWS seen by a fresh snapshot
        ib = lg._MockIB()
        res = _submit(st, cfg, clock, tmp_path, ib, intent)
        assert ib.placed == [] and res["status"] == "BLOCKED" and "POSITION_EPOCH_CHANGED" in res["messages"][-1]
        assert st.active_reserved_notional() == 0


def test_buy_refused_at_submit_when_the_epoch_token_cannot_be_read(tmp_path, monkeypatch):
    cfg, clock = lg._cfg(), lg._Clock(NOW)
    with bs._db(tmp_path) as st:
        intent = lg._approve(st, cfg, clock, tmp_path)

        def boom(_sym):
            raise RuntimeError("epochs unreadable")

        monkeypatch.setattr(st, "current_epoch_token", boom)
        ib = lg._MockIB()
        res = _submit(st, cfg, clock, tmp_path, ib, intent)
        assert ib.placed == [] and res["status"] == "BLOCKED" and "POSITION_EPOCH_CHANGED" in res["messages"][-1]


def test_sell_is_placed_when_the_epoch_changed_and_the_change_is_logged(tmp_path, caplog):
    cfg, clock = lg._cfg(), lg._Clock(NOW)
    with bs._db(tmp_path) as st:
        intent = bs._sell_intent(st, cfg, clock, tmp_path, held=100)
        _open_epoch(st, NOW, qty="100")
        assert st.current_epoch_token(SYM) != intent.position_epoch
        ib = bs._PosIB(100)
        with caplog.at_level(logging.WARNING, logger="event_desk.authz"):
            res = _submit(st, cfg, clock, tmp_path, ib, intent)
        assert [int(o.totalQuantity) for _c, o in ib.placed] == [100] and res["status"] != "BLOCKED"
        assert any("logged only, not refused" in r.getMessage() for r in caplog.records)


def test_risk_issues_the_epoch_token_for_buy_and_sell(tmp_path):
    cfg, clock = lg._cfg(), lg._Clock(NOW)
    with bs._db(tmp_path) as st:
        _open_epoch(st, NOW)
        buy = lg._approve(st, cfg, clock, tmp_path)
        sell = bs._sell_intent(st, cfg, clock, tmp_path, held=10)
        assert buy.position_epoch == sell.position_epoch == "ep:SOXL:1"


def test_buy_rejected_at_risk_when_the_epoch_token_cannot_be_read_and_a_sell_falls_back(tmp_path, monkeypatch):
    cfg, clock = lg._cfg(), lg._Clock(NOW)

    def boom(_sym):
        raise RuntimeError("epochs unreadable")

    with bs._db(tmp_path) as st:
        monkeypatch.setattr(st, "current_epoch_token", boom)
        chk = _only_check(_risk(st, cfg, NOW))
        assert chk["decision_status"] == "REJECTED" and "position epoch" in chk["reasons"][0]
        sell = bs._sell_intent(st, cfg, clock, tmp_path, held=10)
        assert sell.position_epoch == "desk:prior:SOXL:BUY"  # the pre-v3 label: a SELL always issues


def _issue(action, epoch, now=NOW):
    lmt = Decimal("40.00")
    return authz.issue(
        order_ref=f"desk:r1:{SYM}:{action}",
        intent_key=f"ev:{SYM}:{action}",
        symbol=SYM,
        action=action,
        quantity=10,
        order_type="LMT",
        tif="DAY",
        limit_price=lmt,
        source_mode="live",
        config_hash="h",
        position_epoch=epoch,
        snapshot_id="snap",
        quote_id="q",
        risk_check_id="rk",
        now_utc=now,
        ttl_seconds=60,
    )


def _verify(intent, current):
    row = {**intent.to_record(), "status": "PENDING_SEND", "limit_price": str(intent.limit_price), "is_replay": 0}
    authz.verify_for_submit(
        intent,
        now_utc=NOW,
        kill_switch_active=False,
        drawdown_halted=False,
        current_config_hash="h",
        order_row=row,
        current_position_epoch=current,
    )


@pytest.mark.parametrize("legacy", ["desk:old:SOXL:BUY", "epoch:SOXL:2026-12-01T15:00:00+00:00"])
@pytest.mark.parametrize("current", ["ep:SOXL:3", "flat:SOXL:3", None])
def test_in_flight_sell_intent_with_a_pre_v3_label_still_verifies(legacy, current):
    _verify(_issue("SELL", legacy), current)


@pytest.mark.parametrize("current", ["ep:SOXL:2", "flat:SOXL:1", None])
def test_sell_with_a_changed_token_verifies_and_buy_does_not(current):
    _verify(_issue("SELL", "ep:SOXL:1"), current)
    with pytest.raises(authz.AuthorizationError) as exc:
        _verify(_issue("BUY", "ep:SOXL:1"), current)
    assert exc.value.code == "POSITION_EPOCH_CHANGED"


def test_buy_with_the_same_token_or_a_legacy_none_token_verifies():
    _verify(_issue("BUY", "ep:SOXL:1"), "ep:SOXL:1")
    _verify(_issue("BUY", None), "ep:SOXL:4")  # BUY rows before v3 carried None: refuses nothing by itself
    _verify(_issue("BUY", "flat:SOXL:0"), "flat:SOXL:0")


# ---------------------------------------------------------------- D: BUY parameters re-checked at risk

_MISSING = object()
BAD_VALUES = [_MISSING, None, "abc", float("nan"), float("inf"), 0, -1, True]


@pytest.mark.parametrize("field", ["size_pct", "holding_days", "stop_pct"])
@pytest.mark.parametrize("bad", BAD_VALUES, ids=["missing", "none", "text", "nan", "inf", "zero", "negative", "bool"])
def test_each_bad_buy_parameter_is_rejected_at_risk_and_nothing_is_reserved(tmp_path, field, bad):
    cfg = lg._cfg()
    prop = dict(GOOD_BUY)
    if bad is _MISSING:
        prop.pop(field)
    else:
        prop[field] = bad
    with bs._db(tmp_path) as st:
        rk = _risk(st, cfg, NOW, proposal=prop)
        chk = _only_check(rk)
        assert chk["decision_status"] == "REJECTED" and "BUY_PARAMS_INVALID" in chk["reasons"][0] and field in chk["reasons"][0]
        assert rk["orders"] == [] and st.list_orders() == [] and st.active_reserved_notional() == 0


def test_fractional_holding_days_below_one_is_rejected_and_good_values_pass():
    assert risk.buy_param_problems({**GOOD_BUY, "holding_days": 0.5}) == ["holding_days"]
    assert risk.buy_param_problems(GOOD_BUY) == []
    assert risk.buy_param_problems({**GOOD_BUY, "stop_pct": "2.5", "size_pct": 1.5}) == []
    assert math.isnan(float("nan"))  # sanity: the nan case above really is NaN


def test_bad_buy_parameters_are_rejected_before_any_deferral(tmp_path):
    sat = dt.datetime(2026, 12, 5, 15, 0, tzinfo=UTC)
    with bs._db(tmp_path) as st:
        rk = _risk(st, lg._cfg(), sat, proposal={**GOOD_BUY, "stop_pct": 0})
        assert _only_check(rk)["decision_status"] == "REJECTED" and rk["deferred"] is False
        assert st.list_events_by_type("REVALIDATE_RTH") == []


def test_sell_with_zero_parameters_is_still_approved(tmp_path):
    cfg, clock = lg._cfg(), lg._Clock(NOW)
    with bs._db(tmp_path) as st:
        intent = bs._sell_intent(st, cfg, clock, tmp_path, held=100)  # SELL proposal carries size_pct 0, no stop / days
        assert intent.action == "SELL" and intent.quantity == 100


# ---------------------------------------------------------------- E: new-position cutoff

MON_CLOSE = dt.datetime(2026, 12, 7, 21, 0, tzinfo=UTC)  # 16:00 ET
XMAS_EVE_CLOSE = dt.datetime(2026, 12, 24, 18, 0, tzinfo=UTC)  # half day, 13:00 ET


@pytest.mark.parametrize("close", [MON_CLOSE, XMAS_EVE_CLOSE], ids=["normal_day", "half_day_2026_12_24"])
def test_cutoff_at_risk_boundaries(tmp_path, close):
    cfg = lg._cfg()
    before = close - dt.timedelta(minutes=30, seconds=1)  # 15:29:59 ET, or 12:29:59 ET on 2026-12-24
    start = close - dt.timedelta(minutes=30)  # 15:30:00 ET, or 12:30:00 ET
    with bs._db(tmp_path) as st:
        assert _risk(st, cfg, before)["intents"]
        for now in (start, close - dt.timedelta(seconds=1)):
            chk = _only_check(_risk(st, cfg, now, event={"event_id": f"e{now.timestamp()}", "event_type": "NEWS", "payload": {}}))
            assert chk["decision_status"] == "REJECTED" and ibkr.NEW_POSITION_CUTOFF_CODE in chk["reasons"][0]
        if close == XMAS_EVE_CLOSE:
            assert "13:00 ET" in chk["reasons"][0] and "12:30 ET" in chk["reasons"][0]


@pytest.mark.parametrize("close", [MON_CLOSE, XMAS_EVE_CLOSE], ids=["normal_day", "half_day_2026_12_24"])
def test_cutoff_at_the_submit_gate_before_connect(tmp_path, close):
    cfg = lg._cfg()
    clock = lg._Clock(close - dt.timedelta(minutes=30, seconds=1))
    with bs._db(tmp_path) as st:
        intent = lg._approve(st, cfg, clock, tmp_path)
        clock.now = close - dt.timedelta(minutes=30)
        ib = lg._MockIB()
        res = _submit(st, cfg, clock, tmp_path, ib, intent)
        assert ib.placed == [] and res["status"] == "BLOCKED" and ibkr.NEW_POSITION_CUTOFF_CODE in res["messages"][-1]
        assert st.active_reserved_notional() == 0


def test_cutoff_at_the_submit_gate_right_before_place_order(tmp_path):
    cfg = lg._cfg()
    clock = lg._Clock(XMAS_EVE_CLOSE - dt.timedelta(minutes=30, seconds=1))
    with bs._db(tmp_path) as st:
        intent = lg._approve(st, cfg, clock, tmp_path)

        def tick():
            clock.now = XMAS_EVE_CLOSE - dt.timedelta(minutes=30)

        ib = lg._MockIB(on_qualify=tick)
        res = _submit(st, cfg, clock, tmp_path, ib, intent)
        assert ib.placed == [] and res["status"] == "BLOCKED" and ibkr.NEW_POSITION_CUTOFF_CODE in res["messages"][-1]


def test_buy_just_before_the_window_is_placed(tmp_path):
    cfg = lg._cfg()
    clock = lg._Clock(MON_CLOSE - dt.timedelta(minutes=30, seconds=1))
    with bs._db(tmp_path) as st:
        intent = lg._approve(st, cfg, clock, tmp_path)
        ib = lg._MockIB()
        res = _submit(st, cfg, clock, tmp_path, ib, intent)
        assert len(ib.placed) == 1 and res["status"] != "BLOCKED"


def test_sell_inside_the_window_is_approved_and_placed(tmp_path):
    cfg = lg._cfg()
    clock = lg._Clock(MON_CLOSE - dt.timedelta(minutes=10))
    with bs._db(tmp_path) as st:
        intent = bs._sell_intent(st, cfg, clock, tmp_path, held=100)
        ib = bs._PosIB(100)
        res = _submit(st, cfg, clock, tmp_path, ib, intent)
        assert [int(o.totalQuantity) for _c, o in ib.placed] == [100] and res["status"] != "BLOCKED"


def test_revalidate_rth_buy_inside_the_window_is_rejected_not_deferred(tmp_path):
    now = MON_CLOSE - dt.timedelta(minutes=10)
    ev = {
        "event_id": "ev_reval",
        "event_type": "REVALIDATE_RTH",
        "published_utc": (now - dt.timedelta(hours=1)).isoformat(),
        "payload": {
            "original_event_type": "NEWS",
            "original_published_utc": (now - dt.timedelta(hours=1)).isoformat(),
            "scheduled_rth_utc": (now - dt.timedelta(hours=5)).isoformat(),
        },
    }
    with bs._db(tmp_path) as st:
        rk = _risk(st, lg._cfg(), now, event=ev)
        chk = _only_check(rk)
        assert chk["decision_status"] == "REJECTED" and ibkr.NEW_POSITION_CUTOFF_CODE in chk["reasons"][0]
        assert rk["deferred"] is False and st.list_orders() == []


def test_calendar_failure_refuses_a_buy_at_risk_and_at_the_gate(tmp_path, monkeypatch):
    cfg, clock = lg._cfg(), lg._Clock(NOW)

    def boom(*_a, **_k):
        raise RuntimeError("calendar out of range")

    with bs._db(tmp_path) as st:
        intent = lg._approve(st, cfg, clock, tmp_path)
        monkeypatch.setattr(cal, "new_position_cutoff", boom)
        chk = _only_check(_risk(st, cfg, NOW + dt.timedelta(seconds=1)))
        assert chk["decision_status"] == "REJECTED" and ibkr.NEW_POSITION_CUTOFF_CODE in chk["reasons"][0]
        ib = lg._MockIB()
        res = _submit(st, cfg, clock, tmp_path, ib, intent)
        assert ib.placed == [] and res["status"] == "BLOCKED" and ibkr.NEW_POSITION_CUTOFF_CODE in res["messages"][-1]


def test_calendar_that_cannot_answer_counts_as_inside_the_window(tmp_path):
    assert ibkr.new_position_cutoff_refusal({}, dt.datetime(2300, 1, 3, 15, 0, tzinfo=UTC)) is not None


def test_cutoff_default_is_30_minutes_and_zero_turns_it_off():
    assert settings.new_position_cutoff_minutes({}) == 30
    assert settings.new_position_cutoff_minutes({"execution": {}}) == 30
    t = MON_CLOSE - dt.timedelta(minutes=29)
    assert ibkr.new_position_cutoff_refusal({}, t) is not None
    assert ibkr.new_position_cutoff_refusal({"execution": {"new_position_cutoff_minutes": 0}}, t) is None


@pytest.mark.parametrize("bad", [-1, -0.5, "30", None, True, float("nan"), float("inf")])
def test_bad_cutoff_value_is_invalid_and_refuses_a_buy_at_runtime(tmp_path, bad):
    with pytest.raises(ValueError):
        settings.new_position_cutoff_minutes({"execution": {"new_position_cutoff_minutes": bad}})
    assert ibkr.new_position_cutoff_refusal({"execution": {"new_position_cutoff_minutes": bad}}, NOW) is not None


def _paper_cfg(loaded: dict) -> dict:
    """lg._cfg's offline overrides on an already loaded config."""
    real = lg._cfg()
    for sec in ("execution", "llm", "news", "macro", "mtf"):
        loaded[sec] = {**loaded[sec], **{k: v for k, v in real[sec].items() if k != "new_position_cutoff_minutes"}}
    return loaded


@pytest.mark.parametrize("text", ["-5", '"thirty"'])
def test_settings_load_logs_a_bad_cutoff_value_and_still_loads_buy_refused_sell_placed(tmp_path, text, caplog):
    # a bad value of this Phase 3 key must not stop the desk (agent.py calls settings.load in every research run, and
    # exits run through it): it is logged as an ERROR; every BUY is refused at risk and at the gate, SELL is unaffected
    src = (PKG / "config" / "desk.toml").read_text(encoding="utf-8")
    assert src.count("new_position_cutoff_minutes = 30") == 1
    bad = tmp_path / "desk.toml"
    bad.write_text(src.replace("new_position_cutoff_minutes = 30", f"new_position_cutoff_minutes = {text}"), encoding="utf-8")
    with caplog.at_level(logging.ERROR, logger="event_desk.settings"):
        loaded = settings.load(bad)
    assert any(r.levelno == logging.ERROR and "new_position_cutoff_minutes" in r.getMessage() for r in caplog.records)
    cfg = _paper_cfg(loaded)
    with pytest.raises(ValueError):
        settings.new_position_cutoff_minutes(cfg)
    clock = lg._Clock(NOW)  # 10:00 ET: far outside any cutoff window
    (tmp_path / "buy").mkdir()
    with bs._db(tmp_path / "buy") as st:
        chk = _only_check(_risk(st, cfg, NOW))
        assert chk["decision_status"] == "REJECTED" and ibkr.NEW_POSITION_CUTOFF_CODE in chk["reasons"][0]
        intent = lg._approve(st, lg._cfg(), clock, tmp_path / "buy", rid="res_gate")  # approved under the good config
        ib = lg._MockIB()
        res = _submit(st, cfg, clock, tmp_path / "buy", ib, intent)  # refused (the config hash changed as well)
        assert ib.placed == [] and res["status"] == "BLOCKED"
        gate = lg._executor(lg._MockIB(), clock, cfg, tmp_path / "buy", lease_checker=lambda _n: None)
        assert ibkr.NEW_POSITION_CUTOFF_CODE in gate._phase3_buy_refusal(intent, st, NOW)  # the gate's own cutoff check
    (tmp_path / "sell").mkdir()
    with bs._db(tmp_path / "sell") as st:
        intent = bs._sell_intent(st, cfg, clock, tmp_path / "sell", held=100)
        assert intent.action == "SELL" and intent.quantity == 100
        gate = lg._executor(bs._PosIB(100), clock, cfg, tmp_path / "sell", lease_checker=lambda _n: None)
        assert gate._phase3_buy_refusal(intent, st, NOW) is None
        ib = bs._PosIB(100)
        res = _submit(st, cfg, clock, tmp_path / "sell", ib, intent)
        assert [int(o.totalQuantity) for _c, o in ib.placed] == [100] and res["status"] != "BLOCKED"
    assert settings.new_position_cutoff_minutes(settings.load()) == 30


# ---------------------------------------------------------------- G (withdrawn): Inactive broker orders are NOT working
# Phase 3 section G was withdrawn: reconcile and the lock-time SELL cap read only reqAllOpenOrders + openTrades(), as
# at cee5a6b. ib.trades() (which also holds Inactive and completed orders) decides nothing.


def test_fake_gateways_behave_like_ib_async():
    t = bs._ext("", qty=50, status="Inactive")
    assert bs._OpenIB(100, [t]).openTrades() == [] and bs._OpenIB(100, [t]).trades() == [t]
    tr = bs._trade("desk:x:SOXL:BUY", "Inactive")
    assert bs._RecIB(trades=[tr]).openTrades() == [] and bs._RecIB(trades=[tr]).trades() == [tr]


def _rec_pair(tmp_path, make, trades, *, ib_cls=None, **ib_kw):
    """Reconcile the same desk row twice: `ctl` = the cee5a6b not-listed case (the broker lists nothing at all) and
    `inactive` = the broker holds `trades` (openTrades() hides the Inactive ones). Returns (ctl, inactive) outcomes."""
    out = []
    for name, tr, cls in (("ctl", (), bs._RecIB), ("inactive", trades, ib_cls or bs._RecIB)):
        d = tmp_path / name
        d.mkdir(parents=True)
        with bs._db(d) as st:
            ref = make(st)
            ib = cls(trades=list(tr), **{k: (v() if callable(v) else v) for k, v in ib_kw.items()})
            res = bs._rec_ex(ib, d).reconcile_orders(st)
            row = st.get_order(ref)
            out.append(
                {
                    "status": row["status"],
                    "filled": row["filled_qty"],
                    "cancelled": list(ib.cancelled),
                    "result": res["result"],
                    "active": ref in {o["order_ref"] for o in st.list_open_or_reconcile_orders()},
                    "reserved": st.active_reserved_notional(),
                }
            )
    return out[0], out[1]


@pytest.mark.parametrize("ref", ["", "desk:gone:SOXL:SELL"])
def test_lock_cap_ignores_a_completed_inactive_sell_record(tmp_path, ref):
    # a COMPLETED Inactive SELL of the symbol sits in trades() (ib_async connect() fetches the day's completed orders),
    # not in openTrades(); with or without a desk: ref (no desk row) it never shrinks the cap: exit SELL 100 is placed
    ib = bs._OpenIB(100, [bs._ext(ref, qty=100, status="Inactive")])
    assert ib.openTrades() == []
    intent, res, _row = bs._lock_sell(tmp_path, held=100, ib=ib)
    assert intent.quantity == 100 and [int(o.totalQuantity) for _c, o in ib.placed] == [100] and res["status"] != "BLOCKED"


def test_reconcile_raises_no_unknown_desk_order_for_a_completed_inactive_desk_record(tmp_path):
    ref = "desk:gone:SOXL:SELL"
    with bs._db(tmp_path) as st:
        ib = bs._RecIB(trades=[bs._trade(ref, "Inactive")])
        out = bs._rec_ex(ib, tmp_path).reconcile_orders(st)
        run = st.get_reconcile_run(out["run_id"])
        assert "UNKNOWN_DESK_ORDER" not in {m.get("kind") for m in (run["details"] or {}).get("mismatches") or []}
        assert out["result"] == "OK" and not st.reconciliation_required()


@pytest.mark.parametrize("held", [100, 80])
def test_lock_cap_matched_desk_ref_counts_only_the_desk_remaining_when_the_broker_reads_more(tmp_path, held):
    # desk SELL row remaining 30, the broker lists the same orderRef with 50 remaining: counted at the desk's 30 and the
    # broker copy skipped (cee5a6b), so the exit of held - 30 is placed in both cases
    ref = "desk:other:SOXL:SELL"
    ib = bs._OpenIB(100, [bs._ext(ref, qty=50)])
    intent, res, _row = bs._lock_sell(tmp_path, held=held, ib=ib, desk_other=(ref, 30))
    assert intent.quantity == held - 30
    assert [int(o.totalQuantity) for _c, o in ib.placed] == [held - 30] and res["status"] != "BLOCKED"


def test_lock_cap_matched_desk_ref_counts_the_desk_remaining_when_the_broker_reads_less(tmp_path):
    # desk remaining 30, broker remaining 10 for the same ref: counted as 30 (cap 70), so a 70-share exit is placed
    ref = "desk:other:SOXL:SELL"
    ib = bs._OpenIB(100, [bs._ext(ref, qty=30, remaining=10.0, filled=0.0)])
    intent, res, _row = bs._lock_sell(tmp_path, held=100, ib=ib, desk_other=(ref, 30))
    assert intent.quantity == 70 and [int(o.totalQuantity) for _c, o in ib.placed] == [70] and res["status"] != "BLOCKED"


def test_lock_cap_matched_inactive_desk_ref_counts_only_the_desk_remaining(tmp_path):
    # the broker holds the desk ref only as Inactive (60): not listed, so only the desk row's 30 counts (cap 70)
    ref = "desk:other:SOXL:SELL"
    ib = bs._OpenIB(100, [bs._ext(ref, qty=60, status="Inactive")])
    intent, res, _row = bs._lock_sell(tmp_path, held=100, ib=ib, desk_other=(ref, 30))
    assert intent.quantity == 70 and [int(o.totalQuantity) for _c, o in ib.placed] == [70] and res["status"] != "BLOCKED"


def test_reconcile_ends_a_row_whose_broker_order_is_only_inactive(tmp_path):
    ref = "desk:in:SOXL:BUY"
    ctl, got = _rec_pair(tmp_path, lambda st: bs._order(st, ref, qty=10), [bs._trade(ref, "Inactive")])
    assert not ctl["active"] and got == ctl


def test_reconcile_ends_a_pending_reconcile_row_with_fills_while_the_broker_holds_it_inactive(tmp_path):
    ref = "desk:pi:SOXL:BUY"
    ctl, got = _rec_pair(
        tmp_path,
        lambda st: bs._order(st, ref, qty=10, status="PENDING_RECONCILE"),
        [bs._trade(ref, "Inactive")],
        executions=lambda: [bs._fill(ref, "p1", 6.0)],
        positions={"SOXL": 6},
    )
    assert not ctl["active"] and ctl["filled"] == 6 and got == ctl


@pytest.mark.parametrize("action", ["BUY", "SELL"])
def test_an_expired_lmt_held_inactive_at_the_broker_is_ended_without_a_cancel(tmp_path, action):
    ref = f"desk:ix:SOXL:{action}"
    ctl, got = _rec_pair(
        tmp_path,
        lambda st: bs._order(st, ref, action=action, qty=10, cancel_after=bs.NOW - dt.timedelta(minutes=1)),
        [bs._trade(ref, "Inactive")],
    )
    assert not ctl["active"] and got == ctl and got["cancelled"] == []


def test_reconcile_never_reads_trades(tmp_path):
    ref = "desk:ut:SOXL:BUY"

    class _NoTrades(bs._RecIB):
        def trades(self):
            raise AssertionError("reconcile must not read ib.trades()")

    ctl, got = _rec_pair(tmp_path, lambda st: bs._order(st, ref, qty=10), [], ib_cls=_NoTrades)
    assert got == ctl and got["result"] == ctl["result"]


def test_inactive_desk_exit_sell_is_ended_and_the_next_exit_sells_the_full_position(tmp_path):
    # a desk exit SELL MKT the broker marks Inactive (in trades(), not in openTrades()): reconcile ends the row exactly
    # as the cee5a6b not-listed rule does, its 100 shares are released, and the next exit SELL 100 is approved by risk
    # and placed at the gate at full size
    ref = "desk:inx:SOXL:SELL"
    cfg, clock = lg._cfg(), lg._Clock(NOW)

    def make(st):
        return bs._order(st, ref, action="SELL", qty=100, order_type="MKT")

    ctl, got = _rec_pair(tmp_path / "pair", make, [bs._trade(ref, "Inactive")], positions={"SOXL": 100})
    assert not ctl["active"] and got == ctl
    with bs._db(tmp_path) as st:
        make(st)
        ib = bs._RecIB(trades=[bs._trade(ref, "Inactive")], positions={"SOXL": 100})
        assert ib.openTrades() == [] and len(ib.trades()) == 1
        bs._rec_ex(ib, tmp_path).reconcile_orders(st)
        assert st.get_order(ref)["status"] == ctl["status"] and ib.cancelled == []
        sell = bs._sell_intent(st, cfg, clock, tmp_path, held=100, desk_qty=0)
        assert sell.action == "SELL" and int(sell.quantity) == 100
        gw = bs._OpenIB(100, [bs._ext(ref, qty=100, status="Inactive")])
        res = _submit(st, cfg, clock, tmp_path, gw, sell)
        assert [int(o.totalQuantity) for _c, o in gw.placed] == [100] and res["status"] != "BLOCKED"


# ---------------------------------------------------------------- API: read-only view


def _api(st, path, *, method="GET", now=NOW):
    return api.handle_request(
        method=method,
        path=path,
        query={},
        body=None,
        store=st,
        cfg=xe._cfg(),
        market_data=MarketDataService(store=st, daily_bars_override={}),
        clock=lambda: now,
        kill_switch_path=Path(st.db_path).parent / "STOP_ORDERS",
        baseline_path=Path(st.db_path).parent / "baseline.json",
    )


def test_api_exit_incident_view_fields(tmp_path, monkeypatch):
    with bs._db(tmp_path) as st:
        _open_epoch(st, NOW)
        inc = _open_incident(st, NOW, monkeypatch)
        snap = xe._snap(
            NOW,
            positions=[
                {"symbol": SYM, "quantity": "10", "sec_type": "STK", "avg_cost": "100"},
                {"symbol": "AAPL", "quantity": "3", "sec_type": "STK", "avg_cost": "200"},
                {"symbol": "QQQ", "quantity": "5", "sec_type": "STK", "avg_cost": "500"},
            ],
        )
        st.save_holdings_snapshot(snap)
        st.set_exit_monitor_health({"ok": False, "consecutive_failures": 2, "last_error": "RuntimeError: boom"}, NOW)
        code, view = _api(st, "/api/desk/exit-incidents")
        assert code == 200 and view["read_only"] is True
        assert [i["incident_id"] for i in view["incidents"]] == [inc["incident_id"]] and view["open_count"] == 1
        assert view["monitor_health"]["consecutive_failures"] == 2 and view["monitor_health"]["last_error"] == "RuntimeError: boom"
        assert view["unmonitored_positions"] == [{"symbol": "AAPL", "quantity": "3"}]
        assert view["unmonitored_excluded_count"] == 1
        assert {e["symbol"]: e["token"] for e in view["epochs"]}[SYM] == "ep:SOXL:1"
        assert view["snapshot"]["connection_status"] == "CONNECTED"
        raw = json.dumps(view)
        assert "QQQ" not in raw and "avg_cost" not in raw and "pnl" not in raw.lower()
        code, ov = _api(st, "/api/desk/overview")
        assert code == 200 and ov["exit_incidents"]["open_count"] == 1 and ov["exit_incidents"]["monitor_failures"] == 2
        assert ov["exit_incidents"]["unmonitored_excluded_count"] == 1
        assert "QQQ" not in json.dumps(ov["exit_incidents"])


def test_api_view_shows_recently_resolved_and_hides_old_ones(tmp_path, monkeypatch):
    with bs._db(tmp_path) as st:
        _open_epoch(st, NOW)
        inc = _open_incident(st, NOW, monkeypatch)
        later = NOW + dt.timedelta(minutes=1)
        exits.resolve_closed_incidents(st, xe._flat_pair(st, later), later, exits.incident_config(xe._cfg()))
        _code, view = _api(st, "/api/desk/exit-incidents", now=later + dt.timedelta(hours=1))
        assert [i["incident_id"] for i in view["incidents"]] == [inc["incident_id"]] and view["open_count"] == 0
        _code, view = _api(st, "/api/desk/exit-incidents", now=later + dt.timedelta(hours=api.EXIT_INCIDENT_RESOLVED_LOOKBACK_H + 1))
        assert view["incidents"] == []


def test_overview_survives_an_unreadable_incident_table(tmp_path, monkeypatch):
    with bs._db(tmp_path) as st:

        def boom(**_k):
            raise RuntimeError("no table")

        monkeypatch.setattr(st, "list_exit_incidents", boom)
        code, ov = _api(st, "/api/desk/overview")
        assert code == 200 and ov["exit_incidents"] == {"available": False, "error": "RuntimeError"}


def test_no_write_route_and_no_llm_tool_mentions_incidents(tmp_path):
    src = (PKG / "api.py").read_text(encoding="utf-8")
    for line in src.splitlines():
        if re.search(r'method == "(POST|PUT|DELETE|PATCH)"', line):
            assert "incident" not in line.lower(), line
    assert "def do_PUT" not in src and "def do_DELETE" not in src and "def do_PATCH" not in src
    for tool_module in ("agent.py", "watches.py", "llm.py"):
        assert "incident" not in (PKG / tool_module).read_text(encoding="utf-8").lower(), tool_module
    with bs._db(tmp_path) as st:
        for method in ("POST", "PUT", "DELETE"):
            code, _ = _api(st, "/api/desk/exit-incidents", method=method)
            assert code == 404


def test_legacy_label_sell_issued_when_epochs_are_unreadable_is_placed_at_the_gate(tmp_path, monkeypatch):
    cfg, clock = lg._cfg(), lg._Clock(NOW)

    def boom(_sym):
        raise RuntimeError("epochs unreadable")

    with bs._db(tmp_path) as st:
        monkeypatch.setattr(st, "current_epoch_token", boom)
        sell = bs._sell_intent(st, cfg, clock, tmp_path, held=100)
        assert sell.position_epoch == "desk:prior:SOXL:BUY"
        ib = bs._PosIB(100)
        res = _submit(st, cfg, clock, tmp_path, ib, sell)
        assert [int(o.totalQuantity) for _c, o in ib.placed] == [100] and res["status"] != "BLOCKED"


def test_cutoff_reads_a_non_dict_mapping_config():
    from types import MappingProxyType

    cfg = MappingProxyType({"execution": MappingProxyType({"new_position_cutoff_minutes": 45})})
    assert settings.new_position_cutoff_minutes(cfg) == 45
