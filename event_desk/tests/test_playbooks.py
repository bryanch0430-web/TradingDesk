"""Prompt v3.1 entry playbooks: the event prompt names them, validation keeps a normalized tag, and a playbook name is
not BUY evidence (the grounding gate still needs an id from this run's data)."""

from __future__ import annotations

import json

from event_desk import agent, llm

UNIVERSE = {"SOXL", "SOXS", "UPRO"}


def _final(action: str, playbook, evidence: list[str]) -> dict:
    d = {"symbol": "SOXL", "action": action, "size_pct": 2, "holding_days": 1, "stop_pct": 3, "conviction": 0.6}
    d.update({"evidence": evidence, "rationale": "test"})
    if playbook is not None:
        d["playbook"] = playbook
    return {"outcome": "OK", "market_view": "", "decisions": [d], "no_trade_reason": None}


def test_event_prompt_v31_has_playbooks_and_no_hold_default():
    assert agent.PROMPT_VERSION >= "desk-agent-v3.1"  # playbooks arrived in v3.1 and stay
    p = agent.event_system_prompt(max_pct=10, max_steps=6, execution="PAPER_SUBMIT", timeout_s=300)
    for needle in (
        "ENTRY PLAYBOOKS",
        "NEWS_MOMENTUM (NEWS)",
        "TREND_PULLBACK (MTF_SETUP, KLINE_ALERT, SCHEDULED_REVIEW)",
        "WATCH_CONFIRM (KLINE_WATCH)",
    ):
        assert needle in p
    assert "HOLD is a decision, not a default" in p
    assert "encouraged" not in p  # v3.0 told the model a 0-tool HOLD was encouraged
    assert "BUY of its inverse fund" in p
    assert "MTF_PULLBACK_LONG" in p and "counter-trend bounce, not a playbook entry" in p
    assert "ALIGNED_BULL with" not in p  # MTF gives one label: a setup label replaces ALIGNED_BULL, so never require both
    assert "not a BUY signal" in p  # exit / breakdown watches are not entry confirmations
    assert "Never BUY both funds of one pair" in p
    assert "half of suggested_max_pct" in p
    assert '"playbook": "NEWS_MOMENTUM|TREND_PULLBACK|WATCH_CONFIRM|NONE"' in p
    assert "BUY evidence must" in p and "0-tool BUY/SELL" in p  # earlier guards are still stated


def test_validate_keeps_and_normalizes_playbook_tag():
    for raw, want in (("news_momentum", "NEWS_MOMENTUM"), (" WATCH_CONFIRM ", "WATCH_CONFIRM"), ("YOLO", "NONE"), (None, "NONE"), (7, "NONE")):
        clean, errs = llm.validate(_final("BUY", raw, ["a1b2c3d4e5f6"]), UNIVERSE, set(), 10)
        assert errs == [] and clean["decisions"][0]["playbook"] == want, raw


def test_playbook_name_is_not_buy_evidence():
    data = [json.dumps({"event_type": "NEWS", "news_id": "a1b2c3d4e5f6", "headline": "Chip demand surges"})]
    clean, _ = llm.validate(_final("BUY", "NEWS_MOMENTUM", ["NEWS_MOMENTUM"]), UNIVERSE, set(), 10)
    out, errs = llm.ground_buy_evidence(clean, data_texts=data, called_tools=set(), universe=UNIVERSE)
    assert out["decisions"][0]["action"] == "HOLD" and errs
    kept, errs2 = llm.ground_buy_evidence(
        llm.validate(_final("BUY", "NEWS_MOMENTUM", ["a1b2c3d4e5f6"]), UNIVERSE, set(), 10)[0],
        data_texts=data,
        called_tools=set(),
        universe=UNIVERSE,
    )
    assert kept["decisions"][0]["action"] == "BUY" and kept["decisions"][0]["playbook"] == "NEWS_MOMENTUM" and errs2 == []
