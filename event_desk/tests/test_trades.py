from __future__ import annotations

import datetime as dt
from decimal import Decimal

from event_desk import store as store_mod
from event_desk import trades

D = Decimal


def f(sym, action, qty, price, utc, rid, ref, fid):
    return {
        "fill_id": fid,
        "order_ref": ref,
        "research_id": rid,
        "symbol": sym,
        "action": action,
        "filled_qty": qty,
        "fill_price": price,
        "fill_utc": utc,
        "commission": None,
    }


def test_trade_id_format():
    assert trades.trade_id("TNA", "2026-12-11T16:07:00+00:00") == "TNA-20261211T160700Z"
    assert trades.TRADE_ID_RE.match("TNA-20261211T160700Z")
    assert not trades.TRADE_ID_RE.match("tna-20261211T160700Z")


def test_closed_trade_single_entry():
    (t,) = trades.build_trades(
        [
            f("TNA", "BUY", 94, "47.48", "2026-12-11T16:07:00+00:00", "res_a", "o1", "f1"),
            f("TNA", "SELL", 94, "45.94", "2026-12-14T18:24:00+00:00", "res_b", "o2", "f2"),
        ],
        {},
    )
    assert (t["status"], t["pnl_usd"], t["pnl_pct"]) == ("CLOSED", "-144.76", "-3.24")
    assert [leg["role"] for leg in t["legs"]] == ["entry", "exit"]
    assert t["trade_id"] == "TNA-20261211T160700Z"


def test_closed_trade_with_add_groups_fills_by_order():
    fills = [
        f("FAZ", "BUY", 100, "36.65", "2026-12-11T17:40:00+00:00", "r1", "o1", "a1"),
        f("FAZ", "BUY", 39, "36.65", "2026-12-11T17:40:01+00:00", "r1", "o1", "a2"),
        f("FAZ", "BUY", 139, "36.58", "2026-12-11T18:27:00+00:00", "r2", "o2", "a3"),
        f("FAZ", "SELL", 153, "38.20", "2026-12-14T18:25:00+00:00", "r3", "o3", "a4"),
        f("FAZ", "SELL", 47, "38.20", "2026-12-14T18:25:00+00:00", "r3", "o3", "a5"),
        f("FAZ", "SELL", 78, "38.20", "2026-12-14T18:25:00+00:00", "r3", "o3", "a6"),
    ]
    (t,) = trades.build_trades(fills, {})
    assert t["pnl_usd"] == "440.63" and t["pnl_pct"] == "4.33" and t["avg_entry"] == "36.6150"
    assert [(leg["role"], leg["qty"]) for leg in t["legs"]] == [("entry", 139), ("add", 139), ("exit", 278)]


def test_partial_sell_keeps_trade_open():
    fills = [
        f("UPRO", "BUY", 100, "10", "2026-12-10T15:00:00+00:00", "r1", "o1", "f1"),
        f("UPRO", "SELL", 40, "11", "2026-12-11T15:00:00+00:00", "r2", "o2", "f2"),
    ]
    (t,) = trades.build_trades(fills, {"UPRO": D("12")})
    assert (t["status"], t["open_qty"], t["realized_pnl_usd"], t["unrealized_pnl_usd"], t["pnl_usd"], t["pnl_pct"]) == (
        "OPEN", 60, "40.00", "120.00", "160.00", "16.00",
    )
    assert t["legs"][1]["role"] == "reduce"
    assert t["mark"] == "12.0000"


def test_open_trade_without_mark():
    (t,) = trades.build_trades([f("TMF", "BUY", 69, "54.94", "2026-12-10T15:00:00+00:00", "r1", "o1", "f1")], {})
    assert t["unrealized_pnl_usd"] is None and t["pnl_usd"] is None and "NO_MARK" in t["reasons"]


def test_sell_without_position_is_incomplete():
    result = trades.build_trades(
        [
            f("ERY", "SELL", 10, "5", "2026-12-10T15:00:00+00:00", "r1", "o1", "f1"),
            f("ERY", "BUY", 5, "6", "2026-12-11T15:00:00+00:00", "r2", "o2", "f2"),
        ],
        {"ERY": D("6")},
    )
    old, new = sorted(result, key=lambda t: t["opened_utc"])
    assert old["status"] == "INCOMPLETE" and old["pnl_usd"] is None and "SELL_EXCEEDS_POSITION" in old["reasons"]
    assert new["status"] == "OPEN"


def test_fill_order_uses_parsed_time():
    (t,) = trades.build_trades(
        [
            f("TNA", "SELL", 5, "11", "2026-12-11T17:00:00Z", "r2", "o2", "a_sell"),
            f("TNA", "BUY", 5, "10", "2026-12-11T16:00:00+00:00", "r1", "o1", "z_buy"),
        ],
        {},
    )
    assert t["status"] == "CLOSED"


def _x_fills():
    return [
        f("X", "BUY", 10, "100", "2026-12-10T15:00:00+00:00", "r1", "o1", "f1"),
        f("X", "SELL", 4, "104", "2026-12-14T15:00:00+00:00", "r2", "o2", "f2"),
    ]


_NLV = [
    {"trade_date": "2026-12-10", "nlv_usd": "100000.00", "prev_nlv_usd": "100000.00"},
    {"trade_date": "2026-12-11", "nlv_usd": "99970.00", "prev_nlv_usd": "100000.00"},
]


def test_day_series_mark_to_market_matches_cumulative():
    fills = _x_fills()
    closes = {"X": {"2026-12-10": D("102"), "2026-12-11": D("99")}}
    days = trades.day_series(fills, closes, "2026-12-14", {"X": D("105")}, _NLV)
    assert [(r["date"], r["pnl_usd"]) for r in days] == [
        ("2026-12-14", "56.00"),
        ("2026-12-11", "-30.00"),
        ("2026-12-10", "20.00"),
    ]
    assert days[0]["cum_pnl_usd"] == "46.00" and days[2]["pnl_pct"] == "0.02" and days[1]["pnl_pct"] == "-0.03"
    assert days[0]["pnl_pct"] is None
    s = trades.summarize(trades.build_trades(fills, {"X": D("105")}), days, "2026-12-14")
    assert (s["realized_usd"], s["unrealized_usd"], s["cumulative_usd"], s["today_usd"]) == (
        "16.00", "30.00", "46.00", "56.00",
    )
    assert s["gross_of_commission"] is True and s["open_count"] == 1


def test_day_series_missing_close_on_fill_day():
    fills = _x_fills() + [f("X", "BUY", 1, "99", "2026-12-11T15:00:00+00:00", "r3", "o3", "f3")]
    closes = {"X": {"2026-12-10": D("102")}}
    days = trades.day_series(fills, closes, "2026-12-14", {"X": D("105")}, _NLV)
    day_1211 = next(r for r in days if r["date"] == "2026-12-11")
    assert day_1211["pnl_usd"] is None and "NO_CLOSE:X:2026-12-11" in day_1211["reasons"]
    assert days[0]["cum_pnl_usd"] is None
    s = trades.summarize(trades.build_trades(fills, {"X": D("105")}), days, "2026-12-14")
    assert s["today_usd"] is None


def test_summarize_no_today_row_and_counts():
    fills = [
        f("TNA", "BUY", 94, "47.48", "2026-12-11T16:07:00+00:00", "a", "o1", "f1"),
        f("TNA", "SELL", 94, "45.94", "2026-12-14T18:24:00+00:00", "b", "o2", "f2"),
        f("FAZ", "BUY", 10, "10", "2026-12-11T16:07:00+00:00", "c", "o3", "f3"),
        f("FAZ", "SELL", 10, "11", "2026-12-14T18:24:00+00:00", "d", "o4", "f4"),
    ]
    ts = trades.build_trades(fills, {})
    s = trades.summarize(ts, [], "2026-12-15")
    assert (s["win_count"], s["loss_count"], s["closed_count"], s["today_usd"]) == (1, 1, 2, "0.00")
    assert s["realized_usd"] == "-134.76" and s["cumulative_usd"] == "-134.76"


def test_summarize_cumulative_pct_uses_baseline_nlv():
    fills = [
        f("FAZ", "BUY", 10, "10", "2026-12-11T16:07:00+00:00", "c", "o3", "f3"),
        f("FAZ", "SELL", 10, "11", "2026-12-14T18:24:00+00:00", "d", "o4", "f4"),
    ]
    ts = trades.build_trades(fills, {})
    s = trades.summarize(ts, [], "2026-12-15", baseline_nlv=D("1000"))
    assert s["cumulative_usd"] == "10.00" and s["cumulative_pct"] == "1.00"


def test_list_fills_returns_inserted_fills(tmp_path):
    store = store_mod.DeskStore(tmp_path / "x.db")
    now = dt.datetime(2026, 12, 1, 15, 0, 0, tzinfo=dt.timezone.utc)
    store.reserve_and_create_order(
        risk_row={
            "risk_id": "rk_ex1",
            "research_id": "res_ex",
            "event_id": "ev_ex",
            "intent_key": "ex_test:SOXS:BUY",
            "symbol": "SOXS",
            "action": "BUY",
            "execution_policy": "INTRADAY_LMT",
            "checked_utc": now,
            "reasons": [],
        },
        intent_key="ex_test:SOXS:BUY",
        order_ref="desk:res_ex:SOXS:BUY",
        account_masked="DU****814",
        port=4002,
        symbol="SOXS",
        action="BUY",
        order_type="LMT",
        tif="DAY",
        sizing_price=D("50"),
        decision_ref_price=D("50"),
        limit_price=D("50.10"),
        nlv=D("100000"),
        available_funds=D("50000"),
        held_qty=D("0"),
        broker_open_orders=[],
        requested_size_pct=D("5"),
        proposed_qty=None,
        max_symbol_pct=25,
        max_total_buy_pct=100,
        now_utc=now,
        cancel_after_utc=None,
        target_session_date=None,
    )
    store.record_fill(
        fill_id="fl_ex1",
        order_ref="desk:res_ex:SOXS:BUY",
        filled_qty=100,
        fill_price=D("50.00"),
        fill_utc=now + dt.timedelta(minutes=1),
    )
    rows = store.list_fills()
    assert len(rows) == 1
    assert rows[0]["fill_id"] == "fl_ex1" and rows[0]["fill_price"] == "50.00" and rows[0]["filled_qty"] == 100
    assert rows[0]["symbol"] == "SOXS" and rows[0]["action"] == "BUY"
    assert store.list_fills("soxs") == rows and store.list_fills("TNA") == []
