"""Identity table on disk (PATTERNS_SPEC.md v0.7 section 3.6), using the rules in ``identity.py``.

data/patterns/identity/identity_table.jsonl is append-only: one line per identity record
({"kind": "record", ...}) and per FIGI observation ({"kind": "figi", ...}). After every update the
file's SHA-256 and line count go to logs/patterns/identity_manifest.jsonl.

Backfill: every ticker with local bars gets TICKER|1 from its first bar. Rule (b) applies (the delisted
list dates a delisting inside the ticker's local bars and it trades again afterwards -> new seq from
the first bar after the delisting date). Rule (a) needs two snapshots with FIGI, so it cannot fire
during the first backfill (one snapshot); it applies from the next weekly snapshot on.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping, Sequence

from patterns_core import jsonio, paths
from patterns_core.identity import REUSED_AFTER_DELISTING, FigiObservation, IdentityRecord, IdentityTable


def table_path():
    return paths.data_path("identity", "identity_table.jsonl")


def manifest_path():
    return paths.logs_path("identity_manifest.jsonl")


def load_table() -> IdentityTable:
    table = IdentityTable()
    for line in jsonio.read_lines(table_path()):
        if line["kind"] == "record":
            table.records.append(
                IdentityRecord(
                    line["symbol_key"],
                    line["ticker"],
                    int(line["seq"]),
                    dt.date.fromisoformat(line["effective_from"]),
                    line["reason"],
                )
            )
        elif line["kind"] == "figi":
            table.observations.append(
                FigiObservation(
                    line["ticker"], dt.date.fromisoformat(line["snapshot_date"]), line["composite_figi"]
                )
            )
    return table


def _record_line(r: IdentityRecord) -> dict:
    return {
        "kind": "record",
        "symbol_key": r.symbol_key,
        "ticker": r.ticker,
        "seq": r.seq,
        "effective_from": r.effective_from.isoformat(),
        "reason": r.reason,
    }


def _figi_line(o: FigiObservation) -> dict:
    return {
        "kind": "figi",
        "ticker": o.ticker,
        "snapshot_date": o.snapshot_date.isoformat(),
        "composite_figi": o.composite_figi,
    }


def update(
    ticker_dates: Mapping[str, Sequence[dt.date]],
    active: Mapping[str, dict],
    snapshot_date: dt.date,
    delisted_rows: Sequence[dict],
    now: dt.datetime,
) -> dict:
    table = load_table()
    n_records, n_obs = len(table.records), len(table.observations)
    for ticker in sorted(ticker_dates):
        dates = sorted(ticker_dates[ticker])
        if dates:
            table.assign_first(ticker, dates[0])
    if not any(o.snapshot_date == snapshot_date for o in table.observations):
        table.observe_snapshot(snapshot_date, {t: info.get("composite_figi") for t, info in active.items()})
    for row in sorted(delisted_rows, key=lambda r: (r["ticker"], r["delisted_date"])):
        ticker = row["ticker"]
        table.apply_delistings(
            {ticker: dt.date.fromisoformat(row["delisted_date"])}, {ticker: ticker_dates.get(ticker, ())}
        )
    new_records, new_obs = table.records[n_records:], table.observations[n_obs:]
    for r in new_records:
        jsonio.append(table_path(), _record_line(r))
    for o in new_obs:
        jsonio.append(table_path(), _figi_line(o))
    data = paths.load_bytes(table_path()) if paths.check(table_path()).exists() else b""
    lines = data.count(b"\n")
    jsonio.append(
        manifest_path(),
        {
            "updated_utc": now.isoformat(),
            "sha256": jsonio.sha256(data),
            "lines": lines,
            "snapshot_date": snapshot_date.isoformat(),
        },
    )
    return {
        "records_total": len(table.records),
        "records_new": len(new_records),
        "observations_new": len(new_obs),
        "reused_total": sum(1 for r in table.records if r.reason == REUSED_AFTER_DELISTING),
        "reused_new": sum(1 for r in new_records if r.reason == REUSED_AFTER_DELISTING),
        "reused_tickers_total": len({r.ticker for r in table.records if r.reason == REUSED_AFTER_DELISTING}),
    }
