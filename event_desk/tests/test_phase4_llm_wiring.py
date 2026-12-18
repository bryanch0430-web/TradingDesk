"""Phase 4 item 4, wiring: the three RESEARCH call sites build their caller with `failover_classes=RESEARCH_FAILOVER`
and the BUY reviewer does not.

Offline: `llm.make_caller` is monkeypatched to record its kwargs, or the real one runs over scripted fake nodes
(the seams used by test_phase4_llm_chain.py). No network, no key values, temporary SQLite only.
"""

from __future__ import annotations

import json

import pytest

from event_desk import backfill, llm, risk_review, settings, worker
from event_desk.llm_health import RESEARCH_FAILOVER, LLMUnavailable
from event_desk.tests.test_phase4_llm_chain import (
    Clock,
    _http_err,
    _setup,
    _transport_err,
    assert_review_fails_closed_when_first_node_fails,
)
from event_desk.tests.test_trader_tools_integration import _worker_with_reviewer

APPROVE = json.dumps({"reviews": [{"symbol": "SOXL", "verdict": "APPROVE", "reason": "fine"}]})


@pytest.fixture(autouse=True)
def _reset_state():
    llm.clear_cooldowns()
    yield
    llm.clear_cooldowns()


def _recorder(monkeypatch, returns):
    """Replace llm.make_caller by a recorder; returns the list of kwargs of every call."""
    seen: list[dict] = []

    def fake_make_caller(cfg, **kw):
        seen.append(dict(kw))
        return returns

    monkeypatch.setattr(llm, "make_caller", fake_make_caller)
    return seen


# ------------------------------------------------------------------ (a) each research site passes RESEARCH_FAILOVER


def test_worker_research_site_is_failover_and_the_reviewer_built_by_it_is_not(tmp_path, monkeypatch):
    w, store, ev, _submitted, review_calls = _worker_with_reviewer(tmp_path, APPROVE)
    fake = w.llm_caller
    seen = _recorder(monkeypatch, fake)
    w.llm_caller = w._default_caller = fake  # what DeskWorker(llm_caller=None) sets up
    w.process_event(ev, no_submit=False)
    store.close()
    assert len(seen) == 2, seen  # one research caller, one reviewer caller
    research, review = seen
    assert research["failover_classes"] == RESEARCH_FAILOVER
    assert "failover_classes" not in review, "the BUY reviewer must stay on the default (fail-closed) chain"
    assert len(review_calls) == 1  # the reviewer was reached (whether the order passes the risk gate is not this test's concern)


def test_worker_backfill_caller_factory_is_failover(monkeypatch):
    w = object.__new__(worker.DeskWorker)
    w.cfg = {"llm": {}}
    w._default_caller = object()
    w.llm_caller = w._default_caller
    seen = _recorder(monkeypatch, "caller")
    assert w._bf_caller_factory("some-model") == "caller"
    assert seen == [{"model_override": "some-model", "retry_model": None, "failover_classes": RESEARCH_FAILOVER}]
    seen.clear()
    assert w._bf_caller_factory("some-model", "retry-model") == "caller"
    assert seen == [{"model_override": "some-model", "retry_model": "retry-model", "failover_classes": RESEARCH_FAILOVER}]
    seen.clear()
    w._default_caller = None  # an injected caller is used for every model and make_caller is not called
    w.llm_caller = "injected"
    assert w._bf_caller_factory("x") == "injected" and seen == []


def test_backfill_cli_caller_factory_is_failover(tmp_path, monkeypatch):
    cfg = {"llm": {}}
    monkeypatch.setattr(settings, "DB_PATH", tmp_path / "desk.db")
    monkeypatch.setattr(settings, "load", lambda *a, **k: cfg)
    monkeypatch.setattr(settings, "ensure_dirs", lambda: None)
    monkeypatch.setattr(worker, "configure_logging", lambda *a, **k: None)
    monkeypatch.setattr(backfill, "_uptime_inside", lambda *a, **k: "")
    monkeypatch.setattr(backfill, "capture_outage_state", lambda *a, **k: object())
    captured: dict = {}

    def fake_run_backfill(**kw):
        captured.update(kw)
        return {"status": "COMPLETED"}

    monkeypatch.setattr(backfill, "run_backfill", fake_run_backfill)
    seen = _recorder(monkeypatch, "caller")
    rc = backfill.backfill_cmd(["--from=2026-12-15T18:10:53Z", "--to=2026-12-16T04:54:07Z"], out=lambda s: None)
    assert rc == 0 and "caller_factory" in captured
    assert captured["caller_factory"]("m") == "caller"
    assert seen == [{"model_override": "m", "retry_model": None, "failover_classes": RESEARCH_FAILOVER}]
    seen.clear()
    assert captured["caller_factory"]("m", "r") == "caller"
    assert seen == [{"model_override": "m", "retry_model": "r", "failover_classes": RESEARCH_FAILOVER}]


def test_review_caller_is_built_without_failover_classes(monkeypatch):
    seen = _recorder(monkeypatch, "caller")
    assert risk_review.make_review_caller({"llm": {}}, timeout_seconds=20) == "caller"
    assert len(seen) == 1 and "failover_classes" not in seen[0]
    assert seen == [{"model_override": None}], "the reviewer gets neither a retry model nor failover classes"


# ------------------------------------------------------------------ (b) end to end at caller level, as the sites build it


@pytest.mark.parametrize(
    "failure",
    [
        pytest.param(lambda: _http_err(401, "invalid api key"), id="401"),
        pytest.param(lambda: _http_err(404, "The model `x` does not exist"), id="404-model-missing"),
        pytest.param(lambda: _transport_err(TimeoutError("timed out")), id="timeout"),
    ],
)
def test_research_caller_as_built_at_the_sites_fails_over_when_the_first_node_is_dead(monkeypatch, failure):
    clk = Clock()
    cfg, nodes = _setup(monkeypatch)
    nodes["deepseek_api"].behaviour = failure()
    caller = llm.make_caller(cfg, model_override="routed", clock=clk, failover_classes=llm.RESEARCH_FAILOVER)
    reply = caller("sys", "user")
    assert reply["node"] == "qwen_api"
    assert len(nodes["deepseek_api"].calls) == 1 and len(nodes["qwen_api"].calls) == 1


# ------------------------------------------------------------------ (c) the reviewer still fails closed


@pytest.mark.parametrize("failure", ["timeout", "auth", "model_missing"])
def test_reviewer_does_not_fail_over_on_401_404_timeout(monkeypatch, failure):
    assert_review_fails_closed_when_first_node_fails(llm, monkeypatch, failure)


# ------------------------------------------------------------------ (d) every node dead


def test_llm_unavailable_is_a_runtime_error_handled_like_any_caller_failure():
    assert issubclass(LLMUnavailable, RuntimeError)


def test_worker_with_every_node_dead_ends_research_failed_and_sends_no_order(tmp_path, monkeypatch):
    clk = Clock()
    cfg, nodes = _setup(monkeypatch)
    for n in nodes.values():
        n.behaviour = _http_err(401, "invalid api key")
    w, store, ev, submitted, review_calls = _worker_with_reviewer(tmp_path, APPROVE)
    real = llm.make_caller
    seen: list[dict] = []

    def make(_cfg, **kw):
        seen.append(dict(kw))
        return real(cfg, clock=clk, **kw)

    monkeypatch.setattr(llm, "make_caller", make)
    w.llm_caller = w._default_caller = object()
    res = w.process_event(ev, no_submit=False)
    detail = store.get_research_detail(res["research"]["research_id"]) if isinstance(res.get("research"), dict) else None
    status = (res.get("research") or {}).get("status") if isinstance(res.get("research"), dict) else None
    store.close()
    assert seen and seen[0]["failover_classes"] == RESEARCH_FAILOVER
    assert res["orders"] == [] and submitted == [] and review_calls == []
    assert status == "FAILED", res
    assert not detail or not detail["decisions"]
    assert all(len(n.calls) == 1 for k, n in nodes.items() if k != "claude_cli"), "every configured node was tried once"


# ------------------------------------------------------------------ (e) retry_model + failover_classes together

RETRY_SYSTEM = "sys"


def _script(nodes, log, name, errors):
    """Node `name` raises errors[i] on its i-th call and answers afterwards; every call of every node goes to `log`."""
    node = nodes[name]

    def run(_timeout):
        log.append((name, node.calls[-1][0]))
        i = len(node.calls) - 1
        if i < len(errors):
            raise errors[i]
        return {"text": "{}", "models": [node.calls[-1][0]]}

    node.behaviour = run


def _log_all(nodes, log, skip=()):
    for name in nodes:
        if name in skip or name == "claude_cli":
            continue
        _script(nodes, log, name, [])


@pytest.mark.parametrize(
    "first_error",
    [
        pytest.param(lambda: _http_err(500, "server error"), id="500"),
        pytest.param(lambda: _transport_err(TimeoutError("timed out")), id="timeout"),
    ],
)
def test_chain_mode_retry_model_answers_after_the_primary_fails_and_no_fallback_is_called(monkeypatch, first_error):
    cfg, nodes = _setup(monkeypatch)
    log: list = []
    _log_all(nodes, log, skip=("deepseek_api",))
    _script(nodes, log, "deepseek_api", [first_error()])
    caller = llm.make_caller(cfg, model_override="model-a", retry_model="model-b", clock=Clock(), failover_classes=RESEARCH_FAILOVER)
    reply = caller(RETRY_SYSTEM, "user")
    assert reply["models"] == ["model-b"]
    assert log == [("deepseek_api", "model-a"), ("deepseek_api", "model-b")]
    assert nodes["qwen_api"].calls == [] and nodes["poe_api"].calls == []


def test_chain_mode_retry_failing_with_401_moves_on_to_the_next_node(monkeypatch):
    cfg, nodes = _setup(monkeypatch)
    log: list = []
    _log_all(nodes, log, skip=("deepseek_api",))
    _script(nodes, log, "deepseek_api", [_http_err(500, "server error"), _http_err(401, "invalid api key")])
    caller = llm.make_caller(cfg, model_override="model-a", retry_model="model-b", clock=Clock(), failover_classes=RESEARCH_FAILOVER)
    reply = caller(RETRY_SYSTEM, "user")
    assert reply["node"] == "qwen_api"
    assert log == [("deepseek_api", "model-a"), ("deepseek_api", "model-b"), ("qwen_api", llm.DEFAULT_QWEN_MODEL)]
    assert nodes["poe_api"].calls == []


@pytest.mark.parametrize("variant", ["retry_equals_override", "global_model_pinned", "empty_retry"])
def test_chain_mode_without_a_distinct_retry_model_calls_the_primary_once_then_the_chain(monkeypatch, variant):
    extra = {"model": "pinned-model"} if variant == "global_model_pinned" else {}
    cfg, nodes = _setup(monkeypatch, **extra)
    log: list = []
    _log_all(nodes, log, skip=("deepseek_api",))
    _script(nodes, log, "deepseek_api", [_http_err(401, "invalid api key")] * 2)
    retry = {"retry_equals_override": "model-a", "global_model_pinned": "model-b", "empty_retry": ""}[variant]
    caller = llm.make_caller(cfg, model_override="model-a", retry_model=retry, clock=Clock(), failover_classes=RESEARCH_FAILOVER)
    assert caller(RETRY_SYSTEM, "user")["node"] == "qwen_api"
    assert log == [("deepseek_api", "model-a"), ("qwen_api", llm.DEFAULT_QWEN_MODEL)]


def test_default_mode_with_retry_model_has_no_chain_and_no_fallback_on_a_non_quota_error(monkeypatch):
    """No failover_classes: as on main, one same-provider retry, then the error propagates (no node chain)."""
    cfg, nodes = _setup(monkeypatch)
    log: list = []
    _log_all(nodes, log, skip=("deepseek_api",))
    _script(nodes, log, "deepseek_api", [_http_err(500, "server error"), _http_err(401, "invalid api key")])
    caller = llm.make_caller(cfg, model_override="model-a", retry_model="model-b", clock=Clock())
    with pytest.raises(RuntimeError):
        caller(RETRY_SYSTEM, "user")
    assert log == [("deepseek_api", "model-a"), ("deepseek_api", "model-b")]


@pytest.mark.parametrize("failure", [lambda: _http_err(500, "server error"), lambda: _http_err(401, "invalid api key")], ids=["500", "401"])
def test_real_reviewer_caller_gets_no_retry_and_no_failover(monkeypatch, failure):
    cfg, nodes = _setup(monkeypatch)
    log: list = []
    _log_all(nodes, log, skip=("deepseek_api",))
    _script(nodes, log, "deepseek_api", [failure()] * 3)
    caller = risk_review.make_review_caller(cfg, model_override="model-a", timeout_seconds=20)
    with pytest.raises(RuntimeError):
        caller(RETRY_SYSTEM, "user")
    assert log == [("deepseek_api", "model-a")], "one call: no same-provider retry, no fallback node"


# ------------------------------------------------------------------ (f) chain mode: the retry stays inside the node's allotment


def test_chain_mode_retry_after_a_full_timeout_is_skipped_and_a_fallback_node_is_tried_within_the_budget(monkeypatch):
    clk = Clock()
    cfg, nodes = _setup(monkeypatch, clock=clk)  # timeout_seconds 120, chain budget 150 (default)
    log: list = []
    _log_all(nodes, log, skip=("deepseek_api",))

    def hang(timeout):
        log.append(("deepseek_api", nodes["deepseek_api"].calls[-1][0]))
        clk.t += timeout
        raise _transport_err(TimeoutError("timed out"))

    nodes["deepseek_api"].behaviour = hang
    caller = llm.make_caller(cfg, model_override="model-a", retry_model="model-b", clock=clk, failover_classes=RESEARCH_FAILOVER)
    t0 = clk.t
    reply = caller(RETRY_SYSTEM, "user")
    assert reply["node"] == "qwen_api"
    assert log == [("deepseek_api", "model-a"), ("qwen_api", llm.DEFAULT_QWEN_MODEL)], "no same-provider retry with no time left"
    assert clk.t - t0 <= 150
    assert nodes["qwen_api"].calls[0][1] <= 30, "the fallback got only what was left of the budget"


def test_chain_mode_fast_failure_still_gets_the_retry_with_the_time_left(monkeypatch):
    clk = Clock()
    cfg, nodes = _setup(monkeypatch, clock=clk)
    log: list = []
    _log_all(nodes, log, skip=("deepseek_api",))
    err = _http_err(500, "server error")

    def run(timeout):
        log.append(("deepseek_api", nodes["deepseek_api"].calls[-1][0]))
        if len(nodes["deepseek_api"].calls) == 1:
            clk.t += 1
            raise err
        return {"text": "{}", "models": ["model-b"]}

    nodes["deepseek_api"].behaviour = run
    caller = llm.make_caller(cfg, model_override="model-a", retry_model="model-b", clock=clk, failover_classes=RESEARCH_FAILOVER)
    reply = caller(RETRY_SYSTEM, "user")
    assert reply["models"] == ["model-b"] and reply["node"] == "deepseek_api"
    assert log == [("deepseek_api", "model-a"), ("deepseek_api", "model-b")]
    assert [c[1] for c in nodes["deepseek_api"].calls] == [120, 119], "the retry's timeout is the node's time left"
    assert nodes["qwen_api"].calls == []
