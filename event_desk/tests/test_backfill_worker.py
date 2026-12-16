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
        self.qty = 79

    def reconcile_orders(self, store):
        return self.reconcile_results.pop(0) if self.reconcile_results else {"status": "NO_OPEN_ORDERS"}

    def fetch_snapshot(self, probe_writable=False):
        return _snap(self.snap_time - dt.timedelta(seconds=5), qty=self.qty)

    def submit_order(self, *_a, **_k):  # pragma: no cover - nothing here may trade
        raise AssertionError("the backfill path must never submit an order")


def _setup(tmp_path, monkeypatch, *, cfg=None, heartbeat=HEARTBEAT, latest=None, order=None, run_impl=None, final_status="DONE"):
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
        st = kw["state"]
        res = run_impl(**kw) if run_impl is not None else {"outage_id": st.outage_id, "status": "DONE", "rows": []}
        # like run_backfill: the outage row leaves PENDING (its note replaced, stamped with the worker's clock)
        kw["store"].upsert_outage(
            {
                "outage_id": st.outage_id,
                "gap_start_utc": st.gap_start,
                "gap_end_utc": st.gap_end,
                "basis": st.basis,
                "status": final_status,
                "note": f"{final_status} run",
                "updated_utc": kw["clock"](),
            }
        )
        return res

    monkeypatch.setattr(worker.backfill, "run_backfill", fake_run_backfill)

    ex = FakeExecutor()
    now = [NOW]
    w = worker.DeskWorker(
        cfg=cfg or _cfg(),
        store=store,
        market_data=MarketDataService(store=store, daily_bars_override={}),
        executor=ex,
        llm_caller=lambda *_a, **_k: {"text": "{}", "models": ["test"]},
        clock=lambda: now[0],
        kill_switch_path=tmp_path / "STOP_ORDERS",
        baseline_path=tmp_path / "paper_baseline.json",
    )
    return SimpleNamespace(store=store, w=w, ex=ex, order=order, captures=captures, runs=runs, now=now)


def _outages(store):
    return [(r["outage_id"], r["status"], r["gap_start_utc"], r["gap_end_utc"]) for r in store.list_downtime_outages()]


def _windows(runs):
    return [(kw["state"].gap_start, kw["state"].gap_end) for kw in runs]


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
    assert t.store.get_heartbeat() == NOW  # the heartbeat always advances on a connected poll (R27)
    assert _outages(t.store) == [("out_20261216T140000Z", "PENDING", HEARTBEAT.isoformat(), NOW.isoformat())]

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

    t.w.check_exits_once()  # no new gap, no second run
    t.w.reconcile_once()
    _drain(t.w)
    assert len(t.runs) == 1
    assert [r[1] for r in _outages(t.store)] == ["DONE"]


def test_no_heartbeat_no_gap(tmp_path, monkeypatch):
    t = _setup(tmp_path, monkeypatch, heartbeat=None)

    assert t.w.check_exits_once() == [{"exit": "checked"}]
    t.w.reconcile_once()
    _drain(t.w)

    assert t.captures == [] and t.runs == [] and _outages(t.store) == []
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
    recent = NOW - dt.timedelta(minutes=1)  # no gap: only the heartbeat rule is under test
    t = _setup(tmp_path, monkeypatch, heartbeat=recent, latest=latest)

    assert t.w.check_exits_once() == [{"exit": "checked"}]

    assert t.store.get_heartbeat() == (NOW if expect_set else recent)
    t.w.reconcile_once()
    assert t.runs == [] and _outages(t.store) == []
    _drain(t.w)


def test_disabled_no_capture(tmp_path, monkeypatch):
    t = _setup(tmp_path, monkeypatch, cfg=_cfg(enabled=False))

    assert t.w.check_exits_once() == [{"exit": "checked"}]
    t.w.reconcile_once()
    _drain(t.w)

    assert t.captures == [] and t.runs == []
    assert "watermark_read" not in t.order
    assert _outages(t.store) == []  # no PENDING row when the backfill is off
    assert t.store.get_heartbeat() == NOW


def test_backfill_errors_never_break_exits(tmp_path, monkeypatch):
    t = _setup(tmp_path, monkeypatch)

    def boom(*_a, **_k):
        raise RuntimeError("capture failed")

    monkeypatch.setattr(worker.backfill_state, "capture_outage_state", boom)

    assert t.w.check_exits_once() == [{"exit": "checked"}]
    assert t.w.reconcile_once() == {"status": "NO_OPEN_ORDERS"}
    assert t.w.check_exits_once() == [{"exit": "checked"}]
    _drain(t.w)
    assert t.runs == []
    assert t.store.get_heartbeat() == NOW
    assert [r[1] for r in _outages(t.store)] == ["PENDING"]  # kept: retried after the next reconcile or a restart


def test_cli_backfill_registered(monkeypatch, capsys):
    # never touch the real data/desk dirs or the .env file
    monkeypatch.setattr(settings, "ensure_dirs", lambda: None)
    monkeypatch.setattr(settings, "load_local_env", lambda *a, **k: False)

    assert desk_cli.main(["backfill"]) == 2
    assert "usage: python -m event_desk backfill" in capsys.readouterr().out
    assert "python -m event_desk backfill" in (desk_cli.__doc__ or "")


def test_same_gap_seen_twice_recorded_once_with_first_peaks(tmp_path, monkeypatch, caplog):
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
        t.now[0] = NOW + dt.timedelta(seconds=20)
        assert t.w.check_exits_once() == [{"exit": "checked"}]  # same outage seen again after the watermark moved
        t.w.reconcile_once()
        _drain(t.w)

    gap_lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("downtime gap detected:")]
    assert gap_lines == [f"downtime gap detected: start={HEARTBEAT.isoformat()} end={NOW.isoformat()} basis=heartbeat"]
    assert _windows(t.runs) == [(HEARTBEAT, NOW)]
    assert [(p.symbol, p.peak) for p in t.runs[0]["state"].positions] == [("FAZ", Decimal("45"))]
    assert t.store.get_heartbeat() == NOW + dt.timedelta(seconds=20)


def test_second_outage_while_pending_gets_its_own_run(tmp_path, monkeypatch):
    t = _setup(tmp_path, monkeypatch)
    t.w.check_exits_once()  # 15:00: gap 14:00-15:00 recorded PENDING, heartbeat 15:00
    t.ex.reconcile_results = [{"error": "IB Gateway not reachable"}]
    t.w.reconcile_once()  # IB drops before a reconcile completes
    t.now[0] = NOW + dt.timedelta(minutes=30)
    t.store.save_holdings_snapshot(_snap(t.now[0] - dt.timedelta(seconds=10), status="DISCONNECTED"))
    t.w.check_exits_once()  # still down
    later = NOW + dt.timedelta(hours=1)
    t.now[0] = later
    t.store.save_holdings_snapshot(_snap(later - dt.timedelta(seconds=10)))
    t.w.check_exits_once()  # 16:00: reconnected, gap 15:00-16:00
    t.ex.snap_time = later
    t.w.reconcile_once()
    _drain(t.w)

    assert _windows(t.runs) == [(HEARTBEAT, NOW), (NOW, later)]  # both windows, oldest first
    assert [(r[0], r[1]) for r in _outages(t.store)] == [("out_20261216T140000Z", "DONE"), ("out_20261216T150000Z", "DONE")]


def test_restart_requeues_pending_row_once(tmp_path, monkeypatch):
    t = _setup(tmp_path, monkeypatch, heartbeat=NOW - dt.timedelta(minutes=1))  # no new gap for this worker
    t.store.upsert_outage(
        {
            "outage_id": "out_20261216T140000Z",
            "gap_start_utc": HEARTBEAT,
            "gap_end_utc": NOW - dt.timedelta(minutes=5),
            "detected_utc": NOW - dt.timedelta(minutes=5),
            "basis": "heartbeat",
            "status": "PENDING",
            "note": "after_from=" + (NOW - dt.timedelta(minutes=5, seconds=20)).isoformat(),
        }
    )
    t.w.check_exits_once()
    t.w.reconcile_once()  # a previous run's PENDING outage is picked up
    _drain(t.w)
    t.w.check_exits_once()
    t.w.reconcile_once()
    _drain(t.w)

    assert _windows(t.runs) == [(HEARTBEAT, NOW - dt.timedelta(minutes=5))]
    assert t.captures[-1]["after_from"] == NOW - dt.timedelta(minutes=5, seconds=20)
    assert [r[1] for r in _outages(t.store)] == ["DONE"]


def test_outage_right_after_handoff_is_detected(tmp_path, monkeypatch):
    t = _setup(tmp_path, monkeypatch)
    t.w.check_exits_once()
    t.w.reconcile_once()  # first outage handed over
    later = NOW + dt.timedelta(minutes=30)  # the desk went down again right after
    t.now[0] = later
    t.store.save_holdings_snapshot(_snap(later - dt.timedelta(seconds=10)))
    t.w.check_exits_once()
    t.ex.snap_time = later
    t.w.reconcile_once()
    _drain(t.w)

    assert _windows(t.runs) == [(HEARTBEAT, NOW), (NOW, later)]


def test_restart_with_stale_snapshot_keeps_peak(tmp_path, monkeypatch):
    # worker restarted after being down: the latest stored snapshot is the pre-outage one
    t = _setup(tmp_path, monkeypatch, latest=_snap(HEARTBEAT - dt.timedelta(seconds=30)))
    t.w.check_exits_once()  # not connected: peaks stashed before this exit check rewrites the watermark
    assert _outages(t.store) == []
    t.w.reconcile_once()  # saves a fresh CONNECTED snapshot; nothing pending yet
    t.w.check_exits_once()  # connected: gap detected with the stashed peaks
    t.w.reconcile_once()
    _drain(t.w)

    assert len(t.runs) == 1
    assert [(p.symbol, p.peak) for p in t.runs[0]["state"].positions] == [("FAZ", Decimal("45"))]


def test_after_gap_snapshot_is_the_reconnect_one(tmp_path, monkeypatch):
    t = _setup(tmp_path, monkeypatch)
    t.w.check_exits_once()  # detects with the reconnect snapshot taken at NOW-30s (79 shares)
    # the live exit then sells the shares; the next snapshots (after gap_end) show 0
    t.store.save_holdings_snapshot(_snap(NOW + dt.timedelta(seconds=60), qty=0))
    t.now[0] = NOW + dt.timedelta(seconds=90)
    t.ex.snap_time, t.ex.qty = t.now[0], 0
    t.w.reconcile_once()
    _drain(t.w)

    assert len(t.runs) == 1
    state = t.runs[0]["state"]
    assert state.skipped == {}  # not REAL_POSITION_CHANGED: that sale came after reconnect
    assert [p.symbol for p in state.positions] == ["FAZ"]


def test_capture_raises_once_gap_retried(tmp_path, monkeypatch, caplog):
    t = _setup(tmp_path, monkeypatch)
    real_capture = worker.backfill_state.capture_outage_state
    calls = {"n": 0}

    def flaky(*a, **k):
        calls["n"] += 1
        if calls["n"] == 2:  # the hand-off capture fails once
            raise RuntimeError("db busy")
        return real_capture(*a, **k)

    monkeypatch.setattr(worker.backfill_state, "capture_outage_state", flaky)

    with caplog.at_level(logging.INFO, logger="event_desk.worker"):
        t.w.check_exits_once()
        t.w.reconcile_once()  # capture fails: the row stays PENDING
        assert t.runs == [] and [r[1] for r in _outages(t.store)] == ["PENDING"]
        t.w.reconcile_once()  # retried
        _drain(t.w)

    assert len(t.runs) == 1
    assert [(p.symbol, p.peak) for p in t.runs[0]["state"].positions] == [("FAZ", Decimal("45"))]
    assert sum("could not start" in r.getMessage() for r in caplog.records) == 1


def test_detection_failure_does_not_block_later_gaps(tmp_path, monkeypatch, caplog):
    t = _setup(tmp_path, monkeypatch)
    real_upsert = t.store.upsert_outage

    def failing_upsert(row):
        if row["outage_id"] == "out_20261216T140000Z":
            raise RuntimeError("db busy")
        real_upsert(row)

    monkeypatch.setattr(t.store, "upsert_outage", failing_upsert)
    with caplog.at_level(logging.WARNING, logger="event_desk.worker"):
        t.w.check_exits_once()  # this gap cannot be recorded; the heartbeat still advances
        assert t.store.get_heartbeat() == NOW
        later = NOW + dt.timedelta(minutes=30)
        t.now[0] = later
        t.store.save_holdings_snapshot(_snap(later - dt.timedelta(seconds=10)))
        t.w.check_exits_once()  # a later outage is still recorded
    assert [(r[0], r[1]) for r in _outages(t.store)] == [("out_20261216T150000Z", "PENDING")]
    assert sum("gap could not be recorded" in r.getMessage() for r in caplog.records) == 1


def test_long_pending_gap_logged_once(tmp_path, monkeypatch, caplog):
    t = _setup(tmp_path, monkeypatch)
    t.w.check_exits_once()
    t.ex.reconcile_results = [{"error": "IB Gateway not reachable"}] * 12
    with caplog.at_level(logging.WARNING, logger="event_desk.worker"):
        for _ in range(12):
            t.w.reconcile_once()
    waits = [r.getMessage() for r in caplog.records if "still PENDING after" in r.getMessage()]
    assert waits == [
        "downtime backfill out_20261216T140000Z: still PENDING after 11 reconciles (none reached IB Gateway with a fresh snapshot)"
    ]
    assert t.runs == [] and [r[1] for r in _outages(t.store)] == ["PENDING"]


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


def test_real_run_backfill_moves_a_pending_row_on(tmp_path):
    """R27 item 4: run_backfill takes over an existing PENDING row; another outage's PENDING row (no exit rows) is left
    alone and does not count as done for R21."""
    from event_desk import backfill
    from event_desk.backfill_types import OutageState

    store = store_mod.DeskStore(tmp_path / "desk.db")
    for oid, start, end in (
        ("out_20261216T140000Z", HEARTBEAT, NOW),
        ("out_20261216T150000Z", NOW, NOW + dt.timedelta(hours=1)),
    ):
        store.upsert_outage(
            {"outage_id": oid, "gap_start_utc": start, "gap_end_utc": end, "detected_utc": end, "basis": "heartbeat", "status": "PENDING"}
        )
    state = OutageState(outage_id="out_20261216T140000Z", gap_start=HEARTBEAT, gap_end=NOW, basis="heartbeat", snapshot={}, positions=())

    res = backfill.run_backfill(
        store=store,
        cfg=_cfg(),
        market_data=MarketDataService(store=store, daily_bars_override={}),
        caller_factory=lambda _m: (_ for _ in ()).throw(AssertionError("no AI call expected")),
        state=state,
        clock=lambda: NOW,
    )

    assert res["status"] == "NOTHING_TO_DO"
    assert _outages(store) == [
        ("out_20261216T140000Z", "NOTHING_TO_DO", HEARTBEAT.isoformat(), NOW.isoformat()),
        ("out_20261216T150000Z", "PENDING", NOW.isoformat(), (NOW + dt.timedelta(hours=1)).isoformat()),
    ]


# ---------------------------------------------------------------- R30 I2: RUNNING after a restart, FAILED / PARTIAL retries


def _outage_row(store, oid):
    return next(r for r in store.list_downtime_outages() if r["outage_id"] == oid)


def _reconcile_at(t, when):
    t.now[0] = when
    t.ex.snap_time = when
    t.w.reconcile_once()
    _drain(t.w)


def test_restart_resets_a_running_outage_to_pending_and_runs_it(tmp_path, monkeypatch):
    """A desk restart mid-run leaves the outage RUNNING: the new process's first completed reconcile sets it back to
    PENDING and runs it, with the reconnect snapshot time stored at detection (the RUNNING note no longer has it)."""
    t = _setup(tmp_path, monkeypatch, heartbeat=NOW - dt.timedelta(minutes=1))  # no new gap for this worker
    after_from = NOW - dt.timedelta(minutes=5, seconds=20)
    t.store.upsert_outage(
        {
            "outage_id": "out_20261216T140000Z",
            "gap_start_utc": HEARTBEAT,
            "gap_end_utc": NOW - dt.timedelta(minutes=5),
            "detected_utc": NOW - dt.timedelta(minutes=5),
            "basis": "heartbeat",
            "status": "RUNNING",
            "note": None,
            "after_from_utc": after_from,
        }
    )
    t.ex.reconcile_results = [{"error": "IB Gateway not reachable"}]
    t.w.reconcile_once()  # not completed: nothing reset yet
    assert [r[1] for r in _outages(t.store)] == ["RUNNING"] and t.runs == []

    _reconcile_at(t, NOW)
    assert _windows(t.runs) == [(HEARTBEAT, NOW - dt.timedelta(minutes=5))]
    assert t.captures[-1]["after_from"] == after_from
    assert [r[1] for r in _outages(t.store)] == ["DONE"]


def test_running_outage_after_the_first_reconcile_is_left_alone(tmp_path, monkeypatch):
    """Only RUNNING rows left by a previous process are reset (once, at the first completed reconcile)."""
    t = _setup(tmp_path, monkeypatch, heartbeat=NOW - dt.timedelta(minutes=1))
    _reconcile_at(t, NOW)
    t.store.upsert_outage(
        {"outage_id": "out_20261216T140000Z", "gap_start_utc": HEARTBEAT, "gap_end_utc": NOW, "basis": "heartbeat", "status": "RUNNING"}
    )
    _reconcile_at(t, NOW + dt.timedelta(hours=2))
    assert t.runs == [] and [r[1] for r in _outages(t.store)] == ["RUNNING"]


@pytest.mark.parametrize("final", ["FAILED", "PARTIAL"])
def test_failed_or_partial_outage_retried_three_times_an_hour_apart(tmp_path, monkeypatch, final):
    t = _setup(tmp_path, monkeypatch, final_status=final)
    t.w.check_exits_once()  # gap 14:00-15:00, PENDING with the reconnect snapshot's time
    t.w.reconcile_once()
    _drain(t.w)
    assert len(t.runs) == 1
    first_after = t.captures[-1]["after_from"]
    assert first_after is not None and first_after < NOW  # the reconnect snapshot, before the gap end

    _reconcile_at(t, NOW + dt.timedelta(minutes=59))  # less than an hour after the run ended: no retry
    assert len(t.runs) == 1 and _outage_row(t.store, "out_20261216T140000Z")["status"] == final
    for n in (1, 2, 3):
        _reconcile_at(t, NOW + dt.timedelta(hours=n))
        assert len(t.runs) == 1 + n
        row = _outage_row(t.store, "out_20261216T140000Z")
        assert row["status"] == final and int(row["retry_count"]) == n
        assert settings.parse_utc(row["last_retry_utc"]) == NOW + dt.timedelta(hours=n)
        assert t.captures[-1]["after_from"] == first_after  # the reconnect snapshot, not the gap end
        _reconcile_at(t, NOW + dt.timedelta(hours=n, minutes=30))  # not an hour after the last attempt
        assert len(t.runs) == 1 + n
    _reconcile_at(t, NOW + dt.timedelta(hours=10))
    assert len(t.runs) == 4  # at most 3 retries
    assert [(w[0], w[1]) for w in _windows(t.runs)] == [(HEARTBEAT, NOW)] * 4


def test_done_outage_is_never_retried(tmp_path, monkeypatch):
    t = _setup(tmp_path, monkeypatch)
    t.w.check_exits_once()
    t.w.reconcile_once()
    _drain(t.w)
    _reconcile_at(t, NOW + dt.timedelta(hours=5))
    assert len(t.runs) == 1 and [r[1] for r in _outages(t.store)] == ["DONE"]


def test_manual_outages_are_never_requeued_by_the_worker(tmp_path, monkeypatch):
    """The manual command's outages (basis manual) are its own: a RUNNING one may be in flight in that process, and a
    PARTIAL one (cache-only, possibly --force over up-time) is retried by hand, never by the worker (fail closed)."""
    t = _setup(tmp_path, monkeypatch, heartbeat=NOW - dt.timedelta(minutes=1))
    for oid, status in (("out_20261216T100000Z", "RUNNING"), ("out_20261216T110000Z", "PARTIAL"), ("out_20261216T120000Z", "FAILED")):
        start = settings.parse_utc(f"2026-12-16T{oid[13:15]}:00:00+00:00")
        t.store.upsert_outage(
            {
                "outage_id": oid,
                "gap_start_utc": start,
                "gap_end_utc": start + dt.timedelta(minutes=30),
                "basis": "manual",
                "status": status,
                "updated_utc": NOW - dt.timedelta(hours=5),
            }
        )
    _reconcile_at(t, NOW)
    _reconcile_at(t, NOW + dt.timedelta(hours=3))
    assert t.runs == []
    assert [r[1] for r in _outages(t.store)] == ["RUNNING", "PARTIAL", "FAILED"]
