"""Step 1 probe of the Massive Basic plan (PATTERNS_SPEC.md section 3.4 items 2-7, plus two items the
user added on 2026-11-25: the volume field's number format, and composite_figi / share_class_figi).

Safety (user instructions for step 1):
  * everything is counted in memory; no raw response is saved;
  * no price is printed or stored; only status codes, counts, field names and type codes;
  * sentinel symbols are reported by number only (sentinel_1..3);
  * the key comes from PATTERNS_MASSIVE_API_KEY and is sent in a header, never in a URL; it is never
    printed or written;
  * requests are spaced below the documented 5 per minute; the first HTTP 429 stops the probe,
    except in the final rate test, which stops at its first 429 by design.

Run from patterns/src:  ..\\.venv\\Scripts\\python.exe -m patterns_core.probe_massive
Output: logs/patterns/probe_step1_<UTC time>.json
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import sys
import time
from collections import Counter
from decimal import Decimal
from zoneinfo import ZoneInfo

import exchange_calendars as xcals
import pandas as pd
import requests

from patterns_core import paths

BASE = "https://api.massive.com"
KEY_ENV = "PATTERNS_MASSIVE_API_KEY"
SPACING_S = 13.0
RATE_TEST_MAX = 8
NY = ZoneInfo("America/New_York")
SENTINELS = ("AAPL", "MSFT", "SPY")
BOUNDARY_DATES = ("2024-11-20", "2024-11-22", "2024-11-25", "2024-11-26", "2024-11-27", "2024-12-02")
EXCLUDED = frozenset({"QQQ", "QQQM", "TQQQ", "SQQQ", "QLD", "QID", "PSQ"})
RATE_HEADER = re.compile(r"rate|limit|retry", re.IGNORECASE)
VOLUME_TOKEN = re.compile(r'"v"\s*:\s*(-?[0-9][0-9.eE+-]*)')


class Stop429(Exception):
    pass


class Client:
    def __init__(self, key: str) -> None:
        self._key = key
        self._last = 0.0
        self.calls: list[dict] = []

    def _clean(self, text: str) -> str:
        return text.replace(self._key, "<redacted>") if self._key else text

    def get(self, label: str, path: str, params: dict | None = None, paced: bool = True):
        if paced:
            wait = SPACING_S - (time.monotonic() - self._last)
            if wait > 0:
                time.sleep(wait)
        self._last = time.monotonic()
        record: dict = {"label": label, "path": path, "at_utc": dt.datetime.now(dt.UTC).isoformat()}
        t0 = time.monotonic()
        try:
            r = requests.get(
                BASE + path, params=params, headers={"Authorization": f"Bearer {self._key}"}, timeout=60
            )
        except requests.RequestException as exc:
            record.update(error=type(exc).__name__, seconds=round(time.monotonic() - t0, 3))
            self.calls.append(record)
            return None, None
        record.update(
            status=r.status_code,
            seconds=round(time.monotonic() - t0, 3),
            rate_headers={k: self._clean(v) for k, v in r.headers.items() if RATE_HEADER.search(k)},
        )
        self.calls.append(record)
        if r.status_code == 429 and paced:
            raise Stop429(label)
        return r, record


def _json(r) -> dict:
    try:
        return r.json(parse_float=Decimal)
    except ValueError:
        return {}


def _message(body: dict, client: Client) -> str | None:
    for k in ("message", "error"):
        if isinstance(body.get(k), str):
            return client._clean(body[k])[:200]
    return None


def latest_closed_session(now_utc: pd.Timestamp) -> str:
    cal = xcals.get_calendar("XNYS")
    return cal.previous_close(now_utc).tz_convert(NY).date().isoformat()


def probe_types(c: Client) -> dict:
    r, _ = c.get("ticker_types", "/v3/reference/tickers/types", {"asset_class": "stocks", "locale": "us"})
    body = _json(r) if r is not None else {}
    types = [{"code": t.get("code"), "description": t.get("description")} for t in body.get("results", [])]
    return {"status": r.status_code if r is not None else None, "types": types}


def probe_tickers(c: Client, type_code: str) -> tuple[dict, set[str]]:
    symbols: set[str] = set()
    stats = Counter()
    fields: set[str] = set()
    params: dict | None = {"type": type_code, "market": "stocks", "active": "true", "limit": 1000}
    path = "/v3/reference/tickers"
    pages = 0
    while path and pages < 20:
        r, _ = c.get(f"tickers_{type_code}_page{pages + 1}", path, params)
        if r is None or r.status_code != 200:
            stats["failed_pages"] += 1
            break
        body = _json(r)
        pages += 1
        for row in body.get("results", []):
            fields |= set(row)
            symbols.add(row.get("ticker"))
            stats["rows"] += 1
            has_c, has_s = bool(row.get("composite_figi")), bool(row.get("share_class_figi"))
            stats["composite_figi"] += has_c
            stats["share_class_figi"] += has_s
            stats["both_figi"] += has_c and has_s
            stats["no_figi"] += not (has_c or has_s)
            stats[f"market={row.get('market')}"] += 1
        nxt = body.get("next_url")
        if nxt:
            path, params = nxt.removeprefix(BASE), None
        else:
            path = ""
    return {"pages": pages, "counts": dict(stats), "fields": sorted(fields)}, symbols


def probe_grouped(c: Client, date: str, whitelist: set[str]) -> dict:
    r, _ = c.get(
        f"grouped_{date}",
        f"/v2/aggs/grouped/locale/us/market/stocks/{date}",
        {"adjusted": "false", "include_otc": "false"},
    )
    if r is None:
        return {"status": None}
    out: dict = {"status": r.status_code, "bytes": len(r.content)}
    body = _json(r)
    out["api_status"] = body.get("status")
    out["message"] = _message(body, c)
    rows = body.get("results") or []
    out["results_count"] = len(rows)
    if not rows:
        return out
    out["fields"] = sorted(set().union(*(set(x) for x in rows)))
    tokens = VOLUME_TOKEN.findall(r.text)
    out["volume_literal_format"] = {
        "integer": sum(1 for t in tokens if re.fullmatch(r"-?[0-9]+", t)),
        "decimal": sum(1 for t in tokens if re.fullmatch(r"-?[0-9]+\.[0-9]+", t)),
        "exponent": sum(1 for t in tokens if "e" in t.lower()),
    }
    out["volume_non_integer_values"] = sum(
        1
        for x in rows
        if x.get("v") is not None and Decimal(str(x["v"])) != Decimal(str(x["v"])).to_integral()
    )
    by_symbol = {x.get("T"): x for x in rows}
    for i, s in enumerate(SENTINELS, start=1):
        row = by_symbol.get(s)
        day = None
        if row and row.get("t") is not None:
            day = dt.datetime.fromtimestamp(int(row["t"]) / 1000, dt.UTC).astimezone(NY).date().isoformat()
        out[f"sentinel_{i}"] = {"present": row is not None, "date_matches": day == date}
    dates = Counter(
        dt.datetime.fromtimestamp(int(x["t"]) / 1000, dt.UTC).astimezone(NY).date().isoformat() == date
        for x in rows
        if x.get("t") is not None
    )
    out["rows_with_t_on_requested_date"] = dates.get(True, 0)
    out["rows_with_t_on_other_date"] = dates.get(False, 0)
    out["rows_in_type_whitelist"] = sum(1 for x in rows if x.get("T") in whitelist)
    out["rows_on_exclusion_list"] = sum(1 for x in rows if x.get("T") in EXCLUDED)
    return out


def probe_simple(c: Client, label: str, path: str, params: dict) -> dict:
    r, _ = c.get(label, path, params)
    if r is None:
        return {"status": None}
    body = _json(r)
    results = body.get("results")
    if isinstance(results, dict):  # ticker events returns an object
        events = results.get("events") or []
        return {
            "status": r.status_code,
            "message": _message(body, c),
            "result_fields": sorted(results),
            "event_types": sorted({e.get("type") for e in events if isinstance(e, dict)}),
        }
    results = results or []
    return {
        "status": r.status_code,
        "message": _message(body, c),
        "results_count": len(results),
        "fields": sorted(set().union(*(set(x) for x in results))) if results else [],
        "has_next_url": bool(body.get("next_url")),
    }


def rate_test(c: Client) -> dict:
    time.sleep(65)  # start from an empty one-minute window
    t0 = time.monotonic()
    ok = 0
    for i in range(RATE_TEST_MAX):
        r, _ = c.get(
            f"rate_test_{i + 1}", "/v3/reference/tickers/types", {"asset_class": "stocks"}, paced=False
        )
        if r is None:
            break
        if r.status_code == 429:
            return {"ok_before_first_429": ok, "first_429_after_s": round(time.monotonic() - t0, 2)}
        ok += 1
    return {
        "ok_before_first_429": ok,
        "first_429_after_s": None,
        "note": f"no 429 in {RATE_TEST_MAX} rapid calls",
    }


def main() -> int:
    key = os.environ.get(KEY_ENV)
    if not key:
        print(f"{KEY_ENV} is not set; nothing was requested.")
        return 2
    started = dt.datetime.now(dt.UTC)
    c = Client(key)
    report: dict = {"started_utc": started.isoformat(), "base": BASE, "spacing_s": SPACING_S}
    report["latest_closed_session"] = session = latest_closed_session(pd.Timestamp(started))
    try:
        report["item4_ticker_types"] = probe_types(c)
        codes = [t["code"] for t in report["item4_ticker_types"]["types"]]
        wanted = [code for code in codes if code == "CS" or (code or "").startswith("ADR")]
        whitelist: set[str] = set()
        report["item7_tickers"] = {}
        for code in wanted:
            stats, symbols = probe_tickers(c, code)
            report["item7_tickers"][code] = stats
            whitelist |= symbols
        report["whitelist_size"] = len(whitelist)
        report["grouped_latest"] = probe_grouped(c, session, whitelist)
        report["item3_boundary"] = {d: probe_grouped(c, d, whitelist) for d in BOUNDARY_DATES}
        report["item5_splits"] = probe_simple(c, "splits", "/v3/reference/splits", {"limit": 10})
        report["item5_splits_old"] = probe_simple(
            c, "splits_old", "/v3/reference/splits", {"execution_date.lte": "2024-06-30", "limit": 10}
        )
        report["item6_delisted"] = probe_simple(
            c, "delisted", "/v3/reference/tickers", {"market": "stocks", "active": "false", "limit": 10}
        )
        report["item7_ticker_events"] = probe_simple(
            c, "ticker_events", "/vX/reference/tickers/META/events", {}
        )
        report["item2_rate_test"] = rate_test(c)
    except Stop429 as exc:
        report["stopped_on_429"] = str(exc)
    report["finished_utc"] = dt.datetime.now(dt.UTC).isoformat()
    report["calls"] = c.calls
    text = json.dumps(report, indent=2, ensure_ascii=False, default=str) + "\n"
    out = paths.save_text(paths.logs_path(f"probe_step1_{started:%Y%m%dT%H%M%SZ}.json"), text)
    print(text)
    print(f"written: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
