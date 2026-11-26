"""Ticker snapshots (PATTERNS_SPEC.md v0.7 sections 3.1, 3.2 and 3.6).

* Active list: types CS, ADRC, OS, NYRS, GDR (market=stocks, active=true). Refreshed weekly.
* Delisted list: same types, active=false, only rows delisted on/after a cutoff (the earliest local bar).
  Requested newest first (sort=delisted_utc, order=desc); paging stops once a whole page is older than
  the cutoff, but only while the order is verified to be descending, otherwise every page is read (up to
  a cap) and the result records what happened. Refreshed monthly.
* The exclusion list is applied before anything is stored. Snapshots are write-once gzip files under
  data/patterns/snapshots/ with one manifest line each in logs/patterns/snapshot_manifest.jsonl.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Collection

from patterns_core import jsonio, paths
from patterns_core.massive import Client

WHITELIST_TYPES = ("CS", "ADRC", "OS", "NYRS", "GDR")
ACTIVE_PAGE_CAP = 30
DELISTED_PAGE_CAP = 60
ACTIVE_MAX_AGE_DAYS = 7  # weekly
DELISTED_MAX_AGE_DAYS = 30  # monthly


def manifest_path():
    return paths.logs_path("snapshot_manifest.jsonl")


def _day(value) -> dt.date | None:
    if not value:
        return None
    return dt.date.fromisoformat(str(value)[:10])


def fetch_active(client: Client, exclusion: Collection[str]) -> tuple[dict[str, dict], dict]:
    tickers: dict[str, dict] = {}
    info: dict = {}
    for code in WHITELIST_TYPES:
        pages = rows = 0
        status = 200
        params = {"type": code, "market": "stocks", "active": "true", "limit": 1000}
        for reply in client.paged(f"active_{code}", "/v3/reference/tickers", params, ACTIVE_PAGE_CAP):
            pages += 1
            status = reply.status
            if reply.status != 200:
                break
            for row in reply.body.get("results") or []:
                sym = row.get("ticker")
                if not sym or sym in exclusion or row.get("type") not in WHITELIST_TYPES:
                    continue
                tickers[sym] = {"type": row.get("type"), "composite_figi": row.get("composite_figi")}
                rows += 1
        info[code] = {"pages": pages, "rows": rows, "last_http_status": status}
    return tickers, info


def fetch_delisted(client: Client, exclusion: Collection[str], cutoff: dt.date) -> tuple[list[dict], dict]:
    rows: list[dict] = []
    info: dict = {}
    for code in WHITELIST_TYPES:
        pages = kept = 0
        order_ok = True
        stopped_early = False
        status = 200
        previous: dt.date | None = None
        params = {
            "type": code,
            "market": "stocks",
            "active": "false",
            "sort": "delisted_utc",
            "order": "desc",
            "limit": 1000,
        }
        for reply in client.paged(f"delisted_{code}", "/v3/reference/tickers", params, DELISTED_PAGE_CAP):
            pages += 1
            status = reply.status
            if reply.status != 200:
                break
            page_days: list[dt.date] = []
            for row in reply.body.get("results") or []:
                gone = _day(row.get("delisted_utc"))
                if gone is not None:
                    page_days.append(gone)
                    if previous is not None and gone > previous:
                        order_ok = False
                    previous = gone
                sym = row.get("ticker")
                if (
                    gone is None
                    or gone < cutoff
                    or not sym
                    or sym in exclusion
                    or row.get("type") not in WHITELIST_TYPES
                ):
                    continue
                rows.append(
                    {
                        "ticker": sym,
                        "type": row.get("type"),
                        "composite_figi": row.get("composite_figi"),
                        "delisted_date": gone.isoformat(),
                    }
                )
                kept += 1
            if order_ok and page_days and max(page_days) < cutoff:
                stopped_early = True
                break
        info[code] = {
            "pages": pages,
            "rows_kept": kept,
            "order_verified_descending": order_ok,
            "stopped_early": stopped_early,
            "page_cap_reached": pages >= DELISTED_PAGE_CAP and not stopped_early,
            "last_http_status": status,
        }
    rows.sort(key=lambda r: (r["ticker"], r["delisted_date"]))
    return rows, info


def save(kind: str, payload: dict, taken_utc: dt.datetime, rows: int) -> dict:
    name = f"{kind}_{taken_utc:%Y%m%dT%H%M%SZ}.json.gz"
    _, digest, size = jsonio.save_new(paths.data_path("snapshots", name), payload)
    entry = {
        "kind": kind,
        "file": name,
        "sha256": digest,
        "bytes": size,
        "rows": rows,
        "taken_utc": taken_utc.isoformat(),
        **{k: payload[k] for k in ("cutoff",) if k in payload},
    }
    jsonio.append(manifest_path(), entry)
    return entry


def take_active(client: Client, exclusion: Collection[str], now: dt.datetime) -> dict:
    tickers, info = fetch_active(client, exclusion)
    payload = {
        "kind": "active",
        "taken_utc": now.isoformat(),
        "types": list(WHITELIST_TYPES),
        "fetch": info,
        "tickers": tickers,
    }
    return save("active", payload, now, len(tickers))


def take_delisted(client: Client, exclusion: Collection[str], cutoff: dt.date, now: dt.datetime) -> dict:
    rows, info = fetch_delisted(client, exclusion, cutoff)
    payload = {
        "kind": "delisted",
        "taken_utc": now.isoformat(),
        "types": list(WHITELIST_TYPES),
        "cutoff": cutoff.isoformat(),
        "fetch": info,
        "rows": rows,
    }
    return save("delisted", payload, now, len(rows))


def latest(kind: str, on_or_before: dt.datetime | None = None) -> dict | None:
    entries = [e for e in jsonio.read_lines(manifest_path()) if e.get("kind") == kind]
    if on_or_before is not None:
        entries = [e for e in entries if dt.datetime.fromisoformat(e["taken_utc"]) <= on_or_before]
    return max(entries, key=lambda e: e["taken_utc"]) if entries else None


def fresh(entry: dict | None, now: dt.datetime, max_age_days: int) -> bool:
    if entry is None:
        return False
    return now - dt.datetime.fromisoformat(entry["taken_utc"]) <= dt.timedelta(days=max_age_days)


def load(entry_or_file: dict | str) -> dict:
    name = entry_or_file["file"] if isinstance(entry_or_file, dict) else entry_or_file
    return jsonio.load_gz(paths.data_path("snapshots", name))
