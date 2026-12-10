"""worker.configure_logging must capture the package's module loggers (event_desk.*) in logs/desk/worker.log."""

from __future__ import annotations

import logging

from event_desk import worker


def test_configure_logging_writes_module_logs_to_worker_log(tmp_path):
    pkg = logging.getLogger("event_desk")
    saved = (list(pkg.handlers), pkg.propagate, pkg.level)
    try:
        assert worker.configure_logging(tmp_path) is pkg
        worker.configure_logging(tmp_path)  # idempotent: no duplicate handlers
        added = [h for h in pkg.handlers if h not in saved[0]]
        assert len(added) == 2
        logging.getLogger("event_desk.worker").info("worker line")
        logging.getLogger("event_desk.agent").warning("agent line")
        logging.getLogger("event_desk.llm").debug("debug line is below INFO")
        for h in added:
            h.flush()
        text = (tmp_path / "worker.log").read_text(encoding="utf-8")
        assert "INFO event_desk.worker: worker line" in text
        assert "WARNING event_desk.agent: agent line" in text
        assert "debug line" not in text
    finally:
        for h in [h for h in pkg.handlers if h not in saved[0]]:
            pkg.removeHandler(h)
            h.close()
        pkg.propagate, pkg.level = saved[1], saved[2]


def test_event_log_line_is_compact_and_has_no_prices_or_text():
    event = {"event_id": "ev_1", "event_type": "NEWS", "headline": "secret headline text"}
    research = {
        "research_id": "res_1",
        "status": "OK",
        "model": "claude-haiku-5-5",
        "decisions": [{"symbol": "SOXL", "action": "buy", "size_pct": 5, "limit_price": "31.25"}, {"symbol": "SOXS", "action": "HOLD"}],
        "tool_calls": [{"tool": "get_quote"}, {"tool": "get_liquidity"}],
        "market_view": "long free text",
    }
    risk_out = {"risk_checks": [{"approved": True}, {"approved": False}], "orders": [{"order_ref": "desk:x"}]}
    line = worker._event_log_line(event, research, risk_out, [{"status": "SUBMITTED"}], no_submit=False, elapsed_s=12.34)
    assert line == (
        "event ev_1 NEWS -> research res_1 OK model=claude-haiku-5-5 decisions=[SOXL:BUY,SOXS:HOLD] "
        "tools=2 risk_approved=1/2 orders=1 sent=1 12.3s"
    )
    assert "31.25" not in line and "headline" not in line and "free text" not in line
    many = {"research_id": "r", "status": "FAILED", "decisions": [{"symbol": f"S{i}", "action": "HOLD"} for i in range(10)]}
    line2 = worker._event_log_line({"replay_mode": 1}, many, {}, [], no_submit=True, elapsed_s=0)
    assert "decisions=[S0:HOLD," in line2 and ",+2]" in line2 and "model=-" in line2
    assert line2.endswith("0.0s replay no-submit")
