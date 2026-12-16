"""§5.13: in testing (paper) mode the live worker sends one MKT/OPG SELL for real shares a simulated outage exit
already counted as sold. Offline: DeskStore on tmp_path, a fake executor that records calls, injected clock."""

from __future__ import annotations

import datetime as dt
import threading
from decimal import Decimal

import pytest

from event_desk import settings, worker
from event_desk import store as store_mod
from event_desk.market_data import MarketDataService

UTC = dt.timezone.utc
AFTER_CLOSE = dt.datetime(2026, 12, 16, 22, 0, tzinfo=UTC)  # Wed 17:00 New York, next session 12-17
PAST_CUTOFF = dt.datetime(2026, 12, 16, 14, 27, tzinfo=UTC)  # 09:27 New York, past the 09:25 cutoff for 12-16
BEFORE_CUTOFF = dt.datetime(2026, 12, 16, 14, 20, tzinfo=UTC)  # 09:20 New York, before the 12-16 cutoff
IN_RTH = dt.datetime(2026, 12, 16, 16, 0, tzinfo=UTC)  # 11:00 New York


class FakeExecutor:
    def __init__(self):
        self.calls: list[dict] = []

    def submit_order(self, order_req, store):
        self.calls.append(dict(order_req))
        store.update_order_state(order_req["order_ref"], status="SUBMITTED", broker_order_id=1)
        return store.get_order(order_req["order_ref"])

    def fetch_snapshot(self, probe_writable=False):  # pragma: no cover - the close path never refreshes
        raise AssertionError("send_backfill_closes_once must not fetch a broker snapshot")


def _cfg(*, enabled=True, mode="paper_submit", port=4002, account="DU1234567"):
    return {
        "downtime_backfill": {"enabled": enabled},
        "execution": {
            "mode": mode,
            "port": port,
            "paper_account": account,
            "moo_cutoff_minutes_before_open": 5,
        },
        "worker": {},
        "etfs": [],
        "llm": {},
    }


def _snap(now, positions, *, open_orders=(), status="CONNECTED", readonly=False, source="ibkr_paper", age_s=30):
    return {
        "source": source,
        "account": "DU****567",
        "port": 4002,
        "taken_utc": (now - dt.timedelta(seconds=age_s)).isoformat(timespec="seconds"),
        "connection_status": status,
        "readonly_only": readonly,
        "values": {"NetLiquidation": "100000", "AvailableFunds": "50000"},
        "positions": [{"symbol": s, "sec_type": "STK", "quantity": str(q), "avg_cost": "10"} for s, q in positions],
        "open_orders": list(open_orders),
    }


def _row(store, sym, qty, *, research_id="res_bf_1", fill_utc="2026-12-15T20:50:00+00:00", ny_date="2026-12-15"):
    rid = store.insert_downtime_exit(
        {
            "outage_id": "out_1",
            "symbol": sym,
            "reason_code": "STOP",
            "ny_date": ny_date,
            "quantity": str(qty),
            "status": "APPLIED",
            "decision": "SELL",
            "fill_utc": fill_utc,
            "fill_price": "40.00",
            "fill_basis": "5m_bar_low",
            "research_id": research_id,
        }
    )
    assert rid is not None
    return rid


def _buy(sym, qty, fid="b1"):
    return {
        "fill_id": fid,
        "order_ref": f"desk:r0:{sym}:BUY",
        "research_id": "r0",
        "symbol": sym,
        "action": "BUY",
        "filled_qty": qty,
        "fill_price": "40.21",
        "fill_utc": "2026-12-15T15:00:00+00:00",
        "commission": None,
    }


def _setup(tmp_path, monkeypatch, *, now=AFTER_CLOSE, cfg=None, fills=(), armed=True):
    monkeypatch.delenv(settings.ACCOUNT_ENV, raising=False)
    store = store_mod.DeskStore(tmp_path / "desk.db")
    monkeypatch.setattr(store, "list_fills", lambda symbol=None: [dict(f) for f in fills])
    ex = FakeExecutor()
    w = worker.DeskWorker(
        cfg=cfg or _cfg(),
        store=store,
        market_data=MarketDataService(store=store, daily_bars_override={}),
        executor=ex,
        llm_caller=lambda *_a, **_k: {"text": "{}", "models": ["test"]},
        clock=lambda: now,
        kill_switch_path=tmp_path / "STOP_ORDERS",
        baseline_path=tmp_path / "paper_baseline.json",
    )
    if armed:
        w._no_submit = False  # what run_forever(no_submit=False) does
    return store, w, ex


def _nothing_written(store, ex):
    assert ex.calls == []
    assert store.list_orders() == []
    with store._lock:
        assert store._conn.execute("SELECT COUNT(*) FROM risk_checks").fetchone()[0] == 0
    assert all(r["close_order_ref"] is None for r in store.list_downtime_exits())


def test_close_sent_for_unmatched(tmp_path, monkeypatch):
    store, w, ex = _setup(tmp_path, monkeypatch, fills=[_buy("TMF", 105)])
    row_id = _row(store, "TMF", 105)
    store.save_holdings_snapshot(_snap(AFTER_CLOSE, [("TMF", 105)]))

    out = w.send_backfill_closes_once()

    assert len(ex.calls) == 1
    req = ex.calls[0]
    assert req["order_ref"] == "desk:res_bf_1:TMF:SELL"
    assert (req["symbol"], req["action"], req["order_type"], req["tif"], req["quantity"]) == ("TMF", "SELL", "MKT", "OPG", 105)
    assert req["intent_key"] == f"backfill_close:{row_id}"
    assert req["target_session_date"] == "2026-12-17"
    assert out == [
        {"row_id": row_id, "symbol": "TMF", "order_ref": "desk:res_bf_1:TMF:SELL", "quantity": 105, "session": "2026-12-17", "status": "SUBMITTED"}
    ]
    with store._lock:
        rk = dict(store._conn.execute("SELECT * FROM risk_checks").fetchone())
    assert rk["decision_status"] == "APPROVED" and "BACKFILL_CLOSE" in rk["reasons_json"]
    assert rk["research_id"] == "res_bf_1" and rk["planned_qty"] == 105 and rk["execution_policy"] == "NEXT_SESSION_MOO"
    row = store.list_downtime_exits()[0]
    assert row["close_order_ref"] == "desk:res_bf_1:TMF:SELL" and row["close_status"] == "SUBMITTED"


def test_close_qty_is_unmatched_not_whole_position(tmp_path, monkeypatch):
    # 60 of the simulated 100 were already sold for real after the simulated exit; 40 more shares were re-bought
    real_sell = {
        "fill_id": "s1",
        "order_ref": "desk:r9:TMF:SELL",
        "research_id": "r9",
        "symbol": "TMF",
        "action": "SELL",
        "filled_qty": 60,
        "fill_price": "41",
        "fill_utc": "2026-12-16T14:31:00+00:00",
        "commission": None,
    }
    store, w, ex = _setup(tmp_path, monkeypatch, fills=[_buy("TMF", 100), real_sell])
    _row(store, "TMF", 100)
    store.save_holdings_snapshot(_snap(AFTER_CLOSE, [("TMF", 80)]))

    w.send_backfill_closes_once()

    assert [c["quantity"] for c in ex.calls] == [40]


def test_close_fractional_unmatched_below_one_share_sends_nothing(tmp_path, monkeypatch):
    real_sell = {
        "fill_id": "s1",
        "order_ref": "desk:r9:TMF:SELL",
        "research_id": "r9",
        "symbol": "TMF",
        "action": "SELL",
        "filled_qty": 105,
        "fill_price": "41",
        "fill_utc": "2026-12-16T14:31:00+00:00",
        "commission": None,
    }
    store, w, ex = _setup(tmp_path, monkeypatch, fills=[_buy("TMF", 106), real_sell])
    _row(store, "TMF", "105.5")
    store.save_holdings_snapshot(_snap(AFTER_CLOSE, [("TMF", 1)]))

    assert w.send_backfill_closes_once() == []
    _nothing_written(store, ex)


def test_close_capped_by_working_sells(tmp_path, monkeypatch):
    broker_sell = {"symbol": "FAZ", "action": "SELL", "quantity": "79", "order_ref": "desk:r12:FAZ:SELL"}
    store, w, ex = _setup(tmp_path, monkeypatch, fills=[_buy("FAZ", 79)])
    _row(store, "FAZ", 79)
    store.save_holdings_snapshot(_snap(AFTER_CLOSE, [("FAZ", 79)], open_orders=[broker_sell]))

    assert w.send_backfill_closes_once() == []
    _nothing_written(store, ex)


def test_close_capped_by_working_desk_sell(tmp_path, monkeypatch):
    store, w, ex = _setup(tmp_path, monkeypatch, fills=[_buy("FAZ", 79)])
    _row(store, "FAZ", 79)
    store.save_holdings_snapshot(_snap(AFTER_CLOSE, [("FAZ", 100)]))
    store.reserve_and_create_order(
        risk_row={
            "risk_id": "risk_live",
            "research_id": "r12",
            "event_id": "ev12",
            "intent_key": "ev12:FAZ:SELL",
            "symbol": "FAZ",
            "action": "SELL",
            "execution_policy": "NEXT_SESSION_MOO",
            "checked_utc": AFTER_CLOSE,
            "reasons": [],
        },
        intent_key="ev12:FAZ:SELL",
        order_ref="desk:r12:FAZ:SELL",
        account_masked="DU****567",
        port=4002,
        symbol="FAZ",
        action="SELL",
        order_type="MKT",
        tif="OPG",
        sizing_price=Decimal("10"),
        decision_ref_price=None,
        limit_price=None,
        nlv=Decimal("100000"),
        available_funds=Decimal("50000"),
        held_qty=Decimal("100"),
        broker_open_orders=[],
        requested_size_pct=Decimal("0"),
        proposed_qty=79,
        max_symbol_pct=25,
        max_total_buy_pct=100,
        now_utc=AFTER_CLOSE,
        cancel_after_utc=None,
        target_session_date="2026-12-17",
    )

    w.send_backfill_closes_once()

    assert [c["quantity"] for c in ex.calls] == [21]  # held 100 - working 79


def test_close_not_sent_twice(tmp_path, monkeypatch):
    store, w, ex = _setup(tmp_path, monkeypatch, fills=[_buy("TMF", 105)])
    row_id = _row(store, "TMF", 105)
    store.save_holdings_snapshot(_snap(AFTER_CLOSE, [("TMF", 105)]))

    w.send_backfill_closes_once()
    w.send_backfill_closes_once()
    assert len(ex.calls) == 1

    # a lost row update: the order exists, the row's ref is null again -> adopt the order, never re-send
    store.update_downtime_exit(row_id, close_order_ref=None, close_status=None)
    assert w.send_backfill_closes_once() == []
    assert len(ex.calls) == 1
    assert len(store.list_orders()) == 1
    row = store.list_downtime_exits()[0]
    assert row["close_order_ref"] == "desk:res_bf_1:TMF:SELL" and row["close_status"] == "SUBMITTED"
    with store._lock:
        assert store._conn.execute("SELECT COUNT(*) FROM risk_checks").fetchone()[0] == 1


def test_close_respects_kill_switch(tmp_path, monkeypatch):
    store, w, ex = _setup(tmp_path, monkeypatch, fills=[_buy("TMF", 105)])
    _row(store, "TMF", 105)
    store.save_holdings_snapshot(_snap(AFTER_CLOSE, [("TMF", 105)]))
    (tmp_path / "STOP_ORDERS").write_text("stop", encoding="utf-8")

    assert w.send_backfill_closes_once() == []
    _nothing_written(store, ex)


def test_close_after_cutoff_targets_following_session(tmp_path, monkeypatch):
    # 09:27 New York: past today's cutoff, before the open. IBKR gets no session date with OPG, so wait (R26).
    store, w, ex = _setup(tmp_path, monkeypatch, now=PAST_CUTOFF, fills=[_buy("TMF", 105)])
    _row(store, "TMF", 105)
    store.save_holdings_snapshot(_snap(PAST_CUTOFF, [("TMF", 105)]))

    assert w.send_backfill_closes_once() == []
    _nothing_written(store, ex)


@pytest.mark.parametrize(
    ("now", "target"),
    [
        (dt.datetime(2026, 12, 16, 21, 30, tzinfo=UTC), "2026-12-17"),  # Wed after the close -> Thu
        (dt.datetime(2026, 12, 18, 21, 30, tzinfo=UTC), "2026-12-21"),  # Fri after the close -> Mon
        (dt.datetime(2026, 12, 24, 21, 30, tzinfo=UTC), "2026-12-28"),  # Thu 12-24 (early close), Fri 12-25 closed
        (dt.datetime(2026, 12, 19, 15, 0, tzinfo=UTC), "2026-12-21"),  # Saturday -> Mon
    ],
    ids=["after-close", "friday", "before-holiday", "weekend"],
)
def test_close_after_the_close_targets_next_session(tmp_path, monkeypatch, now, target):
    assert not worker.calendar.is_trading_day(dt.date(2026, 12, 25))
    store, w, ex = _setup(tmp_path, monkeypatch, now=now, fills=[_buy("TMF", 105)])
    _row(store, "TMF", 105)
    store.save_holdings_snapshot(_snap(now, [("TMF", 105)]))

    out = w.send_backfill_closes_once()

    assert [c["target_session_date"] for c in ex.calls] == [target]
    assert out[0]["session"] == target
    with store._lock:
        expires = store._conn.execute("SELECT expires_utc FROM risk_checks").fetchone()[0]
    assert expires == worker.calendar.moo_cutoff_utc(dt.date.fromisoformat(target), 5).isoformat(timespec="seconds")


def test_close_waits_when_the_lock_wait_crosses_the_cutoff(tmp_path, monkeypatch):
    times = iter([BEFORE_CUTOFF, PAST_CUTOFF])
    store, w, ex = _setup(tmp_path, monkeypatch, fills=[_buy("TMF", 105)])
    w.clock = lambda: next(times, PAST_CUTOFF)
    _row(store, "TMF", 105)
    store.save_holdings_snapshot(_snap(PAST_CUTOFF, [("TMF", 105)]))

    assert w.send_backfill_closes_once() == []
    _nothing_written(store, ex)


def test_close_before_cutoff_targets_same_day_open(tmp_path, monkeypatch):
    store, w, ex = _setup(tmp_path, monkeypatch, now=BEFORE_CUTOFF, fills=[_buy("TMF", 105)])
    _row(store, "TMF", 105)
    store.save_holdings_snapshot(_snap(BEFORE_CUTOFF, [("TMF", 105)]))

    w.send_backfill_closes_once()

    assert [c["target_session_date"] for c in ex.calls] == ["2026-12-16"]


def test_close_waits_during_regular_hours(tmp_path, monkeypatch):
    store, w, ex = _setup(tmp_path, monkeypatch, now=IN_RTH, fills=[_buy("TMF", 105)])
    _row(store, "TMF", 105)
    store.save_holdings_snapshot(_snap(IN_RTH, [("TMF", 105)]))

    assert w.send_backfill_closes_once() == []
    _nothing_written(store, ex)


@pytest.mark.parametrize(
    "cfg",
    [
        _cfg(enabled=False),
        _cfg(port=7497),
        _cfg(mode="live"),
        _cfg(account="U1234567"),
        _cfg(account=""),
    ],
    ids=["flag-off", "not-paper-port", "mode-live", "not-du-account", "no-account"],
)
def test_close_disabled_outside_testing_mode(tmp_path, monkeypatch, cfg):
    store, w, ex = _setup(tmp_path, monkeypatch, cfg=cfg, fills=[_buy("TMF", 105)])
    _row(store, "TMF", 105)
    store.save_holdings_snapshot(_snap(AFTER_CLOSE, [("TMF", 105)]))

    assert w.send_backfill_closes_once() == []
    _nothing_written(store, ex)


def test_close_disabled_when_backfill_section_missing(tmp_path, monkeypatch):
    cfg = _cfg()
    del cfg["downtime_backfill"]
    store, w, ex = _setup(tmp_path, monkeypatch, cfg=cfg, fills=[_buy("TMF", 105)])
    _row(store, "TMF", 105)
    store.save_holdings_snapshot(_snap(AFTER_CLOSE, [("TMF", 105)]))

    assert w.send_backfill_closes_once() == []
    _nothing_written(store, ex)


def test_close_not_sent_in_log_only(tmp_path, monkeypatch):
    store, w, ex = _setup(tmp_path, monkeypatch, cfg=_cfg(mode="log_only"), fills=[_buy("TMF", 105)])
    _row(store, "TMF", 105)
    store.save_holdings_snapshot(_snap(AFTER_CLOSE, [("TMF", 105)]))

    assert w.send_backfill_closes_once() == []
    _nothing_written(store, ex)


def test_close_not_sent_with_no_submit(tmp_path, monkeypatch):
    # never armed: a worker not started by run_forever(no_submit=False) sends nothing
    store, w, ex = _setup(tmp_path, monkeypatch, fills=[_buy("TMF", 105)], armed=False)
    _row(store, "TMF", 105)
    store.save_holdings_snapshot(_snap(AFTER_CLOSE, [("TMF", 105)]))
    assert w.send_backfill_closes_once() == []
    _nothing_written(store, ex)

    # run_forever(no_submit=True) keeps it disarmed
    for name in (
        "refresh_daily_prices_once",
        "poll_news_once",
        "poll_sec_edgar_once",
        "poll_finnhub_once",
        "poll_macro_once",
        "scan_kline_alerts_once",
        "scan_mtf_setups_once",
        "scan_kline_watches_once",
        "process_pending_events",
        "reconcile_once",
    ):
        monkeypatch.setattr(w, name, lambda *a, **k: {})
    monkeypatch.setattr(worker.exits, "check_position_exits", lambda **_k: [])
    w.run_forever(once=True, no_submit=True)
    _nothing_written(store, ex)


def test_run_forever_arms_close_only_without_no_submit(tmp_path, monkeypatch):
    store, w, ex = _setup(tmp_path, monkeypatch, fills=[_buy("TMF", 105)], armed=False)
    _row(store, "TMF", 105)
    store.save_holdings_snapshot(_snap(AFTER_CLOSE, [("TMF", 105)]))
    for name in (
        "refresh_daily_prices_once",
        "poll_news_once",
        "poll_sec_edgar_once",
        "poll_finnhub_once",
        "poll_macro_once",
        "scan_kline_alerts_once",
        "scan_mtf_setups_once",
        "scan_kline_watches_once",
        "process_pending_events",
        "reconcile_once",
    ):
        monkeypatch.setattr(w, name, lambda *a, **k: {})
    monkeypatch.setattr(worker.exits, "check_position_exits", lambda **_k: [])

    w.run_forever(once=True, no_submit=False)

    assert [c["quantity"] for c in ex.calls] == [105]


@pytest.mark.parametrize(
    "snap_kw",
    [{"readonly": True}, {"status": "DISCONNECTED"}, {"age_s": 121}, {"source": "unavailable"}, {"age_s": -5}],
    ids=["readonly", "disconnected", "stale", "not-ibkr", "future-dated"],
)
def test_close_not_sent_on_readonly_snapshot(tmp_path, monkeypatch, snap_kw):
    store, w, ex = _setup(tmp_path, monkeypatch, fills=[_buy("TMF", 105)])
    _row(store, "TMF", 105)
    store.save_holdings_snapshot(_snap(AFTER_CLOSE, [("TMF", 105)], **snap_kw))

    assert w.send_backfill_closes_once() == []
    _nothing_written(store, ex)


def test_close_not_sent_without_snapshot(tmp_path, monkeypatch):
    store, w, ex = _setup(tmp_path, monkeypatch, fills=[_buy("TMF", 105)])
    _row(store, "TMF", 105)

    assert w.send_backfill_closes_once() == []
    _nothing_written(store, ex)


def test_close_not_sent_when_a_fill_time_is_unreadable(tmp_path, monkeypatch):
    bad = _buy("TMF", 5, fid="b2") | {"fill_utc": "not-a-time"}
    store, w, ex = _setup(tmp_path, monkeypatch, fills=[_buy("TMF", 105), bad])
    _row(store, "TMF", 105)
    store.save_holdings_snapshot(_snap(AFTER_CLOSE, [("TMF", 105)]))

    assert w.send_backfill_closes_once() == []
    _nothing_written(store, ex)


def test_close_skips_row_without_research_id_and_excluded_symbol(tmp_path, monkeypatch):
    store, w, ex = _setup(tmp_path, monkeypatch, fills=[_buy("TMF", 105), _buy("QQQ", 10, fid="b2")])
    _row(store, "TMF", 105, research_id=None)
    _row(store, "QQQ", 10, research_id="res_bf_2")
    store.save_holdings_snapshot(_snap(AFTER_CLOSE, [("TMF", 105), ("QQQ", 10)]))

    assert w.send_backfill_closes_once() == []
    _nothing_written(store, ex)


def test_two_rows_same_symbol_never_exceed_held(tmp_path, monkeypatch):
    broker_sell = {"symbol": "TMF", "action": "SELL", "quantity": "20", "order_ref": "manual"}
    store, w, ex = _setup(tmp_path, monkeypatch, fills=[_buy("TMF", 120)])
    _row(store, "TMF", 60, research_id="res_a", ny_date="2026-12-14", fill_utc="2026-12-15T16:00:00+00:00")
    _row(store, "TMF", 60, research_id="res_b", ny_date="2026-12-15")
    store.save_holdings_snapshot(_snap(AFTER_CLOSE, [("TMF", 120)], open_orders=[broker_sell]))

    w.send_backfill_closes_once()

    assert [c["quantity"] for c in ex.calls] == [60, 40]  # second row re-reads the first row's working SELL
    assert sum(c["quantity"] for c in ex.calls) <= 120 - 20


@pytest.mark.parametrize(
    ("rows", "held"),
    [([105], 80), ([60, 60], 100)],
    ids=["one-row", "two-rows"],
)
def test_close_skipped_when_unmatched_exceeds_held(tmp_path, monkeypatch, rows, held):
    # an unrecorded manual sell: the history wants more sold than IBKR holds -> nothing sent, check by hand
    store, w, ex = _setup(tmp_path, monkeypatch, fills=[_buy("TMF", sum(rows))])
    for i, qty in enumerate(rows):
        _row(store, "TMF", qty, research_id=f"res_{i}", ny_date=f"2026-12-1{i}", fill_utc=f"2026-12-15T1{6 + i}:00:00+00:00")
    store.save_holdings_snapshot(_snap(AFTER_CLOSE, [("TMF", held)]))

    assert w.send_backfill_closes_once() == []
    _nothing_written(store, ex)


def test_check_exits_once_calls_close_and_swallows_its_errors(tmp_path, monkeypatch):
    store, w, ex = _setup(tmp_path, monkeypatch, fills=[_buy("TMF", 105)])
    _row(store, "TMF", 105)
    store.save_holdings_snapshot(_snap(AFTER_CLOSE, [("TMF", 105)]))
    monkeypatch.setattr(worker.exits, "check_position_exits", lambda **_k: [{"exit": 1}])

    assert w.check_exits_once() == [{"exit": 1}]
    assert len(ex.calls) == 1

    def boom():
        raise RuntimeError("boom")

    monkeypatch.setattr(w, "send_backfill_closes_once", boom)
    assert w.check_exits_once() == [{"exit": 1}]


def test_submit_error_keeps_ref_and_never_resends(tmp_path, monkeypatch):
    store, w, ex = _setup(tmp_path, monkeypatch, fills=[_buy("TMF", 105)])
    _row(store, "TMF", 105)
    store.save_holdings_snapshot(_snap(AFTER_CLOSE, [("TMF", 105)]))

    def broken(order_req, _store):
        ex.calls.append(dict(order_req))
        raise RuntimeError("socket closed")

    monkeypatch.setattr(ex, "submit_order", broken)
    assert w.send_backfill_closes_once() == []
    w.send_backfill_closes_once()

    assert len(ex.calls) == 1
    row = store.list_downtime_exits()[0]
    assert row["close_order_ref"] == "desk:res_bf_1:TMF:SELL" and row["close_status"] == "BLOCKED"
    assert store.get_order("desk:res_bf_1:TMF:SELL")["status"] == "BLOCKED"
    # the unsent close no longer reserves the shares: a live SELL of the symbol is still approved
    live = store.reserve_and_create_order(
        risk_row={
            "risk_id": "risk_live",
            "research_id": "r12",
            "event_id": "ev12",
            "intent_key": "ev12:TMF:SELL",
            "symbol": "TMF",
            "action": "SELL",
            "execution_policy": "INTRADAY_LMT",
            "checked_utc": AFTER_CLOSE,
            "reasons": [],
        },
        intent_key="ev12:TMF:SELL",
        order_ref="desk:r12:TMF:SELL",
        account_masked="DU****567",
        port=4002,
        symbol="TMF",
        action="SELL",
        order_type="LMT",
        tif="DAY",
        sizing_price=Decimal("10"),
        decision_ref_price=None,
        limit_price=Decimal("10"),
        nlv=Decimal("100000"),
        available_funds=Decimal("50000"),
        held_qty=Decimal("105"),
        broker_open_orders=[],
        requested_size_pct=Decimal("0"),
        proposed_qty=None,
        max_symbol_pct=25,
        max_total_buy_pct=100,
        now_utc=AFTER_CLOSE,
        cancel_after_utc=None,
        target_session_date=None,
    )
    assert live["approved"] and live["order"]["quantity"] == 105


def test_close_status_follows_the_order(tmp_path, monkeypatch):
    store, w, ex = _setup(tmp_path, monkeypatch, fills=[_buy("TMF", 105)])
    _row(store, "TMF", 105)
    store.save_holdings_snapshot(_snap(AFTER_CLOSE, [("TMF", 105)]))
    w.send_backfill_closes_once()
    store.update_order_state("desk:res_bf_1:TMF:SELL", status="CANCELLED", completed_utc=AFTER_CLOSE)

    assert w.send_backfill_closes_once() == []

    assert store.list_downtime_exits()[0]["close_status"] == "CANCELLED"
    assert len(ex.calls) == 1  # a cancelled close is never re-sent


def test_close_submits_under_exec_lock(tmp_path, monkeypatch):
    store, w, ex = _setup(tmp_path, monkeypatch, fills=[_buy("TMF", 105)])
    _row(store, "TMF", 105)
    store.save_holdings_snapshot(_snap(AFTER_CLOSE, [("TMF", 105)]))
    seen: list[bool] = []
    real_submit = ex.submit_order

    def probing(order_req, st):
        def probe():
            got = w._exec_lock.acquire(blocking=False)
            if got:
                w._exec_lock.release()
            seen.append(got)

        t = threading.Thread(target=probe)
        t.start()
        t.join()
        return real_submit(order_req, st)

    monkeypatch.setattr(ex, "submit_order", probing)
    w.send_backfill_closes_once()

    assert seen == [False]
