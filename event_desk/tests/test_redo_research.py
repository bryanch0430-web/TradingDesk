"""Manual "重新研究" (redo) of a research blocked by a system error: eligibility and the queued event."""

from __future__ import annotations

import datetime as dt
import json

from event_desk import api
from event_desk import store as store_mod

UTC = dt.timezone.utc
T0 = dt.datetime(2026, 12, 16, 18, 30, tzinfo=UTC)
NOW = dt.datetime(2026, 12, 16, 18, 50, tzinfo=UTC)  # RTH
NO_IBKR = "無 IBKR paper 帳戶連線 (cannot reach IB Gateway paper on 127.0.0.1:4002 (ConnectionRefusedError). Start it and log in.)"


def _store(tmp_path, *, connected=True):
    st = store_mod.DeskStore(tmp_path / "d.db")
    st.save_holdings_snapshot({"taken_utc": NOW, "source": "ibkr", "connection_status": "CONNECTED" if connected else "DISCONNECTED", "port": 4002})
    return st


def _event(st, event_id="ev_watch_1", event_type="KLINE_WATCH", symbols=("SOXL",), payload=None, replay=0):
    s = T0.isoformat(timespec="seconds")
    st._conn.execute(
        """INSERT INTO events (event_id, event_type, source, dedupe_key, published_utc, received_utc, market_session,
           symbols_json, headline, payload_json, status, deferred_until_utc, replay_mode, created_utc, updated_utc)
           VALUES (?, ?, 'ai_kline_tracker', ?, ?, ?, 'RTH', ?, 'SOXL 5m RECLAIM_VWAP', ?, 'DONE', NULL, ?, ?, ?)""",
        (event_id, event_type, f"k:{event_id}", s, s, json.dumps(list(symbols)), json.dumps(payload or {"watch_id": "kw_1"}), replay, s, s),
    )


def _research(st, rid="res_1", event_id="ev_watch_1", status="OK", action="BUY", risk_status="REJECTED", reasons=(NO_IBKR,), errors=()):
    st.create_research_run(
        research_id=rid,
        event_id=event_id,
        trigger_type="KLINE_WATCH",
        trigger_source="ai_kline_tracker",
        as_of_utc=T0,
        started_utc=T0,
        provider="claude",
        model="m",
        prompt_version="v",
        target_symbols=["SOXL"],
        trigger_snapshot={},
        holdings_snapshot={},
    )
    st.complete_research_run(
        research_id=rid,
        completed_utc=T0,
        status=status,
        model="m",
        market_view="",
        no_trade_reason=None,
        decisions=[{"symbol": "SOXL", "action": action, "size_pct": 0.75}],
        errors=list(errors),
        latency={},
    )
    if risk_status:
        st.record_risk_check(
            {
                "risk_id": store_mod.new_id("risk"),
                "research_id": rid,
                "event_id": event_id,
                "intent_key": f"{event_id}:SOXL:{action}",
                "symbol": "SOXL",
                "action": action,
                "execution_policy": "INTRADAY_LMT",
                "checked_utc": T0,
                "approved": False,
                "decision_status": risk_status,
                "reasons": list(reasons),
                "planned_qty": 0,
                "ref_price": None,
                "limit_price": None,
                "reserved_notional": "0",
                "reserved_sell_qty": 0,
                "quote_snapshot": None,
                "account_snapshot": None,
                "expires_utc": None,
            }
        )


def _req(st, method, path):
    return api.handle_request(method=method, path=path, query={}, body={}, store=st, cfg={}, clock=lambda: NOW)


def test_blocked_buy_can_be_redone_once(tmp_path):
    st = _store(tmp_path)
    _event(st)
    _research(st)
    code, d = _req(st, "GET", "/api/desk/decisions/res_1")
    assert code == 200 and d["redo"]["can_redo"] is True
    assert "IB Gateway" in d["redo"]["blocked_reason"]

    code, out = _req(st, "POST", "/api/desk/decisions/res_1/redo")
    assert code == 201 and out["inserted"] is True
    ev = st.get_event(out["event_id"])
    assert ev["status"] == "PENDING"
    assert ev["event_type"] == "KLINE_WATCH" and ev["source"] == "ai_kline_tracker"
    assert ev["received_utc"].startswith("2026-12-16T18:50")
    assert ev["market_session"] == "RTH"
    p = ev["payload"]
    assert p["parent_event_id"] == "ev_watch_1"  # same root -> same intent_key -> UNIQUE orders guard
    assert p["parent_research_id"] == "res_1" and p["watch_id"] == "kw_1"
    assert "MANUAL REDO" in p["redo_note"] and "2026-12-16T18:30" in p["redo_note"]

    # second click: same event, nothing new
    code, again = _req(st, "POST", "/api/desk/decisions/res_1/redo")
    assert code == 200 and again["inserted"] is False and again["event_id"] == out["event_id"]
    code, d = _req(st, "GET", "/api/desk/decisions/res_1")
    assert d["redo"]["can_redo"] is False and d["redo"]["redo_event_id"] == out["event_id"]
    assert st.claim_next_pending_event(NOW)["event_id"] == out["event_id"]


def test_redo_of_redo_keeps_the_original_root(tmp_path):
    st = _store(tmp_path)
    _event(st, event_id="ev_redo_x", payload={"parent_event_id": "ev_root", "watch_id": "kw_1"})
    _research(st, rid="res_2", event_id="ev_redo_x")
    code, out = _req(st, "POST", "/api/desk/decisions/res_2/redo")
    assert code == 201
    assert st.get_event(out["event_id"])["payload"]["parent_event_id"] == "ev_root"


def test_failed_research_can_be_redone(tmp_path):
    st = _store(tmp_path)
    _event(st)
    _research(st, status="FAILED", risk_status=None, errors=("claude exited 1",))
    code, d = _req(st, "GET", "/api/desk/decisions/res_1")
    assert d["redo"]["can_redo"] is True and "claude exited" in d["redo"]["blocked_reason"]


def test_not_redoable_cases(tmp_path):
    st = _store(tmp_path)
    _event(st)
    _research(st, action="HOLD", risk_status="HOLD_NO_ORDER", reasons=("hold",))
    assert _req(st, "GET", "/api/desk/decisions/res_1")[1]["redo"]["can_redo"] is False
    code, out = _req(st, "POST", "/api/desk/decisions/res_1/redo")
    assert code == 409
    assert st.find_event_by_dedupe("redo:res_1") is None

    _event(st, event_id="ev_d")
    _research(st, rid="res_d", event_id="ev_d", risk_status="DEFERRED", reasons=("deferred",))
    assert _req(st, "POST", "/api/desk/decisions/res_d/redo")[0] == 409

    _event(st, event_id="ev_r", replay=1)
    _research(st, rid="res_r", event_id="ev_r")
    assert _req(st, "POST", "/api/desk/decisions/res_r/redo")[0] == 409

    _event(st, event_id="ev_q", symbols=("QQQ",))
    _research(st, rid="res_q", event_id="ev_q")
    assert _req(st, "POST", "/api/desk/decisions/res_q/redo")[0] == 409

    assert _req(st, "POST", "/api/desk/decisions/nope/redo")[0] == 404


def test_refused_while_gateway_disconnected(tmp_path):
    st = _store(tmp_path, connected=False)
    _event(st)
    _research(st)
    code, out = _req(st, "POST", "/api/desk/decisions/res_1/redo")
    assert code == 409 and "IB Gateway" in out["detail"]


def test_refused_when_an_order_exists(tmp_path, monkeypatch):
    st = _store(tmp_path)
    _event(st)
    _research(st)
    real = st.get_research_detail
    monkeypatch.setattr(st, "get_research_detail", lambda rid: {**real(rid), "orders": [{"order_ref": "desk:x"}]})
    code, out = _req(st, "POST", "/api/desk/decisions/res_1/redo")
    assert code == 409 and "委託" in out["detail"]


def test_refused_after_24h_from_original_trigger(tmp_path):
    st = _store(tmp_path)
    _event(st)
    _research(st)
    late = T0 + dt.timedelta(hours=24, minutes=1)
    code, out = api.handle_request(
        method="POST", path="/api/desk/decisions/res_1/redo", query={}, body={}, store=st, cfg={}, clock=lambda: late
    )
    assert code == 409 and "24" in out["detail"]
    ok = T0 + dt.timedelta(hours=23, minutes=59)
    code, _ = api.handle_request(
        method="POST", path="/api/desk/decisions/res_1/redo", query={}, body={}, store=st, cfg={}, clock=lambda: ok
    )
    assert code == 201


def test_redo_chain_counts_age_from_the_first_trigger(tmp_path):
    st = _store(tmp_path)
    _event(st)
    _research(st)
    code, out = _req(st, "POST", "/api/desk/decisions/res_1/redo")
    ev = st.get_event(out["event_id"])
    assert ev["payload"]["original_received_utc"].startswith("2026-12-16T18:30")
    _research(st, rid="res_2", event_id=ev["event_id"])
    # the redo event itself was received at 18:50, but the age counts from 18:30
    late = T0 + dt.timedelta(hours=24, minutes=5)
    code, out2 = api.handle_request(
        method="POST", path="/api/desk/decisions/res_2/redo", query={}, body={}, store=st, cfg={}, clock=lambda: late
    )
    assert code == 409 and "24" in out2["detail"]
