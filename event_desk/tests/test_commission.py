"""Phase 2 commission classification, estimate model and the three P&L figures (pure, offline)."""

from __future__ import annotations

from decimal import Decimal as D

import pytest

from event_desk import commission as cm

MODEL = cm.EstimateModel(per_share=D("0.005"), per_order_min=D("1.00"))


def test_default_blank_report_is_unavailable_not_zero():
    # ib_async's CommissionReport() before the broker's report arrives: execId "", commission 0.0, currency ""
    assert cm.classify_report("", 0.0, "") == (cm.UNAVAILABLE, None)
    assert cm.classify_report(None, 0.0, None) == (cm.UNAVAILABLE, None)
    # execId present but currency still blank: not a complete report
    assert cm.classify_report("0001.01", 0.0, "") == (cm.UNAVAILABLE, None)


def test_real_zero_with_exec_id_and_currency_is_reported():
    assert cm.classify_report("0001.01", 0.0, "USD") == (cm.REPORTED, D("0.0"))
    assert cm.classify_report("0001.01", 1.0, "USD", fill_exec_id="0001.01") == (cm.REPORTED, D("1.0"))


@pytest.mark.parametrize(
    "exec_id,commission,currency,fill_exec_id",
    [
        ("e1", -0.5, "USD", None),  # negative
        ("e1", float("nan"), "USD", None),  # NaN
        ("e1", float("inf"), "USD", None),
        ("e1", 1.7976931348623157e308, "USD", None),  # TWS UNSET_DOUBLE passed through
        ("e1", 10000.01, "USD", None),  # above the sanity cap
        ("e1", "garbage", "USD", None),
        ("e1", None, "USD", None),
        ("e1", 1.0, "HKD", None),  # cannot be netted against USD prices
        ("e2", 1.0, "USD", "e1"),  # report belongs to another execution
    ],
)
def test_bad_reports_are_unavailable(exec_id, commission, currency, fill_exec_id):
    assert cm.classify_report(exec_id, commission, currency, fill_exec_id=fill_exec_id) == (cm.UNAVAILABLE, None)


def test_classify_stored_rows():
    # pre-v2 rows: migration rule, a stored 0 / None is UNAVAILABLE
    assert cm.classify_stored({"commission": None}) == (cm.UNAVAILABLE, None)
    assert cm.classify_stored({"commission": "0.0"}) == (cm.UNAVAILABLE, None)
    assert cm.classify_stored({"commission": "1.25"}) == (cm.REPORTED, D("1.25"))
    # v2 rows: the status column wins; a REPORTED real zero stays zero
    assert cm.classify_stored({"commission": "0", "commission_status": "REPORTED"}) == (cm.REPORTED, D("0"))
    assert cm.classify_stored({"commission": "1.25", "commission_status": "UNAVAILABLE"}) == (cm.UNAVAILABLE, None)
    assert cm.classify_stored({"commission": "1.25", "commission_status": "ESTIMATED"}) == (cm.UNAVAILABLE, None)
    assert cm.classify_stored({"commission": "nan", "commission_status": "REPORTED"}) == (cm.UNAVAILABLE, None)
    assert cm.classify_stored({"commission": "-1", "commission_status": "REPORTED"}) == (cm.UNAVAILABLE, None)


def test_estimate_model_rejects_bad_config():
    with pytest.raises(ValueError):
        cm.EstimateModel.from_config("abc", "1")
    with pytest.raises(ValueError):
        cm.EstimateModel.from_config("-0.01", "1")
    assert cm.EstimateModel.from_config("0.005", 1).per_order_min == D("1")
    assert MODEL.label()["assumption"] is True


def test_estimate_minimum_is_per_order_and_not_charged_twice():
    assert cm.estimate_for_order(D(40), D(0), MODEL) == D("1.00")  # 40*0.005 = 0.20 < minimum 1.00
    assert cm.estimate_for_order(D(40), D("1.00"), MODEL) == D("0.200")  # minimum already reached by reported part
    assert cm.estimate_for_order(D(1000), D(0), MODEL) == D("5.000")
    assert cm.estimate_for_order(D(0), D(0), MODEL) == D(0)


def _f(fid, ref, qty, commission=None, status=None):
    row = {"fill_id": fid, "order_ref": ref, "filled_qty": qty, "commission": commission}
    if status:
        row["commission_status"] = status
    return row


def test_pnl_figures_unknown_commission_never_zero():
    fills = [_f("a", "o1", 100, "1.00", "REPORTED"), _f("b", "o2", 100, "0.0")]  # b: legacy blank -> UNAVAILABLE
    out = cm.pnl_figures(D("50"), fills, MODEL)
    assert out["gross_trading_pnl"] == D("50")
    assert out["observed_net_trading_pnl"] is None  # not 49.00
    assert out["commission_status"] == cm.UNAVAILABLE
    # o2: max(100*0.005 = 0.50, 1.00 - 0) = 1.00 -> 50 - 1.00 - 1.00 = 48.00
    assert out["estimated_net_trading_pnl"] == D("48.00")
    assert out["estimated_commission_status"] == cm.ESTIMATED
    assert out["unavailable_fill_count"] == 1


def test_pnl_figures_without_model_and_all_reported():
    fills = [_f("a", "o1", 10, "0", "REPORTED"), _f("b", "o2", 10, "1.00", "REPORTED")]
    out = cm.pnl_figures(D("10"), fills, None)
    assert out["observed_net_trading_pnl"] == D("9.00")
    assert out["estimated_net_trading_pnl"] == D("9.00")
    assert out["commission_status"] == cm.REPORTED
    assert out["estimated_commission_status"] == cm.REPORTED
    blank = cm.pnl_figures(D("10"), [_f("c", "o3", 10)], None)
    assert blank["estimated_net_trading_pnl"] is None
    assert blank["estimated_commission_status"] == cm.UNAVAILABLE


def test_pnl_figures_gross_none_gives_none_nets():
    out = cm.pnl_figures(None, [_f("a", "o1", 10, "1", "REPORTED")], MODEL)
    assert out["observed_net_trading_pnl"] is None and out["estimated_net_trading_pnl"] is None


def test_sum_figures_none_propagates_and_worst_status():
    a = cm.pnl_figures(D("10"), [_f("a", "o1", 10, "1", "REPORTED")], MODEL)
    b = cm.pnl_figures(D("5"), [_f("b", "o2", 10)], MODEL)
    tot = cm.sum_figures([a, b])
    assert tot["gross_trading_pnl"] == D("15")
    assert tot["observed_net_trading_pnl"] is None
    assert tot["estimated_net_trading_pnl"] == D("13")  # 15 - 1 - max(0.05, 1.00)
    assert tot["commission_status"] == cm.UNAVAILABLE
    assert tot["estimated_commission_status"] == cm.ESTIMATED
