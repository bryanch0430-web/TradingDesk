"""Base components (PATTERNS_SPEC.md v0.4 section 5).

Every function works on bars already adjusted as of t (``bars.adjust_as_of``) and uses only the window
ending at t: the last 252 bars dated <= t. Recursive indicators are seeded inside that window (simple
mean of its first n values) and recursed to t, so a value depends only on those 252 bars and never on
where the local cache starts. Intermediate values are not quantized; returned values are (prices to
0.0001, ratios to 0.000001), and every decision is a comparison of quantized values.

Insufficient bars: an output is ``None`` when the window holds fewer bars than it needs (SMA/EMA/ATR n
need n bars; hi_52w and tt need 252; vol_ratio 51; vol_dryup 50; nr7 7; squeeze 20). No other value is
substituted. This is the step-3 reading of spec section 5 "無法計算的元件填空值", pending user confirmation.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

from patterns_core.bars import WINDOW_BARS, Bar, Split, adjust_as_of, window
from patterns_core.numeric import in_context, q_price, q_ratio

# Fixed constants (PATTERNS_SPEC.md section 9.2) used by the components. The remaining section 9.2
# constants (Pocket Pivot look-back, 2R/3R targets, missing-bar tolerance) belong to step 4.
SMA_LENGTHS = (50, 150, 200)
EMA_LENGTHS = (10, 21, 20)
ATR_LENGTHS = (14, 20)
TT_HIGH_FRACTION = Decimal("0.75")
VOL_AVG_BARS = 50
DRYUP_SHORT_BARS = 10
DRYUP_LONG_BARS = 50
NR_BARS = 7
BB_BARS = 20
BB_MULT = Decimal("2.0")
KC_EMA_BARS = 20
KC_ATR_BARS = 20
KC_MULT = Decimal("1.5")


def _mean(values: Sequence[Decimal]) -> Decimal:
    return sum(values, Decimal(0)) / len(values)


@in_context
def sma(values: Sequence[Decimal], n: int) -> Decimal | None:
    return None if len(values) < n else _mean(values[-n:])


@in_context
def ema_series(values: Sequence[Decimal], n: int) -> list[Decimal | None]:
    out: list[Decimal | None] = [None] * len(values)
    if len(values) < n:
        return out
    alpha = Decimal(2) / Decimal(n + 1)
    e = _mean(values[:n])
    out[n - 1] = e
    for i in range(n, len(values)):
        e = e + alpha * (values[i] - e)
        out[i] = e
    return out


def ema(values: Sequence[Decimal], n: int) -> Decimal | None:
    return ema_series(values, n)[-1] if len(values) >= n else None


@in_context
def true_ranges(bars: Sequence[Bar]) -> list[Decimal]:
    trs: list[Decimal] = []
    for i, b in enumerate(bars):
        if i == 0:
            trs.append(b.high - b.low)
        else:
            pc = bars[i - 1].close
            trs.append(max(b.high - b.low, abs(b.high - pc), abs(b.low - pc)))
    return trs


@in_context
def atr_series(bars: Sequence[Bar], n: int) -> list[Decimal | None]:
    trs = true_ranges(bars)
    out: list[Decimal | None] = [None] * len(trs)
    if len(trs) < n:
        return out
    a = _mean(trs[:n])
    out[n - 1] = a
    for i in range(n, len(trs)):
        a = (a * (n - 1) + trs[i]) / n
        out[i] = a
    return out


def atr(bars: Sequence[Bar], n: int) -> Decimal | None:
    return atr_series(bars, n)[-1] if len(bars) >= n else None


def hi_52w(bars: Sequence[Bar]) -> Decimal | None:
    return None if len(bars) < WINDOW_BARS else max(b.high for b in bars[-WINDOW_BARS:])


@in_context
def trend_template(
    close: Decimal | None,
    sma50: Decimal | None,
    sma150: Decimal | None,
    sma200: Decimal | None,
    high_52w: Decimal | None,
) -> bool | None:
    if None in (close, sma50, sma150, sma200, high_52w):
        return None
    c, s50, s150, s200 = q_price(close), q_price(sma50), q_price(sma150), q_price(sma200)
    return c > s50 > s150 > s200 and c >= q_price(TT_HIGH_FRACTION * high_52w)


@in_context
def vol_ratio(bars: Sequence[Bar]) -> Decimal | None:
    if len(bars) < VOL_AVG_BARS + 1:
        return None
    base = _mean([b.volume for b in bars[-VOL_AVG_BARS - 1 : -1]])
    return None if base == 0 else q_ratio(bars[-1].volume / base)


@in_context
def vol_dryup(bars: Sequence[Bar]) -> Decimal | None:
    if len(bars) < DRYUP_LONG_BARS:
        return None
    long = _mean([b.volume for b in bars[-DRYUP_LONG_BARS:]])
    short = _mean([b.volume for b in bars[-DRYUP_SHORT_BARS:]])
    return None if long == 0 else q_ratio(short / long)


@in_context
def nr7(bars: Sequence[Bar]) -> bool | None:
    if len(bars) < NR_BARS:
        return None
    ranges = [q_price(b.high - b.low) for b in bars[-NR_BARS:]]
    return all(ranges[-1] < r for r in ranges[:-1])


def squeeze_condition(bb_upper: Decimal, bb_lower: Decimal, kc_upper: Decimal, kc_lower: Decimal) -> bool:
    """Bollinger bands strictly inside the Keltner channel, compared as quantized prices."""
    return q_price(bb_upper) < q_price(kc_upper) and q_price(bb_lower) > q_price(kc_lower)


@in_context
def squeeze_series(bars: Sequence[Bar]) -> list[bool | None]:
    closes = [b.close for b in bars]
    ema20 = ema_series(closes, KC_EMA_BARS)
    atr20 = atr_series(bars, KC_ATR_BARS)
    out: list[bool | None] = [None] * len(bars)
    for i in range(BB_BARS - 1, len(bars)):
        if ema20[i] is None or atr20[i] is None:
            continue
        last = closes[i - BB_BARS + 1 : i + 1]
        m = _mean(last)
        sd = _mean([(c - m) ** 2 for c in last]).sqrt()
        out[i] = squeeze_condition(
            m + BB_MULT * sd, m - BB_MULT * sd, ema20[i] + KC_MULT * atr20[i], ema20[i] - KC_MULT * atr20[i]
        )
    return out


def squeeze_bars(series: Sequence[bool | None]) -> int | None:
    """Consecutive True values ending at t, counted only inside the window."""
    if not series or series[-1] is None:
        return None
    count = 0
    for value in reversed(series):
        if value is not True:
            break
        count += 1
    return count


@dataclass(frozen=True)
class Swing:
    date: dt.date  # the bar that is the swing point
    confirmed_on: dt.date  # the bar swing_k bars later, when it becomes known
    price: Decimal


@in_context
def swing_points(bars: Sequence[Bar], swing_k: int) -> tuple[list[Swing], list[Swing]]:
    """Swing highs and lows confirmed by the last bar given. Bar i needs swing_k bars on each side."""
    if swing_k < 1:
        raise ValueError("swing_k must be at least 1")
    highs: list[Swing] = []
    lows: list[Swing] = []
    hi = [q_price(b.high) for b in bars]
    lo = [q_price(b.low) for b in bars]
    for i in range(swing_k, len(bars) - swing_k):
        around = [j for j in range(i - swing_k, i + swing_k + 1) if j != i]
        if all(hi[i] > hi[j] for j in around):
            highs.append(Swing(bars[i].date, bars[i + swing_k].date, hi[i]))
        if all(lo[i] < lo[j] for j in around):
            lows.append(Swing(bars[i].date, bars[i + swing_k].date, lo[i]))
    return highs, lows


@dataclass(frozen=True)
class Components:
    date: dt.date
    bars_in_window: int
    close: Decimal
    sma50: Decimal | None
    sma150: Decimal | None
    sma200: Decimal | None
    ema10: Decimal | None
    ema20: Decimal | None
    ema21: Decimal | None
    atr14: Decimal | None
    atr20: Decimal | None
    atr_pct: Decimal | None  # v0.11: ATR14 / Close(t), a ratio (unquantized ATR14 over the close)
    hi_52w: Decimal | None
    tt: bool | None
    vol_ratio: Decimal | None
    vol_dryup: Decimal | None
    nr7: bool | None
    squeeze_on: bool | None
    squeeze_bars: int | None


@in_context
def compute(bars: Sequence[Bar], splits: Sequence[Split], t: dt.date) -> Components | None:
    """All components at t, or None when the stock has no bar on t."""
    adjusted = adjust_as_of(bars, splits, t)
    if not adjusted or adjusted[-1].date != t:
        return None
    w = window(adjusted, t)
    closes = [b.close for b in w]
    s50, s150, s200 = (sma(closes, n) for n in SMA_LENGTHS)
    high = hi_52w(w)
    squeeze = squeeze_series(w)
    a14 = atr(w, 14)
    atr_pct = q_ratio(a14 / w[-1].close) if a14 is not None and w[-1].close > 0 else None
    return Components(
        date=t,
        bars_in_window=len(w),
        close=q_price(w[-1].close),
        sma50=q_price(s50),
        sma150=q_price(s150),
        sma200=q_price(s200),
        ema10=q_price(ema(closes, 10)),
        ema20=q_price(ema(closes, 20)),
        ema21=q_price(ema(closes, 21)),
        atr14=q_price(atr(w, 14)),
        atr20=q_price(atr(w, 20)),
        atr_pct=atr_pct,
        hi_52w=q_price(high),
        tt=trend_template(w[-1].close, s50, s150, s200, high),
        vol_ratio=vol_ratio(w),
        vol_dryup=vol_dryup(w),
        nr7=nr7(w),
        squeeze_on=squeeze[-1],
        squeeze_bars=squeeze_bars(squeeze),
    )
