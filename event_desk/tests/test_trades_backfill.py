from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal

import pytest

from event_desk import api, settings, trades
from event_desk import store as store_mod
from event_desk.market_data import MarketDataService

D = Decimal
UTC = dt.timezone.utc
NOW = dt.datetime(2026, 12, 16, 16, 0, tzinfo=UTC)


def f(sym, action, qty, price, utc, ref, fid, rid=None):
    return {
        "fill_id": fid, "order_ref": ref, "research_id": rid, "symbol": sym, "action": action,
        "filled_qty": qty, "fill_price": price, "fill_utc": utc, "commission": None,
    }


def row(rid, sym, qty, price, utc, **kw):
    base = {
        "id": rid, "outage_id": "o1", "symbol": sym, "quantity": str(qty), "fill_price": price, "fill_utc": utc,
        "reason_code": "STOP", "research_id": f"rs{rid}", "fill_basis": "5m_bar_low",
        "gap_start_utc": "2026-12-15T20:00:00+00:00", "gap_end_utc": "2026-12-16T13:00:00+00:00",
        "status": "APPLIED",
    }
    return base | kw


BUY = f("ABC", "BUY", 79, "40.21", "2026-12-15T15:00:00+00:00", "b1", "b1", "r0")
REAL = f("ABC", "SELL", 79, "40.30", "2026-12-16T14:30:00+00:00", "s1", "s1", "r9")
SIM = row(7, "ABC", 79, "39.99", "2026-12-15T20:50:00+00:00")


def _run(fills, rows, holdings=None):
    counted, adj, ann = trades.apply_backfill(fills, rows, holdings)
    return counted, adj, ann, trades.build_trades(counted, {}, backfill=ann)


def test_sim_exit_replaces_real_sell():
    _, _, ann, out = _run([BUY, REAL], [SIM])
    assert len(out) == 1 and out[0]["status"] == "CLOSED" and out[0]["pnl_usd"] == "-17.38"
    bf = out[0]["backfill"]
    assert bf["label"] == "系統關閉 · AI 模擬補登" and bf["outage_id"] == "o1" and bf["reason_code"] == "STOP"
    assert bf["uncounted"] == [{"fill_id": "s1", "qty": 79, "price": "40.30", "fill_utc": "2026-12-16T14:30:00+00:00"}]
    assert bf["still_held_qty"] == "0" and bf["gap_start_utc"] and bf["fill_basis"] == "5m_bar_low"
    assert any(leg.get("simulated") for leg in out[0]["legs"])
    assert ann["bf:7"]["unmatched_qty"] == D(0)
    assert trades.summarize(out, [], "2026-12-16")["includes_backfill"] is True


def test_real_add_after_sim_exit_opens_new_trade():
    fills = [
        f("ABC", "BUY", 100, "10", "2026-12-15T15:00:00+00:00", "b1", "b1"),
        f("ABC", "BUY", 20, "11", "2026-12-16T13:30:00+00:00", "b2", "b2"),
        f("ABC", "SELL", 120, "12", "2026-12-16T14:30:00+00:00", "s1", "s1"),
    ]
    sim = row(1, "ABC", 100, "9.5", "2026-12-15T20:50:00+00:00")
    counted, adj, _, out = _run(fills, [sim], {"ABC": D(0)})
    assert len(out) == 2 and all(t["status"] == "CLOSED" for t in out)
    assert out[0]["sold_qty"] == 20 and out[0]["bought_qty"] == 20
    assert all("QTY_MISMATCH" not in t["reasons"] for t in out)
    assert [c["filled_qty"] for c in counted if c["fill_id"] == "s1"] == [20]


def test_unmatched_reduces_holdings():
    _, adj, _, _ = _run([BUY], [SIM], {"ABC": D(105), "XYZ": D(3)})
    assert adj == {"ABC": D(26), "XYZ": D(3)}
    sim = row(8, "ABC", 105, "39", "2026-12-15T20:50:00+00:00")
    buy = f("ABC", "BUY", 105, "40", "2026-12-15T15:00:00+00:00", "b1", "b1")
    _, adj, _, out = _run([buy], [sim], {"ABC": D(105)})
    assert adj == {"ABC": D(0)}
    assert out[0]["backfill"]["still_held_qty"] == "105" and out[0]["status"] == "CLOSED"
    assert "QTY_MISMATCH" not in out[0]["reasons"]
    assert trades.backfill_unmatched([buy], [sim]) == {8: D(105)}


def test_quantity_conserved_with_partial_split_and_two_rows():
    fills = [
        BUY | {"filled_qty": 200},
        f("ABC", "SELL", 120, "40.30", "2026-12-16T14:30:00+00:00", "s1", "s1"),
        f("ABC", "SELL", 100, "40.40", "2026-12-16T14:31:00+00:00", "s2", "s2"),
    ]
    rows = [
        row(1, "ABC", 79, "39.99", "2026-12-15T20:50:00+00:00"),
        row(2, "ABC", 100, "39.50", "2026-12-15T20:55:00+00:00"),
    ]
    counted, _, ann = trades.apply_backfill(fills, rows, None)
    real = [c for c in counted if not c.get("simulated") and c["action"] == "SELL"]
    unc = sum(p["qty"] for a in ann.values() for p in a["uncounted"])
    assert sum(c["filled_qty"] for c in real) + unc == 220
    assert [(c["fill_id"], c["filled_qty"]) for c in real] == [("s2", 41)]  # s1 fully, s2 partly uncounted


def test_backfill_block_carries_close_order_status():
    sim = SIM | {"close_order_ref": "desk:rs7:ABC:SELL", "close_status": "SUBMITTED"}
    _, _, _, out = _run([BUY], [sim], {"ABC": D("79")})
    bf = out[0]["backfill"]
    assert bf["still_held_qty"] == "79"
    assert bf["close_order_ref"] == "desk:rs7:ABC:SELL" and bf["close_status"] == "SUBMITTED"
    _, _, _, plain = _run([BUY], [SIM], {"ABC": D("79")})
    assert plain[0]["backfill"]["close_status"] is None and plain[0]["backfill"]["close_order_ref"] is None


def test_backfill_block_carries_close_order_tif():
    # R36: the UI note says 「平倉單已送出」 for a working DAY limit and 「已排程於下次開盤平倉」 for an OPG close
    sim = SIM | {"close_order_ref": "desk:rs7:ABC:SELL", "close_status": "SUBMITTED", "close_tif": "DAY"}
    _, _, _, out = _run([BUY], [sim], {"ABC": D("79")})
    assert out[0]["backfill"]["close_tif"] == "DAY"
    _, _, _, plain = _run([BUY], [SIM], {"ABC": D("79")})
    assert plain[0]["backfill"]["close_tif"] is None


def test_no_rows_is_identity_and_no_backfill_key():
    fills = [BUY, REAL]
    counted, adj, ann = trades.apply_backfill(fills, [], {"ABC": D(1)})
    assert counted is fills and adj == {"ABC": D(1)} and ann == {}
    out = trades.build_trades(fills, {})
    assert "backfill" not in out[0] and not any("simulated" in leg for leg in out[0]["legs"])


def test_real_sell_before_sim_time_is_kept():
    early = f("ABC", "SELL", 79, "40.50", "2026-12-15T19:00:00+00:00", "s0", "s0")
    counted, _, ann = trades.apply_backfill([BUY, early], [SIM], None)
    assert early in counted and ann["bf:7"]["unmatched_qty"] == D(79)


# ---- API ----


def _api(tmp_path, monkeypatch, fills, rows):
    store = store_mod.DeskStore(tmp_path / "t.db")
    monkeypatch.setattr(store, "list_fills", lambda symbol=None: list(fills))
    store.upsert_outage({
        "outage_id": "o1", "gap_start_utc": "2026-12-15T20:00:00+00:00", "gap_end_utc": "2026-12-16T13:00:00+00:00",
        "status": "DONE",
    })
    for r in rows:
        store.insert_downtime_exit({
            "outage_id": "o1", "symbol": r["symbol"], "reason_code": "STOP", "ny_date": "2026-12-15",
            "quantity": r["quantity"], "status": r.get("status", "APPLIED"), "fill_utc": r["fill_utc"],
            "fill_price": r["fill_price"], "fill_basis": "5m_bar_low", "research_id": "rs",
        })
    md = MarketDataService(store=store, daily_bars_override={})
    cfg = settings.load()

    def get(path):
        return api.handle_request(
            method="GET", path=path, query={}, body=None, store=store, cfg=cfg, market_data=md, clock=lambda: NOW
        )

    return store, get


def test_api_marks_simulated_markers(tmp_path, monkeypatch):
    _, get = _api(tmp_path, monkeypatch, [BUY, REAL], [SIM])
    code, p = get("/api/desk/trades")
    assert code == 200 and p["summary"]["includes_backfill"] is True
    item = p["items"][0]
    assert item["pnl_usd"] == "-17.38" and item["backfill"]["gap_start_utc"] == "2026-12-15T20:00:00+00:00"
    code, d = get(f"/api/desk/trades/{item['trade_id']}")
    assert code == 200
    sims = [m for m in d["markers"] if m.get("simulated")]
    unc = [m for m in d["markers"] if m.get("counted") is False]
    assert len(sims) == 1 and sims[0]["kind"] == "FILL_SELL"
    assert len(unc) == 1 and unc[0]["kind"] == "FILL_SELL" and unc[0]["filled_qty"] == 79


def test_api_trades_route_still_read_only(tmp_path, monkeypatch):
    store, get = _api(tmp_path, monkeypatch, [BUY, REAL], [SIM])

    def boom(*a, **k):
        raise AssertionError("wrote")

    for name in ("insert_downtime_exit", "update_downtime_exit", "upsert_outage"):
        monkeypatch.setattr(store, name, boom)
    assert get("/api/desk/trades")[0] == 200
    assert "ABC" in json.dumps(get("/api/desk/trades")[1])


def test_api_non_applied_rows_ignored(tmp_path, monkeypatch):
    _, get = _api(tmp_path, monkeypatch, [BUY, REAL], [SIM | {"status": "PENDING"}])
    p = get("/api/desk/trades")[1]
    assert p["summary"]["includes_backfill"] is False and "backfill" not in p["items"][0]


def test_get_downtime_outage_gaps(tmp_path):
    store = store_mod.DeskStore(tmp_path / "t.db")
    store.upsert_outage({"outage_id": "o1", "gap_start_utc": "2026-12-15T20:00:00+00:00",
                         "gap_end_utc": "2026-12-16T13:00:00+00:00", "status": "DONE"})
    assert store.get_downtime_outage_gaps(["o1", "nope"]) == {
        "o1": {"gap_start_utc": "2026-12-15T20:00:00+00:00", "gap_end_utc": "2026-12-16T13:00:00+00:00"}
    }
    assert store.get_downtime_outage_gaps([]) == {}


# ---- safety review: a SELL working at gap start is not the late real sell ----


def test_working_sell_at_gap_start_not_matched_as_late_sell():
    buy = BUY | {"filled_qty": 100}
    working = f("ABC", "SELL", 40, "40.30", "2026-12-16T14:30:00+00:00", "w1", "w1")
    sim = row(7, "ABC", 60, "39.99", "2026-12-15T20:50:00+00:00")  # gap start 20:00
    created = {"w1": "2026-12-15T19:00:00+00:00"}  # the order was working before the gap
    assert trades.backfill_unmatched([buy, working], [sim], order_created=created) == {7: D(60)}
    counted, adj, ann = trades.apply_backfill([buy, working], [sim], {"ABC": D(60)}, order_created=created)
    sells = [c for c in counted if c["action"] == "SELL"]
    assert sum(D(str(c["filled_qty"])) for c in sells) == 100  # 40 real + 60 simulated: quantities conserved
    assert ann["bf:7"]["uncounted"] == [] and adj == {"ABC": D(0)}
    # information missing, or the order was made after gap start: matched as before
    assert trades.backfill_unmatched([buy, working], [sim]) == {7: D(20)}
    assert trades.backfill_unmatched([buy, working], [sim | {"gap_start_utc": None}], order_created=created) == {7: D(20)}
    later = {"w1": "2026-12-15T20:30:00+00:00"}
    assert trades.backfill_unmatched([buy, working], [sim], order_created=later) == {7: D(20)}


def test_working_sell_exclusion_is_per_row():
    buy = BUY | {"filled_qty": 200}
    working = f("ABC", "SELL", 40, "40.30", "2026-12-16T14:30:00+00:00", "w1", "w1")
    early = row(8, "ABC", 50, "39.50", "2026-12-15T15:30:00+00:00", outage_id="o0", gap_start_utc="2026-12-15T15:00:00+00:00")
    late = row(7, "ABC", 60, "39.99", "2026-12-15T20:50:00+00:00")  # gap start 20:00
    created = {"w1": "2026-12-15T19:00:00+00:00"}  # after the early gap began, before the late one
    assert trades.backfill_unmatched([buy, working], [early, late], order_created=created) == {8: D(10), 7: D(60)}


def test_api_leaves_a_working_sell_at_gap_start_unmatched(tmp_path, monkeypatch):
    buy = BUY | {"filled_qty": 100}
    working = f("ABC", "SELL", 40, "40.30", "2026-12-16T14:30:00+00:00", "w1", "w1", "r9")
    store, get = _api(tmp_path, monkeypatch, [buy, working], [row(7, "ABC", 60, "39.99", "2026-12-15T20:50:00+00:00")])
    with store._lock:
        store._conn.execute(
            "INSERT INTO orders (order_ref, intent_key, risk_id, research_id, event_id, account_masked, port, symbol, "
            "action, order_type, tif, quantity, status, filled_qty, remaining_qty, created_utc) "
            "VALUES ('w1','ik_w1','rk','r9','e','DU***',4002,'ABC','SELL','LMT','DAY',40,'FILLED',40,0,"
            "'2026-12-15T19:00:00+00:00')"
        )
    item = get("/api/desk/trades")[1]["items"][0]
    assert item["backfill"]["uncounted"] == []


# ---- final review R30: simulated decisions and fills are never shown as live ones ----


def _research(store, rid, source, action="SELL", sym="FAZ", started="2026-12-15T20:45:00+00:00"):
    with store._lock:
        store._conn.execute(
            "INSERT INTO research_runs (research_id, event_id, trigger_type, trigger_source, as_of_utc, started_utc, "
            "completed_utc, provider, model, prompt_version, status, decisions_json, trigger_snapshot_json, "
            "holdings_snapshot_json, is_replay) VALUES (?,?,'POSITION_EXIT',?,?,?,?,'p','m','v','OK',?,'{}','{}',?)",
            (rid, "e_" + rid, source, started, started, started,
             json.dumps([{"symbol": sym, "action": action, "rationale": "exit"}]), 1 if source == store_mod.BACKFILL_TRIGGER_SOURCE else 0),
        )


def test_backfill_decisions_flagged_in_list_detail_and_chart(tmp_path):
    """R30 I3: the decision list, the detail and the K-line chart markers say which runs are downtime simulations."""
    assert store_mod.BACKFILL_MARKER_LABEL == trades.BACKFILL_LABEL
    store = store_mod.DeskStore(tmp_path / "t.db")
    _research(store, "r_live", "exit_monitor")
    _research(store, "r_sim", store_mod.BACKFILL_TRIGGER_SOURCE, started="2026-12-15T20:50:00+00:00")
    rows = {r["research_id"]: r for r in store.list_decisions()}
    assert rows["r_sim"]["is_backfill"] is True and rows["r_sim"]["trigger_source"] == "downtime_backfill"
    assert rows["r_live"]["is_backfill"] is False
    assert store.get_research_detail("r_sim")["is_backfill"] is True
    assert store.get_research_detail("r_live")["is_backfill"] is False
    marks = {m["research_id"]: m for m in store.get_chart_markers("FAZ") if m["kind"] == "AI_DECISION"}
    assert marks["r_live"]["is_backfill"] is False and marks["r_live"]["label"] == "AI SELL (OK)"
    sim = marks["r_sim"]
    assert sim["is_backfill"] is True and sim["label"].startswith("系統關閉 · AI 模擬補登")
    assert "AI SELL (OK)" not in sim["label"]


def test_api_simulated_and_uncounted_marker_labels_are_chinese(tmp_path, monkeypatch):
    """R30 M4: the simulated SELL carries the backfill label; the uncounted real SELL says 不計入損益, not English."""
    _, get = _api(tmp_path, monkeypatch, [BUY, REAL], [SIM])
    item = get("/api/desk/trades")[1]["items"][0]
    d = get(f"/api/desk/trades/{item['trade_id']}")[1]
    (sim,) = [m for m in d["markers"] if m.get("simulated")]
    (unc,) = [m for m in d["markers"] if m.get("counted") is False]
    assert sim["label"].startswith("系統關閉 · AI 模擬補登") and "79" in sim["label"]
    assert "不計入損益" in unc["label"] and "not counted" not in unc["label"] and unc["label"].startswith("實際平倉")


def test_trade_chart_keeps_the_forming_bar(tmp_path, monkeypatch):
    """R30 M2: the live trade chart reads the cache as before the branch; the replay cut (closed bars only) is for
    research, not for this chart. At 15:02Z the 15:00Z 5m bar is forming and is shown."""
    now = dt.datetime(2026, 12, 15, 15, 2, tzinfo=UTC)
    buy = f("ABC", "BUY", 10, "40", "2026-12-15T14:00:00+00:00", "b1", "b1")
    store, get = _api(tmp_path, monkeypatch, [buy], [])
    t0 = dt.datetime(2026, 12, 15, 13, 0, tzinfo=UTC)
    bars = [
        {"bar_utc": (t0 + dt.timedelta(minutes=5 * i)).isoformat(), "open": "40", "high": "41", "low": "39",
         "close": "40.5", "volume": "10"}
        for i in range(25)  # 13:00Z .. 15:00Z
    ]
    store.upsert_mtf_bars("ABC", "5m", bars, "test", False, now)
    md = MarketDataService(store=store, daily_bars_override={})
    code, p = api.handle_request(
        method="GET", path=f"/api/desk/trades/{get('/api/desk/trades')[1]['items'][0]['trade_id']}", query={}, body=None,
        store=store, cfg=settings.load(), market_data=md, clock=lambda: now,
    )
    assert code == 200 and p["timeframe"] == "5m"
    assert settings.parse_utc(p["bars"][-1]["time"]) == dt.datetime(2026, 12, 15, 15, 0, tzinfo=UTC)
    assert p["timezone"] == "America/New_York"
    # the research replay cut is unchanged: as of 15:02Z the forming 15:00Z bar stays hidden
    res = md.get_timeframe_bars("ABC", "5m", now, limit=100, as_of_utc=now, is_replay=True)
    assert settings.parse_utc(res.bars[-1]["bar_utc"]) == dt.datetime(2026, 12, 15, 14, 55, tzinfo=UTC)


@pytest.mark.parametrize(("order_type", "tif"), [("LMT", "DAY"), ("MKT", "OPG")])
def test_api_backfill_block_has_the_close_order_tif(tmp_path, monkeypatch, order_type, tif):
    store, get = _api(tmp_path, monkeypatch, [BUY], [SIM])
    ref = "desk:rs:ABC:SELL"
    made = store.reserve_and_create_order(
        risk_row={
            "risk_id": store_mod.new_id("risk"), "research_id": "rs", "event_id": "ev_bf_close_1",
            "intent_key": "backfill_close:1", "symbol": "ABC", "action": "SELL", "execution_policy": "X",
            "checked_utc": NOW, "reasons": ["BACKFILL_CLOSE"],
        },
        intent_key="backfill_close:1", order_ref=ref, account_masked="DU****567", port=4002, symbol="ABC",
        action="SELL", order_type=order_type, tif=tif, sizing_price=D("40"), decision_ref_price=None,
        limit_price=D("39.90") if order_type == "LMT" else None, nlv=D("100000"), available_funds=D("50000"),
        held_qty=D("79"), broker_open_orders=[], requested_size_pct=D("0"), proposed_qty=79, max_symbol_pct=25,
        max_total_buy_pct=100, now_utc=NOW, cancel_after_utc=None, target_session_date=None,
    )
    assert made["approved"]
    rid = store.list_downtime_exits()[0]["id"]
    store.update_downtime_exit(rid, close_order_ref=ref, close_status="PENDING_SEND")

    code, p = get("/api/desk/trades")

    assert code == 200
    bf = p["items"][0]["backfill"]
    assert (bf["close_order_ref"], bf["close_status"], bf["close_tif"]) == (ref, "PENDING_SEND", tif)
