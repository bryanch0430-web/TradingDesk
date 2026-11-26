"""Splits (PATTERNS_SPEC.md v0.7 sections 3.1 and 3.3): execution_date on/after a cutoff, kept only for
tickers in the active or delisted snapshots and never for excluded symbols. Write-once gzip under
data/patterns/splits/ with a manifest line in logs/patterns/splits_manifest.jsonl.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Collection
from decimal import Decimal

from patterns_core import jsonio, paths
from patterns_core.bars import Split
from patterns_core.massive import Client

PAGE_CAP = 60
MAX_AGE_DAYS = 30


def manifest_path():
    return paths.logs_path("splits_manifest.jsonl")


def fetch(
    client: Client, cutoff: dt.date, allowed: Collection[str], exclusion: Collection[str]
) -> tuple[list[dict], dict]:
    rows: list[dict] = []
    pages = 0
    status = 200
    params = {"execution_date.gte": cutoff.isoformat(), "limit": 1000}
    for reply in client.paged("splits", "/v3/reference/splits", params, PAGE_CAP):
        pages += 1
        status = reply.status
        if reply.status != 200:
            break
        for row in reply.body.get("results") or []:
            sym = row.get("ticker")
            if not sym or sym in exclusion or sym not in allowed:
                continue
            rows.append(
                {
                    "ticker": sym,
                    "execution_date": str(row.get("execution_date"))[:10],
                    "split_from": str(row.get("split_from")),
                    "split_to": str(row.get("split_to")),
                    "id": row.get("id"),
                }
            )
    rows.sort(key=lambda r: (r["ticker"], r["execution_date"]))
    return rows, {"pages": pages, "rows_kept": len(rows), "last_http_status": status}


def take(
    client: Client, cutoff: dt.date, allowed: Collection[str], exclusion: Collection[str], now: dt.datetime
) -> dict:
    rows, info = fetch(client, cutoff, allowed, exclusion)
    name = f"splits_{now:%Y%m%dT%H%M%SZ}.json.gz"
    payload = {"taken_utc": now.isoformat(), "cutoff": cutoff.isoformat(), "fetch": info, "rows": rows}
    _, digest, size = jsonio.save_new(paths.data_path("splits", name), payload)
    entry = {
        "file": name,
        "sha256": digest,
        "bytes": size,
        "rows": len(rows),
        "taken_utc": now.isoformat(),
        "cutoff": cutoff.isoformat(),
    }
    jsonio.append(manifest_path(), entry)
    return entry


def latest() -> dict | None:
    entries = jsonio.read_lines(manifest_path())
    return max(entries, key=lambda e: e["taken_utc"]) if entries else None


def load_rows(entry: dict | None) -> list[dict]:
    if entry is None:
        return []
    return jsonio.load_gz(paths.data_path("splits", entry["file"]))["rows"]


def to_split(row: dict) -> Split | None:
    """A split row as a ``bars.Split``; rows without a positive ratio are ignored."""
    try:
        frm, to = Decimal(str(row["split_from"])), Decimal(str(row["split_to"]))
        day = dt.date.fromisoformat(row["execution_date"])
    except (KeyError, ArithmeticError, ValueError):
        return None
    if frm <= 0 or to <= 0:
        return None
    return Split(day, frm, to)
