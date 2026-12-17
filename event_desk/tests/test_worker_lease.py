from __future__ import annotations

import sqlite3
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from event_desk import lease as L

T0 = datetime(2026, 12, 17, 15, 0, 0, tzinfo=timezone.utc)


def _connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path), isolation_level=None, timeout=30)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=30000")
    return conn


@pytest.fixture
def dbs(tmp_path):
    path = tmp_path / "lease.db"
    a, b = _connect(path), _connect(path)
    L.ensure_schema(a)
    yield path, a, b
    a.close()
    b.close()


def test_second_acquire_held(dbs):
    _, a, b = dbs
    la = L.acquire(a, worker_instance_id="A", ttl_seconds=60, now_utc=T0, pid=1, host="h")
    assert la.lease_generation == 1
    with pytest.raises(L.LeaseHeld) as ei:
        L.acquire(b, worker_instance_id="B", ttl_seconds=60, now_utc=T0 + timedelta(seconds=30))
    assert ei.value.holder_instance_id == "A" and ei.value.pid == 1 and ei.value.host == "h"
    # same instance id is also refused while unexpired
    with pytest.raises(L.LeaseHeld):
        L.acquire(a, worker_instance_id="A", ttl_seconds=60, now_utc=T0 + timedelta(seconds=30))
    L.assert_held(a, la, now_utc=T0 + timedelta(seconds=30))


def test_takeover_after_expiry_fences_old_holder(dbs):
    _, a, b = dbs
    la = L.acquire(a, worker_instance_id="A", ttl_seconds=60, now_utc=T0)
    later = T0 + timedelta(seconds=60)  # expires_utc <= now counts as expired
    lb = L.acquire(b, worker_instance_id="B", ttl_seconds=60, now_utc=later)
    assert lb.lease_generation == 2
    with pytest.raises(L.LeaseLost):
        L.renew(a, la, ttl_seconds=60, now_utc=later)
    with pytest.raises(L.LeaseLost):
        L.assert_held(a, la, now_utc=later)
    L.assert_held(b, lb, now_utc=later)


def test_renew_extends(dbs):
    _, a, b = dbs
    la = L.acquire(a, worker_instance_id="A", ttl_seconds=60, now_utc=T0)
    t1 = T0 + timedelta(seconds=40)
    la2 = L.renew(a, la, ttl_seconds=60, now_utc=t1)
    assert la2.lease_generation == la.lease_generation
    assert la2.lease_expires_utc > la.lease_expires_utc
    with pytest.raises(L.LeaseHeld):
        L.acquire(b, worker_instance_id="B", ttl_seconds=60, now_utc=T0 + timedelta(seconds=70))
    assert L.current(b)["renewed_utc"] == t1.isoformat(timespec="microseconds")


def test_expired_untaken_renew_is_lost_then_reacquire_bumps(dbs):
    _, a, _b = dbs
    la = L.acquire(a, worker_instance_id="A", ttl_seconds=10, now_utc=T0)
    late = T0 + timedelta(seconds=11)
    with pytest.raises(L.LeaseLost):
        L.renew(a, la, ttl_seconds=10, now_utc=late)
    with pytest.raises(L.LeaseLost):
        L.assert_held(a, la, now_utc=late)
    assert not a.in_transaction
    again = L.acquire(a, worker_instance_id="A", ttl_seconds=10, now_utc=late)
    assert again.lease_generation == 2
    with pytest.raises(L.LeaseLost):
        L.assert_held(a, la, now_utc=late)  # old generation stays fenced


def test_release_then_reacquire_bumps_and_row_survives(dbs):
    _, a, b = dbs
    la = L.acquire(a, worker_instance_id="A", ttl_seconds=60, now_utc=T0)
    assert L.release(a, la, now_utc=T0 + timedelta(seconds=1)) is True
    row = L.current(b)
    assert row is not None and row["lease_generation"] == 1 and row["released_utc"] is not None
    with pytest.raises(L.LeaseLost):
        L.assert_held(a, la, now_utc=T0 + timedelta(seconds=2))
    lb = L.acquire(b, worker_instance_id="B", ttl_seconds=60, now_utc=T0 + timedelta(seconds=2))
    assert lb.lease_generation == 2
    la2 = L.acquire(a, worker_instance_id="A", ttl_seconds=60, now_utc=T0 + timedelta(seconds=100))
    assert la2.lease_generation == 3
    assert L.current(a)["released_utc"] is None


def test_release_by_stale_lease_is_noop(dbs):
    _, a, b = dbs
    la = L.acquire(a, worker_instance_id="A", ttl_seconds=10, now_utc=T0)
    lb = L.acquire(b, worker_instance_id="B", ttl_seconds=60, now_utc=T0 + timedelta(seconds=20))
    before = L.current(b)
    assert L.release(a, la, now_utc=T0 + timedelta(seconds=21)) is False
    assert L.current(b) == before
    L.assert_held(b, lb, now_utc=T0 + timedelta(seconds=21))
    # double release by the true holder: second is a no-op
    assert L.release(b, lb, now_utc=T0 + timedelta(seconds=22)) is True
    assert L.release(b, lb, now_utc=T0 + timedelta(seconds=23)) is False


def test_naive_datetime_and_bad_ttl_rejected(dbs):
    _, a, _b = dbs
    naive = datetime(2026, 12, 17, 15, 0, 0)
    with pytest.raises(ValueError):
        L.acquire(a, worker_instance_id="A", ttl_seconds=60, now_utc=naive)
    for ttl in (0, -5):
        with pytest.raises(ValueError):
            L.acquire(a, worker_instance_id="A", ttl_seconds=ttl, now_utc=T0)
    la = L.acquire(a, worker_instance_id="A", ttl_seconds=60, now_utc=T0)
    with pytest.raises(ValueError):
        L.renew(a, la, ttl_seconds=0, now_utc=T0)
    with pytest.raises(ValueError):
        L.renew(a, la, ttl_seconds=60, now_utc=naive)
    with pytest.raises(ValueError):
        L.assert_held(a, la, now_utc=naive)
    with pytest.raises(ValueError):
        L.release(a, la, now_utc=naive)
    assert not a.in_transaction


def test_new_instance_id_unique():
    assert L.new_instance_id() != L.new_instance_id()
    assert len(L.new_instance_id()) == 32


def test_assert_held_fails_closed_in_open_transaction(dbs):
    _, a, b = dbs
    la = L.acquire(a, worker_instance_id="A", ttl_seconds=60, now_utc=T0)
    a.execute("BEGIN")
    a.execute("SELECT * FROM worker_lease").fetchall()  # pin a read snapshot
    L.acquire(b, worker_instance_id="B", ttl_seconds=60, now_utc=T0 + timedelta(seconds=61))
    with pytest.raises(L.LeaseLost, match="open transaction"):
        L.assert_held(a, la, now_utc=T0 + timedelta(seconds=1))  # stale snapshot would say held
    a.execute("ROLLBACK")
    with pytest.raises(L.LeaseLost):
        L.assert_held(a, la, now_utc=T0 + timedelta(seconds=62))


def test_renew_never_shortens(dbs):
    _, a, _b = dbs
    la = L.acquire(a, worker_instance_id="A", ttl_seconds=100, now_utc=T0)
    la2 = L.renew(a, la, ttl_seconds=10, now_utc=T0 + timedelta(seconds=1))
    assert la2.lease_expires_utc == la.lease_expires_utc
    assert L.current(a)["lease_expires_utc"] == la.lease_expires_utc


def test_renew_clock_backwards_is_lost(dbs):
    _, a, _b = dbs
    la = L.acquire(a, worker_instance_id="A", ttl_seconds=100, now_utc=T0 + timedelta(seconds=50))
    L.renew(a, la, ttl_seconds=100, now_utc=T0 + timedelta(seconds=48))  # within 5 s tolerance
    with pytest.raises(L.LeaseLost, match="backwards"):
        L.renew(a, la, ttl_seconds=100, now_utc=T0 + timedelta(seconds=40))


@pytest.mark.parametrize("ttl", [True, False, float("nan"), float("inf"), -1.0, 0, 1e-9, "60", None])
def test_bad_ttl_values_rejected(dbs, ttl):
    _, a, _b = dbs
    with pytest.raises(ValueError):
        L.acquire(a, worker_instance_id="A", ttl_seconds=ttl, now_utc=T0)
    assert L.current(a) is None


_CHILD = r"""
import sqlite3, sys
from datetime import datetime, timezone
from event_desk import lease as L
path, iid = sys.argv[1], sys.argv[2]
conn = sqlite3.connect(path, isolation_level=None, timeout=60)
conn.execute("PRAGMA busy_timeout=60000")
try:
    lease = L.acquire(conn, worker_instance_id=iid, ttl_seconds=300,
                      now_utc=datetime(2026, 12, 17, 15, 0, 0, tzinfo=timezone.utc))
    print("WON", lease.lease_generation)
except L.LeaseHeld:
    print("HELD")
"""


def test_cross_process_race_exactly_one_winner(tmp_path):
    path = tmp_path / "race.db"
    conn = _connect(path)
    L.ensure_schema(conn)
    conn.close()
    root = str(Path(__file__).resolve().parents[2])
    procs = [
        subprocess.Popen(
            [sys.executable, "-c", _CHILD, str(path), f"inst{i}"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            cwd=root,
        )
        for i in range(4)
    ]
    outs = []
    for p in procs:
        out, err = p.communicate(timeout=120)
        assert p.returncode == 0, err
        outs.append(out.strip())
    assert sum(o.startswith("WON") for o in outs) == 1, outs
    assert sum(o == "HELD" for o in outs) == 3, outs
    conn = _connect(path)
    row = L.current(conn)
    conn.close()
    assert row["lease_generation"] == 1
