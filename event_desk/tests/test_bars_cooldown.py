"""IBKR bar timeout and primary->fallback cooldown (fakes only; no IB connection)."""

from __future__ import annotations

import datetime as dt

from event_desk import ibkr
from event_desk.market_data import IntradayBarsResult, MarketDataService, bars_cooldown_minutes

NOW = dt.datetime(2026, 12, 17, 15, 0, tzinfo=dt.timezone.utc)
BAR = {"bar_utc": "2026-12-17T14:55:00+00:00", "open": "1", "high": "1", "low": "1", "close": "1", "volume": "1"}


def _res(tf: str, ok: bool, src: str) -> IntradayBarsResult:
    return IntradayBarsResult("SOXL", tf, ok, False, src, "America/New_York", NOW.isoformat(), "" if ok else "down", [BAR] if ok else [])


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class Src:
    def __init__(self, name, ok=True, raises=False):
        self.name, self.ok, self.raises, self.calls = name, ok, raises, 0

    def tf(self, sym, tf):
        self.calls += 1
        if self.raises:
            raise TimeoutError("boom")
        return _res(tf, self.ok, self.name)

    def one(self, sym):
        self.calls += 1
        if self.raises:
            raise TimeoutError("boom")
        return _res("1m", self.ok, self.name)


def _svc(primary, fallback, clock, minutes=15, with_fb=True):
    return MarketDataService(
        timeframe_fetcher=primary.tf,
        intraday_fetcher=primary.one,
        fallback_timeframe_fetcher=fallback.tf if with_fb else None,
        fallback_intraday_fetcher=fallback.one if with_fb else None,
        fallback_cooldown_minutes=minutes,
        monotonic=clock,
    )


def _tf(svc):
    return svc.get_timeframe_bars("SOXL", "5m", NOW, refresh=True)


def test_two_failures_then_fallback_only():
    p, f, c = Src("ibkr", ok=False), Src("alpaca"), Clock()
    s = _svc(p, f, c)
    _tf(s), _tf(s)
    assert p.calls == 2
    r = _tf(s)
    assert p.calls == 2 and r.source == "alpaca" and r.available


def test_cooldown_expiry_retries_primary_and_one_failure_restarts():
    p, f, c = Src("ibkr", ok=False), Src("alpaca"), Clock()
    s = _svc(p, f, c)
    _tf(s), _tf(s), _tf(s)
    c.t += 15 * 60 - 1
    _tf(s)
    assert p.calls == 2
    c.t += 2
    _tf(s)
    assert p.calls == 3  # probed again
    _tf(s)
    assert p.calls == 3  # one failure after expiry starts a new cooldown
    p.ok = True
    c.t += 15 * 60 + 1
    r = _tf(s)
    assert p.calls == 4 and r.source == "ibkr"


def test_success_resets_count():
    p, f, c = Src("ibkr", ok=False), Src("alpaca"), Clock()
    s = _svc(p, f, c)
    _tf(s)
    p.ok = True
    _tf(s)
    p.ok = False
    _tf(s)
    _tf(s)  # only 1 failure since the success -> still tries the primary
    assert p.calls == 4


def test_exception_counts_as_failure():
    p, f, c = Src("ibkr", raises=True), Src("alpaca"), Clock()
    s = _svc(p, f, c)
    _tf(s), _tf(s), _tf(s)
    assert p.calls == 2 and f.calls == 3


def test_no_fallback_always_calls_primary():
    p, f, c = Src("ibkr", ok=False), Src("alpaca"), Clock()
    s = _svc(p, f, c, with_fb=False)
    for _ in range(5):
        _tf(s)
    assert p.calls == 5


def test_cooldown_zero_disables():
    p, f, c = Src("ibkr", ok=False), Src("alpaca"), Clock()
    s = _svc(p, f, c, minutes=0)
    for _ in range(5):
        _tf(s)
    assert p.calls == 5


def test_intraday_and_timeframe_share_state():
    p, f, c = Src("ibkr", ok=False), Src("alpaca"), Clock()
    s = _svc(p, f, c)
    _tf(s)
    s.get_intraday_bars("SOXL", NOW, refresh=True)  # second consecutive failure, other path
    n = p.calls
    r = _tf(s)
    assert p.calls == n and r.source == "alpaca"
    s.get_intraday_bars("SOXL", NOW, refresh=True)
    assert p.calls == n


def test_cooldown_config_parsing():
    assert bars_cooldown_minutes({}) == 15
    assert bars_cooldown_minutes({"ibkr_bars": {"fallback_cooldown_minutes": 0}}) == 0
    assert ibkr.bars_timeout_seconds({}) == 10
    assert ibkr.bars_timeout_seconds({"ibkr_bars": {"request_timeout_seconds": 1}}) == 3
    assert ibkr.bars_timeout_seconds({"ibkr_bars": {"request_timeout_seconds": 999}}) == 60


class FakeIB:
    def __init__(self, bars):
        self.bars, self.kwargs = bars, None

    def connect(self, host, port, clientId, readonly, timeout):
        pass

    def managedAccounts(self):
        return ["DU1234567"]

    def qualifyContracts(self, c):
        return [c]

    def reqHistoricalData(self, contract, **kw):
        self.kwargs = kw
        return self.bars

    def disconnect(self):
        pass


def test_ibkr_passes_timeout_and_maps_empty_to_unavailable():
    ib = FakeIB([])
    ex = ibkr.PaperExecutor(expected_account="DU1234567", ib_factory=lambda: ib, bars_timeout_seconds=7)
    for res in (ex.fetch_timeframe_bars("SOXL", "5m"), ex.fetch_intraday_bars("SOXL")):
        assert ib.kwargs["timeout"] == 7
        assert not res.available and "timed out after 7 s" in res.reason
    assert ibkr.PaperExecutor().bars_timeout_seconds == 10
