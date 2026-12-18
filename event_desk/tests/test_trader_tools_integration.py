"""The trader / broker / risk-manager tools are wired into agent.py: preload, tool dispatch and tool-log summaries.

Offline: synthetic bars, fake quotes, monkeypatched options/calendar fetchers; no network, no IBKR.
"""

from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal

import pytest

from event_desk import agent, data, macro_calendar, market_intel, settings
from event_desk import store as store_mod
from event_desk.data import Bar
from event_desk.data_freshness import Freshness
from event_desk.market_data import MarketDataService, Quote

UTC = dt.timezone.utc
NOW = dt.datetime(2026, 12, 8, 19, 0, tzinfo=UTC)  # 14:00 New York, 2h before the close
HOLDINGS = {"source": "ibkr_paper", "values": {"NetLiquidation": "100000"}, "positions": []}


def _bars(n: int = 80) -> list[Bar]:
    out: list[Bar] = []
    d = dt.date(2026, 8, 3)
    i = 0
    while len(out) < n:
        if d.weekday() < 5:
            p = Decimal("50.00") + Decimal(i % 5)  # some variance so correlations and vol exist
            out.append(Bar(d, p, p + Decimal("1.00"), p - Decimal("1.00"), p, Decimal("100000")))
            i += 1
        d += dt.timedelta(days=1)
    return out


def _md(store, prices: dict[str, str] | None = None) -> MarketDataService:
    cfg = settings.load()
    prices = prices or {}

    def fetch(sym: str) -> Quote:
        px = Decimal(prices.get(sym, "50.00"))
        return Quote(sym, px - Decimal("0.01"), px + Decimal("0.01"), px, NOW, "ibkr_paper", False, True, freshness=Freshness.LIVE)

    return MarketDataService(store=store, daily_bars_override={e.symbol: _bars() for e in cfg["etfs"]}, quote_fetcher=fetch)


def _tool(name: str, args: dict, md, store, cfg=None, is_replay: bool = False):
    return agent._run_event_tool(
        name=name,
        args=args,
        research_id="res_t",
        as_of_utc=NOW,
        started_utc=NOW,
        holdings_for_model=HOLDINGS,
        market_data=md,
        store=store,
        cfg=cfg or settings.load(),
        is_replay=is_replay,
    )


def test_preload_carries_compact_portfolio_risk(tmp_path):
    cfg = settings.load()
    with store_mod.DeskStore(tmp_path / "t.db") as store:
        ev = {"event_id": "ev_pr", "event_type": "NEWS", "symbols": ["SOXL", "SOXS"], "received_utc": NOW.isoformat(), "payload": {}}
        pre = agent._build_preloaded_context(
            event=ev, as_of_utc=NOW, holdings_for_model=HOLDINGS, market_data=_md(store), store=store, cfg=cfg, is_replay=True
        )
    pr = pre["portfolio_risk"]
    assert pr["available"] is True
    assert {c["symbol"] for c in pr["candidate_room"]} == {"SOXL", "SOXS"}
    assert "stress_note" not in pr


def test_get_portfolio_risk_tool_drops_unknown_candidates(tmp_path):
    with store_mod.DeskStore(tmp_path / "t.db") as store:
        res = _tool("get_portfolio_risk", {"candidates": ["UPRO", "NOPE", "T" + "Q" * 3]}, _md(store), store)
    assert res["available"] is True
    assert [c["symbol"] for c in res["candidate_room"]] == ["UPRO"]
    assert agent._summarize_tool_result("get_portfolio_risk", res)


def test_get_implied_move_uses_the_etf_leverage_and_next_event(tmp_path, monkeypatch):
    opt = {
        "available": True,
        "symbol": "UPRO",
        "underlying": "SPY",
        "spot": 600.0,
        "hv20_pct": 15.0,
        "term": [{"expiration": "2026-12-11", "dte_days": 3, "atm_iv_pct": 20.0}, {"expiration": "2026-12-18", "dte_days": 10, "atm_iv_pct": 18.0}],
    }
    monkeypatch.setattr(market_intel, "fetch_options_sentiment", lambda *a, **k: opt)
    monkeypatch.setattr(macro_calendar, "upcoming_events", lambda *a, **k: {"events": []})
    with store_mod.DeskStore(tmp_path / "t.db") as store:
        res = _tool("get_implied_move", {"symbol": "UPRO"}, _md(store), store)
        assert res["available"] is True and res["underlying"] == "SPY"
        assert res["leverage"] == 3
        assert res["etf_1sigma_abs_pct"] == pytest.approx(3 * res["underlying_1sigma_pct"], abs=0.02)
        assert agent._summarize_tool_result("get_implied_move", res)
        monkeypatch.setattr(market_intel, "fetch_options_sentiment", lambda *a, **k: {"available": False, "reason": "no chain"})
        assert _tool("get_implied_move", {"symbol": "UPRO"}, _md(store), store) == {"available": False, "symbol": "UPRO", "reason": "no chain"}
        with pytest.raises(ValueError):
            _tool("get_implied_move", {"symbol": "NOPE"}, _md(store), store)


def test_get_rebalance_flow_uses_override_aum_and_never_fetches_by_default(tmp_path, monkeypatch):
    def no_network(*_a, **_k):
        raise AssertionError("Massive must not be constructed when fetch_aum is off")

    monkeypatch.setattr(data, "Massive", no_network)
    cfg = settings.load()
    cfg["rebalance_flow"] = {"enabled": True, "fetch_aum": False, "aum_usd_override": {"UPRO": 1e9, "SPXU": 5e8}}
    prior = float(_bars()[-1].c)
    prices = {"UPRO": f"{prior * 1.03:.2f}", "SPXU": f"{prior * 0.97:.2f}"}  # underlying about +1% today
    with store_mod.DeskStore(tmp_path / "t.db") as store:
        res = _tool("get_rebalance_flow", {"theme_or_symbol": "UPRO"}, _md(store, prices), store, cfg=cfg)
    theme = next(iter(res["themes"].values()))
    assert res["available"] is True and res["estimate"] is True
    assert theme["direction"] == "BUY"  # bull and inverse funds both buy the underlying on an up day
    assert theme["funds_missing"] == []
    rows = {f["symbol"]: f for f in theme["funds"]}  # real desk.toml: SPXU is side = "SHORT"
    assert rows["SPXU"]["leverage"] == -3 and rows["SPXU"]["multiplier"] == 12
    assert rows["UPRO"]["flow_usd_m"] == pytest.approx(60.0, abs=0.5)  # 1e9 x (9 - 3) x 1%
    assert rows["SPXU"]["flow_usd_m"] == pytest.approx(60.0, abs=0.5)  # 5e8 x (9 + 3) x 1%, same direction
    assert theme["total_flow_usd_m"] == pytest.approx(120.0, abs=1.0)
    assert agent._summarize_tool_result("get_rebalance_flow", res)


def test_prompt_mentions_the_new_tools():
    prompt = agent.event_system_prompt(max_pct=10, max_steps=6, execution="PAPER_SUBMIT", timeout_s=300)
    for tool in ("get_portfolio_risk", "get_implied_move", "get_rebalance_flow"):
        assert tool in prompt


# --------------------------------------------------------------- pre-trade risk review inside the worker pipeline


def _worker_with_reviewer(tmp_path, review_reply):
    """DeskWorker with a fake executor; the injected caller answers research with a grounded BUY and the reviewer with
    `review_reply` (a JSON string, or an Exception instance to raise)."""
    import json

    from event_desk import risk_review, worker
    from event_desk.tests.test_system_updates import _bars as su_bars

    tmp_path.mkdir(parents=True, exist_ok=True)
    cfg = settings.load()
    cfg["macro"]["enabled"] = False
    cfg["execution"]["mode"] = "paper_submit"
    cfg["execution"]["paper_account"] = "DU1234567"
    cfg["llm"]["require_tool_before_trade"] = False
    cfg["llm"]["risk_review"] = {"enabled": True, "fail_closed": True}
    now = dt.datetime(2026, 12, 8, 15, 0, tzinfo=UTC)
    store = store_mod.DeskStore(tmp_path / "rr.db")
    md = MarketDataService(
        store=store,
        daily_bars_override={e.symbol: su_bars() for e in cfg["etfs"]},
        quote_fetcher=lambda sym: Quote(
            sym, Decimal("50.00"), Decimal("50.02"), Decimal("50.01"), now, "ibkr_paper", False, True, freshness=Freshness.LIVE
        ),
    )
    submitted: list[dict] = []
    review_calls: list[str] = []

    class _Exec:
        def fetch_snapshot(self, probe_writable: bool = False):
            return {
                "source": "ibkr_paper", "account": "DU****567", "account_exact": "DU1234567", "port": 4002,
                "taken_utc": now.isoformat(timespec="seconds"), "connection_status": "CONNECTED", "readonly_only": False,
                "values": {"NetLiquidation": "100000", "AvailableFunds": "50000", "TotalCashValue": "50000"},
                "currency_info": {"base_currency": "USD", "fx_base_per_usd": "1", "native_values": {}},
                "positions": [], "open_orders": [],
            }  # fmt: skip

        def submit_order(self, intent, _store):
            rec = intent.to_record()
            submitted.append(rec)
            return {**rec, "status": "Submitted", "sent_utc": now.isoformat(timespec="seconds")}

    buy = {"symbol": "SOXL", "action": "BUY", "size_pct": 10, "holding_days": 1, "stop_pct": 5, "conviction": 0.7, "evidence": ["ev_rr_1"]}

    def fake_llm(system: str, user: str) -> dict:
        if system == risk_review.REVIEW_SYSTEM_PROMPT:
            review_calls.append(user)
            if isinstance(review_reply, Exception):
                raise review_reply
            return {"text": review_reply, "models": ["reviewer"]}
        return {"text": json.dumps({"final": {"outcome": "OK", "market_view": "v", "decisions": [buy]}}), "models": ["research"]}

    w = worker.DeskWorker(
        cfg=cfg, store=store, market_data=md, executor=_Exec(), llm_caller=fake_llm, clock=lambda: now,
        kill_switch_path=tmp_path / "STOP_ORDERS", baseline_path=tmp_path / "baseline.json",
    )  # fmt: skip
    ev = {
        "event_id": "ev_rr_1", "event_type": "NEWS", "source": "cnbc_top", "market_session": "RTH",
        "published_utc": now.isoformat(timespec="seconds"), "received_utc": now.isoformat(timespec="seconds"),
        "symbols": ["SOXL"], "headline": "Chip demand", "payload": {},
    }  # fmt: skip
    return w, store, ev, submitted, review_calls


def test_worker_buy_is_submitted_only_after_reviewer_approves(tmp_path):
    import json

    w, store, ev, submitted, review_calls = _worker_with_reviewer(
        tmp_path, json.dumps({"reviews": [{"symbol": "SOXL", "verdict": "APPROVE", "reason": "fine"}]})
    )
    res = w.process_event(ev, no_submit=False)
    store.close()
    assert len(review_calls) == 1 and "SOXL" in review_calls[0]
    assert len(res["orders"]) == 1 and len(submitted) == 1


def test_worker_reviewer_veto_or_failure_sends_no_order(tmp_path):
    import json

    veto = json.dumps({"reviews": [{"symbol": "SOXL", "verdict": "VETO", "reason": "cluster already at cap"}]})
    for i, reply in enumerate((veto, RuntimeError("reviewer timed out"), "not json")):
        w, store, ev, submitted, review_calls = _worker_with_reviewer(tmp_path / str(i), reply)
        res = w.process_event(ev, no_submit=False)
        detail = store.get_research_detail(res["research"]["research_id"]) if isinstance(res.get("research"), dict) else None
        store.close()
        assert len(review_calls) == 1, reply
        assert res["orders"] == [] and submitted == [], reply
        if detail:
            assert detail["decisions"][0]["action"] == "HOLD"
            assert "risk review" in detail["decisions"][0].get("blocked_reason", "")


# --------------------------------------------------------------- liquidity / ETF NAV tools


def test_get_liquidity_tool_reports_spread_adv_and_order_size(tmp_path):
    with store_mod.DeskStore(tmp_path / "t.db") as store:
        res = _tool("get_liquidity", {"symbol": "SOXL", "proposed_notional": 30000}, _md(store), store)
        assert res["available"] is True and res["session"] == "RTH"
        assert res["spread_bps"] is not None and res["adv20_usd"] and res["pct_of_adv"] is not None
        assert agent._summarize_tool_result("get_liquidity", res).startswith("SOXL")
        with pytest.raises(ValueError):
            _tool("get_liquidity", {"symbol": "NOPE"}, _md(store), store)


def test_get_etf_nav_tool_uses_the_executor_nav_fetcher_and_is_off_in_replay(tmp_path):
    calls: list[str] = []

    def nav_fetcher(sym: str) -> dict:
        calls.append(sym)
        return {
            "symbol": sym, "available": True, "nav_last": "50.00", "nav_bid": None, "nav_ask": None, "nav_close": "49.00",
            "nav_prior_close": "48.50", "bid": "50.49", "ask": "50.51", "is_delayed": False,
            "nav_utc": NOW.isoformat(timespec="seconds"), "source": "ibkr_paper", "reason": None,
        }  # fmt: skip

    with store_mod.DeskStore(tmp_path / "t.db") as store:
        md = _md(store)
        md.nav_fetcher = nav_fetcher
        res = _tool("get_etf_nav", {"symbol": "UGL"}, md, store)
        assert calls == ["UGL"]
        assert res["premium_bps"] == pytest.approx(100.0, abs=0.5) and res["sign"] == "premium"
        assert "premium" in agent._summarize_tool_result("get_etf_nav", res)
        replay = _tool("get_etf_nav", {"symbol": "UGL"}, md, store, is_replay=True)
        assert replay["available"] is False and calls == ["UGL"]
        md.nav_fetcher = None
        assert _tool("get_etf_nav", {"symbol": "UGL"}, md, store)["available"] is False


def test_liquidity_flags_and_review_verdicts_do_not_ground_a_buy():
    from event_desk import llm

    for word in ("THIN_TOUCH", "WIDE_SPREAD", "LARGE_VS_ADV", "NO_LIVE_QUOTE", "APPROVE"):
        clean = {"outcome": "OK", "decisions": [{"symbol": "SOXL", "action": "BUY", "size_pct": 5, "evidence": [word]}]}
        out, errs = llm.ground_buy_evidence(
            clean, data_texts=['{"flags": ["' + word + '"], "verdict": "' + word + '"}'], called_tools=set(), universe={"SOXL"}
        )
        assert out["decisions"][0]["action"] == "HOLD", word
        assert errs


def test_risk_review_step_fails_closed_when_the_review_itself_crashes(monkeypatch):
    from event_desk import risk_review

    real = risk_review.run_risk_review

    def boom_then_real(caller, clean, *, context, cfg):
        if caller is not None:
            raise TypeError("odd context")
        return real(caller, clean, context=context, cfg=cfg)

    monkeypatch.setattr(risk_review, "run_risk_review", boom_then_real)
    clean = {"outcome": "OK", "decisions": [{"symbol": "SOXL", "action": "BUY", "size_pct": 5, "evidence": ["ev_1"]}]}
    cfg = settings.load()
    cfg["llm"]["risk_review"] = {"enabled": True, "fail_closed": True}
    out, errs, _ = agent._risk_review_step(
        clean, caller=lambda s, u: {"text": "{}", "models": []}, review_caller_factory=None, cfg=cfg, context={},
        elapsed_s=10.0, stale_cutoff_s=300,
    )  # fmt: skip
    assert out["decisions"][0]["action"] == "HOLD"
    assert any("crashed" in e for e in errs)
    late, late_errs, _ = agent._risk_review_step(
        clean, caller=lambda s, u: {"text": "{}", "models": []}, review_caller_factory=None, cfg=cfg, context={},
        elapsed_s=235.0, stale_cutoff_s=300,
    )  # fmt: skip
    assert late["decisions"][0]["action"] == "HOLD" and any("stale-run cutoff" in e for e in late_errs)


def test_unavailable_tool_results_do_not_ground_a_buy():
    from event_desk import llm

    buy = {"outcome": "OK", "decisions": [{"symbol": "UPRO", "action": "BUY", "size_pct": 5, "evidence": ["get_rebalance_flow"]}]}
    unavailable = ['[tool get_rebalance_flow result, step 1] {"available": false, "reason": "no AUM"}']
    texts, called = agent._grounding_sources({"event_id": "x"}, "", unavailable)
    assert called == set()
    out, _ = llm.ground_buy_evidence(buy, data_texts=texts, called_tools=called, universe={"UPRO"})
    assert out["decisions"][0]["action"] == "HOLD"
    ok = ['[tool get_rebalance_flow result, step 1] {"available": true, "themes": {}}']
    texts, called = agent._grounding_sources({"event_id": "x"}, "", ok)
    assert called == {"get_rebalance_flow"}
    assert agent._is_error_result('{"error": "unknown tool"}') and not agent._is_error_result('{"available": true, "x": 1}')
    for label in ("single_expiry", "ibkr_paper"):
        assert llm.known_ids(['{"flags": ["' + label + '"]}'], {"UPRO"}) == set(), label


def test_worker_builds_the_real_review_caller_with_a_bounded_timeout(tmp_path, monkeypatch):
    """No injected caller: the worker routes a model, builds the research caller with llm.make_caller and the reviewer
    with risk_review.make_review_caller(timeout <= [llm.risk_review].timeout_seconds)."""
    import json

    from event_desk import llm, risk_review

    w, store, ev, submitted, review_calls = _worker_with_reviewer(
        tmp_path, json.dumps({"reviews": [{"symbol": "SOXL", "verdict": "REDUCE", "size_pct": 4, "reason": "smaller"}]})
    )
    fake = w.llm_caller
    store.close()
    built: list[dict] = []
    monkeypatch.setattr(llm, "make_caller", lambda cfg, model_override=None, **_kw: fake)

    def fake_review_caller(cfg, *, model_override=None, timeout_seconds=None):
        built.append({"model": model_override, "timeout": timeout_seconds})
        return fake

    monkeypatch.setattr(risk_review, "make_review_caller", fake_review_caller)
    w2, store2, ev2, submitted2, review_calls2 = _worker_with_reviewer(tmp_path / "prod", None)
    w2.llm_caller = w2._default_caller = fake  # what DeskWorker(llm_caller=None) sets up, with the fake make_caller
    res = w2.process_event(ev2, no_submit=False)
    detail = store2.get_research_detail(res["research"]["research_id"])
    store2.close()
    assert len(built) == 1 and 10 <= built[0]["timeout"] <= 45
    assert detail["decisions"][0]["action"] == "BUY" and float(detail["decisions"][0]["size_pct"]) == 4
    assert len(submitted2) == 1


# --------------------------------------------------------------- fixes from the independent review of 2e6dedd


def _pos(sym: str, mv: str) -> dict:
    return {"symbol": sym, "quantity": "100", "market_value": mv}


def test_portfolio_risk_uses_desk_toml_short_side_for_inverse_funds():
    from event_desk import portfolio_risk

    cfg = settings.load()
    bars = {s: _bars() for s in ("SOXS", "UPRO", "SPXU")}
    short = portfolio_risk.portfolio_risk(
        {"values": {"NetLiquidation": "100000"}, "positions": [_pos("SOXS", "10000")]}, cfg["etfs"], bars, [], cfg
    )
    p = short["positions"][0]
    assert p["eff_pct"] < 0  # 10% of a 3x inverse fund is -30% effective, not +30%
    assert short["stress"]["-3"] > 0 and short["stress"]["+3"] < 0
    hedge = portfolio_risk.portfolio_risk(
        {"values": {"NetLiquidation": "100000"}, "positions": [_pos("UPRO", "10000"), _pos("SPXU", "10000")]},
        cfg["etfs"],
        bars,
        [],
        cfg,
    )
    sp = next(t for t in hedge["by_theme"] if t["theme"] == "S&P 500")
    assert sp["net_eff_pct"] == pytest.approx(0, abs=0.5)
    assert hedge["stress"]["-3"] == pytest.approx(0, abs=0.1)


def test_settings_side_sign():
    assert settings.side_sign("LONG") == 1 and settings.side_sign("SHORT") == -1
    assert settings.side_sign("bear") == -1 and settings.side_sign("bull") == 1
    with pytest.raises(ValueError):
        settings.side_sign("sideways")
    assert {e.side for e in settings.load()["etfs"]} <= {"LONG", "SHORT"}


def test_rebalance_flow_inverse_fund_bigger_than_bull_still_buys(tmp_path):
    cfg = settings.load()
    cfg["rebalance_flow"] = {"enabled": True, "fetch_aum": False, "aum_usd_override": {"UPRO": 2e8, "SPXU": 2e9}}
    prior = float(_bars()[-1].c)
    prices = {"UPRO": f"{prior * 1.03:.2f}", "SPXU": f"{prior * 0.97:.2f}"}
    with store_mod.DeskStore(tmp_path / "t.db") as store:
        res = _tool("get_rebalance_flow", {"theme_or_symbol": "SPXU"}, _md(store, prices), store, cfg=cfg)
        theme = next(iter(res["themes"].values()))
        assert theme["direction"] == "BUY" and theme["total_flow_usd_m"] > 0
        replay = _tool("get_rebalance_flow", {"theme_or_symbol": "SPXU"}, _md(store, prices), store, cfg=cfg, is_replay=True)
    assert replay["available"] is False


def test_massive_aum_fetcher_passes_the_key(monkeypatch):
    seen: dict = {}

    class FakeMassive:
        def __init__(self, key, spacing=13, **_k):
            seen.update(key=key, spacing=spacing)

    monkeypatch.setattr(settings, "massive_key", lambda: "dummy-key")
    monkeypatch.setattr(data, "Massive", FakeMassive)
    fetcher = agent._massive_aum_fetcher(settings.load())
    assert callable(fetcher) and seen["key"] == "dummy-key"


def test_rebalance_minutes_to_close_uses_the_exchange_calendar():
    from event_desk import rebalance_flow

    assert rebalance_flow.minutes_to_close(dt.datetime(2026, 11, 27, 17, 0, tzinfo=UTC)) == 60  # 13:00 early close
    assert rebalance_flow.minutes_to_close(dt.datetime(2026, 11, 26, 17, 0, tzinfo=UTC)) is None  # Thanksgiving
    assert rebalance_flow.minutes_to_close(NOW) == 120


def test_portfolio_risk_uses_closed_sessions_only_drops_excluded_holdings_and_ignores_baseline_in_replay(monkeypatch):
    from event_desk import portfolio_risk

    asked: list = []

    class MD:
        def get_daily_bars(self, sym, as_of_date=None, limit=None):
            asked.append(as_of_date)
            return _bars()

    def no_baseline(*_a, **_k):
        raise AssertionError("replay must not read the live paper_baseline.json")

    monkeypatch.setattr(portfolio_risk, "load_baseline_nav", no_baseline)
    excluded = "T" + "Q" * 3
    holdings = {"values": {"NetLiquidation": "100000"}, "positions": [_pos(excluded, "5000"), _pos("SOXL", "5000")]}
    at_10am_ny = dt.datetime(2026, 12, 9, 15, 0, tzinfo=UTC)
    res = agent._portfolio_risk_for(holdings, ["UPRO"], MD(), settings.load(), at_10am_ny, is_replay=True)
    assert set(asked) == {dt.date(2026, 12, 8)}  # the 12-09 close is not known at 10:00 New York
    assert excluded not in json.dumps(res)
    assert [p["symbol"] for p in res["positions"]] == ["SOXL"]


def test_review_prompt_crash_fails_closed_inside_run_risk_review(monkeypatch):
    from event_desk import risk_review

    def boom(*_a, **_k):
        raise RuntimeError("boom")

    monkeypatch.setattr(risk_review, "build_review_prompt", boom)
    clean = {"outcome": "OK", "decisions": [{"symbol": "SOXL", "action": "BUY", "size_pct": 5, "evidence": ["ev_1"]}]}
    cfg = settings.load()
    cfg["llm"]["risk_review"] = {"enabled": True, "fail_closed": True}
    out, errs, _ = risk_review.run_risk_review(lambda s, u: {"text": "{}", "models": []}, clean, context={}, cfg=cfg)
    assert out["decisions"][0]["action"] == "HOLD" and errs


def test_short_review_timeout_still_calls_the_reviewer_when_time_is_left():
    import json as _json

    budgets: list[int] = []
    reply = _json.dumps({"reviews": [{"symbol": "SOXL", "verdict": "APPROVE", "reason": "ok"}]})

    def factory(timeout_s):
        budgets.append(timeout_s)
        return lambda s, u: {"text": reply, "models": ["r"]}

    clean = {"outcome": "OK", "decisions": [{"symbol": "SOXL", "action": "BUY", "size_pct": 5, "evidence": ["ev_1"]}]}
    cfg = settings.load()
    cfg["llm"]["risk_review"] = {"enabled": True, "fail_closed": True, "timeout_seconds": 8}
    out, errs, _ = agent._risk_review_step(
        clean, caller=None, review_caller_factory=factory, cfg=cfg, context={}, elapsed_s=10.0,
        stale_cutoff_s=agent.stale_cutoff_seconds(cfg),
    )  # fmt: skip
    assert budgets == [8] and out["decisions"][0]["action"] == "BUY", errs
    assert agent.stale_cutoff_seconds({"worker": {"research_timeout_seconds": 200}}) == 400


def test_nav_close_only_is_unavailable_and_does_not_ground_a_buy(tmp_path):
    from event_desk import llm

    def close_only(sym):
        return {"symbol": sym, "available": True, "nav_last": None, "nav_bid": None, "nav_ask": None, "nav_close": "49.00",
                "bid": "50.49", "ask": "50.51", "is_delayed": False, "source": "ibkr_paper"}  # fmt: skip

    with store_mod.DeskStore(tmp_path / "t.db") as store:
        md = _md(store)
        md.nav_fetcher = close_only
        res = _tool("get_etf_nav", {"symbol": "UGL"}, md, store)
    assert res["available"] is False and res["premium_bps"] is None
    line = "[tool get_etf_nav result, step 1] " + json.dumps(res, ensure_ascii=False)
    texts, called = agent._grounding_sources({"event_id": "x"}, "", [line])
    assert called == set()
    buy = {"outcome": "OK", "decisions": [{"symbol": "UGL", "action": "BUY", "size_pct": 5, "evidence": ["get_etf_nav"]}]}
    assert llm.ground_buy_evidence(buy, data_texts=texts, called_tools=called, universe={"UGL"})[0]["decisions"][0]["action"] == "HOLD"
    assert agent._is_error_result('{"available":false}')  # compact JSON too


def test_nav_fetch_uses_its_own_client_and_lock():
    from event_desk import ibkr

    assert ibkr.CLIENT_ID_NAV not in (ibkr.CLIENT_ID_READ, ibkr.CLIENT_ID_TRADE)
    ex = ibkr.PaperExecutor(port=ibkr.PAPER_PORT, expected_account="DU1234567", ib_factory=lambda: None)
    assert ex._nav_lock is not ex._lock


# --------------------------------------------------------------- K-line watch cap from desk.toml [watches].max_active


def test_max_active_watches_reads_desk_toml_and_clamps():
    from event_desk import watches

    assert watches.max_active_watches(settings.load()) == 20  # desk.toml
    assert watches.max_active_watches({}) == watches.DEFAULT_MAX_ACTIVE_WATCHES == 12
    assert watches.max_active_watches({"watches": {"max_active": "abc"}}) == 12
    assert watches.max_active_watches({"watches": {"max_active": 999}}) == 50
    assert watches.max_active_watches({"watches": {"max_active": 0}}) == 1


def test_set_kline_watch_uses_the_configured_cap(tmp_path):
    cfg = settings.load()
    cfg["watches"] = {"max_active": 2}
    with store_mod.DeskStore(tmp_path / "t.db") as store:
        md = _md(store)
        for sym in ("SOXL", "TECL"):
            _tool("set_kline_watch", {"symbol": sym, "timeframe": "5m", "condition": "CLOSE_ABOVE", "target_price": "60"}, md, store, cfg=cfg)
        with pytest.raises(ValueError, match=r"maximum active kline watches reached \(2\)"):
            _tool("set_kline_watch", {"symbol": "UPRO", "timeframe": "5m", "condition": "CLOSE_ABOVE", "target_price": "60"}, md, store, cfg=cfg)
        again = _tool(  # updating a watch that already exists is allowed at the cap
            "set_kline_watch", {"symbol": "SOXL", "timeframe": "5m", "condition": "CLOSE_ABOVE", "target_price": "61"}, md, store, cfg=cfg
        )
        assert str(again.get("target_price")) in ("61", "61.00")
        cfg["watches"] = {"max_active": 3}
        _tool("set_kline_watch", {"symbol": "UPRO", "timeframe": "5m", "condition": "CLOSE_ABOVE", "target_price": "60"}, md, store, cfg=cfg)
        assert len(store.list_kline_watches(status="ACTIVE", limit=50)) == 3
