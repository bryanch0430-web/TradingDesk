"""Phase 1 review fixes A1-A7: fail-closed lease fence, heartbeat renewal, startup under finally, narrow stuck-order
recovery, final pre-transmit verify, per-order refusal handling, reconcile CLI refusal. Offline: mocks + tmp SQLite."""

from __future__ import annotations

import datetime as dt
import json
import threading
import time
from decimal import Decimal
from types import SimpleNamespace

import pytest

from event_desk import __main__ as cli
from event_desk import authz, ibkr, lease, risk, settings, worker
from event_desk import store as store_mod
from event_desk.data import Bar
from event_desk.data_freshness import Freshness
from event_desk.market_data import MarketDataService, Quote

D = Decimal
UTC = dt.timezone.utc
NOW = dt.datetime(2026, 12, 7, 15, 0, tzinfo=UTC)  # Monday 10:00 ET, regular session


class _Clock:
    def __init__(self, now: dt.datetime):
        self.now = now

    def __call__(self) -> dt.datetime:
        return self.now


class _MockIB:
    """Paper gateway double. `on_qualify` runs inside qualifyContracts (between the first and the final fence)."""

    def __init__(self, on_qualify=None):
        self.placed: list[tuple] = []
        self.on_qualify = on_qualify
        self._handlers: list = []

    @property
    def errorEvent(self):
        handlers = self._handlers

        class _Hook:
            def __iadd__(self, fn):
                handlers.append(fn)
                return self

        return _Hook()

    def connect(self, *_a, **_k):
        return None

    def managedAccounts(self):
        return ["DU1234567"]

    def openTrades(self):
        return []

    def trades(self):  # ib_async: every trade of the session; this double has no Inactive order
        return list(self.openTrades())

    def fills(self):
        return []

    def qualifyContracts(self, *contracts):
        if self.on_qualify is not None:
            self.on_qualify()
        return list(contracts)

    def placeOrder(self, contract, order):
        self.placed.append((contract.symbol, order))
        order.orderId = 900 + len(self.placed)
        return SimpleNamespace(order=order, orderStatus=SimpleNamespace(status="Submitted"), log=[], fills=[])

    def sleep(self, _s):
        return None

    def disconnect(self):
        return None


def _cfg():
    cfg = settings.load()
    cfg["execution"]["mode"] = "paper_submit"
    cfg["execution"]["paper_account"] = "DU1234567"
    cfg["llm"]["require_tool_before_trade"] = False
    cfg["llm"]["risk_review"] = {"enabled": False}
    cfg["news"]["rss"] = []
    cfg["news"]["sec_edgar"]["enabled"] = False
    cfg["news"]["finnhub"]["enabled"] = False
    cfg["macro"]["enabled"] = False
    cfg["mtf"]["scan_enabled"] = False
    return cfg


def _bars(n=45, px="40.00"):
    out, d = [], dt.date(2026, 10, 1)
    while len(out) < n:
        if d.weekday() < 5:
            p = D(px)
            out.append(Bar(d, p, p + D("0.50"), p - D("0.50"), p, D("200000")))
        d += dt.timedelta(days=1)
    return out


def _snap(now: dt.datetime, *, nlv="100000", avail="50000"):
    return {
        "source": "ibkr_paper",
        "account": "DU****567",
        "account_exact": "DU1234567",
        "port": 4002,
        "taken_utc": now.isoformat(timespec="seconds"),
        "connection_status": "CONNECTED",
        "readonly_only": False,
        "values": {"NetLiquidation": nlv, "AvailableFunds": avail, "TotalCashValue": avail},
        "currency_info": {"base_currency": "USD", "fx_base_per_usd": "1", "native_values": {}},
        "positions": [],
        "open_orders": [],
        "fx_rates": {},
    }


def _md(store, cfg, clock):
    return MarketDataService(
        store=store,
        quote_fetcher=lambda s: Quote(s, D("39.98"), D("40.00"), D("39.99"), clock(), "ibkr_paper", False, True, freshness=Freshness.LIVE),
        daily_bars_override={e.symbol: _bars() for e in cfg["etfs"]},
    )


def _approve(store, cfg, clock, tmp_path, *, rid="res_a", sym="SOXL"):
    snap = _snap(clock())
    store.save_holdings_snapshot(snap)
    rk = risk.evaluate_and_reserve(
        research_run={"research_id": rid, "status": "OK", "started_utc": clock().isoformat(timespec="seconds")},
        event={"event_id": f"ev_{rid}", "event_type": "NEWS", "source": "cnbc_top", "payload": {}},
        proposals=[{"symbol": sym, "action": "BUY", "size_pct": 5, "holding_days": 5, "stop_pct": 5}],
        holdings_snapshot=snap,
        market_data=_md(store, cfg, clock),
        store=store,
        cfg=cfg,
        now_utc=clock(),
        baseline_path=tmp_path / "baseline.json",
    )
    assert rk["intents"], rk
    intent = rk["intents"][0]
    assert store.get_order(intent.order_ref)["status"] == "PENDING_SEND"
    return intent


def _executor(ib, clock, cfg, tmp_path, *, lease_checker=None):
    return ibkr.PaperExecutor(
        port=4002,
        expected_account="DU1234567",
        ib_factory=lambda: ib,
        clock=clock,
        kill_switch_path=tmp_path / "STOP_ORDERS",
        baseline_path=tmp_path / "baseline.json",
        cfg=cfg,
        lease_checker=lease_checker,
        wait_seconds=0,
    )


class _FakeExecutor:
    """Executor double for worker-level tests: no broker; records calls; has its own submit lock."""

    def __init__(self, clock, *, reconcile_error: Exception | None = None):
        self.clock = clock
        self.lease_checker = None
        self.reconcile_error = reconcile_error
        self.calls: list[str] = []
        self._lock = threading.RLock()

    def submit_lock(self):
        return self._lock

    def reconcile_orders(self, _store):
        self.calls.append("reconcile")
        if self.reconcile_error is not None:
            raise self.reconcile_error
        return {"status": "OK"}

    def fetch_snapshot(self, probe_writable=False):
        return _snap(self.clock())


def _worker(store, cfg, clock, executor, tmp_path, **kw):
    return worker.DeskWorker(
        cfg=cfg,
        store=store,
        market_data=_md(store, cfg, clock),
        executor=executor,
        llm_caller=lambda *_a, **_k: {
            "text": json.dumps({"final": {"outcome": "OK", "market_view": "hold", "decisions": []}}),
            "models": ["m"],
        },
        clock=clock,
        kill_switch_path=tmp_path / "STOP_ORDERS",
        baseline_path=tmp_path / "baseline.json",
        **kw,
    )


def _create_pending(store, ref, *, created: dt.datetime, sym="SOXL"):
    store.reserve_and_create_order(
        _test_only_skip_buy_caps=True,  # a direct store call: the Phase 4 caps are tested elsewhere
        risk_row={
            "risk_id": f"rk_{ref}",
            "research_id": f"res_{ref}",
            "event_id": f"ev_{ref}",
            "intent_key": f"ik_{ref}",
            "symbol": sym,
            "action": "BUY",
            "execution_policy": "INTRADAY_LMT",
            "checked_utc": created,
            "reasons": [],
        },
        intent_key=f"ik_{ref}",
        order_ref=ref,
        account_masked="DU****567",
        port=4002,
        symbol=sym,
        action="BUY",
        order_type="LMT",
        tif="DAY",
        sizing_price=D("40"),
        decision_ref_price=D("40"),
        limit_price=D("40.10"),
        nlv=D("100000"),
        available_funds=D("50000"),
        held_qty=D("0"),
        broker_open_orders=[],
        requested_size_pct=D("1"),
        proposed_qty=None,
        max_symbol_pct=25,
        max_total_buy_pct=100,
        now_utc=created,
        cancel_after_utc=created + dt.timedelta(seconds=90),
        target_session_date=None,
    )
    assert store.get_order(ref)["status"] == "PENDING_SEND"


# ---------------------------------------------------------------- A1


def test_a1_executor_without_lease_checker_refuses_submit(tmp_path):
    cfg, clock = _cfg(), _Clock(NOW)
    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        intent = _approve(store, cfg, clock, tmp_path)
        ib = _MockIB()
        ex = _executor(ib, clock, cfg, tmp_path, lease_checker=None)
        with pytest.raises(lease.LeaseLost):
            ex.submit_order(intent, store)
        assert ib.placed == []
        assert store.get_order(intent.order_ref)["status"] == "PENDING_SEND"  # untouched, recoverable


def test_a1_release_keeps_checker_and_fence_refuses_after_release(tmp_path):
    cfg, clock = _cfg(), _Clock(NOW)
    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        intent = _approve(store, cfg, clock, tmp_path)
        ib = _MockIB()
        ex = _executor(ib, clock, cfg, tmp_path)
        w = _worker(store, cfg, clock, ex, tmp_path)
        w.acquire_lease()
        assert ex.lease_checker == w.assert_lease_held
        assert w.release_lease() is True
        assert ex.lease_checker == w.assert_lease_held  # never cleared
        with pytest.raises(lease.LeaseLost):
            ex.submit_order(intent, store)
        assert ib.placed == []


def test_a1_shutdown_during_inflight_submit_fences_it_and_releases_after(tmp_path):
    cfg, clock = _cfg(), _Clock(NOW)
    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        intent = _approve(store, cfg, clock, tmp_path)
        entered, gate = threading.Event(), threading.Event()

        def on_qualify():
            entered.set()
            assert gate.wait(10)

        ib = _MockIB(on_qualify=on_qualify)
        ex = _executor(ib, clock, cfg, tmp_path)
        w = _worker(store, cfg, clock, ex, tmp_path)
        w.acquire_lease()
        errors: list[BaseException] = []

        def do_submit():
            try:
                ex.submit_order(intent, store)
            except BaseException as exc:  # noqa: BLE001 - collected for the assertion below
                errors.append(exc)

        t_submit = threading.Thread(target=do_submit)
        t_submit.start()
        assert entered.wait(10)  # the submit passed its first fence and is inside connect/qualify

        released: list[bool] = []
        t_stop = threading.Thread(target=lambda: released.append(w.release_lease(drain_timeout_s=10)))
        t_stop.start()
        deadline = time.monotonic() + 10
        while w.active_lease is not None and time.monotonic() < deadline:
            time.sleep(0.01)
        assert w.active_lease is None
        time.sleep(0.05)
        assert released == []  # still draining: the DB lease is not released while a submit is in flight
        assert store.current_worker_lease()["released_utc"] is None
        gate.set()
        t_submit.join(10)
        t_stop.join(10)

        assert ib.placed == []  # the final fence refused it
        assert len(errors) == 1 and isinstance(errors[0], lease.LeaseLost)
        assert released == [True]
        assert store.current_worker_lease()["released_utc"] is not None
        row = store.get_order(intent.order_ref)
        assert row["status"] == "PENDING_SEND"  # not lost: the next startup moves it to PENDING_RECONCILE
        store.recover_uncertain_orders(clock(), grace_seconds=0)
        assert store.get_order(intent.order_ref)["status"] == "PENDING_RECONCILE"


# ---------------------------------------------------------------- A2


def test_a2_heartbeat_keeps_lease_alive_through_a_slow_once_pass(tmp_path):
    cfg = _cfg()
    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        ex = _FakeExecutor(settings.utcnow)
        w = _worker(store, cfg, settings.utcnow, ex, tmp_path, lease_ttl_seconds=1.0, lease_renew_seconds=0.05)
        held_after_slow_step: list[bool] = []

        def slow_prices(*_a, **_k):
            time.sleep(1.6)  # longer than the 1 s TTL
            try:
                w.assert_lease_held()
                held_after_slow_step.append(True)
            except lease.LeaseLost:
                held_after_slow_step.append(False)
            return {"target": "x", "skipped": True, "updated": [], "report": {}}

        w.refresh_daily_prices_once = slow_prices  # type: ignore[method-assign]
        w.run_forever(once=True, no_submit=True)
        assert held_after_slow_step == [True]
        assert w._hb_thread is None  # heartbeat stopped before release
        assert store.current_worker_lease()["released_utc"] is not None


def test_a2_lease_lost_in_heartbeat_closes_fence_and_main_loop_exits(tmp_path):
    cfg = _cfg()
    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        ex = _FakeExecutor(settings.utcnow)
        w = _worker(store, cfg, settings.utcnow, ex, tmp_path, lease_ttl_seconds=30.0, lease_renew_seconds=0.05)
        calls = {"n": 0}

        def sleep_fn(_s):
            calls["n"] += 1
            if calls["n"] == 1:  # another instance takes the row over
                with store._lock:  # the heartbeat shares this connection: never write inside its transaction
                    store._conn.execute("UPDATE worker_lease SET worker_instance_id = 'thief', lease_generation = lease_generation + 1")
            if calls["n"] > 400:
                raise AssertionError("main loop did not stop after the lease was lost")
            time.sleep(0.02)

        with pytest.raises(lease.LeaseLost):
            w.run_forever(once=False, no_submit=True, sleep_fn=sleep_fn)
        assert w.active_lease is None
        with pytest.raises(lease.LeaseLost):
            w.assert_lease_held()
        assert store.current_worker_lease()["worker_instance_id"] == "thief"  # never re-acquired


# ---------------------------------------------------------------- A3


def test_a3_startup_reconcile_failure_releases_lease_and_processes_nothing(tmp_path):
    cfg = _cfg()
    clock = _Clock(NOW)
    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        ex = _FakeExecutor(clock, reconcile_error=RuntimeError("gateway down"))
        w = _worker(store, cfg, clock, ex, tmp_path)
        processed: list[int] = []
        w.process_pending_events = lambda **_k: processed.append(1) or []  # type: ignore[method-assign]
        with pytest.raises(RuntimeError, match="gateway down"):
            w.run_forever(once=True, no_submit=True)
        assert processed == []
        assert store.current_worker_lease()["released_utc"] is not None
        w2 = _worker(store, cfg, clock, _FakeExecutor(clock), tmp_path)
        w2.acquire_lease()  # the lease was released: a new worker can start
        w2.release_lease()


# ---------------------------------------------------------------- A4


def test_a4_live_lmt_past_cancel_after_is_not_flipped_by_reconcile(tmp_path):
    cfg, clock = _cfg(), _Clock(NOW)
    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        _create_pending(store, "desk:res_live:SOXL:BUY", created=NOW - dt.timedelta(minutes=10))
        store.update_order_state("desk:res_live:SOXL:BUY", status="SUBMITTED", broker_order_id=7)
        w = _worker(store, cfg, clock, _FakeExecutor(clock), tmp_path)
        w.reconcile_once()
        assert store.get_order("desk:res_live:SOXL:BUY")["status"] == "SUBMITTED"  # the executor's reconcile decides


def test_a4_pending_send_recovery_only_flips_unsendable_rows(tmp_path):
    cfg, clock = _cfg(), _Clock(NOW)
    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        old = NOW - dt.timedelta(minutes=5)
        for ref in ("desk:r_valid:SOXL:BUY", "desk:r_expired:SOXL:BUY", "desk:r_noauth:SOXL:BUY", "desk:r_fresh:SOXL:BUY"):
            _create_pending(store, ref, created=old if ref != "desk:r_fresh:SOXL:BUY" else NOW - dt.timedelta(seconds=10))
        for ref, exp in (("desk:r_valid:SOXL:BUY", NOW + dt.timedelta(seconds=30)), ("desk:r_expired:SOXL:BUY", NOW - dt.timedelta(seconds=61))):
            auth_id = f"auth_{ref[7:14]}"
            store._conn.execute(
                "INSERT INTO trade_authorizations (auth_id, order_ref, intent_key, symbol, action, quantity, order_type, tif,"
                " limit_price, source_mode, config_hash, position_epoch, snapshot_id, quote_id, risk_check_id, issued_utc,"
                " expires_utc) VALUES (?, ?, 'ik', 'SOXL', 'BUY', 1, 'LMT', 'DAY', '40.10', 'live', 'h', NULL, 's', 'q', 'r', ?, ?)",
                (auth_id, ref, old.isoformat(), exp.isoformat()),
            )
            store._conn.execute("UPDATE orders SET auth_id = ? WHERE order_ref = ?", (auth_id, ref))
        w = _worker(store, cfg, clock, _FakeExecutor(clock), tmp_path)
        w.reconcile_once()
        st = {
            r: store.get_order(r)["status"]
            for r in ("desk:r_valid:SOXL:BUY", "desk:r_expired:SOXL:BUY", "desk:r_noauth:SOXL:BUY", "desk:r_fresh:SOXL:BUY")
        }
        assert st == {
            "desk:r_valid:SOXL:BUY": "PENDING_SEND",  # can still be sent: untouched
            "desk:r_expired:SOXL:BUY": "PENDING_RECONCILE",
            "desk:r_noauth:SOXL:BUY": "PENDING_RECONCILE",
            "desk:r_fresh:SOXL:BUY": "PENDING_SEND",  # inside the grace
        }


def test_a4_periodic_recovery_waits_for_the_submit_lock(tmp_path):
    cfg, clock = _cfg(), _Clock(NOW)
    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        _create_pending(store, "desk:r_noauth:SOXL:BUY", created=NOW - dt.timedelta(minutes=5))
        ex = _FakeExecutor(clock)
        w = _worker(store, cfg, clock, ex, tmp_path)
        done = threading.Event()
        ex.submit_lock().acquire()  # a submit is in progress
        try:
            t = threading.Thread(target=lambda: (w.reconcile_once(), done.set()))
            t.start()
            assert not done.wait(0.3)
            assert store.get_order("desk:r_noauth:SOXL:BUY")["status"] == "PENDING_SEND"
        finally:
            ex.submit_lock().release()
        assert done.wait(10)
        t.join(10)
        assert store.get_order("desk:r_noauth:SOXL:BUY")["status"] == "PENDING_RECONCILE"


# ---------------------------------------------------------------- A5


def _submit_with_hook(tmp_path, hook_factory):
    cfg, clock = _cfg(), _Clock(NOW)
    store = store_mod.DeskStore(tmp_path / "desk.db")
    intent = _approve(store, cfg, clock, tmp_path)
    ib = _MockIB(on_qualify=hook_factory(store, clock, intent))
    ex = _executor(ib, clock, cfg, tmp_path, lease_checker=lambda _now: None)
    res = ex.submit_order(intent, store)
    return store, ib, intent, res


def test_a5_final_fence_refuses_intent_that_expired_during_connect(tmp_path):
    def hook(_store, clock, intent):
        return lambda: setattr(clock, "now", intent.expires_utc + dt.timedelta(seconds=1))

    store, ib, intent, res = _submit_with_hook(tmp_path, hook)
    try:
        assert ib.placed == []
        row = store.get_order(intent.order_ref)
        assert row["status"] == "BLOCKED" and "EXPIRED" in row["messages"][0]
        assert res["status"] == "BLOCKED"
        assert intent.order_ref not in {o["order_ref"] for o in store.list_open_or_reconcile_orders()}  # reservation freed
    finally:
        store.close()


def test_a5_final_fence_refuses_on_drawdown_seen_during_connect(tmp_path):
    (tmp_path / "baseline.json").write_text(json.dumps({"net_liquidation": "100000", "taken_utc": NOW.isoformat()}), encoding="utf-8")

    def hook(store, clock, _intent):
        return lambda: store.save_holdings_snapshot(_snap(clock(), nlv="60000", avail="20000"))

    store, ib, intent, _res = _submit_with_hook(tmp_path, hook)
    try:
        assert ib.placed == []
        row = store.get_order(intent.order_ref)
        assert row["status"] == "BLOCKED" and "DRAWDOWN_HALT" in row["messages"][0]
    finally:
        store.close()


def test_a5_final_fence_leaves_a_row_that_left_pending_send_untouched(tmp_path):
    def hook(store, _clock, intent):
        return lambda: store.update_order_state(intent.order_ref, status="PENDING_RECONCILE")

    store, ib, intent, _res = _submit_with_hook(tmp_path, hook)
    try:
        assert ib.placed == []
        assert store.get_order(intent.order_ref)["status"] == "PENDING_RECONCILE"
    finally:
        store.close()


# ---------------------------------------------------------------- A6


class _ScriptedSubmitExecutor(_FakeExecutor):
    def __init__(self, clock, script):
        super().__init__(clock)
        self.script = script  # order_ref -> exception to raise or None
        self.submitted: list[str] = []

    def submit_order(self, intent, _store):
        self.submitted.append(intent)
        exc = self.script.get(intent)
        if exc is not None:
            raise exc
        return {"order_ref": intent, "status": "SUBMITTED"}


def _a6_worker(tmp_path, monkeypatch, script):
    cfg, clock = _cfg(), _Clock(NOW)
    store = store_mod.DeskStore(tmp_path / "desk.db")
    refs = ["desk:r1:SOXL:BUY", "desk:r2:UPRO:BUY"]
    _create_pending(store, refs[0], created=NOW)
    _create_pending(store, refs[1], created=NOW, sym="UPRO")
    monkeypatch.setattr(
        worker.agent,
        "run_research",
        lambda **_k: {"research_id": "res_a6", "status": "OK", "decisions": [{"action": "BUY", "symbol": "SOXL"}]},
    )
    monkeypatch.setattr(
        worker.risk,
        "evaluate_and_reserve",
        lambda **_k: {"orders": [{"order_ref": r} for r in refs], "intents_by_ref": {r: r for r in refs}},
    )
    ex = _ScriptedSubmitExecutor(clock, script)
    w = _worker(store, cfg, clock, ex, tmp_path)
    return store, w, ex, refs


def test_a6_authorization_error_blocks_that_order_and_continues(tmp_path, monkeypatch):
    refs = ["desk:r1:SOXL:BUY", "desk:r2:UPRO:BUY"]
    store, w, ex, _ = _a6_worker(tmp_path, monkeypatch, {refs[0]: authz.AuthorizationError("ORDER_ROW_MISMATCH", "tampered")})
    try:
        out = w.process_event({"event_id": "ev_a6", "event_type": "NEWS", "source": "cnbc_top", "payload": {}})
        assert ex.submitted == refs  # the second order was still submitted
        r1 = store.get_order(refs[0])
        assert r1["status"] == "BLOCKED" and "ORDER_ROW_MISMATCH" in r1["messages"][0]
        assert [o["order_ref"] for o in out["orders"]] == [refs[1]]
    finally:
        store.close()


def test_a6_lease_lost_stops_the_loop_and_leaves_rows_for_recovery(tmp_path, monkeypatch):
    refs = ["desk:r1:SOXL:BUY", "desk:r2:UPRO:BUY"]
    store, w, ex, _ = _a6_worker(tmp_path, monkeypatch, {refs[0]: lease.LeaseLost("gone")})
    try:
        with pytest.raises(lease.LeaseLost):
            w.process_event({"event_id": "ev_a6", "event_type": "NEWS", "source": "cnbc_top", "payload": {}})
        assert ex.submitted == [refs[0]]  # nothing more was sent
        assert [store.get_order(r)["status"] for r in refs] == ["PENDING_SEND", "PENDING_SEND"]
    finally:
        store.close()


# ---------------------------------------------------------------- A7


def test_a7_reconcile_cli_refuses_while_a_worker_lease_is_live(tmp_path, monkeypatch):
    constructed: list[int] = []

    class _NoExecutor:
        def __init__(self, *a, **k):
            constructed.append(1)

        def reconcile_orders(self, _store):
            return {"status": "OK"}

        def fetch_snapshot(self, probe_writable=False):
            return _snap(settings.utcnow())

    monkeypatch.setattr(cli.ibkr, "PaperExecutor", _NoExecutor)
    with store_mod.DeskStore(settings.DB_PATH) as store:
        held = store.acquire_worker_lease(worker_instance_id="other", ttl_seconds=90, now_utc=settings.utcnow(), pid=4242)
    lines: list[str] = []
    assert cli.reconcile_cmd(out=lines.append) == 2
    assert constructed == [] and "Refused reconcile" in lines[0]

    with store_mod.DeskStore(settings.DB_PATH) as store:
        store.release_worker_lease(held, now_utc=settings.utcnow())
    lines.clear()
    assert cli.reconcile_cmd(out=lines.append) == 0
    assert constructed == [1]


# ---------------------------------------------------------------- F1: pre-transmit failure releases the reservation


@pytest.mark.parametrize("failing", ["qualifyContracts", "openTrades", "fills"])
def test_f1_pre_transmit_error_blocks_the_row_and_frees_the_reservation(tmp_path, failing):
    cfg, clock = _cfg(), _Clock(NOW)
    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        intent = _approve(store, cfg, clock, tmp_path)
        ib = _MockIB()

        def _timeout(*_a, **_k):
            raise TimeoutError(f"{failing} timed out")

        setattr(ib, failing, _timeout)
        ex = _executor(ib, clock, cfg, tmp_path, lease_checker=lambda _now: None)
        with pytest.raises(TimeoutError):
            ex.submit_order(intent, store)
        assert ib.placed == []
        row = store.get_order(intent.order_ref)
        assert row["status"] == "BLOCKED" and "TimeoutError" in row["messages"][0]
        assert intent.order_ref not in {o["order_ref"] for o in store.list_open_or_reconcile_orders()}  # reservation freed


def test_f1_error_after_place_order_still_marks_pending_reconcile(tmp_path):
    cfg, clock = _cfg(), _Clock(NOW)
    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        intent = _approve(store, cfg, clock, tmp_path)
        ib = _MockIB()

        def _drop(*_a, **_k):
            raise ConnectionError("socket closed during placeOrder")

        ib.placeOrder = _drop
        ex = _executor(ib, clock, cfg, tmp_path, lease_checker=lambda _now: None)
        res = ex.submit_order(intent, store)
        assert res["status"] == "PENDING_RECONCILE"
        assert store.get_order(intent.order_ref)["status"] == "PENDING_RECONCILE"  # may have reached the broker: kept


def test_f1_worker_goes_on_with_the_next_order_after_a_broker_error(tmp_path, monkeypatch):
    refs = ["desk:r1:SOXL:BUY", "desk:r2:UPRO:BUY"]
    store, w, ex, _ = _a6_worker(tmp_path, monkeypatch, {refs[0]: TimeoutError("socket timeout")})
    try:
        out = w.process_event({"event_id": "ev_f1", "event_type": "NEWS", "source": "cnbc_top", "payload": {}})
        assert ex.submitted == refs  # the second approved order was still attempted
        assert [o["order_ref"] for o in out["orders"]] == [refs[1]]
        assert store.get_order(refs[0])["status"] == "PENDING_SEND"  # the worker never guesses; the executor decides
    finally:
        store.close()


def test_f1_error_after_the_broker_reported_the_ref_is_never_blocked(tmp_path, monkeypatch):
    cfg, clock = _cfg(), _Clock(NOW)
    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        intent = _approve(store, cfg, clock, tmp_path)
        ib = _MockIB()
        live = SimpleNamespace(order=SimpleNamespace(orderRef=intent.order_ref, orderId=5), orderStatus=SimpleNamespace(status="Submitted"))
        ib.openTrades = lambda: [live]  # the order is already at the broker (earlier run)
        real_update, failed = store.update_order_state, []

        def _locked_once(*a, **k):
            if not failed:
                failed.append(1)
                raise RuntimeError("database is locked")
            return real_update(*a, **k)

        monkeypatch.setattr(store, "update_order_state", _locked_once)
        ex = _executor(ib, clock, cfg, tmp_path, lease_checker=lambda _now: None)
        res = ex.submit_order(intent, store)
        assert ib.placed == []
        assert res["status"] == "PENDING_RECONCILE"
        assert store.get_order(intent.order_ref)["status"] == "PENDING_RECONCILE"  # reservation kept: it is live
        assert intent.order_ref in {o["order_ref"] for o in store.list_open_or_reconcile_orders()}


def test_f1_non_broker_error_while_connecting_blocks_the_row(tmp_path):
    cfg, clock = _cfg(), _Clock(NOW)
    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        intent = _approve(store, cfg, clock, tmp_path)
        ib = _MockIB()

        def _sock(*_a, **_k):
            raise OSError("socket reset in managedAccounts")

        ib.managedAccounts = _sock
        ex = _executor(ib, clock, cfg, tmp_path, lease_checker=lambda _now: None)
        with pytest.raises(OSError):
            ex.submit_order(intent, store)
        assert ib.placed == []
        row = store.get_order(intent.order_ref)
        assert row["status"] == "BLOCKED" and "OSError" in row["messages"][0]


# ---------------------------------------------------------------- F2: active_lease read once


def test_f2_assert_lease_held_reads_active_lease_once(tmp_path):
    cfg, clock = _cfg(), _Clock(NOW)
    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        w = _worker(store, cfg, clock, _FakeExecutor(clock), tmp_path)
        held = w.acquire_lease()
        reads: list[int] = []

        class _Racy(worker.DeskWorker):
            @property
            def active_lease(self):  # another thread clears the lease right after the first read
                reads.append(1)
                return held if len(reads) == 1 else None

            @active_lease.setter
            def active_lease(self, _v):
                pass

        w.__class__ = _Racy
        try:
            w.assert_lease_held()  # the lease read once is valid: no AttributeError on a cleared second read
        finally:
            w.__class__ = worker.DeskWorker
        assert reads == [1]
        w.release_lease()


# ---------------------------------------------------------------- F3: heartbeat through the store connection


def test_f3_heartbeat_renews_through_the_store_without_a_second_connection(tmp_path, monkeypatch):
    import sqlite3

    cfg = _cfg()
    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        w = _worker(store, cfg, settings.utcnow, _FakeExecutor(settings.utcnow), tmp_path, lease_ttl_seconds=30.0, lease_renew_seconds=0.02)
        w.acquire_lease()
        before = store.current_worker_lease()["renewed_utc"]
        opened: list[str] = []

        def _no_connect(*a, **_k):
            opened.append(str(a[0]) if a else "")
            raise sqlite3.OperationalError("no second connection allowed")

        monkeypatch.setattr(sqlite3, "connect", _no_connect)
        w.start_lease_heartbeat()
        try:
            deadline = time.monotonic() + 5
            while store.current_worker_lease()["renewed_utc"] == before and time.monotonic() < deadline:
                time.sleep(0.01)
        finally:
            w.stop_lease_heartbeat()
        assert opened == []
        assert store.current_worker_lease()["renewed_utc"] != before  # renewed through the store
        assert w._lease_lost_error is None and w.active_lease is not None
        w.release_lease()


# ---------------------------------------------------------------- F4: heartbeat stops on any BaseException


def test_f4_interrupt_during_drain_still_stops_the_heartbeat(tmp_path):
    cfg, clock = _cfg(), _Clock(NOW)

    class _InterruptedLock:
        def acquire(self, timeout=-1):
            raise KeyboardInterrupt  # a second Ctrl+C while draining

        def release(self):
            raise AssertionError("never acquired, must not be released")

    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        ex = _FakeExecutor(clock)
        ex.submit_lock = lambda: _InterruptedLock()
        w = _worker(store, cfg, clock, ex, tmp_path, lease_ttl_seconds=90.0, lease_renew_seconds=30.0)
        w.acquire_lease()
        w.start_lease_heartbeat()
        t = w._hb_thread
        with pytest.raises(KeyboardInterrupt):
            w.release_lease(drain_timeout_s=1)
        assert w._hb_thread is None and w._hb_stop.is_set()
        t.join(5)
        assert not t.is_alive()


# ---------------------------------------------------------------- F5: reconcile cancel needs the lease


class _ReconcileIB(_MockIB):
    def __init__(self, ref):
        super().__init__()
        self.cancelled: list[str] = []
        self.trade = SimpleNamespace(
            order=SimpleNamespace(orderRef=ref, orderId=7),
            orderStatus=SimpleNamespace(status="Submitted"),
        )

    def openTrades(self):
        return [self.trade]

    def cancelOrder(self, order):
        self.cancelled.append(order.orderRef)
        self.trade.orderStatus.status = "Cancelled"


@pytest.mark.parametrize("checker", ["lost", "none"])
def test_f5_reconcile_cancel_is_skipped_when_the_lease_is_lost(tmp_path, checker):
    cfg, clock = _cfg(), _Clock(NOW)
    ref = "desk:r_lmt:SOXL:BUY"
    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        _create_pending(store, ref, created=NOW - dt.timedelta(minutes=10))  # cancel_after long past
        store.update_order_state(ref, status="SUBMITTED", broker_order_id=7)

        def _lost(_now):
            raise lease.LeaseLost("gone")

        ib = _ReconcileIB(ref)
        ex = _executor(ib, clock, cfg, tmp_path, lease_checker=_lost if checker == "lost" else None)
        out = ex.reconcile_orders(store)
        if checker == "lost":
            assert ib.cancelled == [] and out["cancelled"] == 0
            assert store.get_order(ref)["status"] == "SUBMITTED"  # left as is
        else:  # no checker: the cancel is sent; schema v2 keeps the row CANCEL_REQUESTED until the broker confirms
            assert ib.cancelled == [ref] and out["cancel_requested"] == 1 and out["cancelled"] == 0
            assert store.get_order(ref)["status"] == "CANCEL_REQUESTED"
            assert ref in {o["order_ref"] for o in store.list_open_or_reconcile_orders()}  # reservation kept
            ex.reconcile_orders(store)  # next pass: the broker reports Cancelled
            row = store.get_order(ref)
            assert row["status"] == "CANCELLED" and row["terminal_confirmed_utc"] and ib.cancelled == [ref]


# ---------------------------------------------------------------- G2: read-only evidence after placeOrder


class _ErrAfterPlaceIB(_MockIB):
    """placeOrder succeeds, then the connection-wide error event fires with `err_req` (None = this order's id)."""

    def __init__(self, *, err_req=None, code=321, msg="Error validating request: Read-Only API mode", status="Submitted", log=()):
        super().__init__()
        self.err_req, self.code, self.msg, self.status, self.log = err_req, code, msg, status, list(log)

    def placeOrder(self, contract, order):
        self.placed.append((contract.symbol, order))
        order.orderId = 900 + len(self.placed)
        req = order.orderId if self.err_req is None else self.err_req
        for h in self._handlers:
            h(req, self.code, self.msg, contract)
        return SimpleNamespace(
            order=order,
            orderStatus=SimpleNamespace(status=self.status),
            log=[SimpleNamespace(message=m) for m in self.log],
            fills=[],
        )


def _g2_submit(tmp_path, ib):
    cfg, clock = _cfg(), _Clock(NOW)
    store = store_mod.DeskStore(tmp_path / "desk.db")
    intent = _approve(store, cfg, clock, tmp_path)
    assert store.active_reserved_notional() > 0
    res = _executor(ib, clock, cfg, tmp_path, lease_checker=lambda _now: None).submit_order(intent, store)
    assert len(ib.placed) == 1
    return store, intent, res


def _assert_kept_pending_reconcile(store, intent, res):
    assert res["status"] == "PENDING_RECONCILE"
    row = store.get_order(intent.order_ref)
    assert row["status"] == "PENDING_RECONCILE" and row["sent_utc"] and row["broker_order_id"] == 901
    assert intent.order_ref in {o["order_ref"] for o in store.list_open_or_reconcile_orders()}
    assert store.active_reserved_notional() > 0  # reservation still held


@pytest.mark.parametrize(
    "kw",
    [
        {"err_req": 7},  # a stray 321 for another request, order live
        {"err_req": 7, "status": "Inactive"},  # stray 321, even with a not-working status
        {"err_req": -1, "status": "Inactive"},  # connection-level error, never this order
        {"err_req": 7, "code": 2104, "msg": "market data farm: readonly mirror ok"},  # stray "read-only" text
        {"err_req": None, "status": "Submitted"},  # own 321 but the trade's own status says it is working: doubt
        {"err_req": None, "status": "PreSubmitted"},
    ],
)
def test_g2_readonly_evidence_not_tied_to_this_order_keeps_pending_reconcile(tmp_path, kw):
    store, intent, res = _g2_submit(tmp_path, _ErrAfterPlaceIB(**kw))
    try:
        _assert_kept_pending_reconcile(store, intent, res)
    finally:
        store.close()


@pytest.mark.parametrize(
    "kw",
    [
        {"err_req": None, "status": "Inactive"},  # 321 with reqId == this orderId
        {"err_req": None, "status": "Cancelled"},
        {"err_req": 7, "code": 2104, "msg": "ok", "status": "Inactive", "log": ["Read-Only API mode"]},  # own trade log
    ],
)
def test_g2_readonly_rejection_of_this_order_is_blocked(tmp_path, kw):
    store, intent, res = _g2_submit(tmp_path, _ErrAfterPlaceIB(**kw))
    try:
        assert res["status"] == "BLOCKED" and "唯讀" in res["messages"][0]
        assert store.get_order(intent.order_ref)["status"] == "BLOCKED"
        assert store.active_reserved_notional() == 0  # terminal: reservation released
    finally:
        store.close()


# ---------------------------------------------------------------- G3: LeaseLost from any thread stops claiming


def _g3_setup(tmp_path, monkeypatch, n_events=3):
    cfg, clock = _cfg(), _Clock(NOW)
    store = store_mod.DeskStore(tmp_path / "desk.db")
    ids = []
    for sym in ["SOXL", "UPRO", "TQQQ", "SPXL"][:n_events]:
        ok, ev_id = store.ingest_kline_alert_event(
            symbol=sym,
            bar_date="2026-12-04",
            alerts=[{"code": "BREAKOUT_20D", "bias": "bullish", "detail": "t"}],
            features={"close": "40"},
            now_utc=NOW,
            market_session="RTH",
        )
        assert ok
        ids.append(ev_id)
    w = _worker(store, cfg, clock, _FakeExecutor(clock), tmp_path)
    calls: list[str] = []
    lk = threading.Lock()

    def _research(**k):
        with lk:
            calls.append(k["event"]["event_id"])
            n = len(calls)
        if n == 1:
            raise lease.LeaseLost("submit fence: lease superseded")  # e.g. raised by the fence inside a pool thread
        deadline = time.monotonic() + 3.0
        while w._lease_lost_error is None and time.monotonic() < deadline:
            time.sleep(0.01)
        return {"research_id": f"res_g3_{n}", "status": "OK", "decisions": []}

    monkeypatch.setattr(worker.agent, "run_research", _research)
    return store, w, ids, calls


def test_g3_lease_lost_in_a_pool_thread_stops_claiming(tmp_path, monkeypatch):
    store, w, ids, calls = _g3_setup(tmp_path, monkeypatch)
    try:
        w.process_pending_events(max_workers=2, limit=10)
        assert len(calls) == 2  # the two in flight; the third event is never claimed
        assert isinstance(w._lease_lost_error, lease.LeaseLost) and w.active_lease is None
        pending = [i for i in ids if store.get_event(i)["status"] == "PENDING"]
        assert len(pending) == 1 and pending[0] not in calls
        with pytest.raises(lease.LeaseLost):
            w.process_pending_events(max_workers=2, limit=10)
        assert len(calls) == 2
    finally:
        store.close()


def test_g3_lease_lost_on_the_single_worker_path_stops_claiming(tmp_path, monkeypatch):
    store, w, ids, calls = _g3_setup(tmp_path, monkeypatch)
    try:
        with pytest.raises(lease.LeaseLost):
            w.process_pending_events(max_workers=1, limit=10)
        with pytest.raises(lease.LeaseLost):
            w.process_pending_events(max_workers=1, limit=10)
        with pytest.raises(lease.LeaseLost):
            w.raise_if_lease_lost()
        assert len(calls) == 1
        assert sum(store.get_event(i)["status"] == "PENDING" for i in ids) == 2
    finally:
        store.close()


# ---------------------------------------------------------------- G4: rows never attempted are released on abort


def _g4_worker(tmp_path, monkeypatch, *, fail_after_first_submit: Exception):
    refs = ["desk:r1:SOXL:BUY", "desk:r2:UPRO:BUY", "desk:r3:TQQQ:BUY"]
    store, w, ex, _ = _a6_worker(tmp_path, monkeypatch, {})
    _create_pending(store, refs[2], created=NOW, sym="TQQQ")
    # rows of THIS research (the a6 helper creates them under res_<ref>)
    store._conn.execute("UPDATE orders SET research_id = 'res_a6'")
    other = "desk:other:SPXL:BUY"
    _create_pending(store, other, created=NOW, sym="SPXL")  # another research's row: never touched
    monkeypatch.setattr(
        worker.risk,
        "evaluate_and_reserve",
        lambda **_k: {"orders": [{"order_ref": r} for r in refs], "intents_by_ref": {r: r for r in refs}},
    )
    real_latency = store.update_research_latency

    def _latency(*a, **k):
        real_latency(*a, **k)
        raise fail_after_first_submit

    monkeypatch.setattr(store, "update_research_latency", _latency)
    return store, w, ex, refs, other


def test_g4_abort_after_first_submit_blocks_only_never_attempted_rows(tmp_path, monkeypatch):
    store, w, ex, refs, other = _g4_worker(tmp_path, monkeypatch, fail_after_first_submit=RuntimeError("db hiccup"))
    try:
        with pytest.raises(RuntimeError):
            w.process_event({"event_id": "ev_g4", "event_type": "NEWS", "source": "cnbc_top", "payload": {}})
        assert ex.submitted == [refs[0]]
        assert store.get_order(refs[0])["status"] == "PENDING_SEND"  # passed to submit_order: never touched here
        for r in refs[1:]:
            row = store.get_order(r)
            assert row["status"] == "BLOCKED" and "未送出" in row["messages"][0]
        assert store.get_order(other)["status"] == "PENDING_SEND"
    finally:
        store.close()


def test_g4_lease_lost_abort_leaves_rows_for_recovery(tmp_path, monkeypatch):
    store, w, ex, refs, other = _g4_worker(tmp_path, monkeypatch, fail_after_first_submit=lease.LeaseLost("gone"))
    try:
        with pytest.raises(lease.LeaseLost):
            w.process_event({"event_id": "ev_g4", "event_type": "NEWS", "source": "cnbc_top", "payload": {}})
        assert [store.get_order(r)["status"] for r in [*refs, other]] == ["PENDING_SEND"] * 4
    finally:
        store.close()


def test_g4_risk_gate_raising_after_creating_rows_releases_them(tmp_path, monkeypatch):
    store, w, ex, refs, other = _g4_worker(tmp_path, monkeypatch, fail_after_first_submit=RuntimeError("unused"))

    def _boom(**_k):
        raise ValueError("risk gate crashed after reserving")

    monkeypatch.setattr(worker.risk, "evaluate_and_reserve", _boom)
    try:
        with pytest.raises(ValueError):
            w.process_event({"event_id": "ev_g4b", "event_type": "NEWS", "source": "cnbc_top", "payload": {}})
        assert ex.submitted == []
        assert [store.get_order(r)["status"] for r in refs] == ["BLOCKED"] * 3
        assert store.get_order(other)["status"] == "PENDING_SEND"
    finally:
        store.close()
