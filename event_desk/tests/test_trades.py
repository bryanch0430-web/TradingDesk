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
    assert not trades.TRADE_ID_RE.fullmatch("TNA-20261211T160700Z\n")  # B10: `$` alone lets a trailing newline in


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
        "OPEN",
        60,
        "40.00",
        "120.00",
        "160.00",
        "16.00",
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


def _live(price: str, utc: str) -> dict:
    """A `_position_mark`-shaped fresh live bid (price_date stays the last daily bar, as in the API)."""
    return {"price": D(price), "source": "live_bid", "price_date": "2026-12-01", "price_utc": utc}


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
    days = trades.day_series(fills, closes, "2026-12-14", {"X": _live("105", "2026-12-14T16:00:00+00:00")}, _NLV)
    assert [(r["date"], r["pnl_usd"]) for r in days] == [
        ("2026-12-14", "56.00"),
        ("2026-12-11", "-30.00"),
        ("2026-12-10", "20.00"),
    ]
    assert days[0]["cum_pnl_usd"] == "46.00" and days[2]["pnl_pct"] == "0.02" and days[1]["pnl_pct"] == "-0.03"
    assert days[0]["pnl_pct"] is None
    s = trades.summarize(trades.build_trades(fills, {"X": D("105")}), days, "2026-12-14")
    assert (s["realized_usd"], s["unrealized_usd"], s["cumulative_usd"], s["today_usd"]) == (
        "16.00",
        "30.00",
        "46.00",
        "56.00",
    )
    assert s["gross_of_commission"] is True and s["open_count"] == 1


def test_day_series_missing_close_on_fill_day():
    fills = _x_fills() + [f("X", "BUY", 1, "99", "2026-12-11T15:00:00+00:00", "r3", "o3", "f3")]
    closes = {"X": {"2026-12-10": D("102")}}
    days = trades.day_series(fills, closes, "2026-12-14", {"X": _live("105", "2026-12-14T16:00:00+00:00")}, _NLV)
    day_1211 = next(r for r in days if r["date"] == "2026-12-11")
    assert day_1211["pnl_usd"] is None and "NO_CLOSE:X:2026-12-11" in day_1211["reasons"]
    # B3: the cumulative is direct, so a null day no longer blanks later rows; only the next day's change is unknown
    assert (days[0]["date"], days[0]["pnl_usd"], days[0]["cum_pnl_usd"]) == ("2026-12-14", None, "52.00")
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
    # average 損益 % per closed trade: simple mean of each trade's pnl_pct (TNA -3.24 %, FAZ +10.00 %)
    assert s["avg_pnl_pct"] == "3.38"


def test_summarize_avg_pnl_pct_skips_open_trades_and_is_none_without_closed():
    fills = [f("FAZ", "BUY", 10, "10", "2026-12-11T16:07:00+00:00", "c", "o3", "f3")]
    s = trades.summarize(trades.build_trades(fills, {"FAZ": D("11")}), [], "2026-12-15")
    assert s["open_count"] == 1 and s["avg_pnl_pct"] is None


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
        _test_only_skip_buy_caps=True,  # a direct store call: the Phase 4 caps are tested elsewhere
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


# ---- fix wave (final review 2026-12-16) ----

UTC = dt.timezone.utc


def test_today_session_rolls_at_regular_open():
    # B1: "today" is the latest XNYS session whose regular open is <= now
    assert trades.today_session(dt.datetime(2026, 12, 14, 14, 29, tzinfo=UTC)) == "2026-12-11"  # Mon 09:29 ET
    assert trades.today_session(dt.datetime(2026, 12, 14, 14, 30, tzinfo=UTC)) == "2026-12-14"  # Mon 09:30 ET
    assert trades.today_session(dt.datetime(2026, 12, 13, 18, 0, tzinfo=UTC)) == "2026-12-11"  # Sunday
    assert trades.today_session(dt.datetime(2026, 12, 15, 3, 0, tzinfo=UTC)) == "2026-12-14"  # Mon 22:00 ET
    assert trades.today_session(dt.datetime(2026, 12, 25, 16, 0, tzinfo=UTC)) == "2026-12-24"  # holiday


def test_fill_session_after_close_counts_toward_next_session():
    # B2: first session whose regular close (early closes included) is >= the fill time
    assert trades.fill_session("2026-12-10T21:00:00+00:00") == "2026-12-10"  # 16:00 ET, at the close
    assert trades.fill_session("2026-12-10T21:30:00Z") == "2026-12-11"  # 16:30 ET
    assert trades.fill_session("2026-12-11T22:00:00+00:00") == "2026-12-14"  # Friday after hours -> Monday
    assert trades.fill_session("2026-12-13T15:00:00+00:00") == "2026-12-14"  # Sunday
    assert trades.fill_session("2026-11-27T18:30:00+00:00") == "2026-11-30"  # after the 13:00 ET early close
    assert trades.fill_session("2026-12-10T05:00:00+00:00") == "2026-12-10"  # overnight, before the open


def test_day_series_after_hours_fill_starts_on_next_session():
    fills = [f("X", "BUY", 10, "100", "2026-12-10T21:30:00+00:00", "r1", "o1", "f1")]  # Thu 16:30 ET
    closes = {"X": {"2026-12-10": D("90"), "2026-12-11": D("101")}}
    days = trades.day_series(fills, closes, "2026-12-11", {}, [])
    assert [(r["date"], r["pnl_usd"], r["fills_count"]) for r in days] == [("2026-12-11", "10.00", 1)]


def test_day_series_rows_only_on_sessions():
    fills = [f("X", "BUY", 10, "100", "2026-12-11T15:00:00+00:00", "r1", "o1", "f1")]
    closes = {"X": {"2026-12-11": D("101"), "2026-12-12": D("150"), "2026-12-14": D("103")}}
    days = trades.day_series(fills, closes, "2026-12-14", {}, [])
    assert [(r["date"], r["pnl_usd"], r["cum_pnl_usd"]) for r in days] == [
        ("2026-12-14", "20.00", "30.00"),
        ("2026-12-11", "10.00", "10.00"),
    ]
    # a non-session "today" (Sunday) means the previous session: no weekend row
    assert [r["date"] for r in trades.day_series(fills, closes, "2026-12-13", {}, [])] == ["2026-12-11"]


def test_day_series_held_session_missing_close_is_reported_not_folded():
    fills = [f("X", "BUY", 10, "100", "2026-12-10T15:00:00+00:00", "r1", "o1", "f1")]
    closes = {"X": {"2026-12-10": D("101"), "2026-12-14": D("104")}}
    days = trades.day_series(fills, closes, "2026-12-15", {"X": _live("105", "2026-12-15T16:00:00+00:00")}, [])
    by = {r["date"]: r for r in days}
    assert list(by) == ["2026-12-15", "2026-12-14", "2026-12-11", "2026-12-10"]
    assert by["2026-12-11"]["pnl_usd"] is None and by["2026-12-11"]["cum_pnl_usd"] is None
    assert by["2026-12-11"]["reasons"] == ["NO_CLOSE:X:2026-12-11"]
    assert (by["2026-12-14"]["pnl_usd"], by["2026-12-14"]["cum_pnl_usd"], by["2026-12-14"]["reasons"]) == (
        None, "40.00", [],
    )
    assert (by["2026-12-15"]["pnl_usd"], by["2026-12-15"]["cum_pnl_usd"]) == ("10.00", "50.00")


def test_day_series_flat_sessions_get_zero_rows():
    fills = [
        f("X", "BUY", 10, "100", "2026-12-10T15:00:00+00:00", "r1", "o1", "f1"),
        f("X", "SELL", 10, "103", "2026-12-10T16:00:00+00:00", "r2", "o2", "f2"),
    ]
    days = trades.day_series(fills, {}, "2026-12-14", {}, [])
    assert [(r["date"], r["pnl_usd"], r["cum_pnl_usd"], r["fills_count"]) for r in days] == [
        ("2026-12-14", "0.00", "30.00", 0),
        ("2026-12-11", "0.00", "30.00", 0),
        ("2026-12-10", "30.00", "30.00", 2),
    ]


def test_day_series_stale_today_mark_is_null_with_reason():
    # B4: the live mark counts for today only if it is a fresh live bid or dated today; else today's close
    fills = [f("X", "BUY", 10, "100", "2026-12-10T15:00:00+00:00", "r1", "o1", "f1")]
    closes = {"X": {"2026-12-10": D("101")}}
    stale = {"price": D("101"), "source": "daily_close", "price_date": "2026-12-10", "price_utc": None}
    days = trades.day_series(fills, closes, "2026-12-11", {"X": stale}, [])
    assert (days[0]["date"], days[0]["pnl_usd"], days[0]["cum_pnl_usd"]) == ("2026-12-11", None, None)
    assert days[0]["reasons"] == ["STALE_MARK:X"]
    assert days[1]["pnl_usd"] == "10.00"
    live = {"price": D("102"), "source": "live_bid", "price_date": "2026-12-10", "price_utc": "2026-12-11T15:00:00+00:00"}
    assert trades.day_series(fills, closes, "2026-12-11", {"X": live}, [])[0]["pnl_usd"] == "10.00"
    dated = {"price": D("103"), "source": "daily_close", "price_date": "2026-12-11", "price_utc": None}
    assert trades.day_series(fills, closes, "2026-12-11", {"X": dated}, [])[0]["pnl_usd"] == "20.00"
    with_close = {"X": {"2026-12-10": D("101"), "2026-12-11": D("104")}}
    assert trades.day_series(fills, with_close, "2026-12-11", {"X": stale}, [])[0]["pnl_usd"] == "30.00"
    assert trades.day_series(fills, closes, "2026-12-11", {}, [])[0]["reasons"] == ["STALE_MARK:X"]
    # a bare price has no date, so it never stands in for today's price
    assert trades.day_series(fills, closes, "2026-12-11", {"X": D("101")}, [])[0]["reasons"] == ["STALE_MARK:X"]


def test_day_series_incomplete_trade_is_excluded_and_cum_matches_summary():
    fills = [
        f("X", "SELL", 10, "100", "2026-12-10T15:00:00+00:00", "r0", "o0", "f0"),
        f("X", "BUY", 10, "100", "2026-12-11T15:00:00+00:00", "r1", "o1", "f1"),
        f("X", "SELL", 10, "110", "2026-12-14T15:00:00+00:00", "r2", "o2", "f2"),
    ]
    closes = {"X": {"2026-12-10": D("100"), "2026-12-11": D("101"), "2026-12-14": D("110")}}
    days = trades.day_series(fills, closes, "2026-12-15", {}, [])
    assert [(r["date"], r["pnl_usd"], r["cum_pnl_usd"]) for r in days] == [
        ("2026-12-15", "0.00", "100.00"),
        ("2026-12-14", "90.00", "100.00"),
        ("2026-12-11", "10.00", "10.00"),
        ("2026-12-10", "0.00", "0.00"),
    ]
    assert days[-1]["reasons"] == ["SELL_EXCEEDS_POSITION"] and days[-1]["fills_count"] == 1
    s = trades.summarize(trades.build_trades(fills, {}), days, "2026-12-15")
    assert s["cumulative_usd"] == days[0]["cum_pnl_usd"] == "100.00"


def test_summary_sums_unrounded_and_equals_today_cum():
    # B9: each trade rounds 0.005 up to 0.01, the account made 0.01 in total
    fills = [
        f("TNA", "BUY", 1, "10.0000", "2026-12-11T15:00:00+00:00", "a", "o1", "f1"),
        f("TNA", "SELL", 1, "10.0050", "2026-12-11T16:00:00+00:00", "b", "o2", "f2"),
        f("FAZ", "BUY", 1, "20.0000", "2026-12-11T15:00:00+00:00", "c", "o3", "f3"),
        f("FAZ", "SELL", 1, "20.0050", "2026-12-11T16:00:00+00:00", "d", "o4", "f4"),
    ]
    ts = trades.build_trades(fills, {})
    assert [t["pnl_usd"] for t in ts] == ["0.01", "0.01"]
    days = trades.day_series(fills, {}, "2026-12-11", {}, [])
    s = trades.summarize(ts, days, "2026-12-11")
    assert s["realized_usd"] == s["cumulative_usd"] == days[0]["cum_pnl_usd"] == "0.01"


def test_avg_cost_is_running_basis():
    fills = [
        f("X", "BUY", 10, "10", "2026-12-10T15:00:00+00:00", "r1", "o1", "f1"),
        f("X", "SELL", 5, "12", "2026-12-10T16:00:00+00:00", "r2", "o2", "f2"),
        f("X", "BUY", 10, "11.5", "2026-12-10T17:00:00+00:00", "r3", "o3", "f3"),
    ]
    (t,) = trades.build_trades(fills, {"X": D("11")})
    assert (t["status"], t["avg_cost"], t["avg_entry"]) == ("OPEN", "11.0000", "10.7500")
    assert (t["realized_pnl_usd"], t["unrealized_pnl_usd"], t["pnl_usd"]) == ("10.00", "0.00", "10.00")
    closed = fills + [f("X", "SELL", 15, "12", "2026-12-11T15:00:00+00:00", "r4", "o4", "f4")]
    (c,) = trades.build_trades(closed, {})
    assert (c["status"], c["avg_cost"], c["pnl_usd"]) == ("CLOSED", "11.0000", "25.00")


def test_sell_only_trade_has_no_avg_entry_or_cost():
    (t,) = trades.build_trades([f("ERY", "SELL", 10, "5", "2026-12-10T15:00:00+00:00", "r1", "o1", "f1")], {})
    assert (t["status"], t["avg_entry"], t["avg_cost"]) == ("INCOMPLETE", None, None)


def test_serialized_decimals_never_negative_zero():
    nlv = [{"trade_date": "2026-12-10", "nlv_usd": "130000", "prev_nlv_usd": "130000"}]
    fills = [f("X", "BUY", 10, "100.00", "2026-12-10T15:00:00+00:00", "r1", "o1", "f1")]
    (row,) = trades.day_series(fills, {"X": {"2026-12-10": D("99.70")}}, "2026-12-10", {}, nlv)
    assert (row["pnl_usd"], row["pnl_pct"], row["cum_pnl_pct"]) == ("-3.00", "0.00", "0.00")
    (t,) = trades.build_trades(fills, {"X": D("99.99999")})
    assert (t["unrealized_pnl_usd"], t["pnl_usd"], t["pnl_pct"]) == ("0.00", "0.00", "0.00")


def test_bad_fill_time_is_skipped():
    good = f("X", "BUY", 10, "100", "2026-12-10T15:00:00+00:00", "r1", "o1", "f1")
    bad = f("X", "SELL", 10, "101", "not-a-time", "r2", "o2", "f2")
    missing = f("X", "SELL", 10, "101", None, "r3", "o3", "f3")
    kept, skipped = trades.split_fills([good, bad, missing])
    assert kept == [good] and skipped == 2
    (t,) = trades.build_trades([good, bad, missing], {"X": D("101")})
    assert (t["status"], t["open_qty"]) == ("OPEN", 10)
    days = trades.day_series([good, bad, missing], {"X": {"2026-12-10": D("101")}}, "2026-12-10", {}, [])
    assert [r["fills_count"] for r in days] == [1]
    s = trades.summarize([t], days, "2026-12-10", extra_reasons=[trades.BAD_FILL_TIME])
    assert "BAD_FILL_TIME" in s["reasons"]


def test_qty_mismatch_against_holdings_snapshot():
    fills = [f("X", "BUY", 10, "100", "2026-12-10T15:00:00+00:00", "r1", "o1", "f1")]
    after, before = "2026-12-10T16:00:00+00:00", "2026-12-10T14:00:00+00:00"
    (t,) = trades.build_trades(fills, {"X": D("101")}, holdings={"X": D("8")}, holdings_utc=after)
    assert t["reasons"] == ["QTY_MISMATCH"] and t["unrealized_pnl_usd"] is None and t["pnl_usd"] is None
    assert t["mark"] == "101.0000" and t["pnl_pct"] is None
    (t,) = trades.build_trades(fills, {"X": D("101")}, holdings={}, holdings_utc=after)  # absent symbol -> 0
    assert t["reasons"] == ["QTY_MISMATCH"]
    (t,) = trades.build_trades(fills, {"X": D("101")}, holdings={"X": D("10.0")}, holdings_utc=after)
    assert t["reasons"] == [] and t["unrealized_pnl_usd"] == "10.00"
    (t,) = trades.build_trades(fills, {"X": D("101")}, holdings={"X": D("8")}, holdings_utc=before)  # predates fill
    assert t["reasons"] == [] and t["unrealized_pnl_usd"] == "10.00"
    (t,) = trades.build_trades(fills, {"X": D("101")})  # no snapshot -> no check
    assert t["reasons"] == []


def test_open_trade_mark_date_and_source():
    fills = [f("X", "BUY", 10, "100", "2026-12-10T15:00:00+00:00", "r1", "o1", "f1")]
    close = {"price": D("101"), "source": "daily_close", "price_date": "2026-12-14", "price_utc": None}
    (t,) = trades.build_trades(fills, {"X": close})
    assert (t["mark"], t["mark_date"], t["mark_source"], t["unrealized_pnl_usd"]) == (
        "101.0000", "2026-12-14", "daily_close", "10.00",
    )
    live = {"price": D("102"), "source": "live_bid", "price_date": "2026-12-11", "price_utc": "2026-12-15T15:00:00+00:00"}
    (t,) = trades.build_trades(fills, {"X": live})
    assert (t["mark"], t["mark_date"], t["mark_source"]) == ("102.0000", "2026-12-15", "live_bid")
    none = {"price": None, "source": None, "price_date": None, "price_utc": None}
    (t,) = trades.build_trades(fills, {"X": none})
    assert (t["mark_date"], t["mark_source"], t["reasons"]) == (None, None, ["NO_MARK"])
    closed = fills + [f("X", "SELL", 10, "101", "2026-12-11T15:00:00+00:00", "r2", "o2", "f2")]
    (c,) = trades.build_trades(closed, {"X": close})
    assert (c["mark"], c["mark_date"], c["mark_source"]) == (None, None, None)


def test_summary_today_date_and_day_basis():
    fills = [f("X", "BUY", 10, "100", "2026-12-11T15:00:00+00:00", "r1", "o1", "f1")]
    days = trades.day_series(fills, {"X": {"2026-12-11": D("101")}}, "2026-12-13", {}, [])
    s = trades.summarize(trades.build_trades(fills, {"X": D("101")}), days, "2026-12-13")
    assert (s["today_date"], s["day_basis"], s["today_usd"]) == ("2026-12-11", "adjusted_close", "10.00")
    assert s["cumulative_usd"] == days[0]["cum_pnl_usd"] == "10.00"
