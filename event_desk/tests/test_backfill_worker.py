"""§5.2-§5.3 / §5.12: the live worker finds an outage from its heartbeat after reconnect, keeps the pre-outage state
read before the live exit check, and runs the downtime backfill in the background after the next completed reconcile.

Offline: DeskStore on tmp_path, a fake executor (no IBKR), a spied run_backfill, injected clock."""

from __future__ import annotations

import datetime as dt
import logging
import threading
from decimal import Decimal
from types import SimpleNamespace

import pytest

from event_desk import __main__ as desk_cli
from event_desk import settings, worker
from event_desk import store as store_mod
from event_desk.market_data import MarketDataService

UTC = dt.timezone.utc
NOW = dt.datetime(2026, 12, 16, 15, 0, tzinfo=UTC)  # reconnect poll
HEARTBEAT = dt.datetime(2026, 12, 16, 14, 0, tzinfo=UTC)  # last CONNECTED poll before the outage


def _cfg(*, enabled=True):
    return {
        "downtime_backfill": {"enabled": enabled, "min_gap_minutes": 10},
        "execution": {"mode": "paper_submit", "port": 4002, "paper_account": "DU1234567", "moo_cutoff_minutes_before_open": 5},
        "worker": {},
        "etfs": [SimpleNamespace(symbol="FAZ", side="SHORT")],
        "profitability": {"default_trailing_stop_pct": 6.0, "inverse_max_holding_days": 3},
        "llm": {},
    }


def _snap(taken, *, status="CONNECTED", source="ibkr_paper", qty=79):
    return {
        "source": source,
        "account": "DU****567",
        "port": 4002,
        "taken_utc": taken.isoformat(timespec="seconds"),
        "connection_status": status,
        "readonly_only": False,
        "values": {},
        "positions": [{"symbol": "FAZ", "sec_type": "STK", "quantity": str(qty), "avg_cost": "40"}],
        "open_orders": [],
    }


class FakeExecutor:
    def __init__(self, snap_time=NOW):
        self.reconcile_results: list[dict] = []
        self.snap_time = snap_time

    def reconcile_orders(self, store):
        return self.reconcile_results.pop(0) if self.reconcile_results else {"status": "NO_OPEN_ORDERS"}

    def fetch_snapshot(self, probe_writable=False):
        return _snap(self.snap_time - dt.timedelta(seconds=5))

    def submit_order(self, *_a, **_k):  # pragma: no cover - nothing here may trade
        raise AssertionError("the backfill path must never submit an order")


def _setup(tmp_path, monkeypatch, *, cfg=None, heartbeat=HEARTBEAT, latest=None, order=None, run_impl=None):
    store = store_mod.DeskStore(tmp_path / "desk.db")
    # pre-outage state: a CONNECTED snapshot before the gap and a watermark last moved before it
    store.save_holdings_snapshot(_snap(HEARTBEAT - dt.timedelta(minutes=1)))
    store.update_position_watermark("FAZ", "cost:40", Decimal("45"), Decimal("40"), HEARTBEAT - dt.timedelta(minutes=5))
    if heartbeat is not None:
        store.set_heartbeat(heartbeat)
    store.save_holdings_snapshot(latest if latest is not None else _snap(NOW - dt.timedelta(seconds=30)))
    order = order if order is not None else []

    real_wm_row = store.get_position_watermark_row

    def wm_row(sym, key):
        order.append("watermark_read")
        return real_wm_row(sym, key)

    monkeypatch.setattr(store, "get_position_watermark_row", wm_row)

    def fake_exits(**kw):
        order.append("check_position_exits")
        # the live exit check rewrites the watermark (new high, updated now)
        kw["store"].update_position_watermark("FAZ", "cost:40", Decimal("50"), Decimal("40"), kw["now_utc"])
        return [{"exit": "checked"}]

    monkeypatch.setattr(worker.exits, "check_position_exits", fake_exits)

    captures: list[dict] = []
    real_capture = worker.backfill_state.capture_outage_state

    def spy_capture(*a, **k):
        captures.append(dict(k))
        return real_capture(*a, **k)

    monkeypatch.setattr(worker.backfill_state, "capture_outage_state", spy_capture)

    runs: list[dict] = []

    def fake_run_backfill(**kw):
        runs.append(kw)
        if run_impl is not None:
            return run_impl(**kw)
        return {"outage_id": kw["state"].outage_id, "status": "DONE", "rows": []}

    monkeypatch.setattr(worker.backfill, "run_backfill", fake_run_backfill)

    ex = FakeExecutor()
    w = worker.DeskWorker(
        cfg=cfg or _cfg(),
        store=store,
        market_data=MarketDataService(store=store, daily_bars_override={}),
        executor=ex,
        llm_caller=lambda *_a, **_k: {"text": "{}", "models": ["test"]},
        clock=lambda: NOW,
        kill_switch_path=tmp_path / "STOP_ORDERS",
        baseline_path=tmp_path / "paper_baseline.json",
    )
    return SimpleNamespace(store=store, w=w, ex=ex, order=order, captures=captures, runs=runs)


def _drain(w):
    for fut in list(w._bf_jobs.values()):
        fut.result(timeout=10)
    w._bf_shutdown_pool()


def test_gap_detected_captures_before_exits(tmp_path, monkeypatch):
    t = _setup(tmp_path, monkeypatch)

    assert t.w.check_exits_once() == [{"exit": "checked"}]
    assert "watermark_read" in t.order
    assert t.order.index("watermark_read") < t.order.index("check_position_exits")

    t.w.reconcile_once()
    _drain(t.w)

    assert len(t.runs) == 1
    kw = t.runs[0]
    state = kw["state"]
    assert state.basis == "heartbeat"
    assert state.gap_start == HEARTBEAT and state.gap_end == NOW
    # the peak is the pre-outage one, not the watermark the live exit check just rewrote
    assert [(p.symbol, p.peak) for p in state.positions] == [("FAZ", Decimal("45"))]
    assert kw["market_data"] is t.w.market_data
    assert kw["store"] is t.store


def test_backfill_starts_after_reconcile(tmp_path, monkeypatch):
    t = _setup(tmp_path, monkeypatch)

    t.w.check_exits_once()
    assert t.runs == [] and not t.w._bf_jobs  # nothing submitted by the exit poll itself

    t.ex.reconcile_results = [{"checked": 1, "error": "IB Gateway not reachable"}]
    t.w.reconcile_once()  # did not complete: the gap stays pending
    assert t.runs == [] and not t.w._bf_jobs

    t.ex.snap_time = NOW - dt.timedelta(minutes=10)  # completed, but the holdings refresh after it is stale
    t.w.reconcile_once()
    assert t.runs == [] and not t.w._bf_jobs
    t.ex.snap_time = NOW

    t.w.reconcile_once()
    _drain(t.w)
    assert len(t.runs) == 1

    t.w.check_exits_once()  # heartbeat is fresh now: no second gap, no second run
    t.w.reconcile_once()
    _drain(t.w)
    assert len(t.runs) == 1


def test_no_heartbeat_no_gap(tmp_path, monkeypatch):
    t = _setup(tmp_path, monkeypatch, heartbeat=None)

    assert t.w.check_exits_once() == [{"exit": "checked"}]
    t.w.reconcile_once()
    _drain(t.w)

    assert t.captures == [] and t.runs == []
    assert t.store.get_heartbeat() == NOW  # the first deploy only starts the heartbeat


def test_backfill_runs_off_main_thread(tmp_path, monkeypatch):
    started = threading.Event()
    release = threading.Event()
    seen: dict = {}

    def slow_run(**kw):
        seen["thread"] = threading.get_ident()
        started.set()
        release.wait(timeout=10)
        return {"outage_id": kw["state"].outage_id, "status": "DONE", "rows": []}

    t = _setup(tmp_path, monkeypatch, run_impl=slow_run)
    try:
        t.w.check_exits_once()
        t.w.reconcile_once()  # returns while the backfill is still running
        assert started.wait(timeout=10)
        assert not release.is_set()
        assert seen["thread"] != threading.get_ident()
        assert t.w.check_exits_once() == [{"exit": "checked"}]  # the live poll keeps going meanwhile
    finally:
        release.set()
        _drain(t.w)
    assert len(t.runs) == 1


@pytest.mark.parametrize(
    "latest, expect_set",
    [
        (_snap(NOW - dt.timedelta(seconds=30)), True),
        (_snap(NOW - dt.timedelta(seconds=30), status="DISCONNECTED"), False),
        (_snap(NOW - dt.timedelta(seconds=30), source="unavailable"), False),
        (_snap(NOW - dt.timedelta(seconds=300)), False),
    ],
)
def test_heartbeat_set_only_when_connected(tmp_path, monkeypatch, latest, expect_set):
    t = _setup(tmp_path, monkeypatch, latest=latest)

    assert t.w.check_exits_once() == [{"exit": "checked"}]

    assert t.store.get_heartbeat() == (NOW if expect_set else HEARTBEAT)
    if not expect_set:  # not reconnected yet: no gap, no capture
        t.w.reconcile_once()
        assert t.captures == [] and t.runs == []
    _drain(t.w)


def test_disabled_no_capture(tmp_path, monkeypatch):
    t = _setup(tmp_path, monkeypatch, cfg=_cfg(enabled=False))

    assert t.w.check_exits_once() == [{"exit": "checked"}]
    t.w.reconcile_once()
    _drain(t.w)

    assert t.captures == [] and t.runs == []
    assert "watermark_read" not in t.order
    assert t.store.get_heartbeat() == NOW


def test_backfill_errors_never_break_exits(tmp_path, monkeypatch):
    t = _setup(tmp_path, monkeypatch)

    def boom(*_a, **_k):
        raise RuntimeError("capture failed")

    monkeypatch.setattr(worker.backfill_state, "capture_outage_state", boom)

    assert t.w.check_exits_once() == [{"exit": "checked"}]
    assert t.w.reconcile_once() == {"status": "NO_OPEN_ORDERS"}
    _drain(t.w)
    assert t.runs == []
    assert t.store.get_heartbeat() == NOW


def test_cli_backfill_registered(monkeypatch, capsys):
    # never touch the real data/desk dirs or the .env file
    monkeypatch.setattr(settings, "ensure_dirs", lambda: None)
    monkeypatch.setattr(settings, "load_local_env", lambda *a, **k: False)

    assert desk_cli.main(["backfill"]) == 2
    assert "usage: python -m event_desk backfill" in capsys.readouterr().out
    assert "python -m event_desk backfill" in (desk_cli.__doc__ or "")


def test_same_gap_seen_twice_runs_once_with_first_peaks(tmp_path, monkeypatch, caplog):
    t = _setup(tmp_path, monkeypatch)
    real_set = t.store.set_heartbeat
    calls = {"n": 0}

    def flaky_set(now_utc):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("db busy")
        real_set(now_utc)

    monkeypatch.setattr(t.store, "set_heartbeat", flaky_set)

    with caplog.at_level(logging.INFO, logger="event_desk.worker"):
        assert t.w.check_exits_once() == [{"exit": "checked"}]  # heartbeat write fails: the old one stays
        assert t.w.check_exits_once() == [{"exit": "checked"}]  # same outage seen again after the watermark moved
        t.w.reconcile_once()
        _drain(t.w)

    gap_lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("downtime gap detected:")]
    assert gap_lines == [f"downtime gap detected: start={HEARTBEAT.isoformat()} end={NOW.isoformat()} basis=heartbeat"]
    assert len(t.runs) == 1
    assert [(p.symbol, p.peak) for p in t.runs[0]["state"].positions] == [("FAZ", Decimal("45"))]
    assert t.store.get_heartbeat() == NOW


def test_run_forever_submits_after_its_reconcile_and_shuts_the_pool(tmp_path, monkeypatch):
    t = _setup(tmp_path, monkeypatch)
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
    ):
        monkeypatch.setattr(t.w, name, lambda *a, **k: {})

    t.w.run_forever(once=True, no_submit=True)  # real check_exits_once and reconcile_once

    assert list(t.w._bf_jobs) == ["out_20261216T140000Z"]
    assert t.w._bf_pool is None
    fut = t.w._bf_jobs["out_20261216T140000Z"]
    if not fut.cancelled():
        fut.result(timeout=10)
