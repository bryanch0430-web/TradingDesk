"""Read-only API additions for the chart level lines and the AI K-line watch views (tmp SQLite only)."""

from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal

from event_desk import api, settings
from event_desk import store as store_mod
from event_desk.data import Bar
from event_desk.market_data import MarketDataService

UTC = dt.timezone.utc
NOW = dt.datetime(2026, 12, 15, 15, 0, tzinfo=UTC)
TID = "FAZ-20261211T174000Z"


def _fill(action, qty, price, utc, rid, ref, fid, sym="FAZ"):
    return {
        "fill_id": fid, "order_ref": ref, "research_id": rid, "symbol": sym, "action": action,
        "filled_qty": qty, "fill_price": price, "fill_utc": utc, "commission": None,
    }


FILLS = [
    _fill("BUY", 100, "40.00", "2026-12-11T17:40:00+00:00", "r1", "o1", "a1"),
    _fill("SELL", 100, "42.50", "2026-12-14T18:25:00+00:00", "r3", "o3", "a2"),
    _fill("BUY", 5, "400", "2026-12-11T17:40:00+00:00", "rq", "oq", "q1", sym="QQQ"),
]


def _daily(n=30):
    out, d = [], dt.date(2026, 11, 2)
    while len(out) < n:
        if d.weekday() < 5:
            p = Decimal("40")
            out.append(Bar(d, p, p + 1, p - 1, p, Decimal("1000")))
        d += dt.timedelta(days=1)
    return out


def _run(store, rid, decisions, event_id="e1", trigger="NEWS"):
    with store._lock:
        store._conn.execute(
            "INSERT INTO research_runs (research_id, event_id, trigger_type, trigger_source, as_of_utc, "
            "started_utc, provider, model, prompt_version, status, decisions_json, trigger_snapshot_json, "
            "holdings_snapshot_json) VALUES (?,?,?,'x','2026-12-11T17:00:00+00:00',"
            "'2026-12-11T17:00:00+00:00','p','m','v','OK',?, '{}', '{}')",
            (rid, event_id, trigger, json.dumps(decisions)),
        )


def _event(store, event_id, event_type="NEWS", payload=None):
    with store._lock:
        store._conn.execute(
            "INSERT INTO events (event_id, event_type, source, dedupe_key, received_utc, market_session, "
            "symbols_json, headline, payload_json, status, created_utc, updated_utc) "
            "VALUES (?,?,'t',?,'2026-12-11T17:00:00+00:00','RTH','[\"FAZ\"]','h',?,'DONE',"
            "'2026-12-11T17:00:00+00:00','2026-12-11T17:00:00+00:00')",
            (event_id, event_type, f"k:{event_id}", json.dumps(payload or {})),
        )


def _setup(tmp_path, monkeypatch, fills=FILLS):
    store = store_mod.DeskStore(tmp_path / "t.db")
    monkeypatch.setattr(store, "list_fills", lambda symbol=None: list(fills))
    # Phase 2: /api/desk/trades builds the OBSERVED_STRATEGY_LEDGER from raw fills joined to live order rows
    monkeypatch.setattr(store, "list_fills_raw", lambda symbol=None: list(fills))
    _live = {
        x["order_ref"]: {"order_ref": x["order_ref"], "symbol": x["symbol"], "action": x["action"], "source_mode": "live",
                         "created_utc": x["fill_utc"]}
        for x in reversed(list(fills))
    }
    _orig_list_orders = store.list_orders
    monkeypatch.setattr(
        store, "list_orders",
        lambda statuses=None, symbol=None, limit=200: (
            list(_live.values()) if (statuses is None and symbol is None and limit == -1)
            else _orig_list_orders(statuses, symbol, limit)
        ),
    )
    md = MarketDataService(store=store, daily_bars_override={"FAZ": _daily()})
    cfg = settings.load()
    cfg = {**cfg, "profitability": {**cfg.get("profitability", {}),
                                    "default_trailing_stop_pct": 6.0, "default_take_profit_pct": 12.0}}

    def get(path, query=None, now=NOW):
        return api.handle_request(
            method="GET", path=path, query=query or {}, body=None, store=store, cfg=cfg,
            market_data=md, clock=lambda: now,
        )

    return store, get


def test_trade_detail_levels_use_entry_decision_stop_and_default_take_profit(tmp_path, monkeypatch):
    store, get = _setup(tmp_path, monkeypatch)
    _event(store, "e1")
    _run(store, "r1", [{"symbol": "FAZ", "action": "BUY", "size_pct": 5, "stop_pct": 5, "rationale": "x"}])
    code, p = get(f"/api/desk/trades/{TID}")
    lv = p["levels"]
    assert code == 200 and lv["entry_research_id"] == "r1" and Decimal(lv["basis_price"]) == Decimal("40")
    assert lv["stop"] == {"price": "38.00", "pct": 5.0, "source": "decision"}
    assert lv["take_profit"] == {"price": "44.80", "pct": 12.0, "source": "default"}
    assert [(e["price"], e["qty"], e["simulated"], e["order_ref"]) for e in lv["exits"]] == [("42.5000", 100, False, "o3")]
    assert lv["exits"][0]["time_utc"].startswith("2026-12-14T18:25:00")
    store.close()


def test_trade_levels_fall_back_to_default_stop_without_a_decision(tmp_path, monkeypatch):
    store, get = _setup(tmp_path, monkeypatch)
    lv = get(f"/api/desk/trades/{TID}")[1]["levels"]
    assert lv["stop"] == {"price": "37.60", "pct": 6.0, "source": "default"}
    assert lv["take_profit"]["price"] == "44.80"
    store.close()


def test_trade_levels_mark_a_simulated_exit(tmp_path, monkeypatch):
    store, _ = _setup(tmp_path, monkeypatch)
    trade = {
        "symbol": "FAZ", "avg_cost": "40.0000",
        "legs": [
            {"action": "BUY", "research_id": None, "order_ref": "o1", "qty": 10, "price": "40.0000",
             "first_fill_utc": "2026-12-11T17:40:00+00:00"},
            {"action": "SELL", "research_id": "rb", "order_ref": "bf1", "qty": 10, "price": "39.1000",
             "first_fill_utc": "2026-12-12T15:00:00+00:00", "simulated": True},
        ],
    }
    lv = api._trade_levels(trade, store, {"profitability": {"default_trailing_stop_pct": 0, "default_take_profit_pct": 0}})
    assert lv["stop"] is None and lv["take_profit"] is None
    assert lv["exits"] == [{
        "price": "39.1000", "time_utc": "2026-12-12T15:00:00+00:00", "qty": 10, "simulated": True,
        "order_ref": "bf1", "research_id": "rb",
    }]
    assert api._trade_levels({"symbol": "FAZ", "legs": []}, store, {})["basis_price"] is None
    store.close()


def test_chart_overlays_trades_and_watches_of_every_status_without_writing(tmp_path, monkeypatch):
    store, get = _setup(tmp_path, monkeypatch)
    t0 = dt.datetime(2026, 12, 15, 10, 0, tzinfo=UTC)
    mk = lambda cond, hours, sym="FAZ": store.upsert_kline_watch(  # noqa: E731
        symbol=sym, timeframe="5m", condition=cond, note="n", created_utc=t0, expires_utc=t0 + dt.timedelta(hours=hours),
    )
    live, stale, gone, other = mk("RECLAIM_VWAP", 8), mk("CLOSE_ABOVE", 2), mk("CLOSE_BELOW", 8), mk("CLOSE_ABOVE", 8, "TNA")
    store.cancel_kline_watch(gone["watch_id"], now_utc=t0)
    monkeypatch.setattr(store, "expire_kline_watches", lambda *a, **k: (_ for _ in ()).throw(AssertionError("wrote")))
    code, p = get("/api/desk/chart/overlays", {"symbol": ["faz"]})
    assert code == 200 and p["symbol"] == "FAZ"
    assert [t["trade_id"] for t in p["trades"]] == [TID] and p["trades"][0]["levels"]["stop"]["price"] == "37.60"
    assert p["trades"][0]["status"] == "CLOSED" and p["trades"][0]["closed_utc"]
    by = {w["watch_id"]: w for w in p["watches"]}
    assert other["watch_id"] not in by and len(by) == 3
    assert by[live["watch_id"]]["effective_status"] == "ACTIVE"
    assert by[stale["watch_id"]]["status"] == "ACTIVE" and by[stale["watch_id"]]["effective_status"] == "EXPIRED"
    assert by[gone["watch_id"]]["effective_status"] == "CANCELLED"
    assert store.list_kline_watches(status="ACTIVE", symbol="FAZ")[0]["status"] == "ACTIVE"  # nothing was flipped
    assert get("/api/desk/chart/overlays", {"symbol": ["QQQ"]})[0] == 404
    assert get("/api/desk/chart/overlays", {"symbol": ["NOPE"]})[0] == 404
    assert get("/api/desk/chart/overlays")[0] == 404
    store.close()


def test_decision_detail_lists_watches_the_run_set_cancelled_or_was_triggered_by(tmp_path, monkeypatch):
    store, get = _setup(tmp_path, monkeypatch)
    t0 = dt.datetime(2026, 12, 15, 10, 0, tzinfo=UTC)
    made = store.upsert_kline_watch(
        symbol="FAZ", timeframe="5m", condition="RECLAIM_VWAP", note="RTH re-check", created_utc=t0,
        expires_utc=t0 + dt.timedelta(hours=8), source_research_id="r1",
    )
    old = store.upsert_kline_watch(
        symbol="FAZ", timeframe="5m", condition="CLOSE_BELOW", target_price="39", created_utc=t0,
        expires_utc=t0 + dt.timedelta(hours=8), source_research_id="r0",
    )
    store.cancel_kline_watch(old["watch_id"], now_utc=t0)
    _event(store, "e1")
    _run(store, "r1", [])
    store.add_tool_call("r1", 1, "set_kline_watch", {"symbol": "FAZ"}, "why", t0, 5, "OK", "s", made)
    store.add_tool_call("r1", 2, "cancel_kline_watch", {"watch_id": old["watch_id"]}, "why", t0, 5, "OK", "s",
                        {"watch_id": old["watch_id"], "cancelled": True})
    store.add_tool_call("r1", 3, "set_kline_watch", {"symbol": "FAZ"}, "why", t0, 5, "OK", "s",
                        {"status": "SKIPPED_REPLAY"})
    store.add_tool_call("r1", 4, "cancel_kline_watch", {"watch_id": "kw_missing"}, "why", t0, 5, "OK", "s", None)
    code, p = get("/api/desk/decisions/r1")
    ws = {w["watch_id"]: w for w in p["kline_watches"]}
    assert code == 200 and list(ws) == [made["watch_id"], old["watch_id"], "kw_missing"]
    assert ws[made["watch_id"]]["relation"] == "SET" and ws[made["watch_id"]]["step"] == 1
    assert ws[made["watch_id"]]["effective_status"] == "ACTIVE" and ws[made["watch_id"]]["note"] == "RTH re-check"
    assert ws[old["watch_id"]]["relation"] == "CANCEL" and ws[old["watch_id"]]["effective_status"] == "CANCELLED"
    assert ws["kw_missing"] == {"watch_id": "kw_missing", "relation": "CANCEL", "step": 4, "tool_status": "OK", "found": False}

    _event(store, "e2", "KLINE_WATCH", {"watch_id": made["watch_id"], "symbol": "FAZ"})
    _run(store, "r2", [], event_id="e2", trigger="KLINE_WATCH")
    p2 = get("/api/desk/decisions/r2", now=t0 + dt.timedelta(hours=9))[1]
    assert [(w["watch_id"], w["relation"], w["effective_status"]) for w in p2["kline_watches"]] == [
        (made["watch_id"], "TRIGGERED_THIS", "EXPIRED")
    ]
    _event(store, "e3")
    _run(store, "r9", [], event_id="e3")
    assert get("/api/desk/decisions/r9")[1]["kline_watches"] == []
    store.close()


def test_open_trade_is_flagged_while_a_downtime_backfill_is_running(tmp_path, monkeypatch):
    open_fills = [_fill("BUY", 100, "40.00", "2026-12-11T17:40:00+00:00", "r1", "o1", "a1")]
    store, get = _setup(tmp_path, monkeypatch, fills=open_fills)
    outage = {
        "outage_id": "out1", "gap_start_utc": "2026-12-12T14:00:00+00:00", "gap_end_utc": "2026-12-12T20:00:00+00:00",
        "detected_utc": "2026-12-12T20:00:00+00:00", "basis": "heartbeat", "status": "PENDING", "note": "",
        "created_utc": "2026-12-12T20:00:00+00:00", "updated_utc": "2026-12-12T20:00:00+00:00",
    }
    states = [dict(outage)]
    monkeypatch.setattr(
        store, "list_downtime_outages",
        lambda statuses=None: [o for o in states if statuses is None or o["status"] in statuses],
    )
    item = lambda: get("/api/desk/trades")[1]["items"][0]  # noqa: E731
    assert item()["status"] == "OPEN" and "backfill_running" not in item()  # queued, not running yet
    states[0]["status"] = "RUNNING"
    assert item()["backfill_running"] is True
    assert get(f"/api/desk/trades/{TID}")[1]["trade"]["backfill_running"] is True
    states[0]["gap_end_utc"] = "2026-12-10T20:00:00+00:00"  # the gap ended before this trade opened
    assert "backfill_running" not in item()
    states[0].update(status="DONE", gap_end_utc="2026-12-12T20:00:00+00:00")
    assert "backfill_running" not in item()
    assert api._opened_by("bad", None) is True
    store.close()


def test_closed_trade_is_never_flagged_as_backfill_running(tmp_path, monkeypatch):
    store, get = _setup(tmp_path, monkeypatch)
    monkeypatch.setattr(store, "list_downtime_outages", lambda statuses=None: [{"gap_end_utc": "2026-12-16T00:00:00+00:00"}])
    t = get("/api/desk/trades")[1]["items"][0]
    assert t["status"] == "CLOSED" and "backfill_running" not in t
    store.close()
