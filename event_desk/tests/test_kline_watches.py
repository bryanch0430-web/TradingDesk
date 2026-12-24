"""Offline unit and integration tests for AI K-line / candle-change watches (desk.watches)."""

from __future__ import annotations

import datetime as dt
import json
import logging
from decimal import Decimal

import pytest

from event_desk import agent, api, llm, risk, settings, watches, worker
from event_desk import store as store_mod
from event_desk.data import Bar
from event_desk.data_freshness import Freshness
from event_desk.market_data import IntradayBarsResult, MarketDataService, Quote

UTC = dt.timezone.utc


def _daily_bars(symbol: str = "UPRO", n: int = 70, start_px: str = "100.00") -> list[Bar]:
    out: list[Bar] = []
    d = dt.date(2026, 8, 3)
    p = Decimal(start_px)
    while len(out) < n:
        if d.weekday() < 5:
            out.append(Bar(d, p, p + Decimal("1.00"), p - Decimal("1.00"), p + Decimal("0.20"), Decimal("100000")))
        d += dt.timedelta(days=1)
    return out


def _intraday_bars(
    closes: list[str | float],
    *,
    opens: list[str | float] | None = None,
    highs: list[str | float] | None = None,
    lows: list[str | float] | None = None,
    vols: list[int] | None = None,
    step_minutes: int = 5,
    start_utc: dt.datetime | None = None,
) -> list[dict]:
    t0 = start_utc or dt.datetime(2026, 12, 9, 14, 30, tzinfo=UTC)
    out: list[dict] = []
    for i, c_raw in enumerate(closes):
        c = Decimal(str(c_raw))
        o = Decimal(str(opens[i])) if opens else c - Decimal("0.10")
        h = Decimal(str(highs[i])) if highs else max(o, c) + Decimal("0.15")
        lo = Decimal(str(lows[i])) if lows else min(o, c) - Decimal("0.15")
        v = vols[i] if vols else 10000
        out.append(
            {
                "bar_utc": (t0 + dt.timedelta(minutes=step_minutes * i)).isoformat(timespec="seconds"),
                "open": str(o),
                "high": str(h),
                "low": str(lo),
                "close": str(c),
                "volume": str(v),
            }
        )
    return out


def test_evaluate_watch_price_vwap_sma20_and_pct_conditions():
    # CLOSE_ABOVE / CLOSE_BELOW / BREAK_HIGH / BREAK_LOW
    bars_up = _intraday_bars(
        ["120.00"] * 20 + ["120.75"],
        highs=["120.20"] * 20 + ["121.10"],
        lows=["119.80"] * 20 + ["120.10"],
        vols=[10000] * 20 + [15000],
    )
    assert watches.evaluate_watch({"condition": "CLOSE_ABOVE", "target_price": "120.50", "min_vol_ratio": "1.2"}, bars_up)["triggered"] is True
    assert watches.evaluate_watch({"condition": "CLOSE_ABOVE", "target_price": "120.50", "min_vol_ratio": "2.0"}, bars_up)["triggered"] is False
    assert watches.evaluate_watch({"condition": "BREAK_HIGH", "target_price": "121.00", "min_vol_ratio": "0"}, bars_up)["triggered"] is True
    assert watches.evaluate_watch({"condition": "CLOSE_BELOW", "target_price": "120.50", "min_vol_ratio": "0"}, bars_up)["triggered"] is False

    bars_dn = _intraday_bars(
        ["120.00"] * 20 + ["119.20"],
        highs=["120.20"] * 20 + ["119.90"],
        lows=["119.80"] * 20 + ["118.90"],
    )
    assert watches.evaluate_watch({"condition": "CLOSE_BELOW", "target_price": "119.50", "min_vol_ratio": "0"}, bars_dn)["triggered"] is True
    assert watches.evaluate_watch({"condition": "BREAK_LOW", "target_price": "119.00", "min_vol_ratio": "0"}, bars_dn)["triggered"] is True

    # RECLAIM_SMA20 & RECLAIM_VWAP
    bars_reclaim = _intraday_bars(
        ["102.00"] * 12 + ["99.00"] * 7 + ["99.50", "101.50"],
        opens=["102.00"] * 12 + ["99.00"] * 7 + ["99.60", "99.80"],
        vols=[5000] * 12 + [5000] * 7 + [5000, 12000],
    )
    assert watches.evaluate_watch({"condition": "RECLAIM_SMA20", "timeframe": "5m", "min_vol_ratio": "0"}, bars_reclaim)["triggered"] is True
    assert watches.evaluate_watch({"condition": "RECLAIM_VWAP", "timeframe": "5m", "min_vol_ratio": "0"}, bars_reclaim)["triggered"] is True

    # SQUEEZE_BREAKOUT
    sq_closes = [100.0 + (0.6 if i % 2 == 0 else -0.6) for i in range(15)] + [100.0] * 14 + [101.5]
    sq_highs = [c + (0.8 if i < 29 else 0.2) for i, c in enumerate(sq_closes)]
    sq_lows = [c - (0.8 if i < 29 else 0.1) for i, c in enumerate(sq_closes)]
    sq_opens = [100.0] * 29 + [100.2]
    sq_vols = [10000] * 29 + [22000]
    bars_sq = _intraday_bars(sq_closes, opens=sq_opens, highs=sq_highs, lows=sq_lows, vols=sq_vols, step_minutes=60)
    assert watches.evaluate_watch({"condition": "SQUEEZE_BREAKOUT", "timeframe": "1h", "min_vol_ratio": "0"}, bars_sq)["triggered"] is True

    # PCT_MOVE (positive and negative)
    assert watches.evaluate_watch({"condition": "PCT_MOVE", "target_pct": "0.50", "min_vol_ratio": "0"}, bars_up)["triggered"] is True
    assert watches.evaluate_watch({"condition": "PCT_MOVE", "target_pct": "-0.50", "min_vol_ratio": "0"}, bars_dn)["triggered"] is True
    assert watches.evaluate_watch({"condition": "PCT_MOVE", "target_pct": "1.50", "min_vol_ratio": "0"}, bars_up)["triggered"] is False


def test_store_kline_watch_upsert_cap_expire_and_atomic_trigger(tmp_path):
    store = store_mod.DeskStore(tmp_path / "watches.db")
    t0 = dt.datetime(2026, 12, 9, 15, 0, tzinfo=UTC)

    w1 = store.upsert_kline_watch(
        symbol="UPRO",
        timeframe="5m",
        condition="CLOSE_ABOVE",
        target_price="120.50",
        min_vol_ratio="1.20",
        note="Initial thesis",
        ttl_hours=4,
        created_utc=t0,
        expires_utc=t0 + dt.timedelta(hours=4),
        source_research_id="res_1",
    )
    w1_upd = store.upsert_kline_watch(
        symbol="UPRO",
        timeframe="5m",
        condition="CLOSE_ABOVE",
        target_price="121.00",
        min_vol_ratio="1.30",
        note="Updated thesis",
        ttl_hours=6,
        created_utc=t0 + dt.timedelta(minutes=5),
        expires_utc=t0 + dt.timedelta(hours=6),
        source_research_id="res_2",
    )
    assert w1_upd["watch_id"] == w1["watch_id"]
    assert w1_upd["target_price"] == "121.00"
    assert len(store.list_kline_watches(status="ACTIVE")) == 1

    # Enforce max active cap (12)
    extra_syms = ["SPXU", "SOXL", "SOXS", "TECL", "TECS", "FAS", "FAZ", "LABU", "LABD", "TNA", "TZA"]
    for s in extra_syms:
        store.upsert_kline_watch(
            symbol=s,
            timeframe="5m",
            condition="RECLAIM_VWAP",
            ttl_hours=2,
            created_utc=t0,
            expires_utc=t0 + dt.timedelta(hours=2),
        )
    assert len(store.list_kline_watches(status="ACTIVE", limit=20)) == 12
    with pytest.raises(ValueError, match="maximum active"):
        store.upsert_kline_watch(
            symbol="ERX",
            timeframe="5m",
            condition="RECLAIM_VWAP",
            ttl_hours=2,
            created_utc=t0,
            expires_utc=t0 + dt.timedelta(hours=2),
        )

    # Atomic one-shot trigger
    ok, ev_id = store.trigger_kline_watch(
        watch_id=w1["watch_id"],
        trigger_price="121.15",
        bar_utc=(t0 + dt.timedelta(minutes=10)).isoformat(timespec="seconds"),
        detail="UPRO 5m close 121.15 >= 121.00",
        now_utc=t0 + dt.timedelta(minutes=10),
        market_session="RTH",
    )
    assert ok is True and ev_id is not None
    ok2, ev2 = store.trigger_kline_watch(
        watch_id=w1["watch_id"],
        trigger_price="121.25",
        bar_utc=(t0 + dt.timedelta(minutes=15)).isoformat(timespec="seconds"),
        detail="duplicate",
        now_utc=t0 + dt.timedelta(minutes=15),
        market_session="RTH",
    )
    assert ok2 is False and ev2 is None
    ev = store.get_event(ev_id)
    assert ev is not None and ev["event_type"] == "KLINE_WATCH"

    # Cancel and expire
    active = store.list_kline_watches(status="ACTIVE", limit=20)
    assert store.cancel_kline_watch(active[0]["watch_id"], now_utc=t0 + dt.timedelta(minutes=20)) is True
    assert store.expire_kline_watches(t0 + dt.timedelta(hours=3)) >= 1
    assert store.list_kline_watches(status="ACTIVE", limit=20) == []
    store.close()


def test_agent_set_list_cancel_kline_watch_and_risk_gate_exclusion(tmp_path, monkeypatch):
    cfg = settings.load()
    cfg["execution"]["mode"] = "paper_submit"
    cfg["execution"]["paper_account"] = "DU1234567"
    cfg["llm"]["require_tool_before_trade"] = True
    monkeypatch.setenv("DESK_PAPER_ACCOUNT", "DU1234567")

    clock = dt.datetime(2026, 12, 9, 15, 0, tzinfo=UTC)
    store = store_mod.DeskStore(tmp_path / "agent_watch.db")
    bars_map = {e.symbol: _daily_bars(e.symbol) for e in cfg["etfs"]}
    md = MarketDataService(store=store, daily_bars_override=bars_map)

    ev = {
        "event_id": "ev_news_watch_1",
        "event_type": "NEWS",
        "source": "fed_press",
        "market_session": "RTH",
        "published_utc": clock.isoformat(timespec="seconds"),
        "received_utc": clock.isoformat(timespec="seconds"),
        "symbols": ["UPRO", "SPXU"],
        "headline": "Fed holds steady; traders watch 120.50 resistance on UPRO",
        "payload": {},
    }
    snap = {
        "source": "ibkr_paper",
        "account": "DU****567",
        "account_exact": "DU1234567",
        "port": 4002,
        "readonly_only": False,
        "taken_utc": clock.isoformat(timespec="seconds"),
        "values": {"NetLiquidation": "100000", "AvailableFunds": "50000"},
        "positions": [],
    }
    replies = iter(
        [
            json.dumps(
                {
                    "tool": "set_kline_watch",
                    "args": {
                        "symbol": "UPRO",
                        "timeframe": "5m",
                        "condition": "CLOSE_ABOVE",
                        "target_price": "120.50",
                        "min_vol_ratio": "1.2",
                        "ttl_hours": 6,
                        "note": "Reclaim 120.50 post-FOMC",
                    },
                    "why": "Wait for candle confirmation above 120.50",
                }
            ),
            json.dumps({"tool": "list_kline_watches", "args": {"symbol": "UPRO"}, "why": "Confirm tracker stored"}),
            json.dumps(
                {
                    "final": {
                        "outcome": "HOLD",
                        "market_view": "Waiting for UPRO 5m close > 120.50 via watch.",
                        "decisions": [
                            {
                                "symbol": "UPRO",
                                "action": "HOLD",
                                "size_pct": 0,
                                "holding_days": 1,
                                "stop_pct": 0,
                                "conviction": 0.4,
                                "evidence": ["set_kline_watch UPRO CLOSE_ABOVE 120.50"],
                                "rationale": "Set 5m tracker above 120.50 before committing.",
                            }
                        ],
                        "no_trade_reason": "Waiting for 120.50 breakout watch",
                    }
                }
            ),
        ]
    )
    res = agent.run_research(
        event=ev,
        store=store,
        market_data=md,
        holdings_snapshot=snap,
        cfg=cfg,
        caller=lambda _s, _u: {"text": next(replies), "models": ["claude-sonnet-5-5"]},
        clock=lambda: clock,
    )
    assert res["status"] == "OK"
    active = store.list_kline_watches(status="ACTIVE", symbol="UPRO")
    assert len(active) == 1 and active[0]["target_price"] == "120.50"

    pre = agent._build_preloaded_context(
        event=ev,
        as_of_utc=clock,
        holdings_for_model=snap,
        market_data=md,
        store=store,
        cfg=cfg,
        is_replay=False,
    )
    assert len(pre["active_watches"]) == 1 and pre["active_watches"][0]["symbol"] == "UPRO"

    # Watch-only tool call MUST NOT satisfy require_tool_before_trade for BUY
    fake_md = MarketDataService(
        store=store,
        daily_bars_override=bars_map,
        quote_fetcher=lambda sym: Quote(
            sym, Decimal("120.00"), Decimal("120.05"), Decimal("120.02"), clock.isoformat(timespec="seconds"), "ibkr_paper", False, True,
            freshness=Freshness.LIVE,
        ),
    )
    fake_buy_run = {
        "research_id": "res_watch_only_buy",
        "status": "OK",
        "started_utc": clock.isoformat(timespec="seconds"),
        "completed_utc": clock.isoformat(timespec="seconds"),
        "decisions": [{"symbol": "UPRO", "action": "BUY", "size_pct": 10, "holding_days": 2, "stop_pct": 6}],
        "tool_calls": [{"tool_name": "set_kline_watch", "status": "OK"}],
    }
    rk = risk.evaluate_and_reserve(
        research_run=fake_buy_run,
        proposals=fake_buy_run["decisions"],
        event=ev,
        holdings_snapshot=snap,
        store=store,
        market_data=fake_md,
        cfg=cfg,
        now_utc=clock,
        kill_switch_path=tmp_path / "STOP_ORDERS",
        baseline_path=tmp_path / "baseline.json",
    )
    assert rk["orders"] == []
    assert rk["risk_checks"][0]["decision_status"] == "REJECTED"
    store.close()


def test_worker_scan_kline_watches_triggers_event_and_routes_to_sonnet(tmp_path, caplog):
    cfg = settings.load()
    cur_t = [dt.datetime(2026, 12, 9, 16, 15, tzinfo=UTC)]
    store = store_mod.DeskStore(tmp_path / "scan_watch.db")
    w_row = store.upsert_kline_watch(
        symbol="UPRO",
        timeframe="5m",
        condition="CLOSE_ABOVE",
        target_price="120.50",
        note="Breakout above 120.50",
        ttl_hours=4,
        created_utc=cur_t[0],
        expires_utc=cur_t[0] + dt.timedelta(hours=4),
    )

    cur_bars = _intraday_bars(["120.00"] * 20 + ["120.20"])
    md = MarketDataService(
        store=store,
        daily_bars_override={"UPRO": _daily_bars("UPRO")},
        timeframe_fetcher=lambda sym, tf: IntradayBarsResult(
            sym, tf, True, False, "ibkr_paper", "America/New_York", cur_t[0].isoformat(timespec="seconds"), "", list(cur_bars)
        ),
    )
    w = worker.DeskWorker(cfg=cfg, store=store, market_data=md, executor=None, clock=lambda: cur_t[0])

    r1 = w.scan_kline_watches_once(only_rth_intraday=True)
    assert r1["checked"] == 1 and r1["events_created"] == []

    # Advance 5 minutes and add bar closing above target -> triggers watch & creates KLINE_WATCH event
    cur_t[0] = cur_t[0] + dt.timedelta(minutes=5)
    cur_bars.append(
        {
            "bar_utc": cur_t[0].isoformat(timespec="seconds"),
            "open": "120.20",
            "high": "120.95",
            "low": "120.15",
            "close": "120.80",
            "volume": "15000",
        }
    )
    with caplog.at_level(logging.INFO, logger="event_desk.worker"):
        r2 = w.scan_kline_watches_once(only_rth_intraday=True)
    assert len(r2["events_created"]) == 1
    assert f"kline watch {w_row['watch_id']} triggered: " in caplog.text and r2["events_created"][0] in caplog.text
    ev = store.get_event(r2["events_created"][0])
    assert ev is not None and ev["event_type"] == "KLINE_WATCH"
    assert "Breakout above 120.50" in ev["headline"]
    assert store.list_kline_watches(status="ACTIVE") == []
    assert store.list_kline_watches(status="TRIGGERED")[0]["watch_id"] == w_row["watch_id"]

    # Subsequent scan must not re-fire
    assert w.scan_kline_watches_once(only_rth_intraday=True)["events_created"] == []
    assert llm.select_model(cfg, trigger_type="KLINE_WATCH", market_session="RTH", trigger_source="ai_kline_tracker") == "claude-sonnet-5-5"
    store.close()


def test_api_watches_list_cancel_and_chart_overlay(tmp_path):
    cfg = settings.load()
    now_t = dt.datetime(2026, 12, 9, 16, 0, tzinfo=UTC)
    store = store_mod.DeskStore(tmp_path / "api_watch.db")
    bars_map = {"UPRO": _daily_bars("UPRO")}
    md = MarketDataService(store=store, daily_bars_override=bars_map)
    w = store.upsert_kline_watch(
        symbol="UPRO",
        timeframe="1d",
        condition="CLOSE_ABOVE",
        target_price="105.00",
        note="Daily reclaim",
        ttl_hours=24,
        created_utc=now_t,
        expires_utc=now_t + dt.timedelta(hours=24),
    )

    c1, p1 = api.handle_request(
        method="GET", path="/api/desk/watches", query={"status": ["ACTIVE"]}, body=None,
        store=store, cfg=cfg, market_data=md, clock=lambda: now_t,
    )
    assert c1 == 200 and len(p1["items"]) == 1

    c_chart, p_chart = api.handle_request(
        method="GET", path="/api/desk/chart", query={"symbol": ["UPRO"], "timeframe": ["1d"]}, body=None,
        store=store, cfg=cfg, market_data=md, clock=lambda: now_t,
    )
    assert c_chart == 200 and len(p_chart["watches"]) == 1 and p_chart["watches"][0]["watch_id"] == w["watch_id"]

    c_can, p_can = api.handle_request(
        method="POST", path=f"/api/desk/watches/{w['watch_id']}/cancel", query={}, body={},
        store=store, cfg=cfg, market_data=md, clock=lambda: now_t,
    )
    assert c_can == 200 and p_can["cancelled"] is True
    assert store.list_kline_watches(status="ACTIVE") == []
    store.close()


def test_kline_watch_release_guard_blocks_excluded_symbol(tmp_path):
    cfg = settings.load()
    bad_sym = "T" + "Q" * 3
    now_t = dt.datetime(2026, 12, 9, 15, 0, tzinfo=UTC)
    with store_mod.DeskStore(tmp_path / "guard_watch.db") as store:
        with pytest.raises(ValueError):
            store.upsert_kline_watch(
                symbol=bad_sym,
                timeframe="5m",
                condition="CLOSE_ABOVE",
                target_price="50.00",
                created_utc=now_t,
                expires_utc=now_t + dt.timedelta(hours=4),
            )
        with pytest.raises(ValueError):
            watches.validate_watch_spec(symbol=bad_sym, timeframe="5m", condition="CLOSE_ABOVE", target_price="50.00", universe={"UPRO"})
        with pytest.raises(ValueError):
            agent._run_event_tool(
                name="set_kline_watch",
                args={"symbol": bad_sym, "timeframe": "5m", "condition": "CLOSE_ABOVE", "target_price": "50.00"},
                research_id="res_bad",
                as_of_utc=now_t,
                started_utc=now_t,
                holdings_for_model={},
                market_data=MarketDataService(store=store),
                store=store,
                cfg=cfg,
                is_replay=False,
            )


def test_worker_watch_ignores_a_previous_days_bar_unless_the_fund_is_held(tmp_path):
    """Before today's first bar arrives, the newest 5m bar is yesterday's: a watch must wait, except on a held fund."""
    now = dt.datetime(2026, 12, 10, 14, 35, tzinfo=UTC)  # 09:35 ET
    store = store_mod.DeskStore(tmp_path / "old_bar_watch.db")
    for sym in ("UPRO", "TMV"):
        store.upsert_kline_watch(
            symbol=sym,
            timeframe="5m",
            condition="CLOSE_ABOVE",
            target_price="120.50",
            note="",
            ttl_hours=24,
            created_utc=now - dt.timedelta(hours=2),
            expires_utc=now + dt.timedelta(hours=22),
        )
    bars = _intraday_bars(["120.00"] * 20 + ["120.80"])  # all from 2026-12-09
    md = MarketDataService(
        store=store,
        daily_bars_override={s: _daily_bars(s) for s in ("UPRO", "TMV")},
        timeframe_fetcher=lambda sym, tf: IntradayBarsResult(
            sym, tf, True, False, "ibkr_paper", "America/New_York", now.isoformat(timespec="seconds"), "", list(bars)
        ),
    )
    w = worker.DeskWorker(cfg=settings.load(), store=store, market_data=md, executor=None, clock=lambda: now)
    w._held_symbols = lambda: {"TMV"}
    assert len(w.scan_kline_watches_once()["events_created"]) == 1
    assert [x["symbol"] for x in store.list_kline_watches(status="ACTIVE")] == ["UPRO"]

    w._held_symbols = lambda: None  # holdings unknown: nothing is held back
    assert len(w.scan_kline_watches_once()["events_created"]) == 1
    store.close()
