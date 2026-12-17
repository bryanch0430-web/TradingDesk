"""Online backup / restore for the desk SQLite database (stdlib only).

Backup is safe while the desk is running: it uses the SQLite Online Backup API from a
read-only source connection, so it works alongside a live WAL writer.
Restore requires the desk to be STOPPED (no worker, no API writing to the target db).

Restore never lifts the kill switch: it creates the kill switch file if absent (never
deletes, truncates or renames it), so trading stays stopped until a human runs `unkill`.
The backup copy is written in journal_mode=DELETE so it is a single self-contained file.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path


class BackupError(Exception):
    pass


@dataclass(frozen=True)
class BackupResult:
    path: Path
    sha256: str
    page_count: int
    user_version: int
    integrity_ok: bool


@dataclass(frozen=True)
class RestoreResult:
    dest_db: Path
    moved_aside: tuple[Path, ...]
    kill_switch_was_present: bool
    kill_switch_active_after: bool


def _require_aware(dt: datetime) -> datetime:
    if not isinstance(dt, datetime) or dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError("now_utc must be a timezone-aware datetime")
    return dt.astimezone(timezone.utc)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _ro_conn(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"{Path(path).resolve().as_uri()}?mode=ro", uri=True)


def _checks(conn: sqlite3.Connection) -> tuple[bool, int, int]:
    integrity = [r[0] for r in conn.execute("PRAGMA integrity_check").fetchall()]
    fk = conn.execute("PRAGMA foreign_key_check").fetchall()
    ok = integrity == ["ok"] and not fk
    pages = int(conn.execute("PRAGMA page_count").fetchone()[0])
    uv = int(conn.execute("PRAGMA user_version").fetchone()[0])
    return ok, pages, uv


def _copy_via_backup(src: sqlite3.Connection, dest_path: Path, pages_per_step: int) -> None:
    dst = sqlite3.connect(str(dest_path))
    try:
        src.backup(dst, pages=pages_per_step)
        mode = dst.execute("PRAGMA journal_mode=DELETE").fetchone()[0]
        if str(mode).lower() != "delete":
            raise BackupError(f"journal_mode=DELETE not applied on copy (got {mode!r})")
        dst.commit()
    finally:
        dst.close()


def online_backup(src_db: Path, dest_dir: Path, *, now_utc: datetime, pages_per_step: int = 256) -> BackupResult:
    now = _require_aware(now_utc)
    src_db, dest_dir = Path(src_db), Path(dest_dir)
    if not src_db.is_file():
        raise BackupError(f"source db not found: {src_db}")
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"desk-{now.strftime('%Y%m%dT%H%M%SZ')}.db"
    try:
        with open(dest, "xb"):
            pass  # exclusive reservation: never touches an existing file
    except FileExistsError as exc:
        raise BackupError(f"refusing to overwrite existing backup: {dest}") from exc
    src = _ro_conn(src_db)
    try:
        try:
            _copy_via_backup(src, dest, pages_per_step)
            chk = sqlite3.connect(f"{dest.resolve().as_uri()}?mode=ro", uri=True)
            try:
                ok, pages, uv = _checks(chk)
            finally:
                chk.close()
        except Exception as exc:
            dest.unlink(missing_ok=True)
            raise BackupError(f"backup failed: {exc}") from exc
    finally:
        src.close()
    if not ok:
        dest.unlink(missing_ok=True)
        raise BackupError("integrity/foreign_key check failed on backup copy; copy deleted")
    digest = _sha256(dest)
    Path(str(dest) + ".sha256").write_text(f"{digest}  {dest.name}\n", encoding="utf-8")
    manifest = {
        "source": str(src_db),
        "created_utc": now.isoformat(),
        "sqlite_version": sqlite3.sqlite_version,
        "page_count": pages,
        "user_version": uv,
        "integrity": "ok",
        "sha256": digest,
    }
    Path(str(dest) + ".json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return BackupResult(dest, digest, pages, uv, True)


def verify_backup(backup_db: Path) -> bool:
    backup_db = Path(backup_db)
    side = Path(str(backup_db) + ".sha256")
    try:
        if not backup_db.is_file() or not side.is_file():
            return False
        expected = side.read_text(encoding="utf-8").split()[0]
        if _sha256(backup_db) != expected:
            return False
        conn = _ro_conn(backup_db)
        try:
            ok, _, _ = _checks(conn)
        finally:
            conn.close()
        return ok
    except (sqlite3.Error, OSError, IndexError):
        return False


def _ensure_kill_switch(path: Path, now: datetime) -> bool:
    """Create the kill switch if absent. Returns True if it was already present. Never removes it."""
    if path.exists():
        return True
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with open(path, "x", encoding="utf-8") as f:
            f.write(f"kill switch set by restore at {now.isoformat()}\n")
        return False
    except FileExistsError:
        return True


def _sidecars(db: Path) -> list[Path]:
    return [Path(str(db) + sfx) for sfx in ("-wal", "-shm", "-journal")]


def _require_kill_switch(path: Path) -> None:
    if not path.is_file():
        raise BackupError(f"kill switch file missing after ensure: {path}")


def restore_backup(backup_db: Path, dest_db: Path, *, kill_switch_path: Path, now_utc: datetime, force: bool = False) -> RestoreResult:
    now = _require_aware(now_utc)
    backup_db, dest_db, kill_switch_path = Path(backup_db), Path(dest_db), Path(kill_switch_path)
    was_present = _ensure_kill_switch(kill_switch_path, now)  # first action: every error path keeps trading stopped
    _require_kill_switch(kill_switch_path)
    if not verify_backup(backup_db):
        raise BackupError(f"backup failed verification: {backup_db}")
    olds = [p for p in (dest_db, *_sidecars(dest_db)) if p.exists()]
    if olds and not force:
        raise BackupError(f"destination exists (use force=True to move aside): {[str(p) for p in olds]}")
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    tmp = dest_db.with_name(dest_db.name + ".restoring")
    moved: list[tuple[Path, Path]] = []
    try:
        dest_db.parent.mkdir(parents=True, exist_ok=True)
        tmp.unlink(missing_ok=True)
        src = _ro_conn(backup_db)
        try:
            _copy_via_backup(src, tmp, 256)
        finally:
            src.close()
        for p in olds:
            aside = p.with_name(f"{p.name}.replaced-{stamp}")
            os.replace(p, aside)
            moved.append((p, aside))
        left = [p for p in _sidecars(dest_db) if p.exists()]
        if left:
            raise BackupError(f"sidecar files present before replace: {[str(p) for p in left]}")
        _require_kill_switch(kill_switch_path)
        os.replace(tmp, dest_db)
    except BaseException as exc:
        tmp.unlink(missing_ok=True)
        for orig, aside in reversed(moved):
            if aside.exists() and not orig.exists():
                shutil.move(str(aside), str(orig))
        if isinstance(exc, (KeyboardInterrupt, SystemExit, BackupError)):
            raise
        raise BackupError(f"restore failed: {exc}") from exc
    _require_kill_switch(kill_switch_path)
    return RestoreResult(dest_db, tuple(a for _, a in moved), was_present, True)
