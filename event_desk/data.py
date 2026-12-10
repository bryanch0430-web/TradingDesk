"""Massive REST access and the local daily-bar cache.

* The key is read from the environment and sent only in the Authorization header, never in a URL;
  it is scrubbed from every error message.
* One request every `spacing` seconds (Basic plan: 5 per minute). HTTP 429 stops the run; no retry.
* Prices are Decimal end to end.
"""

from __future__ import annotations

import datetime as dt
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from decimal import Decimal

from event_desk import release_guard, settings

BASE = "https://api.massive.com"
MAX_BYTES = 8_000_000


class DataError(RuntimeError):
    pass


class RateLimited(DataError):
    pass


@dataclass(frozen=True)
class Bar:
    d: dt.date
    o: Decimal
    h: Decimal
    lo: Decimal
    c: Decimal
    v: Decimal


class Massive:
    def __init__(self, key: str, spacing: int = 13, opener=None, sleep=time.sleep, clock=time.monotonic):
        if not key:
            raise DataError("no Massive key in the environment (DESK_MASSIVE_API_KEY or MASSIVE_API_KEY)")
        self._key, self._spacing, self._sleep, self._clock = key, spacing, sleep, clock
        self._open = opener or urllib.request.urlopen
        self._last: float | None = None
        self.calls: list[tuple[str, int]] = []  # (label, http status); never URLs or headers

    def scrub(self, text: str) -> str:
        return text.replace(self._key, "<redacted>")

    def get(self, label: str, path: str, params: dict | None = None) -> dict:
        url = BASE + path + ("?" + urllib.parse.urlencode(params) if params else "")
        if self._last is not None and self._spacing > 0:
            wait = self._spacing - (self._clock() - self._last)
            if wait > 0:
                self._sleep(wait)
        self._last = self._clock()
        req = urllib.request.Request(url, headers={"Authorization": f"Bearer {self._key}"})
        try:
            with self._open(req, timeout=60) as r:
                status, raw = r.status, r.read(MAX_BYTES)
        except urllib.error.HTTPError as exc:
            self.calls.append((label, exc.code))
            if exc.code == 429:
                raise RateLimited(label) from None
            raise DataError(f"{label}: HTTP {exc.code}") from None
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise DataError(self.scrub(f"{label}: {type(exc).__name__}: {exc}")) from None
        self.calls.append((label, status))
        try:
            body = json.loads(raw.decode("utf-8"), parse_float=Decimal, parse_int=Decimal)
        except ValueError:
            raise DataError(f"{label}: reply is not JSON") from None
        return body if isinstance(body, dict) else {}


def bar_date(t_ms: int) -> dt.date:
    """Trading date of a daily aggregate from its `t` (ms since epoch).

    Until 2026-12-04 `t` is New York midnight of the trading day. With 23/5 trading (sessions from
    2026-12-07) the provider said `t` moves to "the trading day" without giving the value; if it is
    the evening the session opens (>= 17:00 New York), the trading day is the next calendar day.
    """
    ny = dt.datetime.fromtimestamp(int(t_ms) / 1000, dt.timezone.utc).astimezone(settings.NY)
    return ny.date() + dt.timedelta(days=1) if ny.hour >= 17 else ny.date()


def parse_aggs(body: dict) -> list[Bar]:
    out = []
    for r in body.get("results") or []:
        out.append(
            Bar(
                bar_date(int(r["t"])),
                Decimal(str(r["o"])),
                Decimal(str(r["h"])),
                Decimal(str(r["l"])),
                Decimal(str(r["c"])),
                Decimal(str(r["v"])),
            )
        )
    out.sort(key=lambda b: b.d)
    return out


def check_bars(bars: list[Bar]) -> list[str]:
    """Data-quality problems, as short strings. Empty list = clean."""
    issues = []
    seen: set[dt.date] = set()
    prev: Bar | None = None
    for b in bars:
        if b.d in seen:
            issues.append(f"{b.d}: duplicate date")
        seen.add(b.d)
        if b.d.weekday() >= 5:
            issues.append(f"{b.d}: weekend date")
        if min(b.o, b.h, b.lo, b.c) <= 0:
            issues.append(f"{b.d}: non-positive price")
        if b.h < max(b.o, b.c) or b.lo > min(b.o, b.c) or b.h < b.lo:
            issues.append(f"{b.d}: high/low inconsistent with open/close")
        if b.v <= 0:
            issues.append(f"{b.d}: zero volume")
        if prev is not None and (b.d - prev.d).days > 5:
            issues.append(f"{prev.d}..{b.d}: gap of {(b.d - prev.d).days} calendar days")
        prev = b
    return issues


def cache_path(symbol: str):
    return settings.PRICES / f"{symbol}.json"


def save(symbol: str, bars: list[Bar], fetched: dt.datetime) -> None:
    sym = release_guard.assert_allowed(symbol, context="data.save")
    doc = {
        "symbol": sym,
        "fetched_utc": fetched.isoformat(timespec="seconds"),
        "adjusted": True,
        "bars": [[b.d.isoformat(), str(b.o), str(b.h), str(b.lo), str(b.c), str(b.v)] for b in bars],
    }
    cache_path(sym).write_text(json.dumps(doc), encoding="utf-8")


def load(symbol: str) -> list[Bar]:
    sym = release_guard.assert_allowed(symbol, context="data.load")
    p = cache_path(sym)
    if not p.exists():
        return []
    doc = json.loads(p.read_text(encoding="utf-8"))
    return [
        Bar(
            dt.date.fromisoformat(r[0]),
            Decimal(r[1]),
            Decimal(r[2]),
            Decimal(r[3]),
            Decimal(r[4]),
            Decimal(r[5]),
        )
        for r in doc["bars"]
    ]


def update(client: Massive, symbols: list[str], now: dt.datetime, history_days: int, out=print) -> dict:
    """Refresh every symbol whose cache does not reach the latest closed session. One call each."""
    for s in symbols:
        release_guard.assert_allowed(s, context="data.update")
    target = settings.latest_closed_session(now)
    start = target - dt.timedelta(days=history_days)
    report: dict[str, dict] = {}
    for s in symbols:
        have = load(s)
        if have and have[-1].d >= target:
            report[s] = {"status": "cached", "last": have[-1].d.isoformat(), "bars": len(have)}
            continue
        try:
            body = client.get(
                f"aggs_{s}",
                f"/v2/aggs/ticker/{s}/range/1/day/{start.isoformat()}/{target.isoformat()}",
                {"adjusted": "true", "sort": "asc", "limit": "5000"},
            )
        except RateLimited:
            report[s] = {"status": "rate_limited"}
            out(f"  {s}: rate limited; stopping downloads")
            break
        except DataError as exc:
            report[s] = {"status": "error", "error": str(exc)}
            out(f"  {s}: {exc}")
            continue
        bars = parse_aggs(body)
        if not bars:
            report[s] = {"status": "empty"}
            out(f"  {s}: no bars returned")
            continue
        save(s, bars, now)
        report[s] = {"status": "downloaded", "last": bars[-1].d.isoformat(), "bars": len(bars)}
        out(f"  {s}: {len(bars)} bars to {bars[-1].d}")
    return report


def _yf_fetch_daily_bars(symbol: str, start: dt.date, target: dt.date) -> list[Bar]:
    sym = release_guard.assert_allowed(symbol, context="data._yf_fetch_daily_bars")
    import yfinance as yf

    hist = yf.Ticker(sym).history(
        start=start.isoformat(),
        end=(target + dt.timedelta(days=1)).isoformat(),
        interval="1d",
        auto_adjust=True,
    )
    if hist is None or hist.empty:
        return []
    if getattr(hist.columns, "nlevels", 1) > 1:
        hist = hist.copy()
        hist.columns = [c[0] if isinstance(c, tuple) else c for c in hist.columns]
    by_date: dict[dt.date, Bar] = {}
    for idx, row in hist.iterrows():
        d_val = idx.date() if hasattr(idx, "date") else dt.date.fromisoformat(str(idx)[:10])
        if d_val > target or d_val.weekday() >= 5:
            continue
        o, h, lo, c, v = row.get("Open"), row.get("High"), row.get("Low"), row.get("Close"), row.get("Volume")
        if any(x is None or str(x) == "nan" for x in (o, h, lo, c, v)):
            continue
        od, hd, ld, cd, vd = (
            Decimal(str(round(float(o), 4))),
            Decimal(str(round(float(h), 4))),
            Decimal(str(round(float(lo), 4))),
            Decimal(str(round(float(c), 4))),
            Decimal(str(max(0, int(float(v))))),
        )
        if min(od, hd, ld, cd) <= 0 or vd <= 0:
            continue
        hd = max(hd, od, cd)
        ld = min(ld, od, cd)
        by_date[d_val] = Bar(d_val, od, hd, ld, cd, vd)
    return [by_date[k] for k in sorted(by_date)]


def update_yfinance(
    symbols: list[str],
    now: dt.datetime,
    history_days: int,
    out=print,
    fetcher=None,
) -> dict:
    """Refresh stale/missing daily bars via yfinance (or injected fetcher) up to latest closed session."""
    for s in symbols:
        release_guard.assert_allowed(s, context="data.update_yfinance")
    target = settings.latest_closed_session(now)
    start = target - dt.timedelta(days=history_days)
    settings.PRICES.mkdir(parents=True, exist_ok=True)
    fetch_fn = fetcher or _yf_fetch_daily_bars
    report: dict[str, dict] = {}
    for s in symbols:
        have = load(s)
        if have and have[-1].d >= target:
            report[s] = {"status": "cached", "last": have[-1].d.isoformat(), "bars": len(have)}
            continue
        try:
            bars = fetch_fn(s, start, target)
        except Exception as exc:
            report[s] = {"status": "error", "error": str(exc)}
            out(f"  {s}: yfinance error: {exc}")
            continue
        if not bars:
            report[s] = {"status": "empty"}
            out(f"  {s}: no daily bars returned")
            continue
        save(s, bars, now)
        report[s] = {"status": "downloaded", "last": bars[-1].d.isoformat(), "bars": len(bars)}
        out(f"  {s}: {len(bars)} bars to {bars[-1].d}")
    return report
