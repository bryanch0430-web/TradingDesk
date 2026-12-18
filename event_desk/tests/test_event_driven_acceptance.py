"""Acceptance tests for the event-driven desk & IBKR paper auto-trading system.

Uses mock IBKR broker, market-data fixtures, and a controllable clock.
Covers all 5 required acceptance scenarios without contacting external networks or IB Gateway.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import os
from decimal import Decimal
from types import SimpleNamespace

import pytest

from event_desk import __main__ as desk_cli
from event_desk import (
    alpaca,
    analogs,
    analytics,
    api,
    calendar,
    data,
    exits,
    ibkr,
    llm,
    macro,
    macro_calendar,
    market_intel,
    mtf,
    news,
    replay,
    risk,
    settings,
    taxonomy,
    worker,
)
from event_desk import store as store_mod
from event_desk.data import Bar
from event_desk.data_freshness import Freshness
from event_desk.market_data import IntradayBarsResult, MarketDataService, Quote

D = Decimal


class FakeClock:
    def __init__(self, initial: dt.datetime):
        self.now = initial

    def __call__(self) -> dt.datetime:
        return self.now

    def advance(self, **kwargs) -> dt.datetime:
        self.now = self.now + dt.timedelta(**kwargs)
        return self.now


class MockIB:
    """Controllable mock IBKR Gateway client for unit/acceptance tests."""

    def __init__(
        self,
        *,
        accounts=("DU1234567",),
        positions=(),
        open_trades=(),
        fills=(),
        nlv="100000",
        avail="50000",
        cash="60000",
        readonly_api=False,
        disconnect_on_place=False,
        fail_readonly_321=False,
        quote_by_sym=None,
        mkt_data_error_code=None,
    ):
        self.accounts = list(accounts)
        self._positions = list(positions)
        self._open_trades = list(open_trades)
        self._fills = list(fills)
        self.nlv = nlv
        self.avail = avail
        self.cash = cash
        self.readonly_api = readonly_api
        self.disconnect_on_place = disconnect_on_place
        self.fail_readonly_321 = fail_readonly_321
        self.quote_by_sym = quote_by_sym or {}
        self.mkt_data_error_code = mkt_data_error_code
        self.placed: list[tuple[str, object]] = []
        self.cancelled: list[object] = []
        self.connected_calls: list[tuple] = []
        self.disconnected = False
        self._err_handlers: list = []

    @property
    def errorEvent(self):  # noqa: N802
        return _EventHook(self._err_handlers)

    def connect(self, host, port, clientId, readonly, timeout):
        self.connected_calls.append((host, port, clientId, readonly))

    def managedAccounts(self):
        return self.accounts

    def positions(self, acct):
        return self._positions

    def accountSummary(self, acct):
        vals = {
            "NetLiquidation": self.nlv,
            "TotalCashValue": self.cash,
            "AvailableFunds": self.avail,
            "BuyingPower": self.avail,
        }
        return [SimpleNamespace(tag=k, value=v, currency="USD") for k, v in vals.items()]

    def reqAllOpenOrders(self):
        pass

    # ib_async OrderStatus.DoneStates: openTrades() drops them, trades() keeps every trade of the session
    DONE = {"Filled", "Cancelled", "ApiCancelled", "Inactive"}

    def openTrades(self):
        return [t for t in self._open_trades if str(getattr(getattr(t, "orderStatus", None), "status", "") or "") not in self.DONE]

    def trades(self):  # ib_async: every trade of the session (Inactive included)
        return list(self._open_trades)

    def fills(self):
        return self._fills

    def qualifyContracts(self, c):
        return [c]

    def reqMktData(self, contract, *args):
        if self.mkt_data_error_code:
            for h in self._err_handlers:
                h(1, self.mkt_data_error_code, "Requested market data is not subscribed", contract)
            return SimpleNamespace(bid=None, ask=None, last=None, marketDataType=3)
        q = self.quote_by_sym.get(contract.symbol)
        if q:
            return SimpleNamespace(bid=q[0], ask=q[1], last=q[2], marketDataType=1)
        return SimpleNamespace(bid=None, ask=None, last=None, marketDataType=3)

    def reqHistoricalData(self, contract, **kwargs):
        if self.mkt_data_error_code:
            for h in self._err_handlers:
                h(2, self.mkt_data_error_code, "No market data permissions", contract)
        return []

    def placeOrder(self, contract, order):
        self.placed.append((contract.symbol, order))
        order.orderId = 100 + len(self.placed)
        if self.fail_readonly_321:
            for h in self._err_handlers:
                h(order.orderId, 321, "Error validating request: Read-Only API mode", contract)
            return SimpleNamespace(
                order=order,
                orderStatus=SimpleNamespace(status="Inactive"),
                log=[SimpleNamespace(message="Read-Only API mode")],
                fills=[],
            )
        trade = SimpleNamespace(
            order=order,
            orderStatus=SimpleNamespace(status="Submitted"),
            log=[SimpleNamespace(message="Submitted to paper")],
            fills=[],
        )
        self._open_trades.append(SimpleNamespace(contract=contract, order=order, orderStatus=trade.orderStatus))
        return trade

    def cancelOrder(self, order):
        self.cancelled.append(order)
        for t in self._open_trades:
            if t.order is order or getattr(t.order, "orderRef", None) == getattr(order, "orderRef", None):
                t.orderStatus.status = "Cancelled"

    def sleep(self, s):
        if self.disconnect_on_place and self.placed:
            raise ConnectionError("Gateway connection dropped right after placeOrder")

    def disconnect(self):
        self.disconnected = True


class _EventHook:
    def __init__(self, handlers):
        self.handlers = handlers

    def __iadd__(self, fn):
        self.handlers.append(fn)
        return self


def _make_daily_bars(symbol: str, n: int = 80, base: str = "40.00") -> list[Bar]:
    out = []
    d = dt.date(2026, 8, 10)
    px = D(base)
    i = 0
    while len(out) < n:
        if d.weekday() < 5:
            # Earlier bars slightly lower so SMA50 sits safely below later closes;
            # alternating +/-0.05 keeps RSI near 50 and avoids INSIDE_BAR / NR7 / SMA50 crosses.
            center = px - D("1.00") if i < 30 else px
            if i % 2 == 0:
                op, hi, lo, cl = center, center + D("1.00"), center - D("0.50"), center + D("0.05")
            else:
                op, hi, lo, cl = center, center + D("0.80"), center - D("0.70"), center - D("0.05")
            out.append(Bar(d, op, hi, lo, cl, D("100000")))
            i += 1
        d += dt.timedelta(days=1)
    return out


def _universe_bars() -> dict[str, list[Bar]]:
    cfg = settings.load()
    return {e.symbol: _make_daily_bars(e.symbol) for e in cfg["etfs"]}


def _scripted_llm(replies: list[str]):
    it = iter(replies)
    seen_prompts: list[str] = []

    def caller(system: str, user: str) -> dict:
        seen_prompts.append(user)
        return {"text": next(it), "models": ["test-model"]}

    caller.seen_prompts = seen_prompts
    return caller


def _setup_cfg(tmp_path, monkeypatch, paper_account="DU1234567"):
    cfg = settings.load()
    cfg["execution"]["mode"] = "paper_submit"
    cfg["execution"]["paper_account"] = paper_account
    cfg["llm"]["require_tool_before_trade"] = False
    cfg["llm"]["risk_review"] = {"enabled": False}  # these scenarios test other paths; the review: test_risk_review / test_trader_tools_integration
    monkeypatch.setenv("DESK_PAPER_ACCOUNT", paper_account)
    return cfg


# ------------------------------------------------------------------ Scenario 1


def test_scenario1_intraday_amd_news_only_buy_and_hold(tmp_path, monkeypatch):
    """Intraday RTH AMD news only (no K-line alerts) -> maps to SOXL/SOXS -> AI tools -> BUY sends 1 LMT/DAY order; HOLD sends 0."""
    cfg = _setup_cfg(tmp_path, monkeypatch)
    # 2026-12-07 15:00 UTC = 10:00 AM ET (RTH)
    clock = FakeClock(dt.datetime(2026, 12, 7, 15, 0, 0, tzinfo=dt.timezone.utc))
    bars_map = _universe_bars()

    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        ib = MockIB(quote_by_sym={"SOXL": (39.98, 40.00, 39.99)})
        executor = ibkr.PaperExecutor(
            port=4002,
            expected_account="DU1234567",
            ib_factory=lambda: ib,
            clock=clock,
            kill_switch_path=tmp_path / "STOP_ORDERS",
            wait_seconds=0,
            lease_checker=lambda _now: None,  # explicit lease fence (no worker lease in this test)
        )
        md = MarketDataService(
            store=store,
            quote_fetcher=executor.fetch_quote,
            intraday_fetcher=executor.fetch_intraday_bars,
            daily_bars_override=bars_map,
        )
        caller = _scripted_llm(
            [
                json.dumps({"tool": "get_holdings", "args": {}, "why": "check funds"}),
                json.dumps({"tool": "get_quote", "args": {"symbol": "SOXL"}, "why": "check live spread"}),
                json.dumps(
                    {
                        "final": {
                            "outcome": "OK",
                            "market_view": "AMD AI chip guidance lifts semis; no K-line alert needed.",
                            "decisions": [
                                {
                                    "symbol": "SOXL",
                                    "action": "BUY",
                                    "size_pct": 10,
                                    "holding_days": 1,
                                    "stop_pct": 5,
                                    "conviction": 0.7,
                                    "evidence": ["amd_1"],
                                    "rationale": "Fresh intraday AMD catalyst; tight spread.",
                                    "playbook": "news_momentum",
                                }
                            ],
                        }
                    }
                ),
            ]
        )
        w = worker.DeskWorker(
            cfg=cfg,
            store=store,
            market_data=md,
            executor=executor,
            llm_caller=caller,
            clock=clock,
            kill_switch_path=tmp_path / "STOP_ORDERS",
            baseline_path=tmp_path / "baseline.json",
        )
        ingest = w.receive_news_event(
            {
                "id": "amd_1",
                "source": "cnbc_markets",
                "published_utc": "2026-12-07T14:59:30+00:00",
                "title": "AMD unveils stronger AI accelerator demand",
                "summary": "AMD raises data-center GPU outlook.",
                "url": "https://example.com/amd-1",
                "tickers": ["AMD"],
            },
            transport="push",
        )
        assert set(ingest["mapped_etfs"]) == {"SOXL", "SOXS"}
        processed = w.process_pending_events()
        assert len(processed) == 1
        assert len(ib.placed) == 1
        sym, placed_order = ib.placed[0]
        assert sym == "SOXL"
        assert placed_order.action == "BUY"
        assert placed_order.orderType == "LMT"
        assert placed_order.tif == "DAY"
        assert placed_order.outsideRth is False
        assert placed_order.lmtPrice == 40.10  # 40.00 * 1.0025 = 40.10
        assert placed_order.account == "DU1234567"

        res_id = processed[0]["research"]["research_id"]
        detail = store.get_research_detail(res_id)
        assert detail is not None
        assert detail["decisions"][0]["playbook"] == "NEWS_MOMENTUM"  # tag normalized and stored with the decision
        assert [t["tool_name"] for t in detail["tool_calls"]] == ["get_holdings", "get_quote"]
        assert detail["latency"]["published_utc"] == "2026-12-07T14:59:30+00:00"
        assert detail["latency"]["order_sent_utc"] is not None
        assert detail["latency"]["broker_ack_utc"] is not None

        # Part (b): another AMD news -> AI chooses HOLD -> 0 additional orders
        clock.advance(minutes=2)
        caller_hold = _scripted_llm(
            [
                json.dumps({"tool": "search_news", "args": {"query": "AMD", "hours": 4}, "why": "check news context"}),
                json.dumps(
                    {
                        "final": {
                            "outcome": "HOLD",
                            "market_view": "Mixed reaction; wait for confirmation.",
                            "decisions": [
                                {
                                    "symbol": "SOXL",
                                    "action": "HOLD",
                                    "size_pct": 0,
                                    "holding_days": 0,
                                    "stop_pct": 0,
                                    "conviction": 0.2,
                                    "evidence": ["amd_2"],
                                    "rationale": "Stay flat.",
                                }
                            ],
                            "no_trade_reason": "No clear edge.",
                        }
                    }
                ),
            ]
        )
        w.llm_caller = caller_hold
        w.receive_news_event(
            {
                "id": "amd_2",
                "source": "marketwatch_top",
                "published_utc": "2026-12-07T15:01:45+00:00",
                "title": "AMD analysts debate margin impact",
                "summary": "Mixed notes on semiconductor margins.",
                "tickers": ["AMD"],
            }
        )
        proc2 = w.process_pending_events()
        assert len(proc2) == 1
        assert len(ib.placed) == 1  # still 1 total order!
        code, list_payload = api.handle_request(
            method="GET",
            path="/api/desk/decisions",
            query={"outcome": ["HOLD"]},
            body=None,
            store=store,
            cfg=cfg,
            market_data=md,
            clock=clock,
            kill_switch_path=tmp_path / "STOP_ORDERS",
            baseline_path=tmp_path / "baseline.json",
        )
        assert code == 200 and list_payload["count"] == 1


# ------------------------------------------------------------------ Scenario 2


def test_scenario2_duplicate_news_restart_and_disconnect_reconcile_no_second_order(tmp_path, monkeypatch):
    """Duplicate news, worker restart, and disconnect right after placeOrder never send a second order."""
    cfg = _setup_cfg(tmp_path, monkeypatch)
    clock = FakeClock(dt.datetime(2026, 12, 7, 15, 30, 0, tzinfo=dt.timezone.utc))
    bars_map = _universe_bars()
    db_path = tmp_path / "desk.db"

    shared_open_trades = []
    shared_placed = []

    class SharedMockIB(MockIB):
        def placeOrder(self, contract, order):
            res = super().placeOrder(contract, order)
            shared_placed.append((contract.symbol, order))
            shared_open_trades.extend(self._open_trades)
            return res

    # 1) First worker processes news, broker disconnects right after placeOrder
    with store_mod.DeskStore(db_path) as store1:
        ib_drop = SharedMockIB(quote_by_sym={"SOXL": (39.99, 40.00, 40.00)}, disconnect_on_place=True)
        ex1 = ibkr.PaperExecutor(
            port=4002,
            expected_account="DU1234567",
            ib_factory=lambda: ib_drop,
            clock=clock,
            kill_switch_path=tmp_path / "STOP_ORDERS",
            wait_seconds=0,
            lease_checker=lambda _now: None,  # explicit lease fence (no worker lease in this test)
        )
        md1 = MarketDataService(store=store1, quote_fetcher=ex1.fetch_quote, daily_bars_override=bars_map)
        w1 = worker.DeskWorker(
            cfg=cfg,
            store=store1,
            market_data=md1,
            executor=ex1,
            llm_caller=_scripted_llm(
                [
                    json.dumps(
                        {
                            "final": {
                                "outcome": "OK",
                                "market_view": "Buy SOXL",
                                "decisions": [
                                    {
                                        "symbol": "SOXL",
                                        "action": "BUY",
                                        "size_pct": 10,
                                        "holding_days": 1,
                                        "stop_pct": 5,
                                        "conviction": 0.6,
                                        "evidence": ["dup_news"],
                                        "rationale": "Strong semi news",
                                    }
                                ],
                            }
                        }
                    )
                ]
            ),
            clock=clock,
            kill_switch_path=tmp_path / "STOP_ORDERS",
            baseline_path=tmp_path / "baseline.json",
        )
        w1.receive_news_event({"id": "dup_news", "source": "cnbc_top", "title": "AMD surges on chip deal", "tickers": ["AMD"]})
        w1.process_pending_events()
        assert len(shared_placed) == 1
        orders = store1.list_orders()
        assert len(orders) == 1 and orders[0]["status"] == "PENDING_RECONCILE"

    # 2) Simulated worker restart over same SQLite DB + duplicate news redelivery + reconcile
    clock.advance(seconds=20)
    with store_mod.DeskStore(db_path) as store2:
        ib_rec = SharedMockIB(
            open_trades=list(shared_open_trades),
            quote_by_sym={"SOXL": (39.99, 40.00, 40.00)},
        )
        ex2 = ibkr.PaperExecutor(
            port=4002,
            expected_account="DU1234567",
            ib_factory=lambda: ib_rec,
            clock=clock,
            kill_switch_path=tmp_path / "STOP_ORDERS",
            wait_seconds=0,
            lease_checker=lambda _now: None,  # explicit lease fence (no worker lease in this test)
        )
        md2 = MarketDataService(store=store2, quote_fetcher=ex2.fetch_quote, daily_bars_override=bars_map)
        w2 = worker.DeskWorker(
            cfg=cfg,
            store=store2,
            market_data=md2,
            executor=ex2,
            llm_caller=_scripted_llm([]),  # must NOT even be called on duplicate news!
            clock=clock,
            kill_switch_path=tmp_path / "STOP_ORDERS",
            baseline_path=tmp_path / "baseline.json",
        )
        dup_res = w2.receive_news_event({"id": "dup_news", "source": "cnbc_top", "title": "AMD surges on chip deal", "tickers": ["AMD"]})
        assert dup_res["inserted"] is False
        assert w2.process_pending_events() == []
        rec_out = w2.reconcile_once()
        assert rec_out["updated"] == 1
        orders_after = store2.list_orders()
        assert len(orders_after) == 1
        assert orders_after[0]["status"] == "SUBMITTED"
        assert len(shared_placed) == 1  # never sent a second order!


# ------------------------------------------------------------------ Scenario 3


def test_scenario3_competing_budget_stale_quote_bad_account_and_post_approval_kill(tmp_path, monkeypatch):
    """Tests budget reservation race, stale/missing quotes, account mismatch, read-only Gateway, and late kill switch."""
    cfg = _setup_cfg(tmp_path, monkeypatch)
    clock = FakeClock(dt.datetime(2026, 12, 7, 15, 0, 0, tzinfo=dt.timezone.utc))
    bars_map = _universe_bars()

    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        # (a) Two competing proposals for AvailableFunds = 30,000, NLV = 100,000, each asking 25% (25,000)
        # First gets 25,000 reserved; second can only use remaining 5,000!
        md_live = MarketDataService(
            store=store,
            quote_fetcher=lambda s: Quote(s, D("49.98"), D("50.00"), D("50.00"), clock(), "ibkr_paper", False, True, freshness=Freshness.LIVE),
            daily_bars_override=bars_map,
        )
        snap = {
            "source": "ibkr_paper",
            "account": "DU****567",
            "account_exact": "DU1234567",
            "port": 4002,
            "readonly_only": False,
            "taken_utc": clock().isoformat(timespec="seconds"),
            "values": {"NetLiquidation": D("100000"), "AvailableFunds": D("30000"), "TotalCashValue": D("30000")},
            "currency_info": {"base_currency": "USD", "fx_base_per_usd": "1", "native_values": {}},
            "positions": [{"symbol": "LABU", "sec_type": "STK", "quantity": D("10")}],
            "open_orders": [],
        }
        ev1 = {"event_id": "ev_c1", "event_type": "NEWS", "payload": {}}
        res1 = {"research_id": "res_c1", "status": "OK", "started_utc": clock().isoformat(timespec="seconds")}
        ev2 = {"event_id": "ev_c2", "event_type": "NEWS", "payload": {}}
        res2 = {"research_id": "res_c2", "status": "OK", "started_utc": clock().isoformat(timespec="seconds")}

        out1 = risk.evaluate_and_reserve(
            research_run=res1,
            event=ev1,
            proposals=[{"symbol": "UPRO", "action": "BUY", "size_pct": 25, "holding_days": 5, "stop_pct": 5}],
            holdings_snapshot=snap,
            market_data=md_live,
            store=store,
            cfg=cfg,
            now_utc=clock(),
            baseline_path=tmp_path / "baseline.json",
        )
        out2 = risk.evaluate_and_reserve(
            research_run=res2,
            event=ev2,
            proposals=[{"symbol": "SOXL", "action": "BUY", "size_pct": 25, "holding_days": 5, "stop_pct": 5}],
            holdings_snapshot=snap,
            market_data=md_live,
            store=store,
            cfg=cfg,
            now_utc=clock(),
            baseline_path=tmp_path / "baseline.json",
        )
        assert len(out1["orders"]) == 1 and len(out2["orders"]) == 1
        total_reserved = Decimal(out1["orders"][0]["reserved_notional"]) + Decimal(out2["orders"][0]["reserved_notional"])
        assert total_reserved <= Decimal("30000")

        # Concurrent SELLs cannot oversell LABU (only 10 held)
        sell1 = risk.evaluate_and_reserve(
            research_run={"research_id": "res_s1", "status": "OK", "started_utc": clock().isoformat(timespec="seconds")},
            event={"event_id": "ev_s1", "event_type": "NEWS", "payload": {}},
            proposals=[{"symbol": "LABU", "action": "SELL", "size_pct": 0}],
            holdings_snapshot=snap,
            market_data=md_live,
            store=store,
            cfg=cfg,
            now_utc=clock(),
            baseline_path=tmp_path / "baseline.json",
        )
        sell2 = risk.evaluate_and_reserve(
            research_run={"research_id": "res_s2", "status": "OK", "started_utc": clock().isoformat(timespec="seconds")},
            event={"event_id": "ev_s2", "event_type": "NEWS", "payload": {}},
            proposals=[{"symbol": "LABU", "action": "SELL", "size_pct": 0}],
            holdings_snapshot=snap,
            market_data=md_live,
            store=store,
            cfg=cfg,
            now_utc=clock(),
            baseline_path=tmp_path / "baseline.json",
        )
        assert len(sell1["orders"]) == 1 and sell1["orders"][0]["quantity"] == 10
        assert sell2["orders"] == [] and "無可賣出持倉" in sell2["risk_checks"][0]["reasons"][0]

        # (b) Stale quote rejected (never falls back to yesterday's close)
        stale_t = clock() - dt.timedelta(seconds=60)
        md_stale = MarketDataService(
            store=store,
            quote_fetcher=lambda s: Quote(s, D("49.98"), D("50.00"), D("50.00"), stale_t, "ibkr_paper", False, True, freshness=Freshness.LIVE),
            daily_bars_override=bars_map,
        )
        out_stale = risk.evaluate_and_reserve(
            research_run={"research_id": "res_st", "status": "OK", "started_utc": clock().isoformat(timespec="seconds")},
            event={"event_id": "ev_st", "event_type": "NEWS", "payload": {}},
            proposals=[{"symbol": "UPRO", "action": "BUY", "size_pct": 5, "holding_days": 5, "stop_pct": 5}],
            holdings_snapshot=snap,
            market_data=md_stale,
            store=store,
            cfg=cfg,
            now_utc=clock(),
            baseline_path=tmp_path / "baseline.json",
        )
        assert out_stale["orders"] == [] and "過期" in out_stale["risk_checks"][0]["reasons"][0]

        # (c) Account mismatch & Read-only Gateway both rejected
        bad_acct_snap = {**snap, "account": "DU****999", "account_exact": "DU9999999"}
        out_bad = risk.evaluate_and_reserve(
            research_run={"research_id": "res_ba", "status": "OK", "started_utc": clock().isoformat(timespec="seconds")},
            event={"event_id": "ev_ba", "event_type": "NEWS", "payload": {}},
            proposals=[{"symbol": "UPRO", "action": "BUY", "size_pct": 5, "holding_days": 5, "stop_pct": 5}],
            holdings_snapshot=bad_acct_snap,
            market_data=md_live,
            store=store,
            cfg=cfg,
            now_utc=clock(),
            baseline_path=tmp_path / "baseline.json",
        )
        assert out_bad["orders"] == [] and "不符" in out_bad["risk_checks"][0]["reasons"][0]

        ro_snap = {**snap, "readonly_only": True}
        out_ro = risk.evaluate_and_reserve(
            research_run={"research_id": "res_ro", "status": "OK", "started_utc": clock().isoformat(timespec="seconds")},
            event={"event_id": "ev_ro", "event_type": "NEWS", "payload": {}},
            proposals=[{"symbol": "UPRO", "action": "BUY", "size_pct": 5, "holding_days": 5, "stop_pct": 5}],
            holdings_snapshot=ro_snap,
            market_data=md_live,
            store=store,
            cfg=cfg,
            now_utc=clock(),
            baseline_path=tmp_path / "baseline.json",
        )
        assert out_ro["orders"] == [] and "唯讀" in out_ro["risk_checks"][0]["reasons"][0]

        # (d) Kill switch enabled AFTER proposal approval blocks executor submission
        kill_file = tmp_path / "STOP_ORDERS"
        kill_file.write_text("orders off\n", encoding="utf-8")
        ib_never = MockIB()
        ex = ibkr.PaperExecutor(
            port=4002,
            expected_account="DU1234567",
            ib_factory=lambda: ib_never,
            clock=clock,
            kill_switch_path=kill_file,
            baseline_path=tmp_path / "baseline.json",
            cfg=cfg,
            wait_seconds=0,
            lease_checker=lambda _now: None,  # explicit lease fence (no worker lease in this test)
        )
        blocked_res = ex.submit_order(out1["intents"][0], store)
        assert ib_never.placed == []
        assert blocked_res["status"] == "BLOCKED"
        assert "STOP_ORDERS" in blocked_res["messages"][0]


def test_scenario3b_premarket_defer_revalidation_and_postclose_holiday_moo(tmp_path, monkeypatch):
    """Pre-market news defers to RTH and re-validates; post-close K-line uses XNYS holiday calendar for MKT/OPG."""
    cfg = _setup_cfg(tmp_path, monkeypatch)
    # 2026-12-07 12:00 UTC = 07:00 AM ET (PRE_MARKET)
    clock = FakeClock(dt.datetime(2026, 12, 7, 12, 0, 0, tzinfo=dt.timezone.utc))
    bars_map = _universe_bars()

    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        ib = MockIB(quote_by_sym={"SOXL": (39.99, 40.00, 40.00)})
        ex = ibkr.PaperExecutor(
            port=4002,
            expected_account="DU1234567",
            ib_factory=lambda: ib,
            clock=clock,
            kill_switch_path=tmp_path / "STOP_ORDERS",
            wait_seconds=0,
            lease_checker=lambda _now: None,  # explicit lease fence (no worker lease in this test)
        )
        md = MarketDataService(store=store, quote_fetcher=ex.fetch_quote, daily_bars_override=bars_map)
        buy_reply = json.dumps(
            {
                "final": {
                    "outcome": "OK",
                    "market_view": "Pre-market AMD catalyst",
                    "decisions": [
                        {
                            "symbol": "SOXL",
                            "action": "BUY",
                            "size_pct": 10,
                            "holding_days": 1,
                            "stop_pct": 5,
                            "conviction": 0.7,
                            "evidence": ["pre_1"],
                            "rationale": "Pre-market news",
                        }
                    ],
                }
            }
        )
        w = worker.DeskWorker(
            cfg=cfg,
            store=store,
            market_data=md,
            executor=ex,
            llm_caller=_scripted_llm([buy_reply, buy_reply]),
            clock=clock,
            kill_switch_path=tmp_path / "STOP_ORDERS",
            baseline_path=tmp_path / "baseline.json",
        )
        w.receive_news_event(
            {
                "id": "pre_1",
                "source": "cnbc_markets",
                "published_utc": "2026-12-07T11:55:00+00:00",
                "title": "AMD pre-market rally on chip win",
                "tickers": ["AMD"],
            }
        )
        p1 = w.process_pending_events()
        assert len(p1) == 1
        assert p1[0]["risk"]["deferred"] is True
        assert ib.placed == []  # NO extended hours order!

        # Advance past RTH open + 60s -> 14:32 UTC (09:32 AM ET)
        clock.now = dt.datetime(2026, 12, 7, 14, 32, 0, tzinfo=dt.timezone.utc)
        p2 = w.process_pending_events()
        assert len(p2) == 1
        assert len(ib.placed) == 1
        assert ib.placed[0][1].orderType == "LMT"

    # Verify XNYS calendar handles Thanksgiving Eve (2026-11-25 close) -> skips 2026-11-26 holiday -> Friday 2026-11-27 early close
    thanksgiving_eve_post = dt.datetime(2026, 11, 25, 22, 0, 0, tzinfo=dt.timezone.utc)
    sess = calendar.session_info(thanksgiving_eve_post)
    assert sess["next_moo_session_date"] == "2026-11-27"
    assert calendar.is_early_close(dt.date(2026, 11, 27)) is True


# ------------------------------------------------------------------ Scenario 4


def test_scenario4_partial_and_full_fill_chart_markers_and_decision_traceability(tmp_path, monkeypatch):
    """Chart markers separate ref vs fill prices, distinguish partial/full fills, and report 1m unavailable cleanly."""
    cfg = _setup_cfg(tmp_path, monkeypatch)
    clock = FakeClock(dt.datetime(2026, 12, 7, 15, 0, 0, tzinfo=dt.timezone.utc))
    bars_map = _universe_bars()

    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        ib = MockIB(quote_by_sym={"SOXL": (D("39.98"), D("40.00"), D("40.00"))}, mkt_data_error_code=None)
        ex = ibkr.PaperExecutor(
            port=4002,
            expected_account="DU1234567",
            ib_factory=lambda: ib,
            clock=clock,
            kill_switch_path=tmp_path / "STOP_ORDERS",
            wait_seconds=0,
            lease_checker=lambda _now: None,  # explicit lease fence (no worker lease in this test)
        )
        md = MarketDataService(
            store=store,
            quote_fetcher=ex.fetch_quote,
            intraday_fetcher=lambda s: IntradayBarsResult(
                s, "1m", False, True, "ibkr_paper", "America/New_York", clock().isoformat(timespec="seconds"), "無即時 1 分 K 訂閱權限", []
            ),
            daily_bars_override=bars_map,
        )
        w = worker.DeskWorker(
            cfg=cfg,
            store=store,
            market_data=md,
            executor=ex,
            llm_caller=_scripted_llm(
                [
                    json.dumps({"tool": "get_holdings", "args": {}, "why": "snapshot"}),
                    json.dumps(
                        {
                            "final": {
                                "outcome": "OK",
                                "market_view": "Semis strength",
                                "decisions": [
                                    {
                                        "symbol": "SOXL",
                                        "action": "BUY",
                                        "size_pct": 10,
                                        "holding_days": 1,
                                        "stop_pct": 5,
                                        "conviction": 0.8,
                                        "evidence": ["n_fill"],
                                        "rationale": "Strong semi news",
                                    }
                                ],
                            }
                        }
                    ),
                ]
            ),
            clock=clock,
            kill_switch_path=tmp_path / "STOP_ORDERS",
            baseline_path=tmp_path / "baseline.json",
        )
        w.receive_news_event(
            {
                "id": "n_fill",
                "source": "cnbc_markets",
                "published_utc": "2026-12-07T14:59:30+00:00",
                "title": "AMD data center beat",
                "tickers": ["AMD"],
            }
        )
        proc = w.process_pending_events()[0]
        order_ref = proc["orders"][0]["order_ref"]
        qty = proc["orders"][0]["quantity"]
        part_qty = qty // 2
        rem_qty = qty - part_qty

        # Partial fill, then reconcile
        clock.advance(seconds=10)
        ib._fills.append(
            SimpleNamespace(
                time=clock(),
                execution=SimpleNamespace(execId="ex1", orderRef=order_ref, shares=part_qty, price=40.02, exchange="ARCA"),
            )
        )
        w.reconcile_once()
        assert store.get_order(order_ref)["status"] == "PARTIALLY_FILLED"

        # Remaining fill, then reconcile
        clock.advance(seconds=15)
        ib._fills.append(
            SimpleNamespace(
                time=clock(),
                execution=SimpleNamespace(execId="ex2", orderRef=order_ref, shares=rem_qty, price=40.04, exchange="NASDAQ"),
            )
        )
        w.reconcile_once()
        final_ord = store.get_order(order_ref)
        assert final_ord["status"] == "FILLED" and final_ord["filled_qty"] == qty

        # Subsequent holdings change (later snapshot) must NOT overwrite frozen point-in-time snapshot in decision detail!
        ib._positions.append(SimpleNamespace(contract=SimpleNamespace(symbol="SOXL", secType="STK", currency="USD"), position=qty, avgCost=40.03))
        w.refresh_holdings_snapshot()

        code, chart_1d = api.handle_request(
            method="GET",
            path="/api/desk/chart",
            query={"symbol": ["SOXL"], "timeframe": ["1d"], "limit": ["60"]},
            body=None,
            store=store,
            cfg=cfg,
            market_data=md,
            clock=clock,
            kill_switch_path=tmp_path / "STOP_ORDERS",
            baseline_path=tmp_path / "baseline.json",
        )
        assert code == 200 and chart_1d["available"] is True
        kinds = [m["kind"] for m in chart_1d["markers"]]
        assert {"NEWS_ARRIVAL", "AI_DECISION", "ORDER_SUBMITTED", "FILL_PARTIAL", "FILL_FULL"} <= set(kinds)
        full_marker = next(m for m in chart_1d["markers"] if m["kind"] == "FILL_FULL")
        assert full_marker["decision_ref_price"] == "40.00"
        assert full_marker["fill_price"] == "40.04"
        rid = full_marker["research_id"]

        code2, detail = api.handle_request(
            method="GET",
            path=f"/api/desk/decisions/{rid}",
            query={},
            body=None,
            store=store,
            cfg=cfg,
            market_data=md,
            clock=clock,
            kill_switch_path=tmp_path / "STOP_ORDERS",
            baseline_path=tmp_path / "baseline.json",
        )
        assert code2 == 200
        assert detail["holdings_snapshot"]["positions"] == []  # frozen at decision time, not today's SOXL position!
        assert detail["orders"][0]["fills"][0]["filled_qty"] == part_qty
        assert detail["orders"][0]["fills"][1]["filled_qty"] == rem_qty

        # 1m unavailable response: clear reason, no fake synthetic bars
        code3, chart_1m = api.handle_request(
            method="GET",
            path="/api/desk/chart",
            query={"symbol": ["SOXL"], "timeframe": ["1m"]},
            body=None,
            store=store,
            cfg=cfg,
            market_data=md,
            clock=clock,
            kill_switch_path=tmp_path / "STOP_ORDERS",
            baseline_path=tmp_path / "baseline.json",
        )
        assert code3 == 200 and chart_1m["available"] is False and chart_1m["bars"] == []
        assert "權限" in chart_1m["unavailable_reason"]


# ------------------------------------------------------------------ Scenario 5


def test_scenario5_historical_replay_no_future_leakage_and_no_external_orders(tmp_path, monkeypatch):
    """Replay steps chronologically, prevents future bar/news leakage, and invokes zero external broker orders."""
    cfg = _setup_cfg(tmp_path, monkeypatch)
    bars_map = _universe_bars()
    day1_news_ts = "2026-11-10T15:00:00+00:00"
    future_news_ts = "2026-11-12T15:00:00+00:00"

    seen_news_queries: list[str] = []
    seen_bar_dates: list[str] = []

    def replay_llm(system: str, user: str) -> dict:
        if "Tool calls used: 0" in user:
            return {"text": json.dumps({"tool": "search_news", "args": {"query": "AMD", "hours": 168}, "why": "check news"}), "models": ["replay-m"]}
        if "Tool calls used: 1" in user:
            seen_news_queries.append(user)
            return {
                "text": json.dumps({"tool": "get_bars", "args": {"symbol": "SOXL", "timeframe": "1d", "n": 5}, "why": "check bars"}),
                "models": ["replay-m"],
            }
        seen_bar_dates.append(user)
        return {
            "text": json.dumps(
                {
                    "final": {
                        "outcome": "OK",
                        "market_view": "Replay view",
                        "decisions": [
                            {
                                "symbol": "SOXL",
                                "action": "BUY",
                                "size_pct": 10,
                                "holding_days": 1,
                                "stop_pct": 5,
                                "conviction": 0.5,
                                "evidence": ["rep_1"],
                                "rationale": "Replay",
                            }
                        ],
                    }
                }
            ),
            "models": ["replay-m"],
        }

    # Fail loudly if PaperExecutor.submit_order is ever touched during replay
    monkeypatch.setattr(ibkr.PaperExecutor, "submit_order", lambda *a, **kw: (_ for _ in ()).throw(AssertionError("must not submit during replay")))

    with store_mod.DeskStore(tmp_path / "replay.db") as store:
        # Pre-seed a future news item in the DB to ensure PIT filtering blocks it during day1 research
        store.ingest_news_item(
            item={
                "id": "future_amd",
                "source": "cnbc_top",
                "published_utc": future_news_ts,
                "received_utc": future_news_ts,
                "title": "FUTURE SECRET AMD MERGER",
                "summary": "Must never appear on Nov 10",
                "url": "",
                "tickers": ["AMD"],
            },
            mapped_etfs=["SOXL", "SOXS"],
            match_reasons=["Semiconductors"],
            now_utc=settings.parse_utc(future_news_ts),
            market_session="RTH",
            replay_mode=True,
        )

        out = replay.run_replay(
            store=store,
            cfg=cfg,
            start_date=dt.date(2026, 11, 10),
            end_date=dt.date(2026, 11, 10),
            news_fixtures=[
                {
                    "id": "rep_1",
                    "source": "cnbc_top",
                    "published_utc": day1_news_ts,
                    "title": "AMD announces chip update",
                    "tickers": ["AMD"],
                }
            ],
            daily_bars_by_symbol=bars_map,
            llm_caller=replay_llm,
        )
        assert out["replayed_count"] == 1
        assert out["orders_sent_externally"] == 0
        assert store.list_orders() == []
        # Future news was NOT visible on 2026-11-10
        assert "FUTURE SECRET AMD MERGER" not in seen_news_queries[0]
        # Future daily bars (> 2026-11-10) were NOT visible on 2026-11-10
        assert "2026-11-11" not in seen_bar_dates[0]
        # Risk check explicitly recorded replay rejection
        detail = store.get_research_detail(out["research_ids"][0])
        assert detail["is_replay"] is True
        assert detail["risk_checks"][0]["approved"] is False
        assert "回放" in detail["risk_checks"][0]["reasons"][0]


def test_extra_kline_moo_timeout_insufficient_data_and_readonly_321(tmp_path, monkeypatch):
    """Post-close K-line BUY defers to RTH LMT/DAY (never BUY MKT/OPG), INSUFFICIENT_DATA, and IBKR 321 read-only block."""
    cfg = _setup_cfg(tmp_path, monkeypatch)
    # 2026-12-07 22:00 UTC = 17:00 ET (post-close)
    clock = FakeClock(dt.datetime(2026, 12, 7, 22, 0, 0, tzinfo=dt.timezone.utc))
    bars_map = _universe_bars()
    # the alert bar is the session that just closed (a K-line BUY is valid only on the first session after its bar)
    next_d = dt.date(2026, 12, 7)
    assert next_d > bars_map["UPRO"][-1].d
    bars_map["UPRO"].append(Bar(next_d, D("40.00"), D("45.00"), D("39.90"), D("44.50"), D("500000")))

    with store_mod.DeskStore(tmp_path / "extra.db") as store:
        ib = MockIB(quote_by_sym={"UPRO": (D("44.48"), D("44.50"), D("44.50"))})
        ex = ibkr.PaperExecutor(
            port=4002,
            expected_account="DU1234567",
            ib_factory=lambda: ib,
            clock=clock,
            kill_switch_path=tmp_path / "STOP_ORDERS",
            baseline_path=tmp_path / "baseline.json",
            cfg=cfg,
            wait_seconds=0,
            lease_checker=lambda _now: None,  # explicit lease fence (no worker lease in this test)
        )
        md = MarketDataService(store=store, quote_fetcher=ex.fetch_quote, daily_bars_override=bars_map)
        upro_buy_reply = json.dumps(
            {
                "final": {
                    "outcome": "OK",
                    "market_view": "UPRO 20d breakout",
                    "decisions": [
                        {
                            "symbol": "UPRO",
                            "action": "BUY",
                            "size_pct": 10,
                            "holding_days": 2,
                            "stop_pct": 5,
                            "conviction": 0.7,
                            "evidence": ["BREAKOUT_20D"],
                            "rationale": "Breakout on volume",
                        }
                    ],
                }
            }
        )
        w = worker.DeskWorker(
            cfg=cfg,
            store=store,
            market_data=md,
            executor=ex,
            llm_caller=_scripted_llm([upro_buy_reply, upro_buy_reply]),
            clock=clock,
            kill_switch_path=tmp_path / "STOP_ORDERS",
            baseline_path=tmp_path / "baseline.json",
        )
        scan = w.scan_kline_alerts_once(symbols=["UPRO"])
        assert len(scan["events_created"]) == 1
        proc = w.process_pending_events()
        assert len(proc) == 1
        assert proc[0]["risk"]["deferred"] is True
        assert ib.placed == []  # Off-hours BUY NEVER sends MKT/OPG!

        # Advance into next RTH open + 60s -> revalidates and submits LMT/DAY
        clock.now = dt.datetime(2026, 12, 8, 14, 32, 0, tzinfo=dt.timezone.utc)
        proc_rth = w.process_pending_events()
        assert len(proc_rth) == 1 and len(ib.placed) == 1
        assert (ib.placed[0][1].orderType, ib.placed[0][1].tif) == ("LMT", "DAY")

        # INSUFFICIENT_DATA outcome & read-only Gateway 321 block
        w.llm_caller = _scripted_llm(
            [
                json.dumps(
                    {
                        "final": {
                            "outcome": "INSUFFICIENT_DATA",
                            "market_view": "No 1m bars available",
                            "decisions": [],
                            "no_trade_reason": "Intraday bars missing",
                        }
                    }
                )
            ]
        )
        w.receive_news_event({"id": "insuf_1", "source": "fed_press", "title": "Fed FOMC statement", "tickers": []})
        w.process_pending_events()
        code, decs = api.handle_request(
            method="GET",
            path="/api/desk/decisions",
            query={"outcome": ["INSUFFICIENT_DATA"]},
            body=None,
            store=store,
            cfg=cfg,
            market_data=md,
            clock=clock,
            kill_switch_path=tmp_path / "STOP_ORDERS",
            baseline_path=tmp_path / "baseline.json",
        )
        assert code == 200 and decs["count"] == 1

        # Read-only Gateway error 321 blocks submission cleanly
        ib_ro = MockIB(fail_readonly_321=True)
        ex_ro = ibkr.PaperExecutor(
            port=4002,
            expected_account="DU1234567",
            ib_factory=lambda: ib_ro,
            clock=clock,
            kill_switch_path=tmp_path / "STOP_ORDERS",
            baseline_path=tmp_path / "baseline.json",
            cfg=cfg,
            wait_seconds=0,
            lease_checker=lambda _now: None,  # explicit lease fence (no worker lease in this test)
        )
        rk_ro = risk.evaluate_and_reserve(
            research_run={"research_id": "res_ro321", "status": "OK", "started_utc": clock().isoformat(timespec="seconds")},
            event={"event_id": "ev_ro321", "event_type": "NEWS", "payload": {}},
            proposals=[{"symbol": "UPRO", "action": "BUY", "size_pct": 10, "holding_days": 1, "stop_pct": 5}],
            holdings_snapshot={
                "source": "ibkr_paper",
                "account": "DU****567",
                "account_exact": "DU1234567",
                "port": 4002,
                "readonly_only": False,
                "taken_utc": clock().isoformat(timespec="seconds"),
                "values": {"NetLiquidation": "100000", "AvailableFunds": "50000", "TotalCashValue": "50000"},
                "currency_info": {"base_currency": "USD", "fx_base_per_usd": "1", "native_values": {}},
                "positions": [],
                "open_orders": [],
            },
            market_data=md,
            store=store,
            cfg=cfg,
            now_utc=clock(),
            kill_switch_path=tmp_path / "STOP_ORDERS",
            baseline_path=tmp_path / "baseline.json",
        )
        assert len(rk_ro["intents"]) == 1
        ro_res = ex_ro.submit_order(rk_ro["intents"][0], store)
        assert ro_res["status"] == "BLOCKED" and "唯讀" in ro_res["messages"][0]


def test_ibhk_hkd_base_currency_fx_conversion_and_missing_fx_refusal(tmp_path):
    """Non-USD (HKD) base currency converts via $LEDGER-ExchangeRate; missing FX refuses unconverted values."""

    class HkdIB(MockIB):
        def __init__(self, with_fx: bool):
            super().__init__(accounts=("DU9999814",))
            self.with_fx = with_fx

        def accountSummary(self, acct):
            vals = {"NetLiquidation": "1000720.62", "TotalCashValue": "1000569.02", "AvailableFunds": "1000712.13"}
            return [SimpleNamespace(tag=k, value=v, currency="HKD") for k, v in vals.items()]

        def accountValues(self, acct):
            if not self.with_fx:
                return []
            return [SimpleNamespace(tag="$LEDGER-ExchangeRate", currency="USD", value="7.8354282")]

    ex_ok = ibkr.PaperExecutor(
        port=4002,
        expected_account="DU9999814",
        ib_factory=lambda: HkdIB(with_fx=True),
        kill_switch_path=tmp_path / "STOP_ORDERS",
        wait_seconds=0,
    )
    snap = ex_ok.fetch_snapshot()
    assert snap["currency_info"]["base_currency"] == "HKD"
    assert snap["values"]["NetLiquidation"] == D("127717.41")
    assert snap["values"]["AvailableFunds"] == D("127716.33")

    with store_mod.DeskStore(tmp_path / "hkd.db") as store:
        store.save_holdings_snapshot(snap)
        loaded = store.latest_holdings_snapshot()
        assert loaded["currency_info"]["base_currency"] == "HKD"
        assert str(loaded["values"]["NetLiquidation"]) == "127717.41"

    ex_bad = ibkr.PaperExecutor(
        port=4002,
        expected_account="DU9999814",
        ib_factory=lambda: HkdIB(with_fx=False),
        kill_switch_path=tmp_path / "STOP_ORDERS",
        wait_seconds=0,
    )
    snap_bad = ex_bad.fetch_snapshot()
    assert snap_bad["values"] == {}
    assert snap_bad["readonly_only"] is True
    assert "匯率" in snap_bad["connection_note"]


def test_daily_pnl_tracking_and_api(tmp_path):
    """Per-date daily P&L tracks Day 1 baseline, Day 2 gain, same-day update, Day 3 drop, and API endpoint."""
    cfg = settings.load()
    with store_mod.DeskStore(tmp_path / "pnl.db") as store:
        def snap(utc_iso: str, nlv: str) -> dict:
            return {
                "source": "ibkr_paper",
                "account": "DU****814",
                "port": 4002,
                "taken_utc": utc_iso,
                "connection_status": "CONNECTED",
                "readonly_only": False,
                "currency_info": {"base_currency": "USD", "fx_base_per_usd": "1", "native_values": {}},
                "values": {"NetLiquidation": nlv, "TotalCashValue": nlv, "AvailableFunds": nlv},
                "positions": [],
                "open_orders": [],
            }

        # Day 1 (2026-12-07 15:00 UTC = 10:00 ET) -> baseline 100000
        store.save_holdings_snapshot(snap("2026-12-07T15:00:00+00:00", "100000"))
        # Day 2 morning (2026-12-08 15:00 UTC) -> +5000 (+5.00%)
        store.save_holdings_snapshot(snap("2026-12-08T15:00:00+00:00", "105000"))
        # Day 2 afternoon same date -> updated to 104000 (+4000 / +4.00%), no duplicate row
        store.save_holdings_snapshot(snap("2026-12-08T19:30:00+00:00", "104000"))
        # Day 3 (2026-12-09 15:00 UTC) -> 101920 (-2080 / -2.00%, cum +1920 / +1.92%)
        store.save_holdings_snapshot(snap("2026-12-09T15:00:00+00:00", "101920"))

        code, payload = api.handle_request(
            method="GET",
            path="/api/desk/daily-pnl",
            query={"limit": ["30"]},
            body=None,
            store=store,
            cfg=cfg,
        )
        assert code == 200 and payload["count"] == 3
        d3, d2, d1 = payload["items"]
        assert d1["trade_date"] == "2026-12-07" and d1["daily_pnl_usd"] == "0.00"
        assert d2["trade_date"] == "2026-12-08" and d2["nlv_usd"] == "104000.00"
        assert d2["daily_pnl_usd"] == "4000.00" and d2["daily_pnl_pct"] == "4.00"
        assert d3["trade_date"] == "2026-12-09" and d3["daily_pnl_usd"] == "-2080.00" and d3["daily_pnl_pct"] == "-2.00"
        assert d3["cum_pnl_usd"] == "1920.00" and d3["cum_pnl_pct"] == "1.92"


def test_expanded_sources_macro_regime_analytics_exits_and_agent_tools(tmp_path):
    """Verifies expanded RSS/Massive sources, macro PIT, vol-scaled sizing, zero-lookahead signal stats, and exits."""
    cfg = settings.load()
    assert len(cfg["news"]["rss"]) >= 13
    assert "coindesk" in {r["name"] for r in cfg["news"]["rss"]}
    assert set(cfg["news"]["massive_tickers"]) >= {"SPY", "NVDA", "AMD", "SMH", "XLF", "XBI", "IWM", "XLE"}
    assert not {"IBIT", "ETHA"} & set(cfg["news"]["massive_tickers"])  # crypto funds left the universe 2026-12-18
    assert {"IBIT", "ETHA"} <= set(cfg["macro"]["symbols"])  # still market context only

    # Taxonomy maps FDA/EIA/BLS/Crypto headlines cleanly
    assert set(taxonomy.match_news({"title": "FDA grants accelerated drug approval", "tickers": []}, cfg)[0]) == {"LABU", "LABD"}
    assert set(taxonomy.match_news({"title": "EIA reports drop in crude oil inventories", "tickers": []}, cfg)[0]) == {"ERX", "ERY"}
    assert set(taxonomy.match_news({"title": "BLS CPI inflation cools below forecast", "tickers": []}, cfg)[0]) == {"UPRO", "SPXU", "TMF", "TMV"}
    assert set(taxonomy.match_news({"title": "30-year long bond auction draws weak demand", "tickers": []}, cfg)[0]) == {"TMF", "TMV"}
    # crypto funds left the universe 2026-12-18: crypto headlines map to no fund
    assert taxonomy.match_news({"title": "BlackRock IBIT spot Bitcoin ETF inflows surge", "tickers": []}, cfg)[0] == []
    assert taxonomy.match_news({"title": "Spot Ethereum ETF ETHA sees institutional demand", "tickers": ["ETHA"]}, cfg)[0] == []
    assert taxonomy.match_news({"title": "SEC issues new cryptocurrency custody guidance", "tickers": []}, cfg)[0] == []
    assert market_intel.resolve_underlying("TMF", cfg) == "TLT"
    assert market_intel.resolve_underlying("TMV", cfg) == "TLT"
    assert market_intel.resolve_underlying("AGQ", cfg) == "SLV"
    assert market_intel.resolve_underlying("ZSL", cfg) == "SLV"
    assert market_intel.resolve_underlying("BITU", cfg) == "BITU"  # outside the universe: returned unchanged
    assert news.SEC_ENTITY_TICKERS.get("coinbase global") == "COIN"
    assert news.SEC_ENTITY_TICKERS.get("microstrategy") == "MSTR"

    # Massive round-robin batching
    seen_paths: list[str] = []

    class FakeClient:
        def get(self, label, path, params):
            seen_paths.append(params["ticker"])
            return {"results": []}

    now = dt.datetime(2026, 12, 7, 15, 0, 0, tzinfo=dt.timezone.utc)
    news.poll_massive(cfg, FakeClient(), now, cursor=0, batch_size=3)
    news.poll_massive(cfg, FakeClient(), now, cursor=3, batch_size=3)
    assert len(seen_paths) == 6 and len(set(seen_paths)) == 6

    # Volatility-targeted sizing: high-vol series gets smaller suggested size than low-vol series
    calm = _make_daily_bars("ERX", n=40, base="50.00")
    wild = []
    d = dt.date(2026, 8, 10)
    px = D("40.00")
    idx = 0
    while len(wild) < 40:
        if d.weekday() < 5:
            c = px * (D("1.08") if idx % 2 == 0 else D("0.92"))
            wild.append(Bar(d, px, max(px, c) + D("1"), min(px, c) - D("1"), c, D("100000")))
            px = c
            idx += 1
        d += dt.timedelta(days=1)
    vp_calm = analytics.symbol_vol_profile(calm, 2, "LONG", max_position_pct=25, target_daily_risk_pct=0.75)
    vp_wild = analytics.symbol_vol_profile(wild, 3, "LONG", max_position_pct=25, target_daily_risk_pct=0.75)
    assert vp_wild["suggested_max_pct"] < vp_calm["suggested_max_pct"]

    # Macro PIT & /api/desk/regime
    with store_mod.DeskStore(tmp_path / "exp.db") as store:
        m1 = macro.fetch_macro_snapshot(
            cfg,
            now_utc=dt.datetime(2026, 12, 7, 14, 0, tzinfo=dt.timezone.utc),
            fetcher=lambda syms: {"^VIX": {"close": "24.5", "chg_1d_pct": "8.0"}, "^TNX": {"close": "4.2", "chg_1d_pct": "1.0"}},
        )
        m2_future = macro.fetch_macro_snapshot(
            cfg,
            now_utc=dt.datetime(2026, 12, 8, 14, 0, tzinfo=dt.timezone.utc),
            fetcher=lambda syms: {"^VIX": {"close": "35.0", "chg_1d_pct": "40.0"}},
        )
        assert m1["regime"] == "ELEVATED" and m2_future["regime"] == "STRESS"
        store.save_macro_snapshot(m1)
        store.save_macro_snapshot(m2_future)
        pit = store.get_macro_snapshot_pit(as_of_utc=dt.datetime(2026, 12, 7, 15, 0, tzinfo=dt.timezone.utc))
        assert pit["vix"] == "24.5" and pit["regime"] == "ELEVATED"

        # Agent uses get_market_regime & get_signal_stats
        bars_map = _universe_bars()
        md = MarketDataService(store=store, daily_bars_override=bars_map)
        w = worker.DeskWorker(
            cfg=cfg,
            store=store,
            market_data=md,
            executor=None,
            llm_caller=_scripted_llm(
                [
                    json.dumps({"tool": "get_market_regime", "args": {}, "why": "check VIX"}),
                    json.dumps({"tool": "get_signal_stats", "args": {"symbol": "SOXL"}, "why": "check vol sizing"}),
                    json.dumps(
                        {
                            "final": {
                                "outcome": "HOLD",
                                "market_view": "VIX elevated",
                                "decisions": [],
                                "no_trade_reason": "Wait for calmer vol.",
                            }
                        }
                    ),
                ]
            ),
            clock=FakeClock(dt.datetime(2026, 12, 7, 15, 0, 0, tzinfo=dt.timezone.utc)),
            kill_switch_path=tmp_path / "STOP_ORDERS",
            baseline_path=tmp_path / "baseline.json",
        )
        w.receive_news_event({"id": "macro_1", "source": "bls_news", "title": "BLS CPI cools", "tickers": []})
        proc = w.process_pending_events()[0]
        assert [tc["tool_name"] for tc in proc["research"]["tool_calls"]] == ["get_market_regime", "get_signal_stats"]

        # Position exit monitor: STOP_LOSS & TIME_STOP enqueued idempotently
        store.reserve_and_create_order(
            _test_only_skip_buy_caps=True,  # a direct store call: the Phase 4 caps are tested elsewhere
            risk_row={
                "risk_id": "rk_ex1",
                "research_id": proc["research"]["research_id"],
                "event_id": proc["event_id"],
                "intent_key": "ex_test:SOXS:BUY",
                "symbol": "SOXS",
                "action": "BUY",
                "execution_policy": "INTRADAY_LMT",
                "checked_utc": now,
                "reasons": [],
            },
            intent_key="ex_test:SOXS:BUY",
            order_ref="desk:res_ex:SOXS:BUY",
            account_masked="DU****814",
            port=4002,
            symbol="SOXS",
            action="BUY",
            order_type="LMT",
            tif="DAY",
            sizing_price=D("50"),
            decision_ref_price=D("50"),
            limit_price=D("50.10"),
            nlv=D("100000"),
            available_funds=D("50000"),
            held_qty=D("0"),
            broker_open_orders=[],
            requested_size_pct=D("5"),
            proposed_qty=None,
            max_symbol_pct=25,
            max_total_buy_pct=100,
            now_utc=dt.datetime(2026, 12, 1, 15, 0, 0, tzinfo=dt.timezone.utc),
            cancel_after_utc=None,
            target_session_date=None,
        )
        store.record_fill(
            fill_id="fl_ex1",
            order_ref="desk:res_ex:SOXS:BUY",
            filled_qty=100,
            fill_price=D("50.00"),
            fill_utc=dt.datetime(2026, 12, 1, 15, 1, 0, tzinfo=dt.timezone.utc),
        )
        ex_events = exits.check_position_exits(
            holdings_snapshot={"positions": [{"symbol": "SOXS", "quantity": "100", "avg_cost": "50.00"}]},
            store=store,
            market_data=md,
            cfg=cfg,
            now_utc=dt.datetime(2026, 12, 7, 15, 0, 0, tzinfo=dt.timezone.utc),
        )
        codes = {e["reason_code"] for e in ex_events}
        assert {"STOP_LOSS", "TIME_STOP"} <= codes
        # Re-checking same NY date does not enqueue duplicates
        assert exits.check_position_exits(
            holdings_snapshot={"positions": [{"symbol": "SOXS", "quantity": "100", "avg_cost": "50.00"}]},
            store=store,
            market_data=md,
            cfg=cfg,
            now_utc=dt.datetime(2026, 12, 7, 15, 5, 0, tzinfo=dt.timezone.utc),
        ) == []

        code, reg_payload = api.handle_request(
            method="GET",
            path="/api/desk/regime",
            query={},
            body=None,
            store=store,
            cfg=cfg,
            market_data=md,
        )
        assert code == 200 and reg_payload["data_sources"]["rss_count"] >= 13
        assert len(reg_payload["diagnostics"]["etfs"]) == len(cfg["etfs"])
        assert {"GLD", "UGL", "GLL", "SLV", "AGQ", "ZSL"} <= {e["symbol"] for e in reg_payload["diagnostics"]["etfs"]}


def test_llm_anthropic_and_poe_api_providers_and_auto_resolution(monkeypatch):
    """Verifies direct Anthropic API, Poe API, secret scrubbing, and auto provider resolution."""
    seen: list[dict] = []

    class FakeResp:
        def __init__(self, body: dict):
            self._raw = json.dumps(body).encode("utf-8")

        def read(self, n):
            return self._raw

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake_opener(req, timeout):
        seen.append(
            {
                "url": req.full_url,
                "headers": {k.lower(): v for k, v in req.header_items()},
                "body": json.loads(req.data.decode("utf-8")),
            }
        )
        if "anthropic.com" in req.full_url:
            return FakeResp({"model": "claude-sonnet-4-5", "content": [{"type": "text", "text": '{"final":{"decisions":[]}}'}]})
        return FakeResp({"model": "Claude-Sonnet-4.5", "choices": [{"message": {"content": '{"final":{"decisions":[]}}'}}]})

    res_a = llm.call_anthropic_api("sys", "usr", "claude-sonnet-4-5", 30, api_key="sk-ant-secret", opener=fake_opener)
    assert res_a["models"] == ["claude-sonnet-4-5"] and '"final"' in res_a["text"]
    assert seen[-1]["headers"]["x-api-key"] == "sk-ant-secret"

    res_p = llm.call_poe_api("sys", "usr", "Claude-Sonnet-4.5", 30, api_key="poe-secret-xyz", opener=fake_opener)
    assert res_p["models"] == ["Claude-Sonnet-4.5"] and '"final"' in res_p["text"]
    assert seen[-1]["headers"]["authorization"] == "Bearer poe-secret-xyz"

    # Error scrubbing: key never leaks into exception messages
    def boom_opener(req, timeout):
        raise OSError("failed using key poe-secret-xyz")

    try:
        llm.call_poe_api("sys", "usr", api_key="poe-secret-xyz", opener=boom_opener)
    except RuntimeError as exc:
        assert "poe-secret-xyz" not in str(exc) and "<redacted>" in str(exc)

    # Default config uses claude_cli first as configured
    cfg = settings.load()
    for k in (*llm.ANTHROPIC_KEY_ENVS, *llm.POE_KEY_ENVS, *llm.DEEPSEEK_KEY_ENVS, *llm.QWEN_KEY_ENVS):
        monkeypatch.delenv(k, raising=False)
    default_info = llm.active_provider_info(cfg)
    assert default_info["configured_mode"] == "claude_cli"
    assert default_info["effective_provider"] == "claude_cli"

    # Explicit "api" mode: ANTHROPIC_API_KEY > POE_API_KEY > unconfigured (never falls back to claude_cli)
    cfg_api = {**cfg, "llm": {**cfg["llm"], "provider": "api"}}
    unconf = llm.active_provider_info(cfg_api)
    assert unconf["configured_mode"] == "api"
    assert unconf["effective_provider"] == "unconfigured"
    assert unconf["key_or_cli_present"] is False
    with pytest.raises(RuntimeError, match="claude_cli disabled"):
        llm.make_caller(cfg_api)

    # Explicit "auto" retains opt-in claude_cli fallback
    cfg_auto = {**cfg, "llm": {**cfg["llm"], "provider": "auto"}}
    assert llm.active_provider_info(cfg_auto)["effective_provider"] == "claude_cli"

    monkeypatch.setenv("POE_API_KEY", "p123")
    assert llm.active_provider_info(cfg_api)["effective_provider"] == "poe_api"

    monkeypatch.setenv("ANTHROPIC_API_KEY", "a123")
    assert llm.active_provider_info(cfg_api)["effective_provider"] == "anthropic_api"
    assert callable(llm.make_caller(cfg_api))


def test_local_env_loader_and_worker_fail_fast_without_api_key(tmp_path, monkeypatch):
    """Local .env parsing respects existing env vars, and worker fails fast without burning PENDING events."""
    env_file = tmp_path / ".env"
    env_file.write_text(
        "# comment line\n"
        "\n"
        "DESK_TEST_ONE=\"val_one\"\n"
        "export DESK_TEST_TWO='val_two'\n"
        "DESK_TEST_EXISTING=from_file\n",
        encoding="utf-8-sig",
    )
    monkeypatch.delenv("DESK_TEST_ONE", raising=False)
    monkeypatch.delenv("DESK_TEST_TWO", raising=False)
    monkeypatch.setenv("DESK_TEST_EXISTING", "from_shell")
    assert settings.load_local_env(env_file) is True
    assert os.environ["DESK_TEST_ONE"] == "val_one"
    assert os.environ["DESK_TEST_TWO"] == "val_two"
    assert os.environ["DESK_TEST_EXISTING"] == "from_shell"
    os.environ.pop("DESK_TEST_ONE", None)
    os.environ.pop("DESK_TEST_TWO", None)

    # Worker fail-fast check in "api" mode: no API keys -> exit 2, .env template created, PENDING event untouched
    for k in (*llm.ANTHROPIC_KEY_ENVS, *llm.POE_KEY_ENVS, *llm.DEEPSEEK_KEY_ENVS, *llm.QWEN_KEY_ENVS):
        monkeypatch.delenv(k, raising=False)
    real_cfg = settings.load()
    api_cfg = {**real_cfg, "llm": {**real_cfg["llm"], "provider": "api"}}
    monkeypatch.setattr(settings, "load", lambda: api_cfg)
    db_path = tmp_path / "desk.db"
    template_env = tmp_path / "local.env"
    monkeypatch.setattr(settings, "DB_PATH", db_path)
    monkeypatch.setattr(settings, "ENV_FILE", template_env)
    with store_mod.DeskStore(db_path) as store:
        inserted, ev_id = store.ingest_news_item(
            item={
                "id": "n_keep_pending",
                "source": "cnbc_top",
                "title": "Nvidia announces chip update",
                "url": "https://example.com/n1",
                "published_utc": "2026-12-07T15:00:00+00:00",
                "received_utc": "2026-12-07T15:00:05+00:00",
                "tickers": ["NVDA"],
                "transport": "poll",
            },
            mapped_etfs=["SOXL", "SOXS"],
            match_reasons={"SOXL": "ticker:NVDA"},
            now_utc=dt.datetime(2026, 12, 7, 15, 0, 5, tzinfo=dt.timezone.utc),
            market_session="RTH",
        )
        assert inserted and ev_id

    lines: list[str] = []
    monkeypatch.setattr(settings, "LOGS", tmp_path / "logs")  # worker_cmd configures logging: never the real logs/desk
    pkg_logger = logging.getLogger("event_desk")
    saved = (list(pkg_logger.handlers), pkg_logger.propagate, pkg_logger.level)
    try:
        rc = desk_cli.worker_cmd(["--once", "--no-news", "--no-submit"], out=lines.append)
    finally:  # undo configure_logging so later tests' caplog still sees event_desk records
        for h in [h for h in pkg_logger.handlers if h not in saved[0]]:
            pkg_logger.removeHandler(h)
            h.close()
        pkg_logger.propagate, pkg_logger.level = saved[1], saved[2]
    assert rc == 2
    assert template_env.exists()
    assert any("claude_cli fallback is disabled" in msg for msg in lines)
    with store_mod.DeskStore(db_path) as store:
        row = store._conn.execute("SELECT status FROM events WHERE event_id = ?", (ev_id,)).fetchone()
        assert row is not None and row["status"] == "PENDING"


def _make_trend_daily(n: int, start: float, step: float) -> list[Bar]:
    out: list[Bar] = []
    d = dt.date(2026, 8, 10)
    while len(out) < n:
        if d.weekday() < 5:
            c = round(start + step * len(out), 2)
            out.append(Bar(d, D(f"{c - 0.1:.2f}"), D(f"{c + 0.3:.2f}"), D(f"{c - 0.3:.2f}"), D(f"{c:.2f}"), D("100000")))
        d += dt.timedelta(days=1)
    return out


def _make_trend_intraday(start_utc: dt.datetime, step_minutes: int, prices: list[float], *, last_low_dip: float | None = None):
    bars = []
    for i, px in enumerate(prices):
        t = start_utc + dt.timedelta(minutes=step_minutes * i)
        o = px - 0.15
        c = px
        lo = (px - 0.25) if not (i == len(prices) - 1 and last_low_dip is not None) else last_low_dip
        hi = px + 0.20
        if i == len(prices) - 1 and last_low_dip is not None:
            o = px - 0.30  # strong bullish reclaim candle
        bars.append(
            {
                "bar_utc": t.isoformat(timespec="seconds"),
                "open": f"{o:.2f}",
                "high": f"{hi:.2f}",
                "low": f"{lo:.2f}",
                "close": f"{c:.2f}",
                "volume": "10000",
            }
        )
    return bars


def test_mtf_analysis_alignments_and_replay_isolation(tmp_path):
    """Verifies 1D+1H+5m 20MA alignment states and strict replay/PIT bar isolation."""
    as_of = dt.datetime(2026, 12, 7, 15, 30, 0, tzinfo=dt.timezone.utc)
    daily_up = _make_trend_daily(70, start=25.0, step=0.25)
    daily_down = _make_trend_daily(70, start=45.0, step=-0.25)

    h1_up = _make_trend_intraday(dt.datetime(2026, 12, 2, 14, 30, tzinfo=dt.timezone.utc), 60, [36.0 + i * 0.2 for i in range(30)])
    h1_down = _make_trend_intraday(dt.datetime(2026, 12, 2, 14, 30, tzinfo=dt.timezone.utc), 60, [32.0 - i * 0.2 for i in range(30)])

    # 5m pullback reclaim: 25 rising bars (~40.0..42.4) where SMA20 ~ 41.35 and last bar dips below SMA20 then closes above it
    m5_base = [40.0 + i * 0.1 for i in range(24)] + [41.70]
    m5_pullback = _make_trend_intraday(
        dt.datetime(2026, 12, 7, 13, 25, tzinfo=dt.timezone.utc),
        5,
        m5_base,
        last_low_dip=41.10,
    )
    res_pb = mtf.analyze_mtf("SOXL", daily_up, h1_up, m5_pullback, as_of_utc=as_of)
    assert res_pb["alignment"] == "PULLBACK_LONG"
    assert res_pb["setup_code"] == "MTF_PULLBACK_LONG"
    assert res_pb["timeframes"]["5m"]["pullback_state"] == "PULLBACK_RECLAIM_LONG"

    # Overextended 5m spike (>1.5% above 20MA)
    m5_spike = _make_trend_intraday(
        dt.datetime(2026, 12, 7, 13, 25, tzinfo=dt.timezone.utc),
        5,
        [40.0 + i * 0.05 for i in range(24)] + [43.50],
    )
    res_ext = mtf.analyze_mtf("SOXL", daily_up, h1_up, m5_spike, as_of_utc=as_of)
    assert res_ext["alignment"] == "OVEREXTENDED" and res_ext["setup_code"] is None

    # Bear alignment and counter-trend detection
    m5_down = _make_trend_intraday(
        dt.datetime(2026, 12, 7, 13, 25, tzinfo=dt.timezone.utc),
        5,
        [30.0 - i * 0.1 for i in range(25)],
    )
    res_bear = mtf.analyze_mtf("SOXS", daily_down, h1_down, m5_down, as_of_utc=as_of)
    assert res_bear["alignment"] == "ALIGNED_BEAR"

    res_ct = mtf.analyze_mtf("SOXS", daily_down, h1_down, m5_pullback, as_of_utc=as_of)
    assert res_ct["alignment"] == "COUNTER_TREND"

    # Insufficient data when bars < 20
    res_ins = mtf.analyze_mtf("SOXL", daily_up, h1_up[:5], m5_pullback, as_of_utc=as_of)
    assert res_ins["alignment"] == "INSUFFICIENT_DATA"

    # Replay isolation: never hits fetcher and never leaks future bars
    called = []
    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        store.upsert_mtf_bars(
            "SOXL",
            "5m",
            m5_pullback + [
                {
                    "bar_utc": "2026-12-07T18:00:00+00:00",
                    "open": "50.00",
                    "high": "50.50",
                    "low": "49.80",
                    "close": "50.20",
                    "volume": "99999",
                }
            ],
            "cached_fixture",
            True,
            as_of,
        )
        md = MarketDataService(
            store=store,
            timeframe_fetcher=lambda s, tf: called.append((s, tf)),
            fallback_timeframe_fetcher=lambda s, tf: called.append(("fb", s, tf)),
        )
        pit = md.get_timeframe_bars("SOXL", "5m", as_of, limit=50, as_of_utc=as_of, is_replay=True)
        assert called == []
        assert pit.available is True
        assert all(b["bar_utc"] <= as_of.isoformat(timespec="seconds") for b in pit.bars)


def test_mtf_worker_scanner_ai_tool_risk_and_chart_api(tmp_path, monkeypatch):
    """End-to-end RTH MTF_SETUP scan -> cooldown -> AI get_mtf_summary -> INTRADAY_LMT order -> Chart/MTF API."""
    cfg = _setup_cfg(tmp_path, monkeypatch)
    clock = FakeClock(dt.datetime(2026, 12, 7, 12, 0, 0, tzinfo=dt.timezone.utc))  # Pre-market
    bars_map = _universe_bars()
    bars_map["SOXL"] = _make_trend_daily(70, start=25.0, step=0.25)

    h1_up = _make_trend_intraday(dt.datetime(2026, 12, 2, 14, 30, tzinfo=dt.timezone.utc), 60, [36.0 + i * 0.2 for i in range(30)])
    m5_pullback = _make_trend_intraday(
        dt.datetime(2026, 12, 7, 13, 0, tzinfo=dt.timezone.utc),
        5,
        [40.0 + i * 0.1 for i in range(24)] + [41.70],
        last_low_dip=41.10,
    )

    def fake_tf_fetcher(sym: str, tf: str) -> IntradayBarsResult:
        if sym == "SOXL" and tf == "1h":
            return IntradayBarsResult(sym, tf, True, False, "ibkr_paper", "America/New_York", clock().isoformat(timespec="seconds"), "", h1_up)
        if sym == "SOXL" and tf == "5m":
            return IntradayBarsResult(sym, tf, True, False, "ibkr_paper", "America/New_York", clock().isoformat(timespec="seconds"), "", m5_pullback)
        return IntradayBarsResult(sym, tf, False, True, "ibkr_paper", "America/New_York", clock().isoformat(timespec="seconds"), "no fixture", [])

    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        ib = MockIB(quote_by_sym={"SOXL": (41.68, 41.70, 41.69)})
        ex = ibkr.PaperExecutor(
            port=4002,
            expected_account="DU1234567",
            ib_factory=lambda: ib,
            clock=clock,
            kill_switch_path=tmp_path / "STOP_ORDERS",
            wait_seconds=0,
            lease_checker=lambda _now: None,  # explicit lease fence (no worker lease in this test)
        )
        md = MarketDataService(
            store=store,
            quote_fetcher=ex.fetch_quote,
            daily_bars_override=bars_map,
            timeframe_fetcher=fake_tf_fetcher,
        )
        caller = _scripted_llm(
            [
                json.dumps({"tool": "get_mtf_summary", "args": {"symbol": "SOXL"}, "why": "check 1D/1H/5m 20MA resonance"}),
                json.dumps({"tool": "get_bars", "args": {"symbol": "SOXL", "timeframe": "5m", "n": 30}, "why": "inspect 5m bars"}),
                json.dumps({"tool": "get_quote", "args": {"symbol": "SOXL"}, "why": "fresh NBBO"}),
                json.dumps(
                    {
                        "final": {
                            "outcome": "OK",
                            "market_view": "SOXL aligned on 1D/1H with 5m 20MA reclaim",
                            "decisions": [
                                {
                                    "symbol": "SOXL",
                                    "action": "BUY",
                                    "size_pct": 8,
                                    "holding_days": 2,
                                    "stop_pct": 5,
                                    "conviction": 0.72,
                                    "evidence": ["MTF_PULLBACK_LONG"],
                                    "rationale": "1D/1H bullish 20MA alignment with 5m pullback reclaim.",
                                }
                            ],
                            "no_trade_reason": None,
                        }
                    }
                ),
            ]
        )
        w = worker.DeskWorker(
            cfg=cfg,
            store=store,
            market_data=md,
            executor=ex,
            llm_caller=caller,
            clock=clock,
            kill_switch_path=tmp_path / "STOP_ORDERS",
            baseline_path=tmp_path / "baseline.json",
        )

        # Pre-market skips MTF scanner
        pre_res = w.scan_mtf_setups_once(symbols=["SOXL"])
        assert pre_res["skipped"] is True and pre_res["events_created"] == []

        # Move into RTH (15:05 UTC = 10:05 ET) -> creates MTF_SETUP event
        clock.advance(hours=3, minutes=5)
        rth_res = w.scan_mtf_setups_once(symbols=["SOXL"])
        assert len(rth_res["events_created"]) == 1

        # Cooldown blocks duplicate setup event within 60 min
        clock.advance(minutes=10)
        dup_res = w.scan_mtf_setups_once(symbols=["SOXL"])
        assert dup_res["events_created"] == []

        # Worker executes AI research (calling get_mtf_summary) and submits INTRADAY_LMT order
        proc = w.process_pending_events()
        assert len(proc) == 1
        assert [tc["tool_name"] for tc in proc[0]["research"]["tool_calls"]] == ["get_mtf_summary", "get_bars", "get_quote"]
        assert len(proc[0]["orders"]) == 1
        assert proc[0]["orders"][0]["order_type"] == "LMT"
        assert proc[0]["risk"]["risk_checks"][0]["execution_policy"] == "INTRADAY_LMT"

        # Chart API supports 5m and 1h with sma20, mtf summary, and MTF_SETUP marker
        code5, chart5 = api.handle_request(
            method="GET",
            path="/api/desk/chart",
            query={"symbol": ["SOXL"], "timeframe": ["5m"], "limit": ["40"]},
            body=None,
            store=store,
            cfg=cfg,
            market_data=md,
            clock=clock,
        )
        assert code5 == 200 and chart5["available"] is True and chart5["timeframe"] == "5m"
        assert chart5["bars"][-1]["sma20"] is not None
        assert chart5["mtf"]["setup_code"] == "MTF_PULLBACK_LONG"
        assert any(m["kind"] == "MTF_SETUP" for m in chart5["markers"])

        code1h, chart1h = api.handle_request(
            method="GET",
            path="/api/desk/chart",
            query={"symbol": ["SOXL"], "timeframe": ["1h"], "limit": ["40"]},
            body=None,
            store=store,
            cfg=cfg,
            market_data=md,
            clock=clock,
        )
        assert code1h == 200 and chart1h["available"] is True and chart1h["bars"][-1]["sma20"] is not None

        code_m, mtf_payload = api.handle_request(
            method="GET",
            path="/api/desk/mtf",
            query={"symbol": ["SOXL"]},
            body=None,
            store=store,
            cfg=cfg,
            market_data=md,
            clock=clock,
        )
        assert code_m == 200 and mtf_payload["setup_code"] == "MTF_PULLBACK_LONG"


def test_stale_news_filter_gold_silver_daily_refresh_and_kline_change_review(tmp_path, monkeypatch, caplog):
    """Stale >24h news stays searchable without triggering AI; Gold/Silver map cleanly; worker refreshes daily bars."""
    cfg = _setup_cfg(tmp_path, monkeypatch)
    prices_dir = tmp_path / "prices"
    prices_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(settings, "PRICES", prices_dir)

    # Seed 69 daily bars up to 2026-12-04 (so 2026-12-07 closed bar is missing/stale)
    now_t = dt.datetime(2026, 12, 8, 3, 40, 0, tzinfo=dt.timezone.utc)
    clock = FakeClock(now_t)
    target_date = settings.latest_closed_session(now_t)
    assert target_date == dt.date(2026, 12, 7)

    flat_bars = _make_daily_bars("FLAT", n=69)
    trend_bars = _make_trend_daily(69, start=25.0, step=0.25)
    assert flat_bars[-1].d < target_date
    for e in cfg["etfs"]:
        data.save(e.symbol, trend_bars if e.symbol == "GLD" else flat_bars, now_t - dt.timedelta(days=1))

    # Next closed bar on 2026-12-07 triggers BREAKOUT_20D + VOLUME_SURGE for GLD; neutral bar for others
    breakout_bar = Bar(target_date, D("42.50"), D("45.00"), D("42.20"), D("44.80"), D("500000"))
    flat_next = Bar(target_date, D("40.00"), D("40.95"), D("39.35"), D("40.02"), D("100000"))

    def fake_yf_daily(sym: str, start: dt.date, tgt: dt.date) -> list[Bar]:
        if sym == "GLD":
            return trend_bars + [breakout_bar]
        return flat_bars + [flat_next]

    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        md = MarketDataService(store=store)
        hold_reply = json.dumps(
            {
                "final": {
                    "outcome": "HOLD",
                    "market_view": "Reviewed K-line breakout alert.",
                    "decisions": [
                        {
                            "symbol": "GLD",
                            "action": "HOLD",
                            "size_pct": 0,
                            "holding_days": 1,
                            "stop_pct": 0,
                            "conviction": 0.4,
                            "evidence": ["BREAKOUT_20D"],
                            "rationale": "Hold review",
                        }
                    ],
                    "no_trade_reason": "Observing breakout.",
                }
            }
        )
        caller = _scripted_llm([hold_reply] * 6)
        w = worker.DeskWorker(
            cfg=cfg,
            store=store,
            market_data=md,
            executor=None,
            llm_caller=caller,
            clock=clock,
            kill_switch_path=tmp_path / "STOP_ORDERS",
            baseline_path=tmp_path / "baseline.json",
        )

        # 1) Stale >24h news is saved to news_items (AI can still query via search_news) but triggers NO event
        stale_res = w.receive_news_event(
            {
                "id": "old_gold_1",
                "source": "cnbc_markets",
                "title": "Spot gold rallies in historic bullion move",
                "published_utc": (now_t - dt.timedelta(hours=30)).isoformat(timespec="seconds"),
                "tickers": ["GLD"],
            },
            transport="poll",
        )
        assert stale_res["inserted"] is True
        assert stale_res["event_id"] is None
        assert {"GLD", "UGL", "GLL"} <= set(stale_res["mapped_etfs"])
        found_pit = news.query_news_pit(store, now_t, query="bullion", hours=48, limit=10)
        assert len(found_pit) == 1 and found_pit[0]["id"] == "old_gold_1"

        # 2) Fresh Gold & Silver news DO trigger events mapped to GLD/UGL/GLL and SLV/AGQ/ZSL
        fresh_gold = w.receive_news_event(
            {
                "id": "fresh_gold_1",
                "source": "cnbc_markets",
                "title": "Gold prices jump on central bank demand",
                "published_utc": (now_t - dt.timedelta(minutes=20)).isoformat(timespec="seconds"),
                "tickers": [],
            },
            transport="poll",
        )
        fresh_silver = w.receive_news_event(
            {
                "id": "fresh_silver_1",
                "source": "cnbc_markets",
                "title": "Silver prices surge on industrial shortage",
                "published_utc": (now_t - dt.timedelta(minutes=10)).isoformat(timespec="seconds"),
                "tickers": ["SLV"],
            },
            transport="poll",
        )
        assert fresh_gold["event_id"] is not None and {"GLD", "UGL", "GLL"} == set(fresh_gold["mapped_etfs"])
        assert fresh_silver["event_id"] is not None and {"SLV", "AGQ", "ZSL"} == set(fresh_silver["mapped_etfs"])

        # 3) Automatic daily price refresh downloads missing 2026-12-07 bars and is idempotent afterward
        rf1 = w.refresh_daily_prices_once(fetcher=fake_yf_daily)
        assert len(rf1["updated"]) == len(cfg["etfs"])
        assert data.load("GLD")[-1].d == target_date
        rf2 = w.refresh_daily_prices_once(fetcher=fake_yf_daily)
        assert rf2["updated"] == []

        # 4) Continuous K-line scan in run_forever queues LLM review once, then ignores unchanged alerts
        monkeypatch.setattr(news, "poll_rss", lambda *a, **kw: ([], {}))
        monkeypatch.setattr(news, "poll_sec_edgar_8k", lambda *a, **kw: ([], {"sec_edgar_8k": "stub"}))
        monkeypatch.setattr(news, "poll_finnhub", lambda *a, **kw: ([], {"finnhub": "stub"}))
        monkeypatch.setattr(w, "poll_macro_once", lambda *a, **kw: {"status": "OK"})
        monkeypatch.setattr(w, "scan_mtf_setups_once", lambda *a, **kw: {"scanned": 0, "events_created": []})
        with caplog.at_level(logging.INFO, logger="event_desk.worker"):
            w.run_forever(once=True, no_submit=True)
        worker_lines = [r.getMessage() for r in caplog.records if r.name == "event_desk.worker"]
        assert worker_lines[0].startswith("worker started: pid=") and " once no-submit" in worker_lines[0]
        assert "watch_cap=20 " in worker_lines[0] and " prompt=desk-agent-v" in worker_lines[0]
        assert any(" KLINE_ALERT -> research res_" in m and " no-submit" in m for m in worker_lines)
        assert worker_lines[-1] == "worker stopped"
        kline_runs_1 = store._conn.execute(
            "SELECT research_id, target_symbols_json FROM research_runs WHERE trigger_type = 'KLINE_ALERT'"
        ).fetchall()
        assert len(kline_runs_1) == 1 and "GLD" in kline_runs_1[0]["target_symbols_json"]

        # Second cycle with no bar/alert changes creates ZERO duplicate KLINE_ALERT runs
        w.run_forever(once=True, no_submit=True)
        after_cnt = store._conn.execute("SELECT COUNT(*) FROM research_runs WHERE trigger_type = 'KLINE_ALERT'").fetchone()[0]
        assert after_cnt == 1

        # When a new alert change happens on GLD (e.g. a new bar on next trading day), LLM reviews it again
        next_day = dt.date(2026, 12, 8)
        data.save("GLD", trend_bars + [breakout_bar, Bar(next_day, D("44.90"), D("46.50"), D("44.80"), D("46.20"), D("600000"))], now_t)
        kl_new = w.scan_kline_alerts_once(symbols=["GLD"])
        assert len(kl_new["events_created"]) == 1


def test_expanded_data_sources_sec8k_finnhub_fred_vix_term_and_macro_calendar(tmp_path, monkeypatch):
    """Verifies SEC EDGAR 8-K Atom, Finnhub header auth & scrubbing, FRED/VIX3M/Gold-Silver macro, and PIT macro calendar + AI tool."""
    cfg = _setup_cfg(tmp_path, monkeypatch)
    now_t = dt.datetime(2026, 12, 8, 20, 0, 0, tzinfo=dt.timezone.utc)

    # 1) 17 RSS feeds configured (including Gold/Commodities feeds)
    rss_names = {f["name"] for f in cfg["news"]["rss"]}
    assert len(rss_names) >= 17
    assert {"investing_commodities", "investing_markets", "investing_economy", "seekingalpha_currents"} <= rss_names

    # 2) SEC EDGAR 8-K Atom parsing & constituent filtering
    atom_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <feed xmlns="http://www.w3.org/2005/Atom">
      <entry>
        <title>8-K - NVIDIA CORP (0001045810) (Filer)</title>
        <link href="https://www.sec.gov/Archives/edgar/data/1045810/0001.htm"/>
        <updated>2026-12-08T19:45:00Z</updated>
        <summary>Filed 2026-12-08 Item 2.02 Results of Operations</summary>
      </entry>
      <entry>
        <title>8-K - NEWMONT Corp /DE/ (0001164727) (Filer)</title>
        <link href="https://www.sec.gov/Archives/edgar/data/1164727/0002.htm"/>
        <updated>2026-12-08T19:40:00Z</updated>
        <summary>Filed 2026-12-08 Material Event</summary>
      </entry>
      <entry>
        <title>8-K - TINY UNKNOWN MICROCAP INC (0009999999) (Filer)</title>
        <link href="https://www.sec.gov/Archives/edgar/data/9999999/0003.htm"/>
        <updated>2026-12-08T19:30:00Z</updated>
        <summary>Ignored unrelated entity</summary>
      </entry>
    </feed>"""

    class FakeHttpResp:
        def __init__(self, raw: bytes, headers: dict | None = None):
            self._raw = raw
            self.headers = headers or {}

        def read(self, n=-1):
            return self._raw

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    sec_items, sec_status = news.poll_sec_edgar_8k(
        cfg,
        now_t,
        opener=lambda req, timeout: FakeHttpResp(atom_xml, {"ETag": '"sec1"'}),
    )
    assert len(sec_items) == 2
    assert sec_items[0]["tickers"] == ["NVDA"] and sec_items[1]["tickers"] == ["NEM"]
    assert "ok: 2" in sec_status["sec_edgar_8k"]

    # 3) Finnhub: disabled without key; uses X-Finnhub-Token header & scrubs secret on error
    for k in settings.FINNHUB_KEY_ENVS:
        monkeypatch.delenv(k, raising=False)
    fh_off, fh_st_off = news.poll_finnhub(cfg, now_t)
    assert fh_off == [] and "disabled" in fh_st_off["finnhub"]

    seen_headers: list[tuple[str, dict]] = []

    def fake_fh_opener(req, timeout):
        seen_headers.append((req.full_url, {k.lower(): v for k, v in req.header_items()}))
        if "company-news" in req.full_url:
            raise OSError("boom fh-secret-token-xyz")
        payload = [
            {
                "headline": "Silver demand jumps on solar boom",
                "url": "https://ex.com/s1",
                "source": "Reuters",
                "datetime": 1796759000,
                "related": "SLV",
            }
        ]
        return FakeHttpResp(json.dumps(payload).encode("utf-8"))

    fh_items, fh_st = news.poll_finnhub(cfg, now_t, api_key="fh-secret-token-xyz", opener=fake_fh_opener)
    assert len(fh_items) == 1 and fh_items[0]["tickers"] == ["SLV"]
    assert all(h["x-finnhub-token"] == "fh-secret-token-xyz" and "fh-secret-token-xyz" not in u for u, h in seen_headers)
    assert all("fh-secret-token-xyz" not in v for v in fh_st.values())

    # 4) Macro upgrades: VIX/VIX3M backwardation, Gold/Silver ratio, FRED public CSV & FRED API
    fred_csv_opener = lambda req, timeout: FakeHttpResp(  # noqa: E731
        b"observation_date,VAL\n2026-12-04,2.90\n" if "DFII10" in req.full_url else b"observation_date,VAL\n2026-12-07,2.12\n"
    )
    fred_res, fred_src = macro.fetch_fred_series(["DFII10", "T10YIE"], now_utc=now_t, api_key="", opener=fred_csv_opener)
    assert fred_src == "fred_public_csv" and fred_res["DFII10"]["value"] == "2.90" and fred_res["T10YIE"]["value"] == "2.12"

    snap = macro.fetch_macro_snapshot(
        cfg,
        now_utc=now_t,
        fetcher=lambda syms: {
            "^VIX": {"close": "28.50", "chg_1d_pct": "12.0"},
            "^VIX3M": {"close": "25.00", "chg_1d_pct": "4.0"},
            "^TNX": {"close": "4.35", "chg_1d_pct": "1.1"},
            "DX-Y.NYB": {"close": "104.5", "chg_1d_pct": "0.2"},
            "CL=F": {"close": "81.0", "chg_1d_pct": "-1.0"},
            "GC=F": {"close": "2700.0", "chg_1d_pct": "0.8"},
            "SI=F": {"close": "30.0", "chg_1d_pct": "1.5"},
            "HYG": {"close": "78.5", "chg_1d_pct": "-0.65"},
            "TLT": {"close": "91.0", "chg_1d_pct": "0.35"},
            "TIP": {"close": "107.2", "chg_1d_pct": "0.20"},
        },
        fred_fetcher=lambda ids, ts: (fred_res, fred_src),
    )
    assert snap["vix_term_state"] == "BACKWARDATION" and snap["vix_term_ratio"] == "1.140"
    assert snap["gold_silver_ratio"] == "90.00"
    assert snap["real_yield_10y"] == "2.90" and snap["breakeven_10y"] == "2.12"
    assert "BACKWARDATION" in snap["guidance"]

    # 5) Point-in-time Macro Calendar + AI get_macro_calendar tool + /api/desk/regime
    cal = macro_calendar.upcoming_events(now_t, horizon_hours=48, high_impact_warning_hours=24, cfg=cfg)
    assert cal["high_impact_imminent"] is True
    assert any("FOMC" in e["event"] for e in cal["events"])
    assert any("EIA" in e["event"] for e in cal["events"])

    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        store.save_macro_snapshot(snap)
        bars_map = _universe_bars()
        md = MarketDataService(store=store, daily_bars_override=bars_map)
        w = worker.DeskWorker(
            cfg=cfg,
            store=store,
            market_data=md,
            executor=None,
            llm_caller=_scripted_llm(
                [
                    json.dumps({"tool": "get_macro_calendar", "args": {"horizon_hours": 48}, "why": "check FOMC/CPI gap risk"}),
                    json.dumps(
                        {
                            "final": {
                                "outcome": "HOLD",
                                "market_view": "FOMC within 24h",
                                "decisions": [],
                                "no_trade_reason": "Wait post-FOMC.",
                            }
                        }
                    ),
                ]
            ),
            clock=FakeClock(now_t),
            kill_switch_path=tmp_path / "STOP_ORDERS",
            baseline_path=tmp_path / "baseline.json",
        )
        sec_items[0]["received_utc"] = now_t.isoformat(timespec="seconds")
        w.receive_news_event(sec_items[0], transport="poll")
        proc = w.process_pending_events()[0]
        assert [tc["tool_name"] for tc in proc["research"]["tool_calls"]] == ["get_macro_calendar"]

        code, reg = api.handle_request(
            method="GET",
            path="/api/desk/regime",
            query={},
            body=None,
            store=store,
            cfg=cfg,
            market_data=md,
            clock=FakeClock(now_t),
        )
        assert code == 200 and reg["calendar"]["high_impact_imminent"] is True
        assert reg["data_sources"]["rss_count"] >= 17 and reg["data_sources"]["sec_edgar_8k_enabled"] is True


def test_analogs_postmortem_model_routing_and_orphan_recovery(tmp_path, monkeypatch):
    """Tests K-line analogs, event analogs, post-mortem scorecard, model routing, and orphan RUNNING recovery."""
    cfg = _setup_cfg(tmp_path, monkeypatch)

    # 1) Model routing: routine media news -> claude-haiku-5-5; official macro/MTF/K-line/exit -> claude-sonnet-5-5
    assert llm.select_model(cfg, trigger_type="NEWS", market_session="RTH", trigger_source="cnbc_tech") == "claude-haiku-5-5"
    assert llm.select_model(cfg, trigger_type="REVALIDATE_RTH", market_session="RTH", trigger_source="finnhub:Reuters") == "claude-haiku-5-5"
    assert llm.select_model(cfg, trigger_type="NEWS", market_session="RTH", trigger_source="fed_press") == "claude-sonnet-5-5"
    assert llm.select_model(cfg, trigger_type="NEWS", market_session="POST_CLOSE", trigger_source="sec_edgar_8k") == "claude-sonnet-5-5"
    assert llm.select_model(cfg, trigger_type="MTF_SETUP", market_session="RTH") == "claude-sonnet-5-5"
    assert llm.select_model(cfg, trigger_type="KLINE_ALERT", market_session="POST_CLOSE") == "claude-sonnet-5-5"
    assert llm.select_model(cfg, trigger_type="POSITION_EXIT", market_session="RTH") == "claude-sonnet-5-5"

    # Explicit custom routing (disabling fast_model) still routes intraday vs post-close cleanly
    cfg["llm"]["fast_model"] = ""
    cfg["llm"]["intraday_model"] = "sonnet"
    cfg["llm"]["postclose_model"] = "opus"
    assert llm.select_model(cfg, trigger_type="NEWS", market_session="RTH", trigger_source="cnbc_tech") == "sonnet"
    assert llm.select_model(cfg, trigger_type="MTF_SETUP", market_session="RTH") == "sonnet"
    assert llm.select_model(cfg, trigger_type="KLINE_ALERT", market_session="POST_CLOSE") == "opus"
    assert llm.select_model(cfg, trigger_type="NEWS", market_session="PRE_MARKET") == "opus"
    assert callable(llm.make_caller(cfg, model_override="sonnet"))

    # 2) K-line analogs: build repeating rally/dip sequence up to 2026-12-07 with PIT safety
    bars = []
    d = dt.date(2026, 6, 1)
    prices_cycle = [40.0, 39.2, 38.5, 39.0, 40.5, 42.0, 43.2, 44.0, 42.8, 41.5]
    idx = 0
    while len(bars) < 90:
        if d.weekday() < 5:
            px = prices_cycle[idx % len(prices_cycle)]
            bars.append(Bar(d, D(f"{px:.2f}"), D(f"{px + 0.6:.2f}"), D(f"{px - 0.6:.2f}"), D(f"{px:.2f}"), D("120000")))
            idx += 1
        d += dt.timedelta(days=1)
    as_of_d = bars[-6].d
    res_ka = analogs.find_kline_analogs(bars, symbol="SOXL", as_of_date=as_of_d, window=8, top_k=6, min_gap_bars=5)
    assert res_ka["available"] is True and res_ka["sample_count"] >= 5
    assert res_ka["low_sample_warning"] is False
    assert all(m["match_date"] <= as_of_d.isoformat() for m in res_ka["matches"])
    assert "avg_3d_pct" in res_ka and "worst_mae_5d_pct" in res_ka

    # 3) Event analogs, post-mortem scorecard, AI tools, and orphan RUNNING recovery
    as_of_utc = dt.datetime.combine(bars[-1].d, dt.time(16, 30), tzinfo=settings.NY).astimezone(dt.timezone.utc)
    past_t = dt.datetime.combine(bars[40].d, dt.time(14, 0), tzinfo=settings.NY).astimezone(dt.timezone.utc)
    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        md = MarketDataService(store=store, daily_bars_override={"SOXL": bars, "SOXS": bars})
        w = worker.DeskWorker(
            cfg=cfg,
            store=store,
            market_data=md,
            executor=None,
            llm_caller=_scripted_llm(
                [
                    json.dumps({"tool": "get_kline_analogs", "args": {"symbol": "SOXL", "window": 8}, "why": "check analogs"}),
                    json.dumps({"tool": "get_event_analogs", "args": {"symbol": "SOXL", "query": "Nvidia"}, "why": "check news history"}),
                    json.dumps({"tool": "get_past_decisions", "args": {"n": 5}, "why": "check past scorecard"}),
                    json.dumps(
                        {
                            "final": {
                                "outcome": "HOLD",
                                "market_view": "Checked analogs & scorecard",
                                "decisions": [],
                                "no_trade_reason": "Wait",
                            }
                        }
                    ),
                ]
            ),
            clock=FakeClock(as_of_utc),
            kill_switch_path=tmp_path / "STOP_ORDERS",
            baseline_path=tmp_path / "baseline.json",
        )
        # Seed past historical news item + completed past research run for post-mortem scoring
        store.ingest_news_item(
            item={
                "id": "hist_nvda_1",
                "source": "cnbc_tech",
                "title": "Nvidia announces new AI chip roadmap",
                "published_utc": past_t.isoformat(timespec="seconds"),
                "tickers": ["NVDA"],
            },
            mapped_etfs=["SOXL"],
            match_reasons={"SOXL": "ticker:NVDA"},
            now_utc=past_t,
            market_session="RTH",
        )
        store.create_research_run(
            research_id="res_past_1",
            event_id="ev_past_1",
            trigger_type="NEWS",
            trigger_source="cnbc_tech",
            as_of_utc=past_t,
            started_utc=past_t,
            provider="claude_cli",
            model="sonnet",
            prompt_version="desk-agent-v2.3",
            target_symbols=["SOXL"],
            trigger_snapshot={},
            holdings_snapshot={},
        )
        store.complete_research_run(
            research_id="res_past_1",
            completed_utc=past_t + dt.timedelta(seconds=15),
            status="OK",
            model="sonnet",
            market_view="Past bull call",
            no_trade_reason=None,
            decisions=[
                {
                    "symbol": "SOXL",
                    "action": "BUY",
                    "size_pct": 10,
                    "holding_days": 3,
                    "stop_pct": 5,
                    "conviction": 0.7,
                    "evidence": [],
                    "rationale": "r",
                }
            ],
            errors=[],
            latency={},
        )

        # Seed 1 stale RUNNING orphan (>10m old) and 1 active RUNNING run (30s old)
        store.create_research_run(
            research_id="res_orphan_old",
            event_id="ev_orphan_old",
            trigger_type="NEWS",
            trigger_source="cnbc_top",
            as_of_utc=as_of_utc - dt.timedelta(minutes=20),
            started_utc=as_of_utc - dt.timedelta(minutes=20),
            provider="claude_cli",
            model="default",
            prompt_version="desk-agent-v2.3",
            target_symbols=["SOXL"],
            trigger_snapshot={},
            holdings_snapshot={},
        )
        store.create_research_run(
            research_id="res_active_now",
            event_id="ev_active_now",
            trigger_type="NEWS",
            trigger_source="cnbc_top",
            as_of_utc=as_of_utc - dt.timedelta(seconds=30),
            started_utc=as_of_utc - dt.timedelta(seconds=30),
            provider="claude_cli",
            model="sonnet",
            prompt_version="desk-agent-v2.4",
            target_symbols=["SOXL"],
            trigger_snapshot={},
            holdings_snapshot={},
        )
        rec = store.recover_stale_running_runs(as_of_utc, stale_seconds=300)
        assert rec["recovered_runs"] == 1
        assert store.get_research_detail("res_orphan_old")["status"] == "INTERRUPTED"
        assert store.get_research_detail("res_active_now")["status"] == "RUNNING"

        # Fresh trigger executes get_kline_analogs, get_event_analogs, and scored get_past_decisions
        w.receive_news_event(
            {
                "id": "curr_nvda_2",
                "source": "cnbc_tech",
                "title": "Nvidia expands foundry orders",
                "published_utc": (as_of_utc - dt.timedelta(minutes=5)).isoformat(timespec="seconds"),
                "tickers": ["NVDA"],
            },
            transport="poll",
        )
        proc = w.process_pending_events()[0]
        names = [tc["tool_name"] for tc in proc["research"]["tool_calls"]]
        assert names == ["get_kline_analogs", "get_event_analogs", "get_past_decisions"]
        sc_snap = proc["research"]["tool_calls"][2]["result_snapshot"]
        assert sc_snap["summary"]["scored_buys"] == 1
        past_run = next(r for r in sc_snap["runs"] if r["research_id"] == "res_past_1")
        assert past_run["decisions"][0]["verdict"] in ("HIT", "MISS")


def test_market_intel_extended_session_and_replay_guard(tmp_path):
    """Gap #3: pre-market & after-hours gap math, session volume summation, underlying context, and replay PIT guard."""
    cfg = settings.load()
    as_of_utc = dt.datetime(2026, 12, 8, 12, 0, 0, tzinfo=dt.timezone.utc)

    # Replay mode never queries live prepost data
    rep = market_intel.fetch_extended_session_move("SOXL", cfg=cfg, as_of_utc=as_of_utc, is_replay=True)
    assert rep["available"] is False

    ny = settings.NY
    bars_by_sym = {
        "SOXL": [
            {"bar_ny": dt.datetime(2026, 12, 7, 15, 55, tzinfo=ny), "close": 50.0, "volume": 10000},
            {"bar_ny": dt.datetime(2026, 12, 8, 7, 0, tzinfo=ny), "close": 51.0, "volume": 1200},
            {"bar_ny": dt.datetime(2026, 12, 8, 7, 5, tzinfo=ny), "close": 51.5, "volume": 800},
        ],
        "SMH": [
            {"bar_ny": dt.datetime(2026, 12, 7, 15, 55, tzinfo=ny), "close": 250.0, "volume": 20000},
            {"bar_ny": dt.datetime(2026, 12, 8, 7, 5, tzinfo=ny), "close": 252.5, "volume": 500},
        ],
    }
    res = market_intel.fetch_extended_session_move(
        "SOXL",
        cfg=cfg,
        as_of_utc=as_of_utc,
        is_replay=False,
        fetcher=lambda sym: bars_by_sym[sym],
    )
    assert res["available"] is True
    assert res["session_label"] == "PRE_MARKET"
    assert res["prev_rth_close"] == 50.0
    assert res["extended_price"] == 51.5
    assert res["gap_pct"] == 3.0
    assert res["gap_signal"] == "GAP_UP_STRONG"
    assert res["extended_volume"] == 2000
    assert res["underlying"]["symbol"] == "SMH"
    assert res["underlying"]["gap_pct"] == 1.0

    # After-hours compares against same-day RTH close
    ah_rows = [
        {"bar_ny": dt.datetime(2026, 12, 7, 15, 55, tzinfo=ny), "close": 90.0, "volume": 5000},
        {"bar_ny": dt.datetime(2026, 12, 8, 15, 55, tzinfo=ny), "close": 100.0, "volume": 5000},
        {"bar_ny": dt.datetime(2026, 12, 8, 17, 10, tzinfo=ny), "close": 97.5, "volume": 300},
    ]
    ah = market_intel.fetch_extended_session_move(
        "UPRO",
        cfg=cfg,
        as_of_utc=as_of_utc,
        is_replay=False,
        fetcher=lambda sym: ah_rows,
    )
    assert ah["session_label"] == "AFTER_HOURS"
    assert ah["prev_rth_close"] == 100.0
    assert ah["gap_pct"] == -2.5
    assert ah["gap_signal"] == "GAP_DOWN_STRONG"


def test_market_intel_options_sentiment_and_zero_oi(tmp_path):
    """Gap #4: Put/Call ratio, ATM IV vs HV20, graceful zero-OI handling, and replay guard."""
    cfg = settings.load()
    as_of_utc = dt.datetime(2026, 12, 8, 12, 0, 0, tzinfo=dt.timezone.utc)

    rep = market_intel.fetch_options_sentiment("SOXL", cfg=cfg, as_of_utc=as_of_utc, is_replay=True)
    assert rep["available"] is False

    # Case 1: Yahoo pre-market returns openInterest=0, heavy puts -> FEAR_PUT_HEAVY, oi_available=False
    fear_chain = {
        "spot": 250.0,
        "hv20_pct": 25.0,
        "expirations": ["2026-12-09", "2026-12-11"],
        "chains": {
            "2026-12-09": {
                "calls": [{"strike": 250.0, "volume": 1000, "openInterest": 0, "impliedVolatility": 0.40}],
                "puts": [{"strike": 250.0, "volume": 1600, "openInterest": 0, "impliedVolatility": 0.44}],
            },
            "2026-12-11": {
                "calls": [{"strike": 250.0, "volume": 500, "openInterest": 0, "impliedVolatility": 0.35}],
                "puts": [{"strike": 250.0, "volume": 900, "openInterest": 0, "impliedVolatility": 0.37}],
            },
        },
    }
    res_fear = market_intel.fetch_options_sentiment(
        "SOXL", cfg=cfg, as_of_utc=as_of_utc, chain_fetcher=lambda u: fear_chain
    )
    assert res_fear["available"] is True
    assert res_fear["underlying"] == "SMH"
    assert res_fear["put_call_vol_ratio"] == round(2500 / 1500, 3)
    assert res_fear["sentiment_label"] == "FEAR_PUT_HEAVY"
    assert res_fear["oi_available"] is False
    assert res_fear["put_call_oi_ratio"] is None
    assert res_fear["atm_iv_expiration"] == "2026-12-11"
    assert res_fear["atm_iv_pct"] == 36.0
    assert res_fear["iv_hv_ratio"] == round(36.0 / 25.0, 2)
    assert res_fear["iv_state"] == "IV_RICH"

    # Case 2: Non-zero OI and call-heavy flow -> GREED_CALL_HEAVY
    greed_chain = {
        "spot": 100.0,
        "hv20_pct": 20.0,
        "expirations": ["2026-12-11"],
        "chains": {
            "2026-12-11": {
                "calls": [{"strike": 100.0, "volume": 4000, "openInterest": 8000, "impliedVolatility": 0.15}],
                "puts": [{"strike": 100.0, "volume": 1500, "openInterest": 4000, "impliedVolatility": 0.17}],
            }
        },
    }
    res_greed = market_intel.fetch_options_sentiment(
        "GLD", cfg=cfg, as_of_utc=as_of_utc, chain_fetcher=lambda u: greed_chain
    )
    assert res_greed["oi_available"] is True
    assert res_greed["put_call_oi_ratio"] == 0.5
    assert res_greed["sentiment_label"] == "GREED_CALL_HEAVY"
    assert res_greed["iv_state"] == "IV_CHEAP"


def test_market_intel_sector_rs_pit_and_cftc_cot(tmp_path):
    """Gap #5: Strictly PIT 1x-normalized Sector RS vs SPY and CFTC Gold/Silver COT crowding + replay lag."""
    cfg = settings.load()
    bars_map = _universe_bars()

    # Make SOXL (3x) outperform +30% over last 20 bars (~+10% 1x) up to bar -2; then crash on last bar (future for PIT!)
    soxl_bars = list(bars_map["SOXL"])
    split_d = soxl_bars[-3].d
    for i in range(-22, -2):
        old = soxl_bars[i]
        c_new = (D("40.00") * (D("1.0") + D("0.015") * D(i + 23))).quantize(D("0.01"))
        soxl_bars[i] = Bar(old.d, c_new, c_new + D("0.5"), c_new - D("0.5"), c_new, old.v)
    # Future bar after split_d drops sharply — PIT as_of split_d must NOT see it!
    soxl_bars[-1] = Bar(soxl_bars[-1].d, D("20.00"), D("21.00"), D("19.00"), D("20.00"), D("200000"))
    bars_map["SOXL"] = soxl_bars

    # Make ERX (2x) lag down ~ -8% over 20 bars up to split_d
    erx_bars = list(bars_map["ERX"])
    for i in range(-22, -2):
        old = erx_bars[i]
        c_new = (D("40.00") * (D("1.0") - D("0.005") * D(i + 23))).quantize(D("0.01"))
        erx_bars[i] = Bar(old.d, c_new, c_new + D("0.5"), c_new - D("0.5"), c_new, old.v)
    bars_map["ERX"] = erx_bars

    with store_mod.DeskStore(tmp_path / "rs.db") as store:
        md = MarketDataService(store=store, daily_bars_override=bars_map)
        rs = market_intel.compute_sector_relative_strength(md, cfg, as_of_date=split_d)
        assert rs["available"] is True
        assert rs["rankings"][0]["theme"] == "Semiconductors"
        assert rs["rankings"][0]["state"] == "LEADER"
        assert rs["rankings"][-1]["theme"] == "Energy"
        assert rs["rankings"][-1]["state"] == "LAGGARD"
        # Confirm Gold representative picks 1x GLD rather than 2x UGL
        gold_row = next(r for r in rs["rankings"] if r["theme"] == "Gold")
        assert gold_row["symbol"] == "GLD"

    # CFTC COT mock payload (including a future row 2026-12-08 and recent rows)
    cot_rows = [
        {"report_date_as_yyyy_mm_dd": "2026-12-08T00:00:00.000", "cftc_contract_market_code": "088691",
         "m_money_positions_long_all": "180000", "m_money_positions_short_all": "10000", "open_interest_all": "400000"},
        {"report_date_as_yyyy_mm_dd": "2026-12-01T00:00:00.000", "cftc_contract_market_code": "088691",
         "m_money_positions_long_all": "150000", "m_money_positions_short_all": "20000", "open_interest_all": "350000"},
        {"report_date_as_yyyy_mm_dd": "2026-11-24T00:00:00.000", "cftc_contract_market_code": "088691",
         "m_money_positions_long_all": "120000", "m_money_positions_short_all": "30000", "open_interest_all": "340000"},
        {"report_date_as_yyyy_mm_dd": "2026-11-17T00:00:00.000", "cftc_contract_market_code": "088691",
         "m_money_positions_long_all": "100000", "m_money_positions_short_all": "40000", "open_interest_all": "330000"},
        {"report_date_as_yyyy_mm_dd": "2026-12-01T00:00:00.000", "cftc_contract_market_code": "084691",
         "m_money_positions_long_all": "15000", "m_money_positions_short_all": "20000", "open_interest_all": "100000"},
        {"report_date_as_yyyy_mm_dd": "2026-11-24T00:00:00.000", "cftc_contract_market_code": "084691",
         "m_money_positions_long_all": "30000", "m_money_positions_short_all": "10000", "open_interest_all": "110000"},
    ]
    # Pad with 46 older weekly reports per metal (to 2025-12-23) so the 365-day window is long enough for a percentile:
    # gold pad nets are all below the latest net (percentile 100); silver pad nets alternate -20000 / +40000 (percentile 50).
    for k in range(1, 47):
        pad_d = (dt.date(2026, 11, 17) - dt.timedelta(days=7 * k)).isoformat() + "T00:00:00.000"
        cot_rows.append({"report_date_as_yyyy_mm_dd": pad_d, "cftc_contract_market_code": "088691",
                         "m_money_positions_long_all": "70000", "m_money_positions_short_all": "20000", "open_interest_all": "300000"})
        s_long, s_short = ("10000", "30000") if k % 2 else ("50000", "10000")
        cot_rows.append({"report_date_as_yyyy_mm_dd": pad_d, "cftc_contract_market_code": "084691",
                         "m_money_positions_long_all": s_long, "m_money_positions_short_all": s_short, "open_interest_all": "100000"})

    class _FakeResp:
        def __init__(self, data_bytes: bytes):
            self._b = data_bytes

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self, _n=-1):
            return self._b

    raw_bytes = json.dumps(cot_rows).encode("utf-8")
    cot_live = market_intel.fetch_cftc_cot(
        as_of_date=dt.date(2026, 12, 7),
        is_replay=False,
        cfg=cfg,
        opener=lambda req, timeout=15: _FakeResp(raw_bytes),
    )
    assert cot_live["available"] is True
    assert cot_live["gold"]["report_date"] == "2026-12-01"
    assert cot_live["gold"]["mm_net_long"] == 130000
    assert cot_live["gold"]["wow_change"] == 40000
    assert cot_live["gold"]["crowding_state"] == "CROWDED_LONG"
    assert cot_live["silver"]["mm_net_long"] == -5000
    assert cot_live["silver"]["percentile_52w"] == 50.0

    # Replay on 2026-12-03 (before Dec 1 Tuesday report is released Friday Dec 4) -> 3-day lag filters Dec 1 out
    cot_rep = market_intel.fetch_cftc_cot(
        as_of_date=dt.date(2026, 12, 3),
        is_replay=True,
        cfg=cfg,
        opener=lambda req, timeout=15: _FakeResp(raw_bytes),
    )
    assert cot_rep["gold"]["report_date"] == "2026-11-24"


def test_agent_intel_tools_and_regime_api(tmp_path, monkeypatch):
    """Agent can invoke new market_intel tools and GET /api/desk/regime includes sector_rs."""
    cfg = _setup_cfg(tmp_path, monkeypatch)
    clock = FakeClock(dt.datetime(2026, 12, 7, 15, 0, 0, tzinfo=dt.timezone.utc))
    bars_map = _universe_bars()
    ny = settings.NY

    monkeypatch.setattr(
        market_intel,
        "fetch_extended_session_move",
        lambda sym, **kw: {
            "symbol": sym,
            "available": True,
            "session_label": "PRE_MARKET",
            "extended_price": 41.2,
            "prev_rth_close": 40.0,
            "gap_pct": 3.0,
            "gap_signal": "GAP_UP_STRONG",
            "extended_volume": 15000,
            "execution_warning_zh": "僅供參考",
            "summary_zh": f"{sym} +3.0%",
        },
    )
    monkeypatch.setattr(
        market_intel,
        "fetch_options_sentiment",
        lambda sym, **kw: {
            "symbol": sym,
            "underlying": "SMH",
            "available": True,
            "put_call_vol_ratio": 0.62,
            "oi_available": True,
            "put_call_oi_ratio": 0.78,
            "atm_iv_pct": 28.5,
            "hv20_pct": 24.0,
            "iv_hv_ratio": 1.19,
            "iv_state": "IV_FAIR",
            "sentiment_label": "GREED_CALL_HEAVY",
            "summary_zh": "SMH P/C=0.62",
        },
    )
    assert ny is not None

    with store_mod.DeskStore(tmp_path / "intel.db") as store:
        md = MarketDataService(store=store, daily_bars_override=bars_map)
        snap = macro.fetch_macro_snapshot(
            cfg,
            now_utc=clock(),
            fetcher=lambda syms: {"^VIX": {"close": "18.5", "chg_1d_pct": "-2.0"}},
        )
        store.save_macro_snapshot(snap)
        w = worker.DeskWorker(
            cfg=cfg,
            store=store,
            market_data=md,
            executor=None,
            llm_caller=_scripted_llm(
                [
                    json.dumps({"tool": "get_extended_session_move", "args": {"symbol": "SOXL"}, "why": "check gap"}),
                    json.dumps({"tool": "get_options_sentiment", "args": {"symbol": "SOXL"}, "why": "check options"}),
                    json.dumps({"tool": "get_sector_rs_and_cot", "args": {}, "why": "check sector RS"}),
                    json.dumps(
                        {
                            "final": {
                                "outcome": "HOLD",
                                "market_view": "Checked intel tools",
                                "decisions": [],
                                "no_trade_reason": "Observe",
                            }
                        }
                    ),
                ]
            ),
            clock=clock,
            kill_switch_path=tmp_path / "STOP_ORDERS",
            baseline_path=tmp_path / "baseline.json",
        )
        w.receive_news_event(
            {
                "id": "intel_news_1",
                "source": "cnbc_tech",
                "title": "SMH semiconductor demand holds steady",
                "published_utc": (clock() - dt.timedelta(minutes=5)).isoformat(timespec="seconds"),
                "tickers": ["SMH"],
            },
            transport="poll",
        )
        proc = w.process_pending_events()[0]
        tool_names = [tc["tool_name"] for tc in proc["research"]["tool_calls"]]
        assert tool_names == ["get_extended_session_move", "get_options_sentiment", "get_sector_rs_and_cot"]
        assert proc["research"]["tool_calls"][0]["result_snapshot"]["gap_pct"] == 3.0
        assert proc["research"]["tool_calls"][1]["result_snapshot"]["sentiment_label"] == "GREED_CALL_HEAVY"
        assert proc["research"]["tool_calls"][2]["result_snapshot"]["sector_rs"]["available"] is True

        code, reg = api.handle_request(
            method="GET",
            path="/api/desk/regime",
            query={},
            body=None,
            store=store,
            cfg=cfg,
            market_data=md,
            clock=clock,
            kill_switch_path=tmp_path / "STOP_ORDERS",
            baseline_path=tmp_path / "baseline.json",
        )
        assert code == 200
        assert reg["sector_rs"]["available"] is True
        assert len(reg["sector_rs"]["rankings"]) == len({e.theme for e in cfg["etfs"]}) == 10  # 12 before the crypto funds left (2026-12-18)
        assert reg["data_sources"]["extended_hours_enabled"] is True
        assert reg["data_sources"]["options_enabled"] is True
        assert reg["data_sources"]["cot_enabled"] is True


def test_alpaca_quote_bars_secret_scrubbing_and_one_sided_rejection():
    """Alpaca IEX quotes/bars handle snapshots, one-sided bid/ask, secret scrubbing, and ascending bar order."""
    import io
    import urllib.error

    class _FakeResp:
        def __init__(self, payload: dict):
            self._b = json.dumps(payload).encode("utf-8")

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self, _n=-1):
            return self._b

    # 1. Valid snapshot
    snap_ok = {
        "latestQuote": {"bp": 35.10, "ap": 35.12, "t": "2026-12-07T15:00:05Z"},
        "latestTrade": {"p": 35.11, "t": "2026-12-07T15:00:04Z"},
    }
    q = alpaca.fetch_quote(
        "SOXL",
        key_id="PK_SECRET_ABC",
        secret_key="SK_SECRET_XYZ",
        opener=lambda req, timeout=8: _FakeResp(snap_ok),
    )
    assert q.available is True
    assert q.is_delayed is False
    assert q.source == "alpaca_iex"
    assert q.bid == D("35.1")
    assert q.ask == D("35.12")
    assert q.last == D("35.11")
    assert q.quote_utc == dt.datetime(2026, 12, 7, 15, 0, 5, tzinfo=dt.timezone.utc)
    assert q.spread_bps() is not None and q.spread_bps() < D("10")

    # 2. One-sided quote (bp=0) rejected
    snap_onesided = {"latestQuote": {"bp": 0, "ap": 35.12, "t": "2026-12-07T15:00:05Z"}, "latestTrade": {"p": 35.11}}
    q_bad = alpaca.fetch_quote(
        "SOXL",
        key_id="PK_SECRET_ABC",
        secret_key="SK_SECRET_XYZ",
        opener=lambda req, timeout=8: _FakeResp(snap_onesided),
    )
    assert q_bad.available is False
    assert "雙邊" in q_bad.unavailable_reason

    # 3. HTTP error scrubs keys from unavailable_reason
    def _raise_http(req, timeout=8):
        raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized PK_SECRET_ABC SK_SECRET_XYZ", {}, io.BytesIO(b""))

    q_err = alpaca.fetch_quote("SOXL", key_id="PK_SECRET_ABC", secret_key="SK_SECRET_XYZ", opener=_raise_http)
    assert q_err.available is False
    assert "PK_SECRET_ABC" not in q_err.unavailable_reason
    assert "SK_SECRET_XYZ" not in q_err.unavailable_reason
    assert "[REDACTED]" in q_err.unavailable_reason

    # 4. Bars reversed from sort=desc into chronological ascending order
    bars_payload = {
        "bars": [
            {"t": "2026-12-07T15:05:00Z", "o": 35.1, "h": 35.3, "l": 35.0, "c": 35.25, "v": 2000},
            {"t": "2026-12-07T15:00:00Z", "o": 35.0, "h": 35.2, "l": 34.9, "c": 35.10, "v": 1500},
        ]
    }
    bars_res = alpaca.fetch_bars(
        "SOXL",
        "5m",
        key_id="PK_SECRET_ABC",
        secret_key="SK_SECRET_XYZ",
        opener=lambda req, timeout=12: _FakeResp(bars_payload),
    )
    assert bars_res.available is True
    assert bars_res.delayed is False
    assert bars_res.source == "alpaca_iex"
    assert [b["bar_utc"] for b in bars_res.bars] == ["2026-12-07T15:00:00+00:00", "2026-12-07T15:05:00+00:00"]


def test_market_data_alpaca_quote_fallback_works_with_risk_and_replay_guard(tmp_path, monkeypatch):
    """When IBKR Paper fails with Error 354, Alpaca IEX fallback enables intraday LMT/DAY Paper execution; stale & replay are guarded."""
    cfg = _setup_cfg(tmp_path, monkeypatch)
    # 2026-12-07 15:00 UTC = 10:00 AM ET (RTH)
    clock = FakeClock(dt.datetime(2026, 12, 7, 15, 0, 0, tzinfo=dt.timezone.utc))
    bars_map = _universe_bars()

    with store_mod.DeskStore(tmp_path / "alpaca_fb.db") as store:
        ib = MockIB(mkt_data_error_code=354)
        ex = ibkr.PaperExecutor(
            port=4002,
            expected_account="DU1234567",
            ib_factory=lambda: ib,
            clock=clock,
            kill_switch_path=tmp_path / "STOP_ORDERS",
            wait_seconds=0,
            lease_checker=lambda _now: None,  # explicit lease fence (no worker lease in this test)
        )
        fb_calls = {"n": 0}

        def _alpaca_quote(ts: dt.datetime) -> Quote:
            # the real producer (alpaca.fetch_quote) on a canned IEX snapshot; no network
            body = json.dumps(
                {"latestQuote": {"bp": 39.98, "ap": 40.00, "t": ts.isoformat()}, "latestTrade": {"p": 39.99, "t": ts.isoformat()}}
            ).encode("utf-8")

            class _Resp:
                def __enter__(self):
                    return self

                def __exit__(self, *a):
                    return False

                def read(self, _n=-1):
                    return body

            return alpaca.fetch_quote("SOXL", key_id="k", secret_key="s", opener=lambda req, timeout=8: _Resp())
        fresh_q = _alpaca_quote(clock() - dt.timedelta(seconds=3))

        def _fb_quote(sym: str) -> Quote:
            fb_calls["n"] += 1
            return fresh_q

        md = MarketDataService(
            store=store,
            quote_fetcher=ex.fetch_quote,
            fallback_quote_fetcher=_fb_quote,
            daily_bars_override=bars_map,
        )

        # Replay mode never touches fallback quote
        rep_q = md.get_quote("SOXL", clock(), is_replay=True)
        assert rep_q.available is False
        assert fb_calls["n"] == 0

        # Live RTH intraday BUY uses Alpaca fallback quote after IBKR Error 354 and submits LMT/DAY to IBKR Paper
        w = worker.DeskWorker(
            cfg=cfg,
            store=store,
            market_data=md,
            executor=ex,
            llm_caller=_scripted_llm(
                [
                    json.dumps(
                        {
                            "final": {
                                "outcome": "OK",
                                "market_view": "Fresh AMD beat",
                                "decisions": [
                                    {
                                        "symbol": "SOXL",
                                        "action": "BUY",
                                        "size_pct": 10,
                                        "holding_days": 1,
                                        "stop_pct": 5,
                                        "conviction": 0.75,
                                        "evidence": ["amd_alp_1"],
                                        "rationale": "Fallback IEX bid/ask valid",
                                    }
                                ],
                            }
                        }
                    )
                ]
            ),
            clock=clock,
            kill_switch_path=tmp_path / "STOP_ORDERS",
            baseline_path=tmp_path / "baseline.json",
        )
        w.receive_news_event(
            {
                "id": "amd_alp_1",
                "source": "cnbc_tech",
                "title": "AMD data center beat",
                "published_utc": (clock() - dt.timedelta(minutes=2)).isoformat(timespec="seconds"),
                "tickers": ["AMD"],
            },
            transport="poll",
        )
        proc = w.process_pending_events()[0]
        assert fb_calls["n"] >= 1
        assert proc["risk"]["risk_checks"][0]["approved"] is True
        assert len(ib.placed) == 1
        assert (ib.placed[0][1].orderType, ib.placed[0][1].tif) == ("LMT", "DAY")

        # Stale Alpaca quote (30s > max_quote_age_seconds=15) must be rejected by risk engine
        fresh_q = _alpaca_quote(clock() - dt.timedelta(seconds=30))
        w.llm_caller = _scripted_llm(
            [
                json.dumps(
                    {
                        "final": {
                            "outcome": "OK",
                            "market_view": "Second event",
                            "decisions": [
                                {
                                    "symbol": "SOXL",
                                    "action": "BUY",
                                    "size_pct": 10,
                                    "holding_days": 1,
                                    "stop_pct": 5,
                                    "conviction": 0.7,
                                    "evidence": ["amd_alp_2"],
                                    "rationale": "Try stale quote",
                                }
                            ],
                        }
                    }
                )
            ]
        )
        w.receive_news_event(
            {
                "id": "amd_alp_2",
                "source": "cnbc_tech",
                "title": "AMD follow-up",
                "published_utc": (clock() - dt.timedelta(minutes=1)).isoformat(timespec="seconds"),
                "tickers": ["AMD"],
            },
            transport="poll",
        )
        proc2 = w.process_pending_events()[0]
        assert proc2["risk"]["risk_checks"][0]["approved"] is False
        assert proc2["risk"]["risk_checks"][0]["decision_status"] == "REJECTED"
        assert "過期" in proc2["risk"]["risk_checks"][0]["reasons"][0]
        assert len(ib.placed) == 1


def test_analytics_signal_stats_local_cache_pit_invalidation_and_copy_safety(tmp_path):
    """get_signal_stats uses in-memory + disk cache, protects against caller mutation, and honors PIT + bar updates."""
    cfg = settings.load()
    bars_map = _universe_bars()
    sample_bars = bars_map["SOXL"]
    d_latest = sample_bars[-1].d
    d_earlier = sample_bars[-10].d
    cache_file = tmp_path / "signal_stats_cache.json"

    analytics.clear_cache()
    with store_mod.DeskStore(tmp_path / "sig_cache.db") as store:
        md = MarketDataService(store=store, daily_bars_override=bars_map)
        # 1. Cold compute writes local disk cache
        r1 = analytics.universe_diagnostics(md, cfg, as_of_date=d_latest, cache_path=cache_file)
        assert r1["cache"] == "computed"
        assert cache_file.exists()
        full_count = len(r1["etfs"])
        assert full_count == len(cfg["etfs"])

        # Simulate agent.py filtering diag["etfs"] in-place
        r1["etfs"] = r1["etfs"][:1]

        # 2. Second call hits memory cache and returns unmutated copy
        r2 = analytics.universe_diagnostics(md, cfg, as_of_date=d_latest, cache_path=cache_file)
        assert r2["cache"] == "memory"
        assert len(r2["etfs"]) == full_count

        # 3. After process restart (memory cleared), hits local disk cache cleanly
        analytics.clear_cache()
        r3 = analytics.universe_diagnostics(md, cfg, as_of_date=d_latest, cache_path=cache_file)
        assert r3["cache"] == "disk"
        assert len(r3["etfs"]) == full_count
        assert r3["signal_expectancy_3d"] == r2["signal_expectancy_3d"]

        # 4. Different as_of_date misses cache (strictly PIT)
        r_pit = analytics.universe_diagnostics(md, cfg, as_of_date=d_earlier, cache_path=cache_file)
        assert r_pit["cache"] == "computed"
        assert r_pit["as_of_date"] == d_earlier.isoformat()

        # 5. Updating latest bar invalidates cache key and recomputes
        last = bars_map["SOXL"][-1]
        bars_map["SOXL"][-1] = Bar(last.d, last.o, last.h + D("2"), last.lo, last.c + D("2"), last.v)
        r_updated = analytics.universe_diagnostics(md, cfg, as_of_date=d_latest, cache_path=cache_file)
        assert r_updated["cache"] == "computed"


def test_event_queue_priority_noise_filter_and_backlog_expiration(tmp_path, monkeypatch):
    """Queue claims POSITION_EXIT -> MTF_SETUP -> KLINE_ALERT ahead of NEWS; noise is stored without trigger; >4h news expires."""
    cfg = _setup_cfg(tmp_path, monkeypatch)
    t0 = dt.datetime(2026, 12, 8, 15, 0, 0, tzinfo=dt.timezone.utc)
    clock = FakeClock(t0)
    bars_map = _universe_bars()

    with store_mod.DeskStore(tmp_path / "prio.db") as store:
        md = MarketDataService(store=store, daily_bars_override=bars_map)
        w = worker.DeskWorker(
            cfg=cfg,
            store=store,
            market_data=md,
            executor=None,
            llm_caller=_scripted_llm([]),
            clock=clock,
            kill_switch_path=tmp_path / "STOP_ORDERS",
            baseline_path=tmp_path / "baseline.json",
        )

        # 1. Polled noise articles are saved in news_items (searchable) but do NOT create trigger events
        fool_res = w.receive_news_event(
            {
                "id": "noise_fool_1",
                "source": "massive:The Motley Fool",
                "title": "Should You Buy Nvidia Stock Today?",
                "published_utc": (t0 - dt.timedelta(minutes=5)).isoformat(timespec="seconds"),
                "tickers": ["NVDA"],
            },
            transport="poll",
        )
        law_res = w.receive_news_event(
            {
                "id": "noise_law_1",
                "source": "finnhub:Yahoo",
                "title": "AMD Investor Alert: Contact The Rosen Law Firm",
                "published_utc": (t0 - dt.timedelta(minutes=3)).isoformat(timespec="seconds"),
                "tickers": ["AMD"],
            },
            transport="poll",
        )
        assert fool_res["inserted"] is True and fool_res["event_id"] is None
        assert law_res["inserted"] is True and law_res["event_id"] is None
        assert len(news.query_news_pit(store, t0, query="Rosen", hours=24)) == 1

        # Push transport still creates events even for keywords if explicitly pushed by user/webhook
        push_res = w.receive_news_event(
            {
                "id": "push_1",
                "source": "manual_push",
                "title": "Should You Buy Nvidia Stock Today?",
                "published_utc": (t0 - dt.timedelta(minutes=1)).isoformat(timespec="seconds"),
                "tickers": ["NVDA"],
            },
            transport="push",
        )
        assert push_res["event_id"] is not None

        # 2. Enqueue an old NEWS (published 5h ago, received earlier) BEFORE KLINE_ALERT, MTF_SETUP, POSITION_EXIT
        old_news = w.receive_news_event(
            {
                "id": "old_news_5h",
                "source": "cnbc_tech",
                "title": "Nvidia chips update",
                "published_utc": (t0 - dt.timedelta(hours=5)).isoformat(timespec="seconds"),
                "tickers": ["NVDA"],
            },
            transport="poll",
        )
        assert old_news["event_id"] is not None

        # Later events: KLINE_ALERT, MTF_SETUP, POSITION_EXIT
        clock.advance(minutes=1)
        store.ingest_kline_alert_event(
            symbol="SOXL",
            bar_date="2026-12-07",
            alerts=[{"code": "HAMMER", "bias": "BULL", "detail": "Hammer"}],
            features={"close": "33.40"},
            now_utc=clock(),
            market_session="RTH",
        )
        clock.advance(minutes=1)
        store.ingest_mtf_setup_event(
            symbol="SOXL",
            setup_code="MTF_PULLBACK_LONG",
            bar_utc="2026-12-08T15:02:00+00:00",
            summary="SOXL pullback",
            payload={"setup_code": "MTF_PULLBACK_LONG"},
            now_utc=clock(),
            market_session="RTH",
        )
        clock.advance(minutes=1)
        store.ingest_exit_event(
            symbol="SOXL",
            reason_code="STOP_LOSS",
            detail="Trail stop",
            payload={},
            now_utc=clock(),
            market_session="RTH",
        )

        # 3. Expire stale (>4h) pending NEWS backlog; leaves <4h push NEWS and all KLINE/MTF/EXIT intact
        expired_cnt = store.expire_stale_pending_news(clock(), max_age_hours=4.0)
        assert expired_cnt == 1
        assert store.get_event(old_news["event_id"])["status"] == "EXPIRED_BACKLOG"

        # 4. Priority claim order must be POSITION_EXIT -> MTF_SETUP -> KLINE_ALERT -> NEWS
        claimed_types = []
        while (ev := store.claim_next_pending_event(clock())) is not None:
            claimed_types.append(ev["event_type"])
            store.mark_event_status(ev["event_id"], "DONE", clock())
        assert claimed_types == ["POSITION_EXIT", "MTF_SETUP", "KLINE_ALERT", "NEWS"]


def test_preloaded_context_and_earnings_cache_reduce_redundant_tool_calls(tmp_path, monkeypatch):
    """Step 1 prompt preloads compact PIT context so AI can decide in 1 turn; replay makes zero Finnhub calls."""
    cfg = _setup_cfg(tmp_path, monkeypatch)
    t0 = dt.datetime(2026, 12, 8, 15, 0, 0, tzinfo=dt.timezone.utc)
    clock = FakeClock(t0)
    bars_map = _universe_bars()

    with store_mod.DeskStore(tmp_path / "preload.db") as store:
        snap = macro.fetch_macro_snapshot(
            cfg, now_utc=t0, fetcher=lambda syms: {"^VIX": {"close": "23.2", "chg_1d_pct": "1.5"}}
        )
        store.save_macro_snapshot(snap)
        md = MarketDataService(store=store, daily_bars_override=bars_map)
        caller = _scripted_llm(
            [
                json.dumps(
                    {
                        "final": {
                            "outcome": "HOLD",
                            "market_view": "Decided directly from preloaded context.",
                            "decisions": [],
                            "no_trade_reason": "Elevated VIX",
                        }
                    }
                )
            ]
        )
        w = worker.DeskWorker(
            cfg=cfg,
            store=store,
            market_data=md,
            executor=None,
            llm_caller=caller,
            clock=clock,
            kill_switch_path=tmp_path / "STOP_ORDERS",
            baseline_path=tmp_path / "baseline.json",
        )
        w.receive_news_event(
            {
                "id": "pre_1",
                "source": "cnbc_tech",
                "title": "Semiconductor demand update",
                "published_utc": (t0 - dt.timedelta(minutes=5)).isoformat(timespec="seconds"),
                "tickers": ["NVDA"],
            },
            transport="poll",
        )
        proc = w.process_pending_events()[0]
        assert proc["research"]["status"] == "OK"
        assert proc["research"]["tool_calls"] == []
        first_prompt = caller.seen_prompts[0]
        assert "Preloaded PIT context" in first_prompt
        assert '"regime": "ELEVATED"' in first_prompt
        assert '"SOXL"' in first_prompt
        assert '"macro_calendar"' in first_prompt

        # Custom opener on fetch_finnhub_earnings always executes without hitting module cache
        calls = {"n": 0}

        class _FakeResp:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self, _n=-1):
                return json.dumps(
                    {"earningsCalendar": [{"symbol": "AVGO", "date": "2026-12-09", "hour": "amc"}]}
                ).encode("utf-8")

        def _opener(req, timeout=10):
            calls["n"] += 1
            return _FakeResp()

        e1 = macro_calendar.fetch_finnhub_earnings(t0, horizon_days=3, api_key="k", opener=_opener)
        e2 = macro_calendar.fetch_finnhub_earnings(t0, horizon_days=3, api_key="k", opener=_opener)
        assert calls["n"] == 2 and len(e1) == 1 and e1 == e2

        # Replay run keeps zero external Finnhub calls even when FINNHUB_API_KEY is set
        monkeypatch.setenv("FINNHUB_API_KEY", "k_should_not_be_used_in_replay")
        called_live = {"n": 0}
        monkeypatch.setattr(
            macro_calendar,
            "fetch_finnhub_earnings",
            lambda *a, **kw: called_live.__setitem__("n", called_live["n"] + 1) or [],
        )
        ev_replay = {
            "event_id": "ev_rep_preload",
            "event_type": "NEWS",
            "source": "cnbc_tech",
            "market_session": "RTH",
            "published_utc": t0.isoformat(timespec="seconds"),
            "received_utc": t0.isoformat(timespec="seconds"),
            "symbols": ["SOXL"],
            "headline": "Historical semiconductor news",
            "payload": {},
            "replay_mode": True,
        }
        store.ingest_news_item(
            item={"id": "rep_news_1", "source": "cnbc_tech", "title": "Hist", "published_utc": t0.isoformat(timespec="seconds")},
            mapped_etfs=["SOXL"],
            match_reasons={"SOXL": "ticker:NVDA"},
            now_utc=t0,
            market_session="RTH",
            replay_mode=True,
        )
        from event_desk import agent as agent_mod

        caller_rep = _scripted_llm(
            [json.dumps({"final": {"outcome": "HOLD", "market_view": "Replay ok", "decisions": []}})]
        )
        agent_mod.run_research(
            event=ev_replay,
            store=store,
            market_data=md,
            holdings_snapshot={"source": "replay", "values": {}, "positions": []},
            cfg=cfg,
            caller=caller_rep,
            clock=clock,
            is_replay=True,
        )
        assert called_live["n"] == 0


def test_parallel_research_workers_run_concurrently_and_serialize_risk_budget(tmp_path, monkeypatch):
    """3 workers run AI research simultaneously (proven via Barrier(3)) while risk reservation stays serialized and within AvailableFunds."""
    import threading

    cfg = _setup_cfg(tmp_path, monkeypatch)
    clock = FakeClock(dt.datetime(2026, 12, 7, 15, 0, 0, tzinfo=dt.timezone.utc))
    bars_map = _universe_bars()

    with store_mod.DeskStore(tmp_path / "parallel.db") as store:
        ib = MockIB(
            nlv="100000",
            avail="55000",
            cash="55000",
            quote_by_sym={
                "SOXL": (39.98, 40.00, 39.99),
                "TECL": (49.98, 50.00, 49.99),
                "UPRO": (79.98, 80.00, 79.99),
            },
        )
        ex = ibkr.PaperExecutor(
            port=4002,
            expected_account="DU1234567",
            ib_factory=lambda: ib,
            clock=clock,
            kill_switch_path=tmp_path / "STOP_ORDERS",
            wait_seconds=0,
            lease_checker=lambda _now: None,  # explicit lease fence (no worker lease in this test)
        )
        md = MarketDataService(
            store=store,
            quote_fetcher=ex.fetch_quote,
            daily_bars_override=bars_map,
        )
        barrier = threading.Barrier(3, timeout=5.0)

        def concurrent_llm(system: str, user: str) -> dict:
            # All 3 worker threads MUST arrive concurrently; sequential execution would BrokenBarrierError.
            barrier.wait()
            for sym in ("SOXL", "TECL", "UPRO"):
                if f"Candidate ETFs (no preset direction): {sym}" in user:
                    return {
                        "text": json.dumps(
                            {
                                "final": {
                                    "outcome": "OK",
                                    "market_view": f"Bullish catalyst for {sym}",
                                    "decisions": [
                                        {
                                            "symbol": sym,
                                            "action": "BUY",
                                            "size_pct": 25,
                                            "holding_days": 1,
                                            "stop_pct": 5,
                                            "conviction": 0.8,
                                            "evidence": [{"SOXL": "par_1_SOXL", "TECL": "par_2_TECL", "UPRO": "par_3_UPRO"}[sym]],
                                            "rationale": f"Parallel test buy {sym}",
                                        }
                                    ],
                                }
                            }
                        ),
                        "models": ["parallel-test"],
                    }
            raise AssertionError(f"unexpected prompt target: {user[:200]}")

        w = worker.DeskWorker(
            cfg=cfg,
            store=store,
            market_data=md,
            executor=ex,
            llm_caller=concurrent_llm,
            clock=clock,
            kill_switch_path=tmp_path / "STOP_ORDERS",
            baseline_path=tmp_path / "baseline.json",
            research_concurrency=3,
        )
        for idx, (sym, tk) in enumerate([("SOXL", "NVDA"), ("TECL", "CRM"), ("UPRO", "SPY")], start=1):
            w.receive_news_event(
                {
                    "id": f"par_{idx}_{sym}",
                    "source": "cnbc_tech",
                    "title": f"{sym} parallel catalyst",
                    "published_utc": (clock() - dt.timedelta(minutes=2)).isoformat(timespec="seconds"),
                    "tickers": [tk] if sym != "UPRO" else [],
                },
                transport="poll",
            )
        # Ensure UPRO event has exact target UPRO cleanly if SPY mapped UPRO/SPXU; inspect symbols directly
        # Overwrite target symbols to single symbol per event so prompt matching is 1-to-1
        for sym in ("SOXL", "TECL", "UPRO"):
            store._conn.execute(
                "UPDATE events SET symbols_json = ? WHERE headline = ?",
                (json.dumps([sym]), f"{sym} parallel catalyst"),
            )

        proc = w.process_pending_events(max_workers=3)
        assert len(proc) == 3
        assert all("error" not in r for r in proc)
        orders = store.list_orders()
        total_reserved = sum(D(str(o.get("reserved_notional") or "0")) for o in orders)
        assert total_reserved <= D("55000")
        assert len(orders) >= 2


def test_kline_alert_rth_uses_intraday_lmt_and_zero_tool_buy_blocked(tmp_path, monkeypatch):
    """During RTH, KLINE_ALERT routes to INTRADAY_LMT (LMT/DAY), and 0-tool BUY hallucinations are rejected."""
    cfg = _setup_cfg(tmp_path, monkeypatch)
    cfg["llm"]["require_tool_before_trade"] = True
    # 2026-12-08 17:00 UTC = 12:00 PM ET (RTH)
    clock = FakeClock(dt.datetime(2026, 12, 8, 17, 0, 0, tzinfo=dt.timezone.utc))
    bars_map = _universe_bars()

    with store_mod.DeskStore(tmp_path / "kline_rth.db") as store:
        ib = MockIB(quote_by_sym={"GLD": (346.30, 346.40, 346.35)})
        ex = ibkr.PaperExecutor(
            port=4002,
            expected_account="DU1234567",
            ib_factory=lambda: ib,
            clock=clock,
            kill_switch_path=tmp_path / "STOP_ORDERS",
            wait_seconds=0,
            lease_checker=lambda _now: None,  # explicit lease fence (no worker lease in this test)
        )
        md = MarketDataService(store=store, quote_fetcher=ex.fetch_quote, daily_bars_override=bars_map)

        # 1. 0-tool BUY on KLINE_ALERT is rejected by anti-hallucination guard
        w = worker.DeskWorker(
            cfg=cfg,
            store=store,
            market_data=md,
            executor=ex,
            llm_caller=_scripted_llm(
                [
                    json.dumps(
                        {
                            "final": {
                                "outcome": "OK",
                                "market_view": "Direct guess BUY",
                                "decisions": [
                                    {
                                        "symbol": "GLD",
                                        "action": "BUY",
                                        "size_pct": 6,
                                        "holding_days": 3,
                                        "stop_pct": 3,
                                        "conviction": 0.6,
                                        "evidence": ["INSIDE_BAR"],
                                        "rationale": "Guessed without calling tools",
                                    }
                                ],
                            }
                        }
                    )
                ]
            ),
            clock=clock,
            kill_switch_path=tmp_path / "STOP_ORDERS",
            baseline_path=tmp_path / "baseline.json",
        )
        store.ingest_kline_alert_event(
            symbol="GLD",
            bar_date="2026-12-07",
            alerts=[{"code": "INSIDE_BAR", "bias": "NEUTRAL", "detail": "Inside bar"}],
            features={"close": "346.38"},
            now_utc=clock(),
            market_session="RTH",
        )
        proc1 = w.process_pending_events()[0]
        rc1 = proc1["risk"]["risk_checks"][0]
        assert rc1["approved"] is False
        assert rc1["decision_status"] == "REJECTED"
        assert "防幻覺保護" in rc1["reasons"][0]
        assert len(ib.placed) == 0

        # 2. Same RTH KLINE_ALERT AFTER calling get_quote -> approved as LMT/DAY (NOT MKT/OPG)
        w.llm_caller = _scripted_llm(
            [
                json.dumps({"tool": "get_quote", "args": {"symbol": "GLD"}, "why": "verify live quote"}),
                json.dumps(
                    {
                        "final": {
                            "outcome": "OK",
                            "market_view": "Verified live GLD quote",
                            "decisions": [
                                {
                                    "symbol": "GLD",
                                    "action": "BUY",
                                    "size_pct": 6,
                                    "holding_days": 3,
                                    "stop_pct": 3,
                                    "conviction": 0.6,
                                    "evidence": ["INSIDE_BAR", "get_quote"],
                                    "rationale": "Verified tight bid/ask",
                                }
                            ],
                        }
                    }
                ),
            ]
        )
        store.ingest_kline_alert_event(
            symbol="GLD",
            bar_date="2026-12-07",
            alerts=[{"code": "BREAKOUT_20D", "bias": "BULL", "detail": "Breakout"}],
            features={"close": "346.38"},
            now_utc=clock(),
            market_session="RTH",
        )
        proc2 = w.process_pending_events()[0]
        rc2 = proc2["risk"]["risk_checks"][0]
        assert rc2["approved"] is True
        assert rc2["execution_policy"] == "INTRADAY_LMT"
        assert len(ib.placed) == 1
        assert (ib.placed[0][1].orderType, ib.placed[0][1].tif) == ("LMT", "DAY")
