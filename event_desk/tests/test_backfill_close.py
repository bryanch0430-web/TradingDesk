"""Phase 1 P0 hardening: downtime backfill simulation never creates or submits real broker orders.

Pre-existing in-flight backfill close orders from prior versions still have their statuses synced and stuck
PENDING_SEND / expired LMT rows moved to PENDING_RECONCILE so reconcile resolves them and releases reservations.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from types import SimpleNamespace

import pytest

from event_desk import ibkr, worker
from event_desk import store as store_mod
from event_desk.data_freshness import Freshness
from event_desk.market_data import MarketDataService, Quote

UTC = dt.timezone.utc
IN_RTH = dt.datetime(2026, 12, 16, 16, 0, tzinfo=UTC)
AFTER_CLOSE = dt.datetime(2026, 12, 16, 22, 0, tzinfo=UTC)
BEFORE_CUTOFF = dt.datetime(2026, 12, 16, 14, 20, tzinfo=UTC)
REF = "desk:res_bf_1:TMF:SELL"


class _NeverSubmitExecutor:
    def __init__(self):
        self.calls: list[object] = []

    def submit_order(self, intent, store):  # pragma: no cover - backfill must never call submit_order
        self.calls.append(intent)
        raise AssertionError("send_backfill_closes_once must never call submit_order")

    def fetch_snapshot(self, probe_writable=False):  # pragma: no cover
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


def _snap(now, positions):
    return {
        "source": "ibkr_paper",
        "account": "DU****567",
        "port": 4002,
        "taken_utc": (now - dt.timedelta(seconds=30)).isoformat(timespec="seconds"),
        "connection_status": "CONNECTED",
        "readonly_only": False,
        "values": {"NetLiquidation": "100000", "AvailableFunds": "50000"},
        "positions": [{"symbol": s, "sec_type": "STK", "quantity": str(q), "avg_cost": "10"} for s, q in positions],
        "open_orders": [],
    }


def _setup(tmp_path, *, now=IN_RTH):
    store = store_mod.DeskStore(tmp_path / "desk.db")
    ex = _NeverSubmitExecutor()
    md = MarketDataService(
        store=store,
        quote_fetcher=lambda s: Quote(
            s, Decimal("39.98"), Decimal("40.00"), Decimal("39.99"), now, "ibkr_paper", False, True, freshness=Freshness.LIVE
        ),
        daily_bars_override={},
    )
    w = worker.DeskWorker(
        cfg=_cfg(),
        store=store,
        market_data=md,
        executor=ex,
        llm_caller=lambda *_: {"text": "{}", "models": ["m"]},
        clock=lambda: now,
        kill_switch_path=tmp_path / "STOP_ORDERS",
        baseline_path=tmp_path / "baseline.json",
    )
    return store, w, ex


def _seed_applied_row(store, sym="TMF", qty=79, *, research_id="res_bf_1"):
    return store.insert_downtime_exit(
        {
            "outage_id": "out_1",
            "symbol": sym,
            "reason_code": "EOD_EXIT",
            "ny_date": "2026-12-15",
            "quantity": str(qty),
            "status": "APPLIED",
            "decision": "SELL",
            "decision_utc": "2026-12-15T20:46:00+00:00",
            "fill_utc": "2026-12-15T20:50:00+00:00",
            "fill_price": "40.00",
            "fill_basis": "next_5m_open",
            "research_id": research_id,
        }
    )


def _create_legacy_close_order(
    store,
    *,
    status="PENDING_SEND",
    created_utc=IN_RTH,
    cancel_after_utc=None,
    order_type="LMT",
    attempt=1,
    row_id=1,
    intent_key=None,
    held=79,
):
    """An in-flight close order as an earlier version created it (attempt 1 owns REF, attempt n>1 owns REF:n)."""
    ref, intent = worker._bf_close_ids(row_id, "res_bf_1", "TMF", attempt)
    intent = intent_key or intent
    made = store.reserve_and_create_order(
        risk_row={
            "risk_id": store_mod.new_id("risk"),
            "research_id": "res_bf_1",
            "event_id": f"ev_bf_close_{attempt}",
            "intent_key": intent,
            "symbol": "TMF",
            "action": "SELL",
            "execution_policy": "INTRADAY_LMT" if order_type == "LMT" else "NEXT_SESSION_MOO",
            "checked_utc": created_utc,
            "reasons": [worker.BACKFILL_CLOSE_REASON],
        },
        intent_key=intent,
        order_ref=ref,
        account_masked="DU****567",
        port=4002,
        symbol="TMF",
        action="SELL",
        order_type=order_type,
        tif="DAY" if order_type == "LMT" else "OPG",
        sizing_price=Decimal("40"),
        decision_ref_price=Decimal("40"),
        limit_price=Decimal("39.90") if order_type == "LMT" else None,
        nlv=Decimal("100000"),
        available_funds=Decimal("50000"),
        held_qty=Decimal(held),
        broker_open_orders=[],
        requested_size_pct=Decimal("0"),
        proposed_qty=79,
        max_symbol_pct=25,
        max_total_buy_pct=100,
        now_utc=created_utc,
        cancel_after_utc=cancel_after_utc,
        target_session_date=None if order_type == "LMT" else "2026-12-17",
    )
    assert made["approved"], made
    if status == "RECONCILE_NOT_FOUND":  # schema v2 state machine: only reachable from PENDING_RECONCILE
        store.update_order_state(ref, status="PENDING_RECONCILE", broker_order_id=99)
    if status != "PENDING_SEND":
        assert store.update_order_state(ref, status=status, broker_order_id=99)
    return ref


def _desk_sell(store, now=IN_RTH, qty=None):
    """A fresh desk SELL through the same reservation as the live path: approved only when the shares are free."""
    return store.reserve_and_create_order(
        risk_row={
            "risk_id": store_mod.new_id("risk"),
            "research_id": "rL",
            "event_id": "evL",
            "intent_key": "evL:TMF:SELL",
            "symbol": "TMF",
            "action": "SELL",
            "execution_policy": "NEXT_SESSION_MOO",
            "checked_utc": now,
            "reasons": [],
        },
        intent_key="evL:TMF:SELL",
        order_ref="desk:rL:TMF:SELL",
        account_masked="DU****567",
        port=4002,
        symbol="TMF",
        action="SELL",
        order_type="MKT",
        tif="OPG",
        sizing_price=Decimal("10"),
        decision_ref_price=None,
        limit_price=None,
        nlv=Decimal("100000"),
        available_funds=Decimal("50000"),
        held_qty=Decimal(79),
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

    def trades(self):  # ib_async: every trade of the session (Inactive included)
        return []

    def fills(self):
        return []

    def reqExecutions(self):  # schema v2: an explicit execution read gives reconcile its execution coverage
        return []

    def positions(self, *_a):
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


def _no_orders_no_submit(store, ex):
    assert ex.calls == []
    assert store.list_orders() == []
    with store._lock:
        assert store._conn.execute("SELECT COUNT(*) FROM risk_checks").fetchone()[0] == 0


@pytest.mark.parametrize("now", [IN_RTH, AFTER_CLOSE, BEFORE_CUTOFF], ids=["rth", "after-close", "before-cutoff"])
@pytest.mark.parametrize("kill_switch", [False, True], ids=["switch-off", "kill-switch"])
@pytest.mark.parametrize("mode", ["paper_submit", "log_only"])
def test_send_backfill_closes_once_never_creates_or_submits_orders(tmp_path, now, kill_switch, mode):
    store, w, ex = _setup(tmp_path, now=now)
    w.cfg["execution"]["mode"] = mode
    if kill_switch:
        (tmp_path / "STOP_ORDERS").write_text("stop", encoding="utf-8")
    row_id = _seed_applied_row(store)
    store.save_holdings_snapshot(_snap(now, [("TMF", 79)]))

    for _ in range(2):  # a second pass must not create it either
        assert w.send_backfill_closes_once() == []

    _no_orders_no_submit(store, ex)
    row = store.list_downtime_exits()[0]
    assert row["id"] == row_id and row["close_order_ref"] is None and row["close_status"] is None


@pytest.mark.parametrize("disabled", ["backfill-off", "no-submit"])
def test_no_order_when_backfill_is_off_or_no_submit(tmp_path, disabled):
    store, w, ex = _setup(tmp_path, now=IN_RTH)
    if disabled == "backfill-off":
        w.cfg = _cfg(enabled=False)
    else:
        w._no_submit = True
    _seed_applied_row(store)
    store.save_holdings_snapshot(_snap(IN_RTH, [("TMF", 79)]))
    assert w.send_backfill_closes_once() == []
    _no_orders_no_submit(store, ex)


def test_check_exits_once_never_creates_orders(tmp_path):
    store, w, ex = _setup(tmp_path, now=IN_RTH)
    _seed_applied_row(store)
    store.save_holdings_snapshot(_snap(IN_RTH, [("TMF", 79)]))
    w.check_exits_once()
    _no_orders_no_submit(store, ex)


@pytest.mark.parametrize("mode", ["paper_submit", "log_only"])
def test_manual_backfill_force_never_creates_orders(tmp_path, monkeypatch, mode):
    from event_desk import alpaca, backfill, data, llm, mtf, settings

    forbidden_calls: list[str] = []  # recorded, not raised: run_backfill's broad except would swallow an AssertionError

    def _guard(name):
        def _record(*_a, **_k):
            forbidden_calls.append(name)
            raise RuntimeError(f"forbidden call: {name}")

        return _record

    db = tmp_path / "desk.db"
    cfg = _cfg(mode=mode)
    inside = dt.datetime(2026, 12, 15, 19, 0, tzinfo=UTC)
    with store_mod.DeskStore(db) as st:  # the desk was up inside the window, so --force is needed
        st.save_holdings_snapshot(_snap(inside, [("TMF", 79)]))
    monkeypatch.setattr(settings, "DB_PATH", db)
    monkeypatch.setattr(settings, "load", lambda *a, **k: cfg)
    monkeypatch.setattr(settings, "ensure_dirs", lambda: None)
    monkeypatch.setattr(worker, "configure_logging", lambda *a, **k: None)
    class _NoExecutor:
        def __init__(self, *a, **k):
            _guard("ibkr.PaperExecutor")()

    monkeypatch.setattr(ibkr, "PaperExecutor", _NoExecutor)
    monkeypatch.setattr(llm, "make_caller", _guard("llm.make_caller"))
    monkeypatch.setattr(alpaca, "make_fallbacks", _guard("alpaca.make_fallbacks"))
    monkeypatch.setattr(mtf, "fetch_yf_bars", _guard("mtf.fetch_yf_bars"))
    monkeypatch.setattr(data, "load", lambda sym: [])
    argv = ["--from=2026-12-15T18:10:53Z", "--to=2026-12-16T04:54:07Z"]

    assert backfill.backfill_cmd(argv, out=lambda _s: None) == 2  # refused without --force
    assert backfill.backfill_cmd([*argv, "--force"], out=lambda _s: None) == 0  # completes (status not DISABLED/FAILED) in both modes
    assert forbidden_calls == []

    with store_mod.DeskStore(db) as st:
        assert st.list_orders() == []
        # whatever rows exist (even APPLIED ones), the worker pass still creates and sends nothing
        ex = _NeverSubmitExecutor()
        w = worker.DeskWorker(
            cfg=cfg,
            store=st,
            market_data=MarketDataService(store=st, daily_bars_override={}),
            executor=ex,
            llm_caller=lambda *_: {"text": "{}", "models": ["m"]},
            clock=lambda: IN_RTH,
            kill_switch_path=tmp_path / "STOP_ORDERS",
            baseline_path=tmp_path / "baseline.json",
        )
        assert w.send_backfill_closes_once() == []
        _no_orders_no_submit(st, ex)


def test_preexisting_stuck_pending_send_close_recovers_to_pending_reconcile(tmp_path):
    t0 = IN_RTH - dt.timedelta(seconds=worker.BACKFILL_CLOSE_STUCK_GRACE_S + 5)
    store, w, ex = _setup(tmp_path, now=IN_RTH)
    _seed_applied_row(store)
    _create_legacy_close_order(store, status="PENDING_SEND", created_utc=t0)

    out = w.send_backfill_closes_once()

    assert out == [] and ex.calls == []
    order = store.get_order(REF)
    assert order["status"] == "PENDING_RECONCILE"
    row = store.list_downtime_exits()[0]
    assert row["close_order_ref"] == REF and row["close_status"] == "PENDING_RECONCILE"


def test_preexisting_expired_lmt_close_recovers_and_frees_reservation_on_reconcile(tmp_path):
    t0 = IN_RTH - dt.timedelta(seconds=90 + worker.BACKFILL_CLOSE_LMT_STUCK_GRACE_S + 10)
    store, w, ex = _setup(tmp_path, now=IN_RTH)
    _seed_applied_row(store)
    _create_legacy_close_order(
        store,
        status="SUBMITTED",
        created_utc=t0,
        cancel_after_utc=t0 + dt.timedelta(seconds=90),
        order_type="LMT",
    )

    w.send_backfill_closes_once()
    assert store.get_order(REF)["status"] == "PENDING_RECONCILE"

    class _FakeIB:
        def openTrades(self):
            return []

        def trades(self):  # ib_async: every trade of the session (Inactive included)
            return []

        def fills(self):
            return []

        def reqExecutions(self):  # schema v2: execution coverage for the not-listed resolution
            return []

        def positions(self, *_a):
            return []

        def disconnect(self):
            return None

    real_ex = ibkr.PaperExecutor(
        port=4002,
        expected_account="DU1234567",
        ib_factory=lambda: _FakeIB(),
        clock=lambda: IN_RTH,
        kill_switch_path=tmp_path / "STOP_ORDERS",
        baseline_path=tmp_path / "baseline.json",
        wait_seconds=0,
    )
    # Monkeypatch connect inside ibkr for offline reconcile check
    orig_connect = ibkr.connect
    try:
        ibkr.connect = lambda *_a, **_k: (_FakeIB(), "DU1234567")
        real_ex.reconcile_orders(store)
    finally:
        ibkr.connect = orig_connect

    assert store.get_order(REF)["status"] == "RECONCILE_NOT_FOUND"
    assert store.list_open_or_reconcile_orders() == []


# ---------------------------------------------------------------- status sync of pre-existing close orders


def _later(seconds):
    return IN_RTH + dt.timedelta(seconds=seconds)


def test_row_status_follows_the_order(tmp_path):
    store, w, ex = _setup(tmp_path)
    _seed_applied_row(store)
    ref = _create_legacy_close_order(store, status="SUBMITTED", order_type="MKT")
    assert w.send_backfill_closes_once() == []
    row = store.list_downtime_exits()[0]
    assert row["close_order_ref"] == ref and row["close_status"] == "SUBMITTED"

    store.update_order_state(ref, status="FILLED", completed_utc=IN_RTH, filled_qty=79, remaining_qty=0)
    w.send_backfill_closes_once()
    row = store.list_downtime_exits()[0]
    assert row["close_status"] == "FILLED"  # terminal status is copied too
    w.send_backfill_closes_once()
    assert store.list_downtime_exits()[0]["close_status"] == "FILLED"  # and stays put
    assert ex.calls == []


def test_blocked_close_is_synced_and_never_resent(tmp_path):
    store, w, ex = _setup(tmp_path)
    _seed_applied_row(store)
    ref = _create_legacy_close_order(store, status="BLOCKED", order_type="MKT")
    assert w.send_backfill_closes_once() == []
    assert store.list_downtime_exits()[0]["close_status"] == "BLOCKED"
    assert store.get_order(ref)["status"] == "BLOCKED"
    assert len(store.list_orders()) == 1 and ex.calls == []


def test_lost_row_write_is_adopted_without_creating_anything(tmp_path):
    store, w, ex = _setup(tmp_path)
    _seed_applied_row(store)
    ref = _create_legacy_close_order(store, status="SUBMITTED", order_type="MKT")  # the row never got its ref
    assert store.list_downtime_exits()[0]["close_order_ref"] is None
    w.send_backfill_closes_once()
    row = store.list_downtime_exits()[0]
    assert row["close_order_ref"] == ref and row["close_status"] == "SUBMITTED"
    assert len(store.list_orders()) == 1 and ex.calls == []


def test_row_without_an_order_or_research_id_is_left_alone(tmp_path):
    store, w, ex = _setup(tmp_path)
    _seed_applied_row(store)
    _seed_applied_row(store, sym="UVXY", research_id="")  # no research id: no ref can be derived
    assert w.send_backfill_closes_once() == []
    assert all(r["close_order_ref"] is None and r["close_status"] is None for r in store.list_downtime_exits())
    # a row that names a ref whose order is gone keeps what it has
    store.update_downtime_exit(1, close_order_ref="desk:gone:TMF:SELL", close_status="SUBMITTED")
    assert w.send_backfill_closes_once() == []
    row = store.list_downtime_exits()[0]
    assert row["close_order_ref"] == "desk:gone:TMF:SELL" and row["close_status"] == "SUBMITTED"
    assert store.list_orders() == []


def test_row_follows_the_latest_attempt_one_to_three(tmp_path):
    store, w, ex = _setup(tmp_path)
    _seed_applied_row(store)
    refs = []
    for attempt in (1, 2, 3):
        status = "CANCELLED" if attempt < 3 else "SUBMITTED"  # schema v2: a CANCELLED row never becomes FILLED
        refs.append(_create_legacy_close_order(store, status=status, order_type="MKT", attempt=attempt))
        w.send_backfill_closes_once()
        row = store.list_downtime_exits()[0]
        assert row["close_order_ref"] == refs[-1] and row["close_status"] == status
    assert refs == [REF, f"{REF}:2", f"{REF}:3"]
    store.update_order_state(refs[2], status="FILLED", completed_utc=IN_RTH, filled_qty=79, remaining_qty=0)
    w.send_backfill_closes_once()
    assert store.list_downtime_exits()[0]["close_status"] == "FILLED"
    assert len(store.list_orders()) == 3 and ex.calls == []


def test_attempt_after_the_third_is_never_looked_up(tmp_path):
    store, w, ex = _setup(tmp_path)
    _seed_applied_row(store)
    for attempt in (1, 2, 3):
        _create_legacy_close_order(store, status="CANCELLED", order_type="MKT", attempt=attempt)
    ref4 = f"{REF}:4"
    ref, intent = worker._bf_close_ids(1, "res_bf_1", "TMF", 4)
    assert ref == ref4 and intent == "backfill_close:1:4"
    _create_legacy_close_order(store, status="PENDING_SEND", order_type="MKT", attempt=4, created_utc=_later(-10_000))
    w.send_backfill_closes_once()
    assert store.list_downtime_exits()[0]["close_order_ref"] == f"{REF}:3"
    assert store.get_order(ref4)["status"] == "PENDING_SEND"  # not ours to touch, even stuck


def test_attempt_chain_stops_at_the_first_gap(tmp_path):
    store, w, ex = _setup(tmp_path)
    _seed_applied_row(store)
    _create_legacy_close_order(store, status="PENDING_SEND", order_type="MKT", attempt=2, created_utc=_later(-10_000))
    w.send_backfill_closes_once()
    row = store.list_downtime_exits()[0]
    assert row["close_order_ref"] is None and store.get_order(f"{REF}:2")["status"] == "PENDING_SEND"


@pytest.mark.parametrize("attempt", [1, 2])
def test_order_with_a_foreign_intent_key_is_never_adopted_or_moved(tmp_path, attempt):
    store, w, ex = _setup(tmp_path)
    _seed_applied_row(store)
    if attempt == 2:
        _create_legacy_close_order(store, status="CANCELLED", order_type="MKT", attempt=1)
    ref = _create_legacy_close_order(
        store, status="PENDING_SEND", order_type="MKT", attempt=attempt, intent_key="ev_live:TMF:SELL", created_utc=_later(-10_000)
    )  # a live order owns the ref
    w.send_backfill_closes_once()
    assert store.get_order(ref)["status"] == "PENDING_SEND"
    row = store.list_downtime_exits()[0]
    if attempt == 1:
        assert row["close_order_ref"] is None
    else:
        assert row["close_order_ref"] == REF  # attempt 2 is not ours: the row stays on attempt 1
    assert ex.calls == []


def test_another_downtime_exit_row_does_not_adopt_this_rows_order(tmp_path):
    store, w, ex = _setup(tmp_path)
    _seed_applied_row(store)  # row 1, owns REF with intent backfill_close:1
    with store._lock:  # row 2: same symbol and research (so the same ref), another day
        store._conn.execute("UPDATE downtime_exits SET ny_date = '2026-12-14' WHERE id = 1")
    _seed_applied_row(store, qty=10)
    assert len(store.list_downtime_exits()) == 2
    _create_legacy_close_order(store, status="SUBMITTED", order_type="MKT")
    w.send_backfill_closes_once()
    r1, r2 = store.list_downtime_exits()
    assert r1["close_order_ref"] == REF and r2["close_order_ref"] is None


# ---------------------------------------------------------------- stuck-order recovery boundaries (close orders only)


@pytest.mark.parametrize(
    ("age_s", "moved"),
    [(worker.BACKFILL_CLOSE_STUCK_GRACE_S - 1, False), (worker.BACKFILL_CLOSE_STUCK_GRACE_S, True)],
    ids=["inside-grace", "at-grace"],
)
def test_pending_send_close_boundary(tmp_path, age_s, moved):
    store, w, ex = _setup(tmp_path)
    _seed_applied_row(store)
    ref = _create_legacy_close_order(store, status="PENDING_SEND", created_utc=IN_RTH - dt.timedelta(seconds=age_s))
    w.send_backfill_closes_once()
    expect = "PENDING_RECONCILE" if moved else "PENDING_SEND"
    assert store.get_order(ref)["status"] == expect
    assert store.list_downtime_exits()[0]["close_status"] == expect
    assert ex.calls == []


@pytest.mark.parametrize("live_status", ["PRE_SUBMITTED", "SUBMITTED", "PARTIALLY_FILLED"])
@pytest.mark.parametrize(
    ("past_s", "moved"),
    [(worker.BACKFILL_CLOSE_LMT_STUCK_GRACE_S - 1, False), (worker.BACKFILL_CLOSE_LMT_STUCK_GRACE_S, True)],
    ids=["inside-grace", "at-grace"],
)
def test_active_lmt_close_cancel_after_plus_grace_boundary(tmp_path, live_status, past_s, moved):
    store, w, ex = _setup(tmp_path)
    _seed_applied_row(store)
    cancel_after = IN_RTH - dt.timedelta(seconds=past_s)
    ref = _create_legacy_close_order(
        store, status=live_status, created_utc=cancel_after - dt.timedelta(seconds=90), cancel_after_utc=cancel_after, order_type="LMT"
    )
    w.send_backfill_closes_once()
    expect = "PENDING_RECONCILE" if moved else live_status
    assert store.get_order(ref)["status"] == expect
    assert store.list_downtime_exits()[0]["close_status"] == expect


def test_active_close_before_its_cancel_after_is_left_alone(tmp_path):
    store, w, ex = _setup(tmp_path)
    _seed_applied_row(store)
    ref = _create_legacy_close_order(
        store, status="SUBMITTED", created_utc=IN_RTH, cancel_after_utc=IN_RTH + dt.timedelta(seconds=90), order_type="LMT"
    )
    w.send_backfill_closes_once()
    assert store.get_order(ref)["status"] == "SUBMITTED"


@pytest.mark.parametrize("kind", ["lmt-without-cancel-after", "opg-order"])
def test_active_close_without_a_cancel_after_clock_is_left_alone(tmp_path, kind):
    store, w, ex = _setup(tmp_path)
    _seed_applied_row(store)
    order_type = "LMT" if kind == "lmt-without-cancel-after" else "MKT"
    ref = _create_legacy_close_order(store, status="SUBMITTED", created_utc=_later(-100_000), order_type=order_type)
    w.send_backfill_closes_once()
    assert store.get_order(ref)["status"] == "SUBMITTED"


@pytest.mark.parametrize("terminal", ["FILLED", "CANCELLED", "REJECTED", "BLOCKED", "RECONCILE_NOT_FOUND", "PENDING_RECONCILE"])
def test_terminal_or_reconcile_close_is_not_rewritten(tmp_path, terminal):
    store, w, ex = _setup(tmp_path)
    _seed_applied_row(store)
    ref = _create_legacy_close_order(store, status=terminal, created_utc=_later(-100_000), order_type="MKT")
    before = store.get_order(ref)
    w.send_backfill_closes_once()
    after = store.get_order(ref)
    assert after["status"] == terminal and after["messages"] == before["messages"]


@pytest.mark.parametrize(
    "switch_off",
    [
        lambda w, tmp: setattr(w, "cfg", _cfg(enabled=False)),
        lambda w, tmp: setattr(w, "_no_submit", True),
        lambda w, tmp: (tmp / "STOP_ORDERS").write_text("stop", encoding="utf-8"),
    ],
    ids=["backfill-disabled", "no-submit", "kill-switch"],
)
def test_stuck_close_recovered_even_when_sending_is_off(tmp_path, switch_off):
    store, w, ex = _setup(tmp_path)
    _seed_applied_row(store)
    ref = _create_legacy_close_order(store, status="PENDING_SEND", created_utc=_later(-10 * worker.BACKFILL_CLOSE_STUCK_GRACE_S))
    switch_off(w, tmp_path)
    assert w.send_backfill_closes_once() == []
    assert store.get_order(ref)["status"] == "PENDING_RECONCILE"
    assert store.list_downtime_exits()[0]["close_status"] == "PENDING_RECONCILE"
    assert ex.calls == []


def test_sync_error_on_one_row_does_not_stop_the_others(tmp_path, monkeypatch, caplog):
    store, w, ex = _setup(tmp_path)
    _seed_applied_row(store)  # row 1
    _seed_applied_row(store, sym="UVXY", research_id="res_bf_2")  # row 2, no order
    real_get = store.get_order
    calls = {"n": 0}

    def flaky(ref):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("db busy")
        return real_get(ref)

    monkeypatch.setattr(store, "get_order", flaky)
    with caplog.at_level("ERROR", logger=worker.logger.name):
        assert w.send_backfill_closes_once() == []
    assert any("status sync failed for downtime exit 1" in r.getMessage() for r in caplog.records)
    assert calls["n"] > 1  # row 2 was still visited


# ---------------------------------------------------------------- reservations of pre-existing close orders


def test_stuck_pending_send_close_keeps_shares_reserved_until_reconcile_then_frees_them(tmp_path):
    store, w, ex = _setup(tmp_path)
    _seed_applied_row(store)
    ref = _create_legacy_close_order(store, status="PENDING_SEND", created_utc=_later(-10 * worker.BACKFILL_CLOSE_STUCK_GRACE_S))
    assert not _desk_sell(store)["approved"]  # the close reserves the shares while it is in flight
    w.send_backfill_closes_once()
    assert store.get_order(ref)["status"] == "PENDING_RECONCILE"
    assert not _desk_sell(store)["approved"]  # still reserved: it may have reached the broker

    _reconcile_nothing_at_broker(store, tmp_path, IN_RTH)
    assert store.get_order(ref)["status"] == "RECONCILE_NOT_FOUND"
    assert store.list_downtime_exits()  # row keeps its ref
    w.send_backfill_closes_once()
    assert store.list_downtime_exits()[0]["close_status"] == "RECONCILE_NOT_FOUND"
    assert _desk_sell(store)["approved"]  # released
    assert ex.calls == []


@pytest.mark.parametrize("terminal", ["CANCELLED", "REJECTED", "BLOCKED", "RECONCILE_NOT_FOUND"])
def test_unfilled_terminal_close_does_not_hold_shares(tmp_path, terminal):
    store, w, ex = _setup(tmp_path)
    _seed_applied_row(store)
    _create_legacy_close_order(store, status=terminal, order_type="MKT")
    w.send_backfill_closes_once()
    assert _desk_sell(store)["approved"]


def test_ttl_marker_matches_ibkr_reconcile_constant():
    assert worker.BACKFILL_CLOSE_TTL_CANCEL_MSG == "intraday order expired and cancelled"
    assert isinstance(SimpleNamespace(), object)
