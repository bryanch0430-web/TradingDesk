from __future__ import annotations

import datetime as dt
import json
import sqlite3
from decimal import Decimal

import pytest

from event_desk import api, settings
from event_desk import store as store_mod
from event_desk.data import Bar
from event_desk.market_data import MarketDataService

UTC = dt.timezone.utc
NOW = dt.datetime(2026, 12, 15, 15, 0, tzinfo=UTC)
TID = "FAZ-20261211T174000Z"


def f(sym, action, qty, price, utc, rid, ref, fid):
    return {
        "fill_id": fid, "order_ref": ref, "research_id": rid, "symbol": sym, "action": action,
        "filled_qty": qty, "fill_price": price, "fill_utc": utc, "commission": None,
    }


FILLS = [
    f("FAZ", "BUY", 100, "36.65", "2026-12-11T17:40:00+00:00", "r1", "o1", "a1"),
    f("FAZ", "BUY", 39, "36.65", "2026-12-11T17:40:01+00:00", "r1", "o1", "a2"),
    f("FAZ", "BUY", 139, "36.58", "2026-12-11T18:27:00+00:00", "r2", "o2", "a3"),
    f("FAZ", "SELL", 153, "38.20", "2026-12-14T18:25:00+00:00", "r3", "o3", "a4"),
    f("FAZ", "SELL", 47, "38.20", "2026-12-14T18:25:00+00:00", "r3", "o3", "a5"),
    f("FAZ", "SELL", 78, "38.20", "2026-12-14T18:25:00+00:00", "r3", "o3", "a6"),
    f("QQQ", "BUY", 5, "400", "2026-12-11T17:40:00+00:00", "rq", "oq", "q1"),
]


def _daily(n=30):
    out, d = [], dt.date(2026, 11, 2)
    while len(out) < n:
        if d.weekday() < 5:
            p = Decimal("36")
            out.append(Bar(d, p, p + 1, p - 1, p + Decimal("0.5"), Decimal("1000")))
        d += dt.timedelta(days=1)
    return out


def _bars(closes: dict[str, str]):
    return [
        Bar(dt.date.fromisoformat(d), Decimal(c), Decimal(c), Decimal(c), Decimal(c), Decimal("1000"))
        for d, c in sorted(closes.items())
    ]


def _setup(tmp_path, monkeypatch, fills=FILLS, now=NOW, bars=None):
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
    md = MarketDataService(store=store, daily_bars_override={"FAZ": _daily(), **(bars or {})})
    cfg = settings.load()

    def get(path, query=None, **kw):
        return api.handle_request(
            method="GET", path=path, query=query or {}, body=None, store=store, cfg=cfg,
            market_data=md, clock=lambda: now, **kw,
        )

    return store, get


def test_api_trades_list_summary_and_excluded_symbol_dropped(tmp_path, monkeypatch):
    _, get = _setup(tmp_path, monkeypatch)
    code, p = get("/api/desk/trades")
    assert code == 200 and [t["symbol"] for t in p["items"]] == ["FAZ"]
    assert p["summary"]["realized_usd"] == "440.63" and p["summary"]["gross_of_commission"] is True
    assert "QQQ" not in json.dumps(p)


def test_api_trades_does_not_write_or_touch_broker(tmp_path, monkeypatch):
    store, get = _setup(tmp_path, monkeypatch)

    def boom(*a, **k):
        raise AssertionError("wrote")

    monkeypatch.setattr(store, "backfill_daily_pnl_from_snapshots", boom)

    class Boom:
        def __getattr__(self, name):
            raise AssertionError("broker touched")

    assert get("/api/desk/trades", executor=Boom())[0] == 200
    assert get(f"/api/desk/trades/{TID}", executor=Boom())[0] == 200


def test_api_trade_detail_legs_markers_and_window(tmp_path, monkeypatch):
    _, get = _setup(tmp_path, monkeypatch)
    code, p = get(f"/api/desk/trades/{TID}")
    assert code == 200 and p["trade"]["trade_id"] == TID
    assert len(p["markers"]) == 3 and p["timeframe"] == "1h"
    assert p["bars"] == [] and p["available"] is False and "NO_CACHED_BARS" in p["reasons"]
    assert all(d["found"] is False for d in p["decisions"])
    assert p["position"] == {"avg_cost": "36.6150"}
    assert p["markers"][0]["kind"] == "FILL_BUY" and p["markers"][0]["filled_qty"] == 139
    assert [m["kind"] for m in p["markers"]] == ["FILL_BUY", "FILL_BUY", "FILL_SELL"]  # B6


def test_api_trade_detail_reads_cached_bars_inside_window_and_briefs(tmp_path, monkeypatch):
    store, get = _setup(tmp_path, monkeypatch)
    t0 = dt.datetime(2026, 12, 11, 12, 0, tzinfo=UTC)
    bars = [
        {"bar_utc": (t0 + dt.timedelta(hours=h)).isoformat(), "open": "36", "high": "37", "low": "35",
         "close": "36.5", "volume": "10"}
        for h in range(0, 80, 4)
    ]
    store.upsert_mtf_bars("FAZ", "1h", bars, "test", False, NOW)
    with store._lock:
        store._conn.execute(
            "INSERT INTO research_runs (research_id, event_id, trigger_type, trigger_source, as_of_utc, "
            "started_utc, provider, model, prompt_version, status, decisions_json, trigger_snapshot_json, "
            "holdings_snapshot_json) VALUES ('r1','e','NEWS','x','2026-12-11T17:00:00+00:00',"
            "'2026-12-11T17:00:00+00:00','p','m','v','DONE',?, '{}', '{}')",
            (json.dumps([{"symbol": "FAZ", "action": "BUY", "size_pct": 5, "rationale": "x" * 300}]),),
        )
    code, p = get(f"/api/desk/trades/{TID}")
    assert code == 200 and p["available"] is True and p["reasons"] == []
    assert p["timezone"] == "America/New_York"
    times = [b["time"] for b in p["bars"]]
    assert times and times[0] >= "2026-12-11T11:40" and "sma20" in p["bars"][0] and "vwap" in p["bars"][0]
    by = {d["research_id"]: d for d in p["decisions"]}
    assert by["r1"]["found"] is True and by["r1"]["action"] == "BUY" and len(by["r1"]["rationale"]) == 140
    assert by["r2"]["found"] is False


def test_api_trade_detail_rejects_bad_ids(tmp_path, monkeypatch):
    _, get = _setup(tmp_path, monkeypatch)
    for bad in ["..%2Fx", "faz-20261211T174000Z", "FAZ-2026", "FAZ-20991231T000000Z"]:
        assert get(f"/api/desk/trades/{bad}")[0] == 404


def test_api_trades_limit_clamped(tmp_path, monkeypatch):
    _, get = _setup(tmp_path, monkeypatch)
    assert len(get("/api/desk/trades", query={"limit": ["abc"]})[1]["items"]) <= 100
    assert len(get("/api/desk/trades", query={"limit": ["0"]})[1]["items"]) == 1


# ---- fix wave (final review 2026-12-16) ----

OPEN_FILLS = [f("TNA", "BUY", 10, "40", "2026-12-11T15:00:00+00:00", "rt", "ot", "t1")]
OPEN_TID = "TNA-20261211T150000Z"
TNA_BARS = {"TNA": _bars({"2026-12-11": "41", "2026-12-14": "42"})}


def _snap(positions, status="CONNECTED", taken="2026-12-15T14:59:00+00:00"):
    return {
        "source": "ibkr_paper" if status.startswith("CONNECTED") else "unavailable",
        "account": "DU****814", "port": 4002, "taken_utc": taken, "connection_status": status,
        "readonly_only": True, "values": {}, "positions": positions, "open_orders": [],
    }


def test_api_trades_today_date_session_rows_and_basis(tmp_path, monkeypatch):
    _, get = _setup(tmp_path, monkeypatch)
    code, p = get("/api/desk/trades")
    assert code == 200
    assert (p["summary"]["today_date"], p["summary"]["day_basis"]) == ("2026-12-15", "adjusted_close")
    assert [d["date"] for d in p["days"]] == ["2026-12-15", "2026-12-14", "2026-12-11"]  # no weekend rows
    assert p["summary"]["today_usd"] == p["days"][0]["pnl_usd"] == "0.00"


def test_api_trades_before_open_today_is_previous_session(tmp_path, monkeypatch):
    _, get = _setup(tmp_path, monkeypatch, now=dt.datetime(2026, 12, 15, 14, 0, tzinfo=UTC))  # 09:00 ET
    p = get("/api/desk/trades")[1]
    assert p["summary"]["today_date"] == "2026-12-14" and p["days"][0]["date"] == "2026-12-14"


def test_api_trades_stale_today_mark(tmp_path, monkeypatch):
    _, get = _setup(tmp_path, monkeypatch, fills=OPEN_FILLS, bars=TNA_BARS)
    p = get("/api/desk/trades")[1]
    (t,) = p["items"]
    assert (t["mark"], t["mark_date"], t["mark_source"], t["unrealized_pnl_usd"]) == (
        "42.0000", "2026-12-14", "daily_close", "20.00",
    )
    today = p["days"][0]
    assert (today["date"], today["pnl_usd"], today["cum_pnl_usd"], today["reasons"]) == (
        "2026-12-15", None, None, ["STALE_MARK:TNA"],
    )
    assert p["days"][1]["cum_pnl_usd"] == "20.00" and p["summary"]["today_usd"] is None
    assert "STALE_MARK:TNA" in p["summary"]["reasons"]


def test_api_trades_fresh_live_bid_prices_today(tmp_path, monkeypatch):
    store, get = _setup(tmp_path, monkeypatch, fills=OPEN_FILLS, bars=TNA_BARS)
    monkeypatch.setattr(
        store, "get_latest_mark",
        lambda sym: {"price": "43", "source": "live_bid", "utc": "2026-12-15T14:59:30+00:00"},
    )
    p = get("/api/desk/trades")[1]
    (t,) = p["items"]
    assert (t["mark"], t["mark_date"], t["mark_source"], t["avg_cost"]) == (
        "43.0000", "2026-12-15", "live_bid", "40.0000",
    )
    today = p["days"][0]
    assert (today["date"], today["pnl_usd"], today["cum_pnl_usd"], today["reasons"]) == ("2026-12-15", "10.00", "30.00", [])
    assert p["summary"]["cumulative_usd"] == today["cum_pnl_usd"] and p["summary"]["today_usd"] == "10.00"  # B9
    d = get(f"/api/desk/trades/{OPEN_TID}")[1]
    assert d["position"] == {"avg_cost": "40.0000"} and [m["kind"] for m in d["markers"]] == ["FILL_BUY"]


def test_position_mark_live_bid_branch(tmp_path, monkeypatch):
    store = store_mod.DeskStore(tmp_path / "m.db")
    md = MarketDataService(store=store, daily_bars_override=TNA_BARS)
    mark = {"price": "43", "source": "live_bid", "utc": "2026-12-15T14:59:00+00:00"}
    monkeypatch.setattr(store, "get_latest_mark", lambda sym: mark)
    assert api._position_mark("TNA", store, md, NOW) == {
        "price": Decimal("43"), "source": "live_bid", "price_date": "2026-12-14", "price_utc": mark["utc"],
    }
    mark["utc"] = "2026-12-15T14:50:00+00:00"  # ten minutes old -> the daily close
    assert api._position_mark("TNA", store, md, NOW) == {
        "price": Decimal("42"), "source": "daily_close", "price_date": "2026-12-14", "price_utc": None,
    }
    mark.update(source="daily_close", utc="2026-12-15T14:59:59+00:00")  # not a live bid -> the daily close
    assert api._position_mark("TNA", store, md, NOW)["source"] == "daily_close"


def test_api_trades_qty_mismatch_uses_connected_snapshot_only(tmp_path, monkeypatch):
    store, get = _setup(tmp_path, monkeypatch, fills=OPEN_FILLS, bars=TNA_BARS)

    def item():
        return get("/api/desk/trades")[1]["items"][0]

    store.save_holdings_snapshot(_snap([{"symbol": "TNA", "quantity": "8"}]))
    t = item()
    assert "QTY_MISMATCH" in t["reasons"] and t["unrealized_pnl_usd"] is None and t["pnl_usd"] is None
    store.save_holdings_snapshot(_snap([{"symbol": "TNA", "quantity": 10.0}]))
    t = item()
    assert "QTY_MISMATCH" not in t["reasons"] and t["unrealized_pnl_usd"] == "20.00"
    store.save_holdings_snapshot(_snap([], status="DISCONNECTED"))  # gateway down: no positions, no check
    assert "QTY_MISMATCH" not in item()["reasons"]
    store.save_holdings_snapshot(_snap([], taken="2026-12-11T14:00:00+00:00"))  # taken before the fill
    assert "QTY_MISMATCH" not in item()["reasons"]


def test_api_trades_bad_fill_time_reported(tmp_path, monkeypatch):
    bad = f("FAZ", "BUY", 1, "36", "garbage", "rx", "ox", "x1")
    _, get = _setup(tmp_path, monkeypatch, fills=FILLS + [bad])
    code, p = get("/api/desk/trades")
    assert code == 200 and "BAD_FILL_TIME" in p["summary"]["reasons"]
    assert p["summary"]["realized_usd"] == "440.63"
    assert get(f"/api/desk/trades/{TID}")[0] == 200


def test_api_trade_detail_rejects_trailing_newline_before_any_read(tmp_path, monkeypatch):
    _, get = _setup(tmp_path, monkeypatch)

    def boom(*a, **k):
        raise AssertionError("a bad trade id passed the regex")

    monkeypatch.setattr(api, "_trades_context", boom)
    assert get(f"/api/desk/trades/{TID}%0A")[0] == 404


_WRITE_ACTIONS = {
    getattr(sqlite3, n)
    for n in dir(sqlite3)
    if n.startswith(("SQLITE_CREATE_", "SQLITE_DROP_")) or n in ("SQLITE_INSERT", "SQLITE_UPDATE", "SQLITE_DELETE", "SQLITE_ALTER_TABLE")
}


def test_api_trades_routes_never_write_to_sqlite(tmp_path, monkeypatch):
    store, get = _setup(tmp_path, monkeypatch, fills=FILLS + OPEN_FILLS, bars=TNA_BARS)
    store.save_holdings_snapshot(_snap([{"symbol": "TNA", "quantity": "10"}]))
    denied: list = []

    def guard(action, *args):
        if action in _WRITE_ACTIONS:
            denied.append((action, args))
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK

    store._conn.set_authorizer(guard)
    try:
        with pytest.raises(sqlite3.DatabaseError):  # the guard really denies a write
            store._conn.execute("DELETE FROM order_fills")
        denied.clear()
        assert get("/api/desk/trades")[0] == 200
        assert get(f"/api/desk/trades/{TID}")[0] == 200
        assert get(f"/api/desk/trades/{OPEN_TID}")[0] == 200
    finally:
        store._conn.set_authorizer(None)
    assert denied == []
