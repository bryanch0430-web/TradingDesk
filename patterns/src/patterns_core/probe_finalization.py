"""PATTERNS_SPEC.md v0.3 section 3.8: when does Massive's daily data become final?

Sample mode (this file, first sampling of a trading day D):
  * fetch the ticker lists for the whitelist types and the grouped daily bars for D;
  * drop everything outside the whitelist and every symbol on the exclusion list, in memory;
  * save the filtered rows and the whitelist snapshot under data/patterns/probe/ (not in git, write-once);
  * write a counts-only summary to logs/patterns/ (no prices, no symbols).

Run from patterns/src:  ..\\.venv\\Scripts\\python.exe -m patterns_core.probe_finalization 2026-11-24
"""

from __future__ import annotations

import datetime as dt
import gzip
import hashlib
import json
import os
import sys
from collections import Counter
from decimal import Decimal

from patterns_core import paths
from patterns_core.probe_massive import BASE, EXCLUDED, KEY_ENV, VOLUME_TOKEN, Client, Stop429, _json

WHITELIST_TYPES = ("CS", "ADRC", "OS", "NYRS", "GDR")  # PATTERNS_SPEC.md v0.3 section 3.2


def fetch_whitelist(c: Client) -> tuple[dict[str, dict], dict]:
    snapshot: dict[str, dict] = {}
    stats: dict = {}
    for code in WHITELIST_TYPES:
        params: dict | None = {"type": code, "market": "stocks", "active": "true", "limit": 1000}
        path, pages, rows = "/v3/reference/tickers", 0, 0
        while path and pages < 20:
            r, _ = c.get(f"tickers_{code}_page{pages + 1}", path, params)
            if r is None or r.status_code != 200:
                stats[code] = {"error_status": None if r is None else r.status_code}
                break
            body = _json(r)
            pages += 1
            for row in body.get("results", []):
                sym = row.get("ticker")
                if sym and sym not in EXCLUDED:
                    snapshot[sym] = {"type": row.get("type"), "composite_figi": row.get("composite_figi")}
                    rows += 1
            nxt = body.get("next_url")
            path, params = (nxt.removeprefix(BASE), None) if nxt else ("", None)
        stats.setdefault(code, {"pages": pages, "rows": rows})
    return snapshot, stats


def _gz_json(obj) -> bytes:
    text = json.dumps(obj, ensure_ascii=False, sort_keys=True, default=str, separators=(",", ":")) + "\n"
    return gzip.compress(text.encode("utf-8"), mtime=0)


def sample(date: str) -> int:
    key = os.environ.get(KEY_ENV)
    if not key:
        print(f"{KEY_ENV} is not set; nothing was requested.")
        return 2
    started = dt.datetime.now(dt.UTC)
    stamp = f"{started:%Y%m%dT%H%M%SZ}"
    c = Client(key)
    summary: dict = {
        "purpose": "spec 3.8 finalization sample",
        "date": date,
        "started_utc": started.isoformat(),
    }
    try:
        snapshot, summary["whitelist_stats"] = fetch_whitelist(c)
        summary["whitelist_size"] = len(snapshot)
        r, rec = c.get(
            f"grouped_{date}",
            f"/v2/aggs/grouped/locale/us/market/stocks/{date}",
            {"adjusted": "false", "include_otc": "false"},
        )
    except Stop429 as exc:
        summary["stopped_on_429"] = str(exc)
        r = None
    if r is not None:
        body = _json(r)
        rows = body.get("results") or []
        kept = sorted((x for x in rows if x.get("T") in snapshot), key=lambda x: x["T"])
        summary["grouped"] = {
            "http_status": r.status_code,
            "api_status": body.get("status"),
            "fetched_utc": rec["at_utc"],
            "rows_total": len(rows),
            "rows_kept": len(kept),
            "volume_non_integer_kept": sum(
                1 for x in kept if x.get("v") is not None and Decimal(x["v"]) != Decimal(x["v"]).to_integral()
            ),
            "volume_literal_format_all_rows": dict(
                Counter(
                    "exponent" if "e" in t.lower() else "decimal" if "." in t else "integer"
                    for t in VOLUME_TOKEN.findall(r.text)
                )
            ),
        }
        if r.status_code == 200 and kept:
            files = {
                "bars": (
                    f"grouped_{date}_{stamp}.json.gz",
                    {
                        "date": date,
                        "fetched_utc": rec["at_utc"],
                        "api_status": body.get("status"),
                        "results": kept,
                    },
                ),
                "whitelist": (
                    f"tickers_snapshot_{stamp}.json.gz",
                    {"taken_utc": started.isoformat(), "types": WHITELIST_TYPES, "tickers": snapshot},
                ),
            }
            summary["saved"] = {}
            for label, (name, obj) in files.items():
                data = _gz_json(obj)
                target = paths.save_bytes_new(paths.data_path("probe", name), data)
                summary["saved"][label] = {
                    "file": f"data/patterns/probe/{target.name}",
                    "sha256": hashlib.sha256(data).hexdigest(),
                    "bytes": len(data),
                }
    summary["finished_utc"] = dt.datetime.now(dt.UTC).isoformat()
    summary["calls"] = [{k: v for k, v in call.items() if k != "rate_headers"} for call in c.calls]
    text = json.dumps(summary, indent=2, ensure_ascii=False, default=str) + "\n"
    out = paths.save_text(paths.logs_path(f"probe_38_{date}_{stamp}.json"), text)
    print(json.dumps({k: v for k, v in summary.items() if k != "calls"}, indent=2, default=str))
    print(f"written: {out}")
    return 0


def age_scan(dates: list[str]) -> int:
    """Spec 3.8 step 0: status and volume integrality for a few recent dates. Counts only; nothing saved."""
    key = os.environ.get(KEY_ENV)
    if not key:
        print(f"{KEY_ENV} is not set; nothing was requested.")
        return 2
    started = dt.datetime.now(dt.UTC)
    c = Client(key)
    summary: dict = {"purpose": "spec 3.8 step 0 age scan", "started_utc": started.isoformat(), "dates": {}}
    try:
        for date in dates:
            r, rec = c.get(
                f"grouped_{date}",
                f"/v2/aggs/grouped/locale/us/market/stocks/{date}",
                {"adjusted": "false", "include_otc": "false"},
            )
            if r is None:
                summary["dates"][date] = {"http_status": None}
                continue
            body = _json(r)
            rows = body.get("results") or []
            non_int = sum(
                1 for x in rows if x.get("v") is not None and Decimal(x["v"]) != Decimal(x["v"]).to_integral()
            )
            summary["dates"][date] = {
                "http_status": r.status_code,
                "api_status": body.get("status"),
                "fetched_utc": rec["at_utc"],
                "rows_total": len(rows),
                "volume_non_integer": non_int,
                "volume_all_integer": bool(rows) and non_int == 0,
                "volume_literal_format": dict(
                    Counter(
                        "exponent" if "e" in t.lower() else "decimal" if "." in t else "integer"
                        for t in VOLUME_TOKEN.findall(r.text)
                    )
                ),
            }
    except Stop429 as exc:
        summary["stopped_on_429"] = str(exc)
    summary["finished_utc"] = dt.datetime.now(dt.UTC).isoformat()
    summary["calls"] = [{k: v for k, v in call.items() if k != "rate_headers"} for call in c.calls]
    text = json.dumps(summary, indent=2, ensure_ascii=False, default=str) + "\n"
    out = paths.save_text(paths.logs_path(f"probe_38_age_scan_{started:%Y%m%dT%H%M%SZ}.json"), text)
    print(json.dumps({k: v for k, v in summary.items() if k != "calls"}, indent=2, default=str))
    print(f"written: {out}")
    return 0


def _load_gz(name: str) -> dict:
    return json.loads(gzip.decompress(paths.load_bytes(paths.data_path("probe", name))), parse_float=Decimal)


def _num(value) -> Decimal | None:
    return None if value is None else Decimal(str(value))


def compare(date: str, first_bars: str, snapshot: str) -> int:
    """Spec 3.8 step 2: re-fetch D and count revised rows against the first saved sample. Counts only;
    the re-fetched rows are not saved. Rows are restricted to the same ticker snapshot as the first sample."""
    key = os.environ.get(KEY_ENV)
    if not key:
        print(f"{KEY_ENV} is not set; nothing was requested.")
        return 2
    started = dt.datetime.now(dt.UTC)
    old = _load_gz(first_bars)
    tickers = set(_load_gz(snapshot)["tickers"]) - EXCLUDED
    old_by = {x["T"]: x for x in old["results"] if x["T"] in tickers}
    c = Client(key)
    summary: dict = {
        "purpose": "spec 3.8 step 2 revision check",
        "date": date,
        "first_sample": {
            "file": f"data/patterns/probe/{first_bars}",
            "fetched_utc": old.get("fetched_utc"),
            "api_status": old.get("api_status"),
            "rows": len(old_by),
        },
        "started_utc": started.isoformat(),
    }
    try:
        r, rec = c.get(
            f"grouped_{date}",
            f"/v2/aggs/grouped/locale/us/market/stocks/{date}",
            {"adjusted": "false", "include_otc": "false"},
        )
    except Stop429 as exc:
        summary["stopped_on_429"] = str(exc)
        r = None
    if r is not None:
        body = _json(r)
        new_by = {x["T"]: x for x in (body.get("results") or []) if x.get("T") in tickers}
        both = old_by.keys() & new_by.keys()
        changed = Counter()
        for sym in both:
            a, b = old_by[sym], new_by[sym]
            diff = {f for f in ("o", "h", "l", "c", "v", "vw", "n", "t") if _num(a.get(f)) != _num(b.get(f))}
            for f in diff:
                changed[f] += 1
            if diff & {"o", "h", "l", "c"}:
                changed["any_ohlc"] += 1
            if diff:
                changed["any_field"] += 1
        summary["refetch"] = {
            "http_status": r.status_code,
            "api_status": body.get("status"),
            "fetched_utc": rec["at_utc"],
            "rows": len(new_by),
            "rows_in_both": len(both),
            "rows_only_in_first": len(old_by.keys() - new_by.keys()),
            "rows_only_in_refetch": len(new_by.keys() - old_by.keys()),
            "rows_changed_by_field": {
                f: changed.get(f, 0) for f in ("o", "h", "l", "c", "v", "vw", "n", "t")
            },
            "rows_with_any_ohlc_change": changed.get("any_ohlc", 0),
            "rows_with_any_change": changed.get("any_field", 0),
        }
    summary["finished_utc"] = dt.datetime.now(dt.UTC).isoformat()
    summary["calls"] = [{k: v for k, v in call.items() if k != "rate_headers"} for call in c.calls]
    text = json.dumps(summary, indent=2, ensure_ascii=False, default=str) + "\n"
    out = paths.save_text(paths.logs_path(f"probe_38_compare_{date}_{started:%Y%m%dT%H%M%SZ}.json"), text)
    print(json.dumps({k: v for k, v in summary.items() if k != "calls"}, indent=2, default=str))
    print(f"written: {out}")
    return 0


def main(argv: list[str]) -> int:
    if len(argv) == 4 and argv[0] == "--compare":
        dt.date.fromisoformat(argv[1])
        return compare(argv[1], argv[2], argv[3])
    if len(argv) >= 2 and argv[0] == "--age-scan":
        for d in argv[1:]:
            dt.date.fromisoformat(d)
        return age_scan(argv[1:])
    if len(argv) != 1:
        print("usage: python -m patterns_core.probe_finalization YYYY-MM-DD | --age-scan D1 D2 ...")
        return 2
    dt.date.fromisoformat(argv[0])
    return sample(argv[0])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
