"""Offline unit tests for DeepSeek/Qwen fallback when primary LLM token/rate limits trigger."""

from __future__ import annotations

import io
import json
import urllib.error

import pytest

from event_desk import llm, settings


@pytest.fixture(autouse=True)
def _reset_cooldowns():
    llm.clear_cooldowns()
    yield
    llm.clear_cooldowns()


def _clear_llm_envs(monkeypatch):
    for k in (
        *llm.ANTHROPIC_KEY_ENVS,
        *llm.POE_KEY_ENVS,
        *llm.DEEPSEEK_KEY_ENVS,
        *llm.QWEN_KEY_ENVS,
    ):
        monkeypatch.delenv(k, raising=False)


def test_deepseek_and_qwen_openai_compat_and_key_scrubbing():
    seen: list[tuple[str, str, dict]] = []

    class _Resp:
        def __init__(self, body: dict):
            self._raw = json.dumps(body).encode("utf-8")

        def read(self, _n):
            return self._raw

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake_opener(req, timeout):
        payload = json.loads(req.data.decode("utf-8"))
        seen.append((req.full_url, req.get_header("Authorization"), payload))
        return _Resp(
            {
                "model": payload["model"],
                "choices": [{"message": {"content": '<think>internal</think>{"decisions": []}'}}],
            }
        )

    r_ds = llm.call_deepseek_api(
        "sys",
        "usr",
        "deepseek-chat",
        30,
        api_key="ds-secret-key",
        opener=fake_opener,
    )
    assert r_ds["text"] == '{"decisions": []}'
    assert r_ds["models"] == ["deepseek-chat"]
    assert seen[0][0] == llm.DEEPSEEK_URL and seen[0][1] == "Bearer ds-secret-key"

    r_qw = llm.call_qwen_api(
        "sys",
        "usr",
        "qwen-plus",
        30,
        api_key="qw-secret-key",
        opener=fake_opener,
    )
    assert r_qw["text"] == '{"decisions": []}'
    assert r_qw["models"] == ["qwen-plus"]
    assert seen[1][0] == llm.QWEN_URL and seen[1][1] == "Bearer qw-secret-key"

    def err_opener(req, timeout):
        raise urllib.error.HTTPError(
            req.full_url,
            429,
            "Too Many Requests",
            {},
            io.BytesIO(b"rate limit ds-secret-key qw-secret-key"),
        )

    with pytest.raises(RuntimeError) as exc_ds:
        llm.call_deepseek_api("sys", "usr", api_key="ds-secret-key", opener=err_opener)
    assert "ds-secret-key" not in str(exc_ds.value) and "HTTP 429" in str(exc_ds.value)
    assert llm.is_quota_or_rate_error(exc_ds.value) is True


def test_quota_error_triggers_deepseek_then_qwen_fallback_and_cooldown(monkeypatch):
    _clear_llm_envs(monkeypatch)
    cfg = settings.load()
    monkeypatch.setenv("DEEPSEEK_API_KEY", "ds-key")
    monkeypatch.setenv("QWEN_API_KEY", "qw-key")
    monkeypatch.setattr(llm.shutil, "which", lambda _cmd: "claude")

    now = [1000.0]
    calls: list[tuple[str, str]] = []
    state = {"cli": "quota", "ds": "ok", "qw": "ok"}

    def fake_cli(system, user, model, timeout):
        calls.append(("claude_cli", model))
        if state["cli"] == "quota":
            raise RuntimeError("claude reported an error: You've hit your usage limit")
        return {"text": '{"final": {"market_view": "cli ok", "decisions": []}}', "models": [model]}

    def fake_ds(system, user, model, timeout, **kw):
        calls.append(("deepseek_api", model))
        if state["ds"] == "quota":
            raise RuntimeError("HTTP 429: Too Many Requests")
        return {"text": '{"final": {"market_view": "deepseek ok", "decisions": []}}', "models": [model]}

    def fake_qw(system, user, model, timeout, **kw):
        calls.append(("qwen_api", model))
        return {"text": '{"final": {"market_view": "qwen ok", "decisions": []}}', "models": [model]}

    monkeypatch.setattr(llm, "call_claude_cli", fake_cli)
    monkeypatch.setattr(llm, "call_deepseek_api", fake_ds)
    monkeypatch.setattr(llm, "call_qwen_api", fake_qw)

    caller = llm.make_caller(cfg, model_override="claude-haiku-5-5", clock=lambda: now[0])

    # 1. Primary hits usage limit -> falls back to DeepSeek using deepseek-chat (not haiku model_override).
    r1 = caller("sys", "u1")
    assert "deepseek ok" in r1["text"]
    assert r1["models"] == ["deepseek-chat"]
    assert calls[-2:] == [("claude_cli", "claude-haiku-5-5"), ("deepseek_api", "deepseek-chat")]

    # 2. During 300s cooldown, primary is skipped immediately; when DeepSeek also hits 429, cascades to Qwen.
    now[0] += 30.0
    state["ds"] = "quota"
    r2 = caller("sys", "u2")
    assert "qwen ok" in r2["text"]
    assert r2["models"] == ["qwen-plus"]
    assert calls[-2:] == [("deepseek_api", "deepseek-chat"), ("qwen_api", "qwen-plus")]

    # 3. After cooldown expires (> 300s), primary is probed again and recovers.
    now[0] += 400.0
    state["cli"] = "ok"
    r3 = caller("sys", "u3")
    assert "cli ok" in r3["text"]
    assert calls[-1][0] == "claude_cli"


def test_non_quota_error_does_not_silently_fallback(monkeypatch):
    _clear_llm_envs(monkeypatch)
    cfg = settings.load()
    monkeypatch.setenv("DEEPSEEK_API_KEY", "ds-key")
    monkeypatch.setattr(llm.shutil, "which", lambda _cmd: "claude")

    ds_called = {"n": 0}
    monkeypatch.setattr(llm, "call_claude_cli", lambda *a, **kw: (_ for _ in ()).throw(ValueError("bad system prompt")))
    monkeypatch.setattr(llm, "call_deepseek_api", lambda *a, **kw: ds_called.__setitem__("n", ds_called["n"] + 1))

    caller = llm.make_caller(cfg)
    with pytest.raises(ValueError, match="bad system prompt"):
        caller("sys", "usr")
    assert ds_called["n"] == 0


def test_active_provider_info_lists_configured_fallbacks_without_exposing_keys(monkeypatch):
    _clear_llm_envs(monkeypatch)
    cfg = settings.load()
    monkeypatch.setattr(llm.shutil, "which", lambda _cmd: "claude")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "ds-very-secret-token")
    monkeypatch.setenv("DASHSCOPE_API_KEY", "qw-very-secret-token")

    info = llm.active_provider_info(cfg)
    assert info["effective_provider"] == "claude_cli"
    assert info["configured_fallbacks"] == ["deepseek_api", "qwen_api"]
    assert info["available_keys"]["deepseek_api"] is True
    assert info["available_keys"]["qwen_api"] is True
    dumped = json.dumps(info)
    assert "ds-very-secret-token" not in dumped and "qw-very-secret-token" not in dumped
