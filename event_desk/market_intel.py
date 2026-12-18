"""Read-only market intelligence sources for AI research and dashboard display.

Provides:
- Gap #3: Pre-market / after-hours extended session gap monitor (yfinance prepost bars)
- Gap #4: Underlying ETF option chain sentiment (Put/Call ratio, ATM IV vs HV20)
- Gap #5a: Point-in-time Sector Relative Strength vs S&P 500 across all universe themes
- Gap #5b: Official CFTC Disaggregated COT Managed Money Gold & Silver net positioning

Strictly context-only: NEVER used as intraday execution quotes for order placement.
"""

from __future__ import annotations

import datetime as dt
import json
import math
import statistics
import threading
import time
import urllib.parse
import urllib.request

from event_desk import release_guard, settings

THEME_BENCHMARK: dict[str, str] = {
    "S&P 500": "SPY",
    "Semiconductors": "SMH",
    "Technology": "XLK",
    "Financials": "XLF",
    "Biotech": "XBI",
    "Small caps": "IWM",
    "Energy": "XLE",
    "Gold": "GLD",
    "Silver": "SLV",
    "Treasuries": "TLT",
    "Bitcoin": "IBIT",
    "Ethereum": "ETHA",
}

CFTC_DISAGG_URL = (
    "https://publicreporting.cftc.gov/resource/72hh-3qpy.json"
    "?$select=report_date_as_yyyy_mm_dd,cftc_contract_market_code,"
    "m_money_positions_long_all,m_money_positions_short_all,open_interest_all"
    "&$where=cftc_contract_market_code%20=%20'{code}'"
    "&$order=report_date_as_yyyy_mm_dd%20DESC&$limit={limit}"
)
# One query per commodity so neither can starve the other. 365 days of twice-weekly rows is about 105 per code.
COT_FETCH_LIMIT_PER_COMMODITY = 150
COT_WINDOW_DAYS = 365  # calendar days, both ends inclusive
COT_MIN_ROWS = 26  # distinct report dates required in the window for a percentile
COT_MIN_SPAN_DAYS = 330  # earliest-to-latest span required in the window for a percentile
COT_WOW_MIN_DAYS = 7  # week-over-week base must be at least this many days before the latest report
COT_WOW_MAX_DAYS = 14  # ... and at most this many, else wow_change is unavailable

_COT_LOCK = threading.RLock()
COT_TOTAL_TIMEOUT_S = 15.0  # one deadline shared by both per-commodity requests (the old single request used 15 s)
_COT_CLOCK = time.monotonic
_COT_CACHE: dict[tuple[str, bool], tuple[float, dict]] = {}


def resolve_underlying(symbol: str, cfg: dict) -> str:
    """Resolve an ETF symbol to its liquid 1x underlying benchmark ticker."""
    sym = release_guard.assert_allowed(symbol, context="market_intel.resolve_underlying")
    for etf in cfg.get("etfs") or []:
        if etf.symbol == sym:
            bench = THEME_BENCHMARK.get(etf.theme, sym)
            return release_guard.assert_allowed(bench, context="market_intel.resolve_underlying")
    return sym


def _classify_ny_session(bar_ny: dt.datetime) -> str:
    t = bar_ny.time()
    if dt.time(4, 0) <= t < dt.time(9, 30):
        return "PRE_MARKET"
    if dt.time(9, 30) <= t < dt.time(16, 0):
        return "RTH"
    if dt.time(16, 0) <= t < dt.time(20, 0):
        return "AFTER_HOURS"
    return "EXTENDED"


def _default_prepost_fetcher(ticker: str) -> list[dict]:
    tick = release_guard.assert_allowed(ticker, context="market_intel._default_prepost_fetcher")
    import yfinance as yf

    hist = yf.Ticker(tick).history(period="5d", interval="5m", prepost=True, auto_adjust=False)
    if hist is None or hist.empty:
        return []
    rows: list[dict] = []
    for idx, row in hist.iterrows():
        close = row.get("Close")
        if close is None or (isinstance(close, float) and math.isnan(close)):
            continue
        vol_raw = row.get("Volume")
        vol = 0.0 if (vol_raw is None or (isinstance(vol_raw, float) and math.isnan(vol_raw))) else float(vol_raw)
        ts = idx.to_pydatetime() if hasattr(idx, "to_pydatetime") else idx
        if ts.tzinfo is None:
            ts_ny = ts.replace(tzinfo=settings.NY)
        else:
            ts_ny = ts.astimezone(settings.NY)
        rows.append({"bar_ny": ts_ny, "close": float(close), "volume": vol})
    return rows


def _summarize_extended_bars(
    ticker: str,
    rows: list[dict],
    *,
    fallback_prev_close: float | None = None,
) -> dict:
    if not rows:
        return {"symbol": ticker, "available": False, "reason": f"{ticker} 無盤前盤後報價資料"}
    sorted_rows = sorted(rows, key=lambda r: r["bar_ny"])
    last = sorted_rows[-1]
    last_ny: dt.datetime = last["bar_ny"]
    last_date = last_ny.date()
    session_label = _classify_ny_session(last_ny)
    ext_price = round(float(last["close"]), 4)

    rth_rows = [r for r in sorted_rows if _classify_ny_session(r["bar_ny"]) == "RTH"]
    prev_rth_close: float | None = None
    if session_label == "AFTER_HOURS":
        same_day = [r for r in rth_rows if r["bar_ny"].date() == last_date]
        prior = [r for r in rth_rows if r["bar_ny"].date() < last_date]
        if same_day:
            prev_rth_close = round(float(same_day[-1]["close"]), 4)
        elif prior:
            prev_rth_close = round(float(prior[-1]["close"]), 4)
    else:
        prior = [r for r in rth_rows if r["bar_ny"].date() < last_date]
        if prior:
            prev_rth_close = round(float(prior[-1]["close"]), 4)
    if prev_rth_close is None and fallback_prev_close is not None and fallback_prev_close > 0:
        prev_rth_close = round(float(fallback_prev_close), 4)

    ext_vol = sum(
        float(r.get("volume") or 0.0)
        for r in sorted_rows
        if r["bar_ny"].date() == last_date and _classify_ny_session(r["bar_ny"]) == session_label
    )

    gap_pct = None
    if prev_rth_close and prev_rth_close > 0:
        gap_pct = round((ext_price / prev_rth_close - 1.0) * 100.0, 2)

    if gap_pct is None:
        gap_signal = "UNKNOWN"
    elif gap_pct >= 2.0:
        gap_signal = "GAP_UP_STRONG"
    elif gap_pct >= 0.75:
        gap_signal = "GAP_UP"
    elif gap_pct <= -2.0:
        gap_signal = "GAP_DOWN_STRONG"
    elif gap_pct <= -0.75:
        gap_signal = "GAP_DOWN"
    else:
        gap_signal = "FLAT"

    return {
        "symbol": ticker,
        "available": True,
        "session_label": session_label,
        "extended_price": ext_price,
        "prev_rth_close": prev_rth_close,
        "gap_pct": gap_pct,
        "gap_signal": gap_signal,
        "extended_volume": int(round(ext_vol)),
        "last_bar_ny": last_ny.isoformat(timespec="seconds"),
        "last_bar_utc": last_ny.astimezone(dt.timezone.utc).isoformat(timespec="seconds"),
    }


def fetch_extended_session_move(
    symbol: str,
    *,
    cfg: dict,
    as_of_utc: dt.datetime | None = None,
    is_replay: bool = False,
    market_data=None,
    fetcher=None,
) -> dict:
    """Fetch pre-market / after-hours extended session price & gap % (read-only context)."""
    sym = release_guard.assert_allowed(symbol, context="market_intel.fetch_extended_session_move")
    underlying = resolve_underlying(sym, cfg)
    if is_replay:
        return {"symbol": sym, "available": False, "reason": "歷史回放模式不查詢即時盤前盤後行情"}
    if not cfg.get("intel", {}).get("extended_hours_enabled", True):
        return {"symbol": sym, "available": False, "reason": "盤前盤後延伸行情功能已停用"}

    ts = as_of_utc or settings.utcnow()
    as_of_d = ts.astimezone(settings.NY).date()
    fallback_close = None
    if market_data is not None:
        bars = market_data.get_daily_bars(sym, as_of_date=as_of_d)
        if bars:
            fallback_close = float(bars[-1].c)

    fn = fetcher or _default_prepost_fetcher
    try:
        rows = fn(sym)
    except Exception as exc:
        return {"symbol": sym, "available": False, "reason": f"讀取盤前盤後報價失敗：{type(exc).__name__}"}

    res = _summarize_extended_bars(sym, rows, fallback_prev_close=fallback_close)
    if not res.get("available"):
        return res

    res["underlying_symbol"] = underlying
    if underlying != sym:
        try:
            u_rows = fn(underlying)
            u_sum = _summarize_extended_bars(underlying, u_rows)
            if u_sum.get("available"):
                res["underlying"] = u_sum
        except Exception:
            pass

    sess_zh = {
        "PRE_MARKET": "盤前",
        "RTH": "盤中",
        "AFTER_HOURS": "盤後",
        "EXTENDED": "延伸時段",
    }.get(res["session_label"], res["session_label"])
    gap_txt = f"{res['gap_pct']:+.2f}%" if res.get("gap_pct") is not None else "—"
    res["execution_warning_zh"] = "僅供盤前／盤後跳空脈絡參考，嚴禁作為盤中下單報價。"
    res["summary_zh"] = (
        f"{sym} {sess_zh}參考價 {res['extended_price']}（較前日盤中收盤 {res.get('prev_rth_close') or '—'} "
        f"{gap_txt}，{res['gap_signal']}，時段量 {res['extended_volume']:,}）"
    )
    return res


def _norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _bs_price(spot: float, strike: float, t_years: float, sigma: float, is_call: bool) -> float:
    if spot <= 0 or strike <= 0 or t_years <= 0 or sigma <= 0:
        return 0.0
    sqrt_t = math.sqrt(t_years)
    d1 = (math.log(spot / strike) + 0.5 * sigma * sigma * t_years) / (sigma * sqrt_t)
    d2 = d1 - sigma * sqrt_t
    if is_call:
        return spot * _norm_cdf(d1) - strike * _norm_cdf(d2)
    return strike * _norm_cdf(-d2) - spot * _norm_cdf(-d1)


def _solve_bs_iv(price: float, spot: float, strike: float, t_years: float, is_call: bool) -> float | None:
    intrinsic = max(0.0, spot - strike) if is_call else max(0.0, strike - spot)
    if price <= intrinsic + 0.01 or t_years <= 0:
        return None
    lo, hi = 0.03, 3.0
    if _bs_price(spot, strike, t_years, hi, is_call) < price:
        return None
    for _ in range(32):
        mid = 0.5 * (lo + hi)
        if _bs_price(spot, strike, t_years, mid, is_call) < price:
            lo = mid
        else:
            hi = mid
    return round(0.5 * (lo + hi), 4)


def _clean_chain_rows(df) -> list[dict]:
    out: list[dict] = []
    if df is None or getattr(df, "empty", True):
        return out
    for _, row in df.iterrows():
        strike = row.get("strike")
        if strike is None or (isinstance(strike, float) and math.isnan(strike)):
            continue
        vol_v = row.get("volume")
        oi_v = row.get("openInterest")
        iv_v = row.get("impliedVolatility")
        bid_v = row.get("bid")
        ask_v = row.get("ask")
        last_v = row.get("lastPrice")
        out.append(
            {
                "strike": float(strike),
                "lastPrice": None if (last_v is None or (isinstance(last_v, float) and math.isnan(last_v))) else float(last_v),
                "bid": 0.0 if (bid_v is None or (isinstance(bid_v, float) and math.isnan(bid_v))) else float(bid_v),
                "ask": 0.0 if (ask_v is None or (isinstance(ask_v, float) and math.isnan(ask_v))) else float(ask_v),
                "volume": 0.0 if (vol_v is None or (isinstance(vol_v, float) and math.isnan(vol_v))) else float(vol_v),
                "openInterest": 0.0 if (oi_v is None or (isinstance(oi_v, float) and math.isnan(oi_v))) else float(oi_v),
                "impliedVolatility": (
                    None if (iv_v is None or (isinstance(iv_v, float) and math.isnan(iv_v))) else float(iv_v)
                ),
            }
        )
    return out


def _default_option_chain_fetcher(underlying: str) -> dict:
    u_sym = release_guard.assert_allowed(underlying, context="market_intel._default_option_chain_fetcher")
    import yfinance as yf

    t = yf.Ticker(u_sym)
    spot: float | None = None
    hv20_pct: float | None = None
    hist = t.history(period="2mo", interval="1d", auto_adjust=False)
    if hist is not None and not hist.empty:
        closes = [float(c) for c in hist["Close"].dropna().tolist() if float(c) > 0]
        if closes:
            spot = closes[-1]
        if len(closes) >= 21:
            rets = [math.log(closes[i] / closes[i - 1]) for i in range(-20, 0)]
            hv20_pct = round(statistics.stdev(rets) * math.sqrt(252.0) * 100.0, 2)

    today_ny = settings.utcnow().astimezone(settings.NY).date().isoformat()
    raw_exps = [str(e) for e in (t.options or []) if str(e) >= today_ny]
    selected: list[str] = raw_exps[:2]
    dte2 = next((e for e in raw_exps if (dt.date.fromisoformat(e) - dt.date.fromisoformat(today_ny)).days >= 2), None)
    if dte2 and dte2 not in selected:
        selected.append(dte2)

    chains: dict[str, dict] = {}
    for exp in selected:
        ch = t.option_chain(exp)
        chains[exp] = {
            "calls": _clean_chain_rows(ch.calls),
            "puts": _clean_chain_rows(ch.puts),
        }
    return {"spot": spot, "hv20_pct": hv20_pct, "expirations": selected, "chains": chains}


def _atm_iv_from_chain(atm_ch: dict, spot, t_years: float) -> float | None:
    """Median ATM IV (percent, 2dp) of one expiry chain; same selection rules as fetch_options_sentiment."""
    iv_candidates: list[float] = []
    for side_key, is_call in (("calls", True), ("puts", False)):
        all_rows = list(atm_ch.get(side_key) or [])
        if spot and spot > 0 and all_rows:
            band = [r for r in all_rows if abs(float(r["strike"]) - spot) / spot <= 0.03]
            chosen = band if band else sorted(all_rows, key=lambda r: abs(float(r["strike"]) - spot))[:2]
        else:
            chosen = all_rows
        for r in chosen:
            iv_raw = r.get("impliedVolatility")
            has_live_nbbo = ("bid" not in r and "ask" not in r) or (float(r.get("bid") or 0) > 0 and float(r.get("ask") or 0) > 0)
            if has_live_nbbo and iv_raw is not None and 0.05 <= float(iv_raw) < 5.0:
                iv_candidates.append(float(iv_raw))
            elif spot and spot > 0 and r.get("lastPrice"):
                bs_iv = _solve_bs_iv(float(r["lastPrice"]), float(spot), float(r["strike"]), t_years, is_call)
                if bs_iv is not None and 0.05 <= bs_iv <= 2.5:
                    iv_candidates.append(bs_iv)
    return round(statistics.median(iv_candidates) * 100.0, 2) if iv_candidates else None


def fetch_options_sentiment(
    symbol: str,
    *,
    cfg: dict,
    as_of_utc: dt.datetime | None = None,
    is_replay: bool = False,
    market_data=None,
    chain_fetcher=None,
) -> dict:
    """Compute near-term option chain Put/Call volume ratio, OI ratio, and ATM IV vs HV20."""
    sym = release_guard.assert_allowed(symbol, context="market_intel.fetch_options_sentiment")
    ts = as_of_utc or settings.utcnow()
    today_ny = ts.astimezone(settings.NY).date()
    underlying = resolve_underlying(sym, cfg)
    if is_replay:
        return {"symbol": sym, "available": False, "reason": "歷史回放模式無法取得當時選擇權鏈快照"}
    if not cfg.get("intel", {}).get("options_enabled", True):
        return {"symbol": sym, "available": False, "reason": "選擇權情緒分析功能已停用"}

    fn = chain_fetcher or _default_option_chain_fetcher
    try:
        raw = fn(underlying)
    except Exception as exc:
        return {
            "symbol": sym,
            "underlying": underlying,
            "available": False,
            "reason": f"讀取 {underlying} 選擇權鏈失敗：{type(exc).__name__}",
        }

    chains = raw.get("chains") or {}
    exps = [e for e in (raw.get("expirations") or list(chains.keys())) if e in chains]
    if not exps:
        return {"symbol": sym, "underlying": underlying, "available": False, "reason": f"{underlying} 無近期選擇權到期日"}

    spot = raw.get("spot")
    if spot is None and market_data is not None and underlying == sym:
        bars = market_data.get_daily_bars(sym, as_of_date=today_ny)
        if bars:
            spot = float(bars[-1].c)

    near_exps = exps[:2]
    call_vol = 0.0
    put_vol = 0.0
    call_oi = 0.0
    put_oi = 0.0
    for exp in near_exps:
        ch = chains[exp]
        call_vol += sum(float(r.get("volume") or 0.0) for r in ch.get("calls") or [])
        put_vol += sum(float(r.get("volume") or 0.0) for r in ch.get("puts") or [])
        call_oi += sum(float(r.get("openInterest") or 0.0) for r in ch.get("calls") or [])
        put_oi += sum(float(r.get("openInterest") or 0.0) for r in ch.get("puts") or [])

    pc_vol_ratio = round(put_vol / call_vol, 3) if call_vol > 0 else None
    oi_available = (call_oi + put_oi) > 0
    pc_oi_ratio = round(put_oi / call_oi, 3) if (oi_available and call_oi > 0) else None

    atm_exp = exps[0]
    atm_dte = 1
    for exp in exps:
        try:
            dte = (dt.date.fromisoformat(exp) - today_ny).days
            if dte >= 2:
                atm_exp = exp
                atm_dte = dte
                break
        except ValueError:
            continue
    t_years = max(1, atm_dte) / 365.0

    atm_ch = chains[atm_exp]
    iv_candidates: list[float] = []
    for side_key, is_call in (("calls", True), ("puts", False)):
        all_rows = list(atm_ch.get(side_key) or [])
        if spot and spot > 0 and all_rows:
            band = [r for r in all_rows if abs(float(r["strike"]) - spot) / spot <= 0.03]
            chosen = band if band else sorted(all_rows, key=lambda r: abs(float(r["strike"]) - spot))[:2]
        else:
            chosen = all_rows
        for r in chosen:
            iv_raw = r.get("impliedVolatility")
            has_live_nbbo = ("bid" not in r and "ask" not in r) or (float(r.get("bid") or 0) > 0 and float(r.get("ask") or 0) > 0)
            if has_live_nbbo and iv_raw is not None and 0.05 <= float(iv_raw) < 5.0:
                iv_candidates.append(float(iv_raw))
            elif spot and spot > 0 and r.get("lastPrice"):
                bs_iv = _solve_bs_iv(float(r["lastPrice"]), float(spot), float(r["strike"]), t_years, is_call)
                if bs_iv is not None and 0.05 <= bs_iv <= 2.5:
                    iv_candidates.append(bs_iv)

    atm_iv_pct = round(statistics.median(iv_candidates) * 100.0, 2) if iv_candidates else None
    hv20_pct = round(float(raw["hv20_pct"]), 2) if raw.get("hv20_pct") is not None else None
    iv_hv_ratio = round(atm_iv_pct / hv20_pct, 2) if (atm_iv_pct and hv20_pct and hv20_pct > 0) else None

    if iv_hv_ratio is None:
        iv_state = "UNKNOWN"
    elif iv_hv_ratio >= 1.25:
        iv_state = "IV_RICH"
    elif iv_hv_ratio <= 0.80:
        iv_state = "IV_CHEAP"
    else:
        iv_state = "IV_FAIR"

    if pc_vol_ratio is None:
        sentiment_label = "UNKNOWN"
    elif pc_vol_ratio >= 1.35:
        sentiment_label = "FEAR_PUT_HEAVY"
    elif pc_vol_ratio <= 0.70:
        sentiment_label = "GREED_CALL_HEAVY"
    else:
        sentiment_label = "NEUTRAL"

    term: list[dict] = []
    for exp in exps[:3]:
        try:
            exp_dte = (dt.date.fromisoformat(exp) - today_ny).days
        except ValueError:
            continue
        exp_iv = _atm_iv_from_chain(chains[exp], spot, max(1, exp_dte) / 365.0)
        if exp_iv is not None:
            term.append({"expiration": exp, "dte_days": exp_dte, "atm_iv_pct": exp_iv})

    return {
        "symbol": sym,
        "underlying": underlying,
        "available": True,
        "term": term,
        "expirations_used": near_exps,
        "atm_iv_expiration": atm_exp,
        "spot": round(float(spot), 2) if spot is not None else None,
        "call_volume": int(round(call_vol)),
        "put_volume": int(round(put_vol)),
        "put_call_vol_ratio": pc_vol_ratio,
        "oi_available": oi_available,
        "call_oi": int(round(call_oi)),
        "put_oi": int(round(put_oi)),
        "put_call_oi_ratio": pc_oi_ratio,
        "atm_iv_pct": atm_iv_pct,
        "hv20_pct": hv20_pct,
        "iv_hv_ratio": iv_hv_ratio,
        "iv_state": iv_state,
        "sentiment_label": sentiment_label,
        "summary_zh": (
            f"{underlying} 選擇權 P/C 量比={pc_vol_ratio if pc_vol_ratio is not None else '—'} ({sentiment_label})，"
            f"ATM IV={atm_iv_pct if atm_iv_pct is not None else '—'}% vs HV20={hv20_pct if hv20_pct is not None else '—'}%"
        ),
    }


def _select_theme_representatives(cfg: dict) -> list:
    by_theme: dict[str, object] = {}
    for etf in cfg.get("etfs") or []:
        if etf.side != "LONG":
            continue
        prev = by_theme.get(etf.theme)
        if prev is None or etf.leverage < prev.leverage:
            by_theme[etf.theme] = etf
    return list(by_theme.values())


def compute_sector_relative_strength(market_data, cfg: dict, *, as_of_date: dt.date) -> dict:
    """Compute strictly PIT 5D and 20D 1x-normalized Sector Relative Strength vs S&P 500."""
    reps = _select_theme_representatives(cfg)
    raw_rows: list[dict] = []
    base_5d = None
    base_20d = None

    for etf in reps:
        bars = market_data.get_daily_bars(etf.symbol, as_of_date=as_of_date)
        if len(bars) < 6:
            continue
        c_now = float(bars[-1].c)
        c_5 = float(bars[-6].c)
        if c_now <= 0 or c_5 <= 0:
            continue
        lev = max(1, int(etf.leverage))
        r5_1x = round(((c_now / c_5 - 1.0) * 100.0) / lev, 2)
        r20_1x = None
        if len(bars) >= 21 and float(bars[-21].c) > 0:
            r20_1x = round(((c_now / float(bars[-21].c) - 1.0) * 100.0) / lev, 2)
        row = {
            "theme": etf.theme,
            "symbol": etf.symbol,
            "leverage": lev,
            "asof": bars[-1].d.isoformat(),
            "ret_5d_1x_pct": r5_1x,
            "ret_20d_1x_pct": r20_1x,
        }
        if etf.theme == "S&P 500":
            base_5d = r5_1x
            base_20d = r20_1x
        raw_rows.append(row)

    if not raw_rows or base_5d is None:
        return {
            "available": False,
            "as_of_date": as_of_date.isoformat(),
            "reason": "S&P 500 基準或板塊日線資料不足",
            "rankings": [],
            "leaders": [],
            "laggards": [],
        }

    for r in raw_rows:
        r["rs_5d_pct"] = round(r["ret_5d_1x_pct"] - base_5d, 2)
        r["rs_20d_pct"] = (
            round(r["ret_20d_1x_pct"] - base_20d, 2)
            if (r["ret_20d_1x_pct"] is not None and base_20d is not None)
            else None
        )

    raw_rows.sort(
        key=lambda x: (x["rs_20d_pct"] if x["rs_20d_pct"] is not None else x["rs_5d_pct"], x["rs_5d_pct"]),
        reverse=True,
    )
    total = len(raw_rows)
    for idx, r in enumerate(raw_rows, start=1):
        r["rank"] = idx
        score = r["rs_20d_pct"] if r["rs_20d_pct"] is not None else r["rs_5d_pct"]
        if idx <= 3 and score > 0:
            r["state"] = "LEADER"
        elif idx > max(3, total - 3) and score < 0:
            r["state"] = "LAGGARD"
        else:
            r["state"] = "INLINE"

    leaders = [r for r in raw_rows if r["state"] == "LEADER"] or raw_rows[:2]
    laggards = [r for r in raw_rows if r["state"] == "LAGGARD"] or raw_rows[-2:]
    top_txt = "、".join(f"{r['theme']}({r['rs_20d_pct'] if r['rs_20d_pct'] is not None else r['rs_5d_pct']:+.1f}%)" for r in leaders[:3])
    bot_txt = "、".join(f"{r['theme']}({r['rs_20d_pct'] if r['rs_20d_pct'] is not None else r['rs_5d_pct']:+.1f}%)" for r in laggards[-2:])
    return {
        "available": True,
        "as_of_date": as_of_date.isoformat(),
        "baseline_theme": "S&P 500",
        "baseline_5d_pct": base_5d,
        "baseline_20d_pct": base_20d,
        "rankings": raw_rows,
        "leaders": leaders,
        "laggards": laggards,
        "summary_zh": f"強勢領漲 vs SPY：{top_txt}；弱勢落後：{bot_txt}",
    }


def _classify_cot_crowding(pct_52w: float | None) -> str:
    if pct_52w is None:
        return "UNAVAILABLE"
    if pct_52w >= 85.0:
        return "CROWDED_LONG"
    if pct_52w >= 70.0:
        return "ELEVATED_LONG"
    if pct_52w <= 15.0:
        return "WASHED_OUT"
    if pct_52w <= 30.0:
        return "LIGHT_LONG"
    return "NEUTRAL"


def _parse_cot_rows(rows: list[dict]) -> list[dict]:
    """Parse raw Socrata rows; rows with an invalid calendar date or non-numeric positions are dropped."""
    parsed: list[dict] = []
    for r in rows:
        try:
            rep_date = dt.date.fromisoformat(str(r.get("report_date_as_yyyy_mm_dd") or "")[:10])
            mm_long = int(float(r.get("m_money_positions_long_all") or 0))
            mm_short = int(float(r.get("m_money_positions_short_all") or 0))
            oi = int(float(r.get("open_interest_all") or 0))
        except (TypeError, ValueError, OverflowError):
            continue
        parsed.append(
            {
                "report_date": rep_date.isoformat(),
                "mm_long": mm_long,
                "mm_short": mm_short,
                "mm_net_long": mm_long - mm_short,
                "open_interest": oi,
            }
        )
    return parsed


def _dedupe_cot_rows(parsed: list[dict]) -> tuple[list[dict], int]:
    """One row per report date, sorted ascending. Among same-date rows the winner is the max of
    (open_interest, mm_long, mm_short), so the result never depends on input order. Returns (rows, duplicates_dropped)."""
    best: dict[str, dict] = {}
    for x in parsed:
        cur = best.get(x["report_date"])
        if cur is None or (x["open_interest"], x["mm_long"], x["mm_short"]) > (cur["open_interest"], cur["mm_long"], cur["mm_short"]):
            best[x["report_date"]] = x
    rows = [best[k] for k in sorted(best)]
    return rows, len(parsed) - len(rows)


def _select_cot_window(rows_asc: list[dict], *, window_days: int = COT_WINDOW_DAYS) -> list[dict]:
    """Rows with latest - window_days <= report_date <= latest (both ends inclusive), compared as dates."""
    if not rows_asc:
        return []
    latest = dt.date.fromisoformat(rows_asc[-1]["report_date"])
    floor = latest - dt.timedelta(days=window_days)
    return [x for x in rows_asc if floor <= dt.date.fromisoformat(x["report_date"]) <= latest]


def _cot_prior_by_date(rows_asc: list[dict], *, min_days: int = COT_WOW_MIN_DAYS, max_days: int = COT_WOW_MAX_DAYS) -> dict | None:
    """Nearest report at least min_days and at most max_days calendar days before the latest, else None."""
    if len(rows_asc) < 2:
        return None
    latest = dt.date.fromisoformat(rows_asc[-1]["report_date"])
    for x in reversed(rows_asc[:-1]):
        gap = (latest - dt.date.fromisoformat(x["report_date"])).days
        if gap >= min_days:
            return x if gap <= max_days else None
    return None


def _summarize_cot_metal(rows: list[dict], label: str) -> dict | None:
    """Summarise one commodity.

    percentile_52w (name kept for consumers) is computed over ONE observation per ISO week of the 365-day window (the
    latest report date in each ISO week, so weekly and twice-weekly cadence weigh every week equally): the share of those
    weekly observations whose managed-money net is <= the latest net, in percent, 1 decimal. The latest report is always
    the reference and is included, so ties count in the latest's favour (all-equal series gives 100.0; the minimum
    possible value is 100/n_weeks). It is None, and crowding_state is "UNAVAILABLE", unless the window spans
    >= COT_MIN_SPAN_DAYS days and holds >= COT_MIN_ROWS distinct ISO weeks. weeks_sampled = ISO weeks used;
    rows_in_window = report rows in the window.
    """
    if not rows:
        return None
    asc, dup_dropped = _dedupe_cot_rows(_parse_cot_rows(rows))
    if not asc:
        return None
    latest = asc[-1]
    window = _select_cot_window(asc)
    prior = _cot_prior_by_date(asc)
    wow_change = latest["mm_net_long"] - prior["mm_net_long"] if prior else None
    net_pct_oi = round(latest["mm_net_long"] / latest["open_interest"] * 100.0, 2) if latest["open_interest"] > 0 else None
    span_days = (dt.date.fromisoformat(window[-1]["report_date"]) - dt.date.fromisoformat(window[0]["report_date"])).days
    pct_52w: float | None = None
    by_week: dict[tuple[int, int], dict] = {}
    for x in window:  # ascending, so the last row of each ISO week wins
        iso = dt.date.fromisoformat(x["report_date"]).isocalendar()
        by_week[(iso[0], iso[1])] = x
    weekly = list(by_week.values())
    if len(weekly) >= COT_MIN_ROWS and span_days >= COT_MIN_SPAN_DAYS:
        pct_52w = round(sum(1 for x in weekly if x["mm_net_long"] <= latest["mm_net_long"]) / len(weekly) * 100.0, 1)
    return {
        "commodity": label,
        "report_date": latest["report_date"],
        "mm_long": latest["mm_long"],
        "mm_short": latest["mm_short"],
        "mm_net_long": latest["mm_net_long"],
        "wow_change": wow_change,
        "open_interest": latest["open_interest"],
        "net_pct_oi": net_pct_oi,
        "percentile_52w": pct_52w,
        "weeks_sampled": len(weekly),
        "crowding_state": _classify_cot_crowding(pct_52w),
        "window_days": COT_WINDOW_DAYS,
        "rows_in_window": len(window),
        "wow_base_date": prior["report_date"] if prior else None,
        "duplicates_dropped": dup_dropped,
    }


def fetch_cftc_cot(
    *,
    as_of_date: dt.date | None = None,
    is_replay: bool = False,
    cfg: dict | None = None,
    force_refresh: bool = False,
    opener=urllib.request.urlopen,
) -> dict:
    """Fetch official CFTC Disaggregated COT Managed Money positioning for Gold (088691) and Silver (084691)."""
    if cfg is not None and not cfg.get("intel", {}).get("cot_enabled", True):
        return {"available": False, "source": "cftc_disagg_socrata", "reason": "CFTC COT 功能已停用", "gold": None, "silver": None}

    cutoff = as_of_date
    if cutoff is not None and is_replay:
        # CFTC Tuesday COT positions are published Friday afternoon; apply 3-day PIT release lag in replay.
        cutoff = cutoff - dt.timedelta(days=3)

    use_cache = opener is urllib.request.urlopen
    cache_key = (cutoff.isoformat() if cutoff else "latest", is_replay)
    ttl = int((cfg or {}).get("intel", {}).get("cot_cache_seconds", 21600))
    now_mono = time.monotonic()
    if use_cache and not force_refresh:
        with _COT_LOCK:
            if cache_key in _COT_CACHE:
                cached_at, cached_val = _COT_CACHE[cache_key]
                if (now_mono - cached_at) < ttl:
                    return cached_val

    metals: dict[str, dict | None] = {}
    errors: list[str] = []
    err_by_key: dict[str, str | None] = {"gold": None, "silver": None}
    deadline = _COT_CLOCK() + COT_TOTAL_TIMEOUT_S
    for code, key, label in (("088691", "gold", "COMEX Gold"), ("084691", "silver", "COMEX Silver")):
        try:
            url = CFTC_DISAGG_URL.format(code=code, limit=COT_FETCH_LIMIT_PER_COMMODITY)
            req = urllib.request.Request(url, headers={"User-Agent": "DeskEventResearch research@desk-etf-app.org"})
            with opener(req, timeout=max(1.0, deadline - _COT_CLOCK())) as r:
                payload = json.loads(r.read(500_000).decode("utf-8"))
            rows = [x for x in payload if str(x.get("cftc_contract_market_code") or "").strip() == code]
            if cutoff is not None:
                cut_iso = cutoff.isoformat()
                rows = [x for x in rows if str(x.get("report_date_as_yyyy_mm_dd") or "")[:10] <= cut_iso]
            metals[key] = _summarize_cot_metal(rows, label)
        except Exception as exc:
            metals[key] = None
            errors.append(type(exc).__name__)
            err_by_key[key] = type(exc).__name__
    gold, silver = metals["gold"], metals["silver"]
    if len(errors) == 2:
        return {
            "available": False,
            "source": "cftc_disagg_socrata",
            "reason": f"CFTC COT 讀取失敗：{errors[0]}",
            "gold": None,
            "silver": None,
            "errors": err_by_key,
        }

    out = {
        "available": bool(gold or silver),
        "source": "cftc_disagg_socrata",
        "gold": gold,
        "silver": silver,
        "errors": err_by_key,
    }
    if use_cache and out["available"] and not errors:  # a partial result is never cached
        with _COT_LOCK:
            _COT_CACHE[cache_key] = (now_mono, out)
    return out
