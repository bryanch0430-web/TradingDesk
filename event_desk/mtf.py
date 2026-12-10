"""Multi-Timeframe (MTF) 20MA resonance analysis across 1D, 1H, and 5m bars.

Strictly point-in-time and read-only:
- Evaluates 1D (strategic trend), 1H (swing structure), and 5m (tactical pullback / overextension)
  using each timeframe's 20-period moving average (20MA).
- Provides `fetch_yf_bars` as a delayed historical-bar fallback when IBKR intraday bars are not cached.
  NEVER used as a live order-execution quote.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Sequence

from event_desk import release_guard, settings
from event_desk.data import Bar
from event_desk.market_data import IntradayBarsResult

D0 = Decimal("0")
D2 = Decimal("2")
D100 = Decimal("100")
Q2 = Decimal("0.01")
Q4 = Decimal("0.0001")

TRIGGERABLE_SETUPS: frozenset[str] = frozenset(
    {
        "MTF_PULLBACK_LONG",
        "MTF_VWAP_CONFLUENCE",
        "ORB_30M_BREAKOUT",
        "MTF_VOL_SQUEEZE_BREAKOUT",
        "MTF_RSI_BULL_DIV",
    }
)

_YF_SPEC = {
    "5m": ("5d", "5m"),
    "1h": ("1mo", "60m"),
}


def sma_series(closes: Sequence[Decimal], window: int = 20) -> list[str | None]:
    """Simple moving average series aligned 1:1 with `closes` (None until `window` bars exist)."""
    if window <= 0:
        raise ValueError("window must be positive")
    out: list[str | None] = []
    running = D0
    for i, c in enumerate(closes):
        running += c
        if i >= window:
            running -= closes[i - window]
        if i + 1 < window:
            out.append(None)
        else:
            out.append(str((running / Decimal(window)).quantize(Q2)))
    return out


def _dec(v) -> Decimal:
    return Decimal(str(v))


def _bar_time(b: dict) -> str:
    return str(b.get("bar_utc") or b.get("time") or b.get("date") or "")


def daily_to_dicts(bars: Sequence[Bar]) -> list[dict]:
    """Normalize `Bar` objects into the common dict bar shape expected by `analyze_timeframe`."""
    return [
        {
            "bar_utc": b.d.isoformat(),
            "open": str(b.o),
            "high": str(b.h),
            "low": str(b.lo),
            "close": str(b.c),
            "volume": str(b.v),
        }
        for b in bars
    ]


def _parse_bar_ny(b: dict) -> dt.datetime | None:
    raw = _bar_time(b)
    if not raw or "T" not in raw:
        return None
    try:
        parsed = settings.parse_utc(raw)
    except Exception:
        return None
    return parsed.astimezone(settings.NY)


def vwap_series(bars: Sequence[dict]) -> list[str | None]:
    """Session-anchored intraday VWAP series (resets each NY session at 09:30 RTH open)."""
    out: list[str | None] = []
    cur_date: dt.date | None = None
    in_rth = False
    cum_pv = D0
    cum_v = D0
    for b in bars:
        ny_dt = _parse_bar_ny(b)
        if ny_dt is not None:
            d_ny = ny_dt.date()
            is_rth_bar = ny_dt.time() >= dt.time(9, 30)
            if cur_date != d_ny or (is_rth_bar and not in_rth):
                cur_date = d_ny
                cum_pv = D0
                cum_v = D0
            in_rth = is_rth_bar
        tp = (_dec(b["high"]) + _dec(b["low"]) + _dec(b["close"])) / Decimal("3")
        vol = max(D0, _dec(b.get("volume") or 0))
        if vol > 0:
            cum_pv += tp * vol
            cum_v += vol
        out.append(str((cum_pv / cum_v).quantize(Q2)) if cum_v > 0 else None)
    return out


def compute_orb_30m(
    bars: Sequence[dict],
    *,
    vol_ratio20: Decimal | None = None,
    dist_sma20_pct: Decimal | None = None,
    max_extension_pct: Decimal = Decimal("1.50"),
) -> dict:
    """Compute Opening Range Breakout (09:30-10:00 ET) on intraday 5m bars."""
    empty = {"available": False, "orh": None, "orl": None, "state": "UNAVAILABLE", "breakout": False}
    if len(bars) < 5:
        return empty
    last_ny = _parse_bar_ny(bars[-1])
    if last_ny is None:
        return empty
    session_d = last_ny.date()
    or_bars: list[dict] = []
    for b in bars:
        bny = _parse_bar_ny(b)
        if bny is not None and bny.date() == session_d and dt.time(9, 30) <= bny.time() < dt.time(10, 0):
            or_bars.append(b)
    if len(or_bars) < 3:
        return empty

    orh = max(_dec(b["high"]) for b in or_bars)
    orl = min(_dec(b["low"]) for b in or_bars)
    last_c = _dec(bars[-1]["close"])
    last_o = _dec(bars[-1]["open"])
    prev_c = _dec(bars[-2]["close"])

    t_ny = last_ny.time()
    post_open_window = dt.time(10, 0) <= t_ny <= dt.time(15, 30)
    vol_ok = vol_ratio20 is not None and vol_ratio20 >= Decimal("1.50")
    not_chased = dist_sma20_pct is None or dist_sma20_pct <= (max_extension_pct * Decimal("1.5"))
    fresh_breakout = post_open_window and last_c > orh and prev_c <= orh and last_c > last_o and vol_ok and not_chased

    if last_c > orh:
        state = "BREAKOUT_UP"
    elif last_c < orl:
        state = "BREAKDOWN_DOWN"
    else:
        state = "INSIDE_ORB"
    return {
        "available": True,
        "orh": str(orh.quantize(Q2)),
        "orl": str(orl.quantize(Q2)),
        "state": state,
        "breakout": bool(fresh_breakout),
    }


def _bar_true_ranges(bars: Sequence[dict]) -> list[Decimal]:
    out: list[Decimal] = []
    for i, b in enumerate(bars):
        hi, lo = _dec(b["high"]), _dec(b["low"])
        if i == 0:
            out.append(hi - lo)
        else:
            pc = _dec(bars[i - 1]["close"])
            out.append(max(hi - lo, abs(hi - pc), abs(lo - pc)))
    return out


def _dict_rsi_series(closes: Sequence[Decimal], n: int = 14) -> list[Decimal | None]:
    out: list[Decimal | None] = [None] * len(closes)
    if len(closes) < n + 1:
        return out
    gains = [max(closes[i] - closes[i - 1], D0) for i in range(1, len(closes))]
    losses = [max(closes[i - 1] - closes[i], D0) for i in range(1, len(closes))]
    ag, al = sum(gains[:n], D0) / n, sum(losses[:n], D0) / n
    out[n] = D100 if al == 0 else D100 - D100 / (1 + ag / al)
    for idx, (g, lo) in enumerate(zip(gains[n:], losses[n:], strict=True), start=n + 1):
        ag, al = (ag * (n - 1) + g) / n, (al * (n - 1) + lo) / n
        out[idx] = D100 if al == 0 else D100 - D100 / (1 + ag / al)
    return out


def _stddev_dec(xs: Sequence[Decimal]) -> Decimal | None:
    if not xs:
        return None
    n = Decimal(len(xs))
    mean = sum(xs, D0) / n
    var = sum(((x - mean) * (x - mean) for x in xs), D0) / n
    return var.sqrt() if var > 0 else D0


def analyze_timeframe(
    bars: Sequence[dict],
    timeframe: str,
    *,
    ma_window: int = 20,
    pullback_band_pct: Decimal = Decimal("0.45"),
    max_extension_pct: Decimal = Decimal("1.50"),
) -> dict:
    """Compute 20MA position, slope, bias, pullback, VWAP, ORB, Squeeze, and RSI divergence on one timeframe."""
    n = len(bars)
    if n < ma_window:
        return {
            "timeframe": timeframe,
            "available": False,
            "bar_count": n,
            "asof": _bar_time(bars[-1]) if bars else None,
            "close": str(_dec(bars[-1]["close"]).quantize(Q4)) if bars else None,
            "sma20": None,
            "dist_sma20_pct": None,
            "slope_pct": None,
            "bias": "UNKNOWN",
            "pullback_state": "INSUFFICIENT_DATA",
        }

    closes = [_dec(b["close"]) for b in bars]
    smas = [Decimal(x) if x is not None else None for x in sma_series(closes, ma_window)]
    last_bar = bars[-1]
    prev_bar = bars[-2]
    last_close = closes[-1]
    last_open = _dec(last_bar["open"])
    last_high = _dec(last_bar["high"])
    last_low = _dec(last_bar["low"])
    last_vol = max(D0, _dec(last_bar.get("volume") or 0))
    last_sma = smas[-1]
    assert last_sma is not None

    ref_idx = max(ma_window - 1, len(smas) - 4)
    if ref_idx == len(smas) - 1 and len(smas) >= ma_window + 1:
        ref_idx = len(smas) - 2
    ref_sma = smas[ref_idx] or last_sma

    dist_pct = ((last_close / last_sma - Decimal(1)) * D100).quantize(Q2) if last_sma > 0 else D0
    slope_pct = ((last_sma / ref_sma - Decimal(1)) * D100).quantize(Q2) if ref_sma > 0 else D0

    if last_close > last_sma and slope_pct >= Decimal("-0.05"):
        bias = "BULL"
    elif last_close < last_sma and slope_pct <= Decimal("0.05"):
        bias = "BEAR"
    else:
        bias = "NEUTRAL"

    band = pullback_band_pct / D100
    recent = list(zip(bars[-3:], smas[-3:], strict=True))
    tested_support = any(
        s is not None and _dec(b["low"]) <= s * (Decimal(1) + band) for b, s in recent
    )
    tested_resist = any(
        s is not None and _dec(b["high"]) >= s * (Decimal(1) - band) for b, s in recent
    )
    prev_sma = smas[-2]
    reclaimed_up = last_close >= last_open or (
        prev_sma is not None and _dec(prev_bar["close"]) <= prev_sma
    )
    rejected_down = last_close <= last_open or (
        prev_sma is not None and _dec(prev_bar["close"]) >= prev_sma
    )

    if dist_pct > max_extension_pct:
        pb_state = "OVEREXTENDED_UP"
    elif dist_pct < -max_extension_pct:
        pb_state = "OVEREXTENDED_DOWN"
    elif last_close > last_sma and tested_support and reclaimed_up:
        pb_state = "PULLBACK_RECLAIM_LONG"
    elif last_close < last_sma and tested_resist and rejected_down:
        pb_state = "PULLBACK_REJECT_SHORT"
    else:
        pb_state = "NEUTRAL"

    # Volume ratio vs prior 20 bars
    hist_vols = [max(D0, _dec(b.get("volume") or 0)) for b in bars[-21:-1]]
    avg_vol = sum(hist_vols, D0) / Decimal(len(hist_vols)) if hist_vols else D0
    vol_ratio20 = (last_vol / avg_vol).quantize(Q2) if avg_vol > 0 else None

    # Bollinger x Keltner Squeeze detection
    tr = _bar_true_ranges(bars)
    atr_win = min(14, len(tr))
    atr14 = sum(tr[-atr_win:], D0) / Decimal(atr_win) if atr_win > 0 else D0
    atr_prev = sum(tr[-(atr_win + 1) : -1], D0) / Decimal(atr_win) if len(tr) > atr_win else atr14
    std_cur = _stddev_dec(closes[-ma_window:])
    std_prev = _stddev_dec(closes[-(ma_window + 1) : -1]) if len(closes) >= ma_window + 1 else None
    kc_mult = Decimal("1.5")
    squeeze_on = bool(std_cur is not None and atr14 > 0 and (D2 * std_cur) < (kc_mult * atr14))
    prev_squeeze = bool(std_prev is not None and atr_prev > 0 and (D2 * std_prev) < (kc_mult * atr_prev))
    prev_high = _dec(prev_bar["high"])
    squeeze_breakout = bool(
        prev_squeeze
        and std_cur is not None
        and last_close > (last_sma + D2 * std_cur)
        and last_close > prev_high
        and last_close > last_open
        and vol_ratio20 is not None
        and vol_ratio20 >= Decimal("1.50")
    )

    # RSI(14) & Swing Divergence
    rsis = _dict_rsi_series(closes, 14)
    rsi_cur = rsis[-1]
    rsi_div: str | None = None
    if rsi_cur is not None and len(bars) >= 25:
        swing_idx = range(len(bars) - 20, len(bars) - 4)
        piv_lo_i = min(swing_idx, key=lambda i: _dec(bars[i]["low"]))
        piv_hi_i = max(swing_idx, key=lambda i: _dec(bars[i]["high"]))
        r_lo_piv, r_hi_piv = rsis[piv_lo_i], rsis[piv_hi_i]
        piv_lo_px = _dec(bars[piv_lo_i]["low"])
        piv_hi_px = _dec(bars[piv_hi_i]["high"])
        if (
            r_lo_piv is not None
            and r_lo_piv <= Decimal("40")
            and min(last_low, _dec(prev_bar["low"])) <= piv_lo_px * Decimal("1.005")
            and rsi_cur >= r_lo_piv + Decimal("4")
            and rsi_cur < Decimal("58")
        ):
            rsi_div = "BULL_DIV"
        elif (
            r_hi_piv is not None
            and r_hi_piv >= Decimal("60")
            and max(last_high, _dec(prev_bar["high"])) >= piv_hi_px * Decimal("0.995")
            and rsi_cur <= r_hi_piv - Decimal("4")
            and rsi_cur > Decimal("42")
        ):
            rsi_div = "BEAR_DIV"

    vwap_val: str | None = None
    vwap_dist_pct: str | None = None
    above_vwap: bool | None = None
    vwap_confluence_long = False
    orb_30m: dict | None = None
    if timeframe in ("5m", "1m"):
        vw_list = vwap_series(bars)
        vwap_val = vw_list[-1]
        if vwap_val is not None and Decimal(vwap_val) > 0:
            vw_d = Decimal(vwap_val)
            above_vwap = last_close > vw_d
            vwap_dist_pct = str(((last_close / vw_d - Decimal(1)) * D100).quantize(Q2))
            tested_vwap = any(_dec(b["low"]) <= vw_d * (Decimal(1) + band) for b in bars[-2:])
            vwap_confluence_long = bool(
                last_close > vw_d
                and tested_vwap
                and last_close >= last_open
                and vol_ratio20 is not None
                and vol_ratio20 >= Decimal("1.20")
            )
        if timeframe == "5m":
            orb_30m = compute_orb_30m(
                bars,
                vol_ratio20=vol_ratio20,
                dist_sma20_pct=dist_pct,
                max_extension_pct=max_extension_pct,
            )

    return {
        "timeframe": timeframe,
        "available": True,
        "bar_count": n,
        "asof": _bar_time(last_bar),
        "close": str(last_close.quantize(Q2)),
        "sma20": str(last_sma.quantize(Q2)),
        "dist_sma20_pct": str(dist_pct),
        "slope_pct": str(slope_pct),
        "bias": bias,
        "pullback_state": pb_state,
        "vol_ratio20": str(vol_ratio20) if vol_ratio20 is not None else None,
        "squeeze_on": squeeze_on,
        "squeeze_breakout": squeeze_breakout,
        "rsi14": str(rsi_cur.quantize(Q2)) if rsi_cur is not None else None,
        "rsi_divergence": rsi_div,
        "reclaim_candle": bool(last_close > last_open and reclaimed_up),
        "vwap": vwap_val,
        "above_vwap": above_vwap,
        "vwap_dist_pct": vwap_dist_pct,
        "vwap_confluence_long": vwap_confluence_long,
        "orb_30m": orb_30m,
    }


def _has_confirmed_rsi_bull_div(h1: dict, m5: dict, min_vol_ratio: Decimal = Decimal("0.75")) -> bool:
    if not (h1.get("rsi_divergence") == "BULL_DIV" or m5.get("rsi_divergence") == "BULL_DIV"):
        return False
    if not m5.get("reclaim_candle"):
        return False
    vr = m5.get("vol_ratio20")
    if vr is None:
        return True
    try:
        return Decimal(str(vr)) >= min_vol_ratio
    except Exception:
        return False


def _collect_active_setups(
    d1: dict,
    h1: dict,
    m5: dict,
    *,
    min_div_vol_ratio: Decimal = Decimal("0.75"),
) -> list[str]:
    if not d1["available"] or not h1["available"] or not m5["available"]:
        return []
    b1d, b1h, p5m = d1["bias"], h1["bias"], m5["pullback_state"]
    overextended = p5m == "OVEREXTENDED_UP"
    setups: list[str] = []
    if b1d == "BULL" and b1h == "BULL" and p5m == "PULLBACK_RECLAIM_LONG":
        setups.append("MTF_PULLBACK_LONG")
    if b1d == "BULL" and b1h == "BULL" and not overextended and m5.get("vwap_confluence_long"):
        setups.append("MTF_VWAP_CONFLUENCE")
    if b1d == "BULL" and b1h != "BEAR" and not overextended and (m5.get("orb_30m") or {}).get("breakout"):
        setups.append("ORB_30M_BREAKOUT")
    if b1d != "BEAR" and (h1.get("squeeze_breakout") or (b1h == "BULL" and m5.get("squeeze_breakout"))):
        setups.append("MTF_VOL_SQUEEZE_BREAKOUT")
    if _has_confirmed_rsi_bull_div(h1, m5, min_div_vol_ratio):
        setups.append("MTF_RSI_BULL_DIV")
    return setups


def _alignment_summary(
    symbol: str,
    d1: dict,
    h1: dict,
    m5: dict,
    *,
    min_div_vol_ratio: Decimal = Decimal("0.75"),
) -> tuple[str, str | None, str]:
    if not d1["available"] or not h1["available"] or not m5["available"]:
        missing = [tf for tf, info in (("1D", d1), ("1H", h1), ("5m", m5)) if not info["available"]]
        return (
            "INSUFFICIENT_DATA",
            None,
            f"{symbol} 多週期資料不足（缺少 {', '.join(missing)} 20MA 足夠 K 棒）",
        )

    b1d, b1h, b5m = d1["bias"], h1["bias"], m5["bias"]
    p5m = m5["pullback_state"]

    if b1d == "BULL" and b1h == "BULL" and p5m == "PULLBACK_RECLAIM_LONG":
        return (
            "PULLBACK_LONG",
            "MTF_PULLBACK_LONG",
            (
                f"{symbol} 日線與 1H 皆站上 20MA（順勢多頭），5m 回踩 20MA 獲支撐站穩 "
                f"(乖離 {m5['dist_sma20_pct']}%)"
            ),
        )
    if b1d == "BULL" and b1h == "BULL" and p5m == "OVEREXTENDED_UP":
        return (
            "OVEREXTENDED",
            None,
            (
                f"{symbol} 1D/1H 多頭共振，但 5m 乖離 {m5['dist_sma20_pct']}% 過高，避免追高"
            ),
        )
    if b1d == "BULL" and b1h == "BULL" and m5.get("vwap_confluence_long"):
        return (
            "VWAP_CONFLUENCE",
            "MTF_VWAP_CONFLUENCE",
            (
                f"{symbol} 1D/1H 多頭順勢，5m 回踩當日 VWAP ({m5.get('vwap')}) 獲帶量支撐站穩 "
                f"(量比 {m5.get('vol_ratio20') or '—'}x)"
            ),
        )
    orb = m5.get("orb_30m") or {}
    if b1d == "BULL" and b1h != "BEAR" and orb.get("breakout"):
        return (
            "ORB_BREAKOUT",
            "ORB_30M_BREAKOUT",
            (
                f"{symbol} 突破開盤 30m 高點 {orb.get('orh')}（量比 {m5.get('vol_ratio20') or '—'}x），"
                f"1D/1H 順勢確認"
            ),
        )
    if b1d != "BEAR" and (h1.get("squeeze_breakout") or (b1h == "BULL" and m5.get("squeeze_breakout"))):
        tf_hit = "1H" if h1.get("squeeze_breakout") else "5m"
        return (
            "SQUEEZE_BREAKOUT",
            "MTF_VOL_SQUEEZE_BREAKOUT",
            f"{symbol} {tf_hit} 布林×肯特納波動壓縮帶量突破，且日線未偏空",
        )
    if _has_confirmed_rsi_bull_div(h1, m5, min_div_vol_ratio):
        tf_hit = "1H" if h1.get("rsi_divergence") == "BULL_DIV" else "5m"
        return (
            "RSI_DIVERGENCE",
            "MTF_RSI_BULL_DIV",
            f"{symbol} {tf_hit} 出現 RSI 底背離且 5m 收紅確認反彈動能",
        )
    if b1d == "BULL" and b1h == "BULL" and b5m == "BULL":
        return (
            "ALIGNED_BULL",
            None,
            f"{symbol} 1D/1H/5m 三週期皆站上 20MA（多頭排列）",
        )
    if b1d == "BEAR" and b1h == "BEAR" and b5m == "BEAR":
        return (
            "ALIGNED_BEAR",
            None,
            f"{symbol} 1D/1H/5m 三週期皆位於 20MA 之下（空頭趨勢）",
        )
    if (b1d == "BEAR" and b5m == "BULL") or (b1d == "BULL" and b5m == "BEAR"):
        return (
            "COUNTER_TREND",
            None,
            f"{symbol} 5m（{b5m}）與日線 20MA（{b1d}）逆向，留意假訊號風險",
        )
    return (
        "CHOPPY",
        None,
        f"{symbol} 多週期未共振（1D={b1d}, 1H={b1h}, 5m={b5m}）",
    )


def analyze_mtf(
    symbol: str,
    daily_bars: Sequence[Bar],
    h1_bars: Sequence[dict],
    m5_bars: Sequence[dict],
    *,
    cfg: dict | None = None,
    as_of_utc: dt.datetime | None = None,
    h1_meta: dict | None = None,
    m5_meta: dict | None = None,
) -> dict:
    """Evaluate 1D + 1H + 5m 20MA resonance, VWAP confluence, ORB 30m, Squeeze, and RSI divergence."""
    sym = symbol.upper()
    mcfg = (cfg or {}).get("mtf", {})
    ma_window = int(mcfg.get("ma_window", 20))
    band_pct = Decimal(str(mcfg.get("pullback_band_pct", 0.45)))
    ext_pct = Decimal(str(mcfg.get("max_5m_extension_pct", 1.50)))
    min_div_vol_ratio = Decimal(str(mcfg.get("min_rsi_div_vol_ratio", "0.75")))

    d1 = analyze_timeframe(
        daily_to_dicts(daily_bars),
        "1d",
        ma_window=ma_window,
        pullback_band_pct=band_pct,
        max_extension_pct=ext_pct,
    )
    h1 = analyze_timeframe(
        h1_bars,
        "1h",
        ma_window=ma_window,
        pullback_band_pct=band_pct,
        max_extension_pct=ext_pct,
    )
    m5 = analyze_timeframe(
        m5_bars,
        "5m",
        ma_window=ma_window,
        pullback_band_pct=band_pct,
        max_extension_pct=ext_pct,
    )
    alignment, setup_code, summary_zh = _alignment_summary(sym, d1, h1, m5, min_div_vol_ratio=min_div_vol_ratio)
    active_setups = _collect_active_setups(d1, h1, m5, min_div_vol_ratio=min_div_vol_ratio)

    sources = {
        "1d": "massive_daily_cache" if daily_bars else "unavailable",
        "1h": (h1_meta or {}).get("source") or ("cached" if h1_bars else "unavailable"),
        "5m": (m5_meta or {}).get("source") or ("cached" if m5_bars else "unavailable"),
    }
    delayed = bool((h1_meta or {}).get("delayed") or (m5_meta or {}).get("delayed"))
    ts = (as_of_utc or settings.utcnow()).astimezone(dt.timezone.utc).isoformat(timespec="seconds")

    return {
        "symbol": sym,
        "as_of_utc": ts,
        "ma_window": ma_window,
        "alignment": alignment,
        "setup_code": setup_code,
        "active_setups": active_setups,
        "summary_zh": summary_zh,
        "sources": sources,
        "delayed": delayed,
        "timeframes": {"1d": d1, "1h": h1, "5m": m5},
    }


def _to_utc_iso(ts_val) -> str:
    if hasattr(ts_val, "to_pydatetime"):
        ts_val = ts_val.to_pydatetime()
    if isinstance(ts_val, dt.datetime):
        if ts_val.tzinfo is None:
            ts_val = ts_val.replace(tzinfo=settings.NY)
        return ts_val.astimezone(dt.timezone.utc).isoformat(timespec="seconds")
    return settings.parse_utc(str(ts_val)).isoformat(timespec="seconds")


def fetch_yf_bars(symbol: str, timeframe: str) -> IntradayBarsResult:
    """Fetch delayed 1h or 5m historical bars via yfinance (read-only chart/MTF fallback)."""
    sym = release_guard.assert_allowed(symbol, context="mtf.fetch_yf_bars")
    tf = timeframe.lower()
    now_s = settings.utcnow().isoformat(timespec="seconds")
    if tf not in _YF_SPEC:
        return IntradayBarsResult(sym, tf, False, True, "yfinance_intraday", "America/New_York", now_s, f"不支援的週期 {tf}", [])
    period, interval = _YF_SPEC[tf]
    try:
        import yfinance as yf

        hist = yf.Ticker(sym).history(period=period, interval=interval, prepost=False, auto_adjust=False)
        if hist is None or hist.empty:
            return IntradayBarsResult(
                sym, tf, False, True, "yfinance_intraday", "America/New_York", now_s, f"yfinance 無 {sym} {tf} 資料", []
            )
        # Flatten MultiIndex columns if returned by newer yfinance
        if getattr(hist.columns, "nlevels", 1) > 1:
            hist = hist.copy()
            hist.columns = [c[0] if isinstance(c, tuple) else c for c in hist.columns]
        bars: list[dict] = []
        for idx, row in hist.iterrows():
            o, h, lo, c = row.get("Open"), row.get("High"), row.get("Low"), row.get("Close")
            if o is None or h is None or lo is None or c is None:
                continue
            if any(str(x) == "nan" for x in (o, h, lo, c)):
                continue
            vol_raw = row.get("Volume", 0)
            vol_int = 0 if vol_raw is None or str(vol_raw) == "nan" else max(0, int(float(vol_raw)))
            bars.append(
                {
                    "bar_utc": _to_utc_iso(idx),
                    "open": str(Decimal(str(round(float(o), 4)))),
                    "high": str(Decimal(str(round(float(h), 4)))),
                    "low": str(Decimal(str(round(float(lo), 4)))),
                    "close": str(Decimal(str(round(float(c), 4)))),
                    "volume": str(vol_int),
                }
            )
        if not bars:
            return IntradayBarsResult(
                sym, tf, False, True, "yfinance_intraday", "America/New_York", now_s, f"yfinance {sym} {tf} 有效 K 棒為空", []
            )
        return IntradayBarsResult(sym, tf, True, True, "yfinance_intraday", "America/New_York", now_s, "", bars)
    except Exception as exc:
        return IntradayBarsResult(
            sym, tf, False, True, "yfinance_intraday", "America/New_York", now_s, f"yfinance {tf} 取得失敗 ({exc})", []
        )
