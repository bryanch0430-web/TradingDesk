"""A failed model call leaves its real error text in the log (2026-12-20: Opus time-exit calls failed with only
"RuntimeError" logged, and the CLI's stderr notice hid the JSON `result` that held the actual error).

Offline only: subprocess.run and shutil.which are faked."""

from __future__ import annotations

import json
import logging
import subprocess
from types import SimpleNamespace

import pytest

from event_desk import llm, llm_health

ADVISOR_NOTICE = "Warning: Advisor disabled - base model 'claude-opus-5-5' isn't in the advisor capability table."


def _fake_cli(monkeypatch, *, returncode: int, stdout: str, stderr: str) -> None:
    monkeypatch.setattr(llm.shutil, "which", lambda _c: "claude")
    monkeypatch.setattr(llm.subprocess, "run", lambda cmd, **kw: SimpleNamespace(returncode=returncode, stdout=stdout, stderr=stderr))


def _json_reply(result: str) -> str:
    return json.dumps({"type": "result", "is_error": True, "result": result, "modelUsage": {}})


def test_nonzero_exit_reads_the_json_result_before_the_stderr_notice(monkeypatch):
    _fake_cli(monkeypatch, returncode=1, stdout=_json_reply("Not logged in · Please run /login"), stderr=ADVISOR_NOTICE)
    with pytest.raises(RuntimeError) as ei:
        llm.call_claude_cli("sys", "user", "claude-opus-5-5", 30)
    assert str(ei.value) == "claude exited 1: Not logged in · Please run /login"
    assert ei.value.llm_cli_stream == "result"
    assert llm_health.classify(ei.value) == llm_health.AUTH


def test_nonzero_exit_without_json_keeps_the_stderr_text(monkeypatch):
    _fake_cli(monkeypatch, returncode=2, stdout="not json", stderr="boom on stderr")
    with pytest.raises(RuntimeError) as ei:
        llm.call_claude_cli("sys", "user", "claude-opus-5-5", 30)
    assert str(ei.value) == "claude exited 2: boom on stderr"
    assert ei.value.llm_cli_stream == "stderr"


def test_nonzero_exit_with_empty_json_result_falls_back_to_stderr(monkeypatch):
    _fake_cli(monkeypatch, returncode=1, stdout=_json_reply(""), stderr="real stderr error")
    with pytest.raises(RuntimeError) as ei:
        llm.call_claude_cli("sys", "user", "claude-opus-5-5", 30)
    assert str(ei.value) == "claude exited 1: real stderr error"
    assert ei.value.llm_cli_stream == "stderr"


@pytest.mark.parametrize(
    "secret",
    ["sk-ant-api03-abcdefghijklmnop", "Bearer abc.def.ghi", "api_key=xyz123456", "TOKEN: qwertyuiop", "password=hunter22"],
)
def test_error_text_for_log_masks_key_shapes(secret):
    line = llm.error_text_for_log(RuntimeError(f"claude exited 1: failed with {secret} here"))
    assert line.startswith("RuntimeError: claude exited 1: failed with <redacted>")
    assert secret.split()[-1].split("=")[-1] not in line


def test_error_text_for_log_is_one_capped_line():
    line = llm.error_text_for_log(RuntimeError("first line\nsecond   line " + "x" * 1000))
    assert "\n" not in line and "first line second line" in line
    assert len(line) <= len("RuntimeError: ") + llm.ERROR_LOG_MAX_CHARS + 3 and line.endswith("...")
    assert llm.error_text_for_log(RuntimeError("")) == "RuntimeError"


def test_same_provider_retry_logs_the_error_text(caplog):
    def first(system, user):
        raise RuntimeError("claude exited 1: There's an issue with the selected model (claude-opus-5-5). key sk-ant-abcdefghijkl")

    call = llm._with_model_retry(
        first, lambda s, u: {"text": "{}", "models": ["claude-sonnet-5-5"]}, "claude_cli", "claude-opus-5-5", "claude-sonnet-5-5"
    )
    with caplog.at_level(logging.WARNING, logger="event_desk.llm"):
        assert call("system prompt text", "user prompt text")["models"] == ["claude-sonnet-5-5"]
    (line,) = [r.getMessage() for r in caplog.records if "retrying once" in r.getMessage()]
    assert "RuntimeError: claude exited 1: There's an issue with the selected model (claude-opus-5-5)" in line
    assert "sk-ant-" not in line and "<redacted>" in line
    assert "prompt text" not in line


def test_nonzero_exit_ignores_a_json_result_that_is_not_an_error(monkeypatch):
    reply = json.dumps({"type": "result", "is_error": False, "result": "Not logged in · Please run /login", "modelUsage": {}})
    _fake_cli(monkeypatch, returncode=1, stdout=reply, stderr=ADVISOR_NOTICE)
    with pytest.raises(RuntimeError) as ei:
        llm.call_claude_cli("sys", "user", "claude-opus-5-5", 30)
    assert ei.value.llm_cli_stream == "stderr" and "Advisor disabled" in str(ei.value)
    assert llm_health.classify(ei.value) != llm_health.AUTH


def test_timeout_log_text_names_the_limit_not_the_command_line():
    cmd = ["C:/x/claude.exe", "-p", "--output-format", "json", "--system-prompt", "SECRET SYSTEM PROMPT TEXT", "--model", "claude-opus-5-5"]
    line = llm.error_text_for_log(subprocess.TimeoutExpired(cmd, 120))
    assert line == "TimeoutExpired: timed out after 120s"
