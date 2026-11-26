"""A fake Massive API for the step-5 tests: no network, deterministic responses.

Grouped days carry 5,000 filler tickers (F0000..F4999) plus AAPL and MSFT so the readiness checks pass,
and deliberately include things that must never be stored: QQQ (excluded, even when mislabelled as
common stock), SPY (an ETF, absent from the whitelist) and ZZZU (an unknown ticker).
"""

from __future__ import annotations

import datetime as dt
import gzip
import json
from zoneinfo import ZoneInfo

import requests

from patterns_core.massive import BASE, Client

NY = ZoneInfo("America/New_York")
FILLERS = [f"F{i:04d}" for i in range(5000)]
NEVER_STORED = ("QQQ", "SPY", "ZZZU")


def ms(day: dt.date) -> int:
    return int(dt.datetime(day.year, day.month, day.day, 16, 0, tzinfo=NY).timestamp()) * 1000


def row(sym: str, day: dt.date, close: str = "20.00", volume="1000000") -> dict:
    return {
        "T": sym,
        "o": "19.90",
        "h": "20.10",
        "l": "19.80",
        "c": close,
        "v": volume,
        "vw": "20.0",
        "n": 100,
        "t": ms(day),
    }


class Resp:
    def __init__(self, status: int, payload):
        self.status_code = status
        self.text = payload if isinstance(payload, str) else json.dumps(payload)


class FakeSession:
    """``handler(url, params) -> Resp``; records (url, params, headers) of every call."""

    def __init__(self, handler):
        self.handler = handler
        self.calls: list[tuple[str, dict, dict]] = []

    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append((url, dict(params or {}), dict(headers or {})))
        return self.handler(url, dict(params or {}))


def client(handler, key: str = "test-key-123") -> tuple[Client, FakeSession]:
    s = FakeSession(handler)
    return Client(key=key, session=s, spacing_s=0, sleep=lambda _s: None), s


def active_tickers(extra_cs: tuple[str, ...] = ()) -> dict[str, list[dict]]:
    cs = [
        {"ticker": t, "type": "CS", "composite_figi": f"BBG{t}"}
        for t in [*FILLERS, "AAPL", "MSFT", *extra_cs]
    ]
    cs.append({"ticker": "QQQ", "type": "CS", "composite_figi": None})  # mislabelled: still excluded
    return {"CS": cs, "ADRC": [{"ticker": "ADR1", "type": "ADRC", "composite_figi": None}]}


class Market:
    """A configurable fake API. ``days``: date -> list of rows (default: the standard day)."""

    def __init__(self, days=None, delisted=None, splits=None, active=None, grouped_status=None):
        self.days = days or {}
        self.delisted = delisted or []
        self.splits = splits or []
        self.active = active or active_tickers()
        self.grouped_status = grouped_status or {}

    @staticmethod
    def standard_rows(day: dt.date, extra: tuple[str, ...] = ()) -> list[dict]:
        syms = [*FILLERS, "AAPL", "MSFT", "SPY", "QQQ", "ZZZU", "ADR1", *extra]
        return [row(s, day) for s in syms]

    def __call__(self, url: str, params: dict) -> Resp:
        assert url.startswith(BASE + "/")
        path = url[len(BASE) :]
        if path.startswith("/v2/aggs/grouped/locale/us/market/stocks/"):
            day = dt.date.fromisoformat(path.rsplit("/", 1)[1])
            status = self.grouped_status.get(day, 200)
            if status != 200:
                return Resp(status, {"status": "ERROR", "message": "nope"})
            rows = self.days.get(day) or self.standard_rows(day)
            return Resp(200, {"status": "OK", "resultsCount": len(rows), "results": rows})
        if path == "/v3/reference/tickers" and params.get("active") == "true":
            return Resp(200, {"status": "OK", "results": self.active.get(params["type"], [])})
        if path == "/v3/reference/tickers" and params.get("active") == "false":
            rows = [r for r in self.delisted if r["type"] == params["type"]]
            return Resp(200, {"status": "OK", "results": rows})
        if path == "/v3/reference/splits":
            return Resp(200, {"status": "OK", "results": self.splits})
        raise AssertionError(f"unexpected request {path}")


def sandbox_text(root) -> str:
    """Every file under the sandbox's data/patterns and logs/patterns, gz files decompressed."""
    parts = []
    for base in (root / "data" / "patterns", root / "logs" / "patterns"):
        for p in sorted(base.rglob("*")):
            if p.is_file():
                raw = p.read_bytes()
                parts.append((gzip.decompress(raw) if p.suffix == ".gz" else raw).decode("utf-8", "replace"))
    return "\n".join(parts)


def clock(start: dt.datetime):
    """A clock that advances one second per call (unique write-once file names)."""
    state = {"t": start}

    def now() -> dt.datetime:
        state["t"] = state["t"] + dt.timedelta(seconds=1)
        return state["t"]

    return now


__all__ = ["requests"]
