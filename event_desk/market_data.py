"""Market data service for daily bars, intraday 1-minute bars, and real-time quotes.

Strictly point-in-time aware and permission-aware:
- Daily bars come from the local Massive daily cache (`data/desk/prices/<SYMBOL>.json`).
- Quotes and 1-minute bars come from configured providers (e.g. IBKR Paper Gateway or test fixtures)
  or DeskStore's cached intraday bars.
- When real-time 1m bars or quotes are unavailable or lack permissions, this module explicitly reports
  `available=False` and the reason. It NEVER synthesizes 1m bars or intraday quotes from daily closes.
- Never imports `ib_async` directly; delegates broker calls to injected/provided callbacks.
"""

from __future__ import annotations

import datetime as dt
import logging
import threading
import time
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Callable

from event_desk import calendar, data, data_freshness, kline, release_guard, settings

_TF_MINUTES = {"1m": 1, "5m": 5, "15m": 15, "30m": 30, "1h": 60}


def _timeframe_span(tf: str) -> dt.timedelta:
    """Length of one bar; an unknown timeframe counts as a full day (the cut then errs on the side of hiding)."""
    return dt.timedelta(minutes=_TF_MINUTES.get(tf, 24 * 60))


def last_closed_session(as_of_utc: dt.datetime) -> dt.date:
    """Latest XNYS session whose regular close (early closes included) is at or before as_of_utc."""
    try:
        return calendar.latest_closed_session(as_of_utc, grace_minutes=0)
    except Exception:  # noqa: BLE001 - calendar unavailable: yesterday (New York) is the safe side
        return as_of_utc.astimezone(settings.NY).date() - dt.timedelta(days=1)


def _sanitize_decimal(val: Decimal | None) -> tuple[Decimal | None, bool]:
    """Convert to a finite Decimal or return (None, was_non_finite)."""
    if val is None:
        return None, False
    try:
        d = val if isinstance(val, Decimal) else Decimal(str(val))
    except (InvalidOperation, ValueError, TypeError):
        return None, True
    if not d.is_finite():
        return None, True
    return d, False


def _sanitize_size(val) -> Decimal | None:
    """Finite size > 0 as Decimal (whole numbers without a trailing .0), else None. Never raises."""
    if val is None or isinstance(val, bool):
        return None
    d, _ = _sanitize_decimal(val)
    if d is None or d <= 0:
        return None
    try:
        return Decimal(int(d)) if d == d.to_integral_value() else d
    except (InvalidOperation, ArithmeticError, ValueError, OverflowError):
        return None


@dataclass(frozen=True)
class Quote:
    symbol: str
    bid: Decimal | None
    ask: Decimal | None
    last: Decimal | None
    quote_utc: dt.datetime | None
    source: str
    is_delayed: bool
    available: bool
    unavailable_reason: str = ""
    # Top-of-book sizes in shares (IBKR tick types 0/3). Optional, informational only: a missing or bad size never
    # changes `available` / `unavailable_reason`, which gate orders.
    bid_size: Decimal | None = None
    ask_size: Decimal | None = None
    # Phase 4 item 5: feed freshness, read only by the BUY gate in risk.py. Default UNKNOWN, so a producer that does not
    # set it is never live for a BUY. `is_delayed` / `available` keep their meaning (SELL pricing and exit marks).
    freshness: data_freshness.Freshness = data_freshness.Freshness.UNKNOWN

    def __post_init__(self) -> None:
        if not isinstance(self.freshness, data_freshness.Freshness):  # anything else fails closed
            object.__setattr__(self, "freshness", data_freshness.Freshness.UNKNOWN)
        bid, bid_bad = _sanitize_decimal(self.bid)
        ask, ask_bad = _sanitize_decimal(self.ask)
        last, _ = _sanitize_decimal(self.last)
        if last is not None and last <= 0:
            last = None
        object.__setattr__(self, "bid", bid)
        object.__setattr__(self, "ask", ask)
        object.__setattr__(self, "last", last)
        object.__setattr__(self, "bid_size", _sanitize_size(self.bid_size))
        object.__setattr__(self, "ask_size", _sanitize_size(self.ask_size))

        avail = bool(self.available)
        reason = str(self.unavailable_reason or "")
        if bid_bad or ask_bad or bid is None or ask is None or bid <= 0 or ask <= 0 or ask < bid:
            avail = False
            if not reason:
                if bid_bad or ask_bad:
                    reason = "報價含無效數值 (NaN/Inf)，不允許下單"
                elif bid is not None and ask is not None and ask < bid:
                    reason = f"報價異常 (ask {ask} < bid {bid})，不允許下單"
                else:
                    reason = "無有效買賣報價 (bid/ask 缺失或 <= 0)，不以昨收代替"
        object.__setattr__(self, "available", avail)
        object.__setattr__(self, "unavailable_reason", reason)

    def mid(self) -> Decimal | None:
        try:
            if (
                self.bid is not None
                and self.ask is not None
                and self.bid.is_finite()
                and self.ask.is_finite()
                and self.bid > 0
                and self.ask > 0
            ):
                return (self.bid + self.ask) / Decimal(2)
        except (InvalidOperation, ArithmeticError):
            return None
        return None

    def spread_bps(self) -> Decimal | None:
        try:
            m = self.mid()
            if (
                m is None
                or m <= 0
                or self.bid is None
                or self.ask is None
                or not self.bid.is_finite()
                or not self.ask.is_finite()
            ):
                return None
            return ((self.ask - self.bid) / m) * Decimal(10000)
        except (InvalidOperation, ArithmeticError):
            return None

    def to_dict(self) -> dict:
        sp = self.spread_bps()
        sp_str: str | None = None
        if sp is not None:
            try:
                if sp.is_finite():
                    sp_str = str(sp.quantize(Decimal("0.01")))
            except (InvalidOperation, ArithmeticError):
                sp_str = None
        return {
            "symbol": self.symbol,
            "bid": str(self.bid) if self.bid is not None and self.bid.is_finite() else None,
            "ask": str(self.ask) if self.ask is not None and self.ask.is_finite() else None,
            "last": str(self.last) if self.last is not None and self.last.is_finite() else None,
            "spread_bps": sp_str,
            "quote_utc": self.quote_utc.isoformat(timespec="seconds") if self.quote_utc else None,
            "source": self.source,
            "is_delayed": self.is_delayed,
            "available": self.available,
            "unavailable_reason": self.unavailable_reason,
            "bid_size": str(self.bid_size) if self.bid_size is not None else None,
            "ask_size": str(self.ask_size) if self.ask_size is not None else None,
            "freshness": self.freshness.value,
        }


@dataclass(frozen=True)
class IntradayBarsResult:
    symbol: str
    timeframe: str
    available: bool
    delayed: bool
    source: str
    timezone: str
    updated_utc: str | None
    reason: str
    bars: list[dict]

    def to_dict(self) -> dict:
        return {
            "symbol": self.symbol,
            "timeframe": self.timeframe,
            "available": self.available,
            "delayed": self.delayed,
            "source": self.source,
            "timezone": self.timezone,
            "updated_utc": self.updated_utc,
            "reason": self.reason,
            "bars": self.bars,
        }


_log = logging.getLogger(__name__)
BARS_FAILURE_THRESHOLD = 2
DEFAULT_FALLBACK_COOLDOWN_MINUTES = 15.0


def bars_cooldown_minutes(cfg: dict | None) -> float:
    """[ibkr_bars] fallback_cooldown_minutes (default 15; 0 disables the cooldown)."""
    try:
        v = float(((cfg or {}).get("ibkr_bars") or {}).get("fallback_cooldown_minutes", DEFAULT_FALLBACK_COOLDOWN_MINUTES))
    except (TypeError, ValueError):
        return DEFAULT_FALLBACK_COOLDOWN_MINUTES
    return max(0.0, v)


class MarketDataService:
    def __init__(
        self,
        store=None,
        quote_fetcher: Callable[[str], Quote] | None = None,
        intraday_fetcher: Callable[[str], IntradayBarsResult] | None = None,
        daily_bars_override: dict[str, list[data.Bar]] | None = None,
        timeframe_fetcher: Callable[[str, str], IntradayBarsResult] | None = None,
        fallback_timeframe_fetcher: Callable[[str, str], IntradayBarsResult] | None = None,
        fallback_quote_fetcher: Callable[[str], Quote] | None = None,
        fallback_intraday_fetcher: Callable[[str], IntradayBarsResult] | None = None,
        fallback_cooldown_minutes: float = DEFAULT_FALLBACK_COOLDOWN_MINUTES,
        monotonic: Callable[[], float] = time.monotonic,
    ):
        self.store = store
        self.quote_fetcher = quote_fetcher
        self.intraday_fetcher = intraday_fetcher
        self.daily_bars_override = daily_bars_override
        self.timeframe_fetcher = timeframe_fetcher
        self.fallback_timeframe_fetcher = fallback_timeframe_fetcher
        self.fallback_quote_fetcher = fallback_quote_fetcher
        self.fallback_intraday_fetcher = fallback_intraday_fetcher
        # Shared by the intraday and timeframe primary (IBKR) bar fetchers: after BARS_FAILURE_THRESHOLD failures
        # in a row the primary is skipped for the cooldown and the fallback is called directly.
        self.fallback_cooldown_minutes = max(0.0, float(fallback_cooldown_minutes))
        self._monotonic = monotonic
        self._bars_lock = threading.Lock()
        self._bars_failures = 0
        self._bars_cooldown_until: float | None = None
        self._bars_after_cooldown = False

    def _skip_primary_bars(self, has_fallback: bool) -> bool:
        if not has_fallback or self.fallback_cooldown_minutes <= 0:
            return False
        with self._bars_lock:
            until = self._bars_cooldown_until
            if until is None:
                return False
            if self._monotonic() < until:
                return True
            # Cooldown over: probe the primary again; a single further failure starts a new cooldown.
            self._bars_cooldown_until = None
            self._bars_failures = BARS_FAILURE_THRESHOLD - 1
            self._bars_after_cooldown = True
            return False

    def _record_primary_bars(self, ok: bool, reason: str = "") -> None:
        if self.fallback_cooldown_minutes <= 0:
            return
        msg = None
        with self._bars_lock:
            if ok:
                self._bars_failures = 0
                if self._bars_after_cooldown:
                    self._bars_after_cooldown = False
                    msg = (logging.INFO, "IBKR historical bars succeeded again after cooldown; primary source restored")
            else:
                self._bars_failures += 1
                if self._bars_failures >= BARS_FAILURE_THRESHOLD and self._bars_cooldown_until is None:
                    self._bars_cooldown_until = self._monotonic() + self.fallback_cooldown_minutes * 60.0
                    msg = (
                        logging.WARNING,
                        f"IBKR historical bars failed {self._bars_failures} times in a row ({reason}); "
                        f"using the fallback source for {self.fallback_cooldown_minutes:g} min",
                    )
        if msg:
            _log.log(msg[0], msg[1])

    def get_daily_bars(
        self,
        symbol: str,
        as_of_date: dt.date | None = None,
        limit: int | None = None,
        *,
        as_of_utc: dt.datetime | None = None,
    ) -> list[data.Bar]:
        """Daily bars up to as_of_date. With as_of_utc, a session's bar is kept only once that session has closed
        (replay: no same-day close before 16:00 New York, or before the early close)."""
        sym = release_guard.assert_allowed(symbol, context="market_data.get_daily_bars")
        if self.daily_bars_override is not None:
            bars = list(self.daily_bars_override.get(sym, []))
        else:
            bars = data.load(sym)
        if as_of_date is not None:
            bars = [b for b in bars if b.d <= as_of_date]
        if as_of_utc is not None:
            closed = last_closed_session(as_of_utc)
            bars = [b for b in bars if b.d <= closed]
        if limit is not None and limit > 0:
            bars = bars[-limit:]
        return bars

    def get_kline_analysis(self, symbol: str, as_of_date: dt.date | None = None) -> dict | None:
        bars = self.get_daily_bars(symbol, as_of_date=as_of_date)
        return kline.analyze(bars)

    def get_quote(self, symbol: str, now_utc: dt.datetime, is_replay: bool = False) -> Quote:
        sym = release_guard.assert_allowed(symbol, context="market_data.get_quote")
        if is_replay:
            return Quote(
                symbol=sym,
                bid=None,
                ask=None,
                last=None,
                quote_utc=None,
                source="replay",
                is_delayed=True,
                available=False,
                unavailable_reason="歷史回放模式不使用即時報價",
            )
        primary: Quote | None = None
        if self.quote_fetcher is not None:
            try:
                primary = self.quote_fetcher(sym)
                if primary.available:
                    return primary
            except Exception as exc:
                primary = Quote(
                    symbol=sym,
                    bid=None,
                    ask=None,
                    last=None,
                    quote_utc=None,
                    source="ibkr_paper",
                    is_delayed=True,
                    available=False,
                    unavailable_reason=f"即時報價取得失敗 ({type(exc).__name__}: {exc})；不以昨收代替",
                )

        if self.fallback_quote_fetcher is not None:
            try:
                fb = self.fallback_quote_fetcher(sym)
                if fb.available or primary is None:
                    return fb
                if fb.unavailable_reason:
                    return Quote(
                        symbol=sym,
                        bid=fb.bid,
                        ask=fb.ask,
                        last=fb.last,
                        quote_utc=fb.quote_utc,
                        source=primary.source,
                        is_delayed=primary.is_delayed,
                        available=False,
                        unavailable_reason=f"{primary.unavailable_reason}；備援：{fb.unavailable_reason}",
                    )
            except Exception as exc:
                if primary is None:
                    return Quote(
                        symbol=sym,
                        bid=None,
                        ask=None,
                        last=None,
                        quote_utc=None,
                        source="fallback",
                        is_delayed=True,
                        available=False,
                        unavailable_reason=f"備援報價取得失敗 ({type(exc).__name__}: {exc})；不以昨收代替",
                    )

        if primary is not None:
            return primary
        return Quote(
            symbol=sym,
            bid=None,
            ask=None,
            last=None,
            quote_utc=None,
            source="unavailable",
            is_delayed=True,
            available=False,
            unavailable_reason="尚未設定即時報價來源（需具行情權限之 IBKR Gateway 連線）；不以昨收代替",
        )

    def _fetch_intraday_1m(self, sym: str, now_utc: dt.datetime) -> IntradayBarsResult | None:
        res: IntradayBarsResult | None = None
        if self.intraday_fetcher is not None and not self._skip_primary_bars(self.fallback_intraday_fetcher is not None):
            try:
                res = self.intraday_fetcher(sym)
                self._record_primary_bars(bool(res.available), str(res.reason or "unavailable"))
            except Exception as exc:
                self._record_primary_bars(False, f"{type(exc).__name__}")
                res = IntradayBarsResult(
                    symbol=sym,
                    timeframe="1m",
                    available=False,
                    delayed=True,
                    source="ibkr_paper",
                    timezone="America/New_York",
                    updated_utc=now_utc.isoformat(timespec="seconds"),
                    reason=f"盤中 1 分 K 取得失敗 ({type(exc).__name__}: {exc})；保留日 K，不以日線合成盤中行情",
                    bars=[],
                )
        if (res is None or not res.available) and self.fallback_intraday_fetcher is not None:
            try:
                fb = self.fallback_intraday_fetcher(sym)
                if fb.available or res is None:
                    res = fb
            except Exception:
                pass
        return res

    def get_intraday_bars(
        self,
        symbol: str,
        now_utc: dt.datetime,
        limit: int = 120,
        as_of_utc: dt.datetime | None = None,
        refresh: bool = False,
    ) -> IntradayBarsResult:
        sym = release_guard.assert_allowed(symbol, context="market_data.get_intraday_bars")
        if refresh and (self.intraday_fetcher is not None or self.fallback_intraday_fetcher is not None):
            res = self._fetch_intraday_1m(sym, now_utc)
            if res is not None:
                if self.store is not None:
                    self.store.set_market_data_status(
                        sym,
                        "1m",
                        res.available,
                        res.delayed,
                        res.source,
                        res.reason,
                        now_utc,
                    )
                    if res.available and res.bars:
                        self.store.upsert_intraday_bars(sym, res.bars, res.source, res.delayed, now_utc)
                if not res.available:
                    return res

        if self.store is not None:
            cached = self.store.get_intraday_bars(sym, as_of_utc=as_of_utc or now_utc, limit=limit)
            status = self.store.get_market_data_status(sym)
            if cached:
                return IntradayBarsResult(
                    symbol=sym,
                    timeframe="1m",
                    available=True,
                    delayed=bool(cached[-1]["delayed"]),
                    source=str(cached[-1]["source"]),
                    timezone="America/New_York",
                    updated_utc=cached[-1]["updated_utc"],
                    reason="" if not cached[-1]["delayed"] else "盤中資料為延遲行情，不允許用於盤中自動送單",
                    bars=cached,
                )
            if status and not status["available"]:
                return IntradayBarsResult(
                    symbol=sym,
                    timeframe="1m",
                    available=False,
                    delayed=status["delayed"],
                    source=status["source"],
                    timezone="America/New_York",
                    updated_utc=status["updated_utc"],
                    reason=status["reason"] or "無即時 1 分 K 權限或資料不可用",
                    bars=[],
                )

        if (self.intraday_fetcher is not None or self.fallback_intraday_fetcher is not None) and not refresh:
            res = self._fetch_intraday_1m(sym, now_utc)
            if res is not None:
                if self.store is not None:
                    self.store.set_market_data_status(
                        sym, "1m", res.available, res.delayed, res.source, res.reason, now_utc
                    )
                    if res.available and res.bars:
                        self.store.upsert_intraday_bars(sym, res.bars, res.source, res.delayed, now_utc)
                return res

        return IntradayBarsResult(
            symbol=sym,
            timeframe="1m",
            available=False,
            delayed=True,
            source="unavailable",
            timezone="America/New_York",
            updated_utc=now_utc.isoformat(timespec="seconds"),
            reason="無即時 1 分 K 權限或 IBKR Gateway 未連線；保留日 K，不以日線合成盤中行情",
            bars=[],
        )

    def get_timeframe_bars(
        self,
        symbol: str,
        timeframe: str,
        now_utc: dt.datetime,
        *,
        limit: int = 160,
        as_of_utc: dt.datetime | None = None,
        refresh: bool = False,
        is_replay: bool = False,
    ) -> IntradayBarsResult:
        """Load 1m, 5m, or 1h bars with PIT replay isolation and TTL caching."""
        sym = release_guard.assert_allowed(symbol, context="market_data.get_timeframe_bars")
        tf = timeframe.lower()
        if tf == "1m" and not is_replay:
            return self.get_intraday_bars(sym, now_utc, limit=limit, as_of_utc=as_of_utc, refresh=refresh)

        cutoff = as_of_utc or now_utc
        cutoff_s = cutoff.astimezone(dt.timezone.utc).isoformat(timespec="seconds")
        ttl_s = 300 if tf == "5m" else 1800

        if is_replay:
            # Cache only, never a fetcher; and only bars that had closed by the cutoff (bar_utc + timeframe <= cutoff):
            # the bar forming at the as-of time carries prices from after it.
            closed_cutoff = cutoff - _timeframe_span(tf)
            cached = []
            if self.store is not None:
                if tf == "1m":
                    cached = self.store.get_intraday_bars(sym, as_of_utc=closed_cutoff, limit=limit)
                else:
                    cached = self.store.get_mtf_bars(sym, tf, as_of_utc=closed_cutoff, limit=limit)
            if cached:
                # A bar's updated_utc is when it was fetched (after the as-of time for bars filled after an outage):
                # not shown in replay; the result is stamped with the cutoff instead.
                return IntradayBarsResult(
                    symbol=sym,
                    timeframe=tf,
                    available=True,
                    delayed=bool(cached[-1]["delayed"]),
                    source=str(cached[-1]["source"]),
                    timezone="America/New_York",
                    updated_utc=cutoff_s,
                    reason="",
                    bars=[{**b, "updated_utc": None} for b in cached],
                )
            return IntradayBarsResult(
                symbol=sym,
                timeframe=tf,
                available=False,
                delayed=True,
                source="replay",
                timezone="America/New_York",
                updated_utc=cutoff_s,
                reason="歷史回放模式無此時點以前的分 K 快取",
                bars=[],
            )

        cached = []
        if self.store is not None:
            cached = self.store.get_mtf_bars(sym, tf, as_of_utc=cutoff, limit=limit)

        if cached and not refresh:
            try:
                age_s = (now_utc - settings.parse_utc(cached[-1]["updated_utc"])).total_seconds()
            except Exception:
                age_s = ttl_s + 1
            if age_s <= ttl_s:
                return IntradayBarsResult(
                    symbol=sym,
                    timeframe=tf,
                    available=True,
                    delayed=bool(cached[-1]["delayed"]),
                    source=str(cached[-1]["source"]),
                    timezone="America/New_York",
                    updated_utc=cached[-1]["updated_utc"],
                    reason="",
                    bars=cached,
                )

        res: IntradayBarsResult | None = None
        if self.timeframe_fetcher is not None and not self._skip_primary_bars(self.fallback_timeframe_fetcher is not None):
            try:
                res = self.timeframe_fetcher(sym, tf)
                self._record_primary_bars(bool(res.available), str(res.reason or "unavailable"))
            except Exception as exc:
                self._record_primary_bars(False, f"{type(exc).__name__}")
                res = IntradayBarsResult(sym, tf, False, True, "ibkr_paper", "America/New_York", cutoff_s, str(exc), [])
        if (res is None or not res.available) and self.fallback_timeframe_fetcher is not None:
            try:
                fb = self.fallback_timeframe_fetcher(sym, tf)
                if fb.available or res is None:
                    res = fb
            except Exception as exc:
                if res is None:
                    res = IntradayBarsResult(sym, tf, False, True, "yfinance_intraday", "America/New_York", cutoff_s, str(exc), [])

        if res is not None and res.available and res.bars:
            if self.store is not None:
                self.store.upsert_mtf_bars(sym, tf, res.bars, res.source, res.delayed, now_utc)
                sliced = self.store.get_mtf_bars(sym, tf, as_of_utc=cutoff, limit=limit)
            else:
                sliced = [b for b in res.bars if str(b["bar_utc"]) <= cutoff_s][-limit:]
            return IntradayBarsResult(
                symbol=sym,
                timeframe=tf,
                available=bool(sliced),
                delayed=res.delayed,
                source=res.source,
                timezone=res.timezone,
                updated_utc=res.updated_utc or cutoff_s,
                reason=res.reason,
                bars=sliced,
            )

        if cached:
            return IntradayBarsResult(
                symbol=sym,
                timeframe=tf,
                available=True,
                delayed=bool(cached[-1]["delayed"]),
                source=str(cached[-1]["source"]),
                timezone="America/New_York",
                updated_utc=cached[-1]["updated_utc"],
                reason=(res.reason if res else ""),
                bars=cached,
            )

        if res is not None:
            return res

        return IntradayBarsResult(
            symbol=sym,
            timeframe=tf,
            available=False,
            delayed=True,
            source="unavailable",
            timezone="America/New_York",
            updated_utc=cutoff_s,
            reason=f"尚未設定 {tf} K 線資料來源",
            bars=[],
        )


class ReplayMarketData:
    """A MarketDataService pinned at one as-of time, for replay research (historical replay and downtime backfill).

    Every read made through it is cut at as_of_utc, so helpers that take only a date (analytics, analogs,
    market_intel, liquidity, portfolio_risk) cannot see a later price: daily bars only of sessions closed by
    as_of_utc, intraday bars only from the cache and only once closed, no live quote, and no fetcher (each
    `*_fetcher` attribute reads as None). Other attributes, e.g. `store` and `daily_bars_override`, pass through.
    """

    def __init__(self, inner: MarketDataService, as_of_utc: dt.datetime):
        if isinstance(inner, ReplayMarketData):
            as_of_utc = min(as_of_utc, inner.as_of_utc)
            inner = inner._inner
        self._inner = inner
        self.as_of_utc = as_of_utc

    def __getattr__(self, name: str):
        if name.startswith("__") or name == "_inner":  # copy/pickle probes before __init__: no recursion
            raise AttributeError(name)
        if name.endswith("_fetcher"):
            return None
        return getattr(self._inner, name)

    def _cut(self, as_of_utc: dt.datetime | None) -> dt.datetime:
        return self.as_of_utc if as_of_utc is None else min(as_of_utc, self.as_of_utc)

    def get_daily_bars(
        self,
        symbol: str,
        as_of_date: dt.date | None = None,
        limit: int | None = None,
        *,
        as_of_utc: dt.datetime | None = None,
    ) -> list[data.Bar]:
        return self._inner.get_daily_bars(symbol, as_of_date=as_of_date, limit=limit, as_of_utc=self._cut(as_of_utc))

    def get_kline_analysis(self, symbol: str, as_of_date: dt.date | None = None) -> dict | None:
        return kline.analyze(self.get_daily_bars(symbol, as_of_date=as_of_date))

    def get_quote(self, symbol: str, now_utc: dt.datetime, is_replay: bool = True) -> Quote:
        return self._inner.get_quote(symbol, self._cut(now_utc), is_replay=True)

    def get_intraday_bars(
        self,
        symbol: str,
        now_utc: dt.datetime,
        limit: int = 120,
        as_of_utc: dt.datetime | None = None,
        refresh: bool = False,
    ) -> IntradayBarsResult:
        return self.get_timeframe_bars(symbol, "1m", now_utc, limit=limit, as_of_utc=as_of_utc)

    def get_timeframe_bars(
        self,
        symbol: str,
        timeframe: str,
        now_utc: dt.datetime,
        *,
        limit: int = 160,
        as_of_utc: dt.datetime | None = None,
        refresh: bool = False,
        is_replay: bool = True,
    ) -> IntradayBarsResult:
        cut = self._cut(as_of_utc)
        return self._inner.get_timeframe_bars(symbol, timeframe, cut, limit=limit, as_of_utc=cut, is_replay=True)


def replay_view(market_data: MarketDataService | ReplayMarketData, as_of_utc: dt.datetime) -> ReplayMarketData:
    """`market_data` as seen by a replay research run at as_of_utc (see ReplayMarketData)."""
    return ReplayMarketData(market_data, as_of_utc)
