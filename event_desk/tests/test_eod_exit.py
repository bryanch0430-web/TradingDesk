"""EOD_EXIT: on a position's last planned trading day the exit monitor asks for an exit shortly before the real XNYS
close, with checks (window, last day, late entry, fresh CONNECTED snapshot, no SELL already working, failure isolation,
post-close warning). Also the holdings table's live mark (stored by the exit monitor, read by /api/desk/overview)."""

from __future__ import annotations

import datetime as dt
import logging
import sqlite3
from decimal import Decimal
from types import SimpleNamespace

import pytest

from event_desk import api, exits, settings
from event_desk import store as store_mod
from event_desk.data_freshness import Freshness

UTC = dt.timezone.utc
FRI_CLOSE = dt.datetime(2026, 12, 11, 21, 0, tzinfo=UTC)  # normal close 16:00 New York
XMAS_EVE_CLOSE = dt.datetime(2026, 12, 24, 18, 0, tzinfo=UTC)  # early close 13:00 New York


def _entry(sym: str = "UPRO", entry_utc: str = "2026-12-11T15:41:06+00:00", holding_days: int = 1) -> dict:
    return {
        "order_ref": f"desk:r1:{sym}:BUY",
        "research_id": "r1",
        "entry_utc": entry_utc,
        "entry_price": "110.94",
        "stop_pct": 5.0,
        "holding_days": holding_days,
        "playbook": "NEWS_MOMENTUM",
    }


class _MD:
    """Offline market data: no live quote, daily close 111.00 (no stop / take-profit near cost 110.94)."""

    def get_quote(self, *a, **k):
        return SimpleNamespace(available=False, is_delayed=True, bid=None)

    def get_daily_bars(self, sym, as_of_date=None):
        return [SimpleNamespace(c=Decimal("111.00"), d=dt.date(2026, 12, 10))]


def _snap(now: dt.datetime, sym: str = "UPRO", *, age_s: int = 5, status: str = "CONNECTED", open_orders=None) -> dict:
    return {
        "taken_utc": (now - dt.timedelta(seconds=age_s)).isoformat(),
        "connection_status": status,
        "positions": [{"symbol": sym, "quantity": "34", "avg_cost": "110.94"}],
        "open_orders": open_orders or [],
    }


@pytest.fixture(autouse=True)
def _clear_log_once():
    exits._eod_logged.clear()
    yield
    exits._eod_logged.clear()


@pytest.fixture
def entry(monkeypatch):
    holder = {"entry": _entry()}
    monkeypatch.setattr(exits, "_latest_entry_for_symbol", lambda store, sym: dict(holder["entry"]))
    return holder


def _run(store, now, *, cfg=None, snap=None, is_replay=False, sym="UPRO") -> list[str]:
    res = exits.check_position_exits(
        holdings_snapshot=snap or _snap(now, sym),
        store=store,
        market_data=_MD(),
        cfg=cfg or settings.load(),
        now_utc=now,
        is_replay=is_replay,
    )
    return [e["reason_code"] for e in res]


def test_window_is_30_to_2_minutes_before_the_real_close(tmp_path, entry):
    with store_mod.DeskStore(tmp_path / "t.db") as st:
        assert _run(st, FRI_CLOSE - dt.timedelta(minutes=30, seconds=1)) == []
        assert _run(st, FRI_CLOSE - dt.timedelta(minutes=2, seconds=1)) == ["EOD_EXIT"]
    with store_mod.DeskStore(tmp_path / "t2.db") as st:
        assert _run(st, FRI_CLOSE - dt.timedelta(minutes=2)) == []  # last 2 minutes: too late, TIME_STOP backstop
        assert _run(st, FRI_CLOSE - dt.timedelta(minutes=30)) == ["EOD_EXIT"]
        assert _run(st, FRI_CLOSE - dt.timedelta(minutes=10)) == []  # once a day (dedupe key exit:UPRO:EOD_EXIT:date)
        ev = st.get_event("ev_exit_UPRO_EOD_EXIT_2026-12-11")
        assert ev["event_type"] == "POSITION_EXIT" and "今天是最後一天" in ev["headline"] and "16:00" in ev["headline"]


def test_early_close_day_uses_the_1pm_close(tmp_path, entry):
    entry["entry"] = _entry(entry_utc="2026-12-24T14:40:00+00:00")
    with store_mod.DeskStore(tmp_path / "t.db") as st:
        assert _run(st, dt.datetime(2026, 12, 24, 20, 50, tzinfo=UTC)) == []  # after the 13:00 close: not RTH
        assert _run(st, XMAS_EVE_CLOSE - dt.timedelta(minutes=31)) == []
        assert _run(st, XMAS_EVE_CLOSE - dt.timedelta(minutes=10)) == ["EOD_EXIT"]


def test_only_on_the_last_planned_day_then_time_stop_is_the_backstop(tmp_path, entry):
    entry["entry"] = _entry(holding_days=2)  # Friday entry, 2 trading days -> last day Monday 12-14
    mon_close = dt.datetime(2026, 12, 14, 21, 0, tzinfo=UTC)
    with store_mod.DeskStore(tmp_path / "t.db") as st:
        assert _run(st, FRI_CLOSE - dt.timedelta(minutes=10)) == []
        assert _run(st, mon_close - dt.timedelta(minutes=10)) == ["EOD_EXIT"]
        assert _run(st, dt.datetime(2026, 12, 15, 14, 35, tzinfo=UTC)) == ["TIME_STOP"]  # still held Tuesday morning


def test_overdue_position_is_asked_again_before_the_close(tmp_path, entry):
    with store_mod.DeskStore(tmp_path / "t.db") as st:
        mon_close = dt.datetime(2026, 12, 14, 21, 0, tzinfo=UTC)
        assert _run(st, dt.datetime(2026, 12, 14, 14, 35, tzinfo=UTC)) == ["TIME_STOP"]
        assert _run(st, mon_close - dt.timedelta(minutes=10)) == ["EOD_EXIT"]  # AI kept it at the open
        assert "已超過計畫" in st.get_event("ev_exit_UPRO_EOD_EXIT_2026-12-14")["headline"]


def test_inverse_fund_uses_the_3_day_cap(tmp_path, entry):
    entry["entry"] = _entry(sym="ERY", holding_days=0)  # no decision horizon: inverse cap 3 -> Tuesday 12-15
    with store_mod.DeskStore(tmp_path / "t.db") as st:
        tue_close = dt.datetime(2026, 12, 15, 21, 0, tzinfo=UTC)
        assert _run(st, dt.datetime(2026, 12, 14, 20, 50, tzinfo=UTC), sym="ERY") == []
        assert _run(st, tue_close - dt.timedelta(minutes=10), sym="ERY") == ["EOD_EXIT"]


def test_entry_inside_the_window_is_left_to_the_next_day_time_stop(tmp_path, entry, caplog):
    entry["entry"] = _entry(entry_utc="2026-12-11T20:50:00+00:00")
    cfg = settings.load()
    with store_mod.DeskStore(tmp_path / "t.db") as st, caplog.at_level(logging.INFO, logger="event_desk.exits"):
        assert _run(st, FRI_CLOSE - dt.timedelta(minutes=8)) == []
        assert _run(st, FRI_CLOSE - dt.timedelta(minutes=7)) == []
        plan = exits.position_plan(symbol="UPRO", avg_cost="110.94", store=st, cfg=cfg, now_utc=FRI_CLOSE)
        assert plan["last_planned_day"] == "2026-12-11" and plan["exit_by_utc"] is None
    held = [r for r in caplog.records if "inside today's pre-close window" in r.getMessage()]
    assert len(held) == 1  # logged once per symbol and day, not every 20 s poll


def test_stale_or_disconnected_snapshot_does_not_spend_the_daily_event(tmp_path, entry):
    now = FRI_CLOSE - dt.timedelta(minutes=10)
    with store_mod.DeskStore(tmp_path / "t.db") as st:
        assert _run(st, now, snap=_snap(now, age_s=exits.EOD_SNAPSHOT_MAX_AGE_S + 1)) == []
        assert _run(st, now, snap=_snap(now, status="DISCONNECTED")) == []
        no_time = _snap(now)
        no_time.pop("taken_utc")
        assert _run(st, now, snap=no_time) == []
        assert st.get_event("ev_exit_UPRO_EOD_EXIT_2026-12-11") is None
        assert _run(st, now + dt.timedelta(seconds=20)) == ["EOD_EXIT"]  # next poll with a fresh snapshot


def test_no_eod_exit_while_a_sell_is_working(tmp_path, entry, monkeypatch):
    now = FRI_CLOSE - dt.timedelta(minutes=10)
    with store_mod.DeskStore(tmp_path / "t.db") as st:
        broker_sell = [{"symbol": "UPRO", "action": "SELL", "quantity": "34", "order_ref": "manual"}]
        assert _run(st, now, snap=_snap(now, open_orders=broker_sell)) == []
        broker_buy_other = [{"symbol": "TNA", "action": "SELL"}, {"symbol": "UPRO", "action": "BUY"}]
        real_list = st.list_orders
        monkeypatch.setattr(st, "list_orders", lambda statuses=None, symbol=None, limit=200: [{"action": "SELL"}] if statuses else real_list())
        assert _run(st, now, snap=_snap(now, open_orders=broker_buy_other)) == []
        monkeypatch.setattr(st, "list_orders", real_list)
        assert _run(st, now, snap=_snap(now, open_orders=broker_buy_other)) == ["EOD_EXIT"]


def test_replay_and_switched_off_and_bad_config(tmp_path, entry):
    now = FRI_CLOSE - dt.timedelta(minutes=10)
    base = settings.load()
    with store_mod.DeskStore(tmp_path / "t.db") as st:
        assert _run(st, now, is_replay=True) == []
        off = {**base, "profitability": {**base["profitability"], "eod_exit_minutes_before_close": 0}}
        assert _run(st, now, cfg=off) == []
    for bad in ("abc", 3, 500, -5, True, None):
        cfg = {**base, "profitability": {**base["profitability"], "eod_exit_minutes_before_close": bad}}
        assert exits._eod_lead_minutes(cfg) == exits.DEFAULT_EOD_EXIT_MINUTES
    missing = {**base, "profitability": {k: v for k, v in base["profitability"].items() if k != "eod_exit_minutes_before_close"}}
    assert exits._eod_lead_minutes(missing) == 15 and exits._eod_lead_minutes(base) == 30  # code default 15, shipped 30


def test_eod_failure_never_blocks_the_price_exits(tmp_path, entry, monkeypatch, caplog):
    def boom(*a, **k):
        raise RuntimeError("calendar down")

    monkeypatch.setattr(exits, "_last_planned_day", boom)

    class Crash(_MD):
        def get_daily_bars(self, sym, as_of_date=None):
            return [SimpleNamespace(c=Decimal("100.00"))]  # below the 5% stop at 105.39

    now = FRI_CLOSE - dt.timedelta(minutes=10)
    with store_mod.DeskStore(tmp_path / "t.db") as st, caplog.at_level(logging.WARNING, logger="event_desk.exits"):
        res = exits.check_position_exits(holdings_snapshot=_snap(now), store=st, market_data=Crash(), cfg=settings.load(), now_utc=now)
        plan = exits.position_plan(symbol="UPRO", avg_cost="110.94", store=st, cfg=settings.load(), now_utc=now)
    assert [e["reason_code"] for e in res] == ["STOP_LOSS"]
    assert any("EOD exit check for UPRO failed" in r.getMessage() for r in caplog.records)
    assert "exit_by_utc" not in plan and plan["stop_level"] == "105.39"


def test_post_close_warning_when_still_held(tmp_path, entry, caplog):
    with store_mod.DeskStore(tmp_path / "t.db") as st, caplog.at_level(logging.WARNING, logger="event_desk.exits"):
        assert _run(st, FRI_CLOSE - dt.timedelta(minutes=10)) == ["EOD_EXIT"]
        _run(st, FRI_CLOSE + dt.timedelta(minutes=4))
        assert not [r for r in caplog.records if "still holding" in r.getMessage()]
        _run(st, FRI_CLOSE + dt.timedelta(minutes=6))
        _run(st, FRI_CLOSE + dt.timedelta(minutes=7))
    warns = [r for r in caplog.records if "still holding" in r.getMessage()]
    assert len(warns) == 1 and "EOD_EXIT event status PENDING" in warns[0].getMessage()


def test_plan_exit_by_matches_the_monitor_window(tmp_path, entry):
    cfg = settings.load()
    with store_mod.DeskStore(tmp_path / "t.db") as st:
        plan = exits.position_plan(symbol="UPRO", avg_cost="110.94", store=st, cfg=cfg, now_utc=FRI_CLOSE - dt.timedelta(hours=3))
        assert plan["last_planned_day"] == "2026-12-11" and plan["exit_by_utc"] == "2026-12-11T20:30:00+00:00"
        exit_by = settings.parse_utc(plan["exit_by_utc"])
        assert _run(st, exit_by - dt.timedelta(seconds=1)) == [] and _run(st, exit_by) == ["EOD_EXIT"]
        off = {**cfg, "profitability": {**cfg["profitability"], "eod_exit_minutes_before_close": 0}}
        assert "exit_by_utc" not in exits.position_plan(symbol="UPRO", avg_cost="110.94", store=st, cfg=off, now_utc=FRI_CLOSE)


def test_shipped_config_eod_window_starts_30_minutes_before_the_close():
    cfg = settings.load()
    assert cfg["profitability"]["eod_exit_minutes_before_close"] == 30 and exits._eod_lead_minutes(cfg) == 30
    lead = exits._eod_lead_minutes(cfg)
    assert exits._eod_window(FRI_CLOSE.date(), lead) == (
        dt.datetime(2026, 12, 11, 20, 30, tzinfo=UTC),
        dt.datetime(2026, 12, 11, 20, 58, tzinfo=UTC),
    )
    assert exits._eod_window(XMAS_EVE_CLOSE.date(), lead) == (
        dt.datetime(2026, 12, 24, 17, 30, tzinfo=UTC),
        dt.datetime(2026, 12, 24, 17, 58, tzinfo=UTC),
    )


# ---- holdings table: the exit monitor's live mark -------------------------------------------------------------------


def test_old_watermark_table_is_migrated_and_old_calls_still_work(tmp_path):
    path = tmp_path / "old.db"
    con = sqlite3.connect(path)
    con.execute(
        "CREATE TABLE position_watermarks (symbol TEXT NOT NULL, entry_key TEXT NOT NULL, high_price TEXT NOT NULL,"
        " updated_utc TEXT NOT NULL, PRIMARY KEY (symbol, entry_key))"
    )
    con.execute("INSERT INTO position_watermarks VALUES ('UPRO', 'desk:r1:UPRO:BUY', '112.98', '2026-12-11T17:00:00+00:00')")
    con.commit()
    con.close()
    t = dt.datetime(2026, 12, 11, 17, 30, tzinfo=UTC)
    with store_mod.DeskStore(path) as st:
        assert st.get_position_watermark("UPRO", "desk:r1:UPRO:BUY") == Decimal("112.98")  # old row kept
        assert st.get_latest_mark("UPRO") is None
        st.update_position_watermark("UPRO", "desk:r1:UPRO:BUY", Decimal("112.10"), Decimal("110.94"), t)  # positional
        assert st.get_latest_mark("UPRO") == {"price": "112.10", "source": None, "utc": "2026-12-11T17:30:00+00:00"}
        st.update_position_watermark("UPRO", "desk:r1:UPRO:BUY", Decimal("112.20"), Decimal("110.94"), t, mark_source="live_bid")
        assert st.get_position_watermark("UPRO", "desk:r1:UPRO:BUY") == Decimal("112.98")
        assert st.get_latest_mark("UPRO")["price"] == "112.20" and st.get_latest_mark("SOXL") is None
        # the other desk process (API / worker) added the column first: no crash at startup
        st._add_missing_text_columns("position_watermarks", ("last_mark_price",), known=set())
        with pytest.raises(sqlite3.OperationalError):
            st._add_missing_text_columns("no_such_table", ("x",), known=set())


def _overview_row(st, now) -> dict:
    cfg = settings.load()
    out = api._build_overview(st, cfg, _MD(), now, st.db_path.parent / "no_kill", st.db_path.parent / "no_base.json")
    return next(p for p in out["positions"] if p["symbol"] == "UPRO")


def test_overview_uses_a_fresh_live_mark_else_the_daily_close(tmp_path, entry):
    now = dt.datetime(2026, 12, 11, 17, 30, tzinfo=UTC)
    with store_mod.DeskStore(tmp_path / "t.db") as st:
        st.save_holdings_snapshot({**_snap(now), "source": "ibkr_paper", "values": {"NetLiquidation": "100000"}})
        row = _overview_row(st, now)
        assert (row["market_price"], row["price_source"], row["price_utc"]) == ("111.00", "daily_close", None)
        st.update_position_watermark("UPRO", "desk:r1:UPRO:BUY", Decimal("112.20"), Decimal("110.94"), now, mark_source="live_bid")
        row = _overview_row(st, now + dt.timedelta(seconds=20))
        assert (row["market_price"], row["price_source"]) == ("112.20", "live_bid")
        assert row["unrealized_pnl"] == "42.84" and row["market_value"] == "3814.80"  # (112.20 - 110.94) * 34
        assert _overview_row(st, now + dt.timedelta(seconds=api.LIVE_MARK_MAX_AGE_S + 1))["price_source"] == "daily_close"
        st.update_position_watermark("UPRO", "desk:r1:UPRO:BUY", Decimal("111.00"), Decimal("110.94"), now, mark_source="daily_close")
        assert _overview_row(st, now)["price_source"] == "daily_close"


# ---- what happens after the event: the SELL goes through risk.py like any other -------------------------------------


def test_eod_exit_sell_goes_through_risk_and_sells_the_whole_position(tmp_path, monkeypatch):
    from event_desk import risk
    from event_desk.market_data import MarketDataService, Quote
    from event_desk.tests.test_event_driven_acceptance import _setup_cfg, _universe_bars

    cfg = _setup_cfg(tmp_path, monkeypatch)
    cfg["llm"]["require_tool_before_trade"] = True  # as in desk.toml
    D = Decimal
    t = {"now": FRI_CLOSE - dt.timedelta(minutes=10)}
    with store_mod.DeskStore(tmp_path / "desk.db") as st:
        md = MarketDataService(
            store=st,
            quote_fetcher=lambda s: Quote(s, D("47.48"), D("47.50"), D("47.49"), t["now"], "ibkr_paper", False, True, freshness=Freshness.LIVE),
            daily_bars_override=_universe_bars(),
        )

        def snap():
            return {
                "source": "ibkr_paper",
                "account": "DU****567",
                "account_exact": "DU1234567",
                "port": 4002,
                "readonly_only": False,
                "taken_utc": t["now"].isoformat(timespec="seconds"),
                "values": {"NetLiquidation": D("100000"), "AvailableFunds": D("30000"), "TotalCashValue": D("30000")},
                "positions": [{"symbol": "TNA", "sec_type": "STK", "quantity": D("94")}],
                "open_orders": [],
            }

        def sell(rid: str, tools: list[dict]) -> dict:
            return risk.evaluate_and_reserve(
                research_run={"research_id": rid, "status": "OK", "started_utc": t["now"].isoformat(), "tool_calls": tools},
                event={"event_id": "ev_exit_TNA_EOD_EXIT_2026-12-11", "event_type": "POSITION_EXIT", "payload": {}},
                proposals=[{"symbol": "TNA", "action": "SELL", "size_pct": 0}],
                holdings_snapshot=snap(),
                market_data=md,
                store=st,
                cfg=cfg,
                now_utc=t["now"],
                baseline_path=tmp_path / "baseline.json",
            )

        no_tool = sell("res_e0", [])
        assert no_tool["orders"] == [] and no_tool["risk_checks"][0]["approved"] in (0, False)  # 0-tool SELL rejected
        ok = sell("res_e1", [{"tool_name": "get_quote", "status": "OK"}])
        o = ok["orders"][0]
        assert (o["action"], o["quantity"], o["order_type"], o["tif"]) == ("SELL", 94, "LMT", "DAY")  # all shares, RTH LMT
        assert sell("res_e2", [{"tool_name": "get_quote", "status": "OK"}])["orders"] == []  # no double sell

    t["now"] = FRI_CLOSE + dt.timedelta(minutes=1)  # the run finished after the close
    with store_mod.DeskStore(tmp_path / "desk2.db") as st:
        md = MarketDataService(
            store=st,
            quote_fetcher=lambda s: Quote(s, D("47.48"), D("47.50"), D("47.49"), t["now"], "ibkr_paper", False, True, freshness=Freshness.LIVE),
            daily_bars_override=_universe_bars(),
        )
        late = risk.evaluate_and_reserve(
            research_run={"research_id": "res_e3", "status": "OK", "started_utc": t["now"].isoformat(),
                          "tool_calls": [{"tool_name": "get_quote", "status": "OK"}]},
            event={"event_id": "ev_exit_TNA_EOD_EXIT_2026-12-11", "event_type": "POSITION_EXIT", "payload": {}},
            proposals=[{"symbol": "TNA", "action": "SELL", "size_pct": 0}],
            holdings_snapshot=snap(),
            market_data=md,
            store=st,
            cfg=cfg,
            now_utc=t["now"],
            baseline_path=tmp_path / "baseline.json",
        )
        lo = late["orders"][0]
        assert (lo["quantity"], lo["order_type"], lo["tif"]) == (94, "MKT", "OPG")  # next session's opening auction
