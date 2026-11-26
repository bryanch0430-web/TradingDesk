"""One trading day of grouped daily bars (PATTERNS_SPEC.md v0.7 sections 3.2, 3.5 and 3.8).

Order: request -> readiness checks in memory -> whitelist filter in memory -> write-once save.
* Readiness (3.5): HTTP 200 with status OK or DELAYED and >= 5,000 rows; the three sentinels present with
  a timestamp on the requested New York date; filtered rows >= 90% of the previous saved day (skipped
  when nothing is saved yet). Logs refer to sentinels only as sentinel_1..3.
* Filter (3.2): keep only tickers in the active snapshot (types CS, ADRC, OS, NYRS, GDR) and never an
  excluded symbol. Dropped rows never reach disk, logs or error messages.
* Storage: data/patterns/raw/grouped/{date}.json.gz, write-once. A later re-download is saved as a
  revision file for audit only; calculations always use the original (3.2, 3.8 rule 1).
* A failed day is recorded in logs/patterns/data_not_ready.jsonl (no symbols) and not saved.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from decimal import Decimal
from zoneinfo import ZoneInfo

from patterns_core import jsonio, paths
from patterns_core.massive import Client

NY = ZoneInfo("America/New_York")
MIN_ROWS = 5000  # E's provisional value (3.5 item 1)
MIN_FRACTION_OF_PREVIOUS = Decimal("0.9")  # E's provisional value (3.5 item 3)
SENTINELS = ("AAPL", "MSFT", "SPY")
OK_STATUSES = frozenset({"OK", "DELAYED"})


def manifest_path():
    return paths.logs_path("raw_manifest.jsonl")


def not_ready_path():
    return paths.logs_path("data_not_ready.jsonl")


def original_path(day: dt.date):
    return paths.data_path("raw", "grouped", f"{day.isoformat()}.json.gz")


def manifest() -> list[dict]:
    return jsonio.read_lines(manifest_path())


def originals() -> dict[dt.date, dict]:
    """date -> manifest entry of the original (first) saved file."""
    out: dict[dt.date, dict] = {}
    for e in manifest():
        if not e.get("revision"):
            out.setdefault(dt.date.fromisoformat(e["date"]), e)
    return out


def bar_day(t) -> dt.date | None:
    """New York date of a Massive bar timestamp (milliseconds since the epoch)."""
    try:
        seconds = int(Decimal(str(t))) // 1000
    except (ArithmeticError, ValueError):
        return None
    return dt.datetime.fromtimestamp(seconds, dt.UTC).astimezone(NY).date()


def readiness(
    http_status: int, body: Mapping, day: dt.date, kept: int, previous_kept: int | None
) -> list[str]:
    failures: list[str] = []
    rows = body.get("results") or []
    if http_status != 200:
        failures.append(f"http_status_{http_status}")
    if body.get("status") not in OK_STATUSES:
        failures.append("api_status_not_ok")
    if len(rows) < MIN_ROWS:
        failures.append("rows_below_minimum")
    by_symbol = {r.get("T"): r for r in rows}
    for i, sym in enumerate(SENTINELS, start=1):
        row = by_symbol.get(sym)
        if row is None:
            failures.append(f"sentinel_{i}_missing")
        elif bar_day(row.get("t")) != day:
            failures.append(f"sentinel_{i}_wrong_date")
    if previous_kept is not None and Decimal(kept) < MIN_FRACTION_OF_PREVIOUS * previous_kept:
        failures.append("below_90pct_of_previous_day")
    return failures


def _previous_kept(day: dt.date) -> int | None:
    earlier = [(d, e) for d, e in originals().items() if d < day]
    return int(max(earlier)[1]["rows_kept"]) if earlier else None


@dataclass(frozen=True)
class DayResult:
    day: dt.date
    saved: bool
    revision: bool
    http_status: int
    api_status: str | None
    rows_total: int
    rows_kept: int
    failures: tuple[str, ...]


def fetch_day(
    client: Client,
    day: dt.date,
    active: Mapping[str, dict],
    snapshot_file: str,
    exclusion: Collection[str],
    now: Callable[[], dt.datetime],
    allow_revision: bool = False,
) -> DayResult:
    reply = client.get(
        f"grouped_{day.isoformat()}",
        f"/v2/aggs/grouped/locale/us/market/stocks/{day.isoformat()}",
        {"adjusted": "false", "include_otc": "false"},
    )
    rows = reply.body.get("results") or []
    kept = sorted(
        (r for r in rows if r.get("T") in active and r.get("T") not in exclusion), key=lambda r: r["T"]
    )
    api_status = reply.body.get("status")
    exists = day in originals() or paths.check(original_path(day)).exists()
    failures = readiness(reply.status, reply.body, day, len(kept), None if exists else _previous_kept(day))
    stamp = now()
    if failures:
        jsonio.append(
            not_ready_path(),
            {
                "date": day.isoformat(),
                "checked_utc": stamp.isoformat(),
                "http_status": reply.status,
                "api_status": api_status,
                "rows_total": len(rows),
                "failures": failures,
            },
        )
        return DayResult(day, False, False, reply.status, api_status, len(rows), len(kept), tuple(failures))
    if exists and not allow_revision:
        return DayResult(
            day, False, False, reply.status, api_status, len(rows), len(kept), ("already_saved",)
        )
    payload = {
        "date": day.isoformat(),
        "downloaded_utc": stamp.isoformat(),
        "api_status": api_status,
        "http_status": reply.status,
        "snapshot_file": snapshot_file,
        "results": kept,
    }
    target = (
        paths.data_path("raw", "grouped", "revisions", f"{day.isoformat()}_{stamp:%Y%m%dT%H%M%SZ}.json.gz")
        if exists
        else original_path(day)
    )
    _, digest, size = jsonio.save_new(target, payload)
    root = paths.allowed_roots()[0].resolve()
    jsonio.append(
        manifest_path(),
        {
            "date": day.isoformat(),
            "file": target.relative_to(root).as_posix(),
            "sha256": digest,
            "bytes": size,
            "downloaded_utc": stamp.isoformat(),
            "snapshot_file": snapshot_file,
            "http_status": reply.status,
            "api_status": api_status,
            "rows_total": len(rows),
            "rows_kept": len(kept),
            "revision": exists,
        },
    )
    return DayResult(day, True, exists, reply.status, api_status, len(rows), len(kept), ())


def load_day(entry: dict) -> dict:
    return jsonio.load_gz(paths.data_path(*entry["file"].split("/")))
