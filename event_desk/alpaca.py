"""Alpaca Market Data (IEX) read-only fallback for live quotes and intraday bars.

Provides free real-time IEX bid/ask quotes and 1m/5m/1h bars when IBKR Paper
lacks a paid US Equity market data subscription. Strictly read-only market data;
uses real exchange quote timestamps so risk engine staleness checks remain enforced.
"""

from __future__ import annotations

import datetime as dt
import json
import math
import urllib.error
import urllib.parse
import urllib.request
from decimal import Decimal

from event_desk import data_freshness, release_guard, settings
from event_desk.market_data import IntradayBarsResult, Quote

DATA_BASE_URL = "https://data.alpaca.markets/v2/stocks"
_TF_MAP = {"1m": "1Min", "5m": "5Min", "1h": "1Hour"}
_LOOKBACK_DAYS = {"1m": 5, "5m": 14, "1h": 45}


def _scrub(text: str, key_id: str, secret_key: str) -> str:
    out = str(text or "")
    for secret in (key_id, secret_key):
        if secret and secret in out:
            out = out.replace(secret, "[REDACTED]")
    return out


def _headers(key_id: str, secret_key: str) -> dict[str, str]:
    return {
        "APCA-API-KEY-ID": key_id,
        "APCA-API-SECRET-KEY": secret_key,
        "Accept": "application/json",
        "User-Agent": "DeskMarketData/1.0",
    }


def _to_dec(val) -> Decimal | None:
    if val is None or val == "" or isinstance(val, bool):
        return None
    if isinstance(val, float) and not math.isfinite(val):
        return None
    try:
        d = Decimal(str(val))
    except Exception:
        return None
    if not d.is_finite():
        return None
    return d


def fetch_quote(
    symbol: str,
    *,
    feed: str = "iex",
    key_id: str | None = None,
    secret_key: str | None = None,
    opener=urllib.request.urlopen,
) -> Quote:
    """Fetch a live two-sided quote from Alpaca Markets Data v2 snapshot endpoint."""
    sym = release_guard.assert_allowed(symbol, context="alpaca.fetch_quote")
    src = f"alpaca_{feed}"
    k_id = (key_id if key_id is not None else settings.alpaca_key()).strip()
    k_sec = (secret_key if secret_key is not None else settings.alpaca_secret()).strip()
    if not k_id or not k_sec:
        return Quote(
            symbol=sym,
            bid=None,
            ask=None,
            last=None,
            quote_utc=None,
            source=src,
            is_delayed=True,
            available=False,
            unavailable_reason="尚未設定 Alpaca API Key (APCA_API_KEY_ID / APCA_API_SECRET_KEY)",
        )

    url = f"{DATA_BASE_URL}/{urllib.parse.quote(sym)}/snapshot?feed={urllib.parse.quote(feed)}"
    req = urllib.request.Request(url, headers=_headers(k_id, k_sec))
    try:
        with opener(req, timeout=8) as r:
            body = json.loads(r.read(200_000).decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return Quote(
            symbol=sym,
            bid=None,
            ask=None,
            last=None,
            quote_utc=None,
            source=src,
            is_delayed=True,
            available=False,
            unavailable_reason=_scrub(f"Alpaca 報價 HTTP {exc.code}：{exc.reason}", k_id, k_sec),
        )
    except Exception as exc:
        return Quote(
            symbol=sym,
            bid=None,
            ask=None,
            last=None,
            quote_utc=None,
            source=src,
            is_delayed=True,
            available=False,
            unavailable_reason=_scrub(f"Alpaca 報價失敗 ({type(exc).__name__}: {exc})", k_id, k_sec),
        )

    lq = body.get("latestQuote") or {}
    lt = body.get("latestTrade") or {}
    bid = _to_dec(lq.get("bp"))
    ask = _to_dec(lq.get("ap"))
    last = _to_dec(lt.get("p"))
    q_ts_raw = lq.get("t")

    if bid is None or ask is None or bid <= 0 or ask <= 0 or ask < bid or not q_ts_raw:
        return Quote(
            symbol=sym,
            bid=bid,
            ask=ask,
            last=last,
            quote_utc=settings.parse_utc(q_ts_raw) if q_ts_raw else None,
            source=src,
            is_delayed=False,
            available=False,
            unavailable_reason="Alpaca IEX 雙邊掛單不完整（bid/ask 為 0），不以單邊價下單",
        )

    try:
        quote_utc = settings.parse_utc(str(q_ts_raw))
    except Exception:
        return Quote(
            symbol=sym,
            bid=None,
            ask=None,
            last=last,
            quote_utc=None,
            source=src,
            is_delayed=False,
            available=False,
            unavailable_reason="Alpaca 報價時間戳格式無效",
        )

    return Quote(
        symbol=sym,
        bid=bid,
        ask=ask,
        last=last,
        quote_utc=quote_utc,
        source=src,
        is_delayed=False,
        available=True,
        unavailable_reason="",
        freshness=data_freshness.Freshness.LIVE,  # success only: exchange timestamp, still age-checked in risk.py
    )


def fetch_bars(
    symbol: str,
    timeframe: str,
    *,
    limit: int = 160,
    feed: str = "iex",
    key_id: str | None = None,
    secret_key: str | None = None,
    opener=urllib.request.urlopen,
) -> IntradayBarsResult:
    """Fetch 1m, 5m, or 1h bars from Alpaca Markets Data v2 bars endpoint."""
    sym = release_guard.assert_allowed(symbol, context="alpaca.fetch_bars")
    tf = timeframe.lower()
    src = f"alpaca_{feed}"
    now_utc = settings.utcnow()
    now_iso = now_utc.isoformat(timespec="seconds")

    alpaca_tf = _TF_MAP.get(tf)
    if not alpaca_tf:
        return IntradayBarsResult(sym, tf, False, True, src, "America/New_York", now_iso, f"不支援的週期 {tf}", [])

    k_id = (key_id if key_id is not None else settings.alpaca_key()).strip()
    k_sec = (secret_key if secret_key is not None else settings.alpaca_secret()).strip()
    if not k_id or not k_sec:
        return IntradayBarsResult(
            sym, tf, False, True, src, "America/New_York", now_iso,
            "尚未設定 Alpaca API Key (APCA_API_KEY_ID / APCA_API_SECRET_KEY)", [],
        )

    start_utc = now_utc - dt.timedelta(days=_LOOKBACK_DAYS.get(tf, 7))
    params = urllib.parse.urlencode(
        {
            "timeframe": alpaca_tf,
            "limit": str(max(1, min(1000, int(limit)))),
            "feed": feed,
            "sort": "desc",
            "start": start_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
    )
    url = f"{DATA_BASE_URL}/{urllib.parse.quote(sym)}/bars?{params}"
    req = urllib.request.Request(url, headers=_headers(k_id, k_sec))
    try:
        with opener(req, timeout=12) as r:
            body = json.loads(r.read(600_000).decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return IntradayBarsResult(
            sym, tf, False, True, src, "America/New_York", now_iso,
            _scrub(f"Alpaca K 線 HTTP {exc.code}：{exc.reason}", k_id, k_sec), [],
        )
    except Exception as exc:
        return IntradayBarsResult(
            sym, tf, False, True, src, "America/New_York", now_iso,
            _scrub(f"Alpaca K 線失敗 ({type(exc).__name__}: {exc})", k_id, k_sec), [],
        )

    raw_bars = list(body.get("bars") or [])
    raw_bars.reverse()
    bars: list[dict] = []
    for b in raw_bars:
        ts_raw = b.get("t")
        if not ts_raw:
            continue
        try:
            bar_dt = settings.parse_utc(str(ts_raw))
        except Exception:
            continue
        bars.append(
            {
                "bar_utc": bar_dt.astimezone(dt.timezone.utc).isoformat(timespec="seconds"),
                "open": str(b.get("o")),
                "high": str(b.get("h")),
                "low": str(b.get("l")),
                "close": str(b.get("c")),
                "volume": str(b.get("v", 0)),
            }
        )

    if not bars:
        return IntradayBarsResult(sym, tf, False, True, src, "America/New_York", now_iso, f"Alpaca {feed} 無 {tf} K 線資料", [])

    return IntradayBarsResult(
        symbol=sym,
        timeframe=tf,
        available=True,
        delayed=False,
        source=src,
        timezone="America/New_York",
        updated_utc=bars[-1]["bar_utc"],
        reason="",
        bars=bars,
    )


def make_fallbacks(cfg: dict, *, yf_fallback=None) -> tuple:
    """Return (fallback_quote_fetcher, fallback_intraday_fetcher, fallback_timeframe_fetcher) for MarketDataService."""
    icfg = cfg.get("intraday", {})
    if str(icfg.get("quote_fallback") or "").lower() == "alpaca_iex" and settings.alpaca_configured():
        feed = str(icfg.get("alpaca_feed") or "iex")

        def _q(sym: str) -> Quote:
            return fetch_quote(sym, feed=feed)

        def _i(sym: str) -> IntradayBarsResult:
            return fetch_bars(sym, "1m", feed=feed)

        def _tf(sym: str, tf: str) -> IntradayBarsResult:
            res = fetch_bars(sym, tf, feed=feed)
            if res.available or yf_fallback is None:
                return res
            return yf_fallback(sym, tf)

        return _q, _i, _tf
    return None, None, yf_fallback
