"""Liquidity / execution-cost view (broker quote + local daily bars) and ETF NAV premium, for the research prompt.

Pure, offline functions: no network, no broker connection, no order path. `liquidity_profile` reads a
`Quote.to_dict()` plus daily bars; `nav_premium` / `etf_nav_report` read the dict returned by
`ibkr.PaperExecutor.fetch_etf_nav`. `liquidity_tool` / `etf_nav_tool` are thin wrappers over `MarketDataService`
for the agent's tool dispatch. Outputs are compact dicts rounded to 2 dp; missing data gives `available: False`
with a reason (or None fields), never an exception. Arithmetic stays in Decimal; timestamps are UTC.
"""

from __future__ import annotations

import datetime as dt
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from event_desk import calendar, release_guard, sessions

ADV_DAYS = 20
LARGE_VS_ADV_PCT = Decimal("1")  # proposed notional above 1% of ADV20 $ -> LARGE_VS_ADV
FLAT_PREMIUM_BPS = Decimal("0.5")  # |premium| below this is "flat"
SUMMARY_MAX = 200
_SESSION_MAP = {"RTH": "RTH", "PRE_MARKET": "PRE", "AFTER_HOURS": "POST", "CLOSED": "CLOSED"}
_CENT = Decimal("0.01")
_BPS = Decimal(10000)


def _dec(val) -> Decimal | None:
    """Finite Decimal or None (bool, NaN, Inf and garbage give None)."""
    if val is None or isinstance(val, bool):
        return None
    try:
        d = val if isinstance(val, Decimal) else Decimal(str(val).strip())
    except (InvalidOperation, ValueError, TypeError):
        return None
    return d if d.is_finite() else None


def _pos(val) -> Decimal | None:
    d = _dec(val)
    return d if d is not None and d > 0 else None


def _q(val: Decimal | None, exp: Decimal) -> Decimal | None:
    """Quantize, or None when the value is out of the Decimal context's range (fail soft on absurd inputs)."""
    if val is None:
        return None
    try:
        return val.quantize(exp, rounding=ROUND_HALF_UP)
    except (InvalidOperation, ArithmeticError, ValueError):
        return None


def _r2(val: Decimal | None) -> float | None:
    d = _q(val, _CENT)
    return None if d is None else float(d)


def _whole(val: Decimal | None) -> int | None:
    d = _q(val, Decimal(1))
    return None if d is None else int(d)


def _utc(now_utc: dt.datetime) -> dt.datetime:
    if now_utc.tzinfo is None:
        return now_utc.replace(tzinfo=dt.timezone.utc)
    return now_utc.astimezone(dt.timezone.utc)


def _parse_utc(val) -> dt.datetime | None:
    if isinstance(val, dt.datetime):
        return _utc(val)
    if not val:
        return None
    try:
        return _utc(dt.datetime.fromisoformat(str(val).replace("Z", "+00:00")))
    except ValueError:
        return None


def _minutes(later: dt.datetime, earlier: dt.datetime) -> float:
    return round((later - earlier).total_seconds() / 60.0, 1)


def session_view(now_utc: dt.datetime) -> dict:
    """PRE / RTH / POST / CLOSED in America/New_York, from calendar.session_info (XNYS holidays, early closes, DST).

    RTH -> minutes_to_close (to today's actual close); otherwise -> minutes_to_open (to the next RTH open).
    """
    now = _utc(now_utc)
    try:
        info = calendar.session_info(now)
    except Exception as exc:  # calendar range / library problem: fail soft
        return {"session": "UNKNOWN", "minutes_to_close": None, "minutes_to_open": None, "early_close": False, "session_note": type(exc).__name__}
    sess = _SESSION_MAP.get(str(info.get("session")), "UNKNOWN")
    out = {"session": sess, "minutes_to_close": None, "minutes_to_open": None, "early_close": bool(info.get("is_early_close"))}
    close_utc = _parse_utc(info.get("rth_close_utc"))
    next_open = _parse_utc(info.get("next_rth_open_utc"))
    if sess == "RTH" and close_utc is not None and now < close_utc:
        out["minutes_to_close"] = _minutes(close_utc, now)
    elif sess != "RTH" and next_open is not None and now < next_open:
        out["minutes_to_open"] = _minutes(next_open, now)
    return out


def _bar_fields(bar) -> tuple[dt.date | None, Decimal | None, Decimal | None]:
    if isinstance(bar, dict):
        d = bar.get("d", bar.get("date"))
        c = bar.get("c", bar.get("close"))
        v = bar.get("v", bar.get("volume"))
    else:
        d, c, v = getattr(bar, "d", None), getattr(bar, "c", None), getattr(bar, "v", None)
    if isinstance(d, dt.datetime):
        d = d.date()
    elif isinstance(d, str):
        try:
            d = dt.date.fromisoformat(d[:10])
        except ValueError:
            d = None
    elif not isinstance(d, dt.date):
        d = None
    return d, _pos(c), _pos(v)


def _last_closed_session(now: dt.datetime) -> dt.date:
    try:
        return calendar.latest_closed_session(now, grace_minutes=0)
    except Exception:
        return now.astimezone(calendar.NY).date() - dt.timedelta(days=1)


def _rth_adv_keys(daily_bars, cutoff: dt.date, volume_basis) -> dict:
    if volume_basis is None:  # nothing new is emitted unless the caller declares a basis (keeps the output identical to before)
        return {}
    try:
        r = sessions.adv20_rth_usd(daily_bars or [], volume_basis=volume_basis, as_of_date=cutoff)
    except Exception:  # advisory only: never break the legacy view
        return {"adv_basis": "unknown", "adv20_rth_usd": None, "adv20_rth_status": "error"}
    return {
        "adv_basis": "rth" if r.available else "unknown",
        "adv20_rth_usd": None if r.adv20_rth_usd is None else str(r.adv20_rth_usd.quantize(Decimal(1), rounding=ROUND_HALF_UP)),
        "adv20_rth_status": r.reason.value,
    }


def adv_view(daily_bars, now_utc: dt.datetime, days: int = ADV_DAYS, *, volume_basis=None) -> dict:
    """Average daily volume over the last `days` complete sessions at now_utc.

    A bar counts only once its session has closed (so a bar dated today is excluded during the session; in replay the
    cache can hold today's full-day volume). adv_usd is the mean of close * volume per day, not ADV shares * price.

    Additive, advisory keys, emitted ONLY when `volume_basis` is passed: adv_basis ("rth" or "unknown"), adv20_rth_usd (digits
    string or None) and adv20_rth_status (one lower-case word without underscore, so llm.known_ids ignores it), from
    sessions.adv20_rth_usd. The legacy keys and flags are unchanged; without `volume_basis` the output is identical to before.
    """
    now = _utc(now_utc)
    cutoff = _last_closed_session(now)
    by_date: dict[dt.date, tuple[Decimal, Decimal]] = {}
    for b in daily_bars or []:
        d, c, v = _bar_fields(b)
        if d is None or c is None or v is None or d > cutoff:
            continue
        by_date[d] = (c, v)
    dates = sorted(by_date)[-max(1, int(days)) :]
    extra = _rth_adv_keys(daily_bars, cutoff, volume_basis)
    if not dates:
        return {"adv20_shares": None, "adv20_usd": None, "adv_days": 0, "adv_last_date": None, **extra}
    n = Decimal(len(dates))
    shares = sum((by_date[d][1] for d in dates), Decimal(0)) / n
    usd = sum((by_date[d][0] * by_date[d][1] for d in dates), Decimal(0)) / n
    return {
        "adv20_shares": _whole(shares),
        "adv20_usd": _whole(usd),
        "adv_days": len(dates),
        "adv_last_date": dates[-1].isoformat(),
        "_adv_usd": usd,
        **extra,
    }


def liquidity_profile(
    quote: dict,
    daily_bars: list,
    now_utc: dt.datetime,
    proposed_notional: float | None = None,
    max_spread_bps: float = 50,
    *,
    volume_basis=None,
) -> dict:
    """Execution-cost view for one symbol: spread, touch size, ADV20, order size vs both, session and flags.

    `quote` is `Quote.to_dict()` (a Quote is accepted too). Touch $ = price * size per side; THIN_TOUCH and x_touch
    use the SMALLER side (no side argument: conservative for entries and exits alike). Flags: WIDE_SPREAD
    (spread_bps > max_spread_bps), THIN_TOUCH (notional > touch $), LARGE_VS_ADV (notional > 1% of ADV20 $),
    NO_LIVE_QUOTE (quote unavailable, delayed or without a valid bid/ask), NO_ADV (no complete daily bars).
    """
    now = _utc(now_utc)
    q = quote.to_dict() if hasattr(quote, "to_dict") else dict(quote or {})
    sym = str(q.get("symbol") or "").upper()
    if release_guard.is_excluded(sym):
        return {"symbol": "", "available": False, "flags": [], "reason": "excluded symbol (release-day guard)"}

    bid, ask = _pos(q.get("bid")), _pos(q.get("ask"))
    book = bid is not None and ask is not None and ask >= bid
    mid = (bid + ask) / 2 if book else None
    spread = (ask - bid) / mid * _BPS if book else None
    live = book and bool(q.get("available")) and not bool(q.get("is_delayed"))
    bid_sz, ask_sz = _pos(q.get("bid_size")), _pos(q.get("ask_size"))
    bid_usd = bid * bid_sz if book and bid_sz is not None else None
    ask_usd = ask * ask_sz if book and ask_sz is not None else None
    sides = [x for x in (bid_usd, ask_usd) if x is not None]
    touch = min(sides) if sides else None
    q_time = _parse_utc(q.get("quote_utc"))

    adv = adv_view(daily_bars, now, volume_basis=volume_basis)
    adv_usd = adv.pop("_adv_usd", None)
    notional = _pos(proposed_notional)
    pct_adv = notional / adv_usd * 100 if notional is not None and adv_usd else None
    x_touch = notional / touch if notional is not None and touch else None
    max_sp = _dec(max_spread_bps)
    if max_sp is None:
        max_sp = Decimal(50)

    flags: list[str] = []
    if not live:
        flags.append("NO_LIVE_QUOTE")
    if spread is not None and spread > max_sp:
        flags.append("WIDE_SPREAD")
    if notional is not None and touch is not None and notional > touch:
        flags.append("THIN_TOUCH")
    if pct_adv is not None and pct_adv > LARGE_VS_ADV_PCT:
        flags.append("LARGE_VS_ADV")
    if adv_usd is None:
        flags.append("NO_ADV")

    out = {
        "symbol": sym,
        "available": bool(book or adv_usd is not None),
        **session_view(now),
        "quote_live": live,
        "quote_age_s": _r2(Decimal(str((now - q_time).total_seconds()))) if q_time is not None else None,
        "bid": _r2(bid) if book else None,
        "ask": _r2(ask) if book else None,
        "mid": _r2(mid),
        "spread_bps": _r2(spread),
        "bid_size": _whole(bid_sz) if book else None,
        "ask_size": _whole(ask_sz) if book else None,
        "bid_usd": _whole(bid_usd),
        "ask_usd": _whole(ask_usd),
        **adv,
        "proposed_notional": _r2(notional),
        "pct_of_adv": _r2(pct_adv),
        "x_touch": _r2(x_touch),
        "max_spread_bps": _r2(max_sp),
        "flags": flags,
    }
    if not out["available"]:
        out["reason"] = str(q.get("unavailable_reason") or "無有效買賣報價且無完整日線，無法評估流動性")
    elif not live and q.get("unavailable_reason"):
        out["quote_note"] = str(q.get("unavailable_reason"))[:120]
    return out


def _usd(val) -> str:
    d = _dec(val)
    if d is None:
        return "n/a"
    a = abs(d)
    if a >= Decimal("1e9"):
        return f"${d / Decimal('1e9'):.1f}B"
    if a >= Decimal("1e6"):
        return f"${d / Decimal('1e6'):.1f}M"
    if a >= Decimal("1e3"):
        return f"${d / Decimal('1e3'):.0f}k"
    return f"${d:.0f}"


def summarize(result: dict) -> str:
    """One line (<= 200 chars) for logs / prompt headers."""
    r = result or {}
    sym = str(r.get("symbol") or "?")
    if not r.get("available"):
        return f"{sym} liquidity n/a: {r.get('reason') or 'no data'}"[:SUMMARY_MAX]
    sess = str(r.get("session") or "?")
    if r.get("minutes_to_close") is not None:
        sess += f" {r['minutes_to_close']:.0f}m to close"
    sp = r.get("spread_bps")
    sides = [x for x in (r.get("bid_usd"), r.get("ask_usd")) if x is not None]
    parts = [
        f"{sym} {sess}",
        f"spread {sp:.1f}bps" if sp is not None else "spread n/a",
        f"touch {_usd(min(sides))}" if sides else "touch n/a",
        f"ADV20 {_usd(r.get('adv20_usd'))}",
    ]
    if r.get("proposed_notional") is not None:
        o = f"order {_usd(r['proposed_notional'])}"
        if r.get("pct_of_adv") is not None:
            o += f" {r['pct_of_adv']:.2f}%ADV"
        if r.get("x_touch") is not None:
            o += f" {r['x_touch']:.1f}x touch"
        parts.append(o)
    parts.append("flags " + (",".join(r.get("flags") or []) or "none"))
    s = " | ".join(parts)
    return s if len(s) <= SUMMARY_MAX else s[: SUMMARY_MAX - 3] + "..."


def nav_premium(mid, nav) -> dict:
    """Premium of the ETF mid over NAV in bps: (mid - nav) / nav * 10000. sign: premium / discount / flat (< 0.5 bps)."""
    m, n = _pos(mid), _pos(nav)
    if m is None or n is None:
        return {"available": False, "premium_bps": None, "sign": None, "note": "mid 或 NAV 缺失或非正數，無法計算溢價"}
    try:
        bps = _q((m - n) / n * _BPS, _CENT)
    except (InvalidOperation, ArithmeticError):
        bps = None
    if bps is None:
        return {"available": False, "premium_bps": None, "sign": None, "note": "溢價超出可計算範圍（輸入異常）"}
    if abs(bps) < FLAT_PREMIUM_BPS:
        sign, note = "flat", "price in line with NAV"
    elif bps > 0:
        sign, note = "premium", f"price {abs(bps)} bps above NAV"
    else:
        sign, note = "discount", f"price {abs(bps)} bps below NAV"
    return {"available": True, "premium_bps": float(bps), "sign": sign, "note": note}


def etf_nav_report(nav: dict, quote: dict | None = None, now_utc: dt.datetime | None = None) -> dict:
    """Compact NAV view + premium. Premium only against INTRADAY NAV (nav_last, else NAV bid/ask mid): comparing the
    price with a NAV close only measures the day's move, which on a 3x product would look like a large dislocation.
    Mid comes from `quote` (Quote.to_dict()) only when that quote is live (available, not delayed) with a valid book,
    else from the NAV result's own bid/ask (same subscription, same moment). A delayed mid is never set against NAV."""
    nv = nav if isinstance(nav, dict) else {}
    q = quote.to_dict() if hasattr(quote, "to_dict") else (quote if isinstance(quote, dict) else {})
    sym = str(nv.get("symbol") or q.get("symbol") or "").upper()
    if not nv.get("available"):
        return {"symbol": sym, "available": False, "reason": str(nv.get("reason") or "無 ETF NAV 資料")}
    last, nbid, nask = _pos(nv.get("nav_last")), _pos(nv.get("nav_bid")), _pos(nv.get("nav_ask"))
    if last is not None:
        basis, nav_val = "last", last
    elif nbid is not None and nask is not None and nask >= nbid:
        basis, nav_val = "bidask", (nbid + nask) / 2
    else:
        basis, nav_val = None, None
    q_live = bool(q.get("available")) and not bool(q.get("is_delayed"))
    bid, ask = (_pos(q.get("bid")), _pos(q.get("ask"))) if q_live else (None, None)
    if bid is None or ask is None or ask < bid:
        bid, ask = _pos(nv.get("bid")), _pos(nv.get("ask"))
    mid = (bid + ask) / 2 if bid is not None and ask is not None and ask >= bid else None
    out = {
        "symbol": sym,
        "available": True,
        "nav_last": _r2(last),
        "nav_bid": _r2(nbid),
        "nav_ask": _r2(nask),
        "nav_close": _r2(_pos(nv.get("nav_close"))),
        "nav_prior_close": _r2(_pos(nv.get("nav_prior_close"))),
        "mid": _r2(mid),
        "basis": basis,
        "is_delayed": bool(nv.get("is_delayed")),
        "nav_utc": nv.get("nav_utc"),
        "source": nv.get("source") or "ibkr_paper",
    }
    if nav_val is None:
        prem = {"available": False, "premium_bps": None, "sign": None, "note": "僅有 NAV 收盤值（非盤中 NAV），不計算溢價"}
    elif mid is None:
        prem = {"available": False, "premium_bps": None, "sign": None, "note": "無有效買賣報價，無法計算溢價"}
    else:
        prem = nav_premium(mid, nav_val)
    out.update({"premium_bps": prem["premium_bps"], "sign": prem["sign"], "note": prem["note"]})
    if prem["premium_bps"] is None:
        out["available"] = False  # no intraday NAV / no live book: nothing usable (and not evidence for a BUY)
    if now_utc is not None and session_view(now_utc)["session"] != "RTH":
        out["note"] = f"{out['note']}；非正常交易時段，盤中 NAV 可能停更"
    return out


def liquidity_tool(
    market_data,
    symbol: str,
    now_utc: dt.datetime,
    *,
    proposed_notional: float | None = None,
    is_replay: bool = False,
    max_spread_bps: float = 50,
) -> dict:
    """Tool wrapper: quote via MarketDataService.get_quote (replay -> NO_LIVE_QUOTE), bars via get_daily_bars."""
    sym = release_guard.assert_allowed(symbol, context="liquidity.liquidity_tool")
    now = _utc(now_utc)
    q = market_data.get_quote(sym, now, is_replay=is_replay).to_dict()
    bars = market_data.get_daily_bars(sym, as_of_date=now.astimezone(calendar.NY).date())
    return liquidity_profile(q, bars, now, proposed_notional=proposed_notional, max_spread_bps=max_spread_bps)


def etf_nav_tool(market_data, symbol: str, now_utc: dt.datetime, *, nav_fetcher=None, is_replay: bool = False) -> dict:
    """Tool wrapper: NAV from `nav_fetcher` (default: `market_data.nav_fetcher`, e.g. PaperExecutor.fetch_etf_nav).

    The mid comes from the NAV subscription's own bid/ask (same moment, no second connection); MarketDataService.get_quote
    is used only when that has no valid book."""
    sym = release_guard.assert_allowed(symbol, context="liquidity.etf_nav_tool")
    if is_replay:
        return {"symbol": sym, "available": False, "reason": "歷史回放模式不查詢即時 ETF NAV"}
    fetcher = nav_fetcher or getattr(market_data, "nav_fetcher", None)
    if fetcher is None:
        return {"symbol": sym, "available": False, "reason": "未設定 ETF NAV 來源（需 IBKR Gateway 連線）"}
    try:
        nav = fetcher(sym)
    except Exception as exc:
        return {"symbol": sym, "available": False, "reason": f"ETF NAV 讀取失敗: {type(exc).__name__}"}
    if not isinstance(nav, dict):
        return {"symbol": sym, "available": False, "reason": "ETF NAV 來源回傳格式錯誤"}
    quote = None
    if nav.get("available") and (_pos(nav.get("bid")) is None or _pos(nav.get("ask")) is None):
        try:
            quote = market_data.get_quote(sym, _utc(now_utc), is_replay=False).to_dict()
        except Exception:
            quote = None
    return etf_nav_report(nav, quote, now_utc)
