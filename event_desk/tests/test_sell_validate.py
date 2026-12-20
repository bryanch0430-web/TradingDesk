"""SELL decisions survive out-of-range sizing fields (the desk ignores size_pct / stop_pct / holding_days for SELL)."""

from __future__ import annotations

import datetime as dt

from event_desk import agent, llm, settings
from event_desk import store as store_mod
from event_desk.market_data import MarketDataService
from event_desk.tests.test_quote_nan import _sample_bars, _sample_holdings, _seed_news_event

UTC = dt.timezone.utc


def _sell(**over) -> dict:
    d = {
        "symbol": "TMF",
        "action": "SELL",
        "size_pct": 0,
        "conviction": 0.7,
        "holding_days": 1,
        "stop_pct": 0,
        "evidence": ["get_quote"],
        "rationale": "x",
    }
    d.update(over)
    return {"decisions": [d]}


def test_sell_size_100_kept_as_zero():
    clean, errors = llm.validate(_sell(size_pct=100), {"TMF"}, {"TMF"}, 25)
    assert len(clean["decisions"]) == 1
    assert clean["decisions"][0]["action"] == "SELL"
    assert clean["decisions"][0]["size_pct"] == 0.0
    assert len(errors) == 1 and errors[0].startswith("note: decision 0 (TMF): size_pct 100")


def test_sell_conviction_clamped():
    clean, errors = llm.validate(_sell(conviction=70), {"TMF"}, {"TMF"}, 25)
    assert len(clean["decisions"]) == 1
    assert clean["decisions"][0]["conviction"] == 1.0
    assert len(errors) == 1 and errors[0].startswith("note: ")


def test_sell_negative_proposed_qty_rejected():
    clean, errors = llm.validate(_sell(proposed_qty=-5), {"TMF"}, {"TMF"}, 25)
    assert clean["decisions"] == []
    assert errors == ["decision 0 (TMF): proposed_qty -5 is out of range 0-inf"]


def test_buy_size_over_max_still_rejected_with_field():
    d = {"symbol": "UPRO", "action": "BUY", "size_pct": 100, "conviction": 0.7, "holding_days": 1, "stop_pct": 5}
    clean, errors = llm.validate({"decisions": [d]}, {"UPRO"}, set(), 25)
    assert clean["decisions"] == []
    assert errors == ["decision 0 (UPRO): size_pct 100.0 is out of range 0-25"]


def test_event_prompt_defines_sell_fields():
    assert "For SELL, size_pct, stop_pct and holding_days are not used" in agent.event_system_prompt(25, 8, "PAPER_SUBMIT", 90)


def test_prompt_version_bumped():
    assert agent.PROMPT_VERSION == "desk-agent-v3.9"


def test_note_only_run_is_ok(tmp_path):
    cfg = settings.load()
    now = dt.datetime(2026, 12, 8, 15, 0, tzinfo=UTC)
    store = store_mod.DeskStore(tmp_path / "desk.db")
    ev = _seed_news_event(store, now)
    md = MarketDataService(store=store, daily_bars_override={"SOXL": _sample_bars(), "TMF": _sample_bars()})
    holdings = _sample_holdings()
    holdings["positions"] = [{"symbol": "TMF", "quantity": "10", "avg_cost": "40.00"}]
    final = (
        '{"final": {"market_view": "exit", "outcome": "OK", "no_trade_reason": null, "decisions": '
        '[{"symbol": "TMF", "action": "SELL", "size_pct": 100, "conviction": 0.7, "holding_days": 1, '
        '"stop_pct": 0, "evidence": ["get_quote"], "rationale": "exit"}]}}'
    )
    res = agent.run_research(
        event=ev,
        store=store,
        market_data=md,
        holdings_snapshot=holdings,
        cfg=cfg,
        caller=lambda _s, _u: {"text": final, "models": ["test"]},
        clock=lambda: now,
    )
    assert res["status"] == "OK"
    assert [d["action"] for d in res["decisions"]] == ["SELL"]
    assert any(e.startswith("note: ") for e in res["errors"])
    store.close()
