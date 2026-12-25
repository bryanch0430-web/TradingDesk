"""GET /api/desk/status and /api/desk/triggers: desk health and current triggers, both read-only (tmp SQLite only)."""

from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal as D

import pytest

from event_desk import api, status_view
from event_desk import store as store_mod
from event_desk.data import Bar
from event_desk.market_data import MarketDataService
from event_desk.tests import test_phase1_lease_gate as lg
from event_desk.tests import test_trigger_gate as tg

UTC = dt.timezone.utc
NOW = dt.datetime(2026, 12, 22, 16, 30, tzinfo=UTC)  # Tuesday 11:30 New York, regular hours
SATURDAY = dt.datetime(2026, 12, 26, 16, 30, tzinfo=UTC)
MIN = dt.timedelta(minutes=1)


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(status_view, "_last_daily_date", lambda s: "2026-12-24")
    st = store_mod.DeskStore(tmp_path / "desk.db")
    yield st
    st.close()


@pytest.fixture
def cfg():
    return lg._cfg()


def _add(st, eid, now=NOW, **kw):
    tg._add(st, eid, now=now, **kw)


def _ts(t):
    return t.isoformat(timespec="seconds")


def _worker(st, now, *, loop_age=10, broker="CONNECTED", snap_age=10, result="OK"):
    """A worker that started an hour ago, renewed its heartbeat now, and last went round its loop loop_age seconds ago."""
    lease = st.acquire_worker_lease(worker_instance_id="w1", ttl_seconds=90, now_utc=now - 60 * MIN)
    st._conn.execute("UPDATE worker_lease SET renewed_utc = ?, lease_expires_utc = ?", (_ts(now), _ts(now + dt.timedelta(seconds=90))))
    t = _ts(now - dt.timedelta(seconds=loop_age))
    ok = int(result != "INCOMPLETE")
    st._conn.execute(
        "INSERT INTO reconcile_runs (run_id, started_utc, completed_utc, lease_generation, open_orders_ok, executions_ok, positions_ok, "
        "result, details_json) VALUES (?, ?, ?, 1, ?, 1, 1, ?, '{}')",
        (f"r{t}", t, t, ok, result),
    )
    st._conn.execute(
        "INSERT INTO holdings_snapshots (taken_utc, source, account_masked, port, readonly_only, connection_status, connection_note, "
        "values_json, positions_json, open_orders_json) VALUES (?, 'ibkr_paper', 'DU****567', 4002, 0, ?, 'secret DU1234567', '{}', '[]', '[]')",
        (_ts(now - dt.timedelta(seconds=snap_age)), broker),
    )
    return lease


def _bar(t, close, *, high=None, low=None, vol="1000"):
    return {"bar_utc": _ts(t), "open": close, "high": high or close, "low": low or close, "close": close, "volume": vol}


def _bars(st, sym, bars, fetched):
    st.upsert_mtf_bars(sym, "5m", bars, "ibkr_paper", False, fetched)


def _run(st, rid, eid, status="OK", decisions=(), errors=(), at=NOW, why="nothing to do", replay=0, source="x"):
    st._conn.execute(
        "INSERT INTO research_runs (research_id, event_id, trigger_type, trigger_source, as_of_utc, started_utc, completed_utc, provider, model, "
        "prompt_version, status, no_trade_reason, decisions_json, errors_json, trigger_snapshot_json, holdings_snapshot_json, is_replay) "
        "VALUES (?, ?, 'KLINE_WATCH', ?, ?, ?, ?, 'p', 'm', 'v', ?, ?, ?, ?, '{}', '{}', ?)",
        (
            rid, eid, source, _ts(at), _ts(at), None if status == "RUNNING" else _ts(at), status, why,
            json.dumps(list(decisions)), json.dumps(list(errors)), replay,
        ),  # fmt: skip
    )


def _risk(st, rid, sym, action, status, reasons=()):
    st._conn.execute(
        "INSERT INTO risk_checks (risk_id, research_id, event_id, intent_key, symbol, action, execution_policy, checked_utc, approved, "
        "decision_status, reasons_json) VALUES (?, ?, 'e', ?, ?, ?, 'p', ?, 0, ?, ?)",
        (f"rk{rid}{sym}", rid, f"i{rid}{sym}", sym, action, _ts(NOW), status, json.dumps(list(reasons))),
    )


def _order(st, rid, sym, action, status):
    st._conn.execute(
        "INSERT INTO orders (order_ref, intent_key, risk_id, research_id, event_id, account_masked, port, symbol, action, order_type, tif, "
        "quantity, status, remaining_qty, created_utc) VALUES (?, ?, 'rk', ?, 'e', 'DU****567', 4002, ?, ?, 'LMT', 'DAY', 1, ?, 0, ?)",
        (f"o{rid}{sym}", f"io{rid}{sym}", rid, sym, action, status, _ts(NOW)),
    )


def _status(st, cfg, now=NOW):
    out = status_view.build_status(st, cfg, now)
    return out, {c["id"]: c for c in out["checks"]}


def _triggers(st, cfg, now=NOW, **md):
    return status_view.build_triggers(st, cfg, MarketDataService(store=st, **md), now)


def _watch(st, cond, *, sym="SOXL", now=NOW, ttl=6, tf="5m", **kw):
    return st.upsert_kline_watch(symbol=sym, timeframe=tf, condition=cond, created_utc=now, expires_utc=now + dt.timedelta(hours=ttl), **kw)


# ------------------------------------------------------------------ status


def test_healthy_desk_in_regular_hours(store, cfg):
    _worker(store, NOW)
    _bars(store, "SOXL", [_bar(NOW - 20 * MIN, "30.00")], NOW - 2 * MIN)
    _add(store, "e1")
    _run(store, "res1", "e1", at=NOW - 5 * MIN)
    out, c = _status(store, cfg)
    assert out["overall"] == "ok"
    assert {k: v["code"] for k, v in c.items()} == {
        "database": "READABLE",
        "worker": "RUNNING",
        "broker": "CONNECTED",
        "reconcile": "MATCHED",
        "prices": "FRESH",
        "ai": "LAST_RUN_OK",
    }
    assert c["prices"]["bar_age_seconds"] == 1200  # how late the feed is: shown, not judged
    assert "DU1234567" not in json.dumps(out)


def test_worker_states(store, cfg):
    assert _status(store, cfg)[1]["worker"]["code"] == "NEVER_STARTED"
    lease = _worker(store, NOW)
    # heartbeat alive, main loop silent for longer than any research run
    _, c = _status(store, cfg)
    assert c["worker"]["code"] == "RUNNING"
    store._conn.execute("UPDATE reconcile_runs SET started_utc = ?", (_ts(NOW - 6 * MIN),))
    assert (_status(store, cfg)[1]["worker"]["state"], _status(store, cfg)[1]["worker"]["code"]) == ("warn", "LOOP_STALLED")
    # killed: the lease ran out
    out, c = _status(store, cfg, NOW + 10 * MIN)
    assert (out["overall"], c["worker"]["state"], c["worker"]["code"], c["worker"]["age_seconds"]) == ("bad", "bad", "NO_HEARTBEAT", 600)
    # stopped properly
    store._conn.execute("UPDATE worker_lease SET released_utc = ?", (_ts(NOW),))
    assert lease and _status(store, cfg)[1]["worker"]["code"] == "STOPPED"


def test_a_worker_that_just_started_is_not_stalled(store, cfg):
    _worker(store, NOW - 600 * MIN)
    store._conn.execute(
        "UPDATE worker_lease SET acquired_utc = ?, renewed_utc = ?, lease_expires_utc = ?", (_ts(NOW), _ts(NOW), _ts(NOW + 2 * MIN))
    )
    assert _status(store, cfg)[1]["worker"]["code"] == "RUNNING"


def test_an_old_connected_snapshot_is_not_a_connection(store, cfg):
    _worker(store, NOW, snap_age=7200)
    b = _status(store, cfg)[1]["broker"]
    assert (b["state"], b["code"], b["last_status"], b["age_seconds"]) == ("unknown", "SNAPSHOT_OLD", "CONNECTED", 7200)


def test_broker_down(store, cfg):
    _worker(store, NOW, broker="DISCONNECTED")
    out, c = _status(store, cfg)
    assert (out["overall"], c["broker"]["code"]) == ("bad", "DISCONNECTED")


@pytest.mark.parametrize(("result", "state"), [("MISMATCH", "bad"), ("INCOMPLETE", "warn")])
def test_reconcile_result(store, cfg, result, state):
    _worker(store, NOW, result=result)
    r = _status(store, cfg)[1]["reconcile"]
    assert (r["state"], r["code"]) == (state, result)


def test_reconcile_lock_wins(store, cfg):
    _worker(store, NOW)
    store.set_reconciliation_lock(reasons=["POSITION_MISMATCH"], run_id="r1", now_utc=NOW)
    r = _status(store, cfg)[1]["reconcile"]
    assert (r["state"], r["code"], r["lock_reasons"]) == ("bad", "LOCKED", ["POSITION_MISMATCH"])


def test_prices_are_judged_against_market_hours(store, cfg, monkeypatch):
    _worker(store, NOW)
    _bars(store, "SOXL", [_bar(NOW - 60 * MIN, "30.00")], NOW - 40 * MIN)
    assert _status(store, cfg)[1]["prices"]["code"] == "STALE"
    open_ = dt.datetime(2026, 12, 22, 14, 30, tzinfo=UTC)
    assert _status(store, cfg, open_ + 5 * MIN)[1]["prices"]["code"] == "JUST_OPENED"
    closed = _status(store, cfg, SATURDAY)[1]["prices"]
    assert (closed["state"], closed["code"], closed["daily_expected"]) == ("idle", "MARKET_CLOSED", "2026-12-24")
    monkeypatch.setattr(status_view, "_last_daily_date", lambda s: "2026-12-23" if s == "SOXL" else "2026-12-24")
    late = _status(store, cfg, SATURDAY)[1]["prices"]
    assert (late["state"], late["code"], late["daily_behind"]) == ("warn", "DAILY_BEHIND", ["SOXL"])


def test_last_ai_run(store, cfg):
    assert _status(store, cfg)[1]["ai"]["code"] == "NO_RUN"
    _run(store, "a", "e1", at=NOW - 30 * MIN)
    _run(store, "b", "e1", "TIMEOUT", errors=["LLM timed out"], at=NOW - 20 * MIN)
    _run(store, "replay", "e1", at=NOW - 2 * MIN, replay=1)
    _run(store, "backfill", "e1", at=NOW - 1 * MIN, source=store_mod.BACKFILL_TRIGGER_SOURCE)
    ai = _status(store, cfg)[1]["ai"]
    assert (ai["state"], ai["code"], ai["research_id"]) == ("warn", "LAST_RUN_FAILED", "b")
    assert (ai["last_error"], ai["failures_in_a_row"]) == ("LLM timed out", 1)
    for i in (1, 2):
        _run(store, f"c{i}", "e1", "FAILED", at=NOW - (10 - i) * MIN)
    assert _status(store, cfg)[1]["ai"]["state"] == "bad"
    _run(store, "d", "e1", "RUNNING", at=NOW - 1 * MIN)
    assert _status(store, cfg)[1]["ai"]["code"] == "RUNNING"
    assert _status(store, cfg, NOW + 30 * MIN)[1]["ai"]["code"] == "OVERDUE"


def test_an_unreadable_database_is_reported_not_raised(store, cfg):
    store.db_path = store.db_path.with_name("gone.db")
    out, c = _status(store, cfg)
    assert (out["overall"], list(c), c["database"]["code"]) == ("bad", ["database"], "UNREADABLE")
    assert not store.db_path.exists()  # and it was not created


def test_one_failing_check_leaves_the_others(store, cfg, monkeypatch):
    _worker(store, NOW)
    monkeypatch.setattr(status_view, "_prices_check", lambda *a: 1 / 0)
    _, c = _status(store, cfg)
    assert (c["prices"]["state"], c["prices"]["code"], c["worker"]["code"]) == ("unknown", "CHECK_FAILED", "RUNNING")


# ------------------------------------------------------------------ triggers


def test_nothing_active_on_a_weekend(store, cfg):
    t = _triggers(store, cfg, SATURDAY)
    assert (t["watches"], t["running"], t["latest"], t["errors"]) == ([], [], [], [])
    assert (t["market"]["session"], t["market"]["next_rth_open_utc"]) == ("CLOSED", "2026-12-28T14:30:00+00:00")
    # Monday's first review, but it is only queued if something is waiting or held
    assert t["held_back"]["review"] == {"slot_et": "2026-12-28 10:00", "due_utc": "2026-12-28T15:00:00+00:00", "due_now": False, "will_run": False}


def test_watch_distance_to_a_price(store, cfg):
    _bars(store, "SOXL", [_bar(NOW - 10 * MIN, "39.00"), _bar(NOW - 5 * MIN, "40.00")], NOW)
    _watch(store, "CLOSE_ABOVE", target_price="41")
    _watch(store, "CLOSE_BELOW", target_price="39.80")
    _watch(store, "SQUEEZE_BREAKOUT")
    _watch(store, "PCT_MOVE", target_pct="3")
    rows = _triggers(store, cfg)["watches"]
    got = [(w["condition"], w["last_price"], w["level_kind"], w["level_price"], w["distance_pct"], w["move_pct"]) for w in rows]
    assert got[:2] == [  # nearest first, those without a price line last
        ("CLOSE_BELOW", "40.00", "TARGET", "39.80", "-0.50", None),
        ("CLOSE_ABOVE", "40.00", "TARGET", "41.00", "2.50", None),
    ]
    assert sorted(got[2:]) == [("PCT_MOVE", "40.00", None, None, None, "2.56"), ("SQUEEZE_BREAKOUT", "40.00", None, None, None, None)]
    assert not any(w["paused"] for w in rows) and rows[0]["bar_from_today"] is True


def test_watch_distance_to_vwap_uses_the_workers_own_line(store, cfg):
    _bars(store, "SOXL", [_bar(NOW - 10 * MIN, "40.00"), _bar(NOW - 5 * MIN, "38.00")], NOW)
    _watch(store, "RECLAIM_VWAP")
    w = _triggers(store, cfg)["watches"][0]
    assert (w["level_kind"], w["level_price"], w["distance_pct"]) == ("VWAP", "39.00", "2.63")


def test_daily_sma20_watch(store, cfg):
    days = [dt.date(2026, 11, 20) + dt.timedelta(days=i) for i in range(30)]
    bars = [Bar(d, D(50), D(50), D(50), D(50), D(1)) for d in days[:-1]] + [Bar(days[-1], D(40), D(40), D(40), D(40), D(1))]
    _watch(store, "RECLAIM_SMA20", tf="1d", now=SATURDAY)
    w = _triggers(store, cfg, SATURDAY, daily_bars_override={"SOXL": bars})["watches"][0]
    assert (w["level_kind"], w["level_price"], w["paused"], w["last_bar"]) == ("SMA20", "49.50", False, "2026-12-19")


def test_watch_without_bars_paused_and_expired(store, cfg):
    _watch(store, "RECLAIM_VWAP", now=SATURDAY, ttl=5)
    _watch(store, "CLOSE_ABOVE", sym="TNA", target_price="50", now=SATURDAY, ttl=48)
    _watch(store, "CLOSE_ABOVE", sym="LABU", target_price="50", now=SATURDAY - 600 * MIN, ttl=1)  # past its expiry, not yet flipped
    rows = {w["symbol"]: w for w in _triggers(store, cfg, SATURDAY)["watches"]}
    assert set(rows) == {"SOXL", "TNA"}
    assert [rows["SOXL"][k] for k in ("last_price", "distance_pct", "paused", "expires_before_open")] == [None, None, True, True]
    assert rows["TNA"]["expires_before_open"] is False
    assert store.list_kline_watches(symbol="LABU")[0]["status"] == "ACTIVE"  # the view did not write


def _hold(st, eid, reason, now=NOW, **kw):
    _add(st, eid, now=now, **kw)
    st.gate_events({eid: reason}, now)


def test_held_back_signals_and_the_next_review(store, cfg):
    _hold(store, "n1", "media_news", age_min=30)
    _hold(store, "k1", "candle_alert", kind="KLINE_ALERT", symbols=("TNA",))
    _add(store, "pend", kind="KLINE_ALERT", symbols=("LABU",))  # the worker has not reached the gate yet
    _add(store, "skipped", age_min=300)
    store._conn.execute("UPDATE events SET status = 'EXPIRED_BACKLOG' WHERE event_id = 'skipped'")  # old news: read by nobody
    t = _triggers(store, cfg)
    h = t["held_back"]
    assert sorted((i["type"], i["age_minutes"]) for i in h["items"]) == [("KLINE_ALERT", 5), ("KLINE_ALERT", 5), ("NEWS", 30)]
    assert (h["count"], h["too_old_by_then"]) == (3, 0)
    assert h["review"] == {"slot_et": "2026-12-22 12:00", "due_utc": "2026-12-22T17:00:00+00:00", "due_now": False, "will_run": True}
    assert t["latest"] == [] and "pending_ids" not in h


def test_headlines_that_will_be_too_old_for_mondays_review(store, cfg):
    friday_night = dt.datetime(2026, 12, 26, 1, 0, tzinfo=UTC)
    _hold(store, "n1", "media_news", now=friday_night)
    _hold(store, "k1", "candle_alert", kind="KLINE_ALERT", now=friday_night)
    h = _triggers(store, cfg, friday_night)["held_back"]
    assert ([i["type"] for i in h["items"]], h["count"], h["too_old_by_then"], h["items"][0]["age_minutes"]) == (["KLINE_ALERT"], 1, 1, 5)


def test_a_review_that_is_due_and_already_queued(store, cfg):
    at = dt.datetime(2026, 12, 22, 17, 5, tzinfo=UTC)
    _hold(store, "k1", "candle_alert", kind="KLINE_ALERT", now=at)
    assert _triggers(store, cfg, at)["held_back"]["review"]["due_now"] is True
    store.ingest_scheduled_review(dedupe_key="review:2026-12-22 12:00", symbols=["SOXL"], headline="h", payload={}, now_utc=at, market_session="RTH")
    later = at + 5 * MIN
    h = _triggers(store, cfg, later)["held_back"]
    assert (h["review"]["slot_et"], h["review"]["due_now"], h["review"]["will_run"], h["count"]) == ("2026-12-22 13:00", False, False, 0)


def test_policy_off(store, cfg):
    cfg["trigger_policy"]["enabled"] = False
    _add(store, "k1", kind="KLINE_ALERT")
    t = _triggers(store, cfg)
    assert t["held_back"] == {"policy_on": False, "count": 0, "items": [], "review": None}
    assert [x["outcome"]["code"] for x in t["latest"]] == ["QUEUED"]  # nothing is held back: it goes straight to the AI


def test_latest_triggers_and_how_they_ended(store, cfg):
    def fired(eid, age, status="DONE"):
        _add(store, eid, kind="KLINE_WATCH", age_min=age)
        store._conn.execute("UPDATE events SET status = ? WHERE event_id = ?", (status, eid))

    fired("queued", 1, "PENDING")
    fired("running", 2, "PROCESSING")
    fired("bought", 3)
    fired("vetoed", 4)
    fired("refused", 5)
    fired("later", 6)
    fired("held", 7)
    fired("broke", 8, "FAILED")
    _run(store, "r2", "running", "RUNNING", at=NOW - 2 * MIN)
    _run(store, "r3", "bought", decisions=[{"symbol": "SOXL", "action": "BUY"}])
    _order(store, "r3", "SOXL", "BUY", "FILLED")
    veto = {"symbol": "SOXS", "action": "HOLD", "blocked_reason": "risk review veto: too wide"}
    _run(store, "r4", "vetoed", decisions=[veto, {"symbol": "TNA", "action": "HOLD"}])
    _run(store, "r5", "refused", decisions=[{"symbol": "TNA", "action": "SELL"}])
    _risk(store, "r5", "TNA", "SELL", "REJECTED", ["no position", "again"])
    _run(store, "r6", "later", decisions=[{"symbol": "TNA", "action": "SELL"}])
    _risk(store, "r6", "TNA", "SELL", "DEFERRED", ["market closed"])
    _run(store, "r7", "held", decisions=[{"symbol": "TNA", "action": "HOLD"}])
    _run(store, "r8", "broke", "FAILED", errors=["boom"])
    t = _triggers(store, cfg)
    got = {x["event_id"]: x["outcome"] for x in t["latest"]}
    assert list(got) == ["queued", "running", "bought", "vetoed", "refused", "later", "held", "broke"]
    assert {k: v["code"] for k, v in got.items()} == {
        "queued": "QUEUED", "running": "RUNNING", "bought": "ORDERED", "vetoed": "REFUSED",
        "refused": "REFUSED", "later": "DEFERRED", "held": "HOLD", "broke": "FAILED",
    }  # fmt: skip
    assert got["bought"]["trades"] == [{"symbol": "SOXL", "action": "BUY", "state": "ORDERED", "order_status": "FILLED", "reason": None}]
    assert [(x["symbol"], x["reason"]) for x in got["vetoed"]["trades"]] == [("SOXS", "risk review veto: too wide")]
    assert got["refused"]["trades"][0]["reason"] == "no position; again"
    assert (got["held"]["reason"], got["broke"]["reason"]) == ("nothing to do", "boom")
    assert [r["research_id"] for r in t["running"]] == ["r2"]


def test_a_run_is_suspect_when_the_worker_is_gone_or_it_takes_too_long(store, cfg):
    _run(store, "r", "e", "RUNNING", at=NOW - 1 * MIN)
    assert _triggers(store, cfg)["running"][0]["suspect"] is True
    _worker(store, NOW)
    assert _triggers(store, cfg)["running"][0]["suspect"] is False
    store._conn.execute("UPDATE research_runs SET started_utc = ?", (_ts(NOW - 30 * MIN),))
    assert _triggers(store, cfg)["running"][0]["suspect"] is True


def test_excluded_funds_never_show(store, cfg):
    _add(store, "k1", kind="KLINE_WATCH", symbols=("TQQQ", "SOXL"))
    _watch(store, "RECLAIM_VWAP")
    store._conn.execute("UPDATE kline_watches SET symbol = 'SQQQ'")
    t = _triggers(store, cfg)
    assert t["watches"] == [] and t["latest"][0]["symbols"] == ["SOXL"]


def test_a_failing_part_is_named(store, cfg, monkeypatch):
    monkeypatch.setattr(status_view, "_watches", lambda *a: 1 / 0)
    t = _triggers(store, cfg)
    assert t["errors"] == ["watches"] and t["watches"] == [] and t["held_back"]["policy_on"] is True


# ------------------------------------------------------------------ routes


def _get(store, cfg, path, now=NOW, **query):
    return api.handle_request(
        method="GET", path=path, query={k: [v] for k, v in query.items()}, body=None, store=store, cfg=cfg, clock=lambda: now
    )


def test_routes_read_only_and_health_unchanged(store, cfg):
    _worker(store, NOW)
    _add(store, "k1", kind="KLINE_ALERT")
    _watch(store, "RECLAIM_VWAP", ttl=1, now=NOW - 300 * MIN)
    before = "\n".join(store._conn.iterdump())
    assert _get(store, cfg, "/api/desk/health") == (200, {"status": "ok", "checked_utc": _ts(NOW)})
    assert _get(store, cfg, "/api/desk/status")[0] == 200
    assert _get(store, cfg, "/api/desk/triggers")[0] == 200
    assert "\n".join(store._conn.iterdump()) == before


def test_decisions_can_be_filtered_by_the_taipei_day(store, cfg):
    _run(store, "late", "e1", at=dt.datetime(2026, 12, 24, 17, 40, tzinfo=UTC))  # 01:40 on the 25th in Taipei
    _run(store, "early", "e2", at=dt.datetime(2026, 12, 24, 15, 0, tzinfo=UTC))  # 23:00 on the 24th

    def ids(**q):
        return [i["research_id"] for i in _get(store, cfg, "/api/desk/decisions", **q)[1]["items"]]

    assert ids(date="2026-12-25", tz="taipei") == ["late"]
    assert ids(date="2026-12-24", tz="taipei") == ["early"]
    assert ids(date="2026-12-24") == ["late", "early"]
    assert ids(date="nonsense") == []


def test_a_crash_answers_500_instead_of_dropping_the_connection(store, cfg, monkeypatch):
    srv = api.make_server(port=0, store=store, cfg=cfg)  # bound, never served: the suite allows no connection
    sent = []
    monkeypatch.setattr(api, "handle_request", lambda **k: 1 / 0)
    monkeypatch.setattr(api, "_write_json", lambda handler, code, payload: sent.append((code, payload)))
    try:
        handler = srv.RequestHandlerClass.__new__(srv.RequestHandlerClass)
        handler.headers, handler.path = {}, "/api/desk/status"
        handler.do_GET()
    finally:
        srv.server_close()
    assert sent == [(500, {"detail": "internal error"})]


def test_the_server_queues_a_burst_of_page_requests(store, cfg):
    srv = api.make_server(port=0, store=store, cfg=cfg)
    srv.server_close()
    assert srv.request_queue_size >= 100  # the default 5 refused some of 40 connections opened at once
