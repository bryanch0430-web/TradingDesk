"""JSON helpers for the data layer: Decimal-preserving parsing, gzip snapshots, append-only JSONL logs.

Every read and write goes through ``patterns_core.paths``. Numbers parsed from Massive keep their exact
value (``parse_float=Decimal``); Decimals are written as strings so they round-trip exactly.
"""

from __future__ import annotations

import gzip
import hashlib
import json
from decimal import Decimal
from pathlib import Path

from patterns_core import paths


def dumps(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, default=str, separators=(",", ":"))


def loads(text: str | bytes):
    return json.loads(text, parse_float=Decimal)


def gz_bytes(obj) -> bytes:
    """Deterministic gzip (mtime 0) of the canonical JSON text."""
    return gzip.compress((dumps(obj) + "\n").encode("utf-8"), mtime=0)


def load_gz(path: Path):
    return loads(gzip.decompress(paths.load_bytes(path)))


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def append(path: Path, obj) -> None:
    paths.append_line(path, dumps(obj))


def read_lines(path: Path) -> list[dict]:
    checked = paths.check(path)
    if not checked.exists():
        return []
    text = paths.load_bytes(checked).decode("utf-8")
    return [loads(line) for line in text.splitlines() if line.strip()]


def save_new(path: Path, obj) -> tuple[Path, str, int]:
    """Write-once gzip JSON. Returns (path, sha256, bytes)."""
    data = gz_bytes(obj)
    target = paths.save_bytes_new(path, data)
    return target, sha256(data), len(data)
