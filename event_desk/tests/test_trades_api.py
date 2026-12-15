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


def _setup(tmp_path, monkeypatch, fills=FILLS):
    store = store_mod.DeskStore(tmp_path / "t.db")
    monkeypatch.setattr(store, "list_fills", lambda symbol=None: list(fills))
    md = MarketDataService(store=store, daily_bars_override={"FAZ": _daily()})
    cfg = settings.load()

    def get(path, query=None, **kw):
        return api.handle_request(
            method="GET", path=path, query=query or {}, body=None, store=store, cfg=cfg,
            market_data=md, clock=lambda: NOW, **kw,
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
    assert p["markers"][0]["kind"] == "FILL_FULL" and p["markers"][0]["filled_qty"] == 139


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
