"""Phase 2 broker side: schema v2 + pre-migration backup, execution revisions and commission status, the order state
machine wired into store / ibkr, the reconcile run (coverage, watermark, RECONCILIATION_REQUIRED), the submit gate under
the lock, rollback-on-error transactions and the lease-holding reconcile / restore CLI. Offline: mocks + tmp SQLite."""

from __future__ import annotations

import datetime as dt
import json
import sqlite3
from decimal import Decimal
from types import SimpleNamespace

import pytest

from event_desk import __main__ as cli
from event_desk import backup, ibkr, lease, order_state, risk, settings
from event_desk import store as store_mod
from event_desk.tests import test_phase1_lease_gate as lg

D = Decimal
UTC = dt.timezone.utc
NOW = lg.NOW  # Monday 2026-12-07 10:00 ET, regular session
ACCT = "DU1234567"


# ---------------------------------------------------------------- helpers


def _order(store, ref, *, action="BUY", qty=10, sym="SOXL", created=None, status="SUBMITTED", order_type="LMT", cancel_after=None):
    created = created or NOW - dt.timedelta(minutes=5)
    made = store.reserve_and_create_order(
        _test_only_skip_buy_caps=True,  # a direct store call: the Phase 4 caps are tested elsewhere
        risk_row={
            "risk_id": f"rk_{ref}",
            "research_id": f"res_{ref}",
            "event_id": f"ev_{ref}",
            "intent_key": f"ik_{ref}",
            "symbol": sym,
            "action": action,
            "execution_policy": "INTRADAY_LMT",
            "checked_utc": created,
            "reasons": [],
        },
        intent_key=f"ik_{ref}",
        order_ref=ref,
        account_masked="DU****567",
        port=4002,
        symbol=sym,
        action=action,
        order_type=order_type,
        tif="DAY",
        sizing_price=D("40"),
        decision_ref_price=D("40"),
        limit_price=D("40.10") if order_type == "LMT" else None,
        nlv=D("100000"),
        available_funds=D("50000"),
        held_qty=D(qty) if action == "SELL" else D("0"),
        broker_open_orders=[],
        requested_size_pct=D("100"),  # capped by proposed_qty
        proposed_qty=qty,
        max_symbol_pct=25,
        max_total_buy_pct=100,
        now_utc=created,
        cancel_after_utc=cancel_after,
        target_session_date=None,
    )
    assert made["approved"], made
    assert store.get_order(ref)["quantity"] == qty
    if status == "PENDING_RECONCILE":
        assert store.update_order_state(ref, status="PENDING_RECONCILE", sent_utc=created)
    elif status != "PENDING_SEND":
        assert store.update_order_state(ref, status=status, broker_order_id=7, sent_utc=created)
    return ref


def _report(exec_id="", commission=0.0, currency=""):
    return SimpleNamespace(execId=exec_id, commission=commission, currency=currency)


def _fill(ref, exec_id, shares, *, sym="SOXL", price=40.0, side="BOT", report=None, time=None):
    return SimpleNamespace(
        execution=SimpleNamespace(execId=exec_id, orderRef=ref, shares=shares, price=price, exchange="SMART", side=side),
        contract=SimpleNamespace(symbol=sym, secType="STK"),
        commissionReport=report if report is not None else _report(),
        time=time or NOW - dt.timedelta(minutes=1),
    )


def _trade(ref, status="Submitted", order_id=7):
    return SimpleNamespace(order=SimpleNamespace(orderRef=ref, orderId=order_id), orderStatus=SimpleNamespace(status=status))


class _RecIB:
    """Reconcile double. Like ib_async: trades() lists every trade of the session, openTrades() hides the DoneStates
    (Inactive included); placeOrder must never be called by reconcile."""

    DONE = {"Filled", "Cancelled", "ApiCancelled", "Inactive"}

    def __init__(self, *, trades=(), executions=(), positions=None, req_exec=True, positions_error=False, after_cancel="PendingCancel"):
        self.trade_list = list(trades)
        self.executions = list(executions)
        self.pos = dict(positions or {})
        self.positions_error = positions_error
        self.after_cancel = after_cancel
        self.cancelled: list[tuple[str, str]] = []
        self.on_cancel = None
        if not req_exec:
            self.reqExecutions = None  # an old gateway double: no explicit execution read

    def connect(self, *_a, **_k):
        return None

    def managedAccounts(self):
        return [ACCT]

    def reqAllOpenOrders(self):
        return None

    def openTrades(self):
        return [t for t in self.trade_list if t.orderStatus.status not in self.DONE]

    def trades(self):
        return list(self.trade_list)

    def fills(self):
        return []

    def reqExecutions(self):
        return list(self.executions)

    def positions(self, acct=""):
        if self.positions_error:
            raise ConnectionError("positions timed out")
        return [
            SimpleNamespace(account=acct or ACCT, contract=SimpleNamespace(symbol=s, secType="STK"), position=float(q), avgCost=40.0)
            for s, q in self.pos.items()
        ]

    def cancelOrder(self, order):
        if self.on_cancel is not None:
            self.on_cancel(order)
        self.cancelled.append(order.orderRef)
        for t in self.trade_list:
            if t.order.orderRef == order.orderRef:
                t.orderStatus.status = self.after_cancel  # ib_async sets this LOCALLY, not a broker confirmation

    def placeOrder(self, *_a, **_k):
        raise AssertionError("reconcile must never place an order")

    def sleep(self, _s):
        return None

    def disconnect(self):
        return None


class _Clock:
    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now


def _rec_ex(ib, tmp_path, clock=None, cfg=None, lease_checker=None):
    return ibkr.PaperExecutor(
        port=4002,
        expected_account=ACCT,
        ib_factory=lambda: ib,
        clock=clock or (lambda: NOW),
        kill_switch_path=tmp_path / "STOP_ORDERS",
        baseline_path=tmp_path / "baseline.json",
        cfg=cfg if cfg is not None else {"reconcile": {"incomplete_runs_before_lock": 4, "execution_lookback_minutes": 30}},
        lease_checker=lease_checker,
        wait_seconds=0,
    )


def _db(tmp_path):
    return store_mod.DeskStore(tmp_path / "desk.db")


# ---------------------------------------------------------------- I1 schema v2 + backup


def _downgrade_to_v1(path):
    """Turn a fresh v2 database back into its v1 shape (v2 columns, index and table removed)."""
    conn = sqlite3.connect(path)
    conn.execute("DROP INDEX IF EXISTS idx_fills_exec_rev")
    conn.execute("DROP INDEX IF EXISTS idx_reconcile_runs_started")
    conn.execute("DROP TABLE IF EXISTS reconcile_runs")
    for col in ("broker_exec_id", "exec_revision", "superseded", "commission_status"):
        conn.execute(f"ALTER TABLE order_fills DROP COLUMN {col}")
    for col in ("cancel_requested_utc", "terminal_confirmed_utc", "cancel_reason"):
        conn.execute(f"ALTER TABLE orders DROP COLUMN {col}")
    conn.execute("PRAGMA user_version = 1")
    conn.commit()
    conn.close()


def _legacy_db_with_fills(tmp_path, *, version=1):
    path = tmp_path / "legacy.db"
    with store_mod.DeskStore(path) as st:
        _order(st, "desk:o1:SOXL:BUY", qty=30)
    _downgrade_to_v1(path)
    conn = sqlite3.connect(path)
    rows = [("f1", "1.25"), ("f2", "0"), ("f3", None)]
    for i, (fid, comm) in enumerate(rows):
        conn.execute(
            "INSERT INTO order_fills (fill_id, order_ref, research_id, symbol, action, filled_qty, fill_price, fill_utc,"
            " cumulative_qty, remaining_qty, commission, exchange) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (fid, "desk:o1:SOXL:BUY", "res_x", "SOXL", "BUY", 10, "40", f"2026-12-07T14:5{i}:00+00:00", 10 * (i + 1), 0, comm, ""),
        )
    conn.execute(f"PRAGMA user_version = {version}")
    conn.commit()
    conn.close()
    return path


def _cols(st, table):
    return {r["name"] for r in st._conn.execute(f"PRAGMA table_info({table})").fetchall()}


@pytest.mark.parametrize("version", [0, 1])
def test_i1_migration_backs_up_first_then_adds_v2_without_rewriting(tmp_path, version):
    path = _legacy_db_with_fills(tmp_path, version=version)
    with store_mod.DeskStore(path) as st:
        assert int(st._conn.execute("PRAGMA user_version").fetchone()[0]) == 5
        bk = st.pre_migration_backup
        assert bk is not None and bk.parent.parent == path.parent / "backups" and backup.verify_backup(bk)
        assert {"broker_exec_id", "exec_revision", "superseded", "commission_status"} <= _cols(st, "order_fills")
        assert {"cancel_requested_utc", "terminal_confirmed_utc", "cancel_reason"} <= _cols(st, "orders")
        assert "reconcile_runs" in {r[0] for r in st._conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        got = {r["fill_id"]: (r["commission"], r["commission_status"], r["exec_revision"], r["superseded"]) for r in st.list_fills_raw()}
        assert got == {"f1": ("1.25", "REPORTED", 0, 0), "f2": ("0", "UNAVAILABLE", 0, 0), "f3": (None, "UNAVAILABLE", 0, 0)}
    # the backup is the untouched pre-migration database
    conn = sqlite3.connect(bk)
    assert int(conn.execute("PRAGMA user_version").fetchone()[0]) == version
    assert "commission_status" not in {r[1] for r in conn.execute("PRAGMA table_info(order_fills)")}
    conn.close()
    # re-run: already v2, no second backup, nothing changes
    before = sorted(p.name for p in (path.parent / "backups").iterdir())
    with store_mod.DeskStore(path) as st:
        assert st.pre_migration_backup is None
        assert int(st._conn.execute("PRAGMA user_version").fetchone()[0]) == 5
    assert sorted(p.name for p in (path.parent / "backups").iterdir()) == before


def test_i1_empty_database_migrates_without_backup(tmp_path):
    with _db(tmp_path) as st:
        assert int(st._conn.execute("PRAGMA user_version").fetchone()[0]) == 5
        assert st.pre_migration_backup is None
    assert not (tmp_path / "backups").exists()


def test_i1_half_applied_migration_completes_and_keeps_existing_values(tmp_path):
    path = _legacy_db_with_fills(tmp_path)
    conn = sqlite3.connect(path)
    conn.execute("ALTER TABLE order_fills ADD COLUMN commission_status TEXT")  # a crash left one column behind
    conn.execute("UPDATE order_fills SET commission_status = 'REPORTED' WHERE fill_id = 'f2'")  # a real 0 reported
    conn.commit()
    conn.close()
    with store_mod.DeskStore(path) as st:
        got = {r["fill_id"]: (r["commission"], r["commission_status"]) for r in st.list_fills_raw()}
        assert got == {"f1": ("1.25", "REPORTED"), "f2": ("0", "REPORTED"), "f3": (None, "UNAVAILABLE")}
        assert int(st._conn.execute("PRAGMA user_version").fetchone()[0]) == 5


def test_i1_backup_failure_refuses_the_open_and_migrates_nothing(tmp_path, monkeypatch):
    path = _legacy_db_with_fills(tmp_path)

    def _fail(*_a, **_k):
        raise backup.BackupError("disk full")

    monkeypatch.setattr(store_mod.backup, "online_backup", _fail)
    with pytest.raises(RuntimeError, match="pre-migration backup failed"):
        store_mod.DeskStore(path)
    conn = sqlite3.connect(path)
    assert int(conn.execute("PRAGMA user_version").fetchone()[0]) == 1
    assert "commission_status" not in {r[1] for r in conn.execute("PRAGMA table_info(order_fills)")}
    conn.close()


def test_i1_too_new_version_is_refused_without_backup(tmp_path):
    path = _legacy_db_with_fills(tmp_path)
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA user_version = 6")
    conn.commit()
    conn.close()
    with pytest.raises(RuntimeError, match="newer than supported"):
        store_mod.DeskStore(path)
    assert not (tmp_path / "backups").exists()


# ---------------------------------------------------------------- I6 rollback on error


def test_i6_failing_write_rolls_back_and_leaves_the_connection_usable(tmp_path):
    with _db(tmp_path) as st:
        _, event_id = st.ingest_news_item(
            item={"id": "n1", "source": "cnbc_top", "title": "AMD"},
            mapped_etfs=["SOXL"],
            match_reasons=["Semiconductors"],
            now_utc=NOW,
            market_session="RTH",
        )
        st._conn.execute("CREATE TRIGGER boom BEFORE UPDATE ON events BEGIN SELECT RAISE(ABORT, 'boom'); END")
        with pytest.raises(sqlite3.Error):
            st.mark_event_status(event_id, "DONE", NOW)
        assert not st._conn.in_transaction
        st._conn.execute("DROP TRIGGER boom")
        st.mark_event_status(event_id, "DONE", NOW)  # usable: a new BEGIN IMMEDIATE works
        assert st.get_event(event_id)["status"] == "DONE"


# ---------------------------------------------------------------- I2 fills: revisions and commission


def test_i2_split_exec_id_only_splits_the_known_shape():
    assert ibkr.split_exec_id("0000e0d5.6578a2b1.01.02") == ("0000e0d5.6578a2b1.01", 2)
    assert ibkr.split_exec_id("0000e0d5.6578a2b1.01.01") == ("0000e0d5.6578a2b1.01", 1)
    assert ibkr.split_exec_id("x1") == ("x1", 0)
    assert ibkr.split_exec_id("0000e0d5.6578a2b1.01") == ("0000e0d5.6578a2b1.01", 0)


def test_i2_blank_commission_report_is_unavailable_then_reported_exactly_once(tmp_path):
    ref = "desk:c1:SOXL:BUY"
    with _db(tmp_path) as st:
        _order(st, ref, qty=10)
        ex = _rec_ex(_RecIB(), tmp_path)
        out = ex._record_ib_fill(st, ref, _fill(ref, "e1", 10.0), NOW.isoformat())
        assert out["inserted"]
        row = st.list_fills_raw()[0]
        assert row["commission"] is None and row["commission_status"] == "UNAVAILABLE"  # never 0.0
        assert st.get_order(ref)["status"] == "FILLED"
        out2 = ex._record_ib_fill(st, ref, _fill(ref, "e1", 10.0, report=_report("e1", 1.0, "USD")), NOW.isoformat())
        assert not out2["inserted"] and out2["commission_updated"]
        out3 = ex._record_ib_fill(st, ref, _fill(ref, "e1", 10.0, report=_report("e1", 2.5, "USD")), NOW.isoformat())
        assert not out3["commission_updated"]
        row = st.list_fills_raw()[0]
        assert (row["commission"], row["commission_status"]) == ("1.0", "REPORTED")
        assert len(st.list_fills_raw()) == 1


def test_i2_higher_revision_supersedes_and_totals_use_the_latest_only(tmp_path):
    ref = "desk:r1:SOXL:BUY"
    with _db(tmp_path) as st:
        _order(st, ref, qty=100)
        ex = _rec_ex(_RecIB(), tmp_path)
        ex._record_ib_fill(st, ref, _fill(ref, "0000e0d5.6578a2b1.01.01", 60.0, price=40.0), NOW.isoformat())
        ex._record_ib_fill(st, ref, _fill(ref, "0000e0d5.6578a2b2.01.01", 40.0, price=41.0), NOW.isoformat())
        assert st.get_order(ref)["status"] == "FILLED" and st.get_order(ref)["filled_qty"] == 100
        # correction of the first execution: 50 shares, not 60
        ex._record_ib_fill(st, ref, _fill(ref, "0000e0d5.6578a2b1.01.02", 50.0, price=40.0), NOW.isoformat())
        o = st.get_order(ref)
        assert o["filled_qty"] == 90 and o["remaining_qty"] == 10
        assert o["avg_fill_price"] == str(((D(50) * 40 + D(40) * 41) / 90).quantize(D("0.0001")))
        assert o["status"] == "FILLED"  # terminal never reopens; flagged instead
        raw = {r["fill_id"]: r["superseded"] for r in st.list_fills_raw()}
        assert raw == {"0000e0d5.6578a2b1.01.01": 1, "0000e0d5.6578a2b2.01.01": 0, "0000e0d5.6578a2b1.01.02": 0}
        assert sorted(f["fill_id"] for f in st.list_fills()) == ["0000e0d5.6578a2b1.01.02", "0000e0d5.6578a2b2.01.01"]
        # replay of every revision (restart / repeated reconcile): idempotent, the late lower revision stays superseded
        for eid, sh in (("0000e0d5.6578a2b1.01.01", 60.0), ("0000e0d5.6578a2b1.01.02", 50.0), ("0000e0d5.6578a2b2.01.01", 40.0)):
            assert not ex._record_ib_fill(st, ref, _fill(ref, eid, sh), NOW.isoformat())["inserted"]
        assert st.get_order(ref)["filled_qty"] == 90 and len(st.list_fills_raw()) == 3


def test_i2_lower_revision_arriving_after_the_higher_is_stored_superseded(tmp_path):
    ref = "desk:r2:SOXL:BUY"
    with _db(tmp_path) as st:
        _order(st, ref, qty=100)
        st.record_fill(fill_id="a.02", order_ref=ref, filled_qty=50, fill_price="40", fill_utc=NOW, broker_exec_id="a", exec_revision=2)
        st.record_fill(fill_id="a.01", order_ref=ref, filled_qty=60, fill_price="40", fill_utc=NOW, broker_exec_id="a", exec_revision=1)
        assert st.get_order(ref)["filled_qty"] == 50
        assert {r["fill_id"]: r["superseded"] for r in st.list_fills_raw()} == {"a.02": 0, "a.01": 1}


def test_i2_late_fill_on_a_cancelled_order_is_recorded_but_never_resurrects_it(tmp_path):
    ref = "desk:l1:SOXL:BUY"
    with _db(tmp_path) as st:
        _order(st, ref, qty=10)
        assert st.update_order_state(ref, status="CANCELLED", completed_utc=NOW)
        res = st.record_fill_ex(fill_id="late1", order_ref=ref, filled_qty=4, fill_price="40", fill_utc=NOW)
        assert res["inserted"] and res["needs_reconciliation"] and res["anomaly"] is None
        o = st.get_order(ref)
        assert o["status"] == "CANCELLED" and o["filled_qty"] == 4


def test_i2_overfill_is_an_anomaly(tmp_path):
    ref = "desk:of:SOXL:BUY"
    with _db(tmp_path) as st:
        _order(st, ref, qty=10)
        st.record_fill(fill_id="x1", order_ref=ref, filled_qty=10, fill_price="40", fill_utc=NOW)
        res = st.record_fill_ex(fill_id="x2", order_ref=ref, filled_qty=5, fill_price="40", fill_utc=NOW)
        assert res["anomaly"] == "OVERFILL"


# ---------------------------------------------------------------- I3 state machine wired in


def test_i3_status_gate_refuses_illegal_changes_and_cancel_requested_is_active(tmp_path):
    with _db(tmp_path) as st:
        a = _order(st, "desk:g1:SOXL:BUY", qty=10)
        assert st.update_order_state(a, status="CANCELLED", completed_utc=NOW)
        assert st.update_order_state(a, status="SUBMITTED") is False
        o = st.get_order(a)
        assert o["status"] == "CANCELLED" and "refused status change CANCELLED -> SUBMITTED" in o["messages"][-1]
        # review minors (ibkr.py:993/1005/1039): a pre-send BLOCKED / REJECTED never overwrites a row that may be live
        b = _order(st, "desk:g2:SOXL:BUY", qty=10, status="PENDING_RECONCILE")
        assert st.update_order_state(b, status="BLOCKED", completed_utc=NOW, messages=["connect failed"]) is False
        assert st.update_order_state(b, status="REJECTED", completed_utc=NOW) is False
        assert st.get_order(b)["status"] == "PENDING_RECONCILE" and st.get_order(b)["completed_utc"] is None
        # CANCEL_REQUESTED keeps the cash reservation
        c = _order(st, "desk:g3:SOXL:BUY", qty=10)
        held = st.active_reserved_notional()
        assert st.update_order_state(c, status="CANCEL_REQUESTED", cancel_requested_utc=NOW, cancel_reason="TEST")
        assert "CANCEL_REQUESTED" in store_mod.ACTIVE_ORDER_STATUSES
        assert st.active_reserved_notional() == held
        assert c in {o["order_ref"] for o in st.list_open_or_reconcile_orders()}
        assert st.update_order_state(c, status="SUBMITTED") is False  # never back to working


def test_i3_inactive_after_place_order_is_pending_reconcile_not_rejected(tmp_path):
    cfg, clock = lg._cfg(), lg._Clock(NOW)
    with _db(tmp_path) as st:
        intent = lg._approve(st, cfg, clock, tmp_path)
        ib = lg._MockIB()
        real_place = ib.placeOrder

        def _inactive(contract, order):
            t = real_place(contract, order)
            t.orderStatus.status = "Inactive"
            return t

        ib.placeOrder = _inactive
        res = lg._executor(ib, clock, cfg, tmp_path, lease_checker=lambda _n: None).submit_order(intent, st)
        assert res["status"] == "PENDING_RECONCILE" and res["sent_utc"] and res["broker_order_id"] == 901
        assert st.active_reserved_notional() > 0  # held: Inactive may revive


def test_i3_broker_pending_cancel_maps_to_cancel_requested(tmp_path):
    ref = "desk:pc:SOXL:BUY"
    with _db(tmp_path) as st:
        _order(st, ref, qty=10)
        _rec_ex(_RecIB(trades=[_trade(ref, "PendingCancel")]), tmp_path).reconcile_orders(st)
        assert st.get_order(ref)["status"] == "CANCEL_REQUESTED"


def test_i3_cancel_after_requests_first_keeps_reservation_records_fills_and_ends_on_broker_evidence(tmp_path):
    ref = "desk:ca:SOXL:BUY"
    with _db(tmp_path) as st:
        _order(st, ref, qty=10, cancel_after=NOW - dt.timedelta(minutes=1))
        trade = _trade(ref, "Submitted")
        ib = _RecIB(trades=[trade], after_cancel="Cancelled")  # even a Cancelled read right after the call is local
        seen: list[str] = []
        ib.on_cancel = lambda _o: seen.append(st.get_order(ref)["status"])
        held = st.active_reserved_notional()
        out = _rec_ex(ib, tmp_path).reconcile_orders(st)
        assert seen == ["CANCEL_REQUESTED"]  # written before cancelOrder was sent
        row = st.get_order(ref)
        assert row["status"] == "CANCEL_REQUESTED" and row["cancel_requested_utc"] and row["cancel_reason"] == "CANCEL_AFTER_EXPIRED"
        assert out["cancel_requested"] == 1 and out["cancelled"] == 0
        assert st.active_reserved_notional() == held
        # broker still working the cancel + a partial fill meanwhile: recorded, still CANCEL_REQUESTED, no second cancel
        trade.orderStatus.status = "PendingCancel"
        ib.executions = [_fill(ref, "pf1", 4.0)]
        _rec_ex(ib, tmp_path).reconcile_orders(st)
        row = st.get_order(ref)
        assert row["status"] == "CANCEL_REQUESTED" and row["filled_qty"] == 4 and ib.cancelled == [ref]
        # the broker no longer lists it; executions read with coverage: CANCELLED, fills kept, remainder released
        trade.orderStatus.status = "Cancelled"
        _rec_ex(ib, tmp_path).reconcile_orders(st)
        row = st.get_order(ref)
        assert row["status"] == "CANCELLED" and row["filled_qty"] == 4
        assert st.active_reserved_notional() == 0


# ---------------------------------------------------------------- I4 reconcile run


def test_i4_pending_reconcile_with_fills_ends_only_with_execution_coverage(tmp_path):
    ref = "desk:pr:SOXL:BUY"
    with _db(tmp_path) as st:
        _order(st, ref, qty=10, status="PENDING_RECONCILE")
        fill = _fill(ref, "p1", 6.0)
        # no explicit execution read: the row stays and the desk is locked
        out = _rec_ex(_RecIB(executions=[fill], req_exec=False), tmp_path).reconcile_orders(st)
        assert out["result"] == "MISMATCH" and out["reconciliation_required"]
        assert st.get_order(ref)["status"] == "PENDING_RECONCILE"
        assert "UNRESOLVED_ACTIVE_ORDER" in st.get_reconciliation_lock()["reasons"]
        # full coverage: ends CANCELLED with its 6 recorded shares, remainder released; the lock clears
        out = _rec_ex(_RecIB(executions=[fill], positions={"SOXL": 6}), tmp_path).reconcile_orders(st)
        row = st.get_order(ref)
        assert row["status"] == "CANCELLED" and row["filled_qty"] == 6
        assert ref not in {o["order_ref"] for o in st.list_open_or_reconcile_orders()}
        assert out["result"] == "OK" and not out["reconciliation_required"]
        assert st.get_reconciliation_lock() is None


# test_i4_order_older_than_the_coverage_window_is_never_resolved pinned the F1 defect (such a row could never end, so
# RECONCILIATION_REQUIRED could never clear). Rewritten as test_phase2_fix_round.py::
# test_i4_order_older_than_the_coverage_window_needs_broker_completed_evidence.


def test_i4_coverage_rules_and_watermark_only_moves_forward(tmp_path):
    rs = ibkr.execution_reach_start(NOW, 30)
    assert rs == NOW - dt.timedelta(minutes=30)
    early = dt.datetime(2026, 12, 7, 5, 10, tzinfo=UTC)  # 00:10 New York: never before the NY day start
    assert ibkr.execution_reach_start(early, 30) == dt.datetime(2026, 12, 7, 5, 0, tzinfo=UTC)
    assert ibkr.order_has_execution_coverage(None, {"created_utc": NOW.isoformat()}) is False
    assert ibkr.order_has_execution_coverage(rs, {"created_utc": "garbage"}) is False
    clock = _Clock(NOW)
    with _db(tmp_path) as st:
        _rec_ex(_RecIB(), tmp_path, clock=clock).reconcile_orders(st)
        cov = st.get_execution_coverage()
        assert settings.parse_utc(cov["since_utc"]) == NOW - dt.timedelta(minutes=30)
        assert settings.parse_utc(cov["watermark_utc"]) == NOW
        assert st.list_reconcile_runs(1)[0]["execution_watermark_utc"] == cov["watermark_utc"]
        clock.now = NOW + dt.timedelta(minutes=10)  # overlapping read: continuous
        _rec_ex(_RecIB(), tmp_path, clock=clock).reconcile_orders(st)
        cov2 = st.get_execution_coverage()
        assert cov2["since_utc"] == cov["since_utc"] and settings.parse_utc(cov2["watermark_utc"]) == clock.now
        assert ibkr.coverage_since(cov, NOW - dt.timedelta(minutes=20)) == NOW - dt.timedelta(minutes=30)
        clock.now = NOW + dt.timedelta(minutes=5)  # clock went back: the watermark does not
        _rec_ex(_RecIB(), tmp_path, clock=clock).reconcile_orders(st)
        assert settings.parse_utc(st.get_execution_coverage()["watermark_utc"]) == NOW + dt.timedelta(minutes=10)
        clock.now = NOW + dt.timedelta(hours=3)  # no execution read: nothing moves
        _rec_ex(_RecIB(req_exec=False), tmp_path, clock=clock).reconcile_orders(st)
        assert st.get_execution_coverage()["watermark_utc"] == cov2["watermark_utc"]
        assert st.list_reconcile_runs(1)[0]["execution_watermark_utc"] is None
        _rec_ex(_RecIB(), tmp_path, clock=clock).reconcile_orders(st)  # gap: coverage restarts at the new reach
        assert settings.parse_utc(st.get_execution_coverage()["since_utc"]) == clock.now - dt.timedelta(minutes=30)


@pytest.mark.parametrize("kind", ["UNKNOWN_DESK_EXECUTION", "UNKNOWN_DESK_ORDER", "POSITION_MISMATCH"])
def test_i4_mismatches_set_the_lock_and_a_clean_full_run_clears_it(tmp_path, kind):
    ref = "desk:k1:SOXL:BUY"
    with _db(tmp_path) as st:
        _order(st, ref, qty=10, status="FILLED")
        st.record_fill(fill_id="k1", order_ref=ref, filled_qty=10, fill_price="40", fill_utc=NOW)
        ib = {
            "UNKNOWN_DESK_EXECUTION": _RecIB(executions=[_fill("desk:ghost:SOXL:BUY", "g1", 3.0)], positions={"SOXL": 10}),
            "UNKNOWN_DESK_ORDER": _RecIB(trades=[_trade("desk:ghost:SOXL:BUY")], positions={"SOXL": 10}),
            "POSITION_MISMATCH": _RecIB(positions={"SOXL": 7}),
        }[kind]
        out = _rec_ex(ib, tmp_path).reconcile_orders(st)
        assert out["result"] == "MISMATCH" and st.get_reconciliation_lock()["reasons"] == [kind]
        run = st.get_reconcile_run(out["run_id"])
        assert run["result"] == "MISMATCH" and run["full_coverage"] and run["details"]["mismatches"][0]["kind"] == kind
        # a restart does not clear it
        st.close()
        st2 = _db(tmp_path)
        assert st2.reconciliation_required()
        # an incomplete run does not clear it either
        _rec_ex(_RecIB(positions={"SOXL": 10}, positions_error=True), tmp_path).reconcile_orders(st2)
        assert st2.reconciliation_required()
        clean = _rec_ex(_RecIB(positions={"SOXL": 10}), tmp_path).reconcile_orders(st2)
        assert clean["result"] == "OK" and st2.get_reconciliation_lock() is None
        present, val = st2._get_control(store_mod.RECONCILIATION_LOCK_KEY)
        assert present and val["active"] is False and val["cleared_by_run_id"] == clean["run_id"]
        st2.close()


def test_i4_incomplete_coverage_locks_after_the_configured_runs(tmp_path):
    cfg = {"reconcile": {"incomplete_runs_before_lock": 2, "execution_lookback_minutes": 30}}
    with _db(tmp_path) as st:
        gens = iter([5, 5, 6])
        for i in range(3):
            ex = _rec_ex(_RecIB(req_exec=False), tmp_path, cfg=cfg)
            ex.lease_generation_getter = lambda: next(gens)
            out = ex.reconcile_orders(st)
            assert out["result"] == "INCOMPLETE"
            assert st.reconciliation_required() is (i == 2)
        assert st.get_reconciliation_lock()["reasons"] == ["INCOMPLETE_COVERAGE"]
        runs = st.list_reconcile_runs(3)
        assert [r["lease_generation"] for r in runs] == [6, 5, 5] and not any(r["executions_ok"] for r in runs)
        assert st.incomplete_reconcile_streak() == 3
        _rec_ex(_RecIB(), tmp_path, cfg=cfg).reconcile_orders(st)
        assert not st.reconciliation_required() and st.incomplete_reconcile_streak() == 0


def test_i4_gateway_down_is_an_incomplete_run(tmp_path):
    class _Down:
        def connect(self, *_a, **_k):
            raise ConnectionRefusedError("no gateway")

    def _down():
        return _Down()

    with _db(tmp_path) as st:
        ex = ibkr.PaperExecutor(port=4002, expected_account=ACCT, ib_factory=_down, clock=lambda: NOW, cfg={}, wait_seconds=0)
        out = ex.reconcile_orders(st)
        assert "error" in out and out["result"] == "INCOMPLETE"
        assert st.list_reconcile_runs(1)[0]["result"] == "INCOMPLETE"


def test_i4_late_commission_reaches_an_order_that_ended_at_submit(tmp_path):
    ref = "desk:lc:SOXL:BUY"
    with _db(tmp_path) as st:
        _order(st, ref, qty=10, status="FILLED")
        st.record_fill(fill_id="lc1", order_ref=ref, filled_qty=10, fill_price="40", fill_utc=NOW, commission_status="UNAVAILABLE")
        ib = _RecIB(executions=[_fill(ref, "lc1", 10.0, report=_report("lc1", 1.0, "USD"))], positions={"SOXL": 10})
        _rec_ex(ib, tmp_path).reconcile_orders(st)
        row = st.list_fills_raw()[0]
        assert row["commission_status"] == "REPORTED" and row["commission"] == "1.0"


def test_i4_clear_needs_the_latest_ok_full_coverage_run_and_unreadable_lock_is_set(tmp_path):
    with _db(tmp_path) as st:
        st.set_reconciliation_lock(reasons=["X"], run_id=None, now_utc=NOW)
        assert st.clear_reconciliation_lock(run_id="rec_nope", now_utc=NOW) is False
        st.record_reconcile_run(
            {
                "run_id": "r_ok",
                "started_utc": NOW,
                "completed_utc": NOW,
                "open_orders_ok": True,
                "executions_ok": True,
                "positions_ok": True,
                "result": "OK",
            }
        )
        st.record_reconcile_run({"run_id": "r_inc", "started_utc": NOW + dt.timedelta(seconds=1), "completed_utc": NOW, "result": "INCOMPLETE"})
        assert st.clear_reconciliation_lock(run_id="r_ok", now_utc=NOW) is False  # not the latest run
        assert st.reconciliation_required()
        st._conn.execute("UPDATE desk_control SET value_json = 'not json' WHERE key = ?", (store_mod.RECONCILIATION_LOCK_KEY,))
        assert st.reconciliation_required() and st.get_reconciliation_lock()["reasons"] == ["UNREADABLE_LOCK_VALUE"]


# ---------------------------------------------------------------- I5 submit gate under the lock


def test_i5_buy_is_refused_before_connect_and_reservation_released(tmp_path):
    cfg, clock = lg._cfg(), lg._Clock(NOW)
    with _db(tmp_path) as st:
        intent = lg._approve(st, cfg, clock, tmp_path)
        st.set_reconciliation_lock(reasons=["TEST"], run_id=None, now_utc=NOW)
        made: list[int] = []

        def _factory():
            made.append(1)
            return lg._MockIB()

        ex = ibkr.PaperExecutor(
            port=4002,
            expected_account=ACCT,
            ib_factory=_factory,
            clock=clock,
            kill_switch_path=tmp_path / "STOP_ORDERS",
            baseline_path=tmp_path / "baseline.json",
            cfg=cfg,
            lease_checker=lambda _n: None,
            wait_seconds=0,
        )
        res = ex.submit_order(intent, st)
        assert made == [] and res["status"] == "BLOCKED" and "RECONCILIATION_REQUIRED" in res["messages"][0]
        assert st.active_reserved_notional() == 0


def test_i5_lock_set_between_the_fences_still_refuses_the_buy(tmp_path):
    cfg, clock = lg._cfg(), lg._Clock(NOW)
    with _db(tmp_path) as st:
        intent = lg._approve(st, cfg, clock, tmp_path)
        ib = lg._MockIB(on_qualify=lambda: st.set_reconciliation_lock(reasons=["RACE"], run_id=None, now_utc=NOW))
        res = lg._executor(ib, clock, cfg, tmp_path, lease_checker=lambda _n: None).submit_order(intent, st)
        assert ib.placed == [] and res["status"] == "BLOCKED"


def _sell_intent(st, cfg, clock, tmp_path, held=100, desk_qty=None):
    """A POSITION_EXIT SELL intent for the whole broker position `held`; the desk has recorded fills for `desk_qty`
    shares (default: `held`; 0 = no fill recorded at all)."""
    desk_qty = held if desk_qty is None else desk_qty
    if desk_qty:
        old = _order(st, "desk:prior:SOXL:BUY", qty=desk_qty, status="SUBMITTED", created=NOW - dt.timedelta(days=1))
        st.record_fill(fill_id="prior1", order_ref=old, filled_qty=desk_qty, fill_price="40", fill_utc=NOW - dt.timedelta(days=1))
    snap = lg._snap(clock())
    snap["positions"] = [{"symbol": "SOXL", "sec_type": "STK", "quantity": str(held), "avg_cost": "40.00"}]
    st.save_holdings_snapshot(snap)
    rk = risk.evaluate_and_reserve(
        research_run={"research_id": "res_sell", "status": "OK", "started_utc": clock().isoformat(timespec="seconds")},
        event={"event_id": "ev_sell", "event_type": "POSITION_EXIT", "source": "exits", "payload": {}},
        proposals=[{"symbol": "SOXL", "action": "SELL", "size_pct": 0}],
        holdings_snapshot=snap,
        market_data=lg._md(st, cfg, clock),
        store=st,
        cfg=cfg,
        now_utc=clock(),
        baseline_path=tmp_path / "baseline.json",
    )
    assert rk["intents"], rk
    return rk["intents"][0]


class _PosIB(lg._MockIB):
    def __init__(self, qty=None, error=False):
        super().__init__()
        self.qty, self.error = qty, error

    def positions(self, acct=""):
        if self.error:
            raise TimeoutError("positions")
        return [SimpleNamespace(account=ACCT, contract=SimpleNamespace(symbol="SOXL", secType="STK"), position=float(self.qty))]


@pytest.mark.parametrize(
    ("broker_qty", "error", "placed"),
    [(100, False, True), (60, False, False), (None, True, False)],
)
def test_i5_sell_under_the_lock_is_capped_by_the_broker_position(tmp_path, broker_qty, error, placed):
    # broker 100: placed; broker 60 for an intent of 100: BLOCKED, never resized; broker unreadable: BLOCKED
    cfg, clock = lg._cfg(), lg._Clock(NOW)
    with _db(tmp_path) as st:
        intent = _sell_intent(st, cfg, clock, tmp_path)
        assert intent.action == "SELL" and intent.quantity == 100
        st.set_reconciliation_lock(reasons=["TEST"], run_id=None, now_utc=NOW)
        ib = _PosIB(broker_qty, error)
        res = lg._executor(ib, clock, cfg, tmp_path, lease_checker=lambda _n: None).submit_order(intent, st)
        assert bool(ib.placed) is placed
        if not placed:
            assert res["status"] == "BLOCKED" and "RECONCILIATION_REQUIRED" in res["messages"][0]
            assert intent.order_ref not in {o["order_ref"] for o in st.list_open_or_reconcile_orders()}
            assert st.get_order(intent.order_ref)["status"] == "BLOCKED"
        else:
            assert [int(o.totalQuantity) for _c, o in ib.placed] == [100]


def _gate(st, cfg, clock, tmp_path, ib):
    return lg._executor(ib, clock, cfg, tmp_path, lease_checker=lambda _n: None).submit_order


@pytest.mark.parametrize("lock_before_risk", [True, False])
def test_i5_lock_stop_loss_for_shares_the_desk_never_recorded_is_approved_and_placed(tmp_path, lock_before_risk):
    # desk-implied 0, broker 100: a POSITION_EXIT stop-loss for the 100 shares the account holds is never blocked
    cfg, clock = lg._cfg(), lg._Clock(NOW)
    with _db(tmp_path) as st:
        if lock_before_risk:
            st.set_reconciliation_lock(reasons=["POSITION_MISMATCH"], run_id=None, now_utc=NOW)
        intent = _sell_intent(st, cfg, clock, tmp_path, held=100, desk_qty=0)
        assert intent.action == "SELL" and intent.quantity == 100
        st.set_reconciliation_lock(reasons=["POSITION_MISMATCH"], run_id=None, now_utc=NOW)
        ib = _PosIB(100)
        res = _gate(st, cfg, clock, tmp_path, ib)(intent, st)
        assert [int(o.totalQuantity) for _c, o in ib.placed] == [100] and res["status"] != "BLOCKED"


def test_i5_lock_desk_implied_60_broker_100_sells_100_at_the_gate(tmp_path):
    cfg, clock = lg._cfg(), lg._Clock(NOW)
    with _db(tmp_path) as st:
        intent = _sell_intent(st, cfg, clock, tmp_path, held=100, desk_qty=60)
        assert intent.quantity == 100
        st.set_reconciliation_lock(reasons=["POSITION_MISMATCH"], run_id=None, now_utc=NOW)
        ib = _PosIB(100)
        _gate(st, cfg, clock, tmp_path, ib)(intent, st)
        assert [int(o.totalQuantity) for _c, o in ib.placed] == [100]


def test_i5_lock_desk_position_unreadable_does_not_refuse_the_sell(tmp_path, monkeypatch):
    cfg, clock = lg._cfg(), lg._Clock(NOW)
    with _db(tmp_path) as st:
        intent = _sell_intent(st, cfg, clock, tmp_path)
        st.set_reconciliation_lock(reasons=["POSITION_MISMATCH"], run_id=None, now_utc=NOW)
        monkeypatch.setattr(st, "list_fills_raw", lambda symbol=None: (_ for _ in ()).throw(RuntimeError("db")))
        ib = _PosIB(100)
        _gate(st, cfg, clock, tmp_path, ib)(intent, st)
        assert [int(o.totalQuantity) for _c, o in ib.placed] == [100]


@pytest.mark.parametrize("other_status", ["SUBMITTED", "CANCEL_REQUESTED"])
def test_i5_lock_other_active_sell_lowers_the_gate_cap(tmp_path, other_status):
    # another active SELL of 30; risk saw 130 at the broker (intent 100), the gate reads 100: cap 100 - 30 = 70, so the
    # authorised intent of 100 is refused, never resized
    cfg, clock = lg._cfg(), lg._Clock(NOW)
    with _db(tmp_path) as st:
        other = _order(st, "desk:other:SOXL:SELL", action="SELL", qty=30, status=other_status)
        assert st.get_order(other)["status"] == other_status
        intent = _sell_intent(st, cfg, clock, tmp_path, held=130)
        assert intent.quantity == 100
        st.set_reconciliation_lock(reasons=["POSITION_MISMATCH"], run_id=None, now_utc=NOW)
        ib = _PosIB(100)
        res = _gate(st, cfg, clock, tmp_path, ib)(intent, st)
        assert ib.placed == [] and res["status"] == "BLOCKED" and "= 70" in res["messages"][-1]


def test_i5_lock_buy_refused_at_risk_and_at_the_gate_while_a_sell_passes(tmp_path):
    cfg, clock = lg._cfg(), lg._Clock(NOW)
    with _db(tmp_path) as st:
        buy = lg._approve(st, cfg, clock, tmp_path)
        st.set_reconciliation_lock(reasons=["POSITION_MISMATCH"], run_id=None, now_utc=NOW)
        ib = _PosIB(100)
        res = _gate(st, cfg, clock, tmp_path, ib)(buy, st)
        assert ib.placed == [] and res["status"] == "BLOCKED" and "RECONCILIATION_REQUIRED" in res["messages"][-1]
        snap = lg._snap(clock())
        rk = risk.evaluate_and_reserve(
            research_run={"research_id": "res_buy2", "status": "OK", "started_utc": clock().isoformat(timespec="seconds")},
            event={"event_id": "ev_buy2", "event_type": "POSITION_EXIT", "source": "exits", "payload": {}},
            proposals=[{"symbol": "SOXL", "action": "BUY", "size_pct": 5, "holding_days": 5, "stop_pct": 5}],
            holdings_snapshot=snap,
            market_data=lg._md(st, cfg, clock),
            store=st,
            cfg=cfg,
            now_utc=clock(),
            baseline_path=tmp_path / "baseline.json",
        )
        assert rk["intents"] == [] and "RECONCILIATION_REQUIRED" in " ".join(rk["risk_checks"][-1]["reasons"])


# ---------------------------------------------------------------- I5 gate: broker open SELLs the desk has no row for


def _ext(ref="", *, action="SELL", qty=50, sym="SOXL", status="Submitted", acct=ACCT, remaining=None, filled=0.0, sec="STK"):
    """A broker open trade (e.g. placed by hand in TWS: no desk row). remaining defaults to qty - filled."""
    rem = (qty - filled) if remaining is None else remaining
    return SimpleNamespace(
        order=SimpleNamespace(action=action, totalQuantity=float(qty), orderRef=ref, account=acct, orderId=0),
        contract=SimpleNamespace(symbol=sym, secType=sec),
        orderStatus=SimpleNamespace(status=status, remaining=rem, filled=filled),
    )


class _OpenIB(_PosIB):
    """Broker position `qty` plus trades listed after reqAllOpenOrders; `open_error` makes that read raise. Like
    ib_async: trades() lists every trade, openTrades() hides the DoneStates (Inactive included)."""

    DONE = {"Filled", "Cancelled", "ApiCancelled", "Inactive"}

    def __init__(self, qty, trades=(), open_error=None):
        super().__init__(qty)
        self.trade_list, self.open_error, self.req_all = list(trades), open_error, 0

    def reqAllOpenOrders(self):
        self.req_all += 1
        if self.open_error == "req":
            raise TimeoutError("reqAllOpenOrders")
        return []

    def openTrades(self):
        if self.open_error == "list" and self.req_all:
            raise ConnectionError("openTrades")
        return [t for t in self.trade_list if t.orderStatus.status not in self.DONE]

    def trades(self):
        if self.open_error == "list" and self.req_all:
            raise ConnectionError("trades")
        return list(self.trade_list)


def _lock_sell(tmp_path, *, held, ib, lock=True, desk_other=None):
    cfg, clock = lg._cfg(), lg._Clock(NOW)
    with _db(tmp_path) as st:
        if desk_other is not None:
            _order(st, desk_other[0], action="SELL", qty=desk_other[1], status="SUBMITTED")
        intent = _sell_intent(st, cfg, clock, tmp_path, held=held)
        if lock:
            st.set_reconciliation_lock(reasons=["POSITION_MISMATCH"], run_id=None, now_utc=NOW)
        res = _gate(st, cfg, clock, tmp_path, ib)(intent, st)
        return intent, res, st.get_order(intent.order_ref)


def test_i5_lock_external_working_sell_without_desk_row_lowers_the_cap(tmp_path):
    # broker 100, a manual SELL 50 working at the broker, intent 100: cap 50, BLOCKED, nothing placed, never resized
    ib = _OpenIB(100, [_ext("", qty=50)])
    intent, res, row = _lock_sell(tmp_path, held=100, ib=ib)
    assert intent.quantity == 100
    assert ib.placed == [] and res["status"] == "BLOCKED" and row["status"] == "BLOCKED"
    msg = res["messages"][-1]
    assert "other broker open sells 50" in msg and "= 50" in msg and ib.req_all >= 1


def test_i5_lock_external_working_sell_leaves_room_for_the_rest(tmp_path):
    ib = _OpenIB(100, [_ext("manual-tws", qty=50)])
    intent, res, _row = _lock_sell(tmp_path, held=50, ib=ib)
    assert intent.quantity == 50 and res["status"] != "BLOCKED"
    assert [int(o.totalQuantity) for _c, o in ib.placed] == [50]


@pytest.mark.parametrize(("held", "placed"), [(100, True), (101, False)])
def test_i5_lock_desk_sell_listed_at_the_broker_is_counted_once(tmp_path, held, placed):
    # desk SELL row of 30 that the broker also lists (same orderRef): cap 100 - 30 = 70, not 40
    ref = "desk:other:SOXL:SELL"
    ib = _OpenIB(100, [_ext(ref, qty=30)])
    intent, res, _row = _lock_sell(tmp_path, held=held, ib=ib, desk_other=(ref, 30))
    assert intent.quantity == held - 30
    if placed:
        assert [int(o.totalQuantity) for _c, o in ib.placed] == [70] and res["status"] != "BLOCKED"
    else:
        assert ib.placed == [] and res["status"] == "BLOCKED" and "= 70" in res["messages"][-1]


@pytest.mark.parametrize(
    "trade",
    [
        _ext("", qty=50, sym="SOXS"),  # another symbol
        _ext("", qty=50, action="BUY"),  # a BUY
        _ext("", qty=50, status="Filled"),  # done
        _ext("", qty=50, status="Cancelled"),
        _ext("", qty=50, status="ApiCancelled"),
        _ext("", qty=50, acct="DU7654321"),  # another account
    ],
)
def test_i5_lock_other_symbol_buy_done_or_other_account_open_orders_are_ignored(tmp_path, trade):
    ib = _OpenIB(100, [trade])
    _intent, res, _row = _lock_sell(tmp_path, held=100, ib=ib)
    assert [int(o.totalQuantity) for _c, o in ib.placed] == [100] and res["status"] != "BLOCKED"


@pytest.mark.parametrize(("remaining", "filled", "status"), [(0.0, 0.0, "PreSubmitted"), (float("nan"), 20.0, "PendingSubmit")])
def test_i5_lock_external_remaining_falls_back_conservatively(tmp_path, remaining, filled, status):
    # remaining not a positive number: totalQuantity - filled (50 or 30). (Inactive is not listed by openTrades(), so it
    # is not counted at all: Phase 3 section G withdrawn, see test_phase3_gates.)
    ib = _OpenIB(100, [_ext("", qty=50, remaining=remaining, filled=filled, status=status)])
    _intent, res, _row = _lock_sell(tmp_path, held=100, ib=ib)
    assert ib.placed == [] and res["status"] == "BLOCKED"
    assert f"other broker open sells {50 - int(filled)}" in res["messages"][-1]


@pytest.mark.parametrize("where", ["req", "list"])
def test_i5_lock_open_orders_unreadable_refuses_the_sell(tmp_path, where):
    ib = _OpenIB(100, [], open_error=where)
    _intent, res, row = _lock_sell(tmp_path, held=100, ib=ib)
    assert ib.placed == [] and res["status"] == "BLOCKED" and row["status"] == "BLOCKED"
    assert "broker open orders unreadable" in res["messages"][-1]


@pytest.mark.parametrize("open_error", [None, "req"])
def test_i5_no_lock_open_orders_do_not_change_the_outcome(tmp_path, open_error):
    ib = _OpenIB(100, [_ext("", qty=50)], open_error=open_error)
    _intent, res, _row = _lock_sell(tmp_path, held=100, ib=ib, lock=False)
    assert [int(o.totalQuantity) for _c, o in ib.placed] == [100] and res["status"] != "BLOCKED"
    assert ib.req_all == 0


# ---------------------------------------------------------------- I7 CLI lease


def test_i7_reconcile_cli_holds_the_worker_lease_for_the_whole_command(tmp_path, monkeypatch):
    seen: dict = {}

    class _Ex:
        def __init__(self, *a, **k):
            self.lease_checker = None
            self.lease_generation_getter = None

        def reconcile_orders(self, store):
            cur = store.current_worker_lease()
            seen["holder"] = cur["worker_instance_id"]
            with pytest.raises(lease.LeaseHeld):  # a worker starting now is refused
                store.acquire_worker_lease(worker_instance_id="worker", ttl_seconds=90, now_utc=settings.utcnow())
            self.lease_checker(settings.utcnow())  # the command's own lease is live
            seen["gen"] = self.lease_generation_getter()
            return {"status": "OK"}

        def fetch_snapshot(self, probe_writable=False):
            return lg._snap(settings.utcnow())

    monkeypatch.setattr(cli.ibkr, "PaperExecutor", _Ex)
    lines: list[str] = []
    assert cli.reconcile_cmd(out=lines.append) == 0
    assert seen["holder"].startswith("cli-reconcile-") and seen["gen"] == 1
    with store_mod.DeskStore(settings.DB_PATH) as st:
        assert st.current_worker_lease()["released_utc"] is not None  # released afterwards


def test_i7_restore_holds_the_lease_and_never_clears_the_lock(tmp_path, monkeypatch):
    with store_mod.DeskStore(settings.DB_PATH) as st:
        st.ingest_news_item(
            item={"id": "n1", "source": "cnbc_top", "title": "AMD"}, mapped_etfs=["SOXL"], match_reasons=["x"], now_utc=NOW, market_session="RTH"
        )
    bk = backup.online_backup(settings.DB_PATH, tmp_path / "bk", now_utc=settings.utcnow()).path  # taken without a lock
    with store_mod.DeskStore(settings.DB_PATH) as st:
        st.set_reconciliation_lock(reasons=["POSITION_MISMATCH"], run_id="rec_x", now_utc=NOW)
    real_restore = backup.restore_backup
    during: list[str] = []

    def _restore(*a, **k):
        with store_mod.DeskStore(settings.DB_PATH) as st:  # a worker trying to start while the file is replaced
            try:
                st.acquire_worker_lease(worker_instance_id="worker", ttl_seconds=90, now_utc=settings.utcnow())
            except lease.LeaseHeld as exc:
                during.append(exc.holder_instance_id)
        return real_restore(*a, **k)

    monkeypatch.setattr(cli.backup, "restore_backup", _restore)
    lines: list[str] = []
    assert cli.restore_cmd([str(bk), "--force"], out=lines.append) == 0
    assert len(during) == 1 and during[0].startswith("cli-restore-")
    info = json.loads("\n".join(lines))
    assert info["reconciliation_required"] is True
    with store_mod.DeskStore(settings.DB_PATH) as st:
        lock = st.get_reconciliation_lock()
        assert lock is not None and lock["reasons"] == ["RESTORED_FROM_BACKUP", "POSITION_MISMATCH"]


def test_i7_failed_restore_releases_its_lease(tmp_path):
    with store_mod.DeskStore(settings.DB_PATH) as st:
        st.ingest_news_item(
            item={"id": "n1", "source": "cnbc_top", "title": "AMD"}, mapped_etfs=["SOXL"], match_reasons=["x"], now_utc=NOW, market_session="RTH"
        )
    lines: list[str] = []
    assert cli.restore_cmd([str(tmp_path / "missing.db"), "--force"], out=lines.append) == 1
    with store_mod.DeskStore(settings.DB_PATH) as st:
        cur = st.current_worker_lease()
        assert cur["worker_instance_id"].startswith("cli-restore-") and cur["released_utc"] is not None


def test_order_state_and_store_active_sets_agree():
    assert set(store_mod.ACTIVE_ORDER_STATUSES) == set(order_state.ACTIVE_STATUSES)
    assert set(store_mod.TERMINAL_ORDER_STATUSES) == set(order_state.TERMINAL_STATUSES)
