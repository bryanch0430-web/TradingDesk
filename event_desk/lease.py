"""Cross-process worker lease with a fencing generation (stdlib only).

One row per lease name in ``worker_lease``. Every successful acquisition bumps
``lease_generation`` by exactly one; the row is never deleted, so the counter
survives release and expiry. Callers pass an explicit connection (opened with
``isolation_level=None``) and an explicit timezone-aware ``now_utc``.

``assert_held`` is the fence to call right before any broker write.
"""

from __future__ import annotations

import math
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

DEFAULT_NAME = "desk-worker"

SCHEMA_SQL = """CREATE TABLE IF NOT EXISTS worker_lease (
    name TEXT PRIMARY KEY,
    worker_instance_id TEXT NOT NULL,
    lease_generation INTEGER NOT NULL,
    lease_expires_utc TEXT NOT NULL,
    acquired_utc TEXT NOT NULL,
    renewed_utc TEXT NOT NULL,
    pid INTEGER,
    host TEXT,
    released_utc TEXT
)"""


@dataclass(frozen=True)
class Lease:
    name: str
    worker_instance_id: str
    lease_generation: int
    lease_expires_utc: str


class LeaseHeld(Exception):
    """Another instance holds an unexpired lease."""

    def __init__(self, holder_instance_id: str, pid: int | None, host: str | None, expires_utc: str) -> None:
        self.holder_instance_id = holder_instance_id
        self.pid = pid
        self.host = host
        self.expires_utc = expires_utc
        super().__init__(f"worker lease held by {holder_instance_id} (pid={pid}, host={host}) until {expires_utc}")


class LeaseLost(Exception):
    """The caller's lease is expired, released, or superseded."""


def new_instance_id() -> str:
    return uuid.uuid4().hex


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.execute(SCHEMA_SQL)


def _check_now(now_utc: datetime) -> datetime:
    if not isinstance(now_utc, datetime) or now_utc.tzinfo is None or now_utc.utcoffset() is None:
        raise ValueError("now_utc must be a timezone-aware datetime")
    return now_utc.astimezone(timezone.utc)


def _check_ttl(ttl_seconds: float, now: datetime) -> None:
    if isinstance(ttl_seconds, bool) or not isinstance(ttl_seconds, (int, float)):
        raise ValueError("ttl_seconds must be an int or float")
    if not math.isfinite(ttl_seconds) or ttl_seconds <= 0:
        raise ValueError("ttl_seconds must be finite and > 0")
    try:
        ok = now + timedelta(seconds=ttl_seconds) > now
    except OverflowError:
        ok = False
    if not ok:
        raise ValueError("ttl_seconds too small or too large to move the expiry")


def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="microseconds")


def _parse(s: str) -> datetime:
    return datetime.fromisoformat(s)


def _begin(conn: sqlite3.Connection) -> None:
    conn.execute("BEGIN IMMEDIATE")


def _rollback(conn: sqlite3.Connection) -> None:
    if conn.in_transaction:
        conn.execute("ROLLBACK")


def acquire(
    conn: sqlite3.Connection,
    *,
    name: str = DEFAULT_NAME,
    worker_instance_id: str,
    ttl_seconds: float,
    now_utc: datetime,
    pid: int | None = None,
    host: str | None = None,
) -> Lease:
    now = _check_now(now_utc)
    _check_ttl(ttl_seconds, now)
    expires = _iso(now + timedelta(seconds=ttl_seconds))
    now_s = _iso(now)
    _begin(conn)
    try:
        row = conn.execute(
            "SELECT worker_instance_id, lease_generation, lease_expires_utc, pid, host, released_utc FROM worker_lease WHERE name=?",
            (name,),
        ).fetchone()
        if row is None:
            gen = 1
            conn.execute(
                "INSERT INTO worker_lease (name, worker_instance_id, lease_generation, lease_expires_utc, acquired_utc, renewed_utc,"
                " pid, host, released_utc)"
                " VALUES (?,?,?,?,?,?,?,?,NULL)",
                (name, worker_instance_id, gen, expires, now_s, now_s, pid, host),
            )
        else:
            holder, cur_gen, cur_exp, cur_pid, cur_host, released = row
            if released is None and _parse(cur_exp) > now:
                raise LeaseHeld(holder, cur_pid, cur_host, cur_exp)
            gen = int(cur_gen) + 1
            conn.execute(
                "UPDATE worker_lease SET worker_instance_id=?, lease_generation=?, lease_expires_utc=?, acquired_utc=?, renewed_utc=?,"
                " pid=?, host=?, released_utc=NULL WHERE name=?",
                (worker_instance_id, gen, expires, now_s, now_s, pid, host, name),
            )
        conn.execute("COMMIT")
        return Lease(name, worker_instance_id, gen, expires)
    except BaseException:
        _rollback(conn)
        raise


def _is_live(row: tuple | None, lease: Lease, now: datetime) -> bool:
    if row is None:
        return False
    inst, gen, exp, released = row
    return inst == lease.worker_instance_id and int(gen) == lease.lease_generation and released is None and _parse(exp) > now


_SEL = "SELECT worker_instance_id, lease_generation, lease_expires_utc, released_utc FROM worker_lease WHERE name=?"


def renew(conn: sqlite3.Connection, lease: Lease, *, ttl_seconds: float, now_utc: datetime) -> Lease:
    now = _check_now(now_utc)
    _check_ttl(ttl_seconds, now)
    _begin(conn)
    try:
        row = conn.execute(_SEL, (lease.name,)).fetchone()
        if not _is_live(row, lease, now):
            raise LeaseLost(f"lease {lease.name} gen {lease.lease_generation} is no longer held by {lease.worker_instance_id}")
        stored = conn.execute("SELECT lease_expires_utc, renewed_utc FROM worker_lease WHERE name=?", (lease.name,)).fetchone()
        if _parse(stored[1]) - now > timedelta(seconds=5):
            raise LeaseLost("clock went backwards relative to the stored renewal; stop and re-acquire")
        expires = _iso(max(_parse(stored[0]), now + timedelta(seconds=ttl_seconds)))
        renewed = _iso(max(_parse(stored[1]), now))
        conn.execute("UPDATE worker_lease SET lease_expires_utc=?, renewed_utc=? WHERE name=?", (expires, renewed, lease.name))
        conn.execute("COMMIT")
        return Lease(lease.name, lease.worker_instance_id, lease.lease_generation, expires)
    except BaseException:
        _rollback(conn)
        raise


def assert_held(conn: sqlite3.Connection, lease: Lease, *, now_utc: datetime) -> None:
    now = _check_now(now_utc)
    if conn.in_transaction:
        raise LeaseLost("assert_held called inside an open transaction (stale snapshot possible)")
    row = conn.execute(_SEL, (lease.name,)).fetchone()
    if not _is_live(row, lease, now):
        raise LeaseLost(f"lease {lease.name} gen {lease.lease_generation} is not held by {lease.worker_instance_id}")


def release(conn: sqlite3.Connection, lease: Lease, *, now_utc: datetime) -> bool:
    now = _check_now(now_utc)
    _begin(conn)
    try:
        cur = conn.execute(
            "UPDATE worker_lease SET released_utc=? WHERE name=? AND worker_instance_id=? AND lease_generation=? AND released_utc IS NULL",
            (_iso(now), lease.name, lease.worker_instance_id, lease.lease_generation),
        )
        changed = cur.rowcount == 1
        conn.execute("COMMIT")
        return changed
    except BaseException:
        _rollback(conn)
        raise


def current(conn: sqlite3.Connection, name: str = DEFAULT_NAME) -> dict | None:
    cur = conn.execute("SELECT * FROM worker_lease WHERE name=?", (name,))
    row = cur.fetchone()
    if row is None:
        return None
    return {d[0]: v for d, v in zip(cur.description, row, strict=True)}
