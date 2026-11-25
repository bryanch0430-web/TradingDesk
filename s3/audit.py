"""Audit trail (spec R3, R4).

R3: every script run appends one record to logs/trial_and_data_access_log.jsonl:
    when, which date range and symbols were read, whether post-event returns were touched,
    and the SHA-256 of the running script plus the s3 package.
R4: every raw download is stored with its SHA-256 and download time in
    logs/raw_download_manifest.jsonl. Raw files are never overwritten.

Secrets: URLs are redacted (api_key / apiKey / token query params) before being logged.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import hashlib
import json
import platform
import re
import sys
import traceback
import uuid
from pathlib import Path
from typing import Any, Iterator

from s3 import paths

_SECRET_PARAM = re.compile(r"(?i)((?:api_?key|apikey|token|access_token)=)[^&\s]+")


def utc_now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="milliseconds")


def redact(text: str) -> str:
    """Remove secret query-string values from a URL or message."""
    return _SECRET_PARAM.sub(r"\1REDACTED", text)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def package_hash() -> str:
    """SHA-256 over all s3/*.py files (sorted by name), so a run records the library version."""
    h = hashlib.sha256()
    for p in sorted((paths.ROOT / "s3").glob("*.py")):
        h.update(p.name.encode())
        h.update(p.read_bytes())
    return h.hexdigest()


def ensure_dirs() -> None:
    for d in paths.ALL_DIRS:
        d.mkdir(parents=True, exist_ok=True)


def _append_jsonl(path: Path, record: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(record, ensure_ascii=False, default=str)
    with open(path, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def save_raw(
    data: bytes, relpath: str | Path, source: str, base: Path = paths.RAW
) -> Path:
    """Store a raw download (never overwrite) and log SHA-256 + download time (R4)."""
    target = base / relpath
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        target = target.with_name(f"{target.stem}__{stamp}{target.suffix}")
    target.write_bytes(data)
    record = {
        "downloaded_at_utc": utc_now_iso(),
        "path": str(target.relative_to(paths.ROOT)).replace("\\", "/"),
        "sha256": sha256_bytes(data),
        "bytes": len(data),
        "source": redact(source),
    }
    _append_jsonl(paths.RAW_MANIFEST, record)
    return target


class RunRecord:
    """Mutable record filled in during a run; written once at the end (success or failure)."""

    def __init__(
        self,
        script: str,
        purpose: str,
        date_range: tuple[str, str] | None,
        symbols: list[str],
        post_event_returns_touched: bool,
        post_event_fields_internal_only: bool,
        notes: str = "",
    ) -> None:
        script_path = Path(script).resolve()
        self.data: dict[str, Any] = {
            "run_id": uuid.uuid4().hex,
            "started_utc": utc_now_iso(),
            "script": str(script_path.relative_to(paths.ROOT)).replace("\\", "/")
            if script_path.is_relative_to(paths.ROOT)
            else str(script_path),
            "script_sha256": sha256_file(script_path) if script_path.exists() else None,
            "package_sha256": package_hash(),
            "python": sys.version.split()[0],
            "platform": platform.platform(),
            "purpose": purpose,
            "date_range_read": list(date_range) if date_range else None,
            "symbols_read": symbols,
            "post_event_returns_touched": post_event_returns_touched,
            "post_event_fields_internal_only": post_event_fields_internal_only,
            "notes": notes,
            "outputs": [],
            "results": {},
        }

    def add_output(self, path: Path) -> None:
        self.data["outputs"].append(
            {
                "path": str(Path(path).resolve().relative_to(paths.ROOT)).replace(
                    "\\", "/"
                ),
                "sha256": sha256_file(Path(path)),
            }
        )

    def result(self, key: str, value: Any) -> None:
        self.data["results"][key] = value

    def note(self, text: str) -> None:
        self.data["notes"] = (
            self.data["notes"] + " | " if self.data["notes"] else ""
        ) + text


@contextlib.contextmanager
def run(
    script: str,
    purpose: str,
    date_range: tuple[str, str] | None,
    symbols: list[str],
    post_event_returns_touched: bool = False,
    post_event_fields_internal_only: bool = False,
    notes: str = "",
) -> Iterator[RunRecord]:
    """Context manager that always writes the run record (R3), including on failure."""
    if post_event_returns_touched:
        raise RuntimeError("Stage 1 forbids touching post-event returns (R2).")
    ensure_dirs()
    rec = RunRecord(
        script,
        purpose,
        date_range,
        symbols,
        post_event_returns_touched,
        post_event_fields_internal_only,
        notes,
    )
    try:
        yield rec
        rec.data["status"] = "OK"
    except BaseException as exc:  # noqa: BLE001 - we re-raise after logging
        rec.data["status"] = "FAILED"
        rec.data["error"] = redact(
            "".join(traceback.format_exception_only(type(exc), exc)).strip()
        )
        raise
    finally:
        rec.data["finished_utc"] = utc_now_iso()
        _append_jsonl(paths.RUN_LOG, rec.data)


def append_manual_record(record: dict[str, Any]) -> None:
    """For checks run as one-off shell commands (no script file)."""
    _append_jsonl(paths.RUN_LOG, record)


def freeze(path: Path, label: str) -> str:
    """Append a file's SHA-256 to the freeze archive list."""
    digest = sha256_file(path)
    rel = str(Path(path).resolve().relative_to(paths.ROOT)).replace("\\", "/")
    paths.FREEZE_ARCHIVE.parent.mkdir(parents=True, exist_ok=True)
    with open(paths.FREEZE_ARCHIVE, "a", encoding="utf-8") as f:
        f.write(f"{utc_now_iso()}  {digest}  {rel}  [{label}]\n")
    return digest
