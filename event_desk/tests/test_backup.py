import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from event_desk import backup as b

NOW = datetime(2026, 12, 17, 10, 0, 0, tzinfo=timezone.utc)


def _mk(tmp_path):
    p = tmp_path / "desk.db"
    c = sqlite3.connect(p, isolation_level=None)
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("CREATE TABLE t(x)")
    c.execute("PRAGMA user_version=7")
    c.execute("INSERT INTO t VALUES (1)")
    return p, c


def _rows(p):
    c = sqlite3.connect(p)
    try:
        return [r[0] for r in c.execute("SELECT x FROM t ORDER BY x")]
    finally:
        c.close()


def test_backup_with_open_writer_and_wal(tmp_path):
    p, c = _mk(tmp_path)
    c.execute("INSERT INTO t VALUES (2)")  # committed, lives in WAL
    c2 = sqlite3.connect(p, isolation_level=None)
    c2.execute("BEGIN IMMEDIATE")
    c2.execute("INSERT INTO t VALUES (99)")  # uncommitted
    res = b.online_backup(p, tmp_path / "bk", now_utc=NOW)
    c2.execute("ROLLBACK")
    assert res.integrity_ok and res.user_version == 7 and res.page_count > 0
    assert _rows(res.path) == [1, 2]
    assert (res.path.parent / (res.path.name + ".sha256")).exists()
    assert (res.path.parent / (res.path.name + ".json")).exists()
    assert b.verify_backup(res.path)
    c.close()
    c2.close()


def test_no_overwrite_and_naive_rejected(tmp_path):
    p, c = _mk(tmp_path)
    b.online_backup(p, tmp_path / "bk", now_utc=NOW)
    with pytest.raises(b.BackupError):
        b.online_backup(p, tmp_path / "bk", now_utc=NOW)
    with pytest.raises(ValueError):
        b.online_backup(p, tmp_path / "bk", now_utc=datetime(2026, 1, 1))
    c.close()


def test_verify_detects_corruption(tmp_path):
    p, c = _mk(tmp_path)
    res = b.online_backup(p, tmp_path / "bk", now_utc=NOW)
    assert b.verify_backup(res.path)
    side = res.path.parent / (res.path.name + ".sha256")
    good = side.read_text()
    side.write_text("0" * 64 + "  x\n")
    assert not b.verify_backup(res.path)
    side.write_text(good)
    with open(res.path, "r+b") as f:
        f.seek(res.path.stat().st_size - 10)
        f.write(b"\xff" * 10)
    assert not b.verify_backup(res.path)
    c.close()


def test_restore_creates_kill_switch(tmp_path):
    p, c = _mk(tmp_path)
    res = b.online_backup(p, tmp_path / "bk", now_utc=NOW)
    c.close()
    ks = tmp_path / "ks" / "KILL"
    dest = tmp_path / "new.db"
    r = b.restore_backup(res.path, dest, kill_switch_path=ks, now_utc=NOW)
    assert not r.kill_switch_was_present and r.kill_switch_active_after
    assert ks.exists() and "restore" in ks.read_text()
    assert _rows(dest) == [1]


def test_restore_keeps_existing_kill_switch_and_force(tmp_path):
    p, c = _mk(tmp_path)
    res = b.online_backup(p, tmp_path / "bk", now_utc=NOW)
    c.close()
    ks = tmp_path / "KILL"
    ks.write_bytes(b"operator reason\r\n")
    dest = tmp_path / "live.db"
    d = sqlite3.connect(dest)
    d.execute("CREATE TABLE t(x)")
    d.execute("INSERT INTO t VALUES (555)")
    d.commit()
    d.close()
    with pytest.raises(b.BackupError):
        b.restore_backup(res.path, dest, kill_switch_path=ks, now_utc=NOW)
    assert _rows(dest) == [555]
    r = b.restore_backup(res.path, dest, kill_switch_path=ks, now_utc=NOW + timedelta(seconds=5), force=True)
    assert r.kill_switch_was_present
    assert ks.read_bytes() == b"operator reason\r\n"
    assert _rows(dest) == [1]
    assert len(r.moved_aside) == 1 and _rows(r.moved_aside[0]) == [555]


def test_failure_mid_restore_keeps_kill_switch(tmp_path, monkeypatch):
    p, c = _mk(tmp_path)
    res = b.online_backup(p, tmp_path / "bk", now_utc=NOW)
    c.close()
    ks = tmp_path / "KILL"

    def boom(*a, **k):
        raise sqlite3.OperationalError("simulated")

    monkeypatch.setattr(b, "_copy_via_backup", boom)
    with pytest.raises(b.BackupError):
        b.restore_backup(res.path, tmp_path / "x.db", kill_switch_path=ks, now_utc=NOW)
    assert ks.exists()
    assert not (tmp_path / "x.db").exists()


def test_restore_refuses_bad_backup(tmp_path):
    p, c = _mk(tmp_path)
    res = b.online_backup(p, tmp_path / "bk", now_utc=NOW)
    c.close()
    (res.path.parent / (res.path.name + ".sha256")).write_text("bad\n")
    with pytest.raises(b.BackupError):
        b.restore_backup(res.path, tmp_path / "y.db", kill_switch_path=tmp_path / "KILL", now_utc=NOW)


def test_kill_switch_created_even_on_bad_backup_and_existing_dest(tmp_path):
    p, c = _mk(tmp_path)
    res = b.online_backup(p, tmp_path / "bk", now_utc=NOW)
    c.close()
    ks = tmp_path / "KILL1"
    (res.path.parent / (res.path.name + ".sha256")).write_text("bad\n")
    with pytest.raises(b.BackupError):
        b.restore_backup(res.path, tmp_path / "z.db", kill_switch_path=ks, now_utc=NOW)
    assert ks.is_file()
    res2 = b.online_backup(p, tmp_path / "bk2", now_utc=NOW)
    dest = tmp_path / "d.db"
    dest.write_bytes(b"x")
    ks2 = tmp_path / "KILL2"
    with pytest.raises(b.BackupError):
        b.restore_backup(res2.path, dest, kill_switch_path=ks2, now_utc=NOW)
    assert ks2.is_file()


def test_kill_switch_must_be_file(tmp_path):
    p, c = _mk(tmp_path)
    res = b.online_backup(p, tmp_path / "bk", now_utc=NOW)
    c.close()
    ks = tmp_path / "KILLDIR"
    ks.mkdir()
    with pytest.raises(b.BackupError):
        b.restore_backup(res.path, tmp_path / "w.db", kill_switch_path=ks, now_utc=NOW)
    assert not (tmp_path / "w.db").exists()


def test_journal_sidecar_moved_aside(tmp_path):
    p, c = _mk(tmp_path)
    res = b.online_backup(p, tmp_path / "bk", now_utc=NOW)
    c.close()
    dest = tmp_path / "j.db"
    dest.write_bytes(b"old")
    j = tmp_path / "j.db-journal"
    j.write_bytes(b"jj")
    ks = tmp_path / "KILL"
    with pytest.raises(b.BackupError):
        b.restore_backup(res.path, dest, kill_switch_path=ks, now_utc=NOW)
    r = b.restore_backup(res.path, dest, kill_switch_path=ks, now_utc=NOW, force=True)
    assert not j.exists() and len(r.moved_aside) == 2
    assert _rows(dest) == [1]


def test_keyboard_interrupt_rolls_back_and_reraises(tmp_path, monkeypatch):
    p, c = _mk(tmp_path)
    res = b.online_backup(p, tmp_path / "bk", now_utc=NOW)
    c.close()
    dest = tmp_path / "k.db"
    dest.write_bytes(b"old")
    ks = tmp_path / "KILL"
    real = b.os.replace

    def flaky(a, d):
        if str(d) == str(dest):
            raise KeyboardInterrupt
        return real(a, d)

    monkeypatch.setattr(b.os, "replace", flaky)
    with pytest.raises(KeyboardInterrupt):
        b.restore_backup(res.path, dest, kill_switch_path=ks, now_utc=NOW, force=True)
    assert dest.read_bytes() == b"old" and ks.is_file()
    assert not (tmp_path / "k.db.restoring").exists()


def test_same_second_backup_does_not_touch_first(tmp_path):
    p, c = _mk(tmp_path)
    r1 = b.online_backup(p, tmp_path / "bk", now_utc=NOW)
    before = r1.path.read_bytes()
    with pytest.raises(b.BackupError):
        b.online_backup(p, tmp_path / "bk", now_utc=NOW)
    assert r1.path.read_bytes() == before and b.verify_backup(r1.path)
    c.close()
