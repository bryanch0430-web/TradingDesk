"""Regression tests for Fix A: NaN quote handling, exception recording, worker logging, and risk tool gate."""

from __future__ import annotations

import datetime as dt
import logging
from decimal import Decimal, InvalidOperation
from types import SimpleNamespace

import pytest

from event_desk import agent, alpaca, ibkr, risk, settings
from event_desk import store as store_mod
from event_desk.data import Bar
from event_desk.data_freshness import Freshness
from event_desk.market_data import MarketDataService, Quote
from event_desk.worker import DeskWorker

UTC = dt.timezone.utc


def _sample_bars(n: int = 80) -> list[Bar]:
    bars: list[Bar] = []
    d = dt.date(2026, 8, 3)
    while len(bars) < n:
        if d.weekday() < 5:
            p = Decimal("40.00")
            bars.append(Bar(d, p, p + Decimal("1.00"), p - Decimal("1.00"), p, Decimal("100000")))
        d += dt.timedelta(days=1)
    return bars


def _sample_holdings() -> dict:
    return {
        "source": "ibkr_paper",
        "account": "DU***567",
        "account_exact": "DU1234567",
        "port": 4002,
        "taken_utc": "2026-12-08T15:00:00+00:00",
        "connection_status": "CONNECTED",
        "readonly_only": False,
        "values": {"NetLiquidation": "100000", "AvailableFunds": "50000", "TotalCashValue": "50000"},
        "currency_info": {"base_currency": "USD", "fx_base_per_usd": "1", "native_values": {}},
        "positions": [],
        "open_orders": [],
    }


def _seed_news_event(store: store_mod.DeskStore, now: dt.datetime, sym: str = "SOXL") -> dict:
    res_ins, ev_id = store.ingest_news_item(
        item={
            "id": f"n_{ev_suffix(now)}",
            "source": "test",
            "transport": "push",
            "published_utc": now.isoformat(timespec="seconds"),
            "received_utc": now.isoformat(timespec="seconds"),
            "title": f"Semiconductor catalyst lifts {sym}",
            "summary": "AMD announces strong guidance",
            "url": "",
            "tickers": ["AMD"],
        },
        mapped_etfs=[sym],
        match_reasons=["Semiconductors"],
        now_utc=now,
        market_session="RTH",
    )
    assert res_ins and ev_id
    ev = store.get_event(ev_id)
    assert ev is not None
    return ev


def ev_suffix(now: dt.datetime) -> str:
    return now.strftime("%Y%m%d%H%M%S%f")


def test_nan_quote_unavailable_and_never_raises():
    q_nan = Quote(
        symbol="SOXL",
        bid=Decimal("NaN"),
        ask=Decimal("NaN"),
        last=Decimal("NaN"),
        quote_utc=dt.datetime(2026, 12, 8, 15, 0, tzinfo=UTC),
        source="ibkr_paper",
        is_delayed=False,
        available=True,
        unavailable_reason="",
    )
    assert q_nan.available is False
    assert q_nan.unavailable_reason
    assert q_nan.bid is None
    assert q_nan.ask is None
    assert q_nan.last is None
    assert q_nan.mid() is None
    assert q_nan.spread_bps() is None
    d = q_nan.to_dict()
    assert d["available"] is False
    assert d["bid"] is None and d["ask"] is None and d["spread_bps"] is None

    q_inf = Quote(
        symbol="SOXL",
        bid=Decimal("Infinity"),
        ask=Decimal("10.00"),
        last=Decimal("-Infinity"),
        quote_utc=dt.datetime(2026, 12, 8, 15, 0, tzinfo=UTC),
        source="alpaca_iex",
        is_delayed=False,
        available=True,
    )
    assert q_inf.available is False
    assert q_inf.bid is None and q_inf.last is None
    assert q_inf.mid() is None
    assert q_inf.spread_bps() is None
    assert q_inf.to_dict()["available"] is False

    q_zero = Quote(
        symbol="SOXL",
        bid=Decimal("0"),
        ask=Decimal("40.10"),
        last=None,
        quote_utc=dt.datetime(2026, 12, 8, 15, 0, tzinfo=UTC),
        source="ibkr_paper",
        is_delayed=False,
        available=True,
    )
    assert q_zero.available is False
    assert q_zero.mid() is None
    assert q_zero.spread_bps() is None


def test_ibkr_nan_ticker_returns_unavailable_quote_no_sockets():
    class _FakeNanIB:
        def __init__(self):
            self._errs = []

        @property
        def errorEvent(self):  # noqa: N802
            class _Hook:
                def __init__(self, handlers):
                    self._h = handlers

                def __iadd__(self, fn):
                    self._h.append(fn)
                    return self

            return _Hook(self._errs)

        def connect(self, *args, **kwargs):
            return None

        def managedAccounts(self):
            return ["DU1234567"]

        def qualifyContracts(self, c):
            return [c]

        def reqMktData(self, *args):
            return SimpleNamespace(bid=float("nan"), ask=float("nan"), last=float("inf"), marketDataType=1)

        def sleep(self, _s):
            return None

        def disconnect(self):
            return None

    now = dt.datetime(2026, 12, 8, 15, 0, tzinfo=UTC)
    ex = ibkr.PaperExecutor(expected_account="DU1234567", ib_factory=lambda: _FakeNanIB(), clock=lambda: now, wait_seconds=0)
    q = ex.fetch_quote("SOXL")
    assert q.available is False
    assert q.bid is None and q.ask is None and q.last is None
    assert q.mid() is None
    assert q.to_dict()["available"] is False

    assert alpaca._to_dec(float("nan")) is None
    assert alpaca._to_dec(float("inf")) is None
    assert alpaca._to_dec("NaN") is None


def test_tool_raising_runtime_and_invalid_operation_recorded_as_error(tmp_path, monkeypatch, caplog):
    cfg = settings.load()
    now = dt.datetime(2026, 12, 8, 15, 0, tzinfo=UTC)
    store = store_mod.DeskStore(tmp_path / "desk.db")
    ev = _seed_news_event(store, now)
    md = MarketDataService(store=store, daily_bars_override={"SOXL": _sample_bars(), "SOXS": _sample_bars()})

    calls = {"n": 0}

    def bad_tool(**kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("boom tool crash")
        raise InvalidOperation("decimal NaN failure")

    monkeypatch.setattr(agent, "_run_event_tool", bad_tool)

    final_json = (
        '{"final": {"market_view": "tool errors handled", "outcome": "OK", '
        '"no_trade_reason": "tools failed", '
        '"decisions": [{"symbol": "SOXL", "action": "HOLD", "size_pct": 0, "rationale": "skip"}]}}'
    )
    replies = iter(
        [
            {"text": '{"tool": "get_quote", "args": {"symbol": "SOXL"}, "why": "check quote"}', "models": ["test"]},
            {"text": '{"tool": "get_quote", "args": {"symbol": "SOXL"}, "why": "retry quote"}', "models": ["test"]},
            {"text": final_json, "models": ["test"]},
        ]
    )
    caplog.set_level(logging.ERROR)
    res = agent.run_research(
        event=ev,
        store=store,
        market_data=md,
        holdings_snapshot=_sample_holdings(),
        cfg=cfg,
        caller=lambda _s, _u: next(replies),
        clock=lambda: now,
    )
    assert res["status"] == "OK"
    tcs = res["tool_calls"]
    assert len(tcs) == 2
    assert tcs[0]["status"] == "ERROR"
    assert tcs[0]["result_snapshot"]["error"].startswith("RuntimeError: boom tool crash")
    assert tcs[1]["status"] == "ERROR"
    assert "InvalidOperation" in tcs[1]["result_snapshot"]["error"]
    assert any("boom tool crash" in rec.getMessage() or (rec.exc_text and "boom tool crash" in rec.exc_text) for rec in caplog.records)
    store.close()


def test_exception_escaping_run_research_marks_row_failed(tmp_path, monkeypatch):
    cfg = settings.load()
    now = dt.datetime(2026, 12, 8, 15, 0, tzinfo=UTC)
    store = store_mod.DeskStore(tmp_path / "desk.db")
    ev = _seed_news_event(store, now)
    md = MarketDataService(store=store, daily_bars_override={"SOXL": _sample_bars(), "SOXS": _sample_bars()})

    orig_complete = store.complete_research_run
    complete_calls: list[str] = []

    def spy_complete(*args, **kwargs):
        complete_calls.append(kwargs.get("status") or args[2])
        return orig_complete(*args, **kwargs)

    monkeypatch.setattr(store, "complete_research_run", spy_complete)
    monkeypatch.setattr(agent, "_build_preloaded_context", lambda **_kw: (_ for _ in ()).throw(RuntimeError("unexpected preload boom")))

    with pytest.raises(RuntimeError, match="unexpected preload boom"):
        agent.run_research(
            event=ev,
            store=store,
            market_data=md,
            holdings_snapshot=_sample_holdings(),
            cfg=cfg,
            caller=lambda _s, _u: {"text": "{}"},
            clock=lambda: now,
        )

    runs = store.list_decisions(limit=10)
    assert len(runs) == 1
    detail = store.get_research_detail(runs[0]["research_id"])
    assert detail is not None
    assert detail["status"] == "FAILED"
    assert detail["completed_utc"] is not None
    assert len(complete_calls) == 1
    err_joined = "\n".join(detail["errors"])
    assert "RuntimeError: unexpected preload boom" in err_joined
    assert "Traceback" in err_joined
    store.close()


def test_worker_future_exception_marks_event_failed_and_logs(tmp_path, monkeypatch, caplog):
    cfg = settings.load()
    now = dt.datetime(2026, 12, 8, 15, 0, tzinfo=UTC)
    store = store_mod.DeskStore(tmp_path / "desk.db")
    ev = _seed_news_event(store, now)
    md = MarketDataService(store=store, daily_bars_override={"SOXL": _sample_bars()})

    w = DeskWorker(
        cfg=cfg,
        store=store,
        market_data=md,
        executor=None,
        llm_caller=lambda _s, _u: {"text": "{}"},
        clock=lambda: now,
        research_concurrency=2,
    )

    monkeypatch.setattr(w, "process_event", lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("worker boom")))
    caplog.set_level(logging.ERROR)
    out = w.process_pending_events(no_submit=True)
    assert len(out) == 1
    assert out[0]["error"] == "RuntimeError: worker boom"

    ev_after = store.get_event(ev["event_id"])
    assert ev_after is not None
    assert ev_after["status"] == "FAILED"
    assert ev_after.get("error") == "RuntimeError: worker boom"
    assert any("worker boom" in (rec.getMessage() + "\n" + (rec.exc_text or "")) for rec in caplog.records)
    store.close()


def test_risk_gate_rejects_buy_with_only_error_tool_or_only_get_holdings(tmp_path):
    cfg = settings.load()
    cfg["execution"]["mode"] = "paper_submit"
    cfg["execution"]["paper_account"] = "DU1234567"
    cfg["llm"]["require_tool_before_trade"] = True
    now = dt.datetime(2026, 12, 8, 15, 0, tzinfo=UTC)  # 10:00 NY RTH

    store = store_mod.DeskStore(tmp_path / "desk.db")
    md = MarketDataService(
        store=store,
        daily_bars_override={"SOXL": _sample_bars()},
        quote_fetcher=lambda sym: Quote(
            symbol=sym,
            bid=Decimal("40.00"),
            ask=Decimal("40.02"),
            last=Decimal("40.01"),
            quote_utc=now,
            source="ibkr_paper",
            is_delayed=False,
            available=True,
            freshness=Freshness.LIVE,
        ),
    )

    def _run_case(suffix: str, tool_calls: list[dict]) -> dict:
        ev = {
            "event_id": f"ev_{suffix}",
            "event_type": "NEWS",
            "symbols": ["SOXL"],
            "received_utc": now.isoformat(timespec="seconds"),
            "payload": {},
        }
        rr = {
            "research_id": f"res_{suffix}",
            "status": "OK",
            "started_utc": now.isoformat(timespec="seconds"),
            "completed_utc": now.isoformat(timespec="seconds"),
            "tool_calls": tool_calls,
        }
        return risk.evaluate_and_reserve(
            research_run=rr,
            event=ev,
            proposals=[{"symbol": "SOXL", "action": "BUY", "size_pct": 10, "holding_days": 5, "stop_pct": 5, "rationale": "test"}],
            holdings_snapshot=_sample_holdings(),
            market_data=md,
            store=store,
            cfg=cfg,
            now_utc=now,
            kill_switch_path=tmp_path / "STOP_ORDERS",
            baseline_path=tmp_path / "baseline.json",
        )

    r_err = _run_case("err", [{"tool_name": "get_quote", "status": "ERROR"}])
    assert r_err["orders"] == []
    assert r_err["risk_checks"][0]["decision_status"] == "REJECTED"

    r_hold = _run_case("hold", [{"tool_name": "get_holdings", "status": "OK"}])
    assert r_hold["orders"] == []
    assert r_hold["risk_checks"][0]["decision_status"] == "REJECTED"

    r_ok = _run_case("ok", [{"tool_name": "get_quote", "status": "OK"}])
    assert len(r_ok["orders"]) == 1
    assert r_ok["risk_checks"][0]["approved"] is True
    store.close()
