"""Phase 2 ledgers: BROKER / OBSERVED / COUNTERFACTUAL built from plain rows (pure, offline)."""

from __future__ import annotations

from decimal import Decimal as D

from event_desk import commission as cm
from event_desk import ledger as lg
from event_desk import trades as trades_mod

MODEL = cm.EstimateModel(per_share=D("0.005"), per_order_min=D("1.00"))


def order(ref, symbol, action, source_mode="live", created="2026-12-01T14:00:00+00:00"):
    return {"order_ref": ref, "symbol": symbol, "action": action, "source_mode": source_mode, "created_utc": created}


def fill(fid, ref, symbol, action, qty, price, when, commission=None, status=None, base=None, rev=0, superseded=0):
    row = {
        "fill_id": fid,
        "order_ref": ref,
        "research_id": None,
        "symbol": symbol,
        "action": action,
        "filled_qty": qty,
        "fill_price": price,
        "fill_utc": when,
        "commission": commission,
        "broker_exec_id": base,
        "exec_revision": rev,
        "superseded": superseded,
    }
    if status is not None:
        row["commission_status"] = status
    return row


ORDERS = [
    order("desk:o1", "AAPL", "BUY"),
    order("desk:o2", "AAPL", "SELL"),
    order("desk:o3", "MSFT", "BUY"),
    order("desk:o4", "MSFT", "SELL"),
]

# Worked example.
# AAPL: BUY 100 @ 10.00 (commission 1.00 reported); SELL order o2 fills in two parts:
#   60 @ 11.00 (1.00 reported) and 40 @ 12.00 (no report). The 40-share execution E5 was corrected:
#   revision 0 said 40 @ 12.50 (superseded), revision 1 says 40 @ 12.00.
#   cost 1000.00, proceeds 660.00 + 480.00 = 1140.00 -> gross 140.00, reported commissions 2.00
#   observed net: None (one fill UNAVAILABLE); estimate for o2's 40 unreported shares:
#   max(40 * 0.005 = 0.20, 1.00 - 1.00 reported on o2 = 0) = 0.20 -> estimated net 140 - 2.00 - 0.20 = 137.80
# MSFT: BUY 10 @ 100.00 (reported real zero), SELL 10 @ 101.00 (1.00 reported)
#   gross 10.00, observed net 9.00, estimated net 9.00
# Totals: gross 150.00, observed None (UNAVAILABLE), estimated 146.80 (ESTIMATED).
FILLS = [
    fill("E1", "desk:o1", "AAPL", "BUY", 100, "10.00", "2026-12-01T15:00:00+00:00", "1.00", "REPORTED", "E1"),
    fill("E1", "desk:o1", "AAPL", "BUY", 100, "10.00", "2026-12-01T15:00:00+00:00", "1.00", "REPORTED", "E1"),  # repeat
    fill("E4", "desk:o2", "AAPL", "SELL", 60, "11.00", "2026-12-01T16:00:00+00:00", "1.00", "REPORTED", "E4"),
    fill("E5", "desk:o2", "AAPL", "SELL", 40, "12.50", "2026-12-01T16:01:00+00:00", None, "UNAVAILABLE", "E5", 0, 1),
    fill("E5.01", "desk:o2", "AAPL", "SELL", 40, "12.00", "2026-12-01T16:01:00+00:00", None, "UNAVAILABLE", "E5", 1),
    fill("M1", "desk:o3", "MSFT", "BUY", 10, "100.00", "2026-12-02T15:00:00+00:00", "0", "REPORTED", "M1"),
    fill("M2", "desk:o4", "MSFT", "SELL", 10, "101.00", "2026-12-02T16:00:00+00:00", "1.00", "REPORTED", "M2"),
]


def _by_symbol(ledger):
    return {e["symbol"]: e for e in ledger["entries"]}


def test_worked_example_three_figures():
    obs = lg.build_observed_ledger(ORDERS, FILLS, model=MODEL)
    assert obs["ledger"] == lg.OBSERVED_STRATEGY_LEDGER and obs["default"] is True
    aapl, msft = _by_symbol(obs)["AAPL"], _by_symbol(obs)["MSFT"]
    assert aapl["status"] == "CLOSED" and aapl["sold_qty"] == 100  # 60 + 40, the corrected execution counted once
    assert aapl["gross_trading_pnl"] == D("140.00")
    assert aapl["observed_net_trading_pnl"] is None
    assert aapl["commission_status"] == cm.UNAVAILABLE
    assert aapl["estimated_net_trading_pnl"] == D("137.80")
    assert aapl["estimated_commission_status"] == cm.ESTIMATED
    assert msft["gross_trading_pnl"] == D("1.00") * 10
    assert msft["observed_net_trading_pnl"] == D("9.00")
    assert msft["estimated_net_trading_pnl"] == D("9.00")
    tot = obs["totals"]
    assert tot["ledger"] == lg.OBSERVED_STRATEGY_LEDGER
    assert tot["gross_trading_pnl"] == D("150.00")
    assert tot["observed_net_trading_pnl"] is None
    assert tot["commission_status"] == cm.UNAVAILABLE
    assert tot["estimated_net_trading_pnl"] == D("146.80")
    assert tot["estimated_commission_status"] == cm.ESTIMATED


def test_correction_supersedes_and_duplicates_are_idempotent():
    counted, excluded = lg.latest_revisions(FILLS)
    e5 = [f for f in counted if f["broker_exec_id"] == "E5"]
    assert len(e5) == 1 and e5[0]["exec_revision"] == 1 and e5[0]["fill_price"] == "12.00"
    assert [f["fill_id"] for f in counted].count("E1") == 1
    assert any(x["reason"] == lg.SUPERSEDED_REVISION and x["exec_revision"] == 0 for x in excluded)
    # the same input twice (restart / repeated reconcile) gives the same totals
    once = lg.build_broker_ledger(FILLS, model=MODEL)["totals"]
    twice = lg.build_broker_ledger(FILLS + FILLS, model=MODEL)["totals"]
    assert once == twice


def test_highest_revision_wins_even_if_flag_missing_and_superseded_top_counts_nothing():
    rows = [
        fill("X", "desk:o1", "AAPL", "BUY", 100, "10.00", "2026-12-01T15:00:00+00:00", "1", "REPORTED", "X", 0, 0),
        fill("X.01", "desk:o1", "AAPL", "BUY", 50, "10.00", "2026-12-01T15:00:00+00:00", "1", "REPORTED", "X", 1, 0),
    ]
    counted, _ = lg.latest_revisions(rows)
    assert [(f["fill_id"], f["filled_qty"]) for f in counted] == [("X.01", 50)]
    busted = rows + [fill("X.02", "desk:o1", "AAPL", "BUY", 50, "10.00", "2026-12-01T15:00:00+00:00", None, None, "X", 2, 1)]
    counted, excluded = lg.latest_revisions(busted)
    assert counted == []
    assert any(x["reason"] == lg.LATEST_REVISION_SUPERSEDED for x in excluded)


def test_conflicting_duplicate_is_reported_and_counted_once():
    a = fill("K", "desk:o1", "AAPL", "BUY", 10, "10.00", "2026-12-01T15:00:00+00:00", "1", "REPORTED", "K")
    b = {**a, "filled_qty": 20}
    counted, excluded = lg.latest_revisions([a, b])
    assert len(counted) == 1
    assert [x["reason"] for x in excluded] == [lg.CONFLICTING_DUPLICATE]


def test_partial_fills_of_one_order_estimate_minimum_once():
    rows = [
        fill("P1", "desk:o1", "AAPL", "BUY", 30, "10.00", "2026-12-01T15:00:00+00:00"),
        fill("P2", "desk:o1", "AAPL", "BUY", 70, "10.00", "2026-12-01T15:00:01+00:00"),
    ]
    obs = lg.build_observed_ledger(ORDERS, rows, model=MODEL)
    t = obs["entries"][0]
    assert t["status"] == "OPEN" and t["open_qty"] == 100 and t["gross_basis"] == "realized_only"
    assert t["gross_trading_pnl"] == D(0)
    # one order of 100 unreported shares: max(0.50, 1.00) = 1.00, not 2 x 1.00
    assert t["estimated_commission"] == D("1.00")
    assert t["estimated_net_trading_pnl"] == D("-1.00")
    assert t["observed_net_trading_pnl"] is None


def test_sell_before_buy_is_incomplete_and_left_out_of_totals():
    rows = [
        fill("S1", "desk:o2", "AAPL", "SELL", 5, "11.00", "2026-12-01T15:00:00+00:00", "1", "REPORTED"),
        fill("B1", "desk:o1", "AAPL", "BUY", 5, "10.00", "2026-12-01T16:00:00+00:00", "1", "REPORTED"),
    ]
    obs = lg.build_observed_ledger(ORDERS, rows, model=MODEL)
    statuses = [e["status"] for e in obs["entries"]]
    assert statuses == ["INCOMPLETE", "OPEN"]
    inc = obs["entries"][0]
    assert inc["gross_trading_pnl"] is None and inc["observed_net_trading_pnl"] is None
    assert obs["totals"]["incomplete_count"] == 1
    assert trades_mod.SELL_EXCEEDS_POSITION in obs["totals"]["reasons"]
    assert obs["totals"]["gross_trading_pnl"] == D(0)  # only the OPEN trade, realized part 0
    assert obs["totals"]["observed_net_trading_pnl"] == D("-1")


def test_multiple_lots_use_trades_py_average_cost_rule():
    orders = [order("desk:b1", "AAPL", "BUY"), order("desk:b2", "AAPL", "BUY"), order("desk:s1", "AAPL", "SELL"), order("desk:s2", "AAPL", "SELL")]
    rows = [
        fill("L1", "desk:b1", "AAPL", "BUY", 10, "10.00", "2026-12-01T15:00:00+00:00", "1", "REPORTED"),
        fill("L2", "desk:b2", "AAPL", "BUY", 10, "20.00", "2026-12-01T15:10:00+00:00", "1", "REPORTED"),
        fill("L3", "desk:s1", "AAPL", "SELL", 10, "18.00", "2026-12-01T15:20:00+00:00", "1", "REPORTED"),
    ]
    part = lg.build_observed_ledger(orders, rows)["entries"][0]
    # average cost 15: realized 10 * (18 - 15) = 30 (FIFO would give 80)
    assert part["status"] == "OPEN" and part["gross_trading_pnl"] == D("30")
    assert part["observed_net_trading_pnl"] == D("27")  # all three fills' commissions so far
    rows.append(fill("L4", "desk:s2", "AAPL", "SELL", 10, "16.00", "2026-12-01T15:30:00+00:00", "1", "REPORTED"))
    full = lg.build_observed_ledger(orders, rows)["entries"][0]
    assert full["status"] == "CLOSED" and full["gross_trading_pnl"] == D("40")  # 340 - 300
    assert full["observed_net_trading_pnl"] == D("36")
    ref = trades_mod.build_trades([{k: v for k, v in r.items()} for r in rows], {})[0]
    assert D(ref["realized_pnl_usd"]) == full["gross_trading_pnl"]


def test_observed_only_live_orders_broker_keeps_all_real():
    orders = ORDERS + [order("desk:r1", "AAPL", "BUY", source_mode="replay"), order("desk:n1", "AAPL", "BUY", source_mode=None)]
    rows = [
        fill("R1", "desk:r1", "AAPL", "BUY", 5, "10.00", "2026-12-01T15:00:00+00:00"),
        fill("N1", "desk:n1", "AAPL", "BUY", 5, "10.00", "2026-12-01T15:00:00+00:00"),
        fill("U1", "manual-ref", "AAPL", "BUY", 5, "10.00", "2026-12-01T15:00:00+00:00"),
        fill("W1", "desk:o1", "MSFT", "BUY", 5, "10.00", "2026-12-01T15:00:00+00:00"),  # order is AAPL
    ]
    obs = lg.build_observed_ledger(orders, rows)
    assert obs["fills"] == []
    reasons = sorted(x["reason"] for x in obs["excluded"])
    assert reasons == sorted([lg.NOT_LIVE_ORDER, lg.NOT_LIVE_ORDER, lg.ORDER_NOT_FOUND, lg.ORDER_FILL_MISMATCH])
    broker = lg.build_broker_ledger(rows)
    assert len(broker["fills"]) == 4 and broker["default"] is False


# Counterfactual example.
# BUY 150 @ 10.00 (commission 1.50 reported). Outage: simulated exit SELL 100 @ 11.00 (decision 15:59, fill 16:00).
# The real SELL 150 @ 9.00 at 17:00 (commission 3.00 reported) is shortened by apply_backfill to 50 shares,
# keeping 50/150 of its commission = 1.00.
#   counterfactual gross: 1100 + 450 - 1500 = 50; reported 1.50 + 1.00 = 2.50; simulated fill UNAVAILABLE
#   estimate for order backfill:1: max(100 * 0.005 = 0.50, 1.00) = 1.00 -> estimated net 50 - 2.50 - 1.00 = 46.50
#   observed (no simulation): gross 1350 - 1500 = -150, observed net -150 - 4.50 = -154.50
CF_ORDERS = [
    order("desk:c1", "AAPL", "BUY", created="2026-12-01T14:00:00+00:00"),
    order("desk:c2", "AAPL", "SELL", created="2026-12-01T16:30:00+00:00"),
]
CF_FILLS = [
    fill("C1", "desk:c1", "AAPL", "BUY", 150, "10.00", "2026-12-01T15:00:00+00:00", "1.50", "REPORTED"),
    fill("C2", "desk:c2", "AAPL", "SELL", 150, "9.00", "2026-12-01T17:00:00+00:00", "3.00", "REPORTED"),
]


def exit_row(rid, status="APPLIED", decision="2026-12-01T15:59:00+00:00", when="2026-12-01T16:00:00+00:00"):
    return {
        "id": rid,
        "outage_id": "out-1",
        "symbol": "AAPL",
        "quantity": "100",
        "fill_price": "11.00",
        "fill_utc": when,
        "decision_utc": decision,
        "status": status,
        "research_id": "r-1",
    }


def test_counterfactual_labels_simulated_rows_and_totals():
    rows = [
        exit_row(1),
        exit_row(2, decision="2026-12-01T16:05:00+00:00"),  # decided after its fill: look-ahead
        exit_row(3, decision=None),
        exit_row(4, status="NO_DATA"),
    ]
    cf = lg.build_counterfactual_ledger(CF_ORDERS, CF_FILLS, rows, model=MODEL)
    assert cf["ledger"] == lg.COUNTERFACTUAL_LEDGER and cf["counterfactual"] is True and cf["default"] is False
    assert cf["simulated_exit_ids"] == [1]
    reasons = {x["id"]: x["reason"] for x in cf["excluded"] if x.get("id") is not None}
    assert reasons == {2: lg.DECISION_AFTER_FILL, 3: lg.DECISION_UTC_MISSING, 4: lg.NOT_APPLIED}
    sims = [f for f in cf["fills"] if f.get("simulated")]
    assert len(sims) == 1
    assert sims[0]["label"] == lg.SIMULATED_LABEL and sims[0]["commission_status"] == cm.UNAVAILABLE
    assert sims[0]["decision_utc"] <= sims[0]["fill_utc"]
    trade = cf["entries"][0]
    assert trade["simulated"] is True and trade["status"] == "CLOSED"
    assert trade["gross_trading_pnl"] == D("50")
    assert trade["reported_commission"] == D("2.50")
    assert trade["observed_net_trading_pnl"] is None
    assert trade["estimated_net_trading_pnl"] == D("46.50")
    assert cf["totals"]["estimated_net_trading_pnl"] == D("46.50")

    obs = lg.build_observed_ledger(CF_ORDERS, CF_FILLS, model=MODEL)
    assert not any(f.get("simulated") for f in obs["fills"])
    assert obs["totals"]["gross_trading_pnl"] == D("-150")
    assert obs["totals"]["observed_net_trading_pnl"] == D("-154.50")


def test_simulated_rows_never_enter_broker_or_observed():
    sim = {
        **fill("bf:1", "backfill:1", "AAPL", "SELL", 100, "11.00", "2026-12-01T16:00:00+00:00"),
        "simulated": True,
    }
    broker = lg.build_broker_ledger(CF_FILLS + [sim])
    obs = lg.build_observed_ledger(CF_ORDERS + [order("backfill:1", "AAPL", "SELL")], CF_FILLS + [sim])
    for led in (broker, obs):
        assert all(not f.get("simulated") and not str(f["fill_id"]).startswith("bf:") for f in led["fills"])
        assert any(x["reason"] == lg.SIMULATED_ROW for x in led["excluded"])


def test_implied_positions_and_compare():
    rows = FILLS + [
        fill("T1", "desk:o3", "TSLA", "BUY", 7, "200.00", "not-a-time"),  # unparseable time still counts for positions
    ]
    broker = lg.build_broker_ledger(rows)
    implied = lg.implied_positions(broker)
    assert implied == {"AAPL": D(0), "MSFT": D(0), "TSLA": D(7)}
    assert lg.compare_positions(implied, {"TSLA": 7}) == []
    mism = lg.compare_positions(implied, {"TSLA": 5, "NVDA": 3})
    assert [(m["symbol"], m["implied_qty"], m["broker_qty"]) for m in mism] == [("NVDA", D(0), D(3)), ("TSLA", D(7), D(5))]
    assert lg.compare_positions(implied, {"TSLA": "x"}, symbols=["TSLA"])[0]["broker_qty"] is None
    try:
        lg.implied_positions(lg.build_observed_ledger(ORDERS, FILLS))
    except ValueError:
        pass
    else:
        raise AssertionError("implied_positions must refuse a non-broker ledger")


def test_bad_fill_values_are_excluded_not_crashing():
    rows = [
        fill("Z0", "desk:o1", "AAPL", "BUY", 0, "10.00", "2026-12-01T15:00:00+00:00"),
        fill("Z1", "desk:o1", "AAPL", "BUY", 5, "-1", "2026-12-01T15:00:00+00:00"),
        fill("Z2", "desk:o1", "AAPL", "BUY", "2.5", "10", "2026-12-01T15:00:00+00:00"),
    ]
    broker = lg.build_broker_ledger(rows)
    assert broker["fills"] == [] and len(broker["excluded"]) == 3
