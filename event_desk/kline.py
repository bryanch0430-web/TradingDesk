"""Daily K-line features and pattern alerts for one symbol.

Point in time: everything for bar t uses bars up to and including t only. Alerts describe the
fund's own price chart: a BULL alert on an inverse fund (e.g. SOXS) is bearish for its index.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Sequence

from event_desk.data import Bar

MIN_BARS = 60
D0, D2, D100 = Decimal(0), Decimal(2), Decimal(100)
Q = Decimal("0.01")


def sma(xs: Sequence[Decimal], n: int) -> Decimal | None:
    return sum(xs[-n:], D0) / n if len(xs) >= n else None


def true_ranges(bars: Sequence[Bar]) -> list[Decimal]:
    out = []
    for i, b in enumerate(bars):
        if i == 0:
            out.append(b.h - b.lo)
        else:
            pc = bars[i - 1].c
            out.append(max(b.h - b.lo, abs(b.h - pc), abs(b.lo - pc)))
    return out


def _stddev(xs: Sequence[Decimal]) -> Decimal | None:
    if not xs:
        return None
    n = Decimal(len(xs))
    mean = sum(xs, D0) / n
    var = sum(((x - mean) * (x - mean) for x in xs), D0) / n
    return var.sqrt() if var > 0 else D0


def rsi_series(closes: Sequence[Decimal], n: int = 14) -> list[Decimal | None]:
    """Point-in-time Wilder RSI series aligned 1:1 with `closes`."""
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


def rsi(closes: Sequence[Decimal], n: int = 14) -> Decimal | None:
    """Wilder RSI."""
    if len(closes) < n + 1:
        return None
    return rsi_series(closes, n)[-1]


def _pct(a: Decimal, b: Decimal) -> Decimal:
    return ((a / b - 1) * D100).quantize(Q)


def analyze(bars: Sequence[Bar]) -> dict | None:
    """Features and alerts for the last bar; None when there are too few bars."""
    if len(bars) < MIN_BARS:
        return None
    b, p, pp = bars[-1], bars[-2], bars[-3]
    closes = [x.c for x in bars]
    tr = true_ranges(bars)
    atr = sum(tr[-14:], D0) / 14
    atr_prev = sum(tr[-15:-1], D0) / 14
    s20, s50, s200 = sma(closes, 20), sma(closes, 50), sma(closes, 200)
    s20_prev, s50_prev = sma(closes[:-1], 20), sma(closes[:-1], 50)
    std20 = _stddev(closes[-20:])
    std20_prev = _stddev(closes[-21:-1])
    rsis = rsi_series(closes, 14)
    r = rsis[-1]
    vol_avg = sum((x.v for x in bars[-21:-1]), D0) / 20
    hi20 = max(x.h for x in bars[-21:-1])
    lo20 = min(x.lo for x in bars[-21:-1])
    body, rng = abs(b.c - b.o), b.h - b.lo
    upper, lower = b.h - max(b.o, b.c), min(b.o, b.c) - b.lo
    ranges7 = [x.h - x.lo for x in bars[-7:]]
    kc_mult = Decimal("1.5")
    cur_in_squeeze = bool(std20 is not None and atr > 0 and (D2 * std20) < (kc_mult * atr))
    prev_in_squeeze = bool(std20_prev is not None and atr_prev > 0 and (D2 * std20_prev) < (kc_mult * atr_prev))
    alerts: list[dict] = []

    def add(code: str, bias: str, detail: str) -> None:
        alerts.append({"code": code, "bias": bias, "detail": detail})

    if b.c > hi20:
        add("BREAKOUT_20D", "BULL", f"close {b.c} above the prior 20-day high {hi20}")
    if b.c < lo20:
        add("BREAKDOWN_20D", "BEAR", f"close {b.c} below the prior 20-day low {lo20}")
    if b.o - p.c >= atr_prev:
        add("GAP_UP", "BULL", f"open {b.o} vs prior close {p.c}; gap >= 1 ATR ({atr_prev.quantize(Q)})")
    if p.c - b.o >= atr_prev:
        add("GAP_DOWN", "BEAR", f"open {b.o} vs prior close {p.c}; gap >= 1 ATR ({atr_prev.quantize(Q)})")
    if p.c < p.o and b.c > b.o and b.o <= p.c and b.c >= p.o:
        add("BULL_ENGULFING", "BULL", "up bar engulfs the prior down bar's body")
    if p.c > p.o and b.c < b.o and b.o >= p.c and b.c <= p.o:
        add("BEAR_ENGULFING", "BEAR", "down bar engulfs the prior up bar's body")
    if rng > 0 and lower >= D2 * body and lower * 2 >= rng and upper * 4 <= rng and b.c < closes[-6]:
        add("HAMMER", "BULL", "long lower shadow after a 5-day decline")
    if rng > 0 and upper >= D2 * body and upper * 2 >= rng and lower * 4 <= rng and b.c > closes[-6]:
        add("SHOOTING_STAR", "BEAR", "long upper shadow after a 5-day advance")
    if b.h <= p.h and b.lo >= p.lo:
        add("INSIDE_BAR", "NEUTRAL", "range inside the prior bar")
    if all(rng < x for x in ranges7[:-1]):
        add("NR7", "NEUTRAL", "narrowest range of the last 7 bars")
    if vol_avg > 0 and b.v >= D2 * vol_avg:
        add("VOLUME_SURGE", "NEUTRAL", f"volume {(b.v / vol_avg).quantize(Q)}x the 20-day average")
    if s50 is not None and s50_prev is not None:
        if p.c <= s50_prev and b.c > s50:
            add("SMA50_CROSS_UP", "BULL", f"close crossed above the 50-day average {s50.quantize(Q)}")
        if p.c >= s50_prev and b.c < s50:
            add("SMA50_CROSS_DOWN", "BEAR", f"close crossed below the 50-day average {s50.quantize(Q)}")
    if r is not None and r < 30:
        add("RSI_OVERSOLD", "BULL", f"RSI14 {r.quantize(Q)}")
    if r is not None and r > 70:
        add("RSI_OVERBOUGHT", "BEAR", f"RSI14 {r.quantize(Q)}")
    if closes[-1] > closes[-2] > closes[-3] > closes[-4]:
        add("THREE_UP", "BULL", "three higher closes in a row")
    if closes[-1] < closes[-2] < closes[-3] < closes[-4]:
        add("THREE_DOWN", "BEAR", "three lower closes in a row")

    # Advanced setups: Bollinger x Keltner Squeeze Breakout, Inside-Bar/NR7 Expansion, Spring Reclaim, RSI Divergence
    if (
        prev_in_squeeze
        and s20 is not None
        and std20 is not None
        and s20_prev is not None
        and b.c > s20 + D2 * std20
        and b.c > p.h
        and b.c > b.o
        and vol_avg > 0
        and b.v >= Decimal("1.5") * vol_avg
    ):
        bb_up = (s20 + D2 * std20).quantize(Q)
        add("VOL_SQUEEZE_BREAKOUT", "BULL", f"BB squeezed inside Keltner broke above {bb_up} on volume")

    p_inside = p.h <= pp.h and p.lo >= pp.lo
    p_ranges7 = [x.h - x.lo for x in bars[-8:-1]]
    p_nr7 = all((p.h - p.lo) < x for x in p_ranges7[:-1])
    ref_hi = pp.h if p_inside else p.h
    if (p_inside or p_nr7) and b.c > ref_hi and b.c > b.o and vol_avg > 0 and b.v >= Decimal("1.2") * vol_avg:
        kind = "INSIDE_BAR" if p_inside else "NR7"
        add("INSIDE_BAR_BREAKOUT", "BULL", f"closed {b.c} above prior {kind} high {ref_hi} with volume")

    if (
        b.lo < lo20
        and b.c > lo20
        and b.c > b.o
        and rng > 0
        and (b.c - b.lo) >= Decimal("0.6") * rng
        and (vol_avg <= 0 or b.v >= vol_avg)
    ):
        add("SPRING_RECLAIM", "BULL", f"swept below 20D low {lo20} ({b.lo}) and reclaimed {b.c}")

    swing_idx = range(len(bars) - 20, len(bars) - 4)
    piv_lo_i = min(swing_idx, key=lambda i: bars[i].lo)
    piv_hi_i = max(swing_idx, key=lambda i: bars[i].h)
    r_lo_piv, r_hi_piv = rsis[piv_lo_i], rsis[piv_hi_i]
    if (
        r is not None
        and r_lo_piv is not None
        and r_lo_piv <= Decimal("38")
        and min(b.lo, p.lo) <= bars[piv_lo_i].lo * Decimal("1.005")
        and r >= r_lo_piv + Decimal("5")
        and r < Decimal("55")
        and b.c > b.o
    ):
        add("RSI_BULL_DIVERGENCE", "BULL", f"RSI14 higher ({r.quantize(Q)} vs {r_lo_piv.quantize(Q)}) near low")
    if (
        r is not None
        and r_hi_piv is not None
        and r_hi_piv >= Decimal("62")
        and max(b.h, p.h) >= bars[piv_hi_i].h * Decimal("0.995")
        and r <= r_hi_piv - Decimal("5")
        and r > Decimal("45")
        and b.c < b.o
    ):
        add("RSI_BEAR_DIVERGENCE", "BEAR", f"RSI14 lower ({r.quantize(Q)} vs {r_hi_piv.quantize(Q)}) near high")

    if s20 is not None and s50 is not None and b.c > s20 > s50:
        trend = "UP"
    elif s20 is not None and s50 is not None and b.c < s20 < s50:
        trend = "DOWN"
    else:
        trend = "MIXED"
    hi_all = max(x.h for x in bars[-252:])
    features = {
        "close": str(b.c),
        "chg_1d_pct": str(_pct(b.c, p.c)),
        "chg_5d_pct": str(_pct(b.c, closes[-6])),
        "chg_20d_pct": str(_pct(b.c, closes[-21])),
        "sma20": str(s20.quantize(Q)) if s20 is not None else None,
        "sma50": str(s50.quantize(Q)) if s50 is not None else None,
        "sma200": str(s200.quantize(Q)) if s200 is not None else None,
        "atr14_pct": str((atr / b.c * D100).quantize(Q)),
        "rsi14": str(r.quantize(Q)) if r is not None else None,
        "vol_ratio20": str((b.v / vol_avg).quantize(Q)) if vol_avg > 0 else None,
        "off_52w_high_pct": str(_pct(b.c, hi_all)),
        "squeeze_on": cur_in_squeeze,
        "trend": trend,
    }
    return {"asof": b.d.isoformat(), "features": features, "alerts": alerts}
