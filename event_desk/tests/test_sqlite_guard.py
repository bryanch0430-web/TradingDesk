import sqlite3

import pytest

from event_desk import sqlite_guard as g


@pytest.mark.parametrize(
    "v,exp",
    [
        ("3.45.3", "AFFECTED"),
        ("3.44.5", "AFFECTED"),
        ("3.44.6", "FIXED"),
        ("3.50.4", "AFFECTED"),
        ("3.50.7", "FIXED"),
        ("3.51.2", "AFFECTED"),
        ("3.51.3", "FIXED"),
        ("3.53.4", "FIXED"),
        ("3.6.0", "AFFECTED"),
    ],
)
def test_wal_fix_status(v, exp):
    assert g.wal_fix_status(v) == exp


@pytest.mark.parametrize("bad", ["", "abc", "3.45", "x.y.z", None])
def test_garbage(bad):
    with pytest.raises(ValueError):
        g.parse_version(bad)


def test_check_runtime_never_raises(tmp_path):
    conn = sqlite3.connect(tmp_path / "a.db")
    rt = g.check_runtime(conn)
    assert rt.version == sqlite3.sqlite_version
    assert rt.wal_fix in ("FIXED", "AFFECTED")
    assert rt.journal_mode == "delete"
    assert rt.synchronous is not None
    assert g.check_runtime().journal_mode is None
    conn.close()


def test_apply_durability(tmp_path):
    conn = sqlite3.connect(tmp_path / "a.db")
    g.apply_durability(conn)
    assert conn.execute("PRAGMA synchronous").fetchone()[0] == 2
    g.apply_durability(conn, synchronous="extra")
    assert conn.execute("PRAGMA synchronous").fetchone()[0] == 3
    with pytest.raises(ValueError):
        g.apply_durability(conn, synchronous="OFF")
    conn.close()
