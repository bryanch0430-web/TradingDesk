"""Replay research sees nothing after its as-of time, and replay runs stay isolated from live state.

The downtime backfill re-asks the AI what it would have decided at a missed exit trigger (e.g. 12-15 20:45Z).
Offline: DeskStore on tmp_path, daily_bars_override, cached intraday rows, fake fetchers; no network, no IBKR.
"""

from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal

from event_desk import agent, analytics, settings
from event_desk import store as store_mod
from event_desk.data import Bar
from event_desk.market_data import MarketDataService

UTC = dt.timezone.utc
AS_OF = dt.datetime(2026, 12, 15, 20, 46, tzinfo=UTC)  # 15:46 New York, 14 min before the 12-15 close
D_PREV = dt.date(2026, 12, 14)
D_SAME = dt.date(2026, 12, 15)
HOLDINGS = {"source": "replay", "values": {"NetLiquidation": "100000"}, "positions": []}

SENT_DAILY = "777777"  # close of the same-day (12-15) daily bar, unclosed at as_of
SENT_5M = "666661"  # 20:45Z 5m bar: closes 20:50Z
SENT_1H = "666662"  # 20:00Z 1h bar: closes 21:00Z
SENT_1M = "666663"  # 20:46Z 1m bar: closes 20:47Z
SENT_NEWS = "SENTINEL_NEWS_AFTER_ASOF"
SENT_MACRO = "SENTINEL_MACRO_AFTER_ASOF"
SENT_WATCH = "SENTINEL_WATCH_AFTER_ASOF"
SENT_RUN_LATER = "SENTINEL_RUN_STARTED_AFTER_ASOF"
SENT_RUN_LATE_DONE = "SENTINEL_RUN_COMPLETED_AFTER_ASOF"
SENT_RUN_BACKFILL = "SENTINEL_BACKFILL_RUN"
SENT_VOL_DAILY = "888888"  # volume of the same-day daily bar
SENT_VOL_INTRADAY = "555555"  # volume of each forming intraday bar


def _bar(d: dt.date, close: str, volume: str = "100000") -> Bar:
    c = Decimal(close)
    return Bar(d, c, c + Decimal("1"), c - Decimal("1"), c, Decimal(volume))


def _history(n: int = 80, *, same_day: bool = True) -> list[Bar]:
    days: list[dt.date] = []
    d = D_PREV
    while len(days) < n:
        if d.weekday() < 5:
            days.append(d)
        d -= dt.timedelta(days=1)
    # varied volume, so a volume-derived leak (ADV, vol ratio) changes the output
    out = [_bar(day, str(50 + (i % 5)), str(100000 + 7000 * (i % 7))) for i, day in enumerate(reversed(days))]
    if same_day:
        out.append(_bar(D_SAME, SENT_DAILY, SENT_VOL_DAILY))
    return out


def _mtf_row(bar_utc: dt.datetime, close: str, volume: str = "1000") -> dict:
    return {"bar_utc": bar_utc.isoformat(timespec="seconds"), "open": close, "high": close, "low": close, "close": close, "volume": volume}


def _tool(name, args, md, store, cfg, *, as_of=AS_OF, is_replay=True, trigger_source=""):
    return agent._run_event_tool(
        name=name,
        args=args,
        research_id="res_probe",
        as_of_utc=as_of,
        started_utc=as_of,
        holdings_for_model=HOLDINGS,
        market_data=md,
        store=store,
        cfg=cfg,
        is_replay=is_replay,
        trigger_source=trigger_source,
    )


def _run(store, rid, *, started, completed=None, source="cnbc", view="", is_replay=False):
    store.create_research_run(
        research_id=rid,
        event_id=f"ev_{rid}",
        trigger_type="NEWS",
        trigger_source=source,
        as_of_utc=started,
        started_utc=started,
        provider="fake",
        model="fake",
        prompt_version="t",
        target_symbols=["SOXL"],
        trigger_snapshot={},
        holdings_snapshot={},
        is_replay=is_replay,
    )
    if completed is not None:
        store.complete_research_run(
            research_id=rid,
            completed_utc=completed,
            status="OK",
            model="fake",
            market_view=view,
            no_trade_reason=None,
            decisions=[{"symbol": "SOXL", "action": "HOLD"}],
            errors=[],
            latency={},
        )


def _status(store, rid) -> str:
    return store.get_research_detail(rid)["status"]


# ---------------------------------------------------------------- bars


def test_replay_excludes_forming_5m_bar(tmp_path):
    store = store_mod.DeskStore(tmp_path / "desk.db")
    store.upsert_mtf_bars(
        "SOXL",
        "5m",
        [_mtf_row(dt.datetime(2026, 12, 15, 20, 40, tzinfo=UTC), "50"), _mtf_row(dt.datetime(2026, 12, 15, 20, 45, tzinfo=UTC), SENT_5M)],
        "ibkr_paper",
        False,
        AS_OF,
    )
    store.upsert_mtf_bars(
        "SOXL",
        "1h",
        [_mtf_row(dt.datetime(2026, 12, 15, 19, 0, tzinfo=UTC), "50"), _mtf_row(dt.datetime(2026, 12, 15, 20, 0, tzinfo=UTC), SENT_1H)],
        "ibkr_paper",
        False,
        AS_OF,
    )
    md = MarketDataService(store=store)
    m5 = md.get_timeframe_bars("SOXL", "5m", AS_OF, limit=50, as_of_utc=AS_OF, is_replay=True)
    assert m5.bars[-1]["bar_utc"] == "2026-12-15T20:40:00+00:00"
    h1 = md.get_timeframe_bars("SOXL", "1h", AS_OF, limit=50, as_of_utc=AS_OF, is_replay=True)
    assert h1.bars[-1]["bar_utc"] == "2026-12-15T19:00:00+00:00"
    # once the bar has closed it is visible
    at_close = dt.datetime(2026, 12, 15, 20, 50, tzinfo=UTC)
    assert md.get_timeframe_bars("SOXL", "5m", at_close, as_of_utc=at_close, is_replay=True).bars[-1]["close"] == SENT_5M
    # live behaviour unchanged: a fresh cache returns every bar up to now
    live = md.get_timeframe_bars("SOXL", "5m", AS_OF, limit=50, as_of_utc=AS_OF, is_replay=False)
    assert live.bars[-1]["bar_utc"] == "2026-12-15T20:45:00+00:00"
    store.close()


def test_replay_1m_is_cache_only_and_excludes_forming_bar(tmp_path):
    store = store_mod.DeskStore(tmp_path / "desk.db")
    store.upsert_intraday_bars(
        "SOXL",
        [_mtf_row(dt.datetime(2026, 12, 15, 20, 45, tzinfo=UTC), "50"), _mtf_row(dt.datetime(2026, 12, 15, 20, 46, tzinfo=UTC), SENT_1M)],
        "ibkr_paper",
        False,
        AS_OF,
    )
    calls: list = []
    md = MarketDataService(
        store=store,
        intraday_fetcher=lambda s: calls.append(s),
        fallback_intraday_fetcher=lambda s: calls.append(("fb", s)),
    )
    t = AS_OF + dt.timedelta(seconds=30)
    m1 = md.get_timeframe_bars("SOXL", "1m", t, limit=50, as_of_utc=t, is_replay=True)
    assert m1.bars[-1]["bar_utc"] == "2026-12-15T20:45:00+00:00"
    empty = md.get_timeframe_bars("SOXS", "1m", t, limit=50, as_of_utc=t, is_replay=True)
    assert empty.available is False and empty.bars == []
    assert calls == []
    store.close()


def test_replay_bars_hide_a_fetch_time_after_as_of(tmp_path):
    """Bars filled after the restart carry that fetch time in updated_utc; a replay result must not show it."""
    store = store_mod.DeskStore(tmp_path / "desk.db")
    fetched = dt.datetime(2026, 12, 16, 7, 0, tzinfo=UTC)  # after the outage
    store.upsert_mtf_bars("SOXL", "5m", [_mtf_row(dt.datetime(2026, 12, 15, 20, 40, tzinfo=UTC), "50")], "ibkr_paper", False, fetched)
    store.upsert_intraday_bars("SOXL", [_mtf_row(dt.datetime(2026, 12, 15, 20, 40, tzinfo=UTC), "50")], "ibkr_paper", False, fetched)
    md = MarketDataService(store=store)
    for tf in ("5m", "1m"):
        res = md.get_timeframe_bars("SOXL", tf, AS_OF, as_of_utc=AS_OF, is_replay=True).to_dict()
        assert res["available"] is True and res["updated_utc"] == "2026-12-15T20:46:00+00:00"
        assert "2026-12-16" not in json.dumps(res)
    store.close()


def test_replay_daily_excludes_same_day_before_close(tmp_path):
    md = MarketDataService(daily_bars_override={"SOXL": [_bar(D_PREV, "50"), _bar(D_SAME, SENT_DAILY)]})
    before = md.get_daily_bars("SOXL", as_of_date=D_SAME, as_of_utc=dt.datetime(2026, 12, 15, 20, 46, tzinfo=UTC))
    assert before[-1].d == D_PREV
    after = md.get_daily_bars("SOXL", as_of_date=D_SAME, as_of_utc=dt.datetime(2026, 12, 15, 21, 5, tzinfo=UTC))
    assert after[-1].d == D_SAME
    assert md.get_daily_bars("SOXL", as_of_date=D_SAME)[-1].d == D_SAME  # without as_of_utc: unchanged


# ---------------------------------------------------------------- watches and run isolation


def test_cancel_kline_watch_noop_in_replay(tmp_path):
    store = store_mod.DeskStore(tmp_path / "desk.db")
    w = store.upsert_kline_watch(
        symbol="SOXL",
        timeframe="5m",
        condition="CLOSE_ABOVE",
        target_price="60",
        created_utc=AS_OF - dt.timedelta(hours=1),
        expires_utc=AS_OF + dt.timedelta(hours=5),
    )
    res = _tool("cancel_kline_watch", {"watch_id": w["watch_id"]}, MarketDataService(store=store), store, settings.load())
    assert res == {"skipped": "replay"}
    assert [x["watch_id"] for x in store.list_kline_watches(status="ACTIVE")] == [w["watch_id"]]
    store.close()


def test_stale_recovery_skips_backfill_runs(tmp_path):
    store = store_mod.DeskStore(tmp_path / "desk.db")
    now = dt.datetime(2026, 12, 16, 7, 0, tzinfo=UTC)
    ten_h_ago = now - dt.timedelta(hours=10)
    _run(store, "res_backfill", started=ten_h_ago, source="downtime_backfill", is_replay=True)
    _run(store, "res_replay", started=ten_h_ago, source="replay", is_replay=True)
    out = store.recover_stale_running_runs(now, stale_seconds=300)
    assert out["recovered_runs"] == 1
    assert _status(store, "res_backfill") == "RUNNING"
    assert _status(store, "res_replay") == "INTERRUPTED"
    store.close()


def test_past_research_pit_excludes_backfill(tmp_path):
    store = store_mod.DeskStore(tmp_path / "desk.db")
    t0 = dt.datetime(2026, 12, 15, 15, 0, tzinfo=UTC)
    _run(store, "res_live", started=t0, completed=t0 + dt.timedelta(seconds=20), view="live view")
    _run(store, "res_bf", started=t0 + dt.timedelta(minutes=5), completed=t0 + dt.timedelta(minutes=6), source="downtime_backfill", is_replay=True)
    got = [r["research_id"] for r in store.get_past_research_pit(before_utc=t0 + dt.timedelta(hours=1))]
    assert got == ["res_live"]
    store.close()


def test_past_research_pit_as_of_drops_runs_completed_later_and_masks_later_order_state(tmp_path):
    store = store_mod.DeskStore(tmp_path / "desk.db")
    _run(store, "res_done", started=AS_OF - dt.timedelta(hours=2), completed=AS_OF - dt.timedelta(hours=2) + dt.timedelta(seconds=30))
    _run(store, "res_late", started=AS_OF - dt.timedelta(minutes=1), completed=AS_OF + dt.timedelta(minutes=1), view=SENT_RUN_LATE_DONE)
    with store._lock:  # an order sent before as_of that filled only after it
        store._conn.execute(
            """
            INSERT INTO orders (order_ref, intent_key, risk_id, research_id, event_id, account_masked, port, symbol,
                                action, order_type, tif, quantity, status, filled_qty, remaining_qty, created_utc,
                                first_fill_utc, completed_utc, avg_fill_price)
            VALUES ('desk:res_done:SOXL:BUY', 'ik1', 'rk1', 'res_done', 'ev_res_done', 'DU***', 4002, 'SOXL',
                    'BUY', 'MKT', 'DAY', 10, 'FILLED', 10, 0, ?, ?, ?, '51.23')
            """,
            (
                (AS_OF - dt.timedelta(hours=2)).isoformat(timespec="seconds"),
                (AS_OF + dt.timedelta(minutes=5)).isoformat(timespec="seconds"),
                (AS_OF + dt.timedelta(minutes=5)).isoformat(timespec="seconds"),
            ),
        )
        store._conn.commit()
    runs = store.get_past_research_pit(before_utc=AS_OF, pit_as_of=AS_OF)
    assert [r["research_id"] for r in runs] == ["res_done"]
    (order,) = runs[0]["orders"]
    assert order["status"] != "FILLED" and order["avg_fill_price"] is None
    # live callers (no pit_as_of) keep today's output
    live = store.get_past_research_pit(before_utc=AS_OF + dt.timedelta(hours=1))
    assert {r["research_id"] for r in live} == {"res_done", "res_late"}
    store.close()


# ---------------------------------------------------------------- news, macro and the full sweep


def _news(store, nid: str, title: str, at: str) -> None:
    store.ingest_news_item(
        item={"id": nid, "source": "t", "title": title, "published_utc": at, "received_utc": at},
        mapped_etfs=["SOXL"],
        match_reasons=[],
        now_utc=AS_OF,
        market_session="RTH",
        skip_trigger=True,
    )


def _seed(store: store_mod.DeskStore, *, future: bool) -> None:
    """Data known at AS_OF, plus (future=True) one sentinel per kind of data that only exists after it."""
    _news(store, "n_before", "SOXL chip news before", "2026-12-15T20:30:00+00:00")
    store.save_macro_snapshot({"taken_utc": "2026-12-15T20:30:00+00:00", "regime": "NORMAL", "vix": 18.5})
    _news(store, "n_old", "SOXL chip news last week", "2026-12-08T15:00:00+00:00")
    _run(store, "res_done", started=AS_OF - dt.timedelta(days=5), completed=AS_OF - dt.timedelta(days=5, seconds=-30))
    store.upsert_kline_watch(
        symbol="SOXL",
        timeframe="5m",
        condition="CLOSE_ABOVE",
        target_price="60",
        note="watch set before as_of",
        created_utc=AS_OF - dt.timedelta(hours=1),
        expires_utc=AS_OF + dt.timedelta(hours=5),
    )
    for sym in ("SOXL", "UPRO"):
        t5, t1h = dt.datetime(2026, 12, 15, 14, 30, tzinfo=UTC), dt.datetime(2026, 12, 1, 14, 30, tzinfo=UTC)
        m5 = [_mtf_row(t5 + dt.timedelta(minutes=5 * i), str(50 + i % 3), str(1000 + 37 * (i % 9))) for i in range(75)]
        h1 = [_mtf_row(t1h + dt.timedelta(hours=i), str(50 + i % 4), str(5000 + 113 * (i % 11))) for i in range(100)]
        m1 = [_mtf_row(dt.datetime(2026, 12, 15, 20, 40, tzinfo=UTC), "50")]
        if future:
            m5.append(_mtf_row(dt.datetime(2026, 12, 15, 20, 45, tzinfo=UTC), SENT_5M, SENT_VOL_INTRADAY))
            h1.append(_mtf_row(dt.datetime(2026, 12, 15, 20, 0, tzinfo=UTC), SENT_1H, SENT_VOL_INTRADAY))
            m1.append(_mtf_row(dt.datetime(2026, 12, 15, 20, 46, tzinfo=UTC), SENT_1M, SENT_VOL_INTRADAY))
        store.upsert_mtf_bars(sym, "5m", m5, "ibkr_paper", False, AS_OF)
        store.upsert_mtf_bars(sym, "1h", h1, "ibkr_paper", False, AS_OF)
        store.upsert_intraday_bars(sym, m1, "ibkr_paper", False, AS_OF)
    if not future:
        return
    _news(store, "n_after", f"SOXL chip {SENT_NEWS}", "2026-12-15T20:50:00+00:00")
    store.save_macro_snapshot({"taken_utc": "2026-12-15T21:10:00+00:00", "regime": SENT_MACRO, "vix": 98.76})
    store.upsert_kline_watch(  # created after as_of
        symbol="SOXL",
        timeframe="5m",
        condition="CLOSE_BELOW",
        target_price="40",
        note=SENT_WATCH,
        created_utc=AS_OF + dt.timedelta(minutes=30),
        expires_utc=AS_OF + dt.timedelta(hours=6),
    )
    _run(store, "res_later", started=AS_OF + dt.timedelta(minutes=4), completed=AS_OF + dt.timedelta(minutes=5), view=SENT_RUN_LATER)
    _run(store, "res_late", started=AS_OF - dt.timedelta(minutes=1), completed=AS_OF + dt.timedelta(minutes=1), view=SENT_RUN_LATE_DONE)
    _run(
        store,
        "res_bf",
        started=AS_OF - dt.timedelta(hours=1),
        completed=AS_OF - dt.timedelta(minutes=59),
        source="downtime_backfill",
        view=SENT_RUN_BACKFILL,
        is_replay=True,
    )


def test_replay_news_and_macro_cut(tmp_path):
    store = store_mod.DeskStore(tmp_path / "desk.db")
    _seed(store, future=True)
    cfg = settings.load()
    md = MarketDataService(store=store, daily_bars_override={e.symbol: _history() for e in cfg["etfs"]})
    news_res = _tool("search_news", {"query": "chip", "symbol": "SOXL"}, md, store, cfg)
    assert [n["id"] for n in news_res] == ["n_before"]
    regime = _tool("get_market_regime", {}, md, store, cfg)
    assert regime["regime"] == "NORMAL"
    pre = agent._build_preloaded_context(
        event={"event_id": "ev", "symbols": ["SOXL"], "received_utc": AS_OF.isoformat()},
        as_of_utc=AS_OF,
        holdings_for_model=HOLDINGS,
        market_data=md,
        store=store,
        cfg=cfg,
        is_replay=True,
    )
    txt = json.dumps(pre, default=str)
    assert SENT_MACRO not in txt and "98.76" not in txt
    assert pre["market_regime"]["regime"] == "NORMAL"
    assert pre["market_pulse"]["as_of_utc"] == "2026-12-15T20:30:00+00:00"
    store.close()


def _sweep_args() -> dict[str, list[dict]]:
    return {
        "get_holdings": [{}],
        "get_quote": [{"symbol": "SOXL"}],
        "get_kline_summary": [{}, {"symbol": "SOXL"}],
        "get_bars": [{"symbol": "SOXL", "timeframe": tf, "n": 120} for tf in ("1d", "1h", "5m", "1m")],
        "get_mtf_summary": [{"symbol": "SOXL"}, {"symbol": "UPRO"}],
        "search_news": [{"query": "chip", "hours": 168}, {"symbol": "SOXL", "hours": 168}],
        "get_market_regime": [{}],
        "get_macro_calendar": [{}],
        "get_signal_stats": [{}, {"symbol": "SOXL"}],
        "get_kline_analogs": [{"symbol": "SOXL"}],
        "get_event_analogs": [{"symbol": "SOXL"}, {"symbol": "SOXL", "query": "chip"}],
        "get_past_decisions": [{"n": 10}],
        "get_extended_session_move": [{"symbol": "SOXL"}],
        "get_options_sentiment": [{"symbol": "SOXL"}],
        "get_sector_rs_and_cot": [{}],
        "get_portfolio_risk": [{"candidates": ["SOXL", "UPRO"]}],
        "get_implied_move": [{"symbol": "SOXL"}],
        "get_rebalance_flow": [{"theme_or_symbol": "SOXL"}],
        "get_liquidity": [{"symbol": "SOXL"}],
        "get_etf_nav": [{"symbol": "SOXL"}],
        "set_kline_watch": [{"symbol": "SOXL", "condition": "CLOSE_ABOVE", "target_price": "60"}],
        "list_kline_watches": [{}, {"symbol": "SOXL"}],
        "cancel_kline_watch": [{"watch_id": "kw_x"}],
    }


def _drop_volatile(obj):
    """analytics' `cache` (memory/disk/computed) and the random watch id differ between two runs; nothing else may."""
    if isinstance(obj, dict):
        return {k: _drop_volatile(v) for k, v in obj.items() if k not in ("cache", "watch_id")}
    if isinstance(obj, list):
        return [_drop_volatile(v) for v in obj]
    return obj


def _sweep(db_path, *, future: bool) -> tuple[dict[str, str], list]:
    """Preload + every EVENT_TOOLS entry, replay at AS_OF; returns {name: json} and the live-fetcher calls."""
    analytics.clear_cache()  # each run computes its own diagnostics; a memory hit would hide a difference
    store = store_mod.DeskStore(db_path)
    cfg = settings.load()
    _seed(store, future=future)
    calls: list = []

    def _boom(*a):
        calls.append(a)
        raise AssertionError("a live fetcher was called in replay")

    md = MarketDataService(
        store=store,
        daily_bars_override={e.symbol: _history(same_day=future) for e in cfg["etfs"]},
        quote_fetcher=_boom,
        intraday_fetcher=_boom,
        timeframe_fetcher=_boom,
        fallback_timeframe_fetcher=_boom,
        fallback_quote_fetcher=_boom,
        fallback_intraday_fetcher=_boom,
    )
    outputs: dict[str, str] = {}
    pre = agent._build_preloaded_context(
        event={"event_id": "ev", "symbols": ["SOXL", "UPRO"], "received_utc": AS_OF.isoformat()},
        as_of_utc=AS_OF,
        holdings_for_model={**HOLDINGS, "positions": [{"symbol": "SOXL", "quantity": "10", "avg_cost": "50"}]},
        market_data=md,
        store=store,
        cfg=cfg,
        is_replay=True,
    )
    assert {t["symbol"] for t in pre["target_mtf"]} == {"SOXL", "UPRO"}  # the sweep really exercised MTF
    outputs["preload"] = json.dumps(_drop_volatile(pre), default=str, sort_keys=True)
    for name, arg_list in _sweep_args().items():
        for i, args in enumerate(arg_list):
            try:
                res = _tool(name, args, md, store, cfg)
            except ValueError as exc:  # input errors are fine: they show no data
                res = {"error": str(exc)}
            outputs[f"{name}#{i}"] = json.dumps(_drop_volatile(res), default=str, sort_keys=True)
    store.close()
    return outputs, calls


def test_replay_sweep_preload_and_every_tool_see_nothing_after_as_of(tmp_path):
    """Seed one sentinel per kind of later data; neither the preload nor any EVENT_TOOLS entry may show one."""
    assert set(_sweep_args()) == set(agent.EVENT_TOOLS)  # a new tool must be added to this sweep
    outputs, calls = _sweep(tmp_path / "future.db", future=True)
    sentinels = [SENT_DAILY, SENT_5M, SENT_1H, SENT_1M, SENT_NEWS, SENT_MACRO, "98.76"]
    sentinels += [SENT_WATCH, SENT_RUN_LATER, SENT_RUN_LATE_DONE, SENT_RUN_BACKFILL, SENT_VOL_DAILY, SENT_VOL_INTRADAY]
    leaks = [(k, s) for k, txt in outputs.items() for s in sentinels if s in txt]
    assert leaks == []
    assert calls == []
    # the sweep saw data from before as_of (not just empty results)
    assert '"n_before"' in outputs["search_news#0"]
    assert '"2026-12-14"' in outputs["get_bars#0"]
    assert "2026-12-15T20:40:00+00:00" in outputs["get_bars#2"]
    assert "watch set before as_of" in outputs["list_kline_watches#0"]
    assert '"res_done"' in outputs["get_past_decisions#0"]


def test_replay_output_is_identical_with_and_without_later_data(tmp_path):
    """Derived values (returns, correlations, RS, analog stats) hide a leak from a sentinel search: the same replay
    with every later bar, news item, snapshot, watch and run removed must produce exactly the same context."""
    with_future, _ = _sweep(tmp_path / "future.db", future=True)
    without, _ = _sweep(tmp_path / "past_only.db", future=False)
    diff = sorted(k for k in with_future if with_future[k] != without[k])
    assert diff == []


def test_replay_twin_runs_compute_diagnostics_fresh(tmp_path, monkeypatch):
    """Guard for the twin test: the second run computes its own diagnostics instead of a memory hit on the first's."""
    real = analytics.symbol_vol_profile
    computed: list[int] = []

    def counting(*a, **k):
        computed[-1] += 1
        return real(*a, **k)

    monkeypatch.setattr(analytics, "symbol_vol_profile", counting)
    for name, future in (("a.db", True), ("b.db", False)):
        computed.append(0)
        _sweep(tmp_path / name, future=future)
    assert computed[0] > 0 and computed[1] > 0


def test_replay_hides_watch_edited_after_as_of(tmp_path):
    """A watch upserted again after as_of carries the later note/target: replay must not show it (updated_utc <= t)."""
    store = store_mod.DeskStore(tmp_path / "desk.db")
    cfg = settings.load()
    kept = store.upsert_kline_watch(
        symbol="UPRO", timeframe="5m", condition="CLOSE_ABOVE", target_price="60", note="unchanged since before",
        created_utc=AS_OF - dt.timedelta(hours=2), expires_utc=AS_OF + dt.timedelta(hours=4),
    )
    store.upsert_kline_watch(
        symbol="SOXL", timeframe="5m", condition="CLOSE_ABOVE", target_price="60", note="set before as_of",
        created_utc=AS_OF - dt.timedelta(hours=1), expires_utc=AS_OF + dt.timedelta(hours=5),
    )
    store.upsert_kline_watch(  # same symbol/timeframe/condition while ACTIVE: edits the row above
        symbol="SOXL", timeframe="5m", condition="CLOSE_ABOVE", target_price="64.1357", note=SENT_WATCH,
        created_utc=AS_OF + dt.timedelta(minutes=10), expires_utc=AS_OF + dt.timedelta(hours=6),
    )
    md = MarketDataService(store=store, daily_bars_override={e.symbol: _history() for e in cfg["etfs"]})
    items = _tool("list_kline_watches", {}, md, store, cfg)["items"]
    assert [w["watch_id"] for w in items] == [kept["watch_id"]]
    pre = agent._build_preloaded_context(
        event={"event_id": "ev", "symbols": ["SOXL"], "received_utc": AS_OF.isoformat()},
        as_of_utc=AS_OF,
        holdings_for_model=HOLDINGS,
        market_data=md,
        store=store,
        cfg=cfg,
        is_replay=True,
    )
    assert [w["watch_id"] for w in pre["active_watches"]] == [kept["watch_id"]]
    assert SENT_WATCH not in json.dumps(pre) and "64.1357" not in json.dumps(pre["active_watches"])
    store.close()


def test_replay_hides_news_published_before_but_received_after_as_of(tmp_path):
    """Ruling R11: an item the desk had not received by as_of is hidden, even if published before it."""
    store = store_mod.DeskStore(tmp_path / "desk.db")
    cfg = settings.load()
    _news(store, "n_seen", "SOXL chip seen in time", "2026-12-15T20:30:00+00:00")
    store.ingest_news_item(
        item={
            "id": "n_late",
            "source": "t",
            "title": "SOXL chip fetched after restart",
            "published_utc": "2026-12-15T20:40:00+00:00",
            "received_utc": "2026-12-16T07:00:00+00:00",
        },
        mapped_etfs=["SOXL"],
        match_reasons=[],
        now_utc=AS_OF,
        market_session="RTH",
        skip_trigger=True,
    )
    md = MarketDataService(store=store, daily_bars_override={e.symbol: _history() for e in cfg["etfs"]})
    for args in ({"query": "chip", "hours": 48}, {"symbol": "SOXL", "hours": 48}):
        assert [n["id"] for n in _tool("search_news", args, md, store, cfg)] == ["n_seen"]
    analogs_res = _tool("get_event_analogs", {"symbol": "SOXL", "query": "chip"}, md, store, cfg)
    assert "n_late" not in json.dumps(analogs_res)
    store.close()


def test_backfill_past_decisions_exclude_replay_runs(tmp_path):
    """A downtime backfill sees the live desk's past runs only; historical `replay` runs (even ones executed later
    for an earlier date) never were the live desk's decisions. Other callers keep today's behaviour."""
    store = store_mod.DeskStore(tmp_path / "desk.db")
    cfg = settings.load()
    t0 = AS_OF - dt.timedelta(days=1)
    _run(store, "res_live", started=t0, completed=t0 + dt.timedelta(seconds=30), view="live")
    _run(store, "res_hist", started=t0 + dt.timedelta(hours=1), completed=t0 + dt.timedelta(hours=1, seconds=30), source="replay", is_replay=True)
    md = MarketDataService(store=store, daily_bars_override={e.symbol: _history() for e in cfg["etfs"]})

    def ids(res):
        return [r["research_id"] for r in res["runs"]]

    assert ids(_tool("get_past_decisions", {"n": 10}, md, store, cfg, trigger_source="downtime_backfill")) == ["res_live"]
    assert ids(_tool("get_past_decisions", {"n": 10}, md, store, cfg)) == ["res_hist", "res_live"]  # plain replay
    assert ids(_tool("get_past_decisions", {"n": 10}, md, store, cfg, is_replay=False)) == ["res_hist", "res_live"]  # live
    assert [r["research_id"] for r in store.get_past_research_pit(before_utc=AS_OF)] == ["res_hist", "res_live"]
    store.close()
