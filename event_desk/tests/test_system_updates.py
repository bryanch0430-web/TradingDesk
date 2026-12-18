"""Offline unit tests for the 6 system performance, filtering, exit, and observability updates."""

from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal

from event_desk import agent, api, exits, macro_calendar, mtf, news, settings, worker
from event_desk import store as store_mod
from event_desk.data import Bar
from event_desk.data_freshness import Freshness
from event_desk.market_data import MarketDataService, Quote

UTC = dt.timezone.utc


def _bars(n: int = 80, close_px: str = "50.00") -> list[Bar]:
    out: list[Bar] = []
    d = dt.date(2026, 8, 3)
    p = Decimal(close_px)
    while len(out) < n:
        if d.weekday() < 5:
            out.append(Bar(d, p, p + Decimal("1.00"), p - Decimal("1.00"), p, Decimal("100000")))
        d += dt.timedelta(days=1)
    return out


def test_preloaded_context_includes_all_four_macro_symbols(tmp_path):
    cfg = settings.load()
    now = dt.datetime(2026, 12, 8, 15, 0, tzinfo=UTC)
    store = store_mod.DeskStore(tmp_path / "preload.db")
    bars_map = {e.symbol: _bars() for e in cfg["etfs"]}
    md = MarketDataService(store=store, daily_bars_override=bars_map)
    ev = {
        "event_id": "ev_macro4",
        "event_type": "NEWS",
        "symbols": ["UPRO", "SPXU", "TMF", "TMV"],
        "received_utc": now.isoformat(timespec="seconds"),
        "payload": {},
    }
    pre = agent._build_preloaded_context(
        event=ev,
        as_of_utc=now,
        holdings_for_model={"source": "ibkr_paper", "values": {"NetLiquidation": "100000", "AvailableFunds": "50000"}, "positions": []},
        market_data=md,
        store=store,
        cfg=cfg,
        is_replay=True,
    )
    stat_syms = {row["symbol"] for row in pre["target_stats"]["etfs"]}
    mtf_syms = {row["symbol"] for row in pre["target_mtf"]}
    assert stat_syms == {"UPRO", "SPXU", "TMF", "TMV"}
    assert mtf_syms == {"UPRO", "SPXU", "TMF", "TMV"}
    store.close()


def test_worker_holdings_cache_reduces_ibkr_calls_and_refreshes_on_buy(tmp_path):
    cfg = settings.load()
    cfg["execution"]["mode"] = "paper_submit"
    cfg["execution"]["paper_account"] = "DU1234567"
    cfg["llm"]["require_tool_before_trade"] = False
    cfg["llm"]["risk_review"] = {"enabled": False}  # this test is about the holdings cache, not the review
    now = [dt.datetime(2026, 12, 8, 15, 0, tzinfo=UTC)]

    store = store_mod.DeskStore(tmp_path / "cache.db")
    md = MarketDataService(
        store=store,
        daily_bars_override={e.symbol: _bars() for e in cfg["etfs"]},
        quote_fetcher=lambda sym: Quote(
            symbol=sym,
            bid=Decimal("50.00"),
            ask=Decimal("50.02"),
            last=Decimal("50.01"),
            quote_utc=now[0],
            source="ibkr_paper",
            is_delayed=False,
            available=True,
            freshness=Freshness.LIVE,
        ),
    )

    snap_calls = {"n": 0}

    class _FakeExecutor:
        def fetch_snapshot(self, probe_writable: bool = False):
            snap_calls["n"] += 1
            return {
                "source": "ibkr_paper",
                "account": "DU****567",
                "account_exact": "DU1234567",
                "port": 4002,
                "taken_utc": now[0].isoformat(timespec="seconds"),
                "connection_status": "CONNECTED",
                "readonly_only": False,
                "values": {"NetLiquidation": "100000", "AvailableFunds": "50000", "TotalCashValue": "50000"},
                "currency_info": {"base_currency": "USD", "fx_base_per_usd": "1", "native_values": {}},
                "positions": [],
                "open_orders": [],
            }

        def submit_order(self, intent, _store):
            return {**intent.to_record(), "status": "Submitted", "sent_utc": now[0].isoformat(timespec="seconds")}

    action_mode = {"buy": False}

    def fake_llm(_s, _u):
        if action_mode["buy"]:
            return {
                "text": json.dumps(
                    {
                        "final": {
                            "outcome": "OK",
                            "market_view": "buy catalyst",
                            "decisions": [
                                {
                                    "symbol": "SOXL",
                                    "action": "BUY",
                                    "size_pct": 10,
                                    "holding_days": 1,
                                    "stop_pct": 5,
                                    "conviction": 0.7,
                                    "evidence": ["ev_buy_1"],
                                    "rationale": "test",
                                }
                            ],
                        }
                    }
                ),
                "models": ["test"],
            }
        return {"text": '{"final": {"outcome": "HOLD", "market_view": "hold", "decisions": []}}', "models": ["test"]}

    w = worker.DeskWorker(
        cfg=cfg,
        store=store,
        market_data=md,
        executor=_FakeExecutor(),
        llm_caller=fake_llm,
        clock=lambda: now[0],
        kill_switch_path=tmp_path / "STOP_ORDERS",
        baseline_path=tmp_path / "baseline.json",
    )

    # 3 HOLD events within 5 seconds reuse the initial cached snapshot (only 1 fetch_snapshot call).
    for i in range(3):
        now[0] += dt.timedelta(seconds=2)
        ev = {
            "event_id": f"ev_h_{i}",
            "event_type": "NEWS",
            "source": "cnbc_top",
            "market_session": "RTH",
            "published_utc": now[0].isoformat(timespec="seconds"),
            "received_utc": now[0].isoformat(timespec="seconds"),
            "symbols": ["SOXL"],
            "headline": f"Hold item {i}",
            "payload": {},
        }
        w.process_event(ev, no_submit=False)
    assert snap_calls["n"] == 1

    # A BUY decision inside the cache window triggers an uncached fresh post-research snapshot before risk reserve.
    action_mode["buy"] = True
    now[0] += dt.timedelta(seconds=2)
    buy_ev = {
        "event_id": "ev_buy_1",
        "event_type": "NEWS",
        "source": "cnbc_top",
        "market_session": "RTH",
        "published_utc": now[0].isoformat(timespec="seconds"),
        "received_utc": now[0].isoformat(timespec="seconds"),
        "symbols": ["SOXL"],
        "headline": "Buy catalyst",
        "payload": {},
    }
    res_buy = w.process_event(buy_ev, no_submit=False)
    assert len(res_buy["orders"]) == 1
    assert snap_calls["n"] == 2
    store.close()


def test_run_forever_throttles_check_exits_once(tmp_path, monkeypatch):
    class _StopLoop(BaseException):
        pass

    cfg = settings.load()
    cfg["macro"]["enabled"] = False
    cfg["mtf"]["scan_enabled"] = False
    cfg["worker"]["exits_poll_seconds"] = 20
    now = dt.datetime(2026, 12, 8, 15, 0, tzinfo=UTC)
    store = store_mod.DeskStore(tmp_path / "throttle.db")
    md = MarketDataService(store=store, daily_bars_override={e.symbol: _bars() for e in cfg["etfs"]})

    w = worker.DeskWorker(
        cfg=cfg,
        store=store,
        market_data=md,
        executor=None,
        llm_caller=lambda _s, _u: {"text": "{}"},
        clock=lambda: now,
    )
    monkeypatch.setattr(w, "refresh_daily_prices_once", lambda *a, **kw: {"updated": []})
    monkeypatch.setattr(w, "poll_news_once", lambda *a, **kw: {"new_items": 0})
    monkeypatch.setattr(w, "poll_sec_edgar_once", lambda *a, **kw: {"new_items": 0})
    monkeypatch.setattr(w, "poll_finnhub_once", lambda *a, **kw: {"new_items": 0})
    monkeypatch.setattr(w, "poll_macro_once", lambda *a, **kw: {})
    monkeypatch.setattr(w, "scan_kline_alerts_once", lambda *a, **kw: {"events_created": []})
    monkeypatch.setattr(w, "process_pending_events", lambda *a, **kw: [])

    mono_now = [100.0]
    monkeypatch.setattr(worker.time, "monotonic", lambda: mono_now[0])

    exit_calls = {"n": 0}
    monkeypatch.setattr(w, "check_exits_once", lambda: exit_calls.__setitem__("n", exit_calls["n"] + 1) or [])

    sleeps = {"n": 0}

    def fake_sleep(_sec):
        sleeps["n"] += 1
        if sleeps["n"] == 1:
            mono_now[0] = 101.0
        elif sleeps["n"] == 2:
            mono_now[0] = 102.0
        elif sleeps["n"] == 3:
            mono_now[0] = 125.0
        else:
            raise _StopLoop()

    try:
        w.run_forever(once=False, sleep_fn=fake_sleep)
    except _StopLoop:
        pass

    # Ran on t=100.0, skipped t=101.0 & t=102.0, ran again at t=125.0 (>20s).
    assert exit_calls["n"] == 2
    store.close()


def test_expanded_noise_patterns_filter_yieldmax_and_radar_listicles():
    cfg = settings.load()
    noisy_items = [
        {"source": "seekingalpha_currents", "title": "YieldMax NVDA Option Income Strategy ETF declares $0.0766 dividend"},
        {"source": "finnhub:Yahoo", "title": "Should JPMorgan Diversified Return U.S. Equity ETF (JPUS) Be on Your Investing Radar?"},
        {"source": "finnhub:Yahoo", "title": "Is JPMorgan Equity ETF (JPIN) a Strong ETF Right Now?"},
        {"source": "finnhub:Yahoo", "title": "ExxonMobil Looks Cheap. Is It A Real Bargain?"},
        {"source": "finnhub:ChartMill", "title": "AMD unusual options flow spotted"},
    ]
    for it in noisy_items:
        flagged, reason = news.is_noise_news(it, cfg)
        assert flagged is True, f"Expected noise flag for {it}, got {reason!r}"

    kept, _ = news.is_noise_news({"source": "bls_news", "title": "BLS CPI inflation cools below forecast"}, cfg)
    assert kept is False


def test_trailing_stop_high_watermark_and_take_profit(tmp_path):
    cfg = settings.load()
    cfg["profitability"]["default_trailing_stop_pct"] = 6.0
    cfg["profitability"]["default_take_profit_pct"] = 12.0

    store = store_mod.DeskStore(tmp_path / "exits.db")
    t0 = dt.datetime(2026, 12, 8, 15, 0, tzinfo=UTC)
    marks = {"SOXL": Decimal("55.00"), "UPRO": Decimal("56.50")}

    md = MarketDataService(
        store=store,
        daily_bars_override={"SOXL": _bars(), "UPRO": _bars()},
        quote_fetcher=lambda sym: Quote(
            symbol=sym,
            bid=marks[sym],
            ask=marks[sym] + Decimal("0.02"),
            last=marks[sym],
            quote_utc=t0,
            source="ibkr_paper",
            is_delayed=False,
            available=True,
            freshness=Freshness.LIVE,
        ),
    )

    # 1. SOXL rises +10% (50 -> 55): watermark recorded, no exit triggered yet; UPRO +13% (50 -> 56.50) hits TAKE_PROFIT.
    snap = {
        "positions": [
            {"symbol": "SOXL", "quantity": "10", "avg_cost": "50.00"},
            {"symbol": "UPRO", "quantity": "10", "avg_cost": "50.00"},
        ]
    }
    e1 = exits.check_position_exits(holdings_snapshot=snap, store=store, market_data=md, cfg=cfg, now_utc=t0)
    assert len(e1) == 1 and e1[0]["symbol"] == "UPRO" and e1[0]["reason_code"] == "TAKE_PROFIT"

    # 2. SOXL pulls back from 55.00 peak to 51.50 (-6.36% off peak, still > 50.00 cost): triggers TRAILING_STOP.
    marks["SOXL"] = Decimal("51.50")
    t1 = t0 + dt.timedelta(minutes=5)
    e2 = exits.check_position_exits(
        holdings_snapshot={"positions": [{"symbol": "SOXL", "quantity": "10", "avg_cost": "50.00"}]},
        store=store,
        market_data=md,
        cfg=cfg,
        now_utc=t1,
    )
    assert len(e2) == 1 and e2[0]["reason_code"] == "TRAILING_STOP"
    ev = store.get_event(e2[0]["event_id"])
    assert ev is not None and ev["payload"]["peak_price"] == "55.00"
    store.close()


def test_regime_api_exposes_llm_routing_and_fallbacks(tmp_path, monkeypatch):
    cfg = settings.load()
    cfg["macro"]["enabled"] = False
    monkeypatch.setenv("DEEPSEEK_API_KEY", "ds-secret-123")
    now = dt.datetime(2026, 12, 8, 15, 0, tzinfo=UTC)
    store = store_mod.DeskStore(tmp_path / "api_llm.db")
    md = MarketDataService(store=store, daily_bars_override={e.symbol: _bars() for e in cfg["etfs"]})

    code, payload = api.handle_request(
        method="GET",
        path="/api/desk/regime",
        query={},
        body=None,
        store=store,
        cfg=cfg,
        market_data=md,
        clock=lambda: now,
    )
    assert code == 200
    assert "llm" in payload
    assert payload["llm"]["routing"]["fast_model"]
    assert "deepseek_api" in payload["llm"]["configured_fallbacks"]
    assert "ds-secret-123" not in json.dumps(payload)
    store.close()


def test_official_gov_rss_enriches_title_only_press_release_body():
    news.clear_gov_body_cache()
    now_t = dt.datetime(2026, 12, 9, 19, 1, 0, tzinfo=UTC)
    fomc_url = "https://www.federalreserve.gov/newsevents/pressreleases/monetary20261209a.htm"
    evil_url = "https://evil.example.com/release.htm"
    rss_xml = (
        f'<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel>'
        f"<item><title>Federal Reserve issues FOMC statement</title>"
        f"<description>Federal Reserve issues FOMC statement</description>"
        f"<link>{fomc_url}</link>"
        f"<pubDate>Wed, 09 Dec 2026 19:00:00 GMT</pubDate></item>"
        f"<item><title>Untrusted release</title>"
        f"<description>Untrusted release</description>"
        f"<link>{evil_url}</link>"
        f"<pubDate>Wed, 09 Dec 2026 19:00:00 GMT</pubDate></item>"
        f"</channel></rss>"
    ).encode("utf-8")
    article_html = (
        b"<html><head><script>ignored()</script></head><body>"
        b"<div id='article'><p>The Committee decided to raise the target range for the federal funds rate "
        b"by 25 basis points to 4-1/2 to 4-3/4 percent.</p></div></body></html>"
    )
    fetched: list[str] = []

    class FakeResp:
        def __init__(self, body: bytes):
            self._body = body
            self.headers = {}

        def read(self, _n: int = -1) -> bytes:
            return self._body

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

    def fake_opener(req, timeout=20):
        u = req.full_url
        fetched.append(u)
        if u == fomc_url:
            return FakeResp(article_html)
        return FakeResp(rss_xml)

    cfg = {
        "news": {
            "max_trigger_news_age_hours": 6,
            "rss": [{"name": "fed_press", "url": "https://www.federalreserve.gov/feeds/press_all.xml"}],
        }
    }
    items1, _ = news.poll_rss(cfg, now_t, opener=fake_opener)
    assert len(items1) == 2
    assert "25 basis points" in items1[0]["summary"]
    assert "ignored()" not in items1[0]["summary"]
    assert evil_url not in fetched
    assert fetched.count(fomc_url) == 1

    # Second poll reuses cached press-release body without re-fetching fomc_url
    items2, _ = news.poll_rss(cfg, now_t, opener=fake_opener)
    assert "25 basis points" in items2[0]["summary"]
    assert fetched.count(fomc_url) == 1
    news.clear_gov_body_cache()


def test_mtf_rsi_bull_div_rejects_thin_5m_volume():
    cfg = settings.load()
    ny = settings.NY
    as_of = dt.datetime(2026, 12, 8, 16, 0, tzinfo=UTC)
    daily_up = []
    d = dt.date(2026, 8, 1)
    i = 0
    while len(daily_up) < 70:
        if d.weekday() < 5:
            p = Decimal("30") + Decimal(i) * Decimal("0.2")
            daily_up.append(Bar(d, p, p + Decimal("1"), p - Decimal("0.5"), p + Decimal("0.3"), Decimal("100000")))
            i += 1
        d += dt.timedelta(days=1)

    def _bars_from(start_ny: dt.datetime, step_m: int, closes: list[float], *, opens=None, lows=None, vols=None):
        out = []
        for idx, c in enumerate(closes):
            o = opens[idx] if opens else (closes[idx - 1] if idx > 0 else c - 0.05)
            h = max(o, c) + 0.15
            lo = lows[idx] if lows else min(o, c) - 0.15
            v = vols[idx] if vols else 10000.0
            out.append(
                {
                    "bar_utc": (start_ny + dt.timedelta(minutes=step_m * idx)).astimezone(UTC).isoformat(timespec="seconds"),
                    "open": f"{o:.2f}",
                    "high": f"{h:.2f}",
                    "low": f"{lo:.2f}",
                    "close": f"{c:.2f}",
                    "volume": str(int(v)),
                }
            )
        return out

    h1_closes = [50.0] * 10 + [50.0 - 1.5 * k for k in range(1, 9)] + [38.0 + 1.1 * k for k in range(1, 6)] + [41.0, 39.2, 37.8]
    h1_div = _bars_from(dt.datetime(2026, 12, 3, 9, 30, tzinfo=ny), 60, h1_closes)
    m5_closes = [37.8 - 0.02 * k for k in range(24)] + [38.10]
    m5_opens = [37.8 - 0.02 * k for k in range(24)] + [37.45]
    m5_lows = [37.7 - 0.02 * k for k in range(24)] + [37.30]

    # Thin 5m volume (vol_ratio20 = 0.20 < 0.75) -> blocked from MTF_RSI_BULL_DIV
    m5_thin = _bars_from(
        dt.datetime(2026, 12, 8, 10, 0, tzinfo=ny),
        5,
        m5_closes,
        opens=m5_opens,
        lows=m5_lows,
        vols=[10000.0] * 24 + [2000.0],
    )
    res_thin = mtf.analyze_mtf("SOXL", daily_up, h1_div, m5_thin, cfg=cfg, as_of_utc=as_of)
    assert res_thin["setup_code"] != "MTF_RSI_BULL_DIV"
    assert "MTF_RSI_BULL_DIV" not in res_thin["active_setups"]

    # Normal 5m volume (vol_ratio20 = 1.00 >= 0.75) -> confirmed MTF_RSI_BULL_DIV
    m5_ok = _bars_from(
        dt.datetime(2026, 12, 8, 10, 0, tzinfo=ny),
        5,
        m5_closes,
        opens=m5_opens,
        lows=m5_lows,
        vols=[10000.0] * 25,
    )
    res_ok = mtf.analyze_mtf("SOXL", daily_up, h1_div, m5_ok, cfg=cfg, as_of_utc=as_of)
    assert res_ok["setup_code"] == "MTF_RSI_BULL_DIV"


def test_macro_calendar_distinguishes_intraday_vs_overnight_gap_risk_scope():
    cfg = settings.load()
    # 14:05 ET on Wed 2026-12-09 (RTH); next HIGH impact is US CPI next morning pre-open (18.4h away)
    post_fomc = dt.datetime(2026, 12, 9, 19, 5, 0, tzinfo=UTC)
    cal_overnight = macro_calendar.upcoming_events(post_fomc, cfg=cfg)
    assert cal_overnight["high_impact_imminent"] is True
    assert cal_overnight["gap_risk_scope"] == "OVERNIGHT_HOLD_ONLY"

    # 13:30 ET on Wed 2026-12-09 (RTH); 0.5h before 14:00 ET FOMC decision inside today's RTH
    pre_fomc = dt.datetime(2026, 12, 9, 18, 30, 0, tzinfo=UTC)
    cal_intraday = macro_calendar.upcoming_events(pre_fomc, cfg=cfg)
    assert cal_intraday["high_impact_imminent"] is True
    assert cal_intraday["gap_risk_scope"] == "IMMEDIATE_INTRADAY"


def test_list_decisions_reports_running_outcome_until_completed(tmp_path):
    store = store_mod.DeskStore(tmp_path / "running_dec.db")
    t0 = dt.datetime(2026, 12, 9, 19, 10, 0, tzinfo=UTC)
    store.create_research_run(
        research_id="res_running_1",
        event_id="ev_running_1",
        trigger_type="NEWS",
        trigger_source="fed_press",
        as_of_utc=t0,
        started_utc=t0,
        provider="claude_cli",
        model="claude-sonnet-5-5",
        prompt_version="test",
        target_symbols=["UPRO", "SPXU"],
        trigger_snapshot={"headline": "FOMC presser"},
        holdings_snapshot={},
    )
    rows = store.list_decisions()
    assert len(rows) == 1
    assert rows[0]["status"] == "RUNNING"
    assert rows[0]["outcome"] == "RUNNING"
    assert [r["research_id"] for r in store.list_decisions(outcome="RUNNING")] == ["res_running_1"]

    t1 = t0 + dt.timedelta(seconds=25)
    store.complete_research_run(
        research_id="res_running_1",
        completed_utc=t1,
        status="OK",
        model="claude-sonnet-5-5",
        market_view="Done",
        no_trade_reason="Stay flat",
        decisions=[],
        errors=[],
        latency={},
    )
    done_rows = store.list_decisions()
    assert done_rows[0]["status"] == "OK"
    assert done_rows[0]["outcome"] == "HOLD"
    assert done_rows[0]["completed_utc"] is not None
    store.close()
