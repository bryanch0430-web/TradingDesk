"""exits.position_plan: the read-only exit plan shown to the AI (preload) and on the K-line chart must match the levels
check_position_exits acts on, and must never write."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from types import SimpleNamespace

import pytest

from event_desk import agent, api, exits, settings
from event_desk import store as store_mod
from event_desk.data import Bar
from event_desk.market_data import MarketDataService

UTC = dt.timezone.utc
SAT = dt.datetime(2026, 12, 12, 15, 0, tzinfo=UTC)  # Saturday: no RTH (mark = daily close) and no new trading day
ENTRY = {
    "order_ref": "desk:r1:UPRO:BUY",
    "research_id": "r1",
    "entry_utc": "2026-12-11T15:41:06+00:00",
    "entry_price": "110.91",
    "stop_pct": 5.0,
    "holding_days": 3,
    "playbook": "NEWS_MOMENTUM",
}


class _MD:
    """Offline market data: no live quote, one daily bar closing at `close`."""

    def __init__(self, close: str):
        self.close = Decimal(close)

    def get_quote(self, *a, **k):
        return SimpleNamespace(available=False, is_delayed=True, bid=None)

    def get_daily_bars(self, sym, as_of_date=None):
        return [SimpleNamespace(c=self.close)]


def _counts(store) -> tuple[int, int]:
    return tuple(store._conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("position_watermarks", "events"))


@pytest.fixture
def upro_entry(monkeypatch):
    monkeypatch.setattr(exits, "_latest_entry_for_symbol", lambda store, sym: dict(ENTRY) if sym == "UPRO" else None)


def test_plan_levels_match_what_the_exit_monitor_triggers_on(tmp_path, upro_entry):
    cfg = settings.load()
    with store_mod.DeskStore(tmp_path / "t.db") as store:
        plan = exits.position_plan(symbol="upro", avg_cost="110.94", store=store, cfg=cfg, now_utc=SAT)
        assert (plan["stop_level"], plan["take_profit_level"], plan["trailing_stop_level"]) == ("105.39", "124.25", None)
        assert plan["stop_source"] == "decision" and plan["entry_playbook"] == "NEWS_MOMENTUM"
        assert (plan["holding_days"], plan["trading_days_held"], plan["time_stop_due"]) == (3, 0, False)

        snap = {"positions": [{"symbol": "UPRO", "quantity": "34", "avg_cost": "110.94"}]}

        def fired(close: str) -> list[str]:
            res = exits.check_position_exits(holdings_snapshot=snap, store=store, market_data=_MD(close), cfg=cfg, now_utc=SAT)
            return [e["reason_code"] for e in res]

        # levels are shown rounded to cents: stop 105.393 -> "105.39", take-profit 124.2528 -> "124.25"
        assert fired("105.40") == [] and fired("105.39") == ["STOP_LOSS"]
        assert fired("124.25") == [] and fired("124.26") == ["TAKE_PROFIT"]
        after = exits.position_plan(symbol="UPRO", avg_cost="110.94", store=store, cfg=cfg, now_utc=SAT)
        assert after["peak_price"] == "124.26" and after["trailing_stop_level"] == "118.05"  # the monitor's watermark


def test_plan_reads_the_watermark_and_never_writes(tmp_path, upro_entry):
    cfg = settings.load()
    with store_mod.DeskStore(tmp_path / "t.db") as store:
        store.update_position_watermark("UPRO", ENTRY["order_ref"], Decimal("112.98"), Decimal("110.94"), SAT)
        before = _counts(store)
        plan = exits.position_plan(symbol="UPRO", avg_cost="110.94", store=store, cfg=cfg, now_utc=SAT, market_data=_MD("113.16"))
        assert plan["peak_price"] == "112.98" and plan["trailing_stop_level"] == "107.33"
        assert (plan["mark_price"], plan["mark_source"], plan["unrealized_pct"]) == ("113.16", "daily_close", "2.00")
        assert _counts(store) == before


def test_time_stop_and_inverse_cap(tmp_path, monkeypatch):
    cfg = settings.load()
    mon = dt.datetime(2026, 12, 14, 15, 0, tzinfo=UTC)  # first trading day after the Friday entry
    entry = dict(ENTRY, holding_days=1)
    monkeypatch.setattr(exits, "_latest_entry_for_symbol", lambda store, sym: dict(entry, order_ref=f"desk:r1:{sym}:BUY"))
    with store_mod.DeskStore(tmp_path / "t.db") as store:
        p = exits.position_plan(symbol="UPRO", avg_cost="110.94", store=store, cfg=cfg, now_utc=mon)
        assert (p["holding_days"], p["trading_days_held"], p["time_stop_due"]) == (1, 1, True)
        entry["holding_days"] = 0
        assert exits.position_plan(symbol="UPRO", avg_cost="110.94", store=store, cfg=cfg, now_utc=mon)["holding_days"] is None
        inv = exits.position_plan(symbol="ERY", avg_cost="10.10", store=store, cfg=cfg, now_utc=mon)  # SHORT side
        assert inv["holding_days"] == int(cfg["profitability"]["inverse_max_holding_days"]) and inv["time_stop_due"] is False


def test_plan_without_entry_uses_default_stop(tmp_path, monkeypatch):
    cfg = settings.load()
    monkeypatch.setattr(exits, "_latest_entry_for_symbol", lambda store, sym: None)
    with store_mod.DeskStore(tmp_path / "t.db") as store:
        p = exits.position_plan(symbol="UPRO", avg_cost="100", store=store, cfg=cfg, now_utc=SAT)
        assert p["stop_source"] == "default" and p["stop_pct"] == float(cfg["profitability"]["default_trailing_stop_pct"])
        assert "holding_days" not in p and "entry_utc" not in p  # no entry: the monitor applies no time stop either
        assert exits.position_plan(symbol="UPRO", avg_cost=None, store=store, cfg=cfg, now_utc=SAT)["avg_cost"] is None


def test_chart_overlay_only_for_held_symbols(tmp_path, upro_entry):
    cfg = settings.load()
    with store_mod.DeskStore(tmp_path / "t.db") as store:
        assert api._position_overlay("UPRO", store, cfg, SAT) is None  # no snapshot yet
        store.save_holdings_snapshot(
            {
                "taken_utc": SAT,
                "source": "ibkr_paper",
                "connection_status": "CONNECTED",
                "values": {},
                "positions": [{"symbol": "UPRO", "quantity": "34", "avg_cost": "110.94"}, {"symbol": "TNA", "quantity": "0"}],
            }
        )
        ov = api._position_overlay("UPRO", store, cfg, SAT)
        assert ov["quantity"] == "34" and ov["stop_level"] == "105.39" and ov["snapshot_utc"].startswith("2026-12-12")
        assert api._position_overlay("TNA", store, cfg, SAT) is None and api._position_overlay("SOXL", store, cfg, SAT) is None


def _preload(tmp_path, monkeypatch, *, is_replay: bool) -> dict:
    calls: list[str] = []

    def fake_plan(**kw):
        calls.append(kw["symbol"])
        return {"symbol": kw["symbol"], "stop_level": "105.39", "trailing_stop_level": None}

    monkeypatch.setattr(exits, "position_plan", fake_plan)
    cfg = settings.load()
    days = [dt.date(2026, 8, 3) + dt.timedelta(days=i) for i in range(120)]
    bars = [Bar(d, Decimal("50"), Decimal("51"), Decimal("49"), Decimal("50"), Decimal("100000")) for d in days if d.weekday() < 5]
    with store_mod.DeskStore(tmp_path / f"p{int(is_replay)}.db") as store:
        md = MarketDataService(store=store, daily_bars_override={e.symbol: bars for e in cfg["etfs"]})
        pre = agent._build_preloaded_context(
            event={"event_id": "ev_p", "event_type": "NEWS", "symbols": [], "received_utc": SAT.isoformat(), "payload": {}},
            as_of_utc=SAT,
            holdings_for_model={
                "source": "ibkr_paper",
                "values": {"NetLiquidation": "100000"},
                "positions": [{"symbol": "UPRO", "quantity": "34", "avg_cost": "110.94"}],
            },
            market_data=md,
            store=store,
            cfg=cfg,
            is_replay=is_replay,
        )
    return {"positions": pre["holdings"]["positions"], "calls": calls}


def test_preload_adds_the_exit_plan_live_but_not_in_replay(tmp_path, monkeypatch):
    live = _preload(tmp_path, monkeypatch, is_replay=False)
    assert live["calls"] == ["UPRO"]
    assert live["positions"] == [{"symbol": "UPRO", "quantity": "34", "avg_cost": "110.94", "stop_level": "105.39"}]  # None dropped
    replay = _preload(tmp_path, monkeypatch, is_replay=True)
    assert replay["calls"] == [] and replay["positions"] == [{"symbol": "UPRO", "quantity": "34", "avg_cost": "110.94"}]


def test_prompt_v32_has_held_position_and_exit_guidance():
    assert agent.PROMPT_VERSION >= "desk-agent-v3.2"  # held-position rules arrived in v3.2 and stay
    p = agent.event_system_prompt(max_pct=10, max_steps=6, execution="PAPER_SUBMIT", timeout_s=300)
    assert "HELD POSITIONS" in p and "HOLD on a held fund means keep it" in p
    assert "POSITION_EXIT trigger" in p and "a 0-tool SELL is rejected" in p
    assert "ENTRY PLAYBOOKS" in p  # v3.1 entry rules are kept
    assert "same-day by default" not in p and "nothing closes it" not in p  # v3.2 draft wording, replaced by EOD_EXIT
    assert "EOD_EXIT trigger shortly before the close" in p
    # v3.7: a time exit is a review point decided by the AI; a price exit keeps the sell-unless-new-reason rule
    assert "EOD_EXIT and TIME_STOP mean the planned holding period is over" in p and "not an order to sell" in p
    assert "For a price exit (STOP_LOSS, TRAILING_STOP, TAKE_PROFIT) SELL the position unless" in p
    assert "EOD_EXIT means the planned holding period ends" not in p
