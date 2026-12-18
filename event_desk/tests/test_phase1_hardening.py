"""Phase 1 P0 safety & risk hardening integration tests (100% offline/hermetic)."""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
import sqlite3
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

from event_desk import __main__ as cli
from event_desk import (
    agent,
    api,
    authz,
    backfill,
    backfill_rules,
    ibkr,
    lease,
    risk,
    settings,
    worker,
)
from event_desk import store as store_mod
from event_desk.backfill_types import Bar as BfBar
from event_desk.backfill_types import OutageState, PositionState
from event_desk.data import Bar
from event_desk.data_freshness import Freshness
from event_desk.market_data import MarketDataService, Quote

D = Decimal
UTC = dt.timezone.utc


class _FakeClock:
    def __init__(self, now: dt.datetime):
        self.now = now

    def __call__(self) -> dt.datetime:
        return self.now


class _MockIB:
    def __init__(self, *, quote_by_sym=None):
        self.placed: list[tuple] = []
        self.quote_by_sym = quote_by_sym or {}
        self._err_handlers: list = []

    @property
    def errorEvent(self):
        handlers = self._err_handlers

        class _Hook:
            def __iadd__(self, fn):
                handlers.append(fn)
                return self

        return _Hook()

    def managedAccounts(self):
        return ["DU1234567"]

    def accountSummary(self, acct):
        return [
            SimpleNamespace(tag="NetLiquidation", value="100000", currency="USD"),
            SimpleNamespace(tag="AvailableFunds", value="50000", currency="USD"),
            SimpleNamespace(tag="TotalCashValue", value="50000", currency="USD"),
            SimpleNamespace(tag="BuyingPower", value="100000", currency="USD"),
            SimpleNamespace(tag="GrossPositionValue", value="0", currency="USD"),
        ]

    def accountValues(self, acct):
        return []

    def positions(self):
        return []

    def openTrades(self):
        return []

    def trades(self):  # ib_async: every trade of the session
        return []

    def fills(self):
        return []

    def qualifyContracts(self, *contracts):
        return list(contracts)

    def reqMktData(self, contract, *_a, **_k):
        bid, ask, last = self.quote_by_sym.get(contract.symbol, (D("39.98"), D("40.00"), D("39.99")))
        return SimpleNamespace(bid=float(bid), ask=float(ask), last=float(last), marketDataType=1, bidSize=100, askSize=100)

    def placeOrder(self, contract, order):
        self.placed.append((contract.symbol, order))
        order.orderId = 500 + len(self.placed)
        return SimpleNamespace(
            order=order,
            orderStatus=SimpleNamespace(status="Submitted"),
            log=[SimpleNamespace(message="Submitted")],
            fills=[],
        )

    def sleep(self, _s):
        return None

    def disconnect(self):
        return None


def _cfg(*, mode="paper_submit", account="DU1234567"):
    cfg = settings.load()
    cfg["execution"]["mode"] = mode
    cfg["execution"]["paper_account"] = account
    cfg["llm"]["require_tool_before_trade"] = False
    cfg["llm"]["risk_review"] = {"enabled": False}
    return cfg


def _bars(n=45, px="40.00"):
    out = []
    d = dt.date(2026, 10, 1)
    while len(out) < n:
        if d.weekday() < 5:
            p = D(px)
            out.append(Bar(d, p, p + D("0.50"), p - D("0.50"), p, D("200000")))
        d += dt.timedelta(days=1)
    return out


def _snap(now: dt.datetime, *, nlv="100000", avail="50000", positions=()):
    return {
        "source": "ibkr_paper",
        "account": "DU****567",
        "account_exact": "DU1234567",
        "port": 4002,
        "taken_utc": now.isoformat(timespec="seconds"),
        "connection_status": "CONNECTED",
        "readonly_only": False,
        "values": {"NetLiquidation": nlv, "AvailableFunds": avail, "TotalCashValue": avail},
        "currency_info": {"base_currency": "USD", "fx_base_per_usd": "1", "native_values": {}},
        "positions": [
            {"symbol": s, "sec_type": "STK", "quantity": str(q), "avg_cost": "40.00"} for s, q in positions
        ],
        "open_orders": [],
    }


def test_executor_rejects_raw_dict_tampered_intent_and_non_live_sources(tmp_path):
    now = dt.datetime(2026, 12, 7, 15, 0, tzinfo=UTC)
    cfg = _cfg()
    ib = _MockIB()
    ex = ibkr.PaperExecutor(
        port=4002,
        expected_account="DU1234567",
        ib_factory=lambda: ib,
        clock=lambda: now,
        kill_switch_path=tmp_path / "STOP_ORDERS",
        baseline_path=tmp_path / "baseline.json",
        cfg=cfg,
        wait_seconds=0,
        lease_checker=lambda _now: None,  # explicit lease fence (no worker lease in this test)
    )
    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        with pytest.raises(authz.AuthorizationError, match="NOT_ISSUED"):
            ex.submit_order({"order_ref": "desk:r1:SOXL:BUY", "symbol": "SOXL"}, store)  # type: ignore[arg-type]

        md = MarketDataService(
            store=store,
            quote_fetcher=lambda s: Quote(s, D("39.98"), D("40.00"), D("39.99"), now, "ibkr_paper", False, True, freshness=Freshness.LIVE),
            daily_bars_override={e.symbol: _bars() for e in cfg["etfs"]},
        )
        snap = _snap(now)
        store.save_holdings_snapshot(snap)
        rk = risk.evaluate_and_reserve(
            research_run={"research_id": "res_1", "status": "OK", "started_utc": now.isoformat(timespec="seconds")},
            event={"event_id": "ev_1", "event_type": "NEWS", "source": "cnbc_top", "payload": {}},
            proposals=[{"symbol": "SOXL", "action": "BUY", "size_pct": 10, "holding_days": 5, "stop_pct": 5}],
            holdings_snapshot=snap,
            market_data=md,
            store=store,
            cfg=cfg,
            now_utc=now,
            baseline_path=tmp_path / "baseline.json",
        )
        intent = rk["intents"][0]
        with pytest.raises(authz.AuthorizationError, match="NOT_ISSUED"):
            dataclasses.replace(intent, quantity=9999)
        object.__setattr__(intent, "quantity", 9999)
        with pytest.raises(authz.AuthorizationError, match="ORDER_ROW_MISMATCH"):
            ex.submit_order(intent, store)
        assert ib.placed == []

        for src in ("replay", "backfill", "manual", "log_only"):
            res_bad = risk.evaluate_and_reserve(
                research_run={"research_id": f"res_{src}", "status": "OK", "started_utc": now.isoformat(timespec="seconds")},
                event={"event_id": f"ev_{src}", "event_type": "NEWS", "source": src, "payload": {}},
                proposals=[{"symbol": "SOXL", "action": "BUY", "size_pct": 5, "holding_days": 5, "stop_pct": 5}],
                holdings_snapshot=snap,
                market_data=md,
                store=store,
                cfg=cfg,
                now_utc=now,
                source_mode=src,
                baseline_path=tmp_path / "baseline.json",
            )
            assert res_bad["orders"] == [] and res_bad["intents"] == []
            assert res_bad["risk_checks"][0]["decision_status"] == "REJECTED"


def test_presubmit_drawdown_halt_blocks_both_buy_and_sell_and_config_drift(tmp_path):
    now = dt.datetime(2026, 12, 7, 15, 0, tzinfo=UTC)
    cfg = _cfg()
    baseline = tmp_path / "baseline.json"
    baseline.write_text(json.dumps({"net_liquidation": "100000", "taken_utc": now.isoformat()}), encoding="utf-8")

    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        md = MarketDataService(
            store=store,
            quote_fetcher=lambda s: Quote(s, D("39.98"), D("40.00"), D("39.99"), now, "ibkr_paper", False, True, freshness=Freshness.LIVE),
            daily_bars_override={e.symbol: _bars() for e in cfg["etfs"]},
        )
        ok_snap = _snap(now, nlv="100000", positions=[("UPRO", 50)])
        store.save_holdings_snapshot(ok_snap)
        buy_rk = risk.evaluate_and_reserve(
            research_run={"research_id": "res_dd_buy", "status": "OK", "started_utc": now.isoformat(timespec="seconds")},
            event={"event_id": "ev_dd_buy", "event_type": "NEWS", "payload": {}},
            proposals=[{"symbol": "SOXL", "action": "BUY", "size_pct": 5, "holding_days": 5, "stop_pct": 5}],
            holdings_snapshot=ok_snap,
            market_data=md,
            store=store,
            cfg=cfg,
            now_utc=now,
            baseline_path=baseline,
        )
        sell_rk = risk.evaluate_and_reserve(
            research_run={"research_id": "res_dd_sell", "status": "OK", "started_utc": now.isoformat(timespec="seconds")},
            event={"event_id": "ev_dd_sell", "event_type": "POSITION_EXIT", "payload": {}},
            proposals=[{"symbol": "UPRO", "action": "SELL", "size_pct": 0}],
            holdings_snapshot=ok_snap,
            market_data=md,
            store=store,
            cfg=cfg,
            now_utc=now,
            baseline_path=baseline,
        )
        # Account drops >30% AFTER risk approval and BEFORE broker submit
        store.save_holdings_snapshot(_snap(now + dt.timedelta(seconds=5), nlv="65000", avail="20000", positions=[("UPRO", 50)]))
        ib = _MockIB()
        ex = ibkr.PaperExecutor(
            port=4002,
            expected_account="DU1234567",
            ib_factory=lambda: ib,
            clock=lambda: now + dt.timedelta(seconds=5),
            kill_switch_path=tmp_path / "STOP_ORDERS",
            baseline_path=baseline,
            cfg=cfg,
            wait_seconds=0,
            lease_checker=lambda _now: None,  # explicit lease fence (no worker lease in this test)
        )
        b_res = ex.submit_order(buy_rk["intents"][0], store)
        s_res = ex.submit_order(sell_rk["intents"][0], store)
        assert ib.placed == []
        assert b_res["status"] == "BLOCKED" and "DRAWDOWN_HALT" in b_res["messages"][0]
        assert s_res["status"] == "BLOCKED" and "DRAWDOWN_HALT" in s_res["messages"][0]

        # Config drift between issue and submit is also blocked
        store.save_holdings_snapshot(ok_snap)
        drift_rk = risk.evaluate_and_reserve(
            research_run={"research_id": "res_drift", "status": "OK", "started_utc": now.isoformat(timespec="seconds")},
            event={"event_id": "ev_drift", "event_type": "NEWS", "payload": {}},
            proposals=[{"symbol": "ERX", "action": "BUY", "size_pct": 5, "holding_days": 5, "stop_pct": 5}],
            holdings_snapshot=ok_snap,
            market_data=md,
            store=store,
            cfg=cfg,
            now_utc=now,
            baseline_path=baseline,
        )
        drifted_cfg = _cfg()
        drifted_cfg["intraday"]["max_spread_bps"] = 999
        ex_drift = ibkr.PaperExecutor(
            port=4002,
            expected_account="DU1234567",
            ib_factory=lambda: ib,
            clock=lambda: now + dt.timedelta(seconds=5),
            kill_switch_path=tmp_path / "STOP_ORDERS",
            baseline_path=baseline,
            cfg=drifted_cfg,
            wait_seconds=0,
            lease_checker=lambda _now: None,  # explicit lease fence (no worker lease in this test)
        )
        d_res = ex_drift.submit_order(drift_rk["intents"][0], store)
        assert ib.placed == []
        assert d_res["status"] == "BLOCKED" and "CONFIG_CHANGED" in d_res["messages"][0]


@pytest.mark.parametrize("trigger_type", ["NEWS", "KLINE_ALERT", "MTF_SETUP", "KLINE_WATCH"])
def test_offhours_buy_never_creates_moo_and_position_exit_sell_allows_moo(tmp_path, trigger_type):
    # 2026-12-07 22:00 UTC = 17:00 ET (POST_MARKET)
    now = dt.datetime(2026, 12, 7, 22, 0, tzinfo=UTC)
    cfg = _cfg()
    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        md = MarketDataService(store=store, daily_bars_override={e.symbol: _bars() for e in cfg["etfs"]})
        snap = _snap(now, positions=[("UPRO", 30)])
        res = risk.evaluate_and_reserve(
            research_run={"research_id": f"res_{trigger_type}", "status": "OK", "started_utc": now.isoformat(timespec="seconds")},
            event={
                "event_id": f"ev_{trigger_type}",
                "event_type": trigger_type,
                "symbols": ["SOXL"],
                # a real KLINE_ALERT always carries the alert's bar_date (store.ingest_kline_alert_event)
                "payload": {"bar_date": "2026-12-07"} if trigger_type == "KLINE_ALERT" else {},
            },
            proposals=[{"symbol": "SOXL", "action": "BUY", "size_pct": 10, "holding_days": 5, "stop_pct": 5}],
            holdings_snapshot=snap,
            market_data=md,
            store=store,
            cfg=cfg,
            now_utc=now,
            baseline_path=tmp_path / "baseline.json",
        )
        assert res["deferred"] is True
        assert res["orders"] == [] and res["intents"] == []
        assert res["risk_checks"][0]["decision_status"] == "DEFERRED"

        # POSITION_EXIT SELL outside RTH authorizes SELL MKT/OPG with position_epoch
        sell_res = risk.evaluate_and_reserve(
            research_run={"research_id": f"res_exit_{trigger_type}", "status": "OK", "started_utc": now.isoformat(timespec="seconds")},
            event={"event_id": f"ev_exit_{trigger_type}", "event_type": "POSITION_EXIT", "symbols": ["UPRO"], "payload": {}},
            proposals=[{"symbol": "UPRO", "action": "SELL", "size_pct": 0}],
            holdings_snapshot=snap,
            market_data=md,
            store=store,
            cfg=cfg,
            now_utc=now,
            baseline_path=tmp_path / "baseline.json",
        )
        assert len(sell_res["intents"]) == 1
        intent = sell_res["intents"][0]
        assert (intent.action, intent.order_type, intent.tif) == ("SELL", "MKT", "OPG")
        assert intent.position_epoch


def test_legacy_run_and_step_forced_log_only(tmp_path, monkeypatch):
    cfg = _cfg(mode="paper_submit")
    (tmp_path / "decisions").mkdir(parents=True, exist_ok=True)
    (tmp_path / "reports").mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(settings, "DECISIONS", tmp_path / "decisions")
    monkeypatch.setattr(settings, "REPORTS", tmp_path / "reports")
    folder = agent.save_context(
        {
            "decision_id": "2026-12-07_150000",
            "as_of": "2026-12-07",
            "created_utc": "2026-12-07T15:00:00+00:00",
            "provider": "claude_cli",
            "max_steps": 4,
            "max_position_pct": 25,
            "execution": "PAPER_SUBMIT",
            "execution_note": None,
            "symbols": ["SOXL"],
            "held": [],
            "trigger_reasons": ["test"],
            "holdings": {"source": "ibkr_paper", "rows": []},
            "universe": [{"symbol": "SOXL", "features": {"close": "40.00"}}],
        }
    )
    run_doc = {
        "as_of": "2026-12-07",
        "decision_id": "2026-12-07_150000",
        "generated_taipei": "2026-12-07 23:00 CST",
        "mode": "LOG_ONLY",
        "mode_note": None,
        "holdings": {"source": "csv", "rows": [], "total_priced_value": "0", "unpriced": []},
        "symbols": [],
        "data_issues": [],
        "trigger": {"fire": True, "n_alerts": 0, "reasons": ["test"]},
        "decision": None,
        "decision_note": None,
        "orders": None,
        "news": [],
        "news_sources": {},
    }
    (folder / "run_doc.json").write_text(json.dumps(run_doc), encoding="utf-8")
    rec = {
        "decision_id": "2026-12-07_150000",
        "status": "OK",
        "decisions": [
            {
                "symbol": "SOXL",
                "action": "BUY",
                "size_pct": 10,
                "holding_days": 1,
                "stop_pct": 5,
                "conviction": 0.7,
                "evidence": ["ev_1"],
                "rationale": "test",
            }
        ],
        "tool_calls": [],
    }
    monkeypatch.setattr(cli.ibkr, "snapshot", lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("must not connect")))
    out = cli.finalize(folder, rec, cfg, no_submit=False, out=lambda *_a: None)
    assert out["mode"] == "LOG_ONLY" and out["results"] == []
    assert "disabled" in out["error"]


def test_backfill_time_travel_guard_and_source_mode_persisted(tmp_path):
    t_dec = dt.datetime(2026, 12, 15, 16, 0, tzinfo=UTC)
    gap_end = dt.datetime(2026, 12, 15, 17, 0, tzinfo=UTC)
    # Only an earlier bar (before decision_utc) exists -> must NOT return a time-travel fill
    early_bar = BfBar(start=dt.datetime(2026, 12, 15, 15, 50, tzinfo=UTC), o=D("40"), h=D("41"), l=D("39"), c=D("40"), source="ibkr_paper")
    fill, why = backfill_rules.simulated_fill(t_dec - dt.timedelta(minutes=5), t_dec, {"2026-12-15": [early_bar]}, gap_end)
    assert fill is None and why == "NOT_SIMULATED_NO_DATA"

    # Run a full offline backfill and verify source_mode & decision_utc are persisted
    gap_start = dt.datetime(2026, 12, 15, 15, 0, tzinfo=UTC)
    bars = [
        {"bar_utc": "2026-12-15T15:00:00+00:00", "open": "40", "high": "40", "low": "39.8", "close": "39.9", "volume": "100"},
        {"bar_utc": "2026-12-15T15:05:00+00:00", "open": "39.9", "high": "40", "low": "37", "close": "37.5", "volume": "100"},
        {"bar_utc": "2026-12-15T15:10:00+00:00", "open": "37.5", "high": "38", "low": "37.4", "close": "37.8", "volume": "100"},
        {"bar_utc": "2026-12-15T15:15:00+00:00", "open": "37.8", "high": "38", "low": "37.5", "close": "37.9", "volume": "100"},
    ]
    gap_end2 = dt.datetime(2026, 12, 15, 15, 20, tzinfo=UTC)
    cfg = _cfg()
    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        store.upsert_mtf_bars("SOXL", "5m", bars, "ibkr_paper", False, gap_end2)
        state = OutageState(
            outage_id="out_t1",
            gap_start=gap_start,
            gap_end=gap_end2,
            basis="manual",
            snapshot={
                "taken_utc": gap_start.isoformat(),
                "source": "ibkr_paper",
                "values": {},
                "positions": [{"symbol": "SOXL", "sec_type": "STK", "quantity": "10", "avg_cost": "40.00"}],
            },
            positions=(
                PositionState(
                    symbol="SOXL",
                    qty=D("10"),
                    avg_cost=D("40"),
                    side="LONG",
                    entry_order_ref="desk:r0:SOXL:BUY",
                    entry_research_id="r0",
                    entry_utc=dt.datetime(2026, 12, 15, 14, 35, tzinfo=UTC),
                    stop_pct=5.0,
                    holding_days=3,
                    peak=D("40"),
                ),
            ),
            spent={},
            stop_at={},
            skipped={},
        )
        md = MarketDataService(store=store, daily_bars_override={e.symbol: _bars() for e in cfg["etfs"]})

        def fake_caller(_model, **_kw):
            reply = json.dumps(
                {
                    "final": {
                        "outcome": "OK",
                        "market_view": "exit",
                        "decisions": [
                            {
                                "symbol": "SOXL",
                                "action": "SELL",
                                "size_pct": 0,
                                "evidence": ["STOP_LOSS"],
                                "rationale": "stop",
                            }
                        ],
                    }
                }
            )

            def call(_s, _u):
                return {"text": reply, "models": ["m"]}

            return call

        res = backfill.run_backfill(store=store, cfg=cfg, market_data=md, caller_factory=fake_caller, state=state, clock=lambda: gap_end2)
        assert res["status"] == "DONE"
        rows = store.list_downtime_exits()
        assert len(rows) == 1
        assert rows[0]["source_mode"] == "backfill"
        assert rows[0]["decision_utc"] is not None
        assert settings.parse_utc(rows[0]["fill_utc"]) >= settings.parse_utc(rows[0]["decision_utc"])
        # Observed /api/desk/trades ignores simulated backfill exits and reports no backfill inflation
        code, payload = api.handle_request(
            method="GET", path="/api/desk/trades", query={}, body=None, store=store, cfg=cfg, market_data=md, clock=lambda: gap_end2
        )
        assert code == 200 and payload["summary"]["includes_backfill"] is False


def test_worker_lease_fencing_startup_reconcile_first_and_crash_recovery(tmp_path):
    now = dt.datetime(2026, 12, 7, 15, 0, tzinfo=UTC)
    clock = _FakeClock(now)
    cfg = _cfg()
    cfg["news"]["rss"] = []
    cfg["news"]["sec_edgar"]["enabled"] = False
    cfg["news"]["finnhub"]["enabled"] = False
    cfg["macro"]["enabled"] = False
    cfg["mtf"]["scan_enabled"] = False
    order_of_ops: list[str] = []

    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        # Pre-seed an interrupted PENDING_SEND order, an orphaned PROCESSING event, and a RUNNING research run
        store.reserve_and_create_order(
            _test_only_skip_buy_caps=True,  # a direct store call: the Phase 4 caps are tested elsewhere
            risk_row={
                "risk_id": "rk_crash",
                "research_id": "res_crash",
                "event_id": "ev_crash",
                "intent_key": "ev_crash:SOXL:BUY",
                "symbol": "SOXL",
                "action": "BUY",
                "execution_policy": "INTRADAY_LMT",
                "checked_utc": now - dt.timedelta(seconds=20),
                "reasons": [],
            },
            intent_key="ev_crash:SOXL:BUY",
            order_ref="desk:res_crash:SOXL:BUY",
            account_masked="DU****567",
            port=4002,
            symbol="SOXL",
            action="BUY",
            order_type="LMT",
            tif="DAY",
            sizing_price=D("40"),
            decision_ref_price=D("40"),
            limit_price=D("40.10"),
            nlv=D("100000"),
            available_funds=D("50000"),
            held_qty=D("0"),
            broker_open_orders=[],
            requested_size_pct=D("5"),
            proposed_qty=None,
            max_symbol_pct=25,
            max_total_buy_pct=100,
            now_utc=now - dt.timedelta(seconds=20),
            cancel_after_utc=now + dt.timedelta(seconds=70),
            target_session_date=None,
        )
        store._conn.execute(
            "INSERT INTO events ("
            "event_id, event_type, source, dedupe_key, published_utc, received_utc, market_session, "
            "symbols_json, headline, payload_json, status, deferred_until_utc, replay_mode, "
            "created_utc, updated_utc, claimed_by, lease_generation"
            ") VALUES ("
            "'ev_orphan', 'NEWS', 'cnbc_top', 'k_orphan', ?, ?, 'RTH', "
            "'[\"SOXL\"]', 'orphan', '{}', 'PROCESSING', NULL, 0, ?, ?, 'old_worker', 0"
            ")",
            (now.isoformat(), now.isoformat(), now.isoformat(), now.isoformat()),
        )
        store.create_research_run(
            research_id="res_orphan",
            event_id="ev_orphan",
            trigger_type="NEWS",
            trigger_source="cnbc_top",
            as_of_utc=now,
            started_utc=now,
            provider="claude_cli",
            model="m",
            prompt_version="v",
            target_symbols=["SOXL"],
            trigger_snapshot={},
            holdings_snapshot={},
        )

        # Fresh pending event to verify reconcile_once runs BEFORE process_pending_events
        md = MarketDataService(
            store=store,
            quote_fetcher=lambda s: Quote(s, D("39.98"), D("40.00"), D("39.99"), clock(), "ibkr_paper", False, True, freshness=Freshness.LIVE),
            daily_bars_override={e.symbol: _bars() for e in cfg["etfs"]},
        )

        class _OrderTrackingExecutor:
            def __init__(self):
                self.lease_checker = None

            def reconcile_orders(self, _store):
                order_of_ops.append("reconcile")
                return {"status": "OK"}

            def fetch_snapshot(self, probe_writable=False):
                return _snap(clock())

            def submit_order(self, intent, _store):
                if self.lease_checker is not None:
                    self.lease_checker(clock())
                order_of_ops.append("submit")
                return {**intent.to_record(), "status": "Submitted"}

        ex = _OrderTrackingExecutor()
        w1 = worker.DeskWorker(
            cfg=cfg,
            store=store,
            market_data=md,
            executor=ex,
            llm_caller=lambda *_: {"text": json.dumps({"final": {"outcome": "OK", "market_view": "hold", "decisions": []}}), "models": ["m"]},
            clock=clock,
            kill_switch_path=tmp_path / "STOP_ORDERS",
            baseline_path=tmp_path / "baseline.json",
        )
        w1.receive_news_event({"id": "n_fresh", "source": "cnbc_top", "published_utc": now.isoformat(), "title": "AMD news", "tickers": ["AMD"]})

        # Second worker cannot acquire lease while w1 holds it
        w1.acquire_lease()
        w2 = worker.DeskWorker(cfg=cfg, store=store, market_data=md, executor=ex, llm_caller=w1.llm_caller, clock=clock)
        with pytest.raises(lease.LeaseHeld):
            w2.acquire_lease()
        w1.release_lease()

        # Monkeypatch process_pending_events to record ordering relative to startup reconcile
        orig_proc = w1.process_pending_events

        def tracked_proc(**kw):
            order_of_ops.append("process_pending")
            return orig_proc(**kw)

        w1.process_pending_events = tracked_proc  # type: ignore[method-assign]
        w1.run_forever(once=True, no_submit=True)

        assert order_of_ops[0] == "reconcile"
        assert "process_pending" in order_of_ops
        assert order_of_ops.index("reconcile") < order_of_ops.index("process_pending")
        assert store.get_order("desk:res_crash:SOXL:BUY")["status"] == "PENDING_RECONCILE"
        assert store.get_event("ev_orphan")["status"] == "FAILED"
        assert store.get_research_detail("res_orphan")["status"] == "INTERRUPTED"
        assert w1.active_lease is None  # released cleanly

        # Mid-flight LeaseLost blocks submit_order before broker call
        w1.acquire_lease()
        clock.now = now + dt.timedelta(seconds=120)  # lease expired!
        ib_never = _MockIB()
        real_ex = ibkr.PaperExecutor(
            port=4002,
            expected_account="DU1234567",
            ib_factory=lambda: ib_never,
            clock=clock,
            kill_switch_path=tmp_path / "STOP_ORDERS",
            baseline_path=tmp_path / "baseline.json",
            cfg=cfg,
            lease_checker=w1.assert_lease_held,
            wait_seconds=0,
        )
        fake_intent = authz.issue(
            order_ref="desk:res_l:SOXL:BUY",
            intent_key="ev_l:SOXL:BUY",
            symbol="SOXL",
            action="BUY",
            quantity=10,
            order_type="LMT",
            tif="DAY",
            limit_price=D("40.00"),
            source_mode="live",
            config_hash=authz.compute_config_hash(cfg),
            position_epoch=None,
            snapshot_id="snap_1",
            quote_id="qt_1",
            risk_check_id="rk_1",
            now_utc=clock(),
            ttl_seconds=60,
        )
        with pytest.raises(lease.LeaseLost):
            real_ex.submit_order(fake_intent, store)
        assert ib_never.placed == []


def test_schema_v1_durability_downgrade_refusal_and_backup_restore_cli(tmp_path, monkeypatch):
    db_path = tmp_path / "desk.db"
    with store_mod.DeskStore(db_path) as store:
        uv = int(store._conn.execute("PRAGMA user_version").fetchone()[0])
        sync = int(store._conn.execute("PRAGMA synchronous").fetchone()[0])
        assert uv == store_mod.SCHEMA_VERSION == 5
        assert sync == 2  # FULL
        cols_orders = {r["name"] for r in store._conn.execute("PRAGMA table_info(orders)").fetchall()}
        assert {"source_mode", "auth_id", "position_epoch", "snapshot_id", "quote_id", "config_hash"} <= cols_orders
        cols_events = {r["name"] for r in store._conn.execute("PRAGMA table_info(events)").fetchall()}
        assert {"claimed_by", "lease_generation"} <= cols_events
        cols_bf = {r["name"] for r in store._conn.execute("PRAGMA table_info(downtime_exits)").fetchall()}
        assert {"decision_utc", "source_mode"} <= cols_bf

    # Future DB user_version refuses to open (fail closed)
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA user_version = 999")
    conn.close()
    with pytest.raises(RuntimeError, match="user_version 999"):
        store_mod.DeskStore(db_path)

    # Backup & restore CLI with clean DB
    db2 = tmp_path / "desk2.db"
    monkeypatch.setattr(settings, "DB_PATH", db2)
    monkeypatch.setattr(ibkr, "KILL_SWITCH", tmp_path / "STOP_ORDERS")
    with store_mod.DeskStore(db2) as st2:
        st2.ingest_news_item(
            item={"id": "bk_1", "source": "cnbc_top", "title": "AMD test"},
            mapped_etfs=["SOXL"],
            match_reasons=["Semiconductors"],
            now_utc=dt.datetime(2026, 12, 7, 15, 0, tzinfo=UTC),
            market_session="RTH",
        )

    backup_out: list[str] = []
    rc = cli.backup_cmd([f"--dest={tmp_path / 'backups'}"], out=backup_out.append)
    assert rc == 0
    bk_info = json.loads("\n".join(backup_out))
    bk_file = Path(bk_info["backup_db"])
    assert bk_file.is_file() and bk_info["user_version"] == store_mod.SCHEMA_VERSION and bk_info["integrity_ok"] is True

    # Restore refuses while an active worker lease is held
    with store_mod.DeskStore(db2) as st2:
        active_lease = st2.acquire_worker_lease(
            worker_instance_id="w_busy",
            ttl_seconds=300,
            now_utc=settings.utcnow(),
        )
        msg_busy: list[str] = []
        assert cli.restore_cmd([str(bk_file), "--force"], out=msg_busy.append) == 2
        assert "Refused restore" in msg_busy[0]
        st2.release_worker_lease(active_lease, now_utc=settings.utcnow())

    # Restore succeeds when stopped and ensures STOP_ORDERS kill switch exists
    assert not (tmp_path / "STOP_ORDERS").exists()
    msg_ok: list[str] = []
    assert cli.restore_cmd([str(bk_file), "--force"], out=msg_ok.append) == 0
    res_info = json.loads("\n".join(msg_ok))
    assert res_info["kill_switch_active_after"] is True
    assert (tmp_path / "STOP_ORDERS").is_file()
