"""Hardening: BUY evidence must cite an id from this run's data; the headless Claude CLI loads no MCP servers.

Offline: pure functions and a mocked subprocess; no network, no real CLI call.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

from event_desk import agent, llm

UNIVERSE = {"SOXL", "SOXS", "UPRO"}
DATA = [
    json.dumps(
        {"event_type": "NEWS", "news_id": "a1b2c3d4e5f6", "headline": "Chip demand surges", "symbols": ["SOXL", "SOXS"], "raw_tickers": ["NVDA"]}
    ),
    json.dumps(
        {"target_stats": {"etfs": [{"symbol": "SOXL", "active_alerts": ["INSIDE_BAR", "NR7", "HAMMER"], "close": "45.20", "timeframe": "1D"}]}}
    ),
    json.dumps({"transport": "poll", "source": "cnbc", "connection_status": "CONNECTED", "alignment": "CHOPPY"}),
]


def _clean(action: str, evidence: list[str], symbol: str = "SOXL") -> dict:
    return {
        "outcome": "OK",
        "market_view": "",
        "no_trade_reason": None,
        "decisions": [
            {
                "symbol": symbol,
                "action": action,
                "size_pct": 5.0,
                "holding_days": 1,
                "stop_pct": 3.0,
                "conviction": 0.7,
                "evidence": evidence,
                "rationale": "r",
            }
        ],
    }


def test_buy_citing_news_id_or_alert_code_from_run_data_is_kept():
    # how the live model writes evidence: free text around a code (2026-12-08/09 decisions)
    for ev in (
        ["a1b2c3d4e5f6"],
        ["news a1b2c3d4e5f6 chip demand"],
        ["INSIDE_BAR on 1D"],
        ["NR7 inside range"],
        ["HAMMER (BULL) on a 5-day decline"],
    ):
        out, errs = llm.ground_buy_evidence(_clean("BUY", ev), data_texts=DATA, called_tools=set(), universe=UNIVERSE)
        assert out["decisions"][0]["action"] == "BUY", ev
        assert errs == []


def test_buy_citing_a_tool_called_this_run_is_kept_but_not_an_uncalled_one():
    kept, _ = llm.ground_buy_evidence(_clean("BUY", ["get_quote"]), data_texts=DATA, called_tools={"get_quote"}, universe=UNIVERSE)
    blocked, errs = llm.ground_buy_evidence(_clean("BUY", ["get_quote"]), data_texts=DATA, called_tools=set(), universe=UNIVERSE)
    assert kept["decisions"][0]["action"] == "BUY"
    assert blocked["decisions"][0]["action"] == "HOLD"
    assert errs


def test_buy_without_any_verifiable_id_is_blocked_to_hold():
    # field names (keys), timeframes and plain words from the data are not ids
    for ev in (
        [],
        ["strong catalyst"],
        ["SOXL"],
        ["45.20"],
        ["deadbeef0000"],
        ["news_id"],
        ["active_alerts"],
        ["momentum on 1D"],
        ["poll"],
        ["NVDA"],
        ["CONNECTED"],
        ["alignment CHOPPY"],
    ):
        out, errs = llm.ground_buy_evidence(_clean("BUY", ev), data_texts=DATA, called_tools=set(), universe=UNIVERSE)
        d = out["decisions"][0]
        assert d["action"] == "HOLD", ev
        assert d["size_pct"] == 0
        assert "ungrounded BUY" in d["blocked_reason"]
        assert any("SOXL" in e and "evidence" in e for e in errs), errs


def test_sell_and_hold_are_never_blocked_by_grounding():
    for act in ("SELL", "HOLD"):
        out, errs = llm.ground_buy_evidence(_clean(act, ["vibes"]), data_texts=DATA, called_tools=set(), universe=UNIVERSE)
        assert out["decisions"][0]["action"] == act
        assert errs == []


def test_legacy_run_loop_path_also_blocks_ungrounded_buy(tmp_path, monkeypatch):
    """`python -m event_desk run` goes run_loop -> record -> finalize (orders); it must pass the same gate."""
    from event_desk import settings
    from event_desk.tests.test_desk import _ctx, _scripted

    monkeypatch.setattr(settings, "DECISIONS", tmp_path)

    def final(ev):
        d = {"symbol": "ERX", "action": "BUY", "size_pct": 10, "holding_days": 2, "stop_pct": 5, "conviction": 0.4, "evidence": ev}
        d["playbook"] = "TREND_PULLBACK"
        return json.dumps({"final": {"market_view": "v", "decisions": [d]}})

    bad = agent.run_loop(agent.save_context(_ctx("g1")), _scripted([final(["energy looks strong"])]), out=lambda *_: None)
    assert bad["decisions"][0]["action"] == "HOLD" and "ungrounded BUY" in bad["decisions"][0]["blocked_reason"]
    assert any("converted to HOLD" in e for e in bad["errors"])

    good = agent.run_loop(
        agent.save_context(_ctx("g2")),
        _scripted(
            [
                '{"tool": "get_symbol", "args": {"symbol": "ERX"}}',
                final(["NR7 on ERX"]),
                json.dumps({"reviews": [{"symbol": "ERX", "verdict": "APPROVE", "reason": "ok"}]}),  # pre-trade risk review
            ]
        ),
        out=lambda *_: None,
    )
    assert good["decisions"][0]["action"] == "BUY"
    assert good["decisions"][0]["playbook"] == "TREND_PULLBACK"  # survives the grounding gate and the risk review


def test_grounding_sources_exclude_the_models_own_replies():
    transcript = [
        '[you, step 1] {"tool": "search_news", "why": "cite fake_id_999"}',
        '[tool search_news result, step 1] {"items": [{"news_id": "f00dfeed1234"}]}',
    ]
    texts, called = agent._grounding_sources({"news_id": "a1b2c3d4e5f6"}, "{}", transcript)
    joined = "\n".join(texts)
    assert "f00dfeed1234" in joined and "a1b2c3d4e5f6" in joined
    assert "fake_id_999" not in joined
    assert called == {"search_news"}


def test_event_prompt_states_the_buy_evidence_rule():
    prompt = agent.event_system_prompt(max_pct=10, max_steps=6, execution="PAPER_SUBMIT", timeout_s=300)
    assert "BUY evidence must" in prompt


def test_claude_cli_runs_with_no_tools_and_no_mcp_servers(monkeypatch):
    seen = {}

    def fake_run(cmd, **kw):
        seen["cmd"] = cmd
        return SimpleNamespace(returncode=0, stdout=json.dumps({"result": "ok", "modelUsage": {}}), stderr="")

    monkeypatch.setattr(llm.shutil, "which", lambda _c: "claude")
    monkeypatch.setattr(llm.subprocess, "run", fake_run)
    llm.call_claude_cli("sys", "user", "claude-haiku-5-5", 30)
    cmd = seen["cmd"]
    assert cmd[cmd.index("--tools") + 1] == ""
    assert "--strict-mcp-config" in cmd
    assert "--mcp-config" not in cmd
    # no user settings: they bring CLAUDE.md, plugin hooks and a second model (advisorModel) into the desk's prompt
    assert cmd[cmd.index("--setting-sources") + 1] == ""


def test_id_after_the_60_char_display_cut_still_counts():
    """llm.validate keeps 60 chars per evidence item for display; the gate must read the model's full evidence."""
    raw = {
        "decisions": [
            {
                "symbol": "SOXL",
                "action": "BUY",
                "size_pct": 5,
                "holding_days": 1,
                "stop_pct": 3,
                "conviction": 0.7,
                "evidence": ["SOXL 1D close 45.20 vs sma20 44.10, vol_ratio20 1.4, range break with INSIDE_BAR"],
            }
        ]
    }
    clean, _ = llm.validate(raw, UNIVERSE, set(), 25)
    assert "INSIDE_BAR" not in clean["decisions"][0]["evidence"][0]  # cut for display
    out, errs = llm.ground_buy_evidence(clean, data_texts=DATA, called_tools=set(), universe=UNIVERSE, raw_final=raw)
    assert out["decisions"][0]["action"] == "BUY" and errs == []


def test_id_joined_by_colon_or_slash_is_found():
    for ev in (["news_id:a1b2c3d4e5f6"], ["news:a1b2c3d4e5f6"], ["alerts/INSIDE_BAR"], ["#NR7"]):
        out, _ = llm.ground_buy_evidence(_clean("BUY", ev), data_texts=DATA, called_tools=set(), universe=UNIVERSE)
        assert out["decisions"][0]["action"] == "BUY", ev


def test_failed_or_unknown_tool_calls_do_not_count_as_grounding():
    transcript = [
        "[tool made_up_tool result, step 1] {\"error\": \"unknown tool 'made_up_tool'\"}",
        "[tool get_quote result, step 2] {\"error\": \"RuntimeError: no quote\"}",
        "[tool get_mtf_summary result, step 3] {\"symbol\": \"SOXL\", \"alignment\": \"ALIGNED_BULL\"}",
    ]
    texts, called = agent._grounding_sources({}, "{}", transcript)
    assert called == {"get_mtf_summary"}
    assert not any("made_up_tool" in t for t in texts)


def test_legacy_path_ignores_a_failed_tool_call_as_evidence(tmp_path, monkeypatch):
    from event_desk import settings
    from event_desk.tests.test_desk import _ctx, _scripted

    monkeypatch.setattr(settings, "DECISIONS", tmp_path)
    d = {"symbol": "ERX", "action": "BUY", "size_pct": 10, "holding_days": 2, "stop_pct": 5, "conviction": 0.4, "evidence": ["made_up_tool"]}
    rec = agent.run_loop(
        agent.save_context(_ctx("g3")),
        _scripted(['{"tool": "made_up_tool", "args": {}}', json.dumps({"final": {"market_view": "v", "decisions": [d]}})]),
        out=lambda *_: None,
    )
    assert rec["decisions"][0]["action"] == "HOLD"
