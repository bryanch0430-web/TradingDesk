"""§5.13 / R32: in testing (paper) mode the live worker sells real shares a simulated outage exit already counted as
sold: at once with a marketable LMT DAY during regular hours, else MKT/OPG for the next session (waiting from the MOO
cutoff to the open). Offline: DeskStore on tmp_path, a fake executor that records calls, a fake quote, injected clock."""

from __future__ import annotations

import datetime as dt
import json
import sqlite3
import threading
from decimal import Decimal

import pytest

from event_desk import ibkr, risk, settings, worker
from event_desk import store as store_mod
from event_desk.market_data import MarketDataService, Quote

UTC = dt.timezone.utc
AFTER_CLOSE = dt.datetime(2026, 12, 16, 22, 0, tzinfo=UTC)  # Wed 17:00 New York, next session 12-17
PAST_CUTOFF = dt.datetime(2026, 12, 16, 14, 27, tzinfo=UTC)  # 09:27 New York, past the 09:25 cutoff for 12-16
BEFORE_CUTOFF = dt.datetime(2026, 12, 16, 14, 20, tzinfo=UTC)  # 09:20 New York, before the 12-16 cutoff
IN_RTH = dt.datetime(2026, 12, 16, 16, 0, tzinfo=UTC)  # 11:00 New York
AT_OPEN = dt.datetime(2026, 12, 16, 14, 30, 5, tzinfo=UTC)  # 09:30:05 New York
NEAR_CLOSE = dt.datetime(2026, 12, 16, 20, 50, tzinfo=UTC)  # 15:50 New York, before the last 5 minutes
LAST_MINUTES = dt.datetime(2026, 12, 16, 20, 56, tzinfo=UTC)  # 15:56 New York: close - 4 min
JUST_CLOSED = dt.datetime(2026, 12, 16, 21, 1, tzinfo=UTC)  # 16:01 New York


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


def _quote(now, *, bid="40.00", ask="40.02", age_s=2, available=True, delayed=False, sym="TMF"):
    return Quote(
        symbol=sym,
        bid=Decimal(bid) if bid is not None else None,
        ask=Decimal(ask) if ask is not None else None,
        last=None,
        quote_utc=now - dt.timedelta(seconds=age_s),
        source="ibkr_paper",
        is_delayed=delayed,
        available=available,
        unavailable_reason="" if available else "no quote",
    )


class _Asked(list):
    """The symbols get_quote was asked for; set `.quote` to change what the next pass gets."""

    quote: object = None


def _quotes(monkeypatch, w, quote) -> _Asked:
    """Make w.market_data.get_quote return `quote` (a Quote, or an exception to raise)."""
    asked = _Asked()
    asked.quote = quote

    def get_quote(symbol, now_utc, is_replay=False):
        asked.append(symbol)
        if isinstance(asked.quote, BaseException):
            raise asked.quote
        return asked.quote

    monkeypatch.setattr(w.market_data, "get_quote", get_quote)
    return asked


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


def test_close_waits_between_cutoff_and_open(tmp_path, monkeypatch):
    # 09:27 New York: past today's cutoff, before the open. IBKR gets no session date with OPG and the regular
    # session has not opened, so wait (R26, R32); at 09:30 the regular-hours branch applies.
    store, w, ex = _setup(tmp_path, monkeypatch, now=PAST_CUTOFF, fills=[_buy("TMF", 105)])
    _row(store, "TMF", 105)
    store.save_holdings_snapshot(_snap(PAST_CUTOFF, [("TMF", 105)]))
    asked = _quotes(monkeypatch, w, _quote(PAST_CUTOFF))

    assert w.send_backfill_closes_once() == []
    _nothing_written(store, ex)
    assert asked == []  # no quote is even fetched while waiting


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
    _row(store, "TMF", 105, fill_utc=(now - dt.timedelta(days=1)).isoformat())  # young: no 5-session hold-back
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


def test_close_status_follows_the_order(tmp_path, monkeypatch):
    store, w, ex = _setup(tmp_path, monkeypatch, fills=[_buy("TMF", 105)])
    _row(store, "TMF", 105)
    store.save_holdings_snapshot(_snap(AFTER_CLOSE, [("TMF", 105)]))
    w.send_backfill_closes_once()
    store.update_order_state("desk:res_bf_1:TMF:SELL", status="BLOCKED", completed_utc=AFTER_CLOSE)

    assert w.send_backfill_closes_once() == []

    assert store.list_downtime_exits()[0]["close_status"] == "BLOCKED"
    assert len(ex.calls) == 1  # a BLOCKED close is never re-sent (only CANCELLED / EXPIRED / REJECTED unfilled retry)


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


REF = "desk:res_bf_1:TMF:SELL"


def _desk_sell(store, sym, held, *, now=AFTER_CLOSE, ref=None, intent=None, qty=None, order_type="MKT", tif="OPG"):
    """A desk SELL through the same reservation as the live path (proposed_qty None: everything not reserved)."""
    ref = ref or f"desk:rL:{sym}:SELL"
    intent = intent or f"evL:{sym}:SELL"
    return store.reserve_and_create_order(
        risk_row={
            "risk_id": store_mod.new_id("risk"),
            "research_id": "rL",
            "event_id": "evL",
            "intent_key": intent,
            "symbol": sym,
            "action": "SELL",
            "execution_policy": "NEXT_SESSION_MOO",
            "checked_utc": now,
            "reasons": [],
        },
        intent_key=intent,
        order_ref=ref,
        account_masked="DU****567",
        port=4002,
        symbol=sym,
        action="SELL",
        order_type=order_type,
        tif=tif,
        sizing_price=Decimal("10"),
        decision_ref_price=None,
        limit_price=Decimal("10") if order_type == "LMT" else None,
        nlv=Decimal("100000"),
        available_funds=Decimal("50000"),
        held_qty=Decimal(held),
        broker_open_orders=[],
        requested_size_pct=Decimal("0"),
        proposed_qty=qty,
        max_symbol_pct=25,
        max_total_buy_pct=100,
        now_utc=now,
        cancel_after_utc=None,
        target_session_date="2026-12-17",
    )


class _NoBrokerIB:
    """Reconcile fake: IBKR has neither an open order nor a fill for any ref (no network)."""

    def connect(self, host, port, clientId, readonly, timeout):
        pass

    def managedAccounts(self):
        return ["DU1234567"]

    def reqAllOpenOrders(self):
        pass

    def openTrades(self):
        return []

    def fills(self):
        return []

    def sleep(self, s):
        pass

    def disconnect(self):
        pass


def _reconcile_nothing_at_broker(store, tmp_path, now):
    ex = ibkr.PaperExecutor(
        expected_account="DU1234567", ib_factory=_NoBrokerIB, clock=lambda: now, kill_switch_path=tmp_path / "STOP_ORDERS"
    )
    return ex.reconcile_orders(store)


def _restart_at(w, store, later, held=105):
    """The worker comes back at `later` with a fresh CONNECTED snapshot."""
    w.clock = lambda: later
    store.save_holdings_snapshot(_snap(later, [("TMF", held)]))


def _db_locked(*_a, **_k):
    raise sqlite3.OperationalError("database is locked")


def test_interrupt_before_place_is_reconciled_and_frees_the_shares(tmp_path, monkeypatch):
    # Ctrl-C while submit_order connects (before placeOrder): KeyboardInterrupt is not an Exception
    store, w, ex = _setup(tmp_path, monkeypatch, fills=[_buy("TMF", 105)])
    _row(store, "TMF", 105)
    store.save_holdings_snapshot(_snap(AFTER_CLOSE, [("TMF", 105)]))

    def interrupted(order_req, _store):
        raise KeyboardInterrupt

    monkeypatch.setattr(ex, "submit_order", interrupted)
    with pytest.raises(KeyboardInterrupt):
        w.send_backfill_closes_once()
    monkeypatch.setattr(ex, "submit_order", FakeExecutor.submit_order.__get__(ex))

    later = AFTER_CLOSE + dt.timedelta(minutes=2)
    _restart_at(w, store, later)
    assert w.send_backfill_closes_once() == []
    assert ex.calls == []  # never sent, never re-sent
    assert store.get_order(REF)["status"] == "PENDING_RECONCILE"
    assert store.list_downtime_exits()[0]["close_status"] == "PENDING_RECONCILE"
    assert not _desk_sell(store, "TMF", 105, now=later)["approved"]  # still reserved until IBKR is checked

    _reconcile_nothing_at_broker(store, tmp_path, later)
    assert store.get_order(REF)["status"] == "RECONCILE_NOT_FOUND"
    live = _desk_sell(store, "TMF", 105, now=later)
    assert live["approved"] and live["order"]["quantity"] == 105
    w.send_backfill_closes_once()
    assert ex.calls == []
    assert store.list_downtime_exits()[0]["close_status"] == "RECONCILE_NOT_FOUND"


def test_pending_send_left_by_a_hard_kill_moves_to_reconcile_after_the_grace(tmp_path, monkeypatch):
    # the process dies inside submit_order before placeOrder and nothing more is written: the order stays PENDING_SEND
    store, w, ex = _setup(tmp_path, monkeypatch, fills=[_buy("TMF", 105)])
    _row(store, "TMF", 105)
    store.save_holdings_snapshot(_snap(AFTER_CLOSE, [("TMF", 105)]))
    real_update = store.update_order_state

    def killed(order_req, _store):
        monkeypatch.setattr(store, "update_order_state", _db_locked)
        raise KeyboardInterrupt

    monkeypatch.setattr(ex, "submit_order", killed)
    with pytest.raises(KeyboardInterrupt):  # a failed status write never swallows the interrupt
        w.send_backfill_closes_once()
    monkeypatch.setattr(store, "update_order_state", real_update)
    monkeypatch.setattr(ex, "submit_order", FakeExecutor.submit_order.__get__(ex))
    assert store.get_order(REF)["status"] == "PENDING_SEND"

    _restart_at(w, store, AFTER_CLOSE + dt.timedelta(seconds=30))  # inside the grace: left alone
    assert w.send_backfill_closes_once() == []
    assert store.get_order(REF)["status"] == "PENDING_SEND"

    later = AFTER_CLOSE + dt.timedelta(minutes=2)
    _restart_at(w, store, later)
    assert w.send_backfill_closes_once() == []
    assert store.get_order(REF)["status"] == "PENDING_RECONCILE"
    assert store.list_downtime_exits()[0]["close_status"] == "PENDING_RECONCILE"
    _reconcile_nothing_at_broker(store, tmp_path, later)
    assert _desk_sell(store, "TMF", 105, now=later)["approved"]
    assert ex.calls == []


@pytest.mark.parametrize(
    "switch_off",
    [lambda w: setattr(w, "cfg", _cfg(enabled=False)), lambda w: setattr(w, "_no_submit", True)],
    ids=["backfill-disabled", "no-submit"],
)
def test_stuck_close_recovered_even_when_sending_is_off(tmp_path, monkeypatch, switch_off):
    # the operator restarts with the backfill switched off after an incident: the stuck close must still move on
    store, w, ex = _setup(tmp_path, monkeypatch, fills=[_buy("TMF", 105)])
    _row(store, "TMF", 105)
    store.save_holdings_snapshot(_snap(AFTER_CLOSE, [("TMF", 105)]))
    real_update = store.update_order_state

    def killed(order_req, _store):
        monkeypatch.setattr(store, "update_order_state", _db_locked)
        raise KeyboardInterrupt

    monkeypatch.setattr(ex, "submit_order", killed)
    with pytest.raises(KeyboardInterrupt):
        w.send_backfill_closes_once()
    monkeypatch.setattr(store, "update_order_state", real_update)
    assert store.get_order(REF)["status"] == "PENDING_SEND"

    switch_off(w)
    later = AFTER_CLOSE + dt.timedelta(minutes=2)
    _restart_at(w, store, later)
    assert w.send_backfill_closes_once() == []
    assert store.get_order(REF)["status"] == "PENDING_RECONCILE"
    _reconcile_nothing_at_broker(store, tmp_path, later)
    assert store.get_order(REF)["status"] == "RECONCILE_NOT_FOUND"
    assert _desk_sell(store, "TMF", 105, now=later)["approved"]
    assert ex.calls == []


def test_row_write_failure_before_submit_sends_nothing_and_frees_the_shares(tmp_path, monkeypatch):
    store, w, ex = _setup(tmp_path, monkeypatch, fills=[_buy("TMF", 105)])
    _row(store, "TMF", 105)
    store.save_holdings_snapshot(_snap(AFTER_CLOSE, [("TMF", 105)]))
    real_row_update = store.update_downtime_exit
    state = {"n": 0}

    def flaky(row_id, **fields):
        if "close_order_ref" in fields and state["n"] == 0:
            state["n"] += 1
            _db_locked()
        return real_row_update(row_id, **fields)

    monkeypatch.setattr(store, "update_downtime_exit", flaky)
    assert w.send_backfill_closes_once() == []
    assert ex.calls == []
    assert store.get_order(REF)["status"] == "BLOCKED"  # provably never reached the broker
    assert w.send_backfill_closes_once() == []  # the next pass adopts it onto the row, never sends
    row = store.list_downtime_exits()[0]
    assert row["close_order_ref"] == REF and row["close_status"] == "BLOCKED"
    assert ex.calls == []
    assert _desk_sell(store, "TMF", 105)["approved"]


def test_adopted_pending_send_moves_to_reconcile_after_the_grace(tmp_path, monkeypatch):
    # the row write and the BLOCKED write both fail: the order is PENDING_SEND and the row has no ref
    store, w, ex = _setup(tmp_path, monkeypatch, fills=[_buy("TMF", 105)])
    _row(store, "TMF", 105)
    store.save_holdings_snapshot(_snap(AFTER_CLOSE, [("TMF", 105)]))
    real_row_update, real_order_update = store.update_downtime_exit, store.update_order_state
    monkeypatch.setattr(store, "update_downtime_exit", _db_locked)
    monkeypatch.setattr(store, "update_order_state", _db_locked)
    assert w.send_backfill_closes_once() == []
    monkeypatch.setattr(store, "update_downtime_exit", real_row_update)
    monkeypatch.setattr(store, "update_order_state", real_order_update)
    assert ex.calls == []
    assert store.get_order(REF)["status"] == "PENDING_SEND"
    assert store.list_downtime_exits()[0]["close_order_ref"] is None

    later = AFTER_CLOSE + dt.timedelta(minutes=2)
    _restart_at(w, store, later)
    assert w.send_backfill_closes_once() == []
    row = store.list_downtime_exits()[0]
    assert row["close_order_ref"] == REF and row["close_status"] == "PENDING_RECONCILE"
    assert store.get_order(REF)["status"] == "PENDING_RECONCILE"
    _reconcile_nothing_at_broker(store, tmp_path, later)
    assert _desk_sell(store, "TMF", 105, now=later)["approved"]
    assert ex.calls == []


def test_recovery_leaves_a_live_order_with_the_same_ref_alone(tmp_path, monkeypatch):
    store, w, ex = _setup(tmp_path, monkeypatch, fills=[_buy("TMF", 105)])
    _row(store, "TMF", 105)
    store.save_holdings_snapshot(_snap(AFTER_CLOSE, [("TMF", 105)]))
    _desk_sell(store, "TMF", 105, ref=REF, intent="ev_live:TMF:SELL", qty=5)  # a live order already owns the ref
    later = AFTER_CLOSE + dt.timedelta(minutes=2)
    _restart_at(w, store, later)
    assert w.send_backfill_closes_once() == []
    assert store.get_order(REF)["status"] == "PENDING_SEND"  # not ours: never moved
    assert ex.calls == []


def test_submit_raising_after_place_keeps_the_shares_reserved(tmp_path, monkeypatch):
    # ibkr.py re-raises when its own PENDING_RECONCILE write fails after placeOrder: the OPG order is live at IBKR
    store, w, ex = _setup(tmp_path, monkeypatch, fills=[_buy("TMF", 105)])
    _row(store, "TMF", 105)
    store.save_holdings_snapshot(_snap(AFTER_CLOSE, [("TMF", 105)]))

    def placed_then_raised(order_req, _store):
        ex.calls.append(dict(order_req))
        _db_locked()

    monkeypatch.setattr(ex, "submit_order", placed_then_raised)
    assert w.send_backfill_closes_once() == []
    w.send_backfill_closes_once()

    assert len(ex.calls) == 1  # never re-sent
    row = store.list_downtime_exits()[0]
    assert row["close_order_ref"] == REF and row["close_status"] == "PENDING_RECONCILE"
    assert store.get_order(REF)["status"] == "PENDING_RECONCILE"  # reconcile settles it, not BLOCKED
    live = _desk_sell(store, "TMF", 105, order_type="LMT", tif="DAY")
    assert not live["approved"]  # the shares stay reserved: no second SELL of the same shares


def test_executor_blocked_without_raising_stays_blocked(tmp_path, monkeypatch):
    store, w, ex = _setup(tmp_path, monkeypatch, fills=[_buy("TMF", 105)])
    _row(store, "TMF", 105)
    store.save_holdings_snapshot(_snap(AFTER_CLOSE, [("TMF", 105)]))

    def blocked(order_req, st):
        ex.calls.append(dict(order_req))
        st.update_order_state(order_req["order_ref"], status="BLOCKED", completed_utc=AFTER_CLOSE, messages=["no gateway"])
        return st.get_order(order_req["order_ref"])

    monkeypatch.setattr(ex, "submit_order", blocked)
    w.send_backfill_closes_once()
    _restart_at(w, store, AFTER_CLOSE + dt.timedelta(minutes=5))
    w.send_backfill_closes_once()

    assert len(ex.calls) == 1
    assert store.get_order(REF)["status"] == "BLOCKED"
    assert store.list_downtime_exits()[0]["close_status"] == "BLOCKED"
    live = _desk_sell(store, "TMF", 105, now=AFTER_CLOSE + dt.timedelta(minutes=5))
    assert live["approved"] and live["order"]["quantity"] == 105


def test_close_held_back_after_a_later_desk_buy(tmp_path, monkeypatch):
    # simulated exit of 100 at 12-15 20:50; the user sold the real 100 by hand in TWS (no desk fill row);
    # 12-16 the live AI bought 100 again (desk BUY fill): IBKR holds 100 of the NEW trade -> nothing sent
    new_buy = dict(_buy("TMF", 100, fid="b2"), order_ref="desk:r5:TMF:BUY", research_id="r5", fill_utc="2026-12-16T15:00:00+00:00")
    store, w, ex = _setup(tmp_path, monkeypatch, fills=[_buy("TMF", 100), new_buy])
    _row(store, "TMF", 100)
    store.save_holdings_snapshot(_snap(AFTER_CLOSE, [("TMF", 100)]))

    assert w.send_backfill_closes_once() == []
    _nothing_written(store, ex)


@pytest.mark.parametrize(
    ("fill_utc", "sent"),
    [("2026-12-09T20:50:00+00:00", True), ("2026-12-08T20:50:00+00:00", False)],
    ids=["5-sessions-old", "6-sessions-old"],
)
def test_close_held_back_when_the_row_is_older_than_five_sessions(tmp_path, monkeypatch, fill_utc, sent):
    old_buy = dict(_buy("TMF", 105), fill_utc="2026-12-01T15:00:00+00:00")
    store, w, ex = _setup(tmp_path, monkeypatch, fills=[old_buy])
    _row(store, "TMF", 105, fill_utc=fill_utc)
    store.save_holdings_snapshot(_snap(AFTER_CLOSE, [("TMF", 105)]))

    w.send_backfill_closes_once()

    if sent:
        assert [c["quantity"] for c in ex.calls] == [105]
    else:
        _nothing_written(store, ex)


def test_working_sell_at_gap_start_not_matched_as_late_sell(tmp_path, monkeypatch):
    # held 100 at gap start with a desk SELL of 40 working; the simulation sold the other 60; the 40 filled later
    gap_start = dt.datetime(2026, 12, 15, 18, 10, 53, tzinfo=UTC)
    working_ref = "desk:r12:TMF:SELL"
    late_fill = {
        "fill_id": "s1",
        "order_ref": working_ref,
        "research_id": "r12",
        "symbol": "TMF",
        "action": "SELL",
        "filled_qty": 40,
        "fill_price": "41",
        "fill_utc": "2026-12-16T14:31:00+00:00",
        "commission": None,
    }
    store, w, ex = _setup(tmp_path, monkeypatch, fills=[_buy("TMF", 100), late_fill])
    store.upsert_outage(
        {"outage_id": "out_1", "gap_start_utc": gap_start, "gap_end_utc": "2026-12-16T04:54:07+00:00", "status": "DONE"}
    )
    made = _desk_sell(
        store, "TMF", 100, now=gap_start - dt.timedelta(hours=1), ref=working_ref, intent="ev12:TMF:SELL", qty=40,
        order_type="LMT", tif="DAY",
    )
    assert made["approved"]
    store.update_order_state(working_ref, status="FILLED", filled_qty=40, remaining_qty=0)
    _row(store, "TMF", 60)
    store.save_holdings_snapshot(_snap(AFTER_CLOSE, [("TMF", 60)]))

    w.send_backfill_closes_once()

    assert [c["quantity"] for c in ex.calls] == [60]  # not 20: the working SELL was never part of the simulated 60


def test_close_pass_capped_at_max_orders_per_run(tmp_path, monkeypatch):
    syms = [f"ZZ{c}" for c in "ABCDEFGHIJ"]
    store, w, ex = _setup(tmp_path, monkeypatch, fills=[_buy(s, 10, fid=f"b_{s}") for s in syms])
    for s in syms:
        _row(store, s, 10, research_id=f"res_{s}")
    store.save_holdings_snapshot(_snap(AFTER_CLOSE, [(s, 10) for s in syms]))

    w.send_backfill_closes_once()
    assert ibkr.MAX_ORDERS_PER_RUN == 8
    assert len(ex.calls) == 8 and len(store.list_orders()) == 8
    w.send_backfill_closes_once()  # the next pass sends the rest
    assert len(ex.calls) == 10


def test_close_cap_counts_created_orders_not_successful_sends(tmp_path, monkeypatch):
    syms = [f"ZZ{c}" for c in "ABCDEFGHIJ"]
    store, w, ex = _setup(tmp_path, monkeypatch, fills=[_buy(s, 10, fid=f"b_{s}") for s in syms])
    for s in syms:
        _row(store, s, 10, research_id=f"res_{s}")
    store.save_holdings_snapshot(_snap(AFTER_CLOSE, [(s, 10) for s in syms]))

    def broken(order_req, _store):
        ex.calls.append(dict(order_req))
        raise RuntimeError("socket closed")

    monkeypatch.setattr(ex, "submit_order", broken)
    w.send_backfill_closes_once()
    assert len(ex.calls) == 8 and len(store.list_orders()) == 8


# ---- R32: regular hours sell at once with a marketable LMT DAY, as the desk's INTRADAY_LMT exit path ----


def _risk_rows(store) -> list[dict]:
    with store._lock:
        return [dict(r) for r in store._conn.execute("SELECT * FROM risk_checks ORDER BY checked_utc, rowid").fetchall()]


def test_close_in_regular_hours_sends_marketable_limit_at_once(tmp_path, monkeypatch):
    store, w, ex = _setup(tmp_path, monkeypatch, now=IN_RTH, fills=[_buy("TMF", 105)])
    row_id = _row(store, "TMF", 105)
    store.save_holdings_snapshot(_snap(IN_RTH, [("TMF", 105)]))
    _quotes(monkeypatch, w, _quote(IN_RTH))

    out = w.send_backfill_closes_once()

    limit = risk._limit_price("SELL", Decimal("40.00"), Decimal("40.02"), 25)
    assert limit == Decimal("39.90")
    assert len(ex.calls) == 1
    req = ex.calls[0]
    assert (req["order_ref"], req["intent_key"]) == (REF, f"backfill_close:{row_id}")
    assert (req["symbol"], req["action"], req["order_type"], req["tif"], req["quantity"]) == ("TMF", "SELL", "LMT", "DAY", 105)
    assert Decimal(req["limit_price"]) == limit
    assert req["target_session_date"] is None  # as risk.py's INTRADAY_LMT orders
    assert req["cancel_after_utc"] == (IN_RTH + dt.timedelta(seconds=90)).isoformat(timespec="seconds")
    assert out == [{"row_id": row_id, "symbol": "TMF", "order_ref": REF, "quantity": 105, "session": "2026-12-16", "status": "SUBMITTED"}]
    (rk,) = _risk_rows(store)
    assert rk["decision_status"] == "APPROVED" and "BACKFILL_CLOSE" in rk["reasons_json"]
    assert rk["execution_policy"] == "INTRADAY_LMT" and rk["planned_qty"] == 105
    assert Decimal(rk["limit_price"]) == limit and Decimal(rk["ref_price"]) == Decimal("40.00")
    snap_q = json.loads(rk["quote_snapshot_json"])
    assert (snap_q["symbol"], snap_q["bid"], snap_q["ask"]) == ("TMF", "40.00", "40.02")
    row = store.list_downtime_exits()[0]
    assert row["close_order_ref"] == REF and row["close_status"] == "SUBMITTED"


def test_close_in_regular_hours_uses_the_intraday_config_keys(tmp_path, monkeypatch):
    cfg = _cfg()
    cfg["intraday"] = {"limit_slippage_bps": 50, "max_spread_bps": 10, "max_quote_age_seconds": 5, "cancel_after_seconds": 30}
    store, w, ex = _setup(tmp_path, monkeypatch, now=IN_RTH, cfg=cfg, fills=[_buy("TMF", 105)])
    _row(store, "TMF", 105)
    store.save_holdings_snapshot(_snap(IN_RTH, [("TMF", 105)]))
    q = _quotes(monkeypatch, w, _quote(IN_RTH, age_s=6))  # older than the configured 5 s

    assert w.send_backfill_closes_once() == []
    q.quote = _quote(IN_RTH, ask="40.03", age_s=1)  # ~7.5 bps spread: under 10
    w.send_backfill_closes_once()

    (req,) = ex.calls
    assert Decimal(req["limit_price"]) == risk._limit_price("SELL", Decimal("40.00"), Decimal("40.03"), 50) == Decimal("39.80")
    assert req["cancel_after_utc"] == (IN_RTH + dt.timedelta(seconds=30)).isoformat(timespec="seconds")


@pytest.mark.parametrize(
    "bad",
    [
        _quote(IN_RTH, available=False, bid=None, ask=None),
        _quote(IN_RTH, delayed=True),
        _quote(IN_RTH, bid=None),
        _quote(IN_RTH, age_s=20),  # default max quote age 15 s
        _quote(IN_RTH, bid="40.00", ask="40.50"),  # ~124 bps > default 50 bps
        RuntimeError("quote feed down"),
    ],
    ids=["unavailable", "delayed", "no-bid", "stale", "wide-spread", "raises"],
)
def test_close_in_regular_hours_without_a_usable_quote_waits(tmp_path, monkeypatch, caplog, bad):
    store, w, ex = _setup(tmp_path, monkeypatch, now=IN_RTH, fills=[_buy("TMF", 105)])
    _row(store, "TMF", 105)
    store.save_holdings_snapshot(_snap(IN_RTH, [("TMF", 105)]))
    q = _quotes(monkeypatch, w, bad)

    with caplog.at_level("INFO", logger=worker.logger.name):
        assert w.send_backfill_closes_once() == []
        assert w.send_backfill_closes_once() == []
    _nothing_written(store, ex)
    assert store.list_downtime_exits()[0]["close_status"] is None
    assert len(q) == 2  # asked again on the next pass
    assert sum("no usable quote" in r.getMessage() for r in caplog.records) == 1  # once per row per session

    q.quote = _quote(IN_RTH)
    out = w.send_backfill_closes_once()
    assert [c["order_type"] for c in ex.calls] == ["LMT"] and out[0]["order_ref"] == REF


def test_close_kill_switch_in_regular_hours_sends_nothing(tmp_path, monkeypatch):
    store, w, ex = _setup(tmp_path, monkeypatch, now=IN_RTH, fills=[_buy("TMF", 105)])
    _row(store, "TMF", 105)
    store.save_holdings_snapshot(_snap(IN_RTH, [("TMF", 105)]))
    q = _quotes(monkeypatch, w, _quote(IN_RTH))
    (tmp_path / "STOP_ORDERS").write_text("stop", encoding="utf-8")

    assert w.send_backfill_closes_once() == []
    _nothing_written(store, ex)
    assert q == []


@pytest.mark.parametrize(
    "now",
    [AT_OPEN, dt.datetime(2026, 12, 24, 17, 30, tzinfo=UTC)],  # 09:30:05; 12:30 on the 12-24 half day (closes 13:00)
    ids=["at-open", "half-day"],
)
def test_close_regular_hours_branch_starts_at_the_open_and_covers_half_days(tmp_path, monkeypatch, now):
    store, w, ex = _setup(tmp_path, monkeypatch, now=now, fills=[_buy("TMF", 105)])
    _row(store, "TMF", 105, fill_utc=(now - dt.timedelta(hours=20)).isoformat())
    store.save_holdings_snapshot(_snap(now, [("TMF", 105)]))
    _quotes(monkeypatch, w, _quote(now))

    out = w.send_backfill_closes_once()

    assert [(c["order_type"], c["tif"]) for c in ex.calls] == [("LMT", "DAY")]
    assert out[0]["session"] == now.astimezone(settings.NY).date().isoformat()


def test_close_after_half_day_close_is_opg(tmp_path, monkeypatch):
    now = dt.datetime(2026, 12, 24, 18, 30, tzinfo=UTC)  # 13:30 New York, after the 13:00 half-day close
    store, w, ex = _setup(tmp_path, monkeypatch, now=now, fills=[_buy("TMF", 105)])
    _row(store, "TMF", 105, fill_utc=(now - dt.timedelta(hours=20)).isoformat())
    store.save_holdings_snapshot(_snap(now, [("TMF", 105)]))
    q = _quotes(monkeypatch, w, _quote(now))

    w.send_backfill_closes_once()

    assert [(c["order_type"], c["tif"], c["target_session_date"]) for c in ex.calls] == [("MKT", "OPG", "2026-12-28")]
    assert q == []


def _clock_seq(w, *times):
    seq = list(times)

    def clock():
        return seq.pop(0) if len(seq) > 1 else seq[0]

    w.clock = clock


def test_close_lock_wait_across_the_open_sends_the_limit_not_opg(tmp_path, monkeypatch):
    store, w, ex = _setup(tmp_path, monkeypatch, fills=[_buy("TMF", 105)])
    _clock_seq(w, BEFORE_CUTOFF, BEFORE_CUTOFF, AT_OPEN)  # status sync, pre-lock plan, in-lock plan
    _row(store, "TMF", 105)
    store.save_holdings_snapshot(_snap(AT_OPEN, [("TMF", 105)]))
    _quotes(monkeypatch, w, _quote(AT_OPEN))

    w.send_backfill_closes_once()

    assert [(c["order_type"], c["tif"]) for c in ex.calls] == [("LMT", "DAY")]


def test_close_lock_wait_across_the_close_sends_opg_for_the_next_session(tmp_path, monkeypatch):
    store, w, ex = _setup(tmp_path, monkeypatch, fills=[_buy("TMF", 105)])
    _clock_seq(w, NEAR_CLOSE, NEAR_CLOSE, JUST_CLOSED)  # 15:50 -> 16:01
    _row(store, "TMF", 105)
    store.save_holdings_snapshot(_snap(JUST_CLOSED, [("TMF", 105)]))
    q = _quotes(monkeypatch, w, _quote(JUST_CLOSED))

    w.send_backfill_closes_once()

    assert [(c["order_type"], c["tif"], c["target_session_date"]) for c in ex.calls] == [("MKT", "OPG", "2026-12-17")]
    assert q == []


def test_close_lock_wait_into_the_pre_open_window_waits(tmp_path, monkeypatch):
    store, w, ex = _setup(tmp_path, monkeypatch, fills=[_buy("TMF", 105)])
    _clock_seq(w, BEFORE_CUTOFF, BEFORE_CUTOFF, PAST_CUTOFF)
    _row(store, "TMF", 105)
    store.save_holdings_snapshot(_snap(PAST_CUTOFF, [("TMF", 105)]))

    assert w.send_backfill_closes_once() == []
    _nothing_written(store, ex)


# ---- R32 item 5: an unfilled CANCELLED / EXPIRED / REJECTED close may be followed by a new one (3 attempts) ----


def _ttl_cancel(store, ref, when, *, filled=0, qty=105):
    """What ibkr reconcile writes when the desk's own cancel-after (intraday TTL) cancels a working limit."""
    cur = store.get_order(ref)
    store.update_order_state(
        ref,
        status="CANCELLED",
        completed_utc=when,
        filled_qty=filled,
        remaining_qty=qty - filled,
        messages=[*(cur.get("messages") or []), worker.BACKFILL_CLOSE_TTL_CANCEL_MSG],
    )


def _next_poll(w, store, *, after_s=60, held=105, open_orders=()):
    """Move the clock on and save a snapshot taken after the previous close ended (a retry needs one)."""
    now = w.clock() + dt.timedelta(seconds=after_s)
    w.clock = lambda: now
    store.save_holdings_snapshot(_snap(now, [("TMF", held)], open_orders=open_orders, age_s=5))
    return now



def _rejected_before_ibkr(ex):
    """A submit that ends REJECTED before placeOrder (ibkr: contract not qualified): no broker id, never sent."""

    def submit(order_req, store):
        ex.calls.append(dict(order_req))
        store.update_order_state(order_req["order_ref"], status="REJECTED", completed_utc=AFTER_CLOSE, messages=["無法驗證合約 TMF"])
        return store.get_order(order_req["order_ref"])

    return submit


def _rejected_at_ack(ex):
    """IBKR acknowledged the order and rejected it (or reported Inactive): it has a broker id and a sent time."""

    def submit(order_req, store):
        ex.calls.append(dict(order_req))
        store.update_order_state(
            order_req["order_ref"], status="REJECTED", broker_order_id=11, sent_utc=AFTER_CLOSE, broker_ack_utc=AFTER_CLOSE
        )
        return store.get_order(order_req["order_ref"])

    return submit


@pytest.mark.parametrize("dead", ["TTL_CANCELLED", "REJECTED_BEFORE_IBKR"])
def test_unfilled_dead_close_is_retried_with_a_new_intent(tmp_path, monkeypatch, dead):
    store, w, ex = _setup(tmp_path, monkeypatch, fills=[_buy("TMF", 105)])
    row_id = _row(store, "TMF", 105)
    store.save_holdings_snapshot(_snap(AFTER_CLOSE, [("TMF", 105)]))
    if dead == "TTL_CANCELLED":
        w.send_backfill_closes_once()
        _ttl_cancel(store, REF, AFTER_CLOSE)
    else:
        real = ex.submit_order
        monkeypatch.setattr(ex, "submit_order", _rejected_before_ibkr(ex))
        w.send_backfill_closes_once()
        monkeypatch.setattr(ex, "submit_order", real)
        assert store.get_order(REF)["broker_order_id"] is None and store.get_order(REF)["sent_utc"] is None
    _next_poll(w, store)

    out = w.send_backfill_closes_once()

    assert [c["order_ref"] for c in ex.calls] == [REF, f"{REF}:2"]
    assert ex.calls[1]["intent_key"] == f"backfill_close:{row_id}:2"
    assert ex.calls[1]["order_ref"].startswith("desk:")
    assert out[0]["order_ref"] == f"{REF}:2"
    row = store.list_downtime_exits()[0]
    assert row["close_order_ref"] == f"{REF}:2" and row["close_status"] == "SUBMITTED"


def test_retries_capped_at_three_attempts(tmp_path, monkeypatch, caplog):
    store, w, ex = _setup(tmp_path, monkeypatch, fills=[_buy("TMF", 105)])
    row_id = _row(store, "TMF", 105)
    store.save_holdings_snapshot(_snap(AFTER_CLOSE, [("TMF", 105)]))
    for ref in (REF, f"{REF}:2", f"{REF}:3"):
        w.send_backfill_closes_once()
        _ttl_cancel(store, ref, w.clock())
        _next_poll(w, store)

    with caplog.at_level("WARNING", logger=worker.logger.name):
        assert w.send_backfill_closes_once() == []
        assert w.send_backfill_closes_once() == []

    assert [c["intent_key"] for c in ex.calls] == [f"backfill_close:{row_id}", f"backfill_close:{row_id}:2", f"backfill_close:{row_id}:3"]
    assert len(store.list_orders()) == 3
    assert sum("3 close attempts" in r.getMessage() for r in caplog.records) == 1
    assert store.list_downtime_exits()[0]["close_status"] == "CANCELLED"


@pytest.mark.parametrize("live", ["PENDING_SEND", "PRE_SUBMITTED", "SUBMITTED", "PARTIALLY_FILLED", "PENDING_RECONCILE"])
def test_no_retry_while_a_close_is_active(tmp_path, monkeypatch, live):
    store, w, ex = _setup(tmp_path, monkeypatch, fills=[_buy("TMF", 105)])
    _row(store, "TMF", 105)
    store.save_holdings_snapshot(_snap(AFTER_CLOSE, [("TMF", 105)]))
    w.send_backfill_closes_once()
    store.update_order_state(REF, status=live)

    assert w.send_backfill_closes_once() == []
    assert len(ex.calls) == 1 and len(store.list_orders()) == 1


@pytest.mark.parametrize(
    ("status", "filled"),
    [("BLOCKED", 0), ("RECONCILE_NOT_FOUND", 0), ("RECONCILE_NOT_FOUND", 40), ("EXPIRED", 0), ("REJECTED", 0), ("FILLED", 105)],
)
def test_no_retry_after_a_fill_or_another_end_state(tmp_path, monkeypatch, caplog, status, filled):
    # R38: REJECTED here was acknowledged by IBKR (the fake executor gave it broker id 1)
    store, w, ex = _setup(tmp_path, monkeypatch, fills=[_buy("TMF", 105)])
    _row(store, "TMF", 105)
    store.save_holdings_snapshot(_snap(AFTER_CLOSE, [("TMF", 105)]))
    w.send_backfill_closes_once()
    store.update_order_state(REF, status=status, filled_qty=filled, remaining_qty=105 - filled, completed_utc=AFTER_CLOSE)
    _next_poll(w, store, held=105 - filled)

    with caplog.at_level("WARNING", logger=worker.logger.name):
        assert w.send_backfill_closes_once() == []
        assert w.send_backfill_closes_once() == []
    assert len(ex.calls) == 1
    notes = [r.getMessage() for r in caplog.records if "check by hand" in r.getMessage()]
    assert len(notes) == (0 if status == "FILLED" else 1)


def test_regular_hours_limit_cancelled_unfilled_is_retried_with_a_fresh_quote(tmp_path, monkeypatch):
    store, w, ex = _setup(tmp_path, monkeypatch, now=IN_RTH, fills=[_buy("TMF", 105)])
    _row(store, "TMF", 105)
    store.save_holdings_snapshot(_snap(IN_RTH, [("TMF", 105)]))
    q = _quotes(monkeypatch, w, _quote(IN_RTH))
    w.send_backfill_closes_once()
    _ttl_cancel(store, REF, IN_RTH)  # reconcile's cancel-after
    later = _next_poll(w, store, after_s=95)
    q.quote = _quote(later, bid="39.50", ask="39.52")

    w.send_backfill_closes_once()

    assert [c["order_ref"] for c in ex.calls] == [REF, f"{REF}:2"]
    assert Decimal(ex.calls[1]["limit_price"]) == risk._limit_price("SELL", Decimal("39.50"), Decimal("39.52"), 25)


def test_lost_row_write_of_a_retry_is_adopted_not_resent(tmp_path, monkeypatch):
    store, w, ex = _setup(tmp_path, monkeypatch, fills=[_buy("TMF", 105)])
    row_id = _row(store, "TMF", 105)
    store.save_holdings_snapshot(_snap(AFTER_CLOSE, [("TMF", 105)]))
    w.send_backfill_closes_once()
    _ttl_cancel(store, REF, AFTER_CLOSE)
    _next_poll(w, store)
    w.send_backfill_closes_once()
    store.update_downtime_exit(row_id, close_order_ref=REF, close_status="CANCELLED")  # the attempt-2 write was lost

    assert w.send_backfill_closes_once() == []

    assert len(ex.calls) == 2 and len(store.list_orders()) == 2
    row = store.list_downtime_exits()[0]
    assert row["close_order_ref"] == f"{REF}:2" and row["close_status"] == "SUBMITTED"


def test_stuck_retry_moves_to_reconcile_after_the_grace(tmp_path, monkeypatch):
    store, w, ex = _setup(tmp_path, monkeypatch, fills=[_buy("TMF", 105)])
    _row(store, "TMF", 105)
    store.save_holdings_snapshot(_snap(AFTER_CLOSE, [("TMF", 105)]))
    w.send_backfill_closes_once()
    _ttl_cancel(store, REF, AFTER_CLOSE)
    monkeypatch.setattr(ex, "submit_order", lambda order_req, st: st.get_order(order_req["order_ref"]))  # never answers
    sent_at = _next_poll(w, store)
    w.send_backfill_closes_once()
    assert store.get_order(f"{REF}:2")["status"] == "PENDING_SEND"

    later = sent_at + dt.timedelta(seconds=worker.BACKFILL_CLOSE_STUCK_GRACE_S + 1)
    w.clock = lambda: later
    store.save_holdings_snapshot(_snap(later, [("TMF", 105)]))
    assert w.send_backfill_closes_once() == []

    assert store.get_order(f"{REF}:2")["status"] == "PENDING_RECONCILE"
    assert store.list_downtime_exits()[0]["close_status"] == "PENDING_RECONCILE"
    assert len(store.list_orders()) == 2


def test_retry_waits_for_a_snapshot_taken_after_the_previous_close_ended(tmp_path, monkeypatch):
    store, w, ex = _setup(tmp_path, monkeypatch, fills=[_buy("TMF", 105)])
    _row(store, "TMF", 105)
    store.save_holdings_snapshot(_snap(AFTER_CLOSE, [("TMF", 105)]))
    w.send_backfill_closes_once()
    _ttl_cancel(store, REF, AFTER_CLOSE)

    assert w.send_backfill_closes_once() == []  # the snapshot predates the rejection
    assert len(ex.calls) == 1 and len(store.list_orders()) == 1

    _next_poll(w, store)
    assert [r["order_ref"] for r in w.send_backfill_closes_once()] == [f"{REF}:2"]


def test_rejected_at_the_submit_ack_is_not_retried_with_a_production_snapshot(tmp_path, monkeypatch, caplog):
    # R38 / HIGH2: IBKR Inactive -> REJECTED may still work; the read-only snapshot client never lists the desk's
    # own orders (open_orders = []), so nothing at sizing would see it. Such a close is never followed by another.
    store, w, ex = _setup(tmp_path, monkeypatch, fills=[_buy("TMF", 105)])
    _row(store, "TMF", 105)
    store.save_holdings_snapshot(_snap(AFTER_CLOSE, [("TMF", 105)]))
    monkeypatch.setattr(ex, "submit_order", _rejected_at_ack(ex))
    w.send_backfill_closes_once()
    assert store.get_order(REF)["status"] == "REJECTED"
    _next_poll(w, store, open_orders=[])

    with caplog.at_level("WARNING", logger=worker.logger.name):
        assert w.send_backfill_closes_once() == []
    assert len(ex.calls) == 1 and len(store.list_orders()) == 1
    assert any("ended REJECTED" in r.getMessage() and "check by hand" in r.getMessage() for r in caplog.records)


# ---- fix round 1: R33 partial fill, R34 who cancelled, R35 last 5 minutes ----


def test_partially_filled_ttl_cancelled_close_is_retried_for_the_remainder(tmp_path, monkeypatch):
    fills = [_buy("TMF", 105)]
    store, w, ex = _setup(tmp_path, monkeypatch, now=IN_RTH, fills=fills)
    row_id = _row(store, "TMF", 105)
    store.save_holdings_snapshot(_snap(IN_RTH, [("TMF", 105)]))
    q = _quotes(monkeypatch, w, _quote(IN_RTH))
    w.send_backfill_closes_once()
    fills.append(
        {
            "fill_id": "c1", "order_ref": REF, "research_id": "res_bf_1", "symbol": "TMF", "action": "SELL",
            "filled_qty": 40, "fill_price": "39.95", "fill_utc": (IN_RTH + dt.timedelta(seconds=5)).isoformat(),
            "commission": None,
        }
    )
    _ttl_cancel(store, REF, IN_RTH + dt.timedelta(seconds=90), filled=40)
    later = _next_poll(w, store, after_s=120, held=65)
    q.quote = _quote(later)

    out = w.send_backfill_closes_once()

    assert [(c["order_ref"], c["quantity"]) for c in ex.calls] == [(REF, 105), (f"{REF}:2", 65)]
    assert ex.calls[1]["intent_key"] == f"backfill_close:{row_id}:2" and out[0]["quantity"] == 65


@pytest.mark.parametrize("filled", [0, 40])
def test_close_cancelled_by_someone_else_stops_retries(tmp_path, monkeypatch, caplog, filled):
    # IBKR reports Cancelled without the desk's own cancel-after (e.g. cancelled by hand in TWS): R34
    store, w, ex = _setup(tmp_path, monkeypatch, fills=[_buy("TMF", 105)])
    row_id = _row(store, "TMF", 105)
    store.save_holdings_snapshot(_snap(AFTER_CLOSE, [("TMF", 105)]))
    w.send_backfill_closes_once()
    store.update_order_state(REF, status="CANCELLED", completed_utc=AFTER_CLOSE, filled_qty=filled, remaining_qty=105 - filled)
    _next_poll(w, store, held=105 - filled)

    with caplog.at_level("WARNING", logger=worker.logger.name):
        assert w.send_backfill_closes_once() == []
        assert w.send_backfill_closes_once() == []

    assert len(ex.calls) == 1 and len(store.list_orders()) == 1
    notes = [r.getMessage() for r in caplog.records if "cancelled outside the desk" in r.getMessage()]
    assert len(notes) == 1 and f"downtime exit {row_id}" in notes[0]


class _Trade:
    def __init__(self, ref, status):
        self.order = type("O", (), {"orderRef": ref, "orderId": 7})()
        self.orderStatus = type("S", (), {"status": status})()
        self.contract = type("C", (), {"symbol": "TMF"})()


_DONE_STATES = frozenset(["Filled", "Cancelled", "ApiCancelled", "Inactive"])  # ib_async OrderStatus.DoneStates


def _ib_with(trade, *, cancel_to="Cancelled"):
    """Reconcile fake that lists `trade` the way ib_async's openTrades() does: not once it is in a done state."""

    class _IB(_NoBrokerIB):
        def openTrades(self):
            return [trade] if trade.orderStatus.status not in _DONE_STATES else []

        def cancelOrder(self, order):
            trade.orderStatus.status = cancel_to

    return _IB


def _reconcile_with(store, tmp_path, ib_factory, now):
    return ibkr.PaperExecutor(
        expected_account="DU1234567", ib_factory=ib_factory, clock=lambda: now, kill_switch_path=tmp_path / "STOP_ORDERS"
    ).reconcile_orders(store)


def test_reconcile_desk_ttl_cancel_confirmed_is_retried(tmp_path, monkeypatch):
    # end to end through ibkr reconcile with a DoneStates-filtering fake: its own cancel-after writes the marker
    store, w, ex = _setup(tmp_path, monkeypatch, now=IN_RTH, fills=[_buy("TMF", 105)])
    _row(store, "TMF", 105)
    store.save_holdings_snapshot(_snap(IN_RTH, [("TMF", 105)]))
    q = _quotes(monkeypatch, w, _quote(IN_RTH))
    w.send_backfill_closes_once()
    _reconcile_with(store, tmp_path, _ib_with(_Trade(REF, "Submitted")), IN_RTH + dt.timedelta(seconds=95))
    assert store.get_order(REF)["status"] == "CANCELLED"
    _next_poll(w, store, after_s=200)  # a snapshot taken after reconcile's write
    q.quote = _quote(w.clock())

    w.send_backfill_closes_once()

    assert [c["order_ref"] for c in ex.calls] == [REF, f"{REF}:2"]


def _gone_close(tmp_path, monkeypatch, how):
    """A backfill limit close that leaves IBKR's openTrades without the desk ever seeing a done status."""
    store, w, ex = _setup(tmp_path, monkeypatch, now=IN_RTH, fills=[_buy("TMF", 105)])
    _row(store, "TMF", 105)
    store.save_holdings_snapshot(_snap(IN_RTH, [("TMF", 105)]))
    q = _quotes(monkeypatch, w, _quote(IN_RTH))
    w.send_backfill_closes_once()
    trade = _Trade(REF, "Submitted")
    if how == "pending-cancel":  # the desk's cancel-after: IBKR does not confirm within 0.5 s
        _reconcile_with(store, tmp_path, _ib_with(trade, cancel_to="PendingCancel"), IN_RTH + dt.timedelta(seconds=95))
        trade.orderStatus.status = "Cancelled"  # confirmed later; a fresh connection no longer lists it
    elif how == "tws-cancel":  # cancelled by hand in TWS before the desk's cancel-after
        _reconcile_with(store, tmp_path, _ib_with(trade), IN_RTH + dt.timedelta(seconds=30))
        trade.orderStatus.status = "Cancelled"
    else:  # "eod-expired": IBKR expired the DAY limit at the close, no fills
        trade.orderStatus.status = "Cancelled"
    _reconcile_with(store, tmp_path, _ib_with(trade), IN_RTH + dt.timedelta(seconds=120))
    assert store.get_order(REF)["status"] == "SUBMITTED"  # the stuck state the safety review proved (HIGH1)
    return store, w, ex, q, trade


@pytest.mark.parametrize("how", ["pending-cancel", "tws-cancel", "eod-expired"])
def test_close_gone_from_ibkr_never_sticks_and_frees_live_sells(tmp_path, monkeypatch, caplog, how):
    store, w, ex, q, trade = _gone_close(tmp_path, monkeypatch, how)
    still = IN_RTH + dt.timedelta(seconds=90 + worker.BACKFILL_CLOSE_LMT_STUCK_GRACE_S - 1)
    w.clock = lambda: still
    w.send_backfill_closes_once()
    assert store.get_order(REF)["status"] == "SUBMITTED"  # not before cancel-after + grace

    later = IN_RTH + dt.timedelta(seconds=90 + worker.BACKFILL_CLOSE_LMT_STUCK_GRACE_S + 5)
    w.clock = lambda: later
    with caplog.at_level("WARNING", logger=worker.logger.name):
        w.send_backfill_closes_once()
        assert store.get_order(REF)["status"] == "PENDING_RECONCILE"
        _reconcile_with(store, tmp_path, _ib_with(trade), later + dt.timedelta(seconds=5))
        assert store.get_order(REF)["status"] == "RECONCILE_NOT_FOUND"
        _next_poll(w, store, after_s=60)
        q.quote = _quote(w.clock())
        assert w.send_backfill_closes_once() == []  # R38: RECONCILE_NOT_FOUND is not retried

    assert len(ex.calls) == 1
    assert store.list_downtime_exits()[0]["close_status"] == "RECONCILE_NOT_FOUND"
    assert any("ended RECONCILE_NOT_FOUND" in r.getMessage() for r in caplog.records)
    res = _desk_sell(store, "TMF", 105, now=w.clock(), order_type="LMT", tif="DAY")
    assert res["approved"] and res["order"]["quantity"] == 105  # the reservation is released


def test_close_still_listed_at_ibkr_goes_back_to_its_live_status(tmp_path, monkeypatch):
    # R37 moves it to PENDING_RECONCILE; reconcile still finds it working, sets SUBMITTED and its cancel-after cancels it
    store, w, ex = _setup(tmp_path, monkeypatch, now=IN_RTH, fills=[_buy("TMF", 105)])
    _row(store, "TMF", 105)
    store.save_holdings_snapshot(_snap(IN_RTH, [("TMF", 105)]))
    _quotes(monkeypatch, w, _quote(IN_RTH))
    w.send_backfill_closes_once()
    later = IN_RTH + dt.timedelta(seconds=90 + worker.BACKFILL_CLOSE_LMT_STUCK_GRACE_S + 5)
    w.clock = lambda: later
    w.send_backfill_closes_once()
    assert store.get_order(REF)["status"] == "PENDING_RECONCILE"

    _reconcile_with(store, tmp_path, _ib_with(_Trade(REF, "Submitted")), later)

    cur = store.get_order(REF)
    assert cur["status"] == "CANCELLED" and worker.BACKFILL_CLOSE_TTL_CANCEL_MSG in cur["messages"]


@pytest.mark.parametrize(
    "now",
    [LAST_MINUTES, dt.datetime(2026, 12, 24, 17, 56, tzinfo=UTC)],  # 15:56; 12:56 on the 12-24 half day (closes 13:00)
    ids=["close-4min", "half-day-close-4min"],
)
def test_no_limit_in_the_last_five_minutes_before_the_close(tmp_path, monkeypatch, now):
    store, w, ex = _setup(tmp_path, monkeypatch, now=now, fills=[_buy("TMF", 105)])
    _row(store, "TMF", 105, fill_utc=(now - dt.timedelta(hours=20)).isoformat())
    store.save_holdings_snapshot(_snap(now, [("TMF", 105)]))
    q = _quotes(monkeypatch, w, _quote(now))

    assert w.send_backfill_closes_once() == []
    _nothing_written(store, ex)
    assert q == []

    after = worker.calendar.session_bounds_utc(now.astimezone(settings.NY).date())[1] + dt.timedelta(minutes=1)
    w.clock = lambda: after
    store.save_holdings_snapshot(_snap(after, [("TMF", 105)]))
    w.send_backfill_closes_once()
    assert [(c["order_type"], c["tif"]) for c in ex.calls] == [("MKT", "OPG")]


def test_close_at_close_minus_six_minutes_still_sends_the_limit(tmp_path, monkeypatch):
    now = dt.datetime(2026, 12, 16, 20, 54, tzinfo=UTC)  # 15:54 New York
    store, w, ex = _setup(tmp_path, monkeypatch, now=now, fills=[_buy("TMF", 105)])
    _row(store, "TMF", 105)
    store.save_holdings_snapshot(_snap(now, [("TMF", 105)]))
    _quotes(monkeypatch, w, _quote(now))

    w.send_backfill_closes_once()

    assert [(c["order_type"], c["tif"]) for c in ex.calls] == [("LMT", "DAY")]


def test_close_lock_wait_into_the_last_five_minutes_waits(tmp_path, monkeypatch):
    store, w, ex = _setup(tmp_path, monkeypatch, fills=[_buy("TMF", 105)])
    _clock_seq(w, NEAR_CLOSE, NEAR_CLOSE, LAST_MINUTES)
    _row(store, "TMF", 105)
    store.save_holdings_snapshot(_snap(LAST_MINUTES, [("TMF", 105)]))
    q = _quotes(monkeypatch, w, _quote(LAST_MINUTES))

    assert w.send_backfill_closes_once() == []
    _nothing_written(store, ex)
    assert q == []


def test_ttl_marker_matches_what_ibkr_reconcile_writes():
    import inspect

    assert worker.BACKFILL_CLOSE_TTL_CANCEL_MSG in inspect.getsource(ibkr.PaperExecutor._reconcile_orders_unlocked)


# ---- fix round 2: R39 held quantity before a retry, R40 per-row clock and quote budget ----


def _two_lots(tmp_path, monkeypatch, *, recorded_fill):
    """105 simulated-sold shares plus another 100-share lot; attempt 1 (105) part-fills 40, then the desk's TTL cancel."""
    fills = [_buy("TMF", 105), _buy("TMF", 100, fid="b2")]
    store, w, ex = _setup(tmp_path, monkeypatch, now=IN_RTH, fills=fills)
    _row(store, "TMF", 105)
    store.save_holdings_snapshot(_snap(IN_RTH, [("TMF", 205)]))
    q = _quotes(monkeypatch, w, _quote(IN_RTH))
    w.send_backfill_closes_once()
    assert [c["quantity"] for c in ex.calls] == [105]
    if recorded_fill:
        fills.append(
            {
                "fill_id": "c1", "order_ref": REF, "research_id": "res_bf_1", "symbol": "TMF", "action": "SELL",
                "filled_qty": 40, "fill_price": "39.95", "fill_utc": (IN_RTH + dt.timedelta(seconds=5)).isoformat(),
                "commission": None,
            }
        )
    _ttl_cancel(store, REF, IN_RTH + dt.timedelta(seconds=90), filled=40 if recorded_fill else 0)
    later = _next_poll(w, store, after_s=120, held=165)  # IBKR really sold 40
    q.quote = _quote(later)
    return store, w, ex


def test_lost_partial_fill_stops_the_retry(tmp_path, monkeypatch, caplog):
    store, w, ex = _two_lots(tmp_path, monkeypatch, recorded_fill=False)

    with caplog.at_level("WARNING", logger=worker.logger.name):
        assert w.send_backfill_closes_once() == []
        assert w.send_backfill_closes_once() == []

    assert len(ex.calls) == 1  # without R39 it would sell 105 again: 40 of them from the other lot
    notes = [r.getMessage() for r in caplog.records if "did not record" in r.getMessage()]
    assert len(notes) == 1 and "check by hand" in notes[0]


def test_recorded_partial_fill_with_matching_holdings_retries_the_true_remainder(tmp_path, monkeypatch):
    store, w, ex = _two_lots(tmp_path, monkeypatch, recorded_fill=True)

    out = w.send_backfill_closes_once()

    assert [(c["order_ref"], c["quantity"]) for c in ex.calls] == [(REF, 105), (f"{REF}:2", 65)]
    assert out[0]["quantity"] == 65


def test_held_qty_at_send_is_kept_on_the_risk_row(tmp_path, monkeypatch):
    store, w, ex = _setup(tmp_path, monkeypatch, fills=[_buy("TMF", 105)])
    _row(store, "TMF", 105)
    store.save_holdings_snapshot(_snap(AFTER_CLOSE, [("TMF", 105)]))
    w.send_backfill_closes_once()

    rk = store.get_risk_check(store.get_order(REF)["risk_id"])
    assert rk["account_snapshot"]["held_qty"] == "105"
    assert rk["account_snapshot"]["taken_utc"] == (AFTER_CLOSE - dt.timedelta(seconds=30)).isoformat(timespec="seconds")


def test_retry_without_a_recorded_held_qty_is_held_back(tmp_path, monkeypatch):
    store, w, ex = _setup(tmp_path, monkeypatch, fills=[_buy("TMF", 105)])
    _row(store, "TMF", 105)
    store.save_holdings_snapshot(_snap(AFTER_CLOSE, [("TMF", 105)]))
    w.send_backfill_closes_once()
    with store._lock:
        store._conn.execute("UPDATE risk_checks SET account_snapshot_json = '{}'")
    _ttl_cancel(store, REF, AFTER_CLOSE)
    _next_poll(w, store)

    assert w.send_backfill_closes_once() == []
    assert len(ex.calls) == 1


def test_at_most_two_quote_fetches_per_pass(tmp_path, monkeypatch):
    syms = ["ZZA", "ZZB", "ZZC"]
    store, w, ex = _setup(tmp_path, monkeypatch, now=IN_RTH, fills=[_buy(s, 10, fid=f"b_{s}") for s in syms])
    for s in syms:
        _row(store, s, 10, research_id=f"res_{s}")
    store.save_holdings_snapshot(_snap(IN_RTH, [(s, 10) for s in syms]))
    asked = _quotes(monkeypatch, w, _quote(IN_RTH))

    w.send_backfill_closes_once()
    assert len(asked) == 2 and len(ex.calls) == 2
    w.send_backfill_closes_once()
    assert len(asked) == 3 and len(ex.calls) == 3


def test_each_row_uses_a_fresh_clock(tmp_path, monkeypatch):
    syms = ["ZZA", "ZZB"]
    store, w, ex = _setup(tmp_path, monkeypatch, now=IN_RTH, fills=[_buy(s, 10, fid=f"b_{s}") for s in syms])
    for s in syms:
        _row(store, s, 10, research_id=f"res_{s}")
    store.save_holdings_snapshot(_snap(IN_RTH, [(s, 10) for s in syms], age_s=1))
    asked = _quotes(monkeypatch, w, _quote(IN_RTH))
    t = {"now": IN_RTH}
    real_submit = ex.submit_order

    def slow_submit(order_req, st):  # IBKR took 30 s for the first row
        out = real_submit(order_req, st)
        t["now"] = t["now"] + dt.timedelta(seconds=30)
        asked.quote = _quote(t["now"])
        return out

    monkeypatch.setattr(ex, "submit_order", slow_submit)
    w.clock = lambda: t["now"]
    w.send_backfill_closes_once()

    cancel_after = [c["cancel_after_utc"] for c in ex.calls]
    assert cancel_after == [
        (IN_RTH + dt.timedelta(seconds=90)).isoformat(timespec="seconds"),
        (IN_RTH + dt.timedelta(seconds=120)).isoformat(timespec="seconds"),
    ]


def test_snapshot_age_is_checked_per_row(tmp_path, monkeypatch):
    syms = ["ZZA", "ZZB"]
    store, w, ex = _setup(tmp_path, monkeypatch, fills=[_buy(s, 10, fid=f"b_{s}") for s in syms])
    for s in syms:
        _row(store, s, 10, research_id=f"res_{s}")
    store.save_holdings_snapshot(_snap(AFTER_CLOSE, [(s, 10) for s in syms], age_s=100))
    t = {"now": AFTER_CLOSE}
    real_submit = ex.submit_order

    def slow_submit(order_req, st):  # the snapshot is past 120 s old by the second row
        out = real_submit(order_req, st)
        t["now"] = t["now"] + dt.timedelta(seconds=30)
        return out

    monkeypatch.setattr(ex, "submit_order", slow_submit)
    w.clock = lambda: t["now"]
    w.send_backfill_closes_once()

    assert len(ex.calls) == 1
