"""Downtime backfill research asks the AI the question the live desk would have asked at a missed exit trigger.

Plain replay research differs from live in three ways (LOG_ONLY prompt wording, no exit plan in the preload, no quote);
a BackfillContext undoes exactly those three, only when is_replay=True, and research never creates an order.
Offline: DeskStore on tmp_path, daily_bars_override, cached bars, a scripted caller; no network, no IBKR, no executor.
"""

from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal

import pytest

from event_desk import agent, analytics, settings
from event_desk import store as store_mod
from event_desk.backfill_types import BACKFILL_QUOTE_SOURCE, BackfillContext
from event_desk.data import Bar
from event_desk.market_data import MarketDataService, Quote

UTC = dt.timezone.utc
D = Decimal
TRIGGER = dt.datetime(2026, 12, 15, 20, 45, tzinfo=UTC)  # 15:45 New York, an EOD_EXIT moment
D_PREV = dt.date(2026, 12, 14)
HOLDINGS = {
    "source": "ibkr_paper",
    "taken_utc": TRIGGER.isoformat(timespec="seconds"),
    "values": {"NetLiquidation": "100000", "AvailableFunds": "30000"},
    "positions": [{"symbol": "FAZ", "quantity": "100", "avg_cost": "41.00"}],
}
FAZ_PLAN = {
    "symbol": "FAZ",
    "avg_cost": "41.00",
    "stop_pct": 5.0,
    "stop_source": "decision",
    "take_profit_pct": 8.0,
    "stop_level": "38.95",
    "peak_price": "41.50",
    "trailing_stop_level": "39.43",
    "take_profit_level": "44.28",
    "entry_utc": "2026-12-11T15:41:06+00:00",
    "entry_research_id": "res_entry",
    "entry_playbook": "NEWS_MOMENTUM",
    "holding_days": 3,
    "trading_days_held": 2,
    "time_stop_due": False,
    "last_planned_day": "2026-12-15",
    "exit_by_utc": "2026-12-15T20:45:00+00:00",
    "mark_price": "39.99",
    "mark_source": "backfill_5m_bar",
    "unrealized_pct": "-2.46",
    "unused_field": None,
}
EVENT = {
    "event_id": "ev_bf_out1_FAZ_EOD_EXIT_2026-12-15",
    "event_type": "POSITION_EXIT",
    "source": store_mod.BACKFILL_TRIGGER_SOURCE,
    "market_session": "RTH",
    "published_utc": None,
    "received_utc": TRIGGER.isoformat(timespec="seconds"),
    "symbols": ["FAZ"],
    "headline": "FAZ EOD_EXIT",
    "payload": {"reason_code": "EOD_EXIT", "mark_price": "39.99", "mark_source": "backfill_5m_bar"},
}
QUOTE_REPLY = '{"tool": "get_quote", "args": {"symbol": "FAZ"}, "why": "check the bid before selling"}'
SELL_REPLY = json.dumps(
    {
        "final": {
            "outcome": "OK",
            "market_view": "last planned day; exit as planned",
            "decisions": [
                {
                    "symbol": "FAZ",
                    "action": "SELL",
                    "size_pct": 0,
                    "holding_days": 0,
                    "stop_pct": 0,
                    "conviction": 0.7,
                    "evidence": ["get_quote"],
                    "rationale": "time stop on the last planned day",
                }
            ],
            "no_trade_reason": None,
        }
    }
)


def _history(n: int = 80) -> list[Bar]:
    days: list[dt.date] = []
    d = D_PREV
    while len(days) < n:
        if d.weekday() < 5:
            days.append(d)
        d -= dt.timedelta(days=1)
    return [Bar(day, D(40 + i % 3), D(41 + i % 3), D(39 + i % 3), D(40 + i % 3), D(100000)) for i, day in enumerate(reversed(days))]


class _Caller:
    """Scripted model: records (system, user) of every call and replies get_quote, then SELL FAZ."""

    def __init__(self, replies: list[str] | None = None):
        self.replies = iter(replies or [QUOTE_REPLY, SELL_REPLY])
        self.calls: list[tuple[str, str]] = []

    def __call__(self, system: str, user: str) -> dict:
        self.calls.append((system, user))
        return {"text": next(self.replies), "models": ["test-model"]}


def _bar_quote(sym: str, *, at: dt.datetime = TRIGGER, source: str = BACKFILL_QUOTE_SOURCE) -> Quote:
    """What the orchestrator's quote_fn returns: the last closed 5m bar's close as bid = ask = last, not delayed."""
    c = D("39.99")
    return Quote(symbol=sym, bid=c, ask=c, last=c, quote_utc=at, source=source, is_delayed=False, available=True)


def _ctx(**kw) -> BackfillContext:
    return BackfillContext(exit_plans=kw.get("exit_plans", {"FAZ": dict(FAZ_PLAN)}), quote_fn=kw.get("quote_fn", _bar_quote))


def _cfg(mode: str = "paper_submit") -> dict:
    cfg = settings.load()
    cfg["execution"]["mode"] = mode
    cfg["llm"]["risk_review"] = {"enabled": False}  # the scripted caller answers research only
    return cfg


def _boom(*a):
    raise AssertionError("a live fetcher was called in backfill research")


@pytest.fixture
def env(tmp_path):
    analytics.clear_cache()
    store = store_mod.DeskStore(tmp_path / "desk.db")
    cfg = _cfg()
    md = MarketDataService(
        store=store,
        daily_bars_override={e.symbol: _history() for e in cfg["etfs"]},
        quote_fetcher=_boom,
        intraday_fetcher=_boom,
        timeframe_fetcher=_boom,
        fallback_timeframe_fetcher=_boom,
        fallback_quote_fetcher=_boom,
        fallback_intraday_fetcher=_boom,
    )
    yield store, md, cfg
    store.close()


def _research(store, md, cfg, *, backfill, caller=None, is_replay=True) -> tuple[dict, _Caller]:
    caller = caller or _Caller()
    res = agent.run_research(
        event=dict(EVENT),
        store=store,
        market_data=md,
        holdings_snapshot=HOLDINGS,
        cfg=cfg,
        caller=caller,
        clock=lambda: TRIGGER,
        is_replay=is_replay,
        backfill=backfill,
    )
    return res, caller


def _preload(user_prompt: str) -> dict:
    marker = "Preloaded PIT context (already fetched, no need to re-query unless checking another symbol): "
    line = next(x for x in user_prompt.splitlines() if x.startswith(marker))
    return json.loads(line[len(marker) :])


def _quote_tool_result(store, res: dict) -> dict:
    tcs = store.get_research_detail(res["research_id"])["tool_calls"]
    assert [t["tool_name"] for t in tcs] == ["get_quote"]
    return tcs[0]["result_snapshot"]


def _timeout(cfg) -> int:
    return int(cfg["worker"].get("research_timeout_seconds", cfg["llm"].get("timeout_seconds", 120)))


def test_backfill_prompt_uses_paper_wording(env):
    store, md, cfg = env
    _, caller = _research(store, md, cfg, backfill=_ctx())
    live = agent.event_system_prompt(int(cfg["llm"]["max_position_pct"]), int(cfg["llm"]["max_steps"]), "PAPER_SUBMIT", _timeout(cfg))
    assert caller.calls and all(system == live for system, _ in caller.calls)


def test_backfill_prompt_follows_the_live_mode_in_log_only(tmp_path):
    """The live desk in log_only mode asks with the LOG_ONLY wording; the backfill asks the same."""
    cfg = _cfg("log_only")
    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        md = MarketDataService(store=store, daily_bars_override={e.symbol: _history() for e in cfg["etfs"]})
        _, caller = _research(store, md, cfg, backfill=_ctx())
    log_only = agent.event_system_prompt(int(cfg["llm"]["max_position_pct"]), int(cfg["llm"]["max_steps"]), "LOG_ONLY", _timeout(cfg))
    assert caller.calls[0][0] == log_only


def test_backfill_preload_has_exit_plan(env):
    store, md, cfg = env
    _, caller = _research(store, md, cfg, backfill=_ctx())
    faz = next(p for p in _preload(caller.calls[0][1])["holdings"]["positions"] if p["symbol"] == "FAZ")
    assert faz["stop_level"] == "38.95"
    # same merge as the live path: every plan field except symbol and None values
    want = {k: v for k, v in FAZ_PLAN.items() if k != "symbol" and v is not None}
    assert {k: faz[k] for k in want} == want
    assert "unused_field" not in faz and faz["quantity"] == "100"


def test_backfill_preload_without_a_plan_for_the_symbol(env):
    store, md, cfg = env
    _, caller = _research(store, md, cfg, backfill=_ctx(exit_plans={}))
    faz = _preload(caller.calls[0][1])["holdings"]["positions"][0]
    assert faz == {"symbol": "FAZ", "quantity": "100", "avg_cost": "41.00"}


def test_backfill_quote_tool(env):
    store, md, cfg = env
    res, caller = _research(store, md, cfg, backfill=_ctx())
    q = _quote_tool_result(store, res)
    assert q["source"] == "backfill_bar" and q["bid"] == "39.99" and q["ask"] == "39.99" and q["last"] == "39.99"
    assert q["available"] is True and q["is_delayed"] is False
    live_shape = Quote("FAZ", D("1"), D("1.01"), D("1"), TRIGGER, "ibkr_paper", False, True).to_dict()
    assert set(q) == set(live_shape)  # serialized exactly like a live quote
    assert '"source": "backfill_bar"' in caller.calls[1][1]  # and the model saw it
    assert [d["action"] for d in res["decisions"] if d["symbol"] == "FAZ"] == ["SELL"]


@pytest.mark.parametrize(
    "quote_fn",
    [
        lambda s: None,
        lambda s: _bar_quote(s, at=TRIGGER + dt.timedelta(minutes=5)),  # stamped after the trigger
        lambda s: _bar_quote(s, source="ibkr_paper"),
        lambda s: {"bid": "39.99"},
    ],
    ids=["none", "after_trigger", "wrong_source", "not_a_quote"],
)
def test_backfill_quote_refused_falls_back_to_unavailable(env, quote_fn):
    store, md, cfg = env
    res, _ = _research(store, md, cfg, backfill=_ctx(quote_fn=quote_fn))
    q = _quote_tool_result(store, res)
    assert q["available"] is False and q["source"] == "replay" and q["bid"] is None


def test_backfill_quote_fn_error_falls_back_to_unavailable(env):
    store, md, cfg = env

    def bad(sym):
        raise RuntimeError("no bar")

    res, _ = _research(store, md, cfg, backfill=_ctx(quote_fn=bad))
    q = _quote_tool_result(store, res)
    assert q["available"] is False and q["source"] == "replay"


def test_backfill_none_unchanged(env):
    store, md, cfg = env
    res, caller = _research(store, md, cfg, backfill=None)
    log_only = agent.event_system_prompt(int(cfg["llm"]["max_position_pct"]), int(cfg["llm"]["max_steps"]), "LOG_ONLY", _timeout(cfg))
    assert caller.calls[0][0] == log_only
    q = _quote_tool_result(store, res)
    assert q["available"] is False and q["source"] == "replay"
    faz = _preload(caller.calls[0][1])["holdings"]["positions"][0]
    assert faz == {"symbol": "FAZ", "quantity": "100", "avg_cost": "41.00"}  # no exit plan in plain replay


def test_backfill_ignored_outside_replay(env, monkeypatch):
    """`backfill` is honoured only with is_replay=True: a live run with it is exactly a live run without it."""
    store, md, cfg = env
    live_q = Quote("FAZ", D("40.10"), D("40.12"), D("40.11"), TRIGGER, "ibkr_paper", False, True)
    md.quote_fetcher = lambda s: live_q
    calls: list = []
    monkeypatch.setattr(agent.exits, "position_plan", lambda **k: calls.append(k["symbol"]) or {"symbol": k["symbol"], "stop_level": "1.00"})
    res, caller = _research(store, md, cfg, backfill=_ctx(), is_replay=False)
    q = _quote_tool_result(store, res)
    assert q["source"] == "ibkr_paper" and q["bid"] == "40.10"
    assert calls == ["FAZ"]  # the live exit plan, not the backfill one
    faz = _preload(caller.calls[0][1])["holdings"]["positions"][0]
    assert faz["stop_level"] == "1.00"


def test_backfill_research_row_is_replay(env):
    store, md, cfg = env
    res, _ = _research(store, md, cfg, backfill=_ctx())
    row = store._conn.execute("SELECT is_replay, trigger_source, status FROM research_runs WHERE research_id = ?", (res["research_id"],)).fetchone()
    assert (row["is_replay"], row["trigger_source"], row["status"]) == (1, store_mod.BACKFILL_TRIGGER_SOURCE, "OK")
    assert store._conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 0
    assert store._conn.execute("SELECT COUNT(*) FROM risk_checks").fetchone()[0] == 0
    assert store._conn.execute("SELECT COUNT(*) FROM events WHERE status = 'PENDING'").fetchone()[0] == 0


def test_backfill_run_that_crashes_is_marked_failed(env, monkeypatch):
    """Stale-run recovery skips backfill runs, so a crashed one must not stay RUNNING: run_research finalises it."""
    store, md, cfg = env

    def boom(**kw):
        raise RuntimeError("preload exploded")

    monkeypatch.setattr(agent, "_build_preloaded_context", boom)
    with pytest.raises(RuntimeError, match="preload exploded"):
        _research(store, md, cfg, backfill=_ctx())
    rows = store._conn.execute("SELECT status, trigger_source FROM research_runs").fetchall()
    assert [(r["status"], r["trigger_source"]) for r in rows] == [("FAILED", store_mod.BACKFILL_TRIGGER_SOURCE)]
