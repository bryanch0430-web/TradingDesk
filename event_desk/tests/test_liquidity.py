"""Offline tests: Quote sizes, IBKR ETF NAV fetch (fake IB only, no sockets), liquidity profile and NAV premium."""

from __future__ import annotations

import datetime as dt
import math
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from event_desk import ibkr, liquidity, release_guard
from event_desk.data import Bar
from event_desk.data_freshness import Freshness
from event_desk.market_data import MarketDataService, Quote

UTC = dt.timezone.utc
EXCLUDED = sorted(release_guard.EXCLUDED_SYMBOLS)[0]


# ---------------------------------------------------------------- Quote sizes


def test_quote_sizes_reach_to_dict_and_are_sanitized():
    t = dt.datetime(2026, 12, 8, 15, 0, tzinfo=UTC)
    q = Quote("SOXL", D("25.10"), D("25.11"), D("25.10"), t, "ibkr_paper", False, True, "", D("1200.0"), 900)
    d = q.to_dict()
    assert d["bid_size"] == "1200" and d["ask_size"] == "900"
    assert d["available"] is True and d["unavailable_reason"] == ""

    for bad in (float("nan"), float("inf"), -1, 0, True, "x"):
        qb = Quote("SOXL", D("25.10"), D("25.11"), None, t, "ibkr_paper", False, True, bid_size=bad, ask_size=bad)
        assert qb.bid_size is None and qb.ask_size is None
        assert qb.available is True and qb.unavailable_reason == ""  # a bad size never changes the order gate
        assert qb.to_dict()["bid_size"] is None


def test_old_positional_quote_constructions_still_work():
    t = dt.datetime(2026, 12, 8, 15, 0, tzinfo=UTC)
    q8 = Quote("SOXL", D("49.98"), D("50.00"), D("50.00"), t, "ibkr_paper", False, True, freshness=Freshness.LIVE)
    q9 = Quote("SOXL", None, None, None, None, "ibkr_paper", True, False, "no quote")
    assert q8.available is True and q8.bid_size is None and q8.ask_size is None
    assert q9.available is False and q9.unavailable_reason == "no quote"
    assert {"bid_size", "ask_size"} <= set(q8.to_dict()) and q8.to_dict()["bid_size"] is None


class _Hook:
    def __init__(self, handlers):
        self._h = handlers

    def __iadd__(self, fn):
        self._h.append(fn)
        return self


class _FakeIB:
    """Market-data-only fake. placeOrder / cancelOrder fail the test if ever called."""

    def __init__(self, ticker=None, *, nav_after_sleep=None, sleep_exc=None, req_exc=None, cancel_exc=None, error=None):
        self.ticker = ticker if ticker is not None else SimpleNamespace(marketDataType=1)
        self.nav_after_sleep = nav_after_sleep or {}
        self.sleep_exc, self.req_exc, self.cancel_exc, self.error = sleep_exc, req_exc, cancel_exc, error
        self._errs: list = []
        self.connected_with = None
        self.req_args: tuple | None = None
        self.sleeps: list[float] = []
        self.cancelled: list = []
        self.disconnected = False

    @property
    def errorEvent(self):  # noqa: N802
        return _Hook(self._errs)

    def connect(self, host, port, clientId, readonly, timeout):  # noqa: N803
        self.connected_with = (host, port, clientId, readonly)

    def managedAccounts(self):  # noqa: N802
        return ["DU1234567"]

    def qualifyContracts(self, c):  # noqa: N802
        return [c]

    def reqMktData(self, contract, *args):  # noqa: N802
        self.req_args = (contract.symbol, *args)
        if self.error:
            for h in self._errs:
                h(1, self.error[0], self.error[1], contract)
        if self.req_exc:
            raise self.req_exc
        return self.ticker

    def sleep(self, s):
        self.sleeps.append(s)
        if self.sleep_exc:
            raise self.sleep_exc
        for k, v in self.nav_after_sleep.items():
            setattr(self.ticker, k, v)

    def cancelMktData(self, contract):  # noqa: N802
        self.cancelled.append(contract.symbol)
        if self.cancel_exc:
            raise self.cancel_exc
        return True

    def placeOrder(self, *a, **k):  # noqa: N802
        raise AssertionError("market-data code must never place orders")

    def cancelOrder(self, *a, **k):  # noqa: N802
        raise AssertionError("market-data code must never cancel orders")

    def disconnect(self):
        self.disconnected = True


def _executor(fake: _FakeIB) -> ibkr.PaperExecutor:
    now = dt.datetime(2026, 12, 8, 15, 0, tzinfo=UTC)
    return ibkr.PaperExecutor(expected_account="DU1234567", ib_factory=lambda: fake, clock=lambda: now, wait_seconds=0)


def test_ibkr_fetch_quote_fills_sizes_from_ticker():
    t = SimpleNamespace(bid=25.10, ask=25.11, last=25.10, bidSize=1500.0, askSize=float("nan"), marketDataType=1)
    q = _executor(_FakeIB(t)).fetch_quote("SOXL")
    assert q.available is True and q.bid_size == D("1500") and q.ask_size is None
    assert q.to_dict()["bid_size"] == "1500"
    q2 = _executor(_FakeIB(SimpleNamespace(bid=25.10, ask=25.11, last=25.10, marketDataType=1))).fetch_quote("SOXL")
    assert q2.available is True and q2.bid_size is None and q2.ask_size is None  # fakes without size attrs still work


# ---------------------------------------------------------------- ETF NAV fetch


_NAN_NAV = {"etfNavLast": math.nan, "etfNavBid": math.nan, "etfNavAsk": math.nan, "etfNavClose": math.nan, "etfNavPriorClose": math.nan}


def test_fetch_etf_nav_reads_named_ticks_streams_and_cancels():
    ticker = SimpleNamespace(marketDataType=1, bid=25.10, ask=25.12, **_NAN_NAV)
    fake = _FakeIB(ticker, nav_after_sleep={"etfNavLast": 25.1234, "etfNavClose": 24.9, "etfNavPriorClose": -1.0})
    res = _executor(fake).fetch_etf_nav("SOXL", wait_seconds=2.0)
    assert fake.req_args == ("SOXL", "576,577,578", False, False)  # streaming, not snapshot
    assert fake.connected_with[2:] == (ibkr.CLIENT_ID_NAV, True)  # read-only NAV client (own id)
    assert res["available"] is True and res["nav_last"] == "25.1234" and res["nav_close"] == "24.9"
    assert res["nav_prior_close"] is None  # ib_async empty price -1 is not a NAV
    assert res["bid"] == "25.1" and res["ask"] == "25.12" and res["reason"] == ""
    assert len(fake.sleeps) == 1  # early exit on the first intraday NAV
    assert fake.cancelled == ["SOXL"] and fake.disconnected is True


@pytest.mark.parametrize(
    "kw",
    [
        {"sleep_exc": RuntimeError("socket dropped")},
        {"req_exc": RuntimeError("req failed")},
    ],
)
def test_fetch_etf_nav_cancels_subscription_even_on_exception(kw):
    fake = _FakeIB(SimpleNamespace(marketDataType=1, **_NAN_NAV), **kw)
    res = _executor(fake).fetch_etf_nav("SOXL")
    assert res["available"] is False and "RuntimeError" in res["reason"]
    assert fake.cancelled == ["SOXL"] and fake.disconnected is True


def test_fetch_etf_nav_cancel_failure_still_disconnects():
    ticker = SimpleNamespace(marketDataType=1, **{**_NAN_NAV, "etfNavLast": 40.5})
    fake = _FakeIB(ticker, cancel_exc=RuntimeError("cancel failed"))
    res = _executor(fake).fetch_etf_nav("GLD")
    assert res["available"] is True and res["nav_last"] == "40.5"
    assert fake.cancelled == ["GLD"] and fake.disconnected is True


def test_fetch_etf_nav_unavailable_when_no_nav_ticks_and_wait_is_bounded():
    fake = _FakeIB(SimpleNamespace(marketDataType=1, **_NAN_NAV))
    res = _executor(fake).fetch_etf_nav("SOXL", wait_seconds=100)  # clamped to NAV_WAIT_MAX_SECONDS
    assert res["available"] is False and "未收到 ETF NAV" in res["reason"]
    assert all(res[k] is None for k in ("nav_last", "nav_bid", "nav_ask", "nav_close", "nav_prior_close"))
    assert len(fake.sleeps) == math.ceil(ibkr.NAV_WAIT_MAX_SECONDS / ibkr.NAV_POLL_STEP_SECONDS)
    assert sum(fake.sleeps) <= ibkr.NAV_WAIT_MAX_SECONDS
    assert fake.cancelled == ["SOXL"] and fake.disconnected is True


@pytest.mark.parametrize("wait", [float("nan"), float("inf"), "abc", None, -5])
def test_fetch_etf_nav_bad_wait_values_are_clamped(wait):
    ticker = SimpleNamespace(marketDataType=1, **_NAN_NAV)
    fake = _FakeIB(ticker, nav_after_sleep={"etfNavLast": 25.0})
    res = _executor(fake).fetch_etf_nav("SOXL", wait_seconds=wait)
    assert res["available"] is True and res["nav_last"] == "25.0"
    assert 1 <= len(fake.sleeps) and all(0 <= s <= ibkr.NAV_POLL_STEP_SECONDS for s in fake.sleeps)


def test_fetch_etf_nav_no_permission_reason_and_attribute_free_ticker():
    fake = _FakeIB(SimpleNamespace(), error=(10167, "Requested market data is not subscribed"))
    res = _executor(fake).fetch_etf_nav("SOXL", wait_seconds=0)
    assert res["available"] is False and "權限" in res["reason"] and "10167" in res["reason"]
    assert len(fake.sleeps) == 1 and fake.cancelled == ["SOXL"]


def test_fetch_etf_nav_only_closes_is_flagged_and_gateway_down_is_soft():
    ticker = SimpleNamespace(marketDataType=1, **{**_NAN_NAV, "etfNavClose": 24.9})
    res = _executor(_FakeIB(ticker)).fetch_etf_nav("SOXL", wait_seconds=0.5)
    assert res["available"] is True and res["nav_last"] is None and "收盤" in res["reason"]

    class _Down(_FakeIB):
        def connect(self, *a, **k):
            raise ConnectionRefusedError("no gateway")

    down = _Down()
    res2 = _executor(down).fetch_etf_nav("SOXL")
    assert res2["available"] is False and "IB Gateway" in res2["reason"] and down.cancelled == []


def test_fetch_etf_nav_refuses_excluded_symbol_before_connecting():
    fake = _FakeIB()
    with pytest.raises(ValueError):
        _executor(fake).fetch_etf_nav(EXCLUDED)
    assert fake.connected_with is None


# ---------------------------------------------------------------- session / minutes to close


@pytest.mark.parametrize(
    ("now", "session", "mtc", "mto"),
    [
        (dt.datetime(2026, 3, 6, 19, 0, tzinfo=UTC), "RTH", 120.0, None),  # EST: 14:00 NY
        (dt.datetime(2026, 3, 9, 19, 0, tzinfo=UTC), "RTH", 60.0, None),  # EDT after 2026-03-08: 15:00 NY
        (dt.datetime(2026, 3, 6, 13, 45, tzinfo=UTC), "PRE", None, 45.0),  # 08:45 NY EST
        (dt.datetime(2026, 3, 9, 13, 45, tzinfo=UTC), "RTH", 375.0, None),  # 09:45 NY EDT
        (dt.datetime(2026, 11, 2, 20, 30, tzinfo=UTC), "RTH", 30.0, None),  # back to EST on 2026-11-01
        (dt.datetime(2026, 11, 27, 17, 0, tzinfo=UTC), "RTH", 60.0, None),  # early close 13:00 NY
        (dt.datetime(2026, 12, 10, 22, 0, tzinfo=UTC), "POST", None, 990.0),
        (dt.datetime(2026, 12, 12, 15, 0, tzinfo=UTC), "CLOSED", None, 2850.0),  # Saturday
    ],
)
def test_session_and_minutes_across_dst_and_early_close(now, session, mtc, mto):
    v = liquidity.session_view(now)
    assert v["session"] == session and v["minutes_to_close"] == mtc and v["minutes_to_open"] == mto
    assert v["early_close"] is (now.date() == dt.date(2026, 11, 27))


# ---------------------------------------------------------------- ADV and flags


def _bars(end: dt.date, n: int, close: str = "25", vol: str = "1000000") -> list[Bar]:
    out, d = [], end
    while len(out) < n:
        if d.weekday() < 5:
            out.append(Bar(d, D(close), D(close), D(close), D(close), D(vol)))
        d -= dt.timedelta(days=1)
    return sorted(out, key=lambda b: b.d)


RTH_NOW = dt.datetime(2026, 12, 9, 19, 0, tzinfo=UTC)  # Wed 14:00 NY


def _quote(**kw) -> dict:
    base = {
        "symbol": "SOXL",
        "bid": "25.10",
        "ask": "25.12",
        "bid_size": "2000",
        "ask_size": "1000",
        "quote_utc": "2026-12-09T18:59:58+00:00",
        "is_delayed": False,
        "available": True,
        "unavailable_reason": "",
    }
    return {**base, **kw}


def test_adv_is_point_in_time_and_uses_dollar_volume():
    bars = _bars(dt.date(2026, 12, 8), 25) + [Bar(dt.date(2026, 12, 9), D("30"), D("30"), D("30"), D("30"), D("99000000"))]
    during = liquidity.adv_view(bars, RTH_NOW)
    assert during["adv_days"] == 20 and during["adv_last_date"] == "2026-12-08"  # today's partial bar excluded
    assert during["adv20_shares"] == 1_000_000 and during["adv20_usd"] == 25_000_000
    after = liquidity.adv_view(bars, dt.datetime(2026, 12, 9, 21, 5, tzinfo=UTC))
    assert after["adv_last_date"] == "2026-12-09" and after["adv20_shares"] == (19 * 1_000_000 + 99_000_000) // 20
    dict_bars = [{"date": "2026-12-08", "close": 10, "volume": 500}, {"d": "bad", "c": 1, "v": 1}, {"date": "2026-12-07", "close": 0, "volume": 5}]
    dv = liquidity.adv_view(dict_bars, RTH_NOW)
    assert dv["adv_days"] == 1 and dv["adv20_usd"] == 5000


def test_clean_profile_has_no_flags_and_rounds():
    r = liquidity.liquidity_profile(_quote(), _bars(dt.date(2026, 12, 8), 20), RTH_NOW, proposed_notional=10000)
    assert r["available"] is True and r["flags"] == []
    assert r["session"] == "RTH" and r["minutes_to_close"] == 120.0 and r["quote_live"] is True
    assert r["mid"] == 25.11 and r["spread_bps"] == 7.96 and r["quote_age_s"] == 2.0
    assert r["bid_usd"] == 50200 and r["ask_usd"] == 25120 and r["adv20_usd"] == 25_000_000
    assert r["pct_of_adv"] == 0.04 and r["x_touch"] == 0.4  # vs the smaller (ask) side


@pytest.mark.parametrize(
    ("quote_kw", "notional", "bars_n", "flag"),
    [
        ({"bid": "25.00", "ask": "25.20"}, None, 20, "WIDE_SPREAD"),  # 79.68 bps > 50
        ({}, 30000, 20, "THIN_TOUCH"),  # > $25,120 at the ask
        ({"bid_size": "100000", "ask_size": "100000"}, 300000, 20, "LARGE_VS_ADV"),  # 1.2% of $25M
        ({"available": False, "unavailable_reason": "無有效買賣報價"}, None, 20, "NO_LIVE_QUOTE"),
        ({"is_delayed": True}, None, 20, "NO_LIVE_QUOTE"),
        ({}, None, 0, "NO_ADV"),
    ],
)
def test_each_flag(quote_kw, notional, bars_n, flag):
    bars = _bars(dt.date(2026, 12, 8), bars_n) if bars_n else []
    r = liquidity.liquidity_profile(_quote(**quote_kw), bars, RTH_NOW, proposed_notional=notional)
    assert r["flags"] == [flag]


def test_missing_sizes_and_missing_book():
    no_sizes = liquidity.liquidity_profile(_quote(bid_size=None, ask_size=None), _bars(dt.date(2026, 12, 8), 20), RTH_NOW, 1e9)
    assert no_sizes["bid_usd"] is None and no_sizes["x_touch"] is None
    assert "THIN_TOUCH" not in no_sizes["flags"] and "NO_LIVE_QUOTE" not in no_sizes["flags"]
    empty = liquidity.liquidity_profile(
        {"symbol": "SOXL", "bid": None, "ask": None, "available": False, "unavailable_reason": "歷史回放模式不使用即時報價"}, [], RTH_NOW
    )
    assert empty["available"] is False and empty["reason"] == "歷史回放模式不使用即時報價"
    assert set(empty["flags"]) == {"NO_LIVE_QUOTE", "NO_ADV"} and empty["spread_bps"] is None
    assert liquidity.liquidity_profile({"symbol": EXCLUDED}, [], RTH_NOW)["available"] is False


def test_summarize_stays_short():
    worst = liquidity.liquidity_profile(
        _quote(bid="25.00", ask="25.20", is_delayed=True), _bars(dt.date(2026, 12, 8), 20), RTH_NOW, proposed_notional=5_000_000
    )
    assert set(worst["flags"]) == {"NO_LIVE_QUOTE", "WIDE_SPREAD", "THIN_TOUCH", "LARGE_VS_ADV"}
    s = liquidity.summarize(worst)
    assert len(s) <= 200 and s.startswith("SOXL RTH 120m to close") and "THIN_TOUCH" in s
    na = liquidity.summarize({"symbol": "SOXL", "available": False, "reason": "x" * 500})
    assert len(na) <= 200 and na.startswith("SOXL liquidity n/a")
    assert len(liquidity.summarize({})) <= 200


# ---------------------------------------------------------------- NAV premium


def test_nav_premium_math():
    assert liquidity.nav_premium(D("25.25"), D("25.00")) == {
        "available": True,
        "premium_bps": 100.0,
        "sign": "premium",
        "note": "price 100.00 bps above NAV",
    }
    dis = liquidity.nav_premium("24.75", "25")
    assert dis["premium_bps"] == -100.0 and dis["sign"] == "discount"
    assert liquidity.nav_premium(D("25.001"), D("25.00"))["sign"] == "flat"  # 0.4 bps
    for bad in ((None, 25), (25, 0), (25, "nan"), (-1, 25), ("1e30", "1e-30")):
        assert liquidity.nav_premium(*bad)["available"] is False  # never raises, even out of Decimal range


def test_absurd_magnitudes_fail_soft():
    bars = _bars(dt.date(2026, 12, 8), 20)
    for kw, notional in (({}, 1e30), ({"bid_size": "1e40"}, None), ({"bid": "1e30", "ask": "1e30"}, None), ({}, float("inf"))):
        r = liquidity.liquidity_profile(_quote(**kw), bars, RTH_NOW, proposed_notional=notional)
        assert isinstance(r["flags"], list) and len(liquidity.summarize(r)) <= 200


def test_etf_nav_report_uses_intraday_nav_only():
    nav = {"symbol": "GLD", "available": True, "nav_last": "250.00", "nav_close": "240.00", "bid": "250.40", "ask": "250.60", "source": "ibkr_paper"}
    r = liquidity.etf_nav_report(nav, None, RTH_NOW)
    assert r["basis"] == "last" and r["mid"] == 250.5 and r["premium_bps"] == 20.0 and r["sign"] == "premium"
    live_q = {"symbol": "GLD", "bid": "249.90", "ask": "250.10", "available": True, "is_delayed": False}
    r_q = liquidity.etf_nav_report(nav, live_q, RTH_NOW)
    assert r_q["premium_bps"] == 0.0 and r_q["sign"] == "flat"
    for stale in ({**live_q, "is_delayed": True}, {**live_q, "available": False}):  # never a delayed mid vs live NAV
        r_s = liquidity.etf_nav_report(nav, stale, RTH_NOW)
        assert r_s["mid"] == 250.5 and r_s["premium_bps"] == 20.0  # falls back to the NAV subscription's own book
        r_none = liquidity.etf_nav_report({**nav, "bid": None, "ask": None}, stale, RTH_NOW)
        assert r_none["mid"] is None and r_none["premium_bps"] is None
    assert liquidity.etf_nav_report("garbage")["available"] is False
    ba = liquidity.etf_nav_report({**nav, "nav_last": None, "nav_bid": "249.00", "nav_ask": "251.00"}, None, RTH_NOW)
    assert ba["basis"] == "bidask" and ba["premium_bps"] == 20.0
    closes = liquidity.etf_nav_report({**nav, "nav_last": None}, None, RTH_NOW)
    assert closes["basis"] is None and closes["premium_bps"] is None and closes["nav_close"] == 240.0
    off = liquidity.etf_nav_report(nav, None, dt.datetime(2026, 12, 12, 15, 0, tzinfo=UTC))
    assert "非正常交易時段" in off["note"]
    assert liquidity.etf_nav_report({"available": False, "reason": "no ticks"})["reason"] == "no ticks"


# ---------------------------------------------------------------- tool wrappers


def test_tool_wrappers_with_market_data_service():
    t = RTH_NOW - dt.timedelta(seconds=1)
    md = MarketDataService(
        daily_bars_override={"SOXL": _bars(dt.date(2026, 12, 9), 21)},
        quote_fetcher=lambda s: Quote(
            s, D("25.10"), D("25.12"), D("25.11"), t, "ibkr_paper", False, True, "", D(2000), D(1000), freshness=Freshness.LIVE
        ),
    )
    live = liquidity.liquidity_tool(md, "SOXL", RTH_NOW, proposed_notional=10000)
    assert live["flags"] == [] and live["adv_last_date"] == "2026-12-08" and live["ask_usd"] == 25120
    replay = liquidity.liquidity_tool(md, "SOXL", RTH_NOW, is_replay=True)
    assert "NO_LIVE_QUOTE" in replay["flags"] and replay["adv_days"] == 20

    assert liquidity.etf_nav_tool(md, "SOXL", RTH_NOW)["available"] is False  # no nav_fetcher wired
    assert liquidity.etf_nav_tool(md, "SOXL", RTH_NOW, is_replay=True)["available"] is False
    nav = {"symbol": "SOXL", "available": True, "nav_last": "25.00", "source": "ibkr_paper"}
    r = liquidity.etf_nav_tool(md, "SOXL", RTH_NOW, nav_fetcher=lambda s: nav)  # no bid/ask in NAV -> quote fallback
    assert r["mid"] == 25.11 and r["premium_bps"] == 44.0 and r["sign"] == "premium"
    assert liquidity.etf_nav_tool(md, "SOXL", RTH_NOW, nav_fetcher=lambda s: None)["available"] is False
    md.nav_fetcher = lambda s: (_ for _ in ()).throw(RuntimeError("boom"))
    assert "RuntimeError" in liquidity.etf_nav_tool(md, "SOXL", RTH_NOW)["reason"]
    with pytest.raises(ValueError):
        liquidity.liquidity_tool(md, EXCLUDED, RTH_NOW)
