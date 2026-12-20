"""Fix C (2026-12-20): a SELL has its own spread cap ([intraday] sell_max_spread_bps, default 150 bps); BUY keeps 50.

Every desk SELL reduces a long and its limit (bid less the 25 bps collar) is only a floor, so a wider single-venue
quote (alpaca_iex) does not make it sell worse. Above the SELL cap the quote is treated as broken: rejected with the
retryable SPREAD_TOO_WIDE code (fix B's re-review). All other gates are unchanged."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from event_desk import risk, settings, worker
from event_desk import store as store_mod
from event_desk.data_freshness import Freshness
from event_desk.market_data import Quote
from event_desk.tests import test_phase1_lease_gate as lg

UTC = dt.timezone.utc
SYM = "LABU"
NOW = dt.datetime(2026, 12, 18, 18, 0, tzinfo=UTC)  # Friday 13:00 New York (RTH)
LABU_1218 = (D("93.73"), D("94.28"))  # 58.51 bps: the spread the 12-18 LABU stop-loss SELL met
AT_CAP = (D("99.25"), D("100.75"))  # exactly 150 bps
OVER_CAP = (D("99.24"), D("100.76"))  # 152 bps
TIGHT = (D("93.99"), D("94.01"))  # 2.13 bps


def _quote(bid, ask):
    return Quote(SYM, bid, ask, None, NOW, "alpaca_iex", False, True, freshness=Freshness.LIVE)


def _risk(tmp_path, st, action, bidask, cfg=None):
    cfg = cfg or lg._cfg()
    snap = lg._snap(NOW)
    snap["positions"] = [{"symbol": SYM, "quantity": "10", "avg_cost": "100", "sec_type": "STK"}]
    md = SimpleNamespace(get_quote=lambda *_a, **_k: _quote(*bidask), get_daily_bars=lambda *_a, **_k: lg._bars(px="96.00"))
    if action == "SELL":
        event = {"event_id": "ev_x", "event_type": "POSITION_EXIT", "source": "exit_monitor", "payload": {"symbol": SYM, "reason_code": "STOP_LOSS"}}
        proposal = {"symbol": SYM, "action": "SELL"}
    else:
        event = {"event_id": "ev_n", "event_type": "NEWS", "symbols": [SYM], "payload": {}}
        proposal = {"symbol": SYM, "action": "BUY", "size_pct": 5, "holding_days": 5, "stop_pct": 5}
    out = risk.evaluate_and_reserve(
        research_run={"research_id": "res_c", "status": "OK", "started_utc": NOW.isoformat(), "tool_calls": []},
        event=event,
        proposals=[proposal],
        holdings_snapshot=snap,
        market_data=md,
        store=st,
        cfg=cfg,
        now_utc=NOW,
        kill_switch_path=tmp_path / "STOP_ORDERS",
        baseline_path=tmp_path / "baseline.json",
    )
    (rk,) = out["risk_checks"]
    return rk, out


def test_the_shipped_config_uses_the_150_bps_sell_default_and_keeps_50_for_buy():
    intraday = settings.load()["intraday"]
    assert risk.INTRADAY_SELL_MAX_SPREAD_BPS == 150 and risk.INTRADAY_MAX_SPREAD_BPS == 50
    assert "sell_max_spread_bps" not in intraday  # the default applies (desk.toml documents it as a comment)
    assert intraday["max_spread_bps"] == 50


@pytest.mark.parametrize("bidask", [LABU_1218, AT_CAP], ids=["labu_58bps", "exactly_150bps"])
def test_a_sell_up_to_the_sell_cap_is_approved_with_the_unchanged_bid_collar_limit(tmp_path, bidask):
    with store_mod.DeskStore(tmp_path / "c.db") as st:
        rk, out = _risk(tmp_path, st, "SELL", bidask)
        assert rk["approved"] is True, rk["reasons"]
        assert rk["execution_policy"] == "INTRADAY_LMT"
        expected = (bidask[0] * (D(1) - D(risk.INTRADAY_LIMIT_SLIPPAGE_BPS) / D(10000))).quantize(D("0.01"), rounding="ROUND_DOWN")
        assert D(str(rk["limit_price"])) == expected
        (order,) = out["orders"]
        assert order["action"] == "SELL" and order["order_type"] == "LMT" and order["tif"] == "DAY"


def test_a_sell_over_the_sell_cap_is_rejected_with_the_retryable_spread_code(tmp_path):
    with store_mod.DeskStore(tmp_path / "c.db") as st:
        rk, out = _risk(tmp_path, st, "SELL", OVER_CAP)
        assert rk["approved"] is False and out["orders"] == []
        assert rk["reasons"] == ["買賣價差過大 (152.00 bps > 150 bps)"]
        assert rk["reject_code"] == risk.REJECT_SPREAD_TOO_WIDE and rk["reject_detail"] == "spread 152.00 bps > 150 bps"
        assert rk["reject_code"] in worker.SELL_REVIEW_RISK_CODES  # fix B keeps the exit incident open for a re-review


def test_a_buy_keeps_the_50_bps_cap(tmp_path):
    with store_mod.DeskStore(tmp_path / "c.db") as st:
        rk, out = _risk(tmp_path, st, "BUY", LABU_1218)
        assert rk["approved"] is False and out["orders"] == []
        assert rk["reasons"] == ["買賣價差過大 (58.51 bps > 50 bps)"] and rk["reject_code"] == risk.REJECT_SPREAD_TOO_WIDE
    with store_mod.DeskStore(tmp_path / "c2.db") as st:  # control: the same BUY with a tight quote is not refused on spread
        rk, _out = _risk(tmp_path, st, "BUY", TIGHT)
        assert not any("價差" in r for r in rk["reasons"])


def test_the_sell_cap_is_configurable_and_does_not_move_the_buy_cap(tmp_path):
    cfg = lg._cfg()
    cfg.setdefault("intraday", {})["sell_max_spread_bps"] = 40
    with store_mod.DeskStore(tmp_path / "c.db") as st:
        rk, _out = _risk(tmp_path, st, "SELL", LABU_1218, cfg)
        assert rk["approved"] is False and rk["reasons"] == ["買賣價差過大 (58.51 bps > 40 bps)"]
    cfg2 = lg._cfg()
    cfg2.setdefault("intraday", {})["sell_max_spread_bps"] = 500
    with store_mod.DeskStore(tmp_path / "c2.db") as st:
        rk, _out = _risk(tmp_path, st, "BUY", LABU_1218, cfg2)
        assert rk["approved"] is False and rk["reasons"] == ["買賣價差過大 (58.51 bps > 50 bps)"]
