"""Phase 3 section C: FIFO lots, position epochs, epoch tokens (pure functions, synthetic rows only)."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from event_desk import positions as pos

T0 = dt.datetime(2026, 12, 1, 15, 0, tzinfo=dt.timezone.utc)


def _t(minutes: int) -> str:
    return (T0 + dt.timedelta(minutes=minutes)).isoformat()


def _fill(fid, ref, sym, action, qty, price, minutes, rowid=None):
    row = {
        "fill_id": fid,
        "order_ref": ref,
        "research_id": f"r-{ref}",
        "symbol": sym,
        "action": action,
        "filled_qty": qty,
        "fill_price": price,
        "fill_utc": _t(minutes),
    }
    if rowid is not None:
        row["rowid"] = rowid
    return row


def _order(ref, sym, action, source_mode="live"):
    return {"order_ref": ref, "research_id": f"r-{ref}", "symbol": sym, "action": action, "source_mode": source_mode}


def _dec(sym, stop=5, days=3, playbook="pb"):
    return {"symbol": sym, "action": "BUY", "stop_pct": stop, "holding_days": days, "playbook": playbook}


def _setup(fills):
    orders = {}
    decisions = {}
    for f in fills:
        orders.setdefault(f["order_ref"], _order(f["order_ref"], f["symbol"], f["action"]))
        if f["action"] == "BUY":
            decisions.setdefault(f"r-{f['order_ref']}", [_dec(f["symbol"], stop=len(decisions) + 2)])
    return orders, decisions


# ---------------------------------------------------------------- lots


def test_fifo_partial_sells_consume_oldest_lot_first():
    fills = [
        _fill("f1", "desk:b1", "SPY", "BUY", 10, "100", 0),
        _fill("f2", "desk:b2", "SPY", "BUY", 5, "110", 10),
        _fill("f3", "desk:s1", "SPY", "SELL", 4, "120", 20),
        _fill("f4", "desk:s2", "SPY", "SELL", 8, "120", 30),
    ]
    out = pos.build_lots(fills, *_setup(fills))
    lots = out["lots"]["SPY"]
    assert [lot["order_ref"] for lot in lots] == ["desk:b1", "desk:b2"]
    assert lots[0]["remaining_qty"] == Decimal(0)
    assert lots[1]["remaining_qty"] == Decimal(3)
    assert lots[1]["quantity"] == Decimal(5)
    assert out["anomalies"] == []
    newest = pos.newest_open_lot(out, "spy")
    assert newest["order_ref"] == "desk:b2"
    assert newest["stop_pct"] == 3.0 and newest["holding_days"] == 3 and newest["playbook"] == "pb"


def test_multiple_buys_one_order_weighted_entry_and_first_fill_time():
    fills = [
        _fill("f1", "desk:b1", "QQQ", "BUY", 2, "100", 0),
        _fill("f2", "desk:b1", "QQQ", "BUY", 2, "102", 5),
    ]
    lot = pos.newest_open_lot(pos.build_lots(fills, *_setup(fills)), "QQQ")
    assert lot["quantity"] == Decimal(4)
    assert lot["entry_price"] == Decimal(101)
    assert lot["entry_utc"] == _t(0)
    assert isinstance(lot["entry_price"], Decimal)


def test_newest_open_lot_skips_a_fully_sold_newer_lot():
    fills = [
        _fill("f1", "desk:b1", "SPY", "BUY", 10, "100", 0),
        _fill("f2", "desk:b2", "SPY", "BUY", 5, "110", 10),
        _fill("f3", "desk:s1", "SPY", "SELL", 15, "120", 20),
        _fill("f4", "desk:b3", "SPY", "BUY", 1, "90", 30),
    ]
    out = pos.build_lots(fills, *_setup(fills))
    assert pos.newest_open_lot(out, "SPY")["order_ref"] == "desk:b3"
    # all sold -> no open lot
    out2 = pos.build_lots(fills[:3], *_setup(fills[:3]))
    assert pos.newest_open_lot(out2, "SPY") is None


def test_partially_filled_then_cancelled_buy_is_still_a_lot():
    # the order row's status is irrelevant: a counted fill makes the lot (exits.py skipped CANCELLED rows)
    fills = [_fill("f1", "desk:b1", "SPY", "BUY", 3, "100", 0)]
    orders, decisions = _setup(fills)
    orders["desk:b1"]["status"] = "CANCELLED"
    assert pos.newest_open_lot(pos.build_lots(fills, orders, decisions), "SPY")["remaining_qty"] == Decimal(3)


def test_oversell_is_reported_not_raised():
    fills = [
        _fill("f1", "desk:b1", "SPY", "BUY", 2, "100", 0),
        _fill("f2", "desk:s1", "SPY", "SELL", 5, "100", 10),
    ]
    out = pos.build_lots(fills, *_setup(fills))
    assert out["lots"]["SPY"][0]["remaining_qty"] == Decimal(0)
    over = [a for a in out["anomalies"] if a["kind"] == pos.OVERSELL]
    assert len(over) == 1 and over[0]["unmatched_qty"] == Decimal(3) and over[0]["fill_id"] == "f2"


def test_out_of_order_fill_times_and_rowid_tie_break():
    # input order is scrambled; the SELL at minute 10 must consume b1 (minute 0) not b2 (minute 20)
    fills = [
        _fill("z", "desk:b2", "SPY", "BUY", 5, "110", 20, rowid=3),
        _fill("y", "desk:s1", "SPY", "SELL", 5, "120", 10, rowid=2),
        _fill("x", "desk:b1", "SPY", "BUY", 5, "100", 0, rowid=1),
    ]
    lots = pos.build_lots(fills, *_setup(fills))["lots"]["SPY"]
    assert [(lot["order_ref"], lot["remaining_qty"]) for lot in lots] == [("desk:b1", Decimal(0)), ("desk:b2", Decimal(5))]
    # same timestamp: rowid decides (a lower rowid first), not fill_id
    same = [
        _fill("a-sell", "desk:s1", "SPY", "SELL", 5, "120", 0, rowid=2),
        _fill("b-buy", "desk:b1", "SPY", "BUY", 5, "100", 0, rowid=1),
    ]
    out = pos.build_lots(same, *_setup(same))
    assert out["anomalies"] == [] and out["lots"]["SPY"][0]["remaining_qty"] == Decimal(0)
    eps = pos.derive_epochs(same)
    assert eps["anomalies"] == [] and eps["epochs"]["SPY"][0]["closed_utc"] == _t(0)


def test_bad_fill_time_is_reported_and_skipped():
    fills = [_fill("f1", "desk:b1", "SPY", "BUY", 1, "100", 0)]
    fills[0]["fill_utc"] = "garbage"
    out = pos.build_lots(fills, *_setup(fills))
    assert out["lots"] == {} and out["anomalies"][0]["kind"] == pos.BAD_FILL_TIME


def test_non_live_order_fill_makes_no_lot_and_missing_decision_matches_exits_semantics():
    fills = [
        _fill("f1", "desk:b1", "SPY", "BUY", 1, "100", 0),
        _fill("f2", "desk:b2", "SPY", "BUY", 1, "100", 5),
    ]
    orders, _ = _setup(fills)
    orders["desk:b2"]["source_mode"] = "backfill"
    out = pos.build_lots(fills, orders, {})
    assert [lot["order_ref"] for lot in out["lots"]["SPY"]] == ["desk:b1"]
    assert out["anomalies"][0]["kind"] == pos.NOT_LIVE_ORDER
    lot = out["lots"]["SPY"][0]
    assert lot["stop_pct"] is None and lot["holding_days"] is None and lot["params_valid"] is False


def test_legacy_zero_params_kept_as_today_and_flagged():
    fills = [_fill("f1", "desk:b1", "SPY", "BUY", 1, "100", 0)]
    orders, _ = _setup(fills)
    decs = {"r-desk:b1": [{"symbol": "SPY", "action": "BUY", "stop_pct": 0, "holding_days": None}]}
    lot = pos.build_lots(fills, orders, decs)["lots"]["SPY"][0]
    assert lot["stop_pct"] == 0.0 and lot["holding_days"] == 0 and lot["params_valid"] is False
    decs = {"r-desk:b1": [{"symbol": "SPY", "action": "BUY", "stop_pct": "nan", "holding_days": "x"}]}
    lot = pos.build_lots(fills, orders, decs)["lots"]["SPY"][0]
    assert lot["stop_pct"] == 0.0 and lot["holding_days"] == 0 and lot["params_valid"] is False


def test_manual_position_with_no_fills_has_no_lot_but_snapshot_opens_an_epoch():
    out = pos.build_lots([], {}, {})
    assert pos.newest_open_lot(out, "IWM") is None
    rec = pos.reconcile_epochs_with_snapshot({}, {"IWM": 7}, True, T0)
    assert rec["open"] == [
        {"symbol": "IWM", "n": 1, "epoch_id": "ep:IWM:1", "opened_utc": T0.isoformat(), "closed_utc": None, "source": "broker_snapshot"}
    ]
    assert rec["close"] == []
    assert pos.epoch_token("IWM", rec["open"]) == "ep:IWM:1"


# ---------------------------------------------------------------- epochs


def test_epochs_flat_and_reopen_n_increases_and_buys_inside_stay_one_epoch():
    fills = [
        _fill("f1", "desk:b1", "SPY", "BUY", 5, "100", 0),
        _fill("f2", "desk:b2", "SPY", "BUY", 5, "100", 5),
        _fill("f3", "desk:s1", "SPY", "SELL", 3, "100", 10),
        _fill("f4", "desk:s2", "SPY", "SELL", 7, "100", 15),
        _fill("f5", "desk:b3", "SPY", "BUY", 2, "100", 20),
    ]
    out = pos.derive_epochs(fills)
    eps = out["epochs"]["SPY"]
    assert [(e["epoch_id"], e["opened_utc"], e["closed_utc"]) for e in eps] == [
        ("ep:SPY:1", _t(0), _t(15)),
        ("ep:SPY:2", _t(20), None),
    ]
    assert all(e["source"] == "desk_fills" for e in eps)
    assert pos.epoch_token("SPY", out) == "ep:SPY:2"
    closed = pos.derive_epochs(fills[:4])
    assert pos.epoch_token("SPY", closed) == "flat:SPY:1"
    assert pos.epoch_token("QQQ", closed) == "flat:QQQ:0"


def test_epoch_oversell_clamps_at_flat_and_is_reported():
    fills = [
        _fill("f1", "desk:s0", "SPY", "SELL", 2, "100", 0),
        _fill("f2", "desk:b1", "SPY", "BUY", 1, "100", 5),
    ]
    out = pos.derive_epochs(fills)
    assert out["anomalies"][0]["kind"] == pos.OVERSELL
    assert [e["epoch_id"] for e in out["epochs"]["SPY"]] == ["ep:SPY:1"]
    assert out["epochs"]["SPY"][0]["opened_utc"] == _t(5)


def test_snapshot_closes_open_epoch_when_broker_flat_and_opens_next_n():
    eps = pos.derive_epochs([_fill("f1", "desk:b1", "SPY", "BUY", 5, "100", 0)])
    rec = pos.reconcile_epochs_with_snapshot(eps, {}, True, T0)
    assert rec["close"] == [{"symbol": "SPY", "epoch_id": "ep:SPY:1", "n": 1, "closed_utc": T0.isoformat()}]
    assert rec["open"] == []
    closed = [{**eps["epochs"]["SPY"][0], "closed_utc": T0.isoformat()}]
    rec2 = pos.reconcile_epochs_with_snapshot(closed, {"spy": "3"}, True, T0)
    assert [r["epoch_id"] for r in rec2["open"]] == ["ep:SPY:2"]
    # held and open: nothing to do
    assert pos.reconcile_epochs_with_snapshot(eps, {"SPY": 5}, True, T0) == {"open": [], "close": [], "anomalies": []}


def test_snapshot_not_ok_changes_nothing():
    eps = pos.derive_epochs([_fill("f1", "desk:b1", "SPY", "BUY", 5, "100", 0)])
    empty = {"open": [], "close": [], "anomalies": []}
    assert pos.reconcile_epochs_with_snapshot(eps, {}, False, T0) == empty
    assert pos.reconcile_epochs_with_snapshot({}, {"IWM": 5}, False, T0) == empty
    assert pos.reconcile_epochs_with_snapshot(eps, None, True, T0) == empty


def test_snapshot_bad_quantity_changes_nothing_for_that_symbol():
    eps = pos.derive_epochs([_fill("f1", "desk:b1", "SPY", "BUY", 5, "100", 0)])
    rec = pos.reconcile_epochs_with_snapshot(eps, {"SPY": "nan"}, True, T0)
    assert rec["open"] == [] and rec["close"] == [] and rec["anomalies"][0]["kind"] == pos.BAD_SNAPSHOT_QTY


# ---------------------------------------------------------------- tokens


def test_changed_token_refuses_a_buy_and_matching_token_passes():
    refuse, note = pos.compare_tokens("flat:SPY:1", "ep:SPY:2", "BUY")
    assert refuse is True and "changed" in note
    assert pos.compare_tokens("ep:SPY:2", "ep:SPY:2", "BUY")[0] is False
    assert pos.compare_tokens("ep:SPY:2", None, "BUY")[0] is True


def test_legacy_or_missing_tokens_never_refuse_a_sell_or_by_themselves_a_buy():
    for legacy in (None, "", "desk:abc123", "epoch:SPY:2026-12-01", "desk:SPY:1"):
        assert pos.compare_tokens(legacy, "ep:SPY:2", "SELL")[0] is False
        assert pos.compare_tokens(legacy, "ep:SPY:2", "BUY")[0] is False
    # a changed known token is logged only for a SELL
    refuse, note = pos.compare_tokens("ep:SPY:1", "flat:SPY:1", "SELL")
    assert refuse is False and "logged only" in note
    assert pos.compare_tokens("ep:SPY:1", None, "SELL")[0] is False


def test_unknown_action_refuses():
    assert pos.compare_tokens("ep:SPY:1", "ep:SPY:1", "SHORT")[0] is True


def test_sell_action_with_whitespace_or_lowercase_is_never_refused():
    for act in ("SELL ", " sell", "Sell"):
        assert pos.compare_tokens("ep:SPY:1", "ep:SPY:9", act)[0] is False


def test_order_fill_mismatch_and_buy_without_order_row_make_no_lot():
    fills = [
        _fill("f1", "desk:b1", "SPY", "BUY", 1, "100", 0),
        _fill("f2", "desk:b2", "SPY", "BUY", 1, "100", 5),
    ]
    orders = {"desk:b1": _order("desk:b1", "QQQ", "BUY")}  # wrong symbol; desk:b2 has no order row
    out = pos.build_lots(fills, orders, {})
    assert out["lots"] == {}
    assert [a["kind"] for a in out["anomalies"]] == [pos.ORDER_FILL_MISMATCH, "ORDER_NOT_FOUND"]


def test_sell_without_order_row_still_consumes_lots():
    fills = [_fill("f1", "desk:b1", "SPY", "BUY", 4, "100", 0), _fill("f2", "desk:s1", "SPY", "SELL", 3, "100", 5)]
    orders = {"desk:b1": _order("desk:b1", "SPY", "BUY")}
    out = pos.build_lots(fills, orders, {"r-desk:b1": [_dec("SPY")]})
    assert out["lots"]["SPY"][0]["remaining_qty"] == Decimal(1)


def test_newer_submitted_buy_with_zero_fills_does_not_win():
    fills = [_fill("f1", "desk:b1", "SPY", "BUY", 4, "100", 0)]
    orders, decisions = _setup(fills)
    orders["desk:b2"] = {**_order("desk:b2", "SPY", "BUY"), "status": "SUBMITTED", "created_utc": _t(60)}
    decisions["r-desk:b2"] = [_dec("SPY", stop=9)]
    lot = pos.newest_open_lot(pos.build_lots(fills, orders, decisions), "SPY")
    assert lot["order_ref"] == "desk:b1"


def test_lot_carries_the_order_row_raw_entry_fields():
    fills = [_fill("f1", "desk:b1", "SPY", "BUY", 4, "100", 0)]
    orders, decisions = _setup(fills)
    orders["desk:b1"].update(first_fill_utc="2026-12-01T15:00:00Z", avg_fill_price="100.0", decision_ref_price="99.5")
    lot = pos.newest_open_lot(pos.build_lots(fills, orders, decisions), "SPY")
    assert (lot["order_first_fill_utc"], lot["order_avg_fill_price"], lot["decision_ref_price"]) == ("2026-12-01T15:00:00Z", "100.0", "99.5")
