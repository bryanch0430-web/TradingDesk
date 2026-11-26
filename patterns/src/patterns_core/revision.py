"""Revision monitoring (PATTERNS_SPEC.md v0.7 section 3.8 rule 2).

When day t is processed, the trading day 3 sessions before t is fetched again and compared with the
original saved file, restricted to the same ticker snapshot the original used. Only counts and the
response status are appended to logs/patterns/revision_check.jsonl; the re-fetched rows are not saved
and never used for calculations. No prices, no symbols.
"""

from __future__ import annotations

import datetime as dt
from collections import Counter
from collections.abc import Callable, Collection
from decimal import Decimal

from patterns_core import grouped, jsonio, paths, sessions, snapshots
from patterns_core.massive import Client

FIELDS = ("o", "h", "l", "c", "v", "vw", "n", "t")
LAG_SESSIONS = 3


def log_path():
    return paths.logs_path("revision_check.jsonl")


def _num(value) -> Decimal | None:
    return None if value is None else Decimal(str(value))


def check(client: Client, t: dt.date, exclusion: Collection[str], now: Callable[[], dt.datetime]) -> dict:
    checked = sessions.at(sessions.index(t) - LAG_SESSIONS)
    record: dict = {"run_date": t.isoformat(), "checked_date": checked.isoformat()}
    entry = grouped.originals().get(checked)
    if entry is None:
        record.update(result="NO_ORIGINAL", checked_utc=now().isoformat())
        jsonio.append(log_path(), record)
        return record
    original = grouped.load_day(entry)
    tickers = set(snapshots.load(original["snapshot_file"])["tickers"]) - set(exclusion)
    reply = client.get(
        f"revision_{checked.isoformat()}",
        f"/v2/aggs/grouped/locale/us/market/stocks/{checked.isoformat()}",
        {"adjusted": "false", "include_otc": "false"},
    )
    old_by = {r["T"]: r for r in original["results"] if r["T"] in tickers}
    new_by = {r["T"]: r for r in (reply.body.get("results") or []) if r.get("T") in tickers}
    both = old_by.keys() & new_by.keys()
    changed: Counter = Counter()
    for sym in both:
        diff = {f for f in FIELDS if _num(old_by[sym].get(f)) != _num(new_by[sym].get(f))}
        for f in diff:
            changed[f] += 1
        if diff:
            changed["any"] += 1
    record.update(
        result="COMPARED",
        checked_utc=now().isoformat(),
        original_api_status=original.get("api_status"),
        http_status=reply.status,
        api_status=reply.body.get("status"),
        rows_original=len(old_by),
        rows_refetch=len(new_by),
        rows_only_in_original=len(old_by.keys() - new_by.keys()),
        rows_only_in_refetch=len(new_by.keys() - old_by.keys()),
        rows_changed_by_field={f: changed.get(f, 0) for f in FIELDS},
        rows_with_any_change=changed.get("any", 0),
    )
    jsonio.append(log_path(), record)
    return record


def warning_needed(record: dict) -> bool:
    """Section 3.8 rule 3: any revised row (or symbol only on one side) means a warning in the report."""
    if record.get("result") != "COMPARED":
        return False
    return bool(
        record["rows_with_any_change"] or record["rows_only_in_original"] or record["rows_only_in_refetch"]
    )
