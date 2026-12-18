"""Phase 2 fix round (F1-F7): completed-order evidence for rows older than the execution coverage, the v2 execution id
repair, the position re-check, CANCEL_REQUESTED entries, the cancel re-send, the per-order commission minimum and the
CLI lease heartbeat. Offline: fakes + tmp SQLite; reconcile never places an order (the fakes raise)."""

from __future__ import annotations

import datetime as dt
import sqlite3
import sys
import threading
import time
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

from event_desk import __main__ as cli
from event_desk import backfill_state, exits, ibkr, lease, order_state, settings
from event_desk import commission as cm
from event_desk import ledger as ledger_mod
from event_desk import store as store_mod
from event_desk.tests import test_ledger as tl
from event_desk.tests import test_phase1_lease_gate as lg
from event_desk.tests import test_phase2_broker_state as bs

D = Decimal
UTC = dt.timezone.utc
NOW = bs.NOW  # Monday 2026-12-07 10:00 ET
ACCT = bs.ACCT
OVERNIGHT = NOW - dt.timedelta(hours=16)  # Sunday evening New York: before the coverage window can ever reach
UNSET = sys.float_info.max  # ib_async UNSET_DOUBLE


def _completed(ref, status, filled, *, qty=100, sym="SOXL", action="SELL", account=ACCT, perm=555):
    """Shape of an ib_async completed-order Trade: OrderStatus carries only the status (filled stays 0.0) and the
    order has no orderId; the broker's filled quantity is Order.filledQuantity."""
    return SimpleNamespace(
        contract=SimpleNamespace(symbol=sym, secType="STK"),
        order=SimpleNamespace(orderRef=ref, orderId=0, permId=perm, account=account, action=action, totalQuantity=float(qty), filledQuantity=filled),
        orderStatus=SimpleNamespace(status=status, filled=0.0, orderId=0),
    )


class _CIB(bs._RecIB):
    def __init__(self, *, completed=(), completed_error=None, **kw):
        super().__init__(**kw)
        self.completed = list(completed)
        self.completed_error = completed_error
        self.completed_calls: list[bool] = []

    def reqCompletedOrders(self, apiOnly):  # noqa: N802
        self.completed_calls.append(apiOnly)
        if self.completed_error is not None:
            raise self.completed_error
        return list(self.completed)


def _position(st, qty=100):
    """A FILLED BUY of `qty` SOXL from the day before, so the position check has something to agree with."""
    ref = bs._order(st, "desk:prior:SOXL:BUY", qty=qty, status="SUBMITTED", created=NOW - dt.timedelta(days=3))
    st.record_fill(fill_id="prior1", order_ref=ref, filled_qty=qty, fill_price="40", fill_utc=NOW - dt.timedelta(days=3))
    assert st.get_order(ref)["status"] == "FILLED"


def _overnight_sell(st, ref="desk:opg:SOXL:SELL", qty=100):
    return bs._order(st, ref, action="SELL", qty=qty, order_type="MKT", created=OVERNIGHT)


def _active_refs(st):
    return {o["order_ref"] for o in st.list_open_or_reconcile_orders()}


# ---------------------------------------------------------------- F1 completed-order evidence


def test_f1_overnight_sell_cancelled_at_the_broker_with_no_fills_ends_cancelled_and_the_lock_clears(tmp_path):
    ref = "desk:opg:SOXL:SELL"
    with bs._db(tmp_path) as st:
        _position(st)
        _overnight_sell(st, ref)
        st.set_reconciliation_lock(reasons=["UNRESOLVED_ACTIVE_ORDER"], run_id=None, now_utc=NOW)
        ib = _CIB(completed=[_completed(ref, "Cancelled", 0.0)], positions={"SOXL": 100})
        out = bs._rec_ex(ib, tmp_path).reconcile_orders(st)
        row = st.get_order(ref)
        assert row["status"] == "CANCELLED" and row["filled_qty"] == 0 and row["terminal_confirmed_utc"]
        assert ref not in _active_refs(st)  # the shares it held for the SELL are released
        assert out["resolved_from_completed"] == 1 and out["result"] == "OK"
        assert st.get_reconciliation_lock() is None
        assert ib.cancelled == [] and ib.completed_calls == [False]


def test_f1_overnight_sell_filled_at_the_open_ends_filled_once_recorded_and_the_lock_clears(tmp_path):
    ref = "desk:opg:SOXL:SELL"
    with bs._db(tmp_path) as st:
        _position(st)
        _overnight_sell(st, ref)
        # right after the open: the broker's completed record says Filled 100 but the execution is not read yet
        ib = _CIB(completed=[_completed(ref, "Filled", 100.0)], positions={"SOXL": 0})
        out = bs._rec_ex(ib, tmp_path).reconcile_orders(st)
        assert st.get_order(ref)["status"] == "SUBMITTED" and st.reconciliation_required()
        assert out["result"] == "MISMATCH"
        # next run: the open-auction execution is read and recorded; the row ends FILLED, a clean run clears the lock
        ib.executions = [bs._fill(ref, "00025b46.6b21f38a.01.01", 100.0, side="SLD", time=NOW - dt.timedelta(minutes=30))]
        out = bs._rec_ex(ib, tmp_path).reconcile_orders(st)
        row = st.get_order(ref)
        assert row["status"] == "FILLED" and row["filled_qty"] == 100
        assert out["result"] == "OK" and st.get_reconciliation_lock() is None


def test_f1_partially_filled_old_row_cancelled_at_the_broker_keeps_its_fills_and_releases_the_rest(tmp_path):
    ref = "desk:opg:SOXL:SELL"
    with bs._db(tmp_path) as st:
        _position(st)
        _overnight_sell(st, ref)
        st.record_fill(fill_id="s60", order_ref=ref, filled_qty=60, fill_price="41", fill_utc=OVERNIGHT + dt.timedelta(hours=1))
        assert st.get_order(ref)["status"] == "PARTIALLY_FILLED"
        # OrderStatus.filled is 0.0 on a completed record: only Order.filledQuantity (60) may be compared
        ib = _CIB(completed=[_completed(ref, "Cancelled", 60.0)], positions={"SOXL": 40})
        out = bs._rec_ex(ib, tmp_path).reconcile_orders(st)
        row = st.get_order(ref)
        assert row["status"] == "CANCELLED" and row["filled_qty"] == 60 and ref not in _active_refs(st)
        assert out["result"] == "OK" and not st.reconciliation_required()


def test_f1_broker_filled_more_than_recorded_keeps_the_row_and_the_lock(tmp_path):
    ref = "desk:opg:SOXL:SELL"
    with bs._db(tmp_path) as st:
        _position(st)
        _overnight_sell(st, ref)
        st.record_fill(fill_id="s60", order_ref=ref, filled_qty=60, fill_price="41", fill_utc=OVERNIGHT + dt.timedelta(hours=1))
        ib = _CIB(completed=[_completed(ref, "Filled", 100.0)], positions={"SOXL": 40})
        out = bs._rec_ex(ib, tmp_path).reconcile_orders(st)
        assert st.get_order(ref)["status"] == "PARTIALLY_FILLED" and ref in _active_refs(st)
        assert out["result"] == "MISMATCH" and "UNRESOLVED_ACTIVE_ORDER" in st.get_reconciliation_lock()["reasons"]
        mm = st.get_reconcile_run(out["run_id"])["details"]["mismatches"][0]
        assert mm["broker_filled_qty"] == 100 and mm["desk_filled_qty"] == 60


@pytest.mark.parametrize(
    "record",
    [
        None,  # no broker record at all
        "unset_filled",  # ib_async UNSET_DOUBLE: unknown, never 0
        "inactive",  # not a broker terminal status
        "other_quantity",  # does not match the desk row
        "duplicate",  # two different records for one ref
    ],
)
def test_f1_without_usable_broker_evidence_the_row_and_the_lock_stay(tmp_path, record):
    ref = "desk:opg:SOXL:SELL"
    recs = {
        None: [],
        "unset_filled": [_completed(ref, "Cancelled", UNSET)],
        "inactive": [_completed(ref, "Inactive", 0.0)],
        "other_quantity": [_completed(ref, "Cancelled", 0.0, qty=90)],
        "duplicate": [_completed(ref, "Cancelled", 0.0, perm=1), _completed(ref, "Filled", 100.0, perm=2)],
    }[record]
    with bs._db(tmp_path) as st:
        _position(st)
        _overnight_sell(st, ref)
        out = bs._rec_ex(_CIB(completed=recs, positions={"SOXL": 100}), tmp_path).reconcile_orders(st)
        assert st.get_order(ref)["status"] == "SUBMITTED" and ref in _active_refs(st)
        assert out["result"] == "MISMATCH" and "UNRESOLVED_ACTIVE_ORDER" in st.get_reconciliation_lock()["reasons"]


def test_f1_completed_orders_read_failure_is_incomplete_coverage_and_ends_nothing(tmp_path):
    ref = "desk:opg:SOXL:SELL"
    with bs._db(tmp_path) as st:
        _position(st)
        _overnight_sell(st, ref)
        ib = _CIB(completed=[_completed(ref, "Cancelled", 0.0)], completed_error=TimeoutError("completed orders"), positions={"SOXL": 100})
        out = bs._rec_ex(ib, tmp_path).reconcile_orders(st)
        assert st.get_order(ref)["status"] == "SUBMITTED"
        run = st.get_reconcile_run(out["run_id"])
        assert run["details"]["completed_orders_ok"] is False and "TimeoutError" in run["details"]["completed_orders_error"]
        assert out["result"] != "OK" and st.reconciliation_required()
        # the same evidence read successfully later ends it
        ib.completed_error = None
        out = bs._rec_ex(ib, tmp_path).reconcile_orders(st)
        assert st.get_order(ref)["status"] == "CANCELLED" and out["result"] == "OK" and not st.reconciliation_required()


def test_f1_completed_orders_are_read_only_when_a_row_needs_them(tmp_path):
    ref = "desk:k:SOXL:BUY"
    with bs._db(tmp_path) as st:
        bs._order(st, ref, qty=10)
        ib = _CIB(trades=[bs._trade(ref)])
        bs._rec_ex(ib, tmp_path).reconcile_orders(st)
        assert ib.completed_calls == []


def test_f1_order_state_completed_event_rules():
    ev = order_state.BrokerEvent
    k = order_state.EV_BROKER_COMPLETED
    a = order_state.apply_broker_event
    assert a("SUBMITTED", 0, 10, ev(k, broker_status="Cancelled", broker_filled_qty=0)).new_status == "CANCELLED"
    assert a("PENDING_RECONCILE", 4, 10, ev(k, broker_status="ApiCancelled", broker_filled_qty=4)).new_status == "CANCELLED"
    assert a("PARTIALLY_FILLED", 10, 10, ev(k, broker_status="Filled", broker_filled_qty=10)).new_status == "FILLED"
    for st_, f, b in (("SUBMITTED", 0, 4), ("SUBMITTED", 4, 0), ("SUBMITTED", 4, None), ("SUBMITTED", 4, 11)):
        r = a(st_, f, 10, ev(k, broker_status="Cancelled", broker_filled_qty=b))
        assert r.new_status == st_ and r.needs_reconciliation and not r.release_reservation
    assert a("PENDING_SEND", 0, 10, ev(k, broker_status="Cancelled", broker_filled_qty=0)).new_status == "PENDING_SEND"
    assert a("CANCELLED", 0, 10, ev(k, broker_status="Filled", broker_filled_qty=10)).new_status == "CANCELLED"


def test_i4_order_older_than_the_coverage_window_needs_broker_completed_evidence(tmp_path):
    """Replaces the pinning test: such a row is no longer stuck forever; it ends on its broker record only."""
    ref = "desk:old:SOXL:BUY"
    with bs._db(tmp_path) as st:
        bs._order(st, ref, qty=10, status="PENDING_RECONCILE", created=NOW - dt.timedelta(hours=20))
        out = bs._rec_ex(_CIB(), tmp_path).reconcile_orders(st)
        assert st.get_order(ref)["status"] == "PENDING_RECONCILE" and out["result"] == "MISMATCH" and st.reconciliation_required()
        out = bs._rec_ex(_CIB(completed=[_completed(ref, "Cancelled", 0.0, qty=10, action="BUY")]), tmp_path).reconcile_orders(st)
        assert st.get_order(ref)["status"] == "CANCELLED" and out["result"] == "OK" and not st.reconciliation_required()


# ---------------------------------------------------------------- F2 execution id repair


LEGACY_ID = "00025b46.6b21f38a.01.01"
BASE = "00025b46.6b21f38a.01"


def _insert_legacy_fill(path, fill_id, *, qty=10, when="2026-12-07T14:50:00+00:00", ref="desk:o1:SOXL:BUY", commission="1.25"):
    conn = sqlite3.connect(path)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(order_fills)")}
    names = [
        "fill_id",
        "order_ref",
        "research_id",
        "symbol",
        "action",
        "filled_qty",
        "fill_price",
        "fill_utc",
        "cumulative_qty",
        "remaining_qty",
        "commission",
        "exchange",
    ]
    vals = [fill_id, ref, "res_x", "SOXL", "BUY", qty, "40", when, qty, 0, commission, ""]
    if "commission_status" in cols:  # a database the first v2 step migrated: ids left NULL
        names.append("commission_status")
        vals.append("REPORTED")
    conn.execute(f"INSERT INTO order_fills ({', '.join(names)}) VALUES ({', '.join('?' for _ in vals)})", vals)
    conn.commit()
    conn.close()


def _v1_db(tmp_path, fill_ids):
    path = tmp_path / "legacy.db"
    with store_mod.DeskStore(path) as st:
        bs._order(st, "desk:o1:SOXL:BUY", qty=30)
    bs._downgrade_to_v1(path)
    for i, fid in enumerate(fill_ids):
        _insert_legacy_fill(path, fid, when=f"2026-12-07T14:5{i}:00+00:00")
    return path


def test_f2_v1_migration_fills_exec_ids_and_a_later_correction_is_counted_once(tmp_path):
    path = _v1_db(tmp_path, [LEGACY_ID, "plain-id"])
    with store_mod.DeskStore(path) as st:
        rows = {r["fill_id"]: r for r in st.list_fills_raw()}
        assert (rows[LEGACY_ID]["broker_exec_id"], rows[LEGACY_ID]["exec_revision"]) == (BASE, 1)
        assert rows[LEGACY_ID]["commission"] == "1.25" and rows["plain-id"]["broker_exec_id"] is None  # nothing else rewritten
        assert st.exec_id_repair == {"repaired": 1, "collisions": 0}
        res = st.record_fill_ex(
            fill_id="00025b46.6b21f38a.01.02",
            order_ref="desk:o1:SOXL:BUY",
            filled_qty=10,
            fill_price="40",
            fill_utc="2026-12-07T14:50:00+00:00",
            broker_exec_id=BASE,
            exec_revision=2,
        )
        assert res["inserted"]
        rows = {r["fill_id"]: r for r in st.list_fills_raw()}
        assert rows[LEGACY_ID]["superseded"] == 1
        assert st.get_order("desk:o1:SOXL:BUY")["filled_qty"] == 20  # the correction replaced the legacy fill, plus plain-id
        implied = ledger_mod.implied_positions(ledger_mod.build_broker_ledger(st.list_fills_raw()))
        assert implied["SOXL"] == 20


def test_f2_two_legacy_rows_splitting_to_the_same_id_do_not_fail_the_migration(tmp_path):
    path = _v1_db(tmp_path, [LEGACY_ID, LEGACY_ID + " "])  # the same execution id, once with a trailing blank
    with store_mod.DeskStore(path) as st:
        rows = sorted(st.list_fills_raw(), key=lambda r: r["fill_id"])
        assert [(r["fill_id"], r["broker_exec_id"]) for r in rows] == [(LEGACY_ID, BASE), (LEGACY_ID + " ", None)]
        assert st.exec_id_repair == {"repaired": 1, "collisions": 1}
        assert int(st._conn.execute("PRAGMA user_version").fetchone()[0]) == 5


def test_f2_database_migrated_by_the_old_v2_step_is_repaired_on_open_idempotently(tmp_path):
    path = tmp_path / "old_v2.db"
    with store_mod.DeskStore(path) as st:
        bs._order(st, "desk:o1:SOXL:BUY", qty=30)
    _insert_legacy_fill(path, LEGACY_ID)  # already user_version 2, broker_exec_id NULL
    with store_mod.DeskStore(path) as st:
        row = st.list_fills_raw()[0]
        assert (row["broker_exec_id"], row["exec_revision"], row["commission"]) == (BASE, 1, "1.25")
        bk = st.pre_migration_backup
        assert bk is not None and "exec-id-repair" in bk.parent.name
    conn = sqlite3.connect(bk)  # the copy is the database before the repair
    assert conn.execute("SELECT broker_exec_id FROM order_fills").fetchone()[0] is None
    conn.close()
    before = sorted(p.name for p in (tmp_path / "backups").iterdir())
    with store_mod.DeskStore(path) as st:  # nothing left to repair: no write, no second backup
        assert st.pre_migration_backup is None and st.exec_id_repair == {"repaired": 0, "collisions": 0}
        assert st.list_fills_raw()[0]["broker_exec_id"] == BASE
    assert sorted(p.name for p in (tmp_path / "backups").iterdir()) == before


# ---------------------------------------------------------------- F3 position re-check


class _LateFillIB(bs._RecIB):
    """The execution lands at the broker after the first execution read but before the position read."""

    def __init__(self, fill, *, second_error=False, **kw):
        super().__init__(**kw)
        self._late = fill
        self._second_error = second_error
        self.exec_reads = 0

    def reqExecutions(self):  # noqa: N802
        self.exec_reads += 1
        if self.exec_reads == 1:
            return []
        if self._second_error:
            raise TimeoutError("executions")
        return [self._late]


def test_f3_fill_between_the_reads_is_not_a_position_mismatch(tmp_path):
    ref = "desk:late:SOXL:BUY"
    with bs._db(tmp_path) as st:
        bs._order(st, ref, qty=10)
        ib = _LateFillIB(bs._fill(ref, "late1", 10.0), trades=[bs._trade(ref)], positions={"SOXL": 10})
        out = bs._rec_ex(ib, tmp_path).reconcile_orders(st)
        assert ib.exec_reads == 2
        assert out["result"] == "OK" and not st.reconciliation_required()
        assert st.get_order(ref)["status"] == "FILLED"
        assert st.get_reconcile_run(out["run_id"])["details"]["position_recheck"]["result"] == "CLEARED_BY_SECOND_READ"


def test_f3_mismatch_that_survives_or_cannot_be_rechecked_sets_the_lock(tmp_path):
    ref = "desk:late:SOXL:BUY"
    with bs._db(tmp_path) as st:
        bs._order(st, ref, qty=10)
        ib = _LateFillIB(bs._fill(ref, "late1", 10.0), second_error=True, trades=[bs._trade(ref)], positions={"SOXL": 10})
        out = bs._rec_ex(ib, tmp_path).reconcile_orders(st)
        assert out["result"] == "MISMATCH" and st.get_reconciliation_lock()["reasons"] == ["POSITION_MISMATCH"]
    with bs._db(tmp_path / "b") as st:
        bs._order(st, ref, qty=10)
        ib = bs._RecIB(trades=[bs._trade(ref)], positions={"SOXL": 7})  # a real difference: both reads agree on it
        out = bs._rec_ex(ib, tmp_path).reconcile_orders(st)
        assert st.get_reconcile_run(out["run_id"])["details"]["position_recheck"]["result"] == "CONFIRMED"
        assert st.get_reconciliation_lock()["reasons"] == ["POSITION_MISMATCH"]


# ---------------------------------------------------------------- F4 CANCEL_REQUESTED entries


def test_f4_a_cancel_requested_buy_with_a_partial_fill_is_still_the_entry(tmp_path, monkeypatch):
    ref = "desk:e1:SOXL:BUY"
    with bs._db(tmp_path) as st:
        bs._order(st, ref, qty=10)
        st.record_fill(fill_id="e1a", order_ref=ref, filled_qty=4, fill_price="40", fill_utc=NOW - dt.timedelta(minutes=2))
        assert st.update_order_state(ref, status="CANCEL_REQUESTED", cancel_requested_utc=NOW, cancel_reason="CANCEL_AFTER_EXPIRED")
        detail = {"decisions": [{"symbol": "SOXL", "action": "BUY", "stop_pct": 7, "holding_days": 3, "playbook": "pb"}]}
        monkeypatch.setattr(st, "get_research_detail", lambda _rid: detail)
        e = exits._latest_entry_for_symbol(st, "SOXL")
        assert e is not None and e["order_ref"] == ref and e["stop_pct"] == 7.0
        b = backfill_state.entry_as_of(st, "SOXL", NOW)
        assert b is not None and b["order_ref"] == ref and b["stop_pct"] == 7.0 and b["entry_price"] == "40.0000"
    assert order_state.ENTRY_SOURCE_STATUSES == {"FILLED", "PARTIALLY_FILLED", "SUBMITTED", "PRE_SUBMITTED", "CANCEL_REQUESTED"}


# ---------------------------------------------------------------- F5 cancel re-send


def _expired_lmt(st, ref):
    return bs._order(st, ref, qty=10, cancel_after=NOW - dt.timedelta(minutes=1))


def test_f5_a_lost_expiry_cancel_is_resent_after_the_timeout_only(tmp_path):
    ref = "desk:rs:SOXL:BUY"
    clock = bs._Clock(NOW)
    with bs._db(tmp_path) as st:
        _expired_lmt(st, ref)
        ib = bs._RecIB(trades=[bs._trade(ref, "Submitted")], after_cancel="Submitted")  # the cancel never arrives
        bs._rec_ex(ib, tmp_path, clock=clock).reconcile_orders(st)
        first = st.get_order(ref)["cancel_requested_utc"]
        assert ib.cancelled == [ref] and st.get_order(ref)["status"] == "CANCEL_REQUESTED"
        clock.now = NOW + dt.timedelta(seconds=59)  # before the timeout: nothing
        out = bs._rec_ex(ib, tmp_path, clock=clock).reconcile_orders(st)
        assert ib.cancelled == [ref] and out["cancel_resent"] == 0
        clock.now = NOW + dt.timedelta(seconds=61)  # still working at the broker: sent again, the timer restarts
        out = bs._rec_ex(ib, tmp_path, clock=clock).reconcile_orders(st)
        row = st.get_order(ref)
        assert ib.cancelled == [ref, ref] and out["cancel_resent"] == 1
        assert row["status"] == "CANCEL_REQUESTED" and row["cancel_requested_utc"] != first
        assert settings.parse_utc(row["cancel_requested_utc"]) == clock.now and "cancel re-sent" in row["messages"][-1]
        clock.now = NOW + dt.timedelta(seconds=90)
        bs._rec_ex(ib, tmp_path, clock=clock).reconcile_orders(st)
        assert ib.cancelled == [ref, ref]


@pytest.mark.parametrize("case", ["unlisted", "pending_cancel", "no_lease", "configured_longer"])
def test_f5_no_resend_when_unlisted_already_cancelling_without_the_lease_or_before_the_configured_time(tmp_path, case):
    ref = "desk:rs:SOXL:BUY"
    clock = bs._Clock(NOW)
    with bs._db(tmp_path) as st:
        _expired_lmt(st, ref)
        trade = bs._trade(ref, "Submitted")
        ib = bs._RecIB(trades=[trade], after_cancel="Submitted")
        bs._rec_ex(ib, tmp_path, clock=clock).reconcile_orders(st)
        first = st.get_order(ref)["cancel_requested_utc"]
        clock.now = NOW + dt.timedelta(seconds=120)
        checker, cfg = None, None
        if case == "unlisted":
            ib.trade_list = []
            ib.reqExecutions = None  # no coverage either: the row stays CANCEL_REQUESTED
        elif case == "pending_cancel":
            trade.orderStatus.status = "PendingCancel"
        elif case == "no_lease":

            def checker(_now):
                raise lease.LeaseLost("gone")

        else:
            cfg = {"reconcile": {"cancel_resend_seconds": 300}}
        bs._rec_ex(ib, tmp_path, clock=clock, lease_checker=checker, cfg=cfg).reconcile_orders(st)
        row = st.get_order(ref)
        assert ib.cancelled == [ref] and row["status"] == "CANCEL_REQUESTED" and row["cancel_requested_utc"] == first


def test_f5_the_broker_cancel_call_has_one_site():
    src = Path(ibkr.__file__).read_text(encoding="utf-8")
    assert src.count("ib.cancelOrder(") == 1 and src.count("ib.placeOrder(") == 1


# ---------------------------------------------------------------- F6 per-order minimum once


def test_f6_an_order_split_over_two_trades_is_charged_the_minimum_once():
    f = tl.fill
    fills = [
        f("A1", "desk:A", "AAPL", "BUY", 10, "10.00", "2026-12-01T15:00:00+00:00", None, "UNAVAILABLE"),
        f("S1", "desk:S", "AAPL", "SELL", 10, "11.00", "2026-12-01T15:10:00+00:00", None, "UNAVAILABLE"),
        f("B1", "desk:B", "AAPL", "BUY", 10, "10.00", "2026-12-01T15:20:00+00:00", None, "UNAVAILABLE"),
        f("S2", "desk:S", "AAPL", "SELL", 10, "12.00", "2026-12-01T15:30:00+00:00", None, "UNAVAILABLE"),
    ]
    led = ledger_mod.build_broker_ledger(fills, model=tl.MODEL)
    trades = led["entries"]
    assert len(trades) == 2 and all(t["status"] == "CLOSED" for t in trades)
    # A, B and S are each charged the 1.00 minimum once: 3.00 in all (S's 1.00 shared 0.50 / 0.50 by the two trades)
    assert [t["estimated_commission"] for t in trades] == [D("1.50"), D("1.50")]
    tot = led["totals"]
    assert tot["estimated_commission"] == D("3.00") == sum(t["estimated_commission"] for t in trades)
    assert tot["estimated_net_trading_pnl"] == sum(t["estimated_net_trading_pnl"] for t in trades) == D("30.00") - D("3.00")
    assert tot["estimated_commission_status"] == cm.ESTIMATED
    assert led["commission_model"]["allocation"] == "per_order_once_pro_rata_by_quantity"


def test_f6_allocation_sums_exactly_to_the_order_estimate():
    fills = [tl.fill(f"X{i}", "desk:X", "AAPL", "SELL", 1, "10", f"2026-12-01T15:0{i}:00+00:00", None, "UNAVAILABLE") for i in range(3)]
    shares = cm.allocate_order_estimates(fills, tl.MODEL)
    assert shares == [D("0.33"), D("0.33"), D("0.34")] and sum(shares) == D("1.00")
    assert cm.allocate_order_estimates(fills, None) == [None, None, None]


# ---------------------------------------------------------------- F7 CLI lease heartbeat


def test_f7_cli_heartbeat_keeps_a_short_lease_alive_and_stops(tmp_path):
    with bs._db(tmp_path) as st:
        held = st.acquire_worker_lease(worker_instance_id="cli-x", ttl_seconds=0.6, now_utc=settings.utcnow())
        hb = cli._CliLeaseHeartbeat(st, held, ttl_seconds=0.6, renew_seconds=0.1)
        hb.start()
        try:
            time.sleep(1.2)  # twice the TTL: without renewal the lease would be gone
            hb.check()
            assert hb.current.lease_expires_utc > held.lease_expires_utc
        finally:
            hb.stop()
        assert not any(t.name == "desk-cli-lease-heartbeat" for t in threading.enumerate())
        time.sleep(0.8)  # stopped: it now expires
        with pytest.raises(lease.LeaseLost):
            hb.check()


def test_f7_reconcile_cli_stops_before_any_further_write_when_the_lease_is_lost(tmp_path, monkeypatch):
    calls: list[str] = []

    class _Ex:
        def __init__(self, *a, **k):
            self.lease_checker = None
            self.lease_generation_getter = None

        def reconcile_orders(self, store):
            calls.append("reconcile")
            # another holder takes the lease over (e.g. the command was suspended past its TTL)
            store._conn.execute("UPDATE worker_lease SET released_utc = ?", (settings.utcnow().isoformat(),))
            store.acquire_worker_lease(worker_instance_id="worker", ttl_seconds=90, now_utc=settings.utcnow())
            return {"status": "OK"}

        def fetch_snapshot(self, probe_writable=False):
            calls.append("snapshot")
            return lg._snap(settings.utcnow())

    monkeypatch.setattr(cli.ibkr, "PaperExecutor", _Ex)
    lines: list[str] = []
    assert cli.reconcile_cmd(out=lines.append) == 3
    assert calls == ["reconcile"] and "lease lost" in lines[-1]
    with store_mod.DeskStore(settings.DB_PATH) as st:
        assert st.latest_holdings_snapshot() is None
        assert st.current_worker_lease()["worker_instance_id"] == "worker"  # the other holder's lease is untouched
    assert not any(t.name == "desk-cli-lease-heartbeat" for t in threading.enumerate())
# ---------------------------------------------------------------- R1 legacy correction pairs stored before v2


OTHER_ID = "00025b46.0000beef.01.01"  # another execution of the same order, one revision only


def _set_order_totals(path, ref, filled_qty):
    """What the old code stored: order totals summed over both revisions."""
    conn = sqlite3.connect(path)
    conn.execute("UPDATE orders SET filled_qty = ? WHERE order_ref = ?", (filled_qty, ref))
    conn.commit()
    conn.close()


def _backup_dirs(tmp_path):
    root = tmp_path / "backups"
    return sorted(p.name for p in root.iterdir()) if root.exists() else []


def test_r1_legacy_correction_pair_counts_the_highest_revision_once(tmp_path, caplog):
    ref = "desk:o1:SOXL:BUY"
    path = _v1_db(tmp_path, [LEGACY_ID, BASE + ".02", OTHER_ID])
    _set_order_totals(path, ref, 30)
    with caplog.at_level("WARNING", logger=store_mod.logger.name), store_mod.DeskStore(path) as st:
        rows = {r["fill_id"]: r for r in st.list_fills_raw()}
        assert (rows[LEGACY_ID]["exec_revision"], rows[LEGACY_ID]["superseded"]) == (1, 1)
        assert (rows[BASE + ".02"]["exec_revision"], rows[BASE + ".02"]["superseded"]) == (2, 0)
        assert rows[OTHER_ID]["superseded"] == 0  # a group with a single revision is untouched
        assert sorted(f["fill_id"] for f in st.list_fills()) == sorted([BASE + ".02", OTHER_ID])
        implied = ledger_mod.implied_positions(ledger_mod.build_broker_ledger(st.list_fills_raw()))
        assert implied["SOXL"] == 20  # rev 2 once plus the other execution
        assert st.get_order(ref)["filled_qty"] == 30  # the stored total is not rewritten
        assert st.exec_id_superseded == {"superseded": 1, "order_refs": [ref]}
    assert any("revision repair" in r.getMessage() and ref in r.getMessage() for r in caplog.records)
    before = _backup_dirs(tmp_path)
    snapshot = sorted(tuple(r) for r in sqlite3.connect(path).execute("SELECT * FROM order_fills").fetchall())
    with store_mod.DeskStore(path) as st:  # reopening changes nothing and writes no second backup
        assert st.pre_migration_backup is None and st.exec_id_superseded == {
            "superseded": 0,
            "order_refs": [],
        }
    assert _backup_dirs(tmp_path) == before
    assert (
        sorted(tuple(r) for r in sqlite3.connect(path).execute("SELECT * FROM order_fills").fetchall())
        == snapshot
    )


def test_r1_pair_left_counted_twice_at_user_version_2_is_repaired_after_a_backup(tmp_path):
    path = tmp_path / "old_v2.db"
    ref = "desk:o1:SOXL:BUY"
    with store_mod.DeskStore(path) as st:
        bs._order(st, ref, qty=30)
    conn = sqlite3.connect(path)
    for fid, rev, when in (
        (LEGACY_ID, 1, "2026-12-07T14:50:00+00:00"),
        (BASE + ".02", 2, "2026-12-07T14:51:00+00:00"),
    ):
        conn.execute(
            "INSERT INTO order_fills (fill_id, order_ref, research_id, symbol, action, filled_qty, fill_price, fill_utc,"
            " cumulative_qty, remaining_qty, commission, exchange, broker_exec_id, exec_revision, superseded, commission_status)"
            " VALUES (?, ?, 'res_x', 'SOXL', 'BUY', 10, '40', ?, 10, 0, '1.25', '', ?, ?, 0, 'REPORTED')",
            (fid, ref, when, BASE, rev),
        )
    conn.commit()
    conn.close()
    with store_mod.DeskStore(path) as st:
        assert [f["fill_id"] for f in st.list_fills()] == [BASE + ".02"]
        bk = st.pre_migration_backup
        assert bk is not None and "exec-id-repair" in bk.parent.name
    conn = sqlite3.connect(bk)  # the copy is the database before the repair
    assert conn.execute("SELECT SUM(superseded) FROM order_fills").fetchone()[0] == 0
    conn.close()


# ---------------------------------------------------------------- R2 ledger key of a legacy row left NULL


def test_r2_legacy_row_left_null_on_a_collision_is_counted_once_in_the_ledger(tmp_path):
    path = _v1_db(tmp_path, [LEGACY_ID, LEGACY_ID + " "])
    with store_mod.DeskStore(path) as st:
        raw = st.list_fills_raw()
        assert sorted((r["fill_id"], r["broker_exec_id"]) for r in raw) == [
            (LEGACY_ID, BASE),
            (LEGACY_ID + " ", None),
        ]
        counted, excluded = ledger_mod.latest_revisions(raw)
        assert [(f["fill_id"], f["broker_exec_id"], f["exec_revision"]) for f in counted] == [
            (LEGACY_ID, BASE, 1)
        ]
        assert [(x["reason"], x["fill_id"], x["kept_fill_id"]) for x in excluded] == [
            (ledger_mod.DUPLICATE_LEGACY_EXECUTION, LEGACY_ID + " ", LEGACY_ID)
        ]
        assert ledger_mod.implied_positions(ledger_mod.build_broker_ledger(raw))["SOXL"] == 10


def test_r2_legacy_rows_of_one_execution_keep_the_first_stored_and_the_highest_revision():
    def row(fid, rowid, qty=10, bid=None, rev=0):
        r = tl.fill(
            fid,
            "desk:o1",
            "SOXL",
            "BUY",
            qty,
            "40.00",
            "2026-12-01T15:00:00+00:00",
            "1",
            "REPORTED",
            bid,
            rev,
            0,
        )
        return {**r, "rowid": rowid}

    # equal revision: the lower rowid is kept whatever the input or fill_id order
    a, b = row(LEGACY_ID + " ", 1), row(LEGACY_ID, 2, bid=BASE, rev=1)
    for rows in ([a, b], [b, a]):
        counted, excluded = ledger_mod.latest_revisions(rows)
        assert [f["fill_id"] for f in counted] == [LEGACY_ID + " "]
        assert [(x["reason"], x["fill_id"]) for x in excluded] == [
            (ledger_mod.DUPLICATE_LEGACY_EXECUTION, LEGACY_ID)
        ]
    # a legacy NULL row of revision 1 and a repaired revision 2 of the same execution: revision 2 only
    counted, excluded = ledger_mod.latest_revisions(
        [row(LEGACY_ID, 1), row(BASE + ".02", 2, qty=7, bid=BASE, rev=2)]
    )
    assert [(f["fill_id"], f["filled_qty"]) for f in counted] == [(BASE + ".02", 7)]
    assert [x["reason"] for x in excluded] == [ledger_mod.SUPERSEDED_REVISION]
    # a fill_id without the IB shape is not parsed
    counted, _ = ledger_mod.latest_revisions([row("plain-1", 1), row("plain-1 ", 2)])
    assert len(counted) == 2


# ---------------------------------------------------------------- R3 / R4 completed-order record of the wrong order


@pytest.mark.parametrize(
    "case",
    [
        "blank_account",
        "other_account",
        "other_symbol",
        "other_action",
    ],
)
def test_r3_r4_completed_record_with_the_right_ref_but_another_order_is_no_evidence(tmp_path, case):
    ref = "desk:opg:SOXL:SELL"
    rec = {
        "blank_account": _completed(ref, "Cancelled", 0.0, account=""),
        "other_account": _completed(ref, "Cancelled", 0.0, account="DU7654321"),
        "other_symbol": _completed(ref, "Cancelled", 0.0, sym="SOXS"),
        "other_action": _completed(ref, "Cancelled", 0.0, action="BUY"),
    }[case]
    with bs._db(tmp_path) as st:
        _position(st)
        _overnight_sell(st, ref)
        before = st.get_order(ref)
        out = bs._rec_ex(_CIB(completed=[rec], positions={"SOXL": 100}), tmp_path).reconcile_orders(st)
        row = st.get_order(ref)
        assert {
            k: row[k] for k in ("status", "filled_qty", "completed_utc", "terminal_confirmed_utc", "messages")
        } == {
            k: before[k]
            for k in ("status", "filled_qty", "completed_utc", "terminal_confirmed_utc", "messages")
        }
        assert row["status"] == "SUBMITTED" and ref in _active_refs(
            st
        )  # the shares stay reserved for the SELL
        assert out["resolved_from_completed"] == 0
        assert (
            out["result"] == "MISMATCH"
            and "UNRESOLVED_ACTIVE_ORDER" in st.get_reconciliation_lock()["reasons"]
        )


# ---------------------------------------------------------------- R5 revision scope per order; R6 rowid tie-break


def test_r5_same_broker_id_on_two_orders_is_counted_for_both_in_the_ledger():
    a = tl.fill("a1", "desk:o1", "SOXL", "BUY", 10, "40.00", "2026-12-01T15:00:00+00:00", "1", "REPORTED", BASE, 0)
    b = tl.fill("b1", "desk:o2", "SOXL", "BUY", 10, "40.00", "2026-12-01T15:00:00+00:00", "1", "REPORTED", BASE, 0)
    c = tl.fill("b2", "desk:o2", "SOXL", "BUY", 7, "40.00", "2026-12-01T15:00:00+00:00", "1", "REPORTED", BASE, 3)
    counted, excluded = ledger_mod.latest_revisions([a, b])
    assert sorted(f["fill_id"] for f in counted) == ["a1", "b1"] and excluded == []
    # a higher revision on o2 supersedes o2's row only, never o1's
    counted, excluded = ledger_mod.latest_revisions([a, b, c])
    assert sorted((f["fill_id"], f["filled_qty"]) for f in counted) == [("a1", 10), ("b2", 7)]
    assert [(x["reason"], x["fill_id"]) for x in excluded] == [(ledger_mod.SUPERSEDED_REVISION, "b1")]
    assert ledger_mod.implied_positions(ledger_mod.build_broker_ledger([a, b, c]))["SOXL"] == 17


def test_r5_store_repair_does_not_supersede_across_orders(tmp_path):
    path = tmp_path / "x_orders.db"
    with store_mod.DeskStore(path) as st:
        bs._order(st, "desk:o1:SOXL:BUY", qty=30)
        bs._order(st, "desk:o2:SOXL:BUY", qty=30)
    conn = sqlite3.connect(path)
    for fid, ref, rev in ((LEGACY_ID, "desk:o1:SOXL:BUY", 1), (BASE + ".02", "desk:o2:SOXL:BUY", 2)):
        conn.execute(
            "INSERT INTO order_fills (fill_id, order_ref, research_id, symbol, action, filled_qty, fill_price, fill_utc,"
            " cumulative_qty, remaining_qty, commission, exchange, broker_exec_id, exec_revision, superseded, commission_status)"
            " VALUES (?, ?, 'res_x', 'SOXL', 'BUY', 10, '40', '2026-12-07T14:50:00+00:00', 10, 0, '1.25', '', ?, ?, 0, 'REPORTED')",
            (fid, ref, BASE, rev),
        )
    conn.commit()
    conn.close()
    with store_mod.DeskStore(path) as st:  # reopen runs the revision repair
        assert {r["fill_id"]: r["superseded"] for r in st.list_fills_raw()} == {LEGACY_ID: 0, BASE + ".02": 0}
        assert st.exec_id_superseded["superseded"] == 0
        assert ledger_mod.implied_positions(ledger_mod.build_broker_ledger(st.list_fills_raw()))["SOXL"] == 20


def test_r6_list_fills_raw_returns_rowid_and_the_ledger_keeps_the_lower_rowid(tmp_path):
    path = tmp_path / "legacy_rowid.db"
    with store_mod.DeskStore(path) as st:
        bs._order(st, "desk:o1:SOXL:BUY", qty=30)
    bs._downgrade_to_v1(path)
    # stored first (lower rowid) but with the LATER fill time, so input order disagrees with storage order
    _insert_legacy_fill(path, LEGACY_ID, when="2026-12-07T14:59:00+00:00")
    _insert_legacy_fill(path, LEGACY_ID + " ", when="2026-12-07T14:50:00+00:00")
    with store_mod.DeskStore(path) as st:
        raw = st.list_fills_raw()
        assert [r["fill_id"] for r in raw] == [LEGACY_ID + " ", LEGACY_ID]
        assert {r["fill_id"]: r["rowid"] for r in raw} == {LEGACY_ID: 1, LEGACY_ID + " ": 2}
        assert {r["fill_id"]: r["broker_exec_id"] for r in raw} == {LEGACY_ID: BASE, LEGACY_ID + " ": None}
        counted, excluded = ledger_mod.latest_revisions(raw)
        assert [f["fill_id"] for f in counted] == [LEGACY_ID]
        assert [(x["fill_id"], x["kept_fill_id"]) for x in excluded] == [(LEGACY_ID + " ", LEGACY_ID)]
        ledger = ledger_mod.build_broker_ledger(raw)
        published = [f for e in ledger["entries"] for f in e["fills"]]
        assert [f["fill_id"] for f in published] == [LEGACY_ID] and "rowid" not in published[0]
