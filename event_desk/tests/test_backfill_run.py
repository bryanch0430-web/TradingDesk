"""Downtime backfill orchestrator: missed exit triggers -> AI research as of each trigger -> simulated exits.

Offline only: DeskStore on tmp_path, cached 5m bars, daily_bars_override, a scripted fake model; no executor, no IBKR,
no network. The 12-15 outage: last CONNECTED snapshot 18:10:53Z, first one after the restart 12-16 04:54:07Z.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
import re
from decimal import Decimal

import pytest

from event_desk import alpaca, analytics, backfill, backfill_rules, calendar, data, ibkr, llm, mtf, settings, worker
from event_desk import store as store_mod
from event_desk.backfill_state import capture_outage_state
from event_desk.backfill_types import BACKFILL_QUOTE_SOURCE, Bar
from event_desk.market_data import IntradayBarsResult, MarketDataService

UTC = dt.timezone.utc
D = Decimal
DAY = dt.date(2026, 12, 15)
GAP_START = dt.datetime(2026, 12, 15, 18, 10, 53, tzinfo=UTC)
GAP_END = dt.datetime(2026, 12, 16, 4, 54, 7, tzinfo=UTC)
T_EOD = dt.datetime(2026, 12, 15, 20, 45, tzinfo=UTC)  # 15:45 New York: EOD_EXIT on the last planned day
FAZ_COST = "40.22266125"

# Bars starting at or after the 20:45Z trigger carry sentinel prices: none may reach the AI of a 20:45Z research.
LATE = {
    dt.datetime(2026, 12, 15, 20, 45, tzinfo=UTC): ("40.1515", "40.2525", "40.1313", "40.1717"),
    dt.datetime(2026, 12, 15, 20, 50, tzinfo=UTC): ("40.1818", "40.2626", "40.1414", "40.1919"),
    dt.datetime(2026, 12, 15, 20, 55, tzinfo=UTC): ("40.1616", "40.2424", "40.1212", "40.1111"),
}
DAILY_CLOSE_1215 = "47.7777"  # the 12-15 daily close: not known at 20:45Z


# ---------------------------------------------------------------- store fixtures (same shape as Task 2's tests)


def _snap(taken, positions, status="CONNECTED", open_orders=()):
    return {
        "taken_utc": taken,
        "source": "ibkr_paper",
        "account": "DU***",
        "port": 4002,
        "connection_status": status,
        "values": {"NetLiquidation": "100000", "AvailableFunds": "30000"},
        "positions": list(positions),
        "open_orders": list(open_orders),
    }


def _pos(sym, qty, cost):
    return {"symbol": sym, "quantity": str(qty), "avg_cost": str(cost), "sec_type": "STK"}


def _entry(st, sym, stop_pct=2.5, days=1):
    rid, ref = f"r_{sym}", f"ord_{sym}"
    with st._lock:
        st._conn.execute(
            "INSERT INTO research_runs (research_id, event_id, trigger_type, trigger_source, as_of_utc, "
            "started_utc, provider, model, prompt_version, status, decisions_json, trigger_snapshot_json, "
            "holdings_snapshot_json) VALUES (?,'e','NEWS','x','2026-12-15T16:00:00+00:00',"
            "'2026-12-15T16:00:00+00:00','p','m','v','OK',?, '{}', '{}')",
            (rid, json.dumps([{"symbol": sym, "action": "BUY", "stop_pct": stop_pct, "holding_days": days}])),
        )
        st._conn.execute(
            "INSERT INTO orders (order_ref, intent_key, risk_id, research_id, event_id, account_masked, port, "
            "symbol, action, order_type, tif, quantity, status, filled_qty, remaining_qty, avg_fill_price, "
            "created_utc, first_fill_utc) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                ref,
                "ik_" + ref,
                "rk",
                rid,
                "e",
                "DU***",
                4002,
                sym,
                "BUY",
                "MKT",
                "DAY",
                79,
                "FILLED",
                79,
                0,
                "40.2",
                "2026-12-15T16:40:00+00:00",
                "2026-12-15T16:43:00+00:00",
            ),
        )


def _bar_rows(day=DAY, *, low_at: dict | None = None, late=True) -> list[dict]:
    open_utc, close_utc = calendar.session_bounds_utc(day)
    rows, t = [], open_utc
    while t + dt.timedelta(minutes=5) <= close_utc:
        o, h, lo, c = LATE[t] if (late and t in LATE) else ("40.2000", "40.3000", "40.1000", "40.2000")
        if low_at and t in low_at:
            lo = low_at[t]
        rows.append({"bar_utc": t.isoformat(), "open": o, "high": h, "low": lo, "close": c, "volume": "1000"})
        t += dt.timedelta(minutes=5)
    return rows


def _seed_bars(st, sym, rows=None, source="ibkr_paper"):
    st.upsert_mtf_bars(sym, "5m", rows if rows is not None else _bar_rows(), source, False, GAP_END)


def _daily_history(n=80) -> list[data.Bar]:
    days, d = [], DAY - dt.timedelta(days=1)
    while len(days) < n:
        if calendar.is_trading_day(d):
            days.append(d)
        d -= dt.timedelta(days=1)
    bars = [data.Bar(x, D(40 + i % 3), D(41 + i % 3), D(39 + i % 3), D(40 + i % 3), D(100000)) for i, x in enumerate(reversed(days))]
    bars.append(data.Bar(DAY, D("40.5"), D("48"), D("39"), D(DAILY_CLOSE_1215), D(100000)))
    return bars


def _cfg(enabled=True):
    cfg = settings.load()
    cfg["execution"]["mode"] = "paper_submit"
    cfg["execution"]["port"] = ibkr.PAPER_PORT
    cfg["downtime_backfill"] = {"enabled": enabled, "min_gap_minutes": 10}
    cfg["llm"]["risk_review"] = {"enabled": False}  # the scripted model answers research only
    cfg["profitability"]["eod_exit_minutes_before_close"] = 15  # these fixtures are built on a 20:45Z EOD_EXIT trigger
    return cfg


def _boom(*a, **k):
    raise AssertionError("a live fetcher / executor / real model was touched by the backfill")


def _md(st, cfg, **fetchers) -> MarketDataService:
    return MarketDataService(store=st, daily_bars_override={e.symbol: _daily_history() for e in cfg["etfs"]}, **fetchers)


def _state(st, cfg, positions=(("FAZ", 79, FAZ_COST),), gap_end=GAP_END):
    st.save_holdings_snapshot(_snap(GAP_START.isoformat(), [_pos(*p) for p in positions]))
    for p in positions:
        _entry(st, p[0])
    return capture_outage_state(st, cfg, gap_start=GAP_START, gap_end=gap_end, basis="heartbeat")


# ---------------------------------------------------------------- scripted model


def _final(decisions, outcome="OK", reason=None):
    return json.dumps({"final": {"outcome": outcome, "market_view": "v", "decisions": decisions, "no_trade_reason": reason}})


def _sell(sym):
    return {
        "symbol": sym,
        "action": "SELL",
        "size_pct": 0,
        "holding_days": 0,
        "stop_pct": 0,
        "conviction": 0.7,
        "evidence": ["get_quote"],
        "rationale": "exit as planned",
    }


class _Model:
    """Fake model. Per research: first a get_quote of the trigger symbol, then the scripted final for that symbol.

    script["SYM:REASON"] or script["SYM"]: list of symbols to SELL | "HOLD" | "BAD" (decisions not a list -> validation
    error) | "RAISE"."""

    _EV = re.compile(r"\(event (ev_bf_out_\d{8}T\d{6}Z_([A-Z0-9.]+)_([A-Z_]+)_\d{4}-\d{2}-\d{2}) /")

    def __init__(self, script: dict | None = None, tools: list[str] | dict | None = None):
        self.script = script or {}
        self.tools = tools
        self.calls: list[tuple[str, str]] = []
        self.models: list[str] = []
        self.steps: dict[str, int] = {}

    def factory(self, model, retry_model=None):  # retry_model: time exits (llm.make_caller), not scripted here
        self.models.append(model)
        return self

    def __call__(self, system, user):
        self.calls.append((system, user))
        m = self._EV.search(user)
        ev, sym, reason = m.group(1), m.group(2), m.group(3)
        n = self.steps[ev] = self.steps.get(ev, 0) + 1
        tools = self.tools.get(sym) if isinstance(self.tools, dict) else self.tools
        tools = tools or [json.dumps({"tool": "get_quote", "args": {"symbol": sym}, "why": "bid before exit"})]
        if n <= len(tools):
            return {"text": tools[n - 1], "models": ["fake-model"]}
        what = self.script.get(f"{sym}:{reason}", self.script.get(sym, "HOLD"))
        if what == "RAISE":
            raise RuntimeError("model unavailable")
        if what == "BAD":
            return {"text": json.dumps({"final": {"outcome": "OK", "market_view": "v", "decisions": "oops"}}), "models": ["fake-model"]}
        if what == "HOLD":
            hold = {
                "symbol": sym,
                "action": "HOLD",
                "size_pct": 0,
                "holding_days": 0,
                "stop_pct": 0,
                "conviction": 0.5,
                "evidence": ["get_quote"],
                "rationale": "keep",
            }
            return {"text": _final([hold], reason="keep"), "models": ["fake-model"]}
        return {"text": _final([_sell(s) for s in what]), "models": ["fake-model"]}

    def researched(self) -> list[str]:
        return sorted(self.steps)


# ---------------------------------------------------------------- env


@pytest.fixture(autouse=True)
def _hermetic(tmp_path, monkeypatch):
    analytics.clear_cache()
    monkeypatch.setattr(ibkr, "KILL_SWITCH", tmp_path / "STOP_ORDERS")  # off
    monkeypatch.setattr(ibkr, "PaperExecutor", _boom)
    monkeypatch.setattr(llm, "make_caller", _boom)
    # backfill_cmd configures the package logger (file handler, propagate off): never in tests, or caplog goes blind
    monkeypatch.setattr(worker, "configure_logging", lambda *a, **k: None)


@pytest.fixture
def env(tmp_path):
    st = store_mod.DeskStore(tmp_path / "desk.db")
    cfg = _cfg()
    yield st, cfg
    st.close()


def _run(st, cfg, state, model, md=None, **kw):
    md = md or _md(st, cfg)
    return backfill.run_backfill(store=st, cfg=cfg, market_data=md, caller_factory=model.factory, state=state, **kw)


def _rows(st):
    return st.list_downtime_exits()


def _count(st, table, where="1=1"):
    with st._lock:
        return st._conn.execute(f"SELECT COUNT(*) FROM {table} WHERE {where}").fetchone()[0]


def _outage(st, oid):
    with st._lock:
        r = st._conn.execute("SELECT * FROM downtime_outages WHERE outage_id = ?", (oid,)).fetchone()
    return dict(r) if r else None


def _fixture_syms(st, research_id) -> list[str]:
    snap = st.get_research_detail(research_id)["holdings_snapshot"]
    return sorted(str(p["symbol"]) for p in snap.get("positions") or [])


# ---------------------------------------------------------------- tests


def test_1215_eod_sell_applied(env):
    st, cfg = env
    for s in ("FAZ",):
        _seed_bars(st, s)
    state = _state(st, cfg)
    model = _Model({"FAZ": ["FAZ"]})
    res = _run(st, cfg, state, model)
    rows = _rows(st)
    assert len(rows) == 1
    r = rows[0]
    assert (r["symbol"], r["reason_code"], r["ny_date"], r["status"], r["decision"]) == ("FAZ", "EOD_EXIT", "2026-12-15", "APPLIED", "SELL")
    assert r["fill_basis"] == "next_5m_open"
    assert settings.parse_utc(r["fill_utc"]) == dt.datetime(2026, 12, 15, 20, 50, tzinfo=UTC)
    assert D(r["fill_price"]) == D("40.1818")  # the 20:50Z bar's open
    assert D(r["quantity"]) == D("79") and D(r["avg_cost"]) == D(FAZ_COST)
    assert settings.parse_utc(r["trigger_utc"]) == T_EOD
    assert r["research_id"] and r["prompt_version"] and r["bars_source"] == "ibkr_paper"
    assert res["status"] == "DONE" and res["outage_id"] == state.outage_id
    assert res["rows"] == [
        {"symbol": "FAZ", "reason": "EOD_EXIT", "status": "APPLIED", "decision": "SELL", "fill_price": r["fill_price"], "fill_basis": "next_5m_open"}
    ]
    assert _outage(st, state.outage_id)["status"] == "DONE"
    detail = st.get_research_detail(r["research_id"])
    assert detail["is_replay"] and detail["trigger_source"] == store_mod.BACKFILL_TRIGGER_SOURCE
    assert detail["event_id"] == f"ev_bf_{state.outage_id}_FAZ_EOD_EXIT_2026-12-15"
    assert settings.parse_utc(detail["as_of_utc"]) == T_EOD
    # routed like a live POSITION_EXIT from the exit monitor, with the event's own reason (EOD_EXIT: [llm] time_exit_model)
    route = {"trigger_type": "POSITION_EXIT", "market_session": "RTH", "trigger_source": "exit_monitor"}
    assert model.models == [llm.select_model(cfg, **route, exit_reason="EOD_EXIT")]


def test_hold_spends_reason(env):
    st, cfg = env
    _seed_bars(st, "FAZ")
    state = _state(st, cfg)
    model = _Model({"FAZ": "HOLD"})
    res = _run(st, cfg, state, model)
    rows = _rows(st)
    assert [(r["symbol"], r["reason_code"], r["status"], r["decision"]) for r in rows] == [("FAZ", "EOD_EXIT", "HOLD", "HOLD")]
    assert rows[0]["fill_utc"] is None and rows[0]["fill_price"] is None
    assert len(model.researched()) == 1  # one EOD_EXIT research that date, not one per bar of the window
    assert res["status"] == "DONE"


@pytest.mark.parametrize("what,decision", [("BAD", "NONE"), ("RAISE", "FAILED")])
def test_failed_validation_counts_as_no_decision(env, what, decision):
    st, cfg = env
    _seed_bars(st, "FAZ")
    state = _state(st, cfg)
    res = _run(st, cfg, state, _Model({"FAZ": what}))
    rows = _rows(st)
    assert [(r["status"], r["decision"]) for r in rows] == [("NO_DECISION", decision)]
    assert rows[0]["fill_utc"] is None
    assert res["status"] == ("PARTIAL" if decision == "FAILED" else "DONE")
    assert _count(st, "research_runs", "status = 'RUNNING'") == 0


def test_sell_of_other_symbol_in_same_run_counts(env):
    st, cfg = env
    stop_bar = dt.datetime(2026, 12, 15, 19, 0, tzinfo=UTC)
    _seed_bars(st, "FAZ", _bar_rows(low_at={stop_bar: "39.0000"}))  # FAZ STOP_LOSS at 19:05Z (stop 2.5% = 39.22)
    for s in ("ERY", "SPXU"):
        _seed_bars(st, s)
    state = _state(st, cfg, positions=(("FAZ", 79, FAZ_COST), ("ERY", 50, "40.00"), ("SPXU", 30, "40.00")))
    model = _Model({"FAZ": ["FAZ", "ERY"], "SPXU": "HOLD"})
    _run(st, cfg, state, model)
    rows = {r["symbol"]: r for r in _rows(st)}
    faz_rid = rows["FAZ"]["research_id"]
    assert rows["FAZ"]["reason_code"] == "STOP_LOSS" and rows["FAZ"]["status"] == "APPLIED"
    ery = rows["ERY"]
    assert ery["status"] == "APPLIED" and ery["decision"] == "SELL" and ery["research_id"] == faz_rid
    assert D(ery["quantity"]) == D("50")
    assert settings.parse_utc(ery["fill_utc"]) == dt.datetime(2026, 12, 15, 19, 10, tzinfo=UTC)
    # after their simulated SELLs, FAZ and ERY are not simulated any more: their 20:45Z EOD_EXIT triggers make no AI
    # call; the next research (SPXU at 20:45Z) sees both removed from the holdings
    assert [e.split("_")[4] for e in model.researched()] == ["FAZ", "SPXU"]
    assert rows["SPXU"]["status"] == "HOLD"
    assert _fixture_syms(st, rows["SPXU"]["research_id"]) == ["SPXU"]
    assert _fixture_syms(st, faz_rid) == ["ERY", "FAZ", "SPXU"]


def test_same_moment_triggers_share_fixture(env):
    st, cfg = env
    for s in ("FAZ", "ERY"):
        _seed_bars(st, s)
    state = _state(st, cfg, positions=(("FAZ", 79, FAZ_COST), ("ERY", 50, "40.00")))
    _run(st, cfg, state, _Model({"FAZ": "HOLD", "ERY": "HOLD"}))
    rows = _rows(st)
    assert sorted((r["symbol"], r["status"]) for r in rows) == [("ERY", "HOLD"), ("FAZ", "HOLD")]
    for r in rows:
        assert settings.parse_utc(r["trigger_utc"]) == T_EOD
        assert _fixture_syms(st, r["research_id"]) == ["ERY", "FAZ"]
        snap = st.get_research_detail(r["research_id"])["holdings_snapshot"]
        assert settings.parse_utc(snap["taken_utc"]) == T_EOD


def test_same_moment_sell_by_another_run_wins_over_hold(env):
    """ERY's own run HOLDs, FAZ's run (same moment) SELLs ERY: live would have sent that SELL, so ERY is APPLIED."""
    st, cfg = env
    for s in ("FAZ", "ERY"):
        _seed_bars(st, s)
    state = _state(st, cfg, positions=(("FAZ", 79, FAZ_COST), ("ERY", 50, "40.00")))
    _run(st, cfg, state, _Model({"FAZ": ["FAZ", "ERY"], "ERY": "HOLD"}))
    rows = {r["symbol"]: r for r in _rows(st)}
    assert len(rows) == 2
    assert rows["ERY"]["status"] == "APPLIED" and rows["ERY"]["reason_code"] == "EOD_EXIT"
    assert rows["ERY"]["research_id"] == rows["FAZ"]["research_id"]


def test_second_sell_in_same_moment_counts_once(env):
    st, cfg = env
    for s in ("FAZ", "ERY"):
        _seed_bars(st, s)
    state = _state(st, cfg, positions=(("FAZ", 79, FAZ_COST), ("ERY", 50, "40.00")))
    _run(st, cfg, state, _Model({"FAZ": ["FAZ", "ERY"], "ERY": ["ERY", "FAZ"]}))
    rows = _rows(st)
    assert sorted((r["symbol"], r["status"]) for r in rows) == [("ERY", "APPLIED"), ("FAZ", "APPLIED")]
    by = {r["symbol"]: r for r in rows}
    assert by["ERY"]["research_id"] != by["FAZ"]["research_id"]  # each symbol's own run sold it


def test_no_bars_not_simulated(env):
    st, cfg = env
    state = _state(st, cfg)
    model = _Model({"FAZ": ["FAZ"]})
    res = _run(st, cfg, state, model)
    rows = _rows(st)
    assert [(r["symbol"], r["status"]) for r in rows] == [("FAZ", "NOT_SIMULATED_NO_DATA")]
    assert model.calls == []
    assert res["status"] == "PARTIAL"


def _without(*hhmm: str) -> list[dict]:
    return [r for r in _bar_rows() if not any(r["bar_utc"].startswith(f"2026-12-15T{x}") for x in hhmm)]


def test_isolated_missing_bar_still_simulates(env):
    """Ruling R22: an isolated hole is tolerated and noted as bars N/M (33 RTH bars, 18:15Z-20:55Z, lie inside the 12-15 gap)."""
    st, cfg = env
    _seed_bars(st, "FAZ", _without("19:30"))
    _run(st, cfg, _state(st, cfg), _Model({"FAZ": ["FAZ"]}))
    r = _rows(st)[0]
    assert r["status"] == "APPLIED" and "bars 32/33" in r["trigger_detail"]


@pytest.mark.parametrize(
    "gone",
    [("19:30", "19:35", "19:40", "19:45"), ("18:15", "18:20"), ("20:50", "20:55")],
    ids=["four_in_a_row", "two_at_start", "two_at_end"],
)
def test_partial_bars_not_simulated(env, gone):
    st, cfg = env
    _seed_bars(st, "FAZ", _without(*gone))
    model = _Model({"FAZ": ["FAZ"]})
    _run(st, cfg, _state(st, cfg), model)
    rows = _rows(st)
    assert [(r["reason_code"], r["status"]) for r in rows] == [("NO_DATA", "NOT_SIMULATED_NO_DATA")]
    assert f"bars {33 - len(gone)}/33" in rows[0]["trigger_detail"]
    assert model.calls == []


def test_one_missing_bar_at_each_end_is_tolerated(env):
    st, cfg = env
    _seed_bars(st, "FAZ", _without("18:15", "20:55"))
    _run(st, cfg, _state(st, cfg), _Model({"FAZ": ["FAZ"]}))
    assert [r["status"] for r in _rows(st)] == ["APPLIED"]


def test_bars_only_from_gap_start_are_required(env):
    """The cache holds 12-15 bars from 18:00Z only: enough, since only bars inside the gap are replayed."""
    st, cfg = env
    _seed_bars(st, "FAZ", [r for r in _bar_rows() if r["bar_utc"] >= "2026-12-15T18:00"])
    state = _state(st, cfg)
    _run(st, cfg, state, _Model({"FAZ": ["FAZ"]}))
    assert [r["status"] for r in _rows(st)] == ["APPLIED"]


def test_worker_fetches_missing_bars_through_its_market_data(env):
    st, cfg = env
    calls = []

    def tf_fetch(sym, tf):
        calls.append((sym, tf))
        return IntradayBarsResult(sym, tf, True, False, "ibkr_paper", "America/New_York", GAP_END.isoformat(), "", _bar_rows())

    state = _state(st, cfg)
    md = _md(
        st,
        cfg,
        timeframe_fetcher=tf_fetch,
        quote_fetcher=_boom,
        intraday_fetcher=_boom,
        fallback_quote_fetcher=_boom,
        fallback_intraday_fetcher=_boom,
    )
    _run(st, cfg, state, _Model({"FAZ": ["FAZ"]}), md=md)
    assert calls == [("FAZ", "5m")]
    assert [r["status"] for r in _rows(st)] == ["APPLIED"]


def test_rerun_is_idempotent(env):
    st, cfg = env
    for s in ("FAZ", "ERY"):
        _seed_bars(st, s)
    state = _state(st, cfg, positions=(("FAZ", 79, FAZ_COST), ("ERY", 50, "40.00")))
    model = _Model({"FAZ": ["FAZ"], "ERY": "HOLD"})
    first = _run(st, cfg, state, model)
    n_calls, n_runs = len(model.calls), _count(st, "research_runs")
    second = _run(st, cfg, state, model)
    assert len(_rows(st)) == 2
    assert len(model.calls) == n_calls and _count(st, "research_runs") == n_runs
    assert second["rows"] == first["rows"] and second["status"] == first["status"] == "DONE"


def test_dry_run_writes_nothing(env):
    st, cfg = env
    _seed_bars(st, "FAZ")
    state = _state(st, cfg)
    lines: list[str] = []
    model = _Model({"FAZ": ["FAZ"]})
    before = {t: _count(st, t) for t in ("research_runs", "mtf_bars", "events", "orders")}
    res = _run(st, cfg, state, model, dry_run=True, out=lines.append)
    assert res["status"] == "DRY_RUN"
    assert [(r["symbol"], r["reason"]) for r in res["rows"]] == [("FAZ", "EOD_EXIT")]
    assert model.calls == [] and model.models == []
    assert _rows(st) == [] and _outage(st, state.outage_id) is None
    assert {t: _count(st, t) for t in before} == before
    assert any("FAZ" in ln and "EOD_EXIT" in ln for ln in lines)


def test_disabled_does_nothing(tmp_path):
    with store_mod.DeskStore(tmp_path / "desk.db") as st:
        cfg = _cfg(enabled=False)
        _seed_bars(st, "FAZ")
        state = _state(st, cfg)
        model = _Model({"FAZ": ["FAZ"]})
        res = _run(st, cfg, state, model)
        assert res == {"outage_id": state.outage_id, "status": "DISABLED", "rows": []}
        assert model.calls == [] and _rows(st) == [] and _outage(st, state.outage_id) is None


def test_not_paper_port_does_nothing(tmp_path):
    with store_mod.DeskStore(tmp_path / "desk.db") as st:
        cfg = _cfg()
        cfg["execution"]["port"] = 4001
        _seed_bars(st, "FAZ")
        model = _Model({"FAZ": ["FAZ"]})
        res = _run(st, cfg, _state(st, cfg), model)
        assert res["status"] == "DISABLED" and model.calls == [] and _rows(st) == []


def test_no_executor_and_no_live_events(env):
    st, cfg = env
    for s in ("FAZ", "ERY"):
        _seed_bars(st, s)
    state = _state(st, cfg, positions=(("FAZ", 79, FAZ_COST), ("ERY", 50, "40.00")))
    st.upsert_kline_watch(
        symbol="FAZ",
        timeframe="5m",
        condition="CLOSE_BELOW",
        target_price="39",
        target_pct=None,
        min_vol_ratio="0",
        note="n",
        ttl_hours=48,
        created_utc=GAP_START,
        expires_utc=GAP_START + dt.timedelta(hours=48),
        source_research_id="r_FAZ",
        max_active=10,
    )
    orders_before = _count(st, "orders")
    cancel = [
        json.dumps({"tool": "get_quote", "args": {"symbol": "FAZ"}, "why": "q"}),
        json.dumps({"tool": "cancel_kline_watch", "args": {"watch_id": "1"}, "why": "c"}),
    ]
    _run(st, cfg, state, _Model({"FAZ": ["FAZ", "ERY"], "ERY": ["ERY"]}, tools=cancel))
    assert {r["status"] for r in _rows(st)} == {"APPLIED"}
    assert _count(st, "orders") == orders_before
    for table in ("order_fills", "position_watermarks", "risk_checks"):
        assert _count(st, table) == 0, table
    assert _count(st, "events", "status = 'PENDING'") == 0
    assert _count(st, "events", "dedupe_key LIKE 'exit:%'") == 0
    assert _count(st, "kline_watches", "status = 'ACTIVE'") == 1


def test_backfill_run_sees_nothing_after_as_of(env):
    st, cfg = env
    _seed_bars(st, "FAZ")
    state = _state(st, cfg)
    tools = [
        json.dumps({"tool": "get_quote", "args": {"symbol": "FAZ"}, "why": "q"}),
        json.dumps({"tool": "get_bars", "args": {"symbol": "FAZ", "timeframe": "5m", "n": 120}, "why": "5m"}),
        json.dumps({"tool": "get_bars", "args": {"symbol": "FAZ", "timeframe": "1d", "n": 30}, "why": "1d"}),
        json.dumps({"tool": "get_holdings", "args": {}, "why": "h"}),
    ]
    model = _Model({"FAZ": ["FAZ"]}, tools=tools)
    _run(st, cfg, state, model)
    text = "\n".join(s + "\n" + u for s, u in model.calls)
    assert "Preloaded PIT context" in text and "[tool get_bars result" in text
    assert BACKFILL_QUOTE_SOURCE in text  # the bar quote was served (from the 20:40Z bar)
    assert DAILY_CLOSE_1215 not in text
    for prices in LATE.values():
        for p in prices:
            assert p not in text, p
    assert "2026-12-15T20:50" not in text and "2026-12-15T20:55" not in text
    tcs = st.get_research_detail(_rows(st)[0]["research_id"])["tool_calls"]
    bars_5m = next(tc for tc in tcs if tc["tool_name"] == "get_bars" and tc["args"]["timeframe"] == "5m")
    starts = [settings.parse_utc(b["bar_utc"]) for b in bars_5m["result_snapshot"]["bars"]]
    assert starts and max(starts) == dt.datetime(2026, 12, 15, 20, 40, tzinfo=UTC)  # the forming 20:45Z bar is cut
    bars_1d = next(tc for tc in tcs if tc["tool_name"] == "get_bars" and tc["args"]["timeframe"] == "1d")
    assert "2026-12-15" not in json.dumps(bars_1d["result_snapshot"])  # 12-15 had not closed at 20:45Z


def test_skipped_and_stop_at_respected(env):
    st, cfg = env
    for s in ("FAZ", "SPXU"):
        _seed_bars(st, s)
    state = _state(st, cfg, positions=(("FAZ", 79, FAZ_COST), ("SPXU", 30, "40.00")))
    state = dataclasses.replace(
        state,
        skipped={"ERY": "REAL_SELL_WORKING"},
        stop_at={"FAZ": T_EOD},  # a real FAZ fill at 20:45Z: the 20:45Z trigger is at/after it -> dropped
    )
    model = _Model({"FAZ": ["FAZ"], "SPXU": ["SPXU", "ERY"]})
    _run(st, cfg, state, model)
    rows = {r["symbol"]: r for r in _rows(st)}
    assert rows["ERY"]["status"] == "REAL_SELL_WORKING" and rows["ERY"]["research_id"] is None
    assert "FAZ" not in rows
    assert rows["SPXU"]["status"] == "APPLIED"
    assert [e.split("_")[4] for e in model.researched()] == ["SPXU"]  # no AI call for ERY or FAZ


def test_stale_backfill_runs_marked_failed_at_start(env):
    st, cfg = env
    with st._lock:
        for rid, src in (("res_bf_old", store_mod.BACKFILL_TRIGGER_SOURCE), ("res_live", "exit_monitor")):
            st._conn.execute(
                "INSERT INTO research_runs (research_id, event_id, trigger_type, trigger_source, as_of_utc, "
                "started_utc, provider, model, prompt_version, status, decisions_json, trigger_snapshot_json, "
                "holdings_snapshot_json) VALUES (?,'e','POSITION_EXIT',?,'2026-12-15T20:45:00+00:00',"
                "'2026-12-15T20:45:00+00:00','p','m','v','RUNNING','[]','{}','{}')",
                (rid, src),
            )
    state = _state(st, cfg, positions=())
    res = _run(st, cfg, state, _Model())
    assert res["status"] == "NOTHING_TO_DO"
    assert st.get_research_detail("res_bf_old")["status"] == "FAILED"
    assert st.get_research_detail("res_live")["status"] == "RUNNING"  # never the live desk's runs


def test_kill_switch_blocks_sell(env, tmp_path):
    st, cfg = env
    _seed_bars(st, "FAZ")
    (tmp_path / "STOP_ORDERS").write_text("off\n", encoding="utf-8")
    _run(st, cfg, _state(st, cfg), _Model({"FAZ": ["FAZ"]}))
    r = _rows(st)[0]
    assert r["status"] == "BLOCKED" and r["decision"] == "SELL" and r["fill_utc"] is None
    assert "KILL_SWITCH" in r["trigger_detail"]


def test_sell_without_verifying_tool_is_blocked(env):
    st, cfg = env
    _seed_bars(st, "FAZ")
    cfg["llm"]["require_tool_before_trade"] = True
    holdings_only = [json.dumps({"tool": "get_holdings", "args": {}, "why": "h"})]
    _run(st, cfg, _state(st, cfg), _Model({"FAZ": ["FAZ"]}, tools=holdings_only))
    r = _rows(st)[0]
    assert r["status"] == "BLOCKED" and "NO_TOOL" in r["trigger_detail"]


def test_sell_quantity_capped_at_held(env):
    st, cfg = env
    _seed_bars(st, "FAZ")
    state = _state(st, cfg)

    class Qty(_Model):
        def __call__(self, system, user):
            reply = super().__call__(system, user)
            if '"final"' in reply["text"]:
                obj = json.loads(reply["text"])
                obj["final"]["decisions"][0]["proposed_qty"] = 500
                reply = {**reply, "text": json.dumps(obj)}
            return reply

    _run(st, cfg, state, Qty({"FAZ": ["FAZ"]}))
    assert D(_rows(st)[0]["quantity"]) == D("79")


def test_fill_after_gap_end_is_superseded_without_an_ai_call(env):
    """Ruling R30 I1(a): the 20:45Z trigger's earliest fill (the 20:50Z bar, decision >= 20:46Z) is after the 20:48Z gap
    end, so any SELL could only be superseded: no research, a SUPERSEDED_BY_LIVE row with decision NONE."""
    st, cfg = env
    _seed_bars(st, "FAZ")
    state = _state(st, cfg, gap_end=dt.datetime(2026, 12, 15, 20, 48, tzinfo=UTC))
    model = _Model({"FAZ": ["FAZ"]})
    dry = _run(st, cfg, state, model, dry_run=True)
    assert [(r["reason"], r["status"]) for r in dry["rows"]] == [("EOD_EXIT", "WOULD_SUPERSEDE")]
    res = _run(st, cfg, state, model)
    (r,) = _rows(st)
    assert (r["reason_code"], r["status"], r["decision"]) == ("EOD_EXIT", "SUPERSEDED_BY_LIVE", "NONE")
    assert r["fill_utc"] is None and r["research_id"] is None and "not researched" in r["trigger_detail"]
    assert settings.parse_utc(r["trigger_utc"]) == T_EOD
    assert model.calls == [] and model.models == [] and _count(st, "research_runs", "trigger_source = 'downtime_backfill'") == 0
    assert res["status"] == "DONE"


def test_sell_superseded_by_a_real_fill_still_recorded_as_sell(env):
    """The SELL + SUPERSEDED_BY_LIVE path stays: the AI is asked (the earliest fill is inside the gap) but a real fill of
    the symbol came before the simulated one."""
    st, cfg = env
    _seed_bars(st, "FAZ")
    state = dataclasses.replace(_state(st, cfg), stop_at={"FAZ": dt.datetime(2026, 12, 15, 20, 47, tzinfo=UTC)})
    model = _Model({"FAZ": ["FAZ"]})
    _run(st, cfg, state, model)
    (r,) = _rows(st)
    assert (r["status"], r["decision"]) == ("SUPERSEDED_BY_LIVE", "SELL") and r["fill_utc"] is None
    assert model.calls


def _later_outage(st, cfg, start, end):
    st.save_holdings_snapshot(_snap(start.isoformat(), [_pos("FAZ", 79, FAZ_COST)]))
    st.save_holdings_snapshot(_snap(end.isoformat(), [_pos("FAZ", 79, FAZ_COST)]))
    return capture_outage_state(st, cfg, gap_start=start, gap_end=end, basis="heartbeat")


def test_overnight_superseded_time_stop_does_not_block_the_next_outage(env):
    """Reviewer scenario (final review I1): overnight outage 12-15 21:30Z -> 12-16 06:00Z. The 12-16 midnight TIME_STOP
    could only fill at the 12-16 open, after the gap: no AI call, a SUPERSEDED_BY_LIVE row. The live desk then kept FAZ
    and was off again in the afternoon: that outage still simulates the 12-16 EOD_EXIT."""
    st, cfg = env
    _entry(st, "FAZ")  # bought 12-15 16:43Z, holding_days 1
    _seed_bars(st, "FAZ", _bar_rows(dt.date(2026, 12, 15), late=False) + _bar_rows(dt.date(2026, 12, 16), late=False))
    s1 = _later_outage(st, cfg, dt.datetime(2026, 12, 15, 21, 30, tzinfo=UTC), dt.datetime(2026, 12, 16, 6, 0, tzinfo=UTC))
    m1 = _Model({"FAZ": ["FAZ"]})
    r1 = _run(st, cfg, s1, m1)
    assert m1.calls == []
    assert [(r["reason"], r["status"], r["decision"]) for r in r1["rows"]] == [("TIME_STOP", "SUPERSEDED_BY_LIVE", "NONE")]

    s2 = _later_outage(st, cfg, dt.datetime(2026, 12, 16, 18, 0, tzinfo=UTC), dt.datetime(2026, 12, 16, 23, 0, tzinfo=UTC))
    m2 = _Model({"FAZ": ["FAZ"]})
    r2 = _run(st, cfg, s2, m2)
    assert m2.calls and r2["status"] == "DONE"
    assert [(r["reason"], r["status"], r["decision"]) for r in r2["rows"]] == [("EOD_EXIT", "APPLIED", "SELL")]
    eod = next(r for r in _rows(st) if r["outage_id"] == s2.outage_id)
    assert eod["ny_date"] == "2026-12-16" and settings.parse_utc(eod["trigger_utc"]) == dt.datetime(2026, 12, 16, 20, 45, tzinfo=UTC)


def test_superseded_sell_elsewhere_does_not_end_the_entry(env):
    """R30 I1(b): only an APPLIED SELL ends the entry for later outages. A SELL superseded by a real fill in one outage
    leaves the next day's EOD_EXIT to the next outage."""
    st, cfg = env
    _seed_bars(st, "FAZ", _bar_rows(dt.date(2026, 12, 15), late=False) + _bar_rows(dt.date(2026, 12, 16), late=False))
    s1 = dataclasses.replace(_state(st, cfg), stop_at={"FAZ": dt.datetime(2026, 12, 15, 20, 47, tzinfo=UTC)})
    _run(st, cfg, s1, _Model({"FAZ": ["FAZ"]}))
    assert [(r["status"], r["decision"]) for r in _rows(st)] == [("SUPERSEDED_BY_LIVE", "SELL")]
    s2 = _later_outage(st, cfg, dt.datetime(2026, 12, 16, 18, 0, tzinfo=UTC), dt.datetime(2026, 12, 16, 23, 0, tzinfo=UTC))
    m2 = _Model({"FAZ": ["FAZ"]})
    _run(st, cfg, s2, m2)
    assert m2.calls
    assert [(r["reason_code"], r["ny_date"], r["status"]) for r in _rows(st) if r["outage_id"] == s2.outage_id] == [
        ("EOD_EXIT", "2026-12-16", "APPLIED")
    ]


def test_cli_configures_logging(tmp_path, monkeypatch):
    """R30 M1: the manual command logs to logs/desk/worker.log like the worker and the API (after argument parsing)."""
    calls: list[str] = []
    monkeypatch.setattr(worker, "configure_logging", lambda *a, **k: calls.append("configured"))
    _cli_env(tmp_path, monkeypatch)
    assert backfill.backfill_cmd(["--from=bad"], out=lambda _s: None) == 2
    assert calls == []
    assert backfill.backfill_cmd([_FROM, _TO, "--dry-run"], out=lambda _s: None) == 0
    assert calls == ["configured"]


# ---------------------------------------------------------------- the bar quote


def _bars(rows) -> list[Bar]:
    return [Bar(settings.parse_utc(r["bar_utc"]), D(r["open"]), D(r["high"]), D(r["low"]), D(r["close"]), "ibkr_paper") for r in rows]


def test_bar_quote_is_last_closed_bar_stamped_at_its_end():
    bars = _bars(_bar_rows())
    q = backfill.bar_quote("FAZ", bars, T_EOD)
    assert q.source == BACKFILL_QUOTE_SOURCE and not q.is_delayed and q.available
    assert q.quote_utc == T_EOD  # the 20:40Z bar ends at 20:45Z
    assert q.bid == q.ask == q.last == D("40.2000")
    q2 = backfill.bar_quote("FAZ", bars, dt.datetime(2026, 12, 15, 20, 49, 59, tzinfo=UTC))
    assert q2.quote_utc == T_EOD and q2.last == D("40.2000")  # the 20:45Z bar is still forming
    q3 = backfill.bar_quote("FAZ", bars, dt.datetime(2026, 12, 15, 20, 50, tzinfo=UTC))
    assert q3.quote_utc == dt.datetime(2026, 12, 15, 20, 50, tzinfo=UTC) and q3.last == D("40.1717")


def test_bar_quote_none_without_a_bar_of_the_trigger_session():
    bars = _bars(_bar_rows())
    midnight = dt.datetime(2026, 12, 16, 5, 0, tzinfo=UTC)  # TIME_STOP moment: 12-16 00:00 New York
    assert backfill.bar_quote("FAZ", bars, midnight) is None
    open_1216, _ = calendar.session_bounds_utc(dt.date(2026, 12, 16))
    assert backfill.bar_quote("FAZ", bars, open_1216 + dt.timedelta(minutes=3)) is None
    assert backfill.bar_quote("FAZ", [], T_EOD) is None


# ---------------------------------------------------------------- CLI


def test_cli_is_cache_only(tmp_path, monkeypatch):
    db = tmp_path / "desk.db"
    cfg = _cfg()
    with store_mod.DeskStore(db) as st:
        _state(st, cfg)
    monkeypatch.setattr(settings, "DB_PATH", db)
    monkeypatch.setattr(settings, "load", lambda *a, **k: cfg)
    monkeypatch.setattr(settings, "ensure_dirs", lambda: None)
    monkeypatch.setattr(alpaca, "make_fallbacks", _boom)
    monkeypatch.setattr(mtf, "fetch_yf_bars", _boom)
    monkeypatch.setattr(data, "load", lambda sym: [])
    lines: list[str] = []
    rc = backfill.backfill_cmd(["--from=2026-12-15T18:10:53Z", "--to=2026-12-16T04:54:07Z"], out=lines.append)
    assert rc == 0
    with store_mod.DeskStore(db) as st:
        rows = st.list_downtime_exits()
        assert [(r["symbol"], r["status"]) for r in rows] == [("FAZ", "NOT_SIMULATED_NO_DATA")]
        assert rows[0]["outage_id"] == "out_20261215T181053Z"
    assert lines and "NOT_SIMULATED_NO_DATA" in "\n".join(lines)


@pytest.mark.parametrize(
    "argv",
    [
        [],
        ["--from=2026-12-15T18:10:53Z"],
        ["--from=bad", "--to=2026-12-16T04:54:07Z"],
        ["--from=2026-12-16T04:54:07Z", "--to=2026-12-15T18:10:53Z"],
        ["--from=x", "--to=y", "--nope"],
    ],
)
def test_cli_usage_error(argv, monkeypatch):
    monkeypatch.setattr(settings, "load", _boom)
    lines: list[str] = []
    assert backfill.backfill_cmd(argv, out=lines.append) == 2
    assert lines and "usage" in lines[0]


# ---------------------------------------------------------------- review round 1


def test_cross_sell_updates_an_earlier_hold_row_of_the_same_key(env):
    """ERY's own TRAILING_STOP (19:05Z) is a HOLD; FAZ's TRAILING_STOP research (19:30Z) then SELLs ERY. That SELL lands
    on ERY's (TRAILING_STOP, 12-15) row, which already exists: the row becomes APPLIED, not silently dropped."""
    st, cfg = env
    _seed_bars(st, "ERY", _bar_rows(low_at={dt.datetime(2026, 12, 15, 19, 0, tzinfo=UTC): "39.2500"}))
    _seed_bars(st, "FAZ", _bar_rows(low_at={dt.datetime(2026, 12, 15, 19, 25, tzinfo=UTC): "39.2500"}))
    state = _state(st, cfg, positions=(("FAZ", 79, FAZ_COST), ("ERY", 50, "40.00")))
    model = _Model({"ERY": "HOLD", "FAZ": ["FAZ", "ERY"]})
    _run(st, cfg, state, model)
    rows = {r["symbol"]: r for r in _rows(st)}
    assert len(_rows(st)) == 2
    faz, ery = rows["FAZ"], rows["ERY"]
    assert (faz["reason_code"], faz["status"]) == ("TRAILING_STOP", "APPLIED")
    assert (ery["reason_code"], ery["status"], ery["decision"]) == ("TRAILING_STOP", "APPLIED", "SELL")
    assert ery["research_id"] == faz["research_id"]
    assert settings.parse_utc(ery["fill_utc"]) == dt.datetime(2026, 12, 15, 19, 35, tzinfo=UTC)
    assert "HOLD" in ery["trigger_detail"]  # the earlier outcome is kept in the detail
    assert [e.split("_")[4] for e in model.researched()] == ["ERY", "FAZ"]  # ERY's 20:45Z EOD_EXIT: dropped
    n_calls = len(model.calls)
    _run(st, cfg, state, model)
    assert len(model.calls) == n_calls and len(_rows(st)) == 2


def test_same_bar_reasons_researched_in_order_stop_at_first_sell(env):
    """The 20:40Z bar hits the stop: STOP_LOSS and EOD_EXIT both at 20:45Z. STOP_LOSS is researched first; its SELL
    ends FAZ, so EOD_EXIT makes no AI call."""
    st, cfg = env
    _seed_bars(st, "FAZ", _bar_rows(low_at={dt.datetime(2026, 12, 15, 20, 40, tzinfo=UTC): "39.0000"}))
    model = _Model({"FAZ": ["FAZ"]})
    _run(st, cfg, _state(st, cfg), model)
    rows = _rows(st)
    assert [(r["reason_code"], r["status"]) for r in rows] == [("STOP_LOSS", "APPLIED")]
    assert "STOP_LOSS" in st.get_research_detail(rows[0]["research_id"])["event_id"]
    assert len(model.researched()) == 1


def test_same_bar_reasons_hold_then_sell(env):
    st, cfg = env
    _seed_bars(st, "FAZ", _bar_rows(low_at={dt.datetime(2026, 12, 15, 20, 40, tzinfo=UTC): "39.0000"}))
    model = _Model({"FAZ:STOP_LOSS": "HOLD", "FAZ:EOD_EXIT": ["FAZ"]})
    _run(st, cfg, _state(st, cfg), model)
    rows = {r["reason_code"]: r for r in _rows(st)}
    assert (rows["STOP_LOSS"]["status"], rows["EOD_EXIT"]["status"]) == ("HOLD", "APPLIED")
    assert "EOD_EXIT" in st.get_research_detail(rows["EOD_EXIT"]["research_id"])["event_id"]
    for r in rows.values():  # same moment: same holdings
        assert _fixture_syms(st, r["research_id"]) == ["FAZ"]


def test_caller_build_failure_fails_outage_without_rows(env):
    st, cfg = env
    _seed_bars(st, "FAZ")
    state = _state(st, cfg)

    def factory(model, **_kw):
        raise RuntimeError("no LLM key")

    res = backfill.run_backfill(store=st, cfg=cfg, market_data=_md(st, cfg), caller_factory=factory, state=state)
    assert res["status"] == "FAILED" and _rows(st) == []
    assert _outage(st, state.outage_id)["status"] == "FAILED"
    model = _Model({"FAZ": ["FAZ"]})  # a later run retries the trigger
    assert _run(st, cfg, state, model)["status"] == "DONE"
    assert [r["status"] for r in _rows(st)] == ["APPLIED"]


# ---------------------------------------------------------------- review round 2 (fix round 1)


def test_rerun_retires_no_data_row_once_bars_arrive(env):
    st, cfg = env
    state = _state(st, cfg)
    first = _run(st, cfg, state, _Model({"FAZ": ["FAZ"]}))
    assert first["status"] == "PARTIAL"
    _seed_bars(st, "FAZ")
    second = _run(st, cfg, state, _Model({"FAZ": ["FAZ"]}))
    assert sorted((r["reason_code"], r["status"]) for r in _rows(st)) == [
        ("EOD_EXIT", "APPLIED"), ("NO_DATA", "NOT_SIMULATED_RETRIED")]
    assert second["status"] == "DONE" and _outage(st, state.outage_id)["status"] == "DONE"
    assert [(r["reason"], r["status"]) for r in second["rows"]] == [("EOD_EXIT", "APPLIED")]


def test_no_data_row_stays_while_bars_still_missing(env):
    st, cfg = env
    state = _state(st, cfg)
    _run(st, cfg, state, _Model())
    _run(st, cfg, state, _Model())
    assert [(r["reason_code"], r["status"]) for r in _rows(st)] == [("NO_DATA", "NOT_SIMULATED_NO_DATA")]


def test_overlapping_outage_does_not_double_count(env):
    """Ruling R21: a second outage 7 s later over the same entry records nothing new."""
    st, cfg = env
    _seed_bars(st, "FAZ")
    state = _state(st, cfg)
    _run(st, cfg, state, _Model({"FAZ": ["FAZ"]}))
    gs2 = GAP_START + dt.timedelta(seconds=7)
    state2 = dataclasses.replace(state, gap_start=gs2, outage_id=backfill_rules.outage_id_for(gs2))
    model2 = _Model({"FAZ": ["FAZ"]})
    res2 = _run(st, cfg, state2, model2)
    rows = _rows(st)
    # R30 I1(c): the skip is a SKIPPED row saying where the exit is recorded, not only a log line
    assert [(r["outage_id"], r["reason_code"], r["status"], r["decision"]) for r in rows] == [
        (state.outage_id, "EOD_EXIT", "APPLIED", "SELL"),
        (state2.outage_id, "SKIPPED", backfill.ENDED_ELSEWHERE, None),
    ]
    assert state.outage_id in rows[1]["trigger_detail"] and rows[1]["entry_order_ref"] == "ord_FAZ"
    assert model2.calls == [] and res2["status"] == "DONE"
    assert [(r["reason"], r["status"]) for r in res2["rows"]] == [("SKIPPED", backfill.ENDED_ELSEWHERE)]


def test_overlapping_outage_skips_keys_done_elsewhere(env):
    """A HOLD recorded by another outage counts as done: the same trigger is not asked again."""
    st, cfg = env
    _seed_bars(st, "FAZ")
    state = _state(st, cfg)
    _run(st, cfg, state, _Model({"FAZ": "HOLD"}))
    gs2 = GAP_START + dt.timedelta(seconds=7)
    state2 = dataclasses.replace(state, gap_start=gs2, outage_id=backfill_rules.outage_id_for(gs2))
    model2 = _Model({"FAZ": ["FAZ"]})
    _run(st, cfg, state2, model2)
    assert model2.calls == [] and [r["status"] for r in _rows(st)] == ["HOLD"]


def test_keys_of_a_failed_outage_are_not_done(env):
    st, cfg = env
    _seed_bars(st, "FAZ")
    state = _state(st, cfg)
    _run(st, cfg, state, _Model({"FAZ": "HOLD"}))
    st.upsert_outage({"outage_id": state.outage_id, "gap_start_utc": state.gap_start, "gap_end_utc": state.gap_end,
                      "status": "FAILED"})
    gs2 = GAP_START + dt.timedelta(seconds=7)
    state2 = dataclasses.replace(state, gap_start=gs2, outage_id=backfill_rules.outage_id_for(gs2))
    model2 = _Model({"FAZ": ["FAZ"]})
    _run(st, cfg, state2, model2)
    assert [r["outage_id"] for r in _rows(st) if r["status"] == "APPLIED"] == [state2.outage_id]


def test_failed_research_row_is_retried_in_place(env):
    st, cfg = env
    _seed_bars(st, "FAZ")
    state = _state(st, cfg)
    assert _run(st, cfg, state, _Model({"FAZ": "RAISE"}))["status"] == "PARTIAL"
    (first,) = _rows(st)
    assert (first["status"], first["decision"]) == ("NO_DECISION", "FAILED")
    res = _run(st, cfg, state, _Model({"FAZ": ["FAZ"]}))
    (row,) = _rows(st)
    assert row["id"] == first["id"] and (row["status"], row["decision"]) == ("APPLIED", "SELL")
    assert row["research_id"] != first["research_id"]
    assert res["status"] == "DONE"


@pytest.mark.parametrize("final", ["HOLD", "BAD"])
def test_hold_and_none_rows_are_final(env, final):
    st, cfg = env
    _seed_bars(st, "FAZ")
    state = _state(st, cfg)
    _run(st, cfg, state, _Model({"FAZ": final}))
    model = _Model({"FAZ": ["FAZ"]})
    _run(st, cfg, state, model)
    assert model.calls == [] and _rows(st)[0]["status"] in ("HOLD", "NO_DECISION")


def test_cross_sell_overwrites_an_earlier_blocked_row(env):
    """Minor 1: ERY's own TRAILING_STOP SELL (19:05Z) is BLOCKED (no verifying tool); FAZ's TRAILING_STOP research
    (19:30Z) SELLs ERY with a verifying tool: ERY's row becomes APPLIED."""
    st, cfg = env
    cfg["llm"]["require_tool_before_trade"] = True
    _seed_bars(st, "ERY", _bar_rows(low_at={dt.datetime(2026, 12, 15, 19, 0, tzinfo=UTC): "39.2500"}))
    _seed_bars(st, "FAZ", _bar_rows(low_at={dt.datetime(2026, 12, 15, 19, 25, tzinfo=UTC): "39.2500"}))
    state = _state(st, cfg, positions=(("FAZ", 79, FAZ_COST), ("ERY", 50, "40.00")))
    tools = {"ERY": [json.dumps({"tool": "get_holdings", "args": {}, "why": "h"})]}
    _run(st, cfg, state, _Model({"ERY": ["ERY"], "FAZ": ["FAZ", "ERY"]}, tools=tools))
    rows = {r["symbol"]: r for r in _rows(st)}
    assert len(_rows(st)) == 2
    assert (rows["ERY"]["reason_code"], rows["ERY"]["status"]) == ("TRAILING_STOP", "APPLIED")
    assert rows["ERY"]["research_id"] == rows["FAZ"]["research_id"]
    assert "BLOCKED" in rows["ERY"]["trigger_detail"]


# ---------------------------------------------------------------- safety review: fetch order and CLI window


def test_backfill_fetches_from_the_fallback_before_ibkr(env):
    """The IBKR fetch holds the executor lock (live stops wait on it): not called when the fallback has every bar."""
    st, cfg = env
    ibkr_calls = []

    def ibkr_fetch(sym, tf):
        ibkr_calls.append((sym, tf))
        raise AssertionError("the IBKR fetch (executor lock) must not run when the fallback has the bars")

    def fb_fetch(sym, tf):
        return IntradayBarsResult(sym, tf, True, True, "alpaca_iex", "America/New_York", GAP_END.isoformat(), "", _bar_rows())

    md = _md(
        st,
        cfg,
        timeframe_fetcher=ibkr_fetch,
        fallback_timeframe_fetcher=fb_fetch,
        quote_fetcher=_boom,
        intraday_fetcher=_boom,
        fallback_quote_fetcher=_boom,
        fallback_intraday_fetcher=_boom,
    )
    _run(st, cfg, _state(st, cfg), _Model({"FAZ": ["FAZ"]}), md=md)
    assert ibkr_calls == []
    assert [r["status"] for r in _rows(st)] == ["APPLIED"]


def test_ibkr_fetched_when_the_fallback_is_incomplete(env):
    st, cfg = env
    ibkr_calls = []

    def ibkr_fetch(sym, tf):
        ibkr_calls.append((sym, tf))
        return IntradayBarsResult(sym, tf, True, False, "ibkr_paper", "America/New_York", GAP_END.isoformat(), "", _bar_rows())

    def fb_fetch(sym, tf):
        rows = _without("19:00", "19:05", "19:10", "19:15")
        return IntradayBarsResult(sym, tf, True, True, "alpaca_iex", "America/New_York", GAP_END.isoformat(), "", rows)

    md = _md(st, cfg, timeframe_fetcher=ibkr_fetch, fallback_timeframe_fetcher=fb_fetch, quote_fetcher=_boom,
             intraday_fetcher=_boom, fallback_quote_fetcher=_boom, fallback_intraday_fetcher=_boom)
    _run(st, cfg, _state(st, cfg), _Model({"FAZ": ["FAZ"]}), md=md)
    assert ibkr_calls == [("FAZ", "5m")]
    assert [r["status"] for r in _rows(st)] == ["APPLIED"]


def test_fallback_bars_never_replace_cached_bars(env):
    st, cfg = env
    _seed_bars(st, "FAZ", _without("19:00", "19:05", "19:10", "19:15"))  # cached from IBKR, with a hole

    def fb_fetch(sym, tf):
        rows = [{**r, "close": "1.0000"} for r in _bar_rows()]
        return IntradayBarsResult(sym, tf, True, True, "yfinance_intraday", "America/New_York", GAP_END.isoformat(), "", rows)

    md = _md(st, cfg, fallback_timeframe_fetcher=fb_fetch, quote_fetcher=_boom, intraday_fetcher=_boom,
             fallback_quote_fetcher=_boom, fallback_intraday_fetcher=_boom)
    _run(st, cfg, _state(st, cfg), _Model({"FAZ": ["FAZ"]}), md=md)
    bars = st.get_mtf_bars("FAZ", "5m", limit=500)
    filled = {b["bar_utc"][11:16] for b in bars if b["source"] == "yfinance_intraday"}
    assert filled == {"19:00", "19:05", "19:10", "19:15"}
    assert all(b["close"] != "1.0000" for b in bars if b["source"] == "ibkr_paper")


_FROM, _TO = "--from=2026-12-15T18:10:53Z", "--to=2026-12-16T04:54:07Z"


def _cli_env(tmp_path, monkeypatch):
    db = tmp_path / "desk.db"
    cfg = _cfg()
    with store_mod.DeskStore(db) as st:
        _state(st, cfg)  # a CONNECTED snapshot exactly at --from: an edge, not inside
    monkeypatch.setattr(settings, "DB_PATH", db)
    monkeypatch.setattr(settings, "load", lambda *a, **k: cfg)
    monkeypatch.setattr(settings, "ensure_dirs", lambda: None)
    monkeypatch.setattr(alpaca, "make_fallbacks", _boom)
    monkeypatch.setattr(mtf, "fetch_yf_bars", _boom)
    monkeypatch.setattr(data, "load", lambda sym: [])
    return db


@pytest.mark.parametrize("what", ["snapshot", "heartbeat"])
def test_cli_refuses_window_with_connected_heartbeat_or_snapshot(tmp_path, monkeypatch, what):
    db = _cli_env(tmp_path, monkeypatch)
    inside = GAP_START + dt.timedelta(seconds=1)
    with store_mod.DeskStore(db) as st:
        if what == "snapshot":
            st.save_holdings_snapshot(_snap(inside.isoformat(), [_pos("FAZ", 79, FAZ_COST)]))
        else:
            st.set_heartbeat(inside)
    lines: list[str] = []
    assert backfill.backfill_cmd([_FROM, _TO], out=lines.append) == 2
    text = "\n".join(lines)
    assert "2026-12-15T18:10:54" in text and "--force" in text
    with store_mod.DeskStore(db) as st:
        assert st.list_downtime_exits() == [] and st.list_downtime_outages() == []

    lines.clear()
    assert backfill.backfill_cmd([_FROM, _TO, "--force"], out=lines.append) == 0
    with store_mod.DeskStore(db) as st:
        assert [r["status"] for r in st.list_downtime_exits()] == ["NOT_SIMULATED_NO_DATA"]


def test_cli_window_edges_and_disconnected_snapshots_are_not_overlap(tmp_path, monkeypatch):
    db = _cli_env(tmp_path, monkeypatch)
    with store_mod.DeskStore(db) as st:
        st.save_holdings_snapshot(_snap(GAP_END.isoformat(), [_pos("FAZ", 79, FAZ_COST)]))  # exactly at --to
        st.save_holdings_snapshot(_snap((GAP_START + dt.timedelta(hours=1)).isoformat(), [], status="DISCONNECTED"))
        st.set_heartbeat(GAP_END + dt.timedelta(hours=1))
    lines: list[str] = []
    assert backfill.backfill_cmd([_FROM, _TO], out=lines.append) == 0


def test_cli_dry_run_prints_the_overlap(tmp_path, monkeypatch):
    db = _cli_env(tmp_path, monkeypatch)
    inside = GAP_START + dt.timedelta(minutes=5)
    with store_mod.DeskStore(db) as st:
        st.save_holdings_snapshot(_snap(inside.isoformat(), [_pos("FAZ", 79, FAZ_COST)]))
    lines: list[str] = []
    assert backfill.backfill_cmd([_FROM, _TO, "--dry-run"], out=lines.append) == 0
    assert "2026-12-15T18:15:53" in "\n".join(lines)
    with store_mod.DeskStore(db) as st:
        assert st.list_downtime_exits() == []
