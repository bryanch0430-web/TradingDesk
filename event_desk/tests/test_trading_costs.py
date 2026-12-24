"""The AI is told what a round trip costs (user decision 2026-12-22): the IBKR minimum of about USD 1 an order is small on
a USD 4,000 position and large on a HK$10,000 practice account."""

from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal

import pytest

from event_desk import agent, practice
from event_desk import store as store_mod
from event_desk.market_data import MarketDataService
from event_desk.tests import test_overnight as ov

CFG = {"profitability": {"commission_estimate_per_share": 0.005, "commission_estimate_per_order_min": 1.0}}
UTC = dt.timezone.utc


def _run(mult="5", **kw):
    return practice.new_run(
        started_utc=dt.datetime(2026, 12, 22, 14, 52, tzinfo=UTC),
        archived_db="old.db",
        prior_order_refs=[],
        start_hkd="10000",
        fx_hkd_per_usd="7.8334894",
        size_multiplier=mult,
        **kw,
    )


def test_practice_account_costs_count_the_enlarged_order():
    out = practice.trading_costs(Decimal("1276.57"), _run(), CFG, max_pct=25)
    # 3% x 5 = 15% of 1276.57 = 191.49; USD 2 for both orders = 1.04%
    assert out["round_trip_commission_pct"] == {"size_pct=1": "2.00", "size_pct=2": "1.57", "size_pct=3": "1.04", "size_pct=5": "0.63"}
    assert out["commission_usd_per_order_at_least"] == "1.00"


def test_the_fee_is_never_more_than_one_percent_of_an_order():
    """IBKR caps the commission at 1% of the trade: the desk's own TMV orders paid 0.90 on 89.74 and 0.90 on 89.90."""
    sizes = practice.review_sizing("1276.57", _run(), CFG)["round_trip_commission_pct_by_size_pct"]
    assert sizes == {"1": "2.00", "2": "2.00", "5": "2.00", "10": "1.57", "15": "1.04", "25": "0.63"}


def test_the_enlarged_order_stops_at_the_per_fund_limit():
    out = practice.trading_costs(Decimal("1276.57"), _run("10"), CFG, max_pct=25)
    assert out["round_trip_commission_pct"]["size_pct=3"] == out["round_trip_commission_pct"]["size_pct=5"] == "0.63"


def test_without_a_practice_account_the_configured_fee_and_the_plain_size_are_used():
    out = practice.trading_costs("128000", None, CFG, max_pct=25)
    assert out["round_trip_commission_pct"] == {"size_pct=1": "0.16", "size_pct=2": "0.08", "size_pct=3": "0.05", "size_pct=5": "0.03"}


def test_the_practice_accounts_own_fee_settings_win():
    out = practice.trading_costs("1276.57", _run(fee_per_order_min="0.35"), CFG, max_pct=25)
    assert out["commission_usd_per_order_at_least"] == "0.35"
    assert out["round_trip_commission_pct"]["size_pct=5"] == "0.22"


@pytest.mark.parametrize(
    ("nlv", "run", "cfg"),
    [
        (None, None, CFG),
        ("0", None, CFG),
        ("nan", None, CFG),
        ("1000", "<unreadable>", CFG),
        ("1000", None, {}),
        ("1000", None, {"profitability": {"commission_estimate_per_share": "x", "commission_estimate_per_order_min": 1}}),
    ],
)
def test_unknown_costs_are_left_out_never_shown_as_zero(nlv, run, cfg):
    assert practice.trading_costs(nlv, run, cfg, max_pct=25) is None


def _preload(store, *, is_replay=False):
    return agent._build_preloaded_context(
        event={"event_id": "ev_c", "event_type": "NEWS", "symbols": ["UPRO"], "received_utc": ov.EOD.isoformat(), "payload": {}},
        as_of_utc=ov.EOD,
        holdings_for_model={"source": "ibkr_paper", "values": {"NetLiquidation": Decimal("1276.57")}, "positions": []},
        market_data=MarketDataService(store=store, daily_bars_override={e.symbol: ov.UP for e in ov.CFG["etfs"]}),
        store=store,
        cfg=ov.CFG,
        is_replay=is_replay,
    )


def test_every_run_shows_the_ai_the_costs(tmp_path):
    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        store.put_desk_run(_run())
        costs = json.loads(json.dumps(_preload(store)["trading_costs"]))
    assert costs["round_trip_commission_pct"]["size_pct=3"] == "1.04"


def test_a_replay_does_not_use_todays_practice_account(tmp_path):
    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        store.put_desk_run(_run())
        costs = _preload(store, is_replay=True)["trading_costs"]
    assert costs["round_trip_commission_pct"]["size_pct=3"] == "2.00"  # 3% as answered; multiplied it is 1.04


def test_a_cost_failure_never_stops_the_run(tmp_path, monkeypatch):
    monkeypatch.setattr(practice, "trading_costs", lambda *a, **k: 1 / 0)
    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        assert "trading_costs" not in _preload(store)


def test_prompt_uses_costs_for_buys_only():
    text = " ".join(agent.event_system_prompt(25, 8, "PAPER_SUBMIT", 90).split())
    assert agent.PROMPT_VERSION == "desk-agent-v5.3"
    rule = text[text.index("TRADING COSTS") :][:1400]
    assert "the same for any holding_days" in rule  # the AI read the size-1 fee as the fee of a one-day trade
    for part in (
        "round_trip_commission_pct",
        "WATCH_CONFIRM included",
        "Never raise size_pct",
        "never a reason to delay or skip a SELL",
        "spread",
    ):
        assert part in rule, part
