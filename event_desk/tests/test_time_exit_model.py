"""Time-exit review model (user decision 2026-12-18): EOD_EXIT / TIME_STOP POSITION_EXIT reviews run on Claude Opus 5.5.

Offline only: shutil.which and the env keys are faked; every provider call is a monkeypatched fake."""

from __future__ import annotations

import copy
import datetime as dt
import subprocess

import pytest

from event_desk import agent, backfill, llm, risk_review, settings, worker
from event_desk import store as store_mod
from event_desk.market_data import MarketDataService

OPUS = "claude-opus-5-5"
SONNET = "claude-sonnet-5-5"
HAIKU = "claude-haiku-5-5"
SHIPPED = settings.load()


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    llm.clear_cooldowns()
    for k in (*llm.ANTHROPIC_KEY_ENVS, *llm.POE_KEY_ENVS, *llm.DEEPSEEK_KEY_ENVS, *llm.QWEN_KEY_ENVS):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(llm.shutil, "which", lambda _cmd: None)
    yield
    llm.clear_cooldowns()


def _cli(monkeypatch) -> dict:
    monkeypatch.setattr(llm.shutil, "which", lambda _cmd: "claude")
    cfg = copy.deepcopy(SHIPPED)
    assert cfg["llm"]["provider"] == "claude_cli"
    return cfg


def _anthropic(monkeypatch) -> dict:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-not-a-key")
    cfg = copy.deepcopy(SHIPPED)
    cfg["llm"]["provider"] = "anthropic_api"
    return cfg


def _route(cfg, trig="POSITION_EXIT", reason="", session="RTH", source="exit_monitor"):
    return llm.select_model(cfg, trigger_type=trig, market_session=session, trigger_source=source, exit_reason=reason)


def _exit_event(reason: str, **payload) -> dict:
    return {
        "event_id": f"ev_{reason}",
        "event_type": "POSITION_EXIT",
        "source": "exit_monitor",
        "market_session": "RTH",
        "received_utc": "2026-12-18T20:40:00+00:00",
        "symbols": ["SOXL"],
        "headline": "exit",
        "payload": {"symbol": "SOXL", "reason_code": reason, **payload},
    }


def test_shipped_desk_toml_loads_with_both_time_exit_keys():
    cfg = settings.load()
    assert cfg["llm"]["time_exit_model"] == OPUS
    assert cfg["llm"]["anthropic_time_exit_model"] == OPUS
    assert cfg["llm"]["model"] == ""  # no global override shipped
    assert cfg["llm"]["postclose_model"] == SONNET and cfg["llm"]["anthropic_postclose_model"] == SONNET


@pytest.mark.parametrize("provider", ["claude_cli", "anthropic_api"])
@pytest.mark.parametrize("reason", ["EOD_EXIT", "TIME_STOP", "eod_exit"])
@pytest.mark.parametrize("session", ["RTH", "POST"])
def test_time_exits_route_to_opus(monkeypatch, provider, reason, session):
    cfg = _cli(monkeypatch) if provider == "claude_cli" else _anthropic(monkeypatch)
    assert llm.active_provider_info(cfg)["effective_provider"] == provider
    assert _route(cfg, reason=reason, session=session) == OPUS


@pytest.mark.parametrize("provider", ["claude_cli", "anthropic_api"])
def test_price_exits_and_other_triggers_route_as_before(monkeypatch, provider):
    cfg = _cli(monkeypatch) if provider == "claude_cli" else _anthropic(monkeypatch)
    for reason in ("STOP_LOSS", "TRAILING_STOP", "TAKE_PROFIT", ""):
        assert _route(cfg, reason=reason) == SONNET, reason
    # a time reason on another trigger type never moves it
    assert _route(cfg, "KLINE_ALERT", reason="EOD_EXIT", session="POST", source="kline_scan") == SONNET
    assert _route(cfg, "MTF_SETUP", reason="TIME_STOP", source="mtf") == SONNET
    assert _route(cfg, "NEWS", reason="EOD_EXIT", source="massive_news") == HAIKU
    assert _route(cfg, "NEWS", source="fed_press") == SONNET


@pytest.mark.parametrize("provider", ["claude_cli", "anthropic_api"])
def test_empty_or_missing_key_is_head_routing(monkeypatch, provider):
    cfg = _cli(monkeypatch) if provider == "claude_cli" else _anthropic(monkeypatch)
    key = "time_exit_model" if provider == "claude_cli" else "anthropic_time_exit_model"
    cfg["llm"][key] = ""
    assert _route(cfg, reason="EOD_EXIT") == SONNET
    del cfg["llm"][key]
    assert _route(cfg, reason="TIME_STOP") == SONNET


def test_each_provider_reads_only_its_own_key(monkeypatch):
    cfg = _cli(monkeypatch)
    cfg["llm"]["anthropic_time_exit_model"] = "anthropic-only"
    cfg["llm"]["time_exit_model"] = ""
    assert _route(cfg, reason="EOD_EXIT") == SONNET
    cfg = _anthropic(monkeypatch)
    cfg["llm"]["time_exit_model"] = "cli-only"
    cfg["llm"]["anthropic_time_exit_model"] = ""
    assert _route(cfg, reason="EOD_EXIT") == SONNET


@pytest.mark.parametrize("provider", ["claude_cli", "anthropic_api"])
def test_global_model_override_wins(monkeypatch, provider):
    cfg = _cli(monkeypatch) if provider == "claude_cli" else _anthropic(monkeypatch)
    cfg["llm"]["model"] = "pinned-model"
    assert _route(cfg, reason="EOD_EXIT") == "pinned-model"
    assert _route(cfg, reason="STOP_LOSS") == "pinned-model"


@pytest.mark.parametrize(
    "env_key, provider, expected",
    [
        ("POE_API_KEY", "poe_api", "Claude-Sonnet-4.5"),
        ("DEEPSEEK_API_KEY", "deepseek_api", "deepseek-chat"),
        ("QWEN_API_KEY", "qwen_api", "qwen-plus"),
    ],
)
def test_poe_deepseek_qwen_unchanged(monkeypatch, env_key, provider, expected):
    monkeypatch.setenv(env_key, "test-not-a-key")
    cfg = copy.deepcopy(SHIPPED)
    cfg["llm"]["provider"] = provider
    assert llm.active_provider_info(cfg)["effective_provider"] == provider
    assert _route(cfg, reason="EOD_EXIT") == _route(cfg, reason="STOP_LOSS") == expected


def test_exit_reason_of_reads_only_the_own_reason_code():
    assert llm.exit_reason_of(_exit_event("TIME_STOP")) == "TIME_STOP"
    # a re-drive whose own reason_code is a time reason
    assert llm.exit_reason_of(_exit_event("EOD_EXIT", reason_codes=["EOD_EXIT", "TIME_STOP"], incident_id="inc1")) == "EOD_EXIT"
    # a re-drive led by a price reason stays a price exit even when a time reason is also listed
    assert llm.exit_reason_of(_exit_event("STOP_LOSS", reason_codes=["STOP_LOSS", "EOD_EXIT"])) == "STOP_LOSS"
    assert llm.exit_reason_of({"payload": "not a dict"}) == ""
    assert llm.exit_reason_of({}) == "" and llm.exit_reason_of(None) == ""


# ------------------------------------------- a failing time-exit model gets ONE retry on the same provider (G1 / G2)

LIMIT = "claude exited 1: You've hit your limit for Opus"


def _fake_providers(monkeypatch, cli: dict, *, deepseek: bool) -> list[tuple[str, str]]:
    """cli: model -> exception to raise (absent = answer). Returns the ordered (provider, model) call log."""
    seen: list[tuple[str, str]] = []
    if deepseek:
        monkeypatch.setenv("DEEPSEEK_API_KEY", "test-not-a-key")

    def fake_cli(system, user, model, timeout):
        seen.append(("claude_cli", model))
        if model in cli:
            raise cli[model]
        return {"text": "{}", "models": [model]}  # like the CLI's modelUsage keys: the model that answered

    def fake_ds(system, user, model, timeout, base_url=None):
        seen.append(("deepseek_api", model))
        return {"text": "{}", "models": [model]}

    monkeypatch.setattr(llm, "call_claude_cli", fake_cli)
    monkeypatch.setattr(llm, "call_deepseek_api", fake_ds)
    return seen


def _time_exit_caller(cfg, reason="EOD_EXIT"):
    """Built exactly as worker.process_event builds it: research model with the reason, retry model without it."""
    return llm.make_caller(cfg, model_override=_route(cfg, reason=reason) or None, retry_model=_route(cfg) or None)


@pytest.mark.parametrize("deepseek", [False, True])
@pytest.mark.parametrize(
    "opus_error",
    [RuntimeError("claude exited 1: model not found: claude-opus-5-5"), subprocess.TimeoutExpired(["claude"], 120)],
)
def test_opus_failure_is_answered_by_sonnet_on_the_same_provider(monkeypatch, caplog, deepseek, opus_error):
    cfg = _cli(monkeypatch)
    seen = _fake_providers(monkeypatch, {OPUS: opus_error}, deepseek=deepseek)
    with caplog.at_level("WARNING", logger="event_desk.llm"):
        reply = _time_exit_caller(cfg)("system prompt text", "user prompt text")
    assert reply["models"] == [SONNET]  # what agent.run_research records as the model that answered
    assert seen == [("claude_cli", OPUS), ("claude_cli", SONNET)]
    assert llm._COOLDOWN_UNTIL == {}
    lines = [r.getMessage() for r in caplog.records if "retrying once" in r.getMessage()]
    assert len(lines) == 1 and OPUS in lines[0] and SONNET in lines[0] and type(opus_error).__name__ in lines[0]
    assert llm.error_text_for_log(opus_error) in lines[0]  # the error's own text, not only its type (2026-12-20)
    assert "prompt text" not in lines[0]


def test_opus_limit_does_not_cool_down_the_provider(monkeypatch):
    cfg = _cli(monkeypatch)
    seen = _fake_providers(monkeypatch, {OPUS: RuntimeError(LIMIT)}, deepseek=True)
    assert _time_exit_caller(cfg, "TIME_STOP")("s", "u")["models"] == [SONNET]
    assert "claude_cli" not in llm._COOLDOWN_UNTIL
    # a following price exit still goes to the provider's Sonnet first, not to the fallback chain
    stop = llm.make_caller(cfg, model_override=_route(cfg, reason="STOP_LOSS"), retry_model=_route(cfg))
    seen.clear()
    assert stop("s", "u")["models"] == [SONNET]
    assert seen == [("claude_cli", SONNET)]


def test_opus_and_sonnet_both_limited_cool_down_and_fall_back_as_before(monkeypatch):
    cfg = _cli(monkeypatch)
    seen = _fake_providers(monkeypatch, {OPUS: RuntimeError(LIMIT), SONNET: RuntimeError("429 rate limit")}, deepseek=True)
    assert _time_exit_caller(cfg)("s", "u")["models"] == ["deepseek-chat"]
    assert seen == [("claude_cli", OPUS), ("claude_cli", SONNET), ("deepseek_api", "deepseek-chat")]
    assert llm._COOLDOWN_UNTIL.get("claude_cli", 0.0) > 0


@pytest.mark.parametrize("opus_error", [RuntimeError("claude exited 1: unknown model"), RuntimeError(LIMIT)])
def test_sonnet_non_limit_error_on_the_retry_propagates(monkeypatch, opus_error):
    cfg = _cli(monkeypatch)
    seen = _fake_providers(monkeypatch, {OPUS: opus_error, SONNET: RuntimeError("claude exited 1: sonnet broke")}, deepseek=True)
    with pytest.raises(RuntimeError, match="sonnet broke"):
        _time_exit_caller(cfg)("s", "u")
    assert seen == [("claude_cli", OPUS), ("claude_cli", SONNET)]
    assert llm._COOLDOWN_UNTIL == {}


@pytest.mark.parametrize(
    "trig, reason, source, model",
    [("POSITION_EXIT", "STOP_LOSS", "exit_monitor", SONNET), ("NEWS", "", "massive_news", HAIKU), ("NEWS", "EOD_EXIT", "massive_news", HAIKU)],
)
def test_other_callers_never_get_the_retry(monkeypatch, trig, reason, source, model):
    cfg = _cli(monkeypatch)
    seen = _fake_providers(monkeypatch, {model: RuntimeError("claude exited 1: boom")}, deepseek=False)
    routed = _route(cfg, trig, reason=reason, source=source)
    caller = llm.make_caller(cfg, model_override=routed, retry_model=_route(cfg, trig, source=source))
    with pytest.raises(RuntimeError, match="boom"):
        caller("s", "u")
    assert seen == [("claude_cli", model)]


@pytest.mark.parametrize("variant", ["same_model", "empty_key", "global_override"])
def test_no_retry_when_the_time_exit_model_is_not_different(monkeypatch, variant):
    cfg = _cli(monkeypatch)
    if variant == "same_model":
        cfg["llm"]["time_exit_model"] = SONNET
    elif variant == "empty_key":
        cfg["llm"]["time_exit_model"] = ""
    else:
        cfg["llm"]["model"] = "pinned-model"
    first = _route(cfg, reason="EOD_EXIT")
    seen = _fake_providers(monkeypatch, {first: RuntimeError("claude exited 1: boom")}, deepseek=False)
    with pytest.raises(RuntimeError, match="boom"):
        _time_exit_caller(cfg)("s", "u")
    assert seen == [("claude_cli", first)]
    if variant == "global_override":  # even when a caller passes a different retry model, the override wins
        seen.clear()
        with pytest.raises(RuntimeError, match="boom"):
            llm.make_caller(cfg, model_override=first, retry_model=SONNET)("s", "u")
        assert seen == [("claude_cli", first)]


# ------------------------------------------------------------- wiring: worker and backfill pass the event's reason


class _Stop(Exception):
    pass


def _worker_capture(tmp_path, monkeypatch, cfg, event):
    built: list[str | None] = []
    failovers: list = []
    retries: list[str | None] = []
    review_models: list[str | None] = []
    seen: dict = {}

    def fake_make_caller(_cfg, *, model_override=None, clock=None, retry_model=None, failover_classes=None):
        built.append(model_override)
        failovers.append(failover_classes)
        retries.append(retry_model)
        return lambda s, u: {"text": "{}", "models": []}

    def fake_review(_cfg, *, model_override=None, timeout_seconds=None):
        review_models.append(model_override)
        return lambda s, u: {"text": "{}", "models": []}

    def fake_run_research(**kw):
        seen.update(kw)
        if kw.get("review_caller_factory") is not None:
            kw["review_caller_factory"](30)
        raise _Stop()

    st = store_mod.DeskStore(tmp_path / "desk.db")
    monkeypatch.setattr(llm, "make_caller", fake_make_caller)
    monkeypatch.setattr(risk_review, "make_review_caller", fake_review)
    monkeypatch.setattr(agent, "run_research", fake_run_research)
    monkeypatch.setattr(worker.DeskWorker, "refresh_holdings_snapshot", lambda self, **k: {"positions": []})
    w = worker.DeskWorker(cfg=cfg, store=st, market_data=MarketDataService(store=st), llm_caller=None)
    built.clear()  # the default caller built in __init__ (no override)
    retries.clear()
    failovers.clear()
    try:
        with pytest.raises(_Stop):
            w.process_event(event)
    finally:
        st.close()
    return built, review_models, retries, failovers


@pytest.mark.parametrize(
    "event, research_model",
    [
        (_exit_event("EOD_EXIT"), OPUS),
        (_exit_event("TIME_STOP", reason_codes=["TIME_STOP"], incident_id="inc1"), OPUS),  # re-drive
        (_exit_event("STOP_LOSS"), SONNET),
        (_exit_event("TAKE_PROFIT", reason_codes=["TAKE_PROFIT", "EOD_EXIT"]), SONNET),
    ],
)
def test_worker_routes_the_event_reason_and_keeps_the_review_off_opus(tmp_path, monkeypatch, event, research_model):
    cfg = _cli(monkeypatch)
    built, review_models, retries, failovers = _worker_capture(tmp_path, monkeypatch, cfg, event)
    assert built == [research_model]
    assert failovers == [llm.RESEARCH_FAILOVER]  # the research caller is the failover chain; the reviewer below is not
    assert retries == [SONNET]  # the routing without the time-exit key; make_caller adds no retry when it is equal
    assert review_models == [SONNET]  # the BUY risk review keeps the model it had at HEAD


def test_backfill_research_routes_time_exit_to_opus_and_review_off_opus(tmp_path, monkeypatch):
    cfg = _cli(monkeypatch)
    seen: dict = {}

    def fake_run_research(**kw):
        seen.update(kw)
        raise _Stop()

    monkeypatch.setattr(agent, "run_research", fake_run_research)
    factory_models: list[str] = []

    retry_models: list[str | None] = []

    def caller_factory(model, retry_model=None):
        factory_models.append(model)
        retry_models.append(retry_model)
        return lambda s, u: {"text": "{}", "models": []}

    runner = backfill._Backfill.__new__(backfill._Backfill)
    runner.cfg, runner.oid, runner.caller_factory, runner.store = cfg, "out_x", caller_factory, None
    monkeypatch.setattr(backfill, "_event", lambda oid, trig, pos: _exit_event(trig.reason))
    runner._research_md = lambda at: None
    trig = type("T", (), {"reason": "EOD_EXIT", "symbol": "SOXL", "trigger_utc": dt.datetime(2026, 12, 18, 20, 40, tzinfo=dt.UTC)})()
    runner._research(trig, None, {}, None)
    assert factory_models == [OPUS] and retry_models == [SONNET]
    seen["review_caller_factory"](30)
    assert factory_models == [OPUS, SONNET]

    factory_models.clear()
    retry_models.clear()
    seen.clear()
    trig.reason = "STOP_LOSS"
    runner._research(trig, None, {}, None)
    assert factory_models == [SONNET] and retry_models == [None] and seen["review_caller_factory"] is None  # HEAD: the review reuses the caller
