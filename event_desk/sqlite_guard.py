"""SQLite runtime checks for the desk (stdlib only, no side effects beyond explicit PRAGMAs).

SQLite 3.7.0 through 3.51.2 has a WAL-reset corruption bug when two or more connections
write or checkpoint concurrently. It is fixed in 3.51.3+ and back-ported to the 3.50 branch
(3.50.7+) and the 3.44 branch (3.44.6+). Nothing here raises merely because the runtime is
AFFECTED: the integrator decides whether to warn or refuse.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass

_VERSION_RE = re.compile(r"^\s*(\d+)\.(\d+)\.(\d+)(?:\.\d+)?\s*$")
_ALLOWED_SYNC = {"FULL": 2, "EXTRA": 3}


def parse_version(s: str) -> tuple[int, int, int]:
    """Parse 'X.Y.Z' (an optional 4th numeric component is ignored). Garbage -> ValueError."""
    m = _VERSION_RE.match(s) if isinstance(s, str) else None
    if m is None:
        raise ValueError(f"unparseable SQLite version: {s!r}")
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


def wal_fix_status(version: str) -> str:
    """Return "FIXED" or "AFFECTED". Versions below 3.7.0 are reported AFFECTED (conservative)."""
    v = parse_version(version)
    if v >= (3, 51, 3):
        return "FIXED"
    if v[:2] == (3, 50) and v[2] >= 7:
        return "FIXED"
    if v[:2] == (3, 44) and v[2] >= 6:
        return "FIXED"
    return "AFFECTED"


@dataclass(frozen=True)
class SqliteRuntime:
    version: str
    wal_fix: str
    journal_mode: str | None
    synchronous: int | None
    message: str


def check_runtime(conn: sqlite3.Connection | None = None) -> SqliteRuntime:
    version = sqlite3.sqlite_version
    status = wal_fix_status(version)
    journal_mode: str | None = None
    synchronous: int | None = None
    if conn is not None:
        journal_mode = str(conn.execute("PRAGMA journal_mode").fetchone()[0]).lower()
        synchronous = int(conn.execute("PRAGMA synchronous").fetchone()[0])
    if status == "FIXED":
        msg = f"SQLite {version}: WAL-reset bug fix present"
    else:
        msg = f"SQLite {version}: AFFECTED by the WAL-reset bug (fixed in 3.51.3+, 3.50.7+, 3.44.6+); keep a single writer process"
    return SqliteRuntime(version, status, journal_mode, synchronous, msg)


def apply_durability(conn: sqlite3.Connection, *, synchronous: str = "FULL") -> None:
    """Set PRAGMA synchronous explicitly (FULL or EXTRA) and verify by reading it back."""
    level = synchronous.upper() if isinstance(synchronous, str) else ""
    if level not in _ALLOWED_SYNC:
        raise ValueError(f"synchronous must be FULL or EXTRA, got {synchronous!r}")
    conn.execute(f"PRAGMA synchronous={level}")
    got = int(conn.execute("PRAGMA synchronous").fetchone()[0])
    if got != _ALLOWED_SYNC[level]:
        raise RuntimeError(f"PRAGMA synchronous read back {got}, expected {_ALLOWED_SYNC[level]}")
