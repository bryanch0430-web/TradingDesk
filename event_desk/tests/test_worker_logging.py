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
