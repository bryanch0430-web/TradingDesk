"""Phase 4 item 4: research-mode LLM fallback chain (node health, budget, classification).

Offline only: mock node callables, an injected clock, no sleeping, no network, no key values (the node
availability check is patched instead of setting key env vars).
"""

from __future__ import annotations

import io
import json
import logging
import subprocess
import threading
import time
import urllib.error

import pytest

from event_desk import llm, llm_health, risk_review
from event_desk.llm_health import AUTH, MODEL_MISSING, OTHER, QUOTA, RESEARCH_FAILOVER, TRANSIENT, UNCONFIGURED

FAKE_BODY_SECRET = "body-text-that-must-not-be-logged"


@pytest.fixture(autouse=True)
def _reset_state():
    llm.clear_cooldowns()
    yield
    llm.clear_cooldowns()


class Clock:
    def __init__(self, t: float = 1000.0):
        self.t = t

    def __call__(self) -> float:
        return self.t


def _http_err(status: int, body: str = "") -> RuntimeError:
    """Build the exact error object `_post_json` raises for an HTTP status (through the real code path)."""

    def opener(req, timeout):
        raise urllib.error.HTTPError(req.full_url, status, "x", {}, io.BytesIO(body.encode()))

    try:
        llm._post_json("https://example.invalid/v1", {}, {}, 5, "", opener=opener)
    except RuntimeError as exc:
        return exc
    raise AssertionError("expected an error")


def _transport_err(exc: Exception) -> RuntimeError:
    def opener(req, timeout):
        raise exc

    try:
        llm._post_json("https://example.invalid/v1", {}, {}, 5, "", opener=opener)
    except RuntimeError as e:
        return e
    raise AssertionError("expected an error")


def _bad_json_err() -> RuntimeError:
    class _Resp:
        def read(self, _n):
            return b"<html>not json</html>"

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    try:
        llm._post_json("https://example.invalid/v1", {}, {}, 5, "", opener=lambda req, timeout: _Resp())
    except RuntimeError as e:
        return e
    raise AssertionError("expected an error")


def _cli_err(message: str, stream: str) -> RuntimeError:
    return llm_health.cli_error(message, stream)


class Node:
    """Scripted fake for one provider: `behaviour` is 'ok', an exception, or a callable(timeout) -> reply/raise."""

    def __init__(self, name: str, clock: Clock | None = None):
        self.name = name
        self.behaviour: object = "ok"
        self.calls: list[tuple[str, int]] = []
        self.clock = clock
        self.lock = threading.Lock()

    def __call__(self, system, user, model, timeout, **kw):
        with self.lock:
            self.calls.append((model, timeout))
        b = self.behaviour
        if callable(b) and not isinstance(b, Exception):
            return b(timeout)
        if isinstance(b, Exception):
            raise b
        return {"text": json.dumps({"final": {"market_view": f"{self.name} ok", "decisions": []}}), "models": [model]}


def _hang(clock: Clock):
    """A node that uses its whole timeout and then times out."""

    def run(timeout):
        clock.t += timeout
        raise _transport_err(TimeoutError("timed out"))

    return run


def _setup(
    monkeypatch, *, available=("deepseek_api", "qwen_api", "poe_api"), provider="deepseek_api", fallbacks=("qwen_api", "poe_api"), clock=None, **extra
):
    monkeypatch.setattr(llm, "_provider_available", lambda n: n in set(available))
    nodes = {n: Node(n, clock) for n in ("deepseek_api", "qwen_api", "poe_api", "claude_cli")}
    monkeypatch.setattr(llm, "call_deepseek_api", nodes["deepseek_api"])
    monkeypatch.setattr(llm, "call_qwen_api", nodes["qwen_api"])
    monkeypatch.setattr(llm, "call_poe_api", nodes["poe_api"])
    monkeypatch.setattr(llm, "call_claude_cli", nodes["claude_cli"])
    cfg = {"llm": {"provider": provider, "fallback_providers": list(fallbacks), "timeout_seconds": 120, **extra}}
    return cfg, nodes


def _research(cfg, clock, **kw):
    return llm.make_caller(cfg, clock=clock, failover_classes=RESEARCH_FAILOVER, **kw)


# ------------------------------------------------------------------ acceptance 1: auth error, long cool-down


def test_auth_error_fails_over_then_node_is_skipped_for_long_cooldown_then_retried(monkeypatch):
    clk = Clock()
    cfg, n = _setup(monkeypatch)
    n["deepseek_api"].behaviour = _http_err(401, "invalid api key")
    caller = _research(cfg, clk)

    r1 = caller("sys", "u1")
    assert r1["node"] == "qwen_api" and "qwen_api ok" in r1["text"]
    assert r1["failover"] == [("deepseek_api", AUTH)]
    assert len(n["deepseek_api"].calls) == 1

    clk.t += 3000
    r2 = caller("sys", "u2")
    assert r2["node"] == "qwen_api"
    assert len(n["deepseek_api"].calls) == 1, "a disabled node must be skipped without being called"

    clk.t += 601  # past the 3600 s auth disable
    n["deepseek_api"].behaviour = "ok"
    r3 = caller("sys", "u3")
    assert r3["node"] == "deepseek_api" and r3["failover"] == []
    assert len(n["deepseek_api"].calls) == 2


# ------------------------------------------------------------------ acceptance 2: classification + durations


@pytest.mark.parametrize(
    "make_exc, expected",
    [
        (lambda: _http_err(401, "bad key"), AUTH),
        (lambda: _http_err(403, "Invalid API key provided"), AUTH),
        (lambda: _http_err(401, "insufficient balance"), QUOTA),  # 401/403 with quota wording = QUOTA, as main
        (lambda: _http_err(401, "You exceeded your current quota"), QUOTA),
        (lambda: _http_err(403, "forbidden"), TRANSIENT),  # 403 without auth wording: short skip only
        (lambda: _http_err(403, "<html>Attention Required! Cloudflare</html>"), TRANSIENT),
        (lambda: _http_err(403, "model access denied for region"), TRANSIENT),
        (lambda: _http_err(404, "not found"), TRANSIENT),  # 404 without model wording (wrong URL)
        (lambda: _http_err(404, "<html>Not Found</html>"), TRANSIENT),
        (lambda: _http_err(404, "The model `x` does not exist"), MODEL_MISSING),
        (lambda: _http_err(404, "model not found"), MODEL_MISSING),
        (lambda: _http_err(400, "Model Not Exist"), MODEL_MISSING),
        (lambda: _http_err(400, "invalid model id"), MODEL_MISSING),
        (lambda: _http_err(400, "unknown model: foo"), MODEL_MISSING),
        (lambda: _http_err(400, "parameter model: value not supported for stream"), OTHER),
        (lambda: _http_err(400, "This model's maximum context length is 65536 tokens"), OTHER),
        (lambda: _http_err(400, "token limit exceeded"), QUOTA),  # main fails over on this wording
        (lambda: _http_err(413, "too large"), OTHER),
        (lambda: _http_err(422, "unprocessable"), OTHER),
        (lambda: _http_err(500, "invalid api key"), TRANSIENT),
        (lambda: RuntimeError("HTTP 503: unavailable"), TRANSIENT),  # untagged, old style text
        (lambda: _http_err(400, "The model `x` does not exist"), MODEL_MISSING),
        (lambda: _http_err(400, "invalid parameter temperature"), OTHER),
        (lambda: _http_err(429, "too many"), QUOTA),
        (lambda: _http_err(402, ""), QUOTA),
        (lambda: _http_err(529, "overloaded"), QUOTA),
        (lambda: _http_err(503, "unavailable"), TRANSIENT),
        (lambda: _http_err(500, "unauthorized"), TRANSIENT),  # status wins over body text
        (lambda: _transport_err(urllib.error.URLError("no route")), TRANSIENT),
        (lambda: _transport_err(TimeoutError("timed out")), TRANSIENT),
        (lambda: _transport_err(ConnectionResetError("reset")), TRANSIENT),
        (_bad_json_err, TRANSIENT),
        (lambda: subprocess.TimeoutExpired(["claude", "--system-prompt", "PROMPT"], 5), TRANSIENT),
        (lambda: json.JSONDecodeError("Expecting value", "", 0), TRANSIENT),
        (lambda: ValueError("bad system prompt"), OTHER),
        (lambda: RuntimeError("claude reported an error: You've hit your usage limit"), QUOTA),
        (lambda: _cli_err("claude exited 1: Invalid API key - please run /login", "stderr"), AUTH),
        (lambda: _cli_err("claude exited 1: Invalid API key · Please run /login", "stdout"), TRANSIENT),  # model's words
        (lambda: RuntimeError("claude exited 1: Invalid API key · Please run /login"), TRANSIENT),  # stream unknown
        (lambda: _http_err(404, "route /v1/model not found"), TRANSIENT),  # a URL path, not a model
        (lambda: _http_err(400, "unknown model parameter 'top_k'"), OTHER),
        (lambda: _http_err(403, "<html><body>Invalid API key</body></html>"), TRANSIENT),  # HTML body: WAF / proxy
        (lambda: _http_err(403, "<!DOCTYPE html><title>unauthorized</title>"), TRANSIENT),
        (lambda: _http_err(404, "The model gpt-x is not available"), MODEL_MISSING),
        (lambda: _http_err(400, "no such model: foo"), MODEL_MISSING),
        (lambda: RuntimeError("claude exited 1: something odd"), TRANSIENT),
        (lambda: RuntimeError("claude exited 1: API Error: rate limit"), QUOTA),
        (lambda: RuntimeError("claude reported an error: Invalid API key · Please run /login"), AUTH),
        (lambda: RuntimeError("claude reported an error: the authentication service timed out"), TRANSIENT),
        (lambda: RuntimeError('claude exited 1: {"type":"result","result":"Fed authentication of rate-limit data"}'), TRANSIENT),
        (lambda: RuntimeError("the `claude` command is not on PATH"), UNCONFIGURED),
        (lambda: RuntimeError("POE_API_KEY / DESK_POE_API_KEY is not set"), OTHER),
        (lambda: KeyError("x"), OTHER),
    ],
)
def test_classification_status_and_type_first(make_exc, expected):
    exc = make_exc()
    assert llm_health.classify(exc, llm.is_quota_or_rate_error) == expected


def test_post_json_errors_keep_main_type_and_text():
    e = _http_err(429, "rate limit")
    assert type(e) is RuntimeError and str(e) == "HTTP 429: rate limit" and llm.is_quota_or_rate_error(e)
    t = _transport_err(TimeoutError("timed out"))
    assert type(t) is RuntimeError and str(t) == "TimeoutError: timed out"
    b = _bad_json_err()
    assert type(b) is RuntimeError and str(b) == "LLM API reply is not valid JSON"


def test_model_missing_and_transient_use_their_own_durations(monkeypatch):
    clk = Clock()
    cfg, n = _setup(monkeypatch)
    n["deepseek_api"].behaviour = _http_err(404, "model not found")
    n["qwen_api"].behaviour = _transport_err(TimeoutError("timed out"))
    caller = _research(cfg, clk)

    r1 = caller("sys", "u1")
    assert r1["node"] == "poe_api" and r1["failover"] == [("deepseek_api", MODEL_MISSING), ("qwen_api", TRANSIENT)]

    clk.t += 61  # transient skip (60 s) is over, model-missing (3600 s) is not
    n["qwen_api"].behaviour = "ok"
    r2 = caller("sys", "u2")
    assert r2["node"] == "qwen_api"
    assert len(n["deepseek_api"].calls) == 1 and len(n["qwen_api"].calls) == 2

    clk.t += 3600
    n["deepseek_api"].behaviour = "ok"
    assert caller("sys", "u3")["node"] == "deepseek_api"


def test_durations_are_configurable(monkeypatch):
    clk = Clock()
    cfg, n = _setup(monkeypatch, node_auth_disable_seconds=100)
    n["deepseek_api"].behaviour = _http_err(401)
    caller = _research(cfg, clk)
    caller("sys", "u1")
    clk.t += 101
    n["deepseek_api"].behaviour = "ok"
    assert caller("sys", "u2")["node"] == "deepseek_api"


def test_quota_in_research_mode_uses_the_shared_quota_cooldown(monkeypatch):
    clk = Clock()
    cfg, n = _setup(monkeypatch)
    n["deepseek_api"].behaviour = _http_err(429, "rate limit")
    caller = _research(cfg, clk)
    assert caller("sys", "u1")["failover"] == [("deepseek_api", QUOTA)]
    with llm._COOLDOWN_LOCK:
        assert llm._COOLDOWN_UNTIL["deepseek_api"] == pytest.approx(clk.t + 300)
    clk.t += 299
    caller("sys", "u2")
    assert len(n["deepseek_api"].calls) == 1
    clk.t += 2
    n["deepseek_api"].behaviour = "ok"
    assert caller("sys", "u3")["node"] == "deepseek_api"


# ------------------------------------------------------------------ acceptance 3: skipped, not tried last


def test_node_in_cooldown_is_preferred_last_not_refused(monkeypatch):
    clk = Clock()
    cfg, n = _setup(monkeypatch)
    n["deepseek_api"].behaviour = _http_err(401)
    caller = _research(cfg, clk)
    caller("sys", "u1")
    order: list[str] = []
    for k in ("deepseek_api", "qwen_api", "poe_api"):
        n[k].calls.clear()

    # healthy nodes first; the disabled node only in the last-resort pass, and its success clears its state
    n["qwen_api"].behaviour = _http_err(503)
    n["poe_api"].behaviour = _http_err(502)
    n["deepseek_api"].behaviour = "ok"
    for k in ("deepseek_api", "qwen_api", "poe_api"):
        node, orig = n[k], n[k].behaviour

        def rec(timeout, k=k, orig=orig):
            order.append(k)
            if isinstance(orig, Exception):
                raise orig
            return {"text": "{}", "models": [k]}

        node.behaviour = rec
    r = caller("sys", "u2")
    assert order == ["qwen_api", "poe_api", "deepseek_api"]
    assert r["node"] == "deepseek_api" and r["failover"] == [("qwen_api", TRANSIENT), ("poe_api", TRANSIENT)]
    assert ("deepseek_api", "") not in llm_health.HEALTH.snapshot()


def test_every_node_in_cooldown_is_still_attempted(monkeypatch):
    clk = Clock()
    cfg, n = _setup(monkeypatch)
    for k in ("deepseek_api", "qwen_api", "poe_api"):
        n[k].behaviour = _http_err(401)
    caller = _research(cfg, clk)
    with pytest.raises(llm.LLMUnavailable):
        caller("sys", "u1")
    clk.t += 10
    n["qwen_api"].behaviour = "ok"
    r = caller("sys", "u2")
    assert r["node"] == "qwen_api"
    assert len(n["qwen_api"].calls) == 2


def test_last_resort_order_soonest_transient_and_quota_before_auth(monkeypatch):
    clk = Clock()
    cfg, n = _setup(monkeypatch)
    llm_health.HEALTH.mark_failed(("deepseek_api", ""), AUTH, clk.t + 3000)
    llm_health.HEALTH.mark_failed(("qwen_api", ""), TRANSIENT, clk.t + 50)
    with llm._COOLDOWN_LOCK:
        llm._COOLDOWN_UNTIL["poe_api"] = clk.t + 20
    seen: list[str] = []
    for k in ("deepseek_api", "qwen_api", "poe_api"):

        def fail(timeout, k=k):
            seen.append(k)
            raise _http_err(503)

        n[k].behaviour = fail
    with pytest.raises(llm.LLMUnavailable):
        _research(cfg, clk)("sys", "u")
    assert seen == ["poe_api", "qwen_api", "deepseek_api"]


def test_expired_node_probe_is_single_flight(monkeypatch):
    clk = Clock()
    health = llm_health.NodeHealth()
    key = ("deepseek_api", "")
    health.mark_failed(key, AUTH, clk.t + 10)
    clk.t += 11
    assert health.admit(key, clk.t, hold=120) is True  # first thread claims the probe
    assert health.admit(key, clk.t, hold=120) is False  # others keep skipping while it runs
    health.mark_ok(key)
    assert health.admit(key, clk.t, hold=120) is True


# ------------------------------------------------------------------ acceptance 4: total budget


def test_budget_clips_attempt_timeouts_and_stops_starting_nodes(monkeypatch):
    clk = Clock()
    cfg, n = _setup(monkeypatch, clock=clk)
    for k in ("deepseek_api", "qwen_api", "poe_api"):
        n[k].behaviour = _hang(clk)
    caller = _research(cfg, clk)
    t0 = clk.t
    with pytest.raises(llm.LLMUnavailable) as ei:
        caller("sys", "u1")
    assert clk.t - t0 <= 150
    assert [t for _, t in n["deepseek_api"].calls] == [120]
    assert [t for _, t in n["qwen_api"].calls] == [30], "the second attempt is clipped to the budget left"
    assert n["poe_api"].calls == [], "no node is started once the budget is spent"
    assert ("poe_api", "BUDGET") in ei.value.attempts
    assert "budget" in str(ei.value)
    # a clipped attempt's timeout does not mark the node unhealthy for other callers
    assert ("qwen_api", "") not in llm_health.HEALTH.snapshot()
    assert llm_health.HEALTH.snapshot()[("deepseek_api", "")][0] == TRANSIENT


def test_budget_never_starts_an_attempt_under_the_minimum(monkeypatch):
    clk = Clock()
    cfg, n = _setup(monkeypatch, clock=clk, chain_total_timeout_seconds=125)

    def slow_fail(timeout):
        clk.t += 116  # 9 s left: under the 10 s minimum
        raise _http_err(503)

    n["deepseek_api"].behaviour = slow_fail
    caller = _research(cfg, clk)
    with pytest.raises(llm.LLMUnavailable):
        caller("sys", "u1")
    assert n["qwen_api"].calls == [] and n["poe_api"].calls == []


def test_budget_is_per_call_not_per_caller(monkeypatch):
    clk = Clock()
    cfg, n = _setup(monkeypatch, clock=clk)
    caller = _research(cfg, clk)
    caller("sys", "u1")
    clk.t += 10_000  # a long-lived caller (replay, backfill) must not inherit a stale deadline
    assert caller("sys", "u2")["node"] == "deepseek_api"
    assert [t for _, t in n["deepseek_api"].calls] == [120, 120]


# ------------------------------------------------------------------ acceptance 5: all dead


def test_all_nodes_dead_raises_llm_unavailable_with_attempts_and_no_secret(monkeypatch, caplog):
    clk = Clock()
    cfg, n = _setup(monkeypatch)
    n["deepseek_api"].behaviour = _http_err(401, FAKE_BODY_SECRET)
    n["qwen_api"].behaviour = _http_err(404, "model not found " + FAKE_BODY_SECRET)
    n["poe_api"].behaviour = _transport_err(TimeoutError(FAKE_BODY_SECRET))
    caller = _research(cfg, clk)
    with caplog.at_level(logging.DEBUG, logger="event_desk"):
        with pytest.raises(llm.LLMUnavailable) as ei:
            caller("sys", "u1")
    exc = ei.value
    assert isinstance(exc, RuntimeError) and llm.LLMUnavailable is llm_health.LLMUnavailable
    assert exc.attempts == [("deepseek_api", AUTH), ("qwen_api", MODEL_MISSING), ("poe_api", TRANSIENT)]
    assert FAKE_BODY_SECRET not in str(exc)
    assert FAKE_BODY_SECRET not in caplog.text


# ------------------------------------------------------------------ acceptance 6: risk review keeps main


def assert_review_fails_closed_when_first_node_fails(llm_mod, monkeypatch, failure: str) -> None:
    """Drive risk_review's real entry points over the given `llm` module (current or `main`'s)."""
    monkeypatch.setattr(llm_mod, "_provider_available", lambda n: n in {"deepseek_api", "qwen_api"})
    second_calls: list[str] = []

    def opener(req, timeout):
        if failure == "timeout":
            raise TimeoutError("timed out")
        status = {"auth": 401, "model_missing": 404}[failure]
        raise urllib.error.HTTPError(req.full_url, status, "x", {}, io.BytesIO(b"err"))

    def first(system, user, model, timeout, **kw):
        return llm_mod._post_json("https://example.invalid/v1", {}, {}, timeout, "", opener=opener)

    def second(system, user, model, timeout, **kw):
        second_calls.append(model)
        return {"text": json.dumps({"reviews": [{"symbol": "SOXL", "verdict": "APPROVE", "reason": "fine"}]}), "models": [model]}

    monkeypatch.setattr(llm_mod, "call_deepseek_api", first)
    monkeypatch.setattr(llm_mod, "call_qwen_api", second)
    monkeypatch.setattr(risk_review, "llm", llm_mod)
    cfg = {"llm": {"provider": "deepseek_api", "fallback_providers": ["qwen_api"], "timeout_seconds": 120, "risk_review": {}}}
    clean = {
        "outcome": "OK",
        "market_view": "x",
        "no_trade_reason": None,
        "decisions": [{"symbol": "SOXL", "action": "BUY", "size_pct": 20.0, "holding_days": 2, "stop_pct": 6.0, "evidence": ["news_id=a"]}],
    }
    caller = risk_review.make_review_caller(cfg, timeout_seconds=40)
    out, errs, meta = risk_review.run_risk_review(caller, clean, context={}, cfg=cfg)
    d = out["decisions"][0]
    assert d["action"] == "HOLD" and d["size_pct"] == 0.0
    assert d["blocked_reason"].startswith("risk review unavailable: reviewer call failed: RuntimeError")
    assert second_calls == [], "the reviewer must not fail over on a non-quota error"


@pytest.mark.parametrize("failure", ["timeout", "auth", "model_missing"])
def test_risk_review_still_fails_closed_on_first_node_failure(monkeypatch, failure):
    assert_review_fails_closed_when_first_node_fails(llm, monkeypatch, failure)


def test_risk_review_ignores_research_health_state(monkeypatch):
    """A node disabled by a research call is still called (and fails closed) by the default-mode reviewer."""
    clk = Clock()
    cfg, n = _setup(monkeypatch)
    n["deepseek_api"].behaviour = _http_err(401)
    _research(cfg, clk)("sys", "u1")
    assert llm_health.HEALTH.snapshot()
    default_caller = llm.make_caller(cfg, clock=clk)
    with pytest.raises(RuntimeError, match="HTTP 401"):
        default_caller("sys", "u2")
    assert len(n["deepseek_api"].calls) == 2 and len(n["qwen_api"].calls) == 1


def test_default_mode_and_explicit_quota_only_mode_keep_main(monkeypatch):
    clk = Clock()
    cfg, n = _setup(monkeypatch)
    n["deepseek_api"].behaviour = _transport_err(TimeoutError("timed out"))
    for c in (llm.make_caller(cfg, clock=clk), llm.make_caller(cfg, clock=clk, failover_classes={QUOTA})):
        with pytest.raises(RuntimeError, match="TimeoutError") as ei:
            c("sys", "u")
        assert not isinstance(ei.value, llm.LLMUnavailable)
    assert n["qwen_api"].calls == []


# ------------------------------------------------------------------ acceptance 7: keyless primary (B4)


def test_keyless_primary_is_skipped_in_research_mode(monkeypatch):
    clk = Clock()
    cfg, n = _setup(monkeypatch, available=("qwen_api", "poe_api"))
    r = _research(cfg, clk)("sys", "u1")
    assert r["node"] == "qwen_api" and n["deepseek_api"].calls == []
    assert r["failover"] == [("deepseek_api", "UNCONFIGURED")]


def test_keyless_primary_without_fallbacks_raises_llm_unavailable(monkeypatch):
    clk = Clock()
    cfg, n = _setup(monkeypatch, available=(), fallbacks=())
    with pytest.raises(llm.LLMUnavailable):
        _research(cfg, clk)("sys", "u1")
    assert n["deepseek_api"].calls == []


def test_configured_order_and_routing_apply_to_primary_only(monkeypatch):
    clk = Clock()
    cfg, n = _setup(monkeypatch)
    n["deepseek_api"].behaviour = _http_err(503)
    n["qwen_api"].behaviour = _http_err(503)
    r = _research(cfg, clk, model_override="routed-model")("sys", "u1")
    assert r["node"] == "poe_api"
    assert n["deepseek_api"].calls[0][0] == "routed-model"
    assert n["qwen_api"].calls[0][0] == "qwen-plus" and n["poe_api"].calls[0][0] == llm.DEFAULT_POE_MODEL


# ------------------------------------------------------------------ acceptance 8: answering node per call


def test_answering_node_is_per_call_under_threads(monkeypatch):
    clk = Clock()
    cfg_a, n = _setup(monkeypatch)
    cfg_b = {"llm": {**cfg_a["llm"], "provider": "qwen_api", "fallback_providers": ["poe_api"]}}
    ca, cb = _research(cfg_a, clk), _research(cfg_b, clk)
    bad: list[str] = []

    def work(caller, want):
        for _ in range(50):
            r = caller("sys", "u")
            if r["node"] != want:
                bad.append(r["node"])

    ts = [threading.Thread(target=work, args=(ca, "deepseek_api")) for _ in range(4)]
    ts += [threading.Thread(target=work, args=(cb, "qwen_api")) for _ in range(4)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert bad == []


def test_empty_reply_is_transient_and_fails_over(monkeypatch):
    clk = Clock()
    cfg, n = _setup(monkeypatch)
    n["deepseek_api"].behaviour = lambda timeout: {"text": "", "models": ["deepseek-chat"]}
    r = _research(cfg, clk)("sys", "u1")
    assert r["node"] == "qwen_api" and r["failover"] == [("deepseek_api", TRANSIENT)]


def test_other_error_is_reraised_without_failover(monkeypatch):
    clk = Clock()
    cfg, n = _setup(monkeypatch)
    n["deepseek_api"].behaviour = ValueError("bad system prompt")
    with pytest.raises(ValueError, match="bad system prompt"):
        _research(cfg, clk)("sys", "u1")
    assert n["qwen_api"].calls == []


# ------------------------------------------------------------------ acceptance 9: lock


def test_health_state_is_lock_guarded_under_hammering():
    h = llm_health.NodeHealth()
    assert isinstance(h.lock, type(threading.Lock()))
    errors: list[BaseException] = []
    firsts: list[bool] = []
    barrier = threading.Barrier(8)

    def hammer(i):
        try:
            barrier.wait()
            for j in range(500):
                key = (f"n{j % 3}", "")
                firsts.append(h.mark_failed(("shared", ""), TRANSIENT, 1e12))
                h.mark_failed(key, AUTH, float(j))
                h.admit(key, float(j), hold=1.0)
                h.mark_ok(key)
                h.snapshot()
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    ts = [threading.Thread(target=hammer, args=(i,)) for i in range(8)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert errors == []
    assert firsts.count(True) == 1, "exactly one thread records the first failure of a node"


# ------------------------------------------------------------------ acceptance 10: clear_cooldowns


def test_clear_cooldowns_also_clears_node_health(monkeypatch):
    clk = Clock()
    cfg, n = _setup(monkeypatch)
    n["deepseek_api"].behaviour = _http_err(401)
    caller = _research(cfg, clk)
    caller("sys", "u1")
    assert llm_health.HEALTH.snapshot()
    llm.clear_cooldowns()
    assert llm_health.HEALTH.snapshot() == {}
    n["deepseek_api"].behaviour = "ok"
    assert caller("sys", "u2")["node"] == "deepseek_api"


# ------------------------------------------------------------------ acceptance 11: warning log


def test_non_quota_failure_logged_at_warning_with_name_and_class_only(monkeypatch, caplog):
    clk = Clock()
    cfg, n = _setup(monkeypatch)
    n["deepseek_api"].behaviour = _http_err(401, FAKE_BODY_SECRET)
    with caplog.at_level(logging.WARNING, logger="event_desk"):
        _research(cfg, clk)("sys", "u1")
    recs = [r for r in caplog.records if r.levelno == logging.WARNING and "deepseek_api" in r.getMessage()]
    assert recs, caplog.text
    msg = recs[0].getMessage()
    assert "AUTH" in msg and FAKE_BODY_SECRET not in msg and "HTTP" not in msg


# ------------------------------------------------------------------ fix round 1: never refuse what main would attempt


def test_single_node_timeout_then_next_call_is_attempted(monkeypatch):
    clk = Clock()
    cfg, n = _setup(monkeypatch, fallbacks=())
    n["deepseek_api"].behaviour = _transport_err(TimeoutError("timed out"))
    caller = _research(cfg, clk)
    with pytest.raises(llm.LLMUnavailable):
        caller("sys", "u1")
    clk.t += 10
    n["deepseek_api"].behaviour = "ok"
    assert caller("sys", "u2")["node"] == "deepseek_api"
    assert llm_health.HEALTH.snapshot() == {}


def test_single_node_quota_then_next_call_is_attempted(monkeypatch):
    clk = Clock()
    cfg, n = _setup(monkeypatch, fallbacks=())
    n["deepseek_api"].behaviour = _http_err(429, "rate limit")
    caller = _research(cfg, clk)
    with pytest.raises(llm.LLMUnavailable):
        caller("sys", "u1")
    clk.t += 30
    n["deepseek_api"].behaviour = "ok"
    assert caller("sys", "u2")["node"] == "deepseek_api"


def test_three_nodes_all_quota_then_answer_from_last_node_like_main(monkeypatch):
    for mode in ("research", "default"):
        llm.clear_cooldowns()
        clk = Clock()
        cfg, n = _setup(monkeypatch)
        for k in ("deepseek_api", "qwen_api", "poe_api"):
            n[k].behaviour = _http_err(429, "rate limit")
        caller = _research(cfg, clk) if mode == "research" else llm.make_caller(cfg, clock=clk)
        with pytest.raises(RuntimeError):
            caller("sys", "u1")
        with llm._COOLDOWN_LOCK:
            assert set(llm._COOLDOWN_UNTIL) == {"deepseek_api", "qwen_api"}, mode
        clk.t += 30
        n["poe_api"].behaviour = "ok"
        r = caller("sys", "u2")
        assert "poe_api ok" in r["text"], mode
        assert len(n["deepseek_api"].calls) == 1 and len(n["qwen_api"].calls) == 1, mode


def test_probe_claim_held_elsewhere_does_not_refuse_the_call(monkeypatch):
    clk = Clock()
    key = ("deepseek_api", "")
    # single node: another thread holds the probe claim -> this call still attempts the node
    cfg, n = _setup(monkeypatch, fallbacks=())
    llm_health.HEALTH.mark_failed(key, TRANSIENT, clk.t - 1)
    assert llm_health.HEALTH.admit(key, clk.t, hold=120)
    assert _research(cfg, clk)("sys", "u")["node"] == "deepseek_api"
    # three nodes: the claimed node is only de-preferred, a healthy node answers
    llm.clear_cooldowns()
    cfg, n = _setup(monkeypatch)
    llm_health.HEALTH.mark_failed(key, TRANSIENT, clk.t - 1)
    assert llm_health.HEALTH.admit(key, clk.t, hold=120)
    assert _research(cfg, clk)("sys", "u")["node"] == "qwen_api"
    assert n["deepseek_api"].calls == []


@pytest.mark.parametrize(
    "n_nodes, timeouts, spent",
    [(1, [120], False), (2, [120, 30], True), (3, [120, 30], True), (4, [120, 30], True)],
)
def test_budget_bound_for_1_to_4_nodes(monkeypatch, n_nodes, timeouts, spent):
    clk = Clock()
    names = ["deepseek_api", "qwen_api", "poe_api", "claude_cli"][:n_nodes]
    cfg, n = _setup(monkeypatch, available=names, fallbacks=names[1:], clock=clk)
    for k in names:
        n[k].behaviour = _hang(clk)
    t0 = clk.t
    with pytest.raises(llm.LLMUnavailable) as ei:
        _research(cfg, clk)("sys", "u")
    assert clk.t - t0 <= 150
    assert [t for k in names for _, t in n[k].calls] == timeouts
    assert ei.value.budget_spent is spent
    assert len(ei.value.attempts) == n_nodes


def test_research_quota_wording_writes_cooldown_exactly_like_main(monkeypatch):
    states = {}
    for mode in ("research", "default"):
        llm.clear_cooldowns()
        clk = Clock()
        cfg, n = _setup(monkeypatch)
        n["deepseek_api"].behaviour = _http_err(500, "overloaded")
        n["qwen_api"].behaviour = _http_err(401, "quota exceeded")
        caller = _research(cfg, clk) if mode == "research" else llm.make_caller(cfg, clock=clk)
        assert "poe_api ok" in caller("sys", "u")["text"]
        with llm._COOLDOWN_LOCK:
            states[mode] = dict(llm._COOLDOWN_UNTIL)
    assert states["research"] == states["default"] == {"deepseek_api": 1300.0, "qwen_api": 1300.0}


def test_cli_not_on_path_fails_over_with_long_disable(monkeypatch):
    clk = Clock()
    cfg, n = _setup(monkeypatch, available=("claude_cli", "deepseek_api"), provider="claude_cli", fallbacks=("deepseek_api",))
    n["claude_cli"].behaviour = RuntimeError("the `claude` command is not on PATH")
    r = _research(cfg, clk)("sys", "u")
    assert r["node"] == "deepseek_api" and r["failover"] == [("claude_cli", UNCONFIGURED)]
    assert llm_health.HEALTH.snapshot()[("claude_cli", "")] == (UNCONFIGURED, clk.t + 3600)


def test_cli_authentication_service_timeout_is_transient_not_auth(monkeypatch):
    clk = Clock()
    cfg, n = _setup(monkeypatch, available=("claude_cli", "deepseek_api"), provider="claude_cli", fallbacks=("deepseek_api",))
    n["claude_cli"].behaviour = RuntimeError("claude reported an error: the authentication service timed out")
    assert _research(cfg, clk)("sys", "u")["failover"] == [("claude_cli", TRANSIENT)]
    assert llm_health.HEALTH.snapshot()[("claude_cli", "")] == (TRANSIENT, clk.t + 60)


@pytest.mark.parametrize("classes", [set(), {AUTH}, {AUTH, TRANSIENT}, {QUOTA, "BOGUS"}])
def test_failover_classes_without_quota_or_unknown_rejected_at_build(monkeypatch, classes):
    cfg, _ = _setup(monkeypatch)
    with pytest.raises(ValueError):
        llm.make_caller(cfg, failover_classes=classes)


def test_other_error_after_failover_carries_attempts(monkeypatch):
    clk = Clock()
    cfg, n = _setup(monkeypatch)
    n["deepseek_api"].behaviour = _http_err(503)
    n["qwen_api"].behaviour = ValueError("bad system prompt")
    with pytest.raises(ValueError) as ei:
        _research(cfg, clk)("sys", "u")
    assert str(ei.value) == "bad system prompt"
    assert ei.value.llm_attempts == [("deepseek_api", TRANSIENT), ("qwen_api", OTHER)]
    assert n["poe_api"].calls == []


def test_empty_or_think_only_reply_does_not_skip_node_next_call(monkeypatch):
    clk = Clock()
    cfg, n = _setup(monkeypatch)
    n["deepseek_api"].behaviour = lambda timeout: {"text": "   ", "models": ["deepseek-chat"]}
    r = _research(cfg, clk)("sys", "u1")
    assert r["node"] == "qwen_api" and r["failover"] == [("deepseek_api", TRANSIENT)]
    assert llm_health.HEALTH.snapshot() == {}
    n["deepseek_api"].behaviour = "ok"
    assert _research(cfg, clk)("sys", "u2")["node"] == "deepseek_api"


def test_budget_spent_true_when_last_attempt_used_the_budget(monkeypatch):
    clk = Clock()
    cfg, n = _setup(monkeypatch, clock=clk, fallbacks=("qwen_api",))

    def slow_503(timeout):
        clk.t += 100
        raise _http_err(503)

    n["deepseek_api"].behaviour = slow_503
    n["qwen_api"].behaviour = _hang(clk)
    with pytest.raises(llm.LLMUnavailable) as ei:
        _research(cfg, clk)("sys", "u")
    assert [t for _, t in n["qwen_api"].calls] == [50]
    assert ei.value.budget_spent is True and ei.value.attempts == [("deepseek_api", TRANSIENT), ("qwen_api", TRANSIENT)]


# ------------------------------------------------------------------ fix round 2: quota cool-down parity with main


def test_cli_raise_sites_tag_the_stream_without_changing_text(monkeypatch):
    class R:
        def __init__(self, rc, out, err):
            self.returncode, self.stdout, self.stderr = rc, out, err

    monkeypatch.setattr(llm.shutil, "which", lambda _c: "claude")
    cases = [
        (R(1, "", "Invalid API key · Please run /login"), "stderr", "claude exited 1: Invalid API key · Please run /login"),
        (R(1, "model said: Invalid API key · Please run /login", ""), "stdout", None),
        (R(0, json.dumps({"is_error": True, "result": "Invalid API key · Please run /login"}), ""), "result", None),
    ]
    for r, stream, text in cases:
        monkeypatch.setattr(llm.subprocess, "run", lambda *a, _r=r, **k: _r)
        with pytest.raises(RuntimeError) as ei:
            llm.call_claude_cli("sys", "u", "", 5)
        assert type(ei.value) is RuntimeError and ei.value.llm_cli_stream == stream
        if text:
            assert str(ei.value) == text
    assert llm_health.classify(_cli_err("claude exited 1: x", "stdout")) == TRANSIENT


def _all_429_after_research_failover(monkeypatch, mode):
    """Call A: deepseek times out, qwen answers. Call B (+10 s): every node 429. Returns the quota map keys."""
    llm.clear_cooldowns()
    clk = Clock()
    cfg, n = _setup(monkeypatch)
    caller = _research(cfg, clk) if mode == "research" else llm.make_caller(cfg, clock=clk)
    n["deepseek_api"].behaviour = _transport_err(TimeoutError("timed out"))
    try:
        caller("sys", "a")
    except RuntimeError:
        pass
    clk.t += 10
    for k in ("deepseek_api", "qwen_api", "poe_api"):
        n[k].behaviour = _http_err(429, "rate limit")
    with pytest.raises(RuntimeError):
        caller("sys", "b")
    with llm._COOLDOWN_LOCK:
        return set(llm._COOLDOWN_UNTIL)


def test_quota_write_exemption_uses_mains_order_not_the_health_order(monkeypatch):
    assert _all_429_after_research_failover(monkeypatch, "default") == {"deepseek_api", "qwen_api"}
    assert _all_429_after_research_failover(monkeypatch, "research") == {"deepseek_api", "qwen_api"}


def test_quota_only_sequences_leave_the_same_cooldown_map_as_main(monkeypatch, caplog):
    import random

    caplog.set_level(logging.CRITICAL, logger="event_desk")
    monkeypatch.setattr(llm.shutil, "which", lambda _c: None)  # no PATH scan per caller build

    names = ("deepseek_api", "qwen_api", "poe_api")
    rng = random.Random(20261218)
    for case in range(300):
        script = []
        for _ in range(rng.randint(1, 6)):
            script.append((rng.choice((0, 5, 60, 200, 301, 400)), {k: rng.random() < 0.6 for k in names}))
        maps = {}
        for mode in ("research", "default"):
            llm.clear_cooldowns()
            clk = Clock()
            cfg, n = _setup(monkeypatch)
            caller = _research(cfg, clk) if mode == "research" else llm.make_caller(cfg, clock=clk)
            seen = []
            for dt, fails in script:
                clk.t += dt
                for k in names:
                    n[k].behaviour = _http_err(429, "rate limit") if fails[k] else "ok"
                try:
                    seen.append(caller("sys", "u")["models"])
                except RuntimeError:
                    seen.append("raised")
                with llm._COOLDOWN_LOCK:
                    seen.append(dict(llm._COOLDOWN_UNTIL))
            maps[mode] = seen
        assert maps["research"] == maps["default"], (case, script)


@pytest.mark.parametrize("failure", ["timeout", "auth", "model_missing"])
def test_reviewer_fails_closed_on_its_own_node_even_when_quota_maps_differ(monkeypatch, failure):
    """KNOWN LIMIT pin: research fail-over can leave a quota map `main` would not have, so the reviewer may start on
    a different node than on `main`; whichever node it starts on, a timeout / auth / 404 there still means HOLD."""
    results = {}
    for mode in ("research", "default"):
        llm.clear_cooldowns()
        # make_review_caller uses the real monotonic clock: start the fake clock there so cool-downs stay comparable
        clk = Clock(time.monotonic())
        cfg, n = _setup(monkeypatch)
        caller = _research(cfg, clk) if mode == "research" else llm.make_caller(cfg, clock=clk)
        # call A: deepseek 429, qwen 503, poe answers
        n["deepseek_api"].behaviour = _http_err(429, "rate limit")
        n["qwen_api"].behaviour = _http_err(503)
        try:
            caller("sys", "a")
        except RuntimeError:
            pass
        # call B (+10 s): poe 429, qwen and deepseek answer
        clk.t += 10
        n["poe_api"].behaviour = _http_err(429, "rate limit")
        n["qwen_api"].behaviour = "ok"
        n["deepseek_api"].behaviour = "ok"
        try:
            caller("sys", "b")
        except RuntimeError:
            pass
        with llm._COOLDOWN_LOCK:
            qmap = set(llm._COOLDOWN_UNTIL)
        # review (+5 s): the first node the reviewer calls fails; any later node would approve
        clk.t += 5
        review_calls: list[str] = []

        def make(k, rc=review_calls):
            def run(timeout):
                rc.append(k)
                if len(rc) == 1:
                    if failure == "timeout":
                        raise _transport_err(TimeoutError("timed out"))
                    raise _http_err({"auth": 401, "model_missing": 404}[failure], "model not found")
                return {"text": json.dumps({"reviews": [{"symbol": "SOXL", "verdict": "APPROVE", "reason": "ok"}]}), "models": [k]}

            return run

        for k in ("deepseek_api", "qwen_api", "poe_api"):
            n[k].behaviour = make(k)
        rcfg = {**cfg, "llm": {**cfg["llm"], "risk_review": {}}}
        clean = {"outcome": "OK", "decisions": [{"symbol": "SOXL", "action": "BUY", "size_pct": 20.0, "evidence": ["news_id=a"]}]}
        out, _errs, _meta = risk_review.run_risk_review(risk_review.make_review_caller(rcfg), clean, context={}, cfg=rcfg)
        assert out["decisions"][0]["action"] == "HOLD", mode
        assert len(review_calls) == 1, (mode, review_calls)
        results[mode] = (qmap, review_calls[0])
    assert results["research"][0] != results["default"][0], results  # the maps legitimately differ
    assert results["research"][1] != results["default"][1], results  # so the reviewer starts on a different node
