"""missed_fill.py: record one execution the desk never saw, from the broker's own statement. Offline: tmp SQLite and the
reconcile double of test_phase2_broker_state."""

from __future__ import annotations

import datetime as dt
import json
import sqlite3
import subprocess
import sys
from decimal import Decimal

import pytest

from event_desk import ledger, missed_fill, order_state
from event_desk import store as store_mod
from event_desk.tests import test_phase2_broker_state as bs

UTC = dt.timezone.utc
BOUGHT = dt.datetime(2026, 12, 4, 16, 2, tzinfo=UTC)
SENT = dt.datetime(2026, 12, 6, 6, 40, tzinfo=UTC)
CHECKED = dt.datetime(2026, 12, 8, 13, 14, tzinfo=UTC)
NOW = dt.datetime(2026, 12, 8, 14, 0, tzinfo=UTC)
SELL = "desk:res_s:LABU:SELL"
BUY = "desk:res_b:LABU:BUY"
FILL_TIME = "2026-12-07T09:30:01-05:00"


def _reconcile(db, tmp_path, *, positions=None, at=CHECKED):
    with store_mod.DeskStore(db) as store:
        ex = bs._rec_ex(bs._RecIB(positions=positions or {}), tmp_path, clock=lambda: at)
        ex.reconcile_orders(store)
        return store.list_reconcile_runs(limit=1)[0], store.get_reconciliation_lock()


def _sql(db, sql, *params):
    con = sqlite3.connect(db)
    try:
        with con:
            return con.execute(sql, params).fetchall()
    finally:
        con.close()


@pytest.fixture
def db(tmp_path):
    """LABU 7 bought; its market-on-open SELL left the account while the desk was off; the desk is locked."""
    path = tmp_path / "desk.db"
    with store_mod.DeskStore(path) as store:
        bs._order(store, BUY, sym="LABU", qty=7, created=BOUGHT)
        store.record_fill(fill_id="b1", order_ref=BUY, filled_qty=7, fill_price="247.49", fill_utc=BOUGHT, commission="1.00")
        bs._order(store, SELL, sym="LABU", action="SELL", qty=7, created=SENT, status="PRE_SUBMITTED", order_type="MKT")
    _sql(path, "UPDATE orders SET tif='OPG', target_session_date='2026-12-07', decision_ref_price='240.23' WHERE order_ref=?", SELL)
    _sql(path, "UPDATE orders SET source_mode='live'")  # the worker writes this; the shared test helper leaves it empty
    run, lock = _reconcile(path, tmp_path)
    assert run["result"] == "MISMATCH" and lock["active"]
    assert sorted(lock["reasons"]) == ["POSITION_MISMATCH", "UNRESOLVED_ACTIVE_ORDER"]
    return path


def _run(db, *extra, price="238.10", time=FILL_TIME, commission="1.01", ref=SELL, now=NOW):
    lines: list[str] = []
    argv = [f"--order-ref={ref}", f"--price={price}", f"--time={time}"]
    if commission is not None:
        argv.append(f"--commission={commission}")
    code = missed_fill.main([*argv, *extra], db_path=db, now=lambda: now, out=lambda s: lines.append(str(s)))
    return code, "\n".join(lines)


def _token(db, **kw):
    code, text = _run(db, **kw)
    assert code == 0, text
    return text.rsplit("--confirm=", 1)[1].split()[0]


def _apply(db, **kw):
    return _run(db, f"--confirm={_token(db, **kw)}", **kw)


def _dump(db):
    con = sqlite3.connect(db)
    try:
        return "\n".join(con.iterdump())
    finally:
        con.close()


# ------------------------------------------------------------------ the point of the tool


def test_recorded_fill_lets_the_next_reconcile_clear_the_lock(db, tmp_path):
    code, text = _apply(db)
    assert code == 0, text
    with store_mod.DeskStore(db) as store:
        order = store.get_order(SELL)
        assert (order["status"], order["filled_qty"], order["remaining_qty"]) == ("FILLED", 7, 0)
        assert Decimal(order["avg_fill_price"]) == Decimal("238.10")
        assert store.get_reconciliation_lock()["active"], "the tool itself never clears the lock"
    run, lock = _reconcile(db, tmp_path, at=NOW + dt.timedelta(minutes=5))
    assert run["result"] == "OK"
    assert lock is None, "cleared by the reconcile run"


def test_fill_row_is_stored_in_utc_and_marked_manual(db):
    assert _apply(db)[0] == 0
    with store_mod.DeskStore(db) as store:
        fill = [f for f in store.list_fills_raw("LABU") if f["order_ref"] == SELL][0]
        assert ledger.implied_positions(ledger.build_broker_ledger(store.list_fills_raw()))["LABU"] == 0
    assert fill["fill_utc"] == "2026-12-07T14:30:01+00:00"
    assert (fill["action"], fill["filled_qty"], fill["fill_price"]) == ("SELL", 7, "238.10")
    assert (fill["commission"], fill["commission_status"]) == ("1.01", "REPORTED")
    assert fill["exchange"] == "MANUAL" and fill["fill_id"].startswith("manual:")
    assert order_state.parse_exec_id(fill["fill_id"]) is None


def test_missing_commission_is_unknown_not_zero(db):
    assert _apply(db, commission=None)[0] == 0
    fill = _sql(db, "SELECT commission, commission_status FROM order_fills WHERE order_ref=?", SELL)[0]
    assert fill == (None, "UNAVAILABLE")


def test_only_the_missing_part_of_a_partly_filled_order_is_recorded(db, tmp_path):
    with store_mod.DeskStore(db) as store:
        store.record_fill(fill_id="s1", order_ref=SELL, filled_qty=3, fill_price="239", fill_utc="2026-12-07T14:30:00+00:00")
    _reconcile(db, tmp_path, at=CHECKED + dt.timedelta(minutes=1))
    assert _apply(db)[0] == 0
    qty = _sql(db, "SELECT filled_qty FROM order_fills WHERE order_ref=? AND fill_id LIKE 'manual:%'", SELL)
    assert qty == [(4,)]


# ------------------------------------------------------------------ preview


def test_preview_writes_nothing_and_shows_what_will_be_recorded(db):
    before = _dump(db)
    code, text = _run(db)
    assert code == 0
    assert _dump(db) == before
    assert not (db.parent / "backups").exists()
    for part in ("SELL 7 LABU", "238.10", "2026-12-07 14:30:01 UTC", "2026-12-07 09:30:01 New York", "2026-12-07 22:30:01 Taipei", "-67.74"):
        assert part in text, part


def test_no_arguments_lists_the_orders_that_can_be_fixed(db):
    lines: list[str] = []
    assert missed_fill.main([], db_path=db, now=lambda: NOW, out=lambda s: lines.append(str(s))) == 0
    assert SELL in "\n".join(lines) and BUY not in "\n".join(lines)


def test_a_price_far_from_the_decision_price_is_flagged(db):
    assert "WARNING" in _run(db, price="23.81")[1]
    assert "WARNING" not in _run(db)[1]


# ------------------------------------------------------------------ refusals: nothing is ever written


@pytest.mark.parametrize(
    ("kw", "why"),
    [
        ({"price": "0"}, "price"),
        ({"price": "-5"}, "price"),
        ({"price": "nan"}, "price"),
        ({"price": "abc"}, "price"),
        ({"time": "2026-12-07T09:30:01"}, "offset"),
        ({"time": "yesterday"}, "time"),
        ({"time": "2026-12-04T09:30:01-05:00"}, "before"),
        ({"time": "2026-12-08T09:30:01-05:00"}, "2026-12-07"),
        ({"time": "2026-12-07T22:30:01-05:00"}, "09:30"),
        ({"commission": "-1.01"}, "commission"),
        ({"commission": "99999"}, "commission"),
        ({"ref": "desk:nope:LABU:SELL"}, "no such order"),
        ({"ref": BUY}, "SELL"),
    ],
)
def test_bad_input_is_refused(db, kw, why):
    before = _dump(db)
    code, text = _run(db, **kw)
    assert code == 2 and why in text, text
    assert _dump(db) == before


def _refused(db, why, **kw):
    before = _dump(db)
    code, text = _run(db, "--confirm=whatever", **kw)
    assert code == 2 and why in text, text
    assert _dump(db) == before


def test_wrong_or_stale_token_is_refused(db):
    token = _token(db)
    _refused(db, "--confirm")
    before = _dump(db)
    assert _run(db, f"--confirm={token}", price="238.20")[0] == 2  # confirmed another price
    assert _dump(db) == before


def test_refused_when_the_broker_still_holds_the_shares(db, tmp_path):
    _reconcile(db, tmp_path, positions={"LABU": 7}, at=CHECKED + dt.timedelta(minutes=1))
    _refused(db, "does not show")


def test_refused_when_the_gap_is_not_the_missing_quantity(db, tmp_path):
    _reconcile(db, tmp_path, positions={"LABU": 2}, at=CHECKED + dt.timedelta(minutes=1))
    _refused(db, "5")


def test_refused_when_the_latest_full_reconcile_is_ok(db):
    _sql(db, "UPDATE reconcile_runs SET result='OK', details_json='{}'")
    _refused(db, "OK")


def test_an_incomplete_run_is_not_evidence_and_does_not_hide_the_full_one(db):
    _sql(
        db,
        "INSERT INTO reconcile_runs (run_id, started_utc, completed_utc, open_orders_ok, executions_ok, positions_ok, result, details_json)"
        " VALUES ('later', '2026-12-08T13:50:00+00:00', '2026-12-08T13:50:01+00:00', 0, 0, 0, 'INCOMPLETE', '{}')",
    )
    assert _run(db)[0] == 0
    _sql(db, "DELETE FROM reconcile_runs WHERE run_id != 'later'")
    assert _run(db)[0] == 2


def test_refused_for_a_finished_or_replay_order(db):
    _sql(db, "UPDATE orders SET is_replay=1 WHERE order_ref=?", SELL)
    _refused(db, "replay")
    _sql(db, "UPDATE orders SET is_replay=0, status='CANCELLED' WHERE order_ref=?", SELL)
    _refused(db, "CANCELLED")


def test_second_run_is_refused(db):
    token = _token(db)
    assert _run(db, f"--confirm={token}")[0] == 0
    before = _dump(db)
    code, text = _run(db, f"--confirm={token}")
    assert code == 2 and "FILLED" in text
    assert _dump(db) == before


# ------------------------------------------------------------------ apply: desk stopped, nothing else working


def test_apply_is_refused_while_a_worker_runs(db):
    token = _token(db)
    with store_mod.DeskStore(db) as store:
        store.acquire_worker_lease(worker_instance_id="w1", ttl_seconds=90, now_utc=NOW, pid=1, host="h")
    code, text = _run(db, f"--confirm={token}")
    assert code == 2 and "stop" in text.lower()
    assert _sql(db, "SELECT COUNT(*) FROM order_fills") == [(1,)]


def test_apply_is_refused_while_another_order_is_working(db):
    token = _token(db)
    with store_mod.DeskStore(db) as store:
        bs._order(store, "desk:res_t:TECL:BUY", sym="TECL", qty=1, created=NOW - dt.timedelta(minutes=2))
    code, text = _run(db)
    assert code == 0 and "TECL" in text
    code, text = _run(db, f"--confirm={token}")
    assert code == 2 and "TECL" in text
    assert _sql(db, "SELECT COUNT(*) FROM order_fills") == [(1,)]


def test_apply_makes_a_verified_backup_first_and_releases_the_lease(db):
    code, text = _apply(db)
    copies = list((db.parent / "backups").glob("desk-*.db"))
    assert code == 0 and len(copies) == 1 and str(copies[0]) in text
    assert _sql(copies[0], "SELECT status FROM orders WHERE order_ref=?", SELL) == [("PRE_SUBMITTED",)]
    with store_mod.DeskStore(db) as store:
        store.acquire_worker_lease(worker_instance_id="w2", ttl_seconds=90, now_utc=NOW, pid=1, host="h")


def test_nothing_is_written_when_the_backup_fails(db, monkeypatch):
    token = _token(db)

    def boom(*_a, **_k):
        raise missed_fill.backup.BackupError("disk full")

    monkeypatch.setattr(missed_fill.backup, "online_backup", boom)
    code, text = _run(db, f"--confirm={token}")
    assert code == 1 and "disk full" in text
    assert _sql(db, "SELECT COUNT(*) FROM order_fills") == [(1,)]
    with store_mod.DeskStore(db) as store:
        store.acquire_worker_lease(worker_instance_id="w2", ttl_seconds=90, now_utc=NOW, pid=1, host="h")


def test_apply_leaves_an_audit_line(db):
    assert _apply(db)[0] == 0
    rows = [json.loads(x) for x in (db.parent / missed_fill.AUDIT_NAME).read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 1
    assert (rows[0]["order_ref"], rows[0]["quantity"], rows[0]["price"], rows[0]["at_utc"]) == (SELL, 7, "238.10", NOW.isoformat())


def test_missing_database_is_refused_and_not_created(tmp_path):
    code, _ = _run(tmp_path / "none.db")
    assert code == 2 and not (tmp_path / "none.db").exists()


def test_the_module_never_loads_the_broker_or_the_env_file():
    code = "import sys, event_desk.missed_fill; print(sorted(m for m in sys.modules if m in ('event_desk.ibkr', 'ib_async', 'event_desk.worker')))"
    res = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60, check=True)
    assert res.stdout.strip() == "[]"
