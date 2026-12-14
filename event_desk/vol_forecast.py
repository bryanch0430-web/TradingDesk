"""Daily-volatility forecast for the desk universe: a fixed-weight blend of three smoothers ("ewma_mix3").

    variance_h = w_h[0] * EWMA_span5(V) + w_h[1] * mean(V over the window) + w_h[2] * EWMA_span22(r^2)

V is a daily variance proxy from OHLC bars (overnight log gap squared + Garman-Klass open-to-close); r is the
close-to-close log return. The weights were fitted once on 2007-2019 history of 22 leveraged / inverse / 1x funds
and are constants here: nothing is estimated at runtime and nothing is per-symbol.

Evidence (reports/vol_forecast_confirmation_2026-12-15.md): pre-registered, scored once on 2020-01 .. 2025-10.
QLIKE loss vs the desk's 20-day close-to-close variance: 0.81 (1 day ahead) and 0.71 (5 days ahead); vs EWMA(0.94) of
the same proxy: 0.89 and 0.83. Weak spots: gold / silver funds gain little, and the four crypto funds had too little
history to judge (5-day forecasts were worse than a plain EWMA on the little there was).

Point-in-time: a forecast as of date t uses bars up to t only. Read-only; no network. Nasdaq-100-linked symbols are
never used (release_guard). Used by analytics.symbol_vol_profile, where it can only cut a suggested size.
"""

from __future__ import annotations

import datetime as dt
import math
from collections.abc import Mapping, Sequence

import numpy as np

from event_desk import release_guard
from event_desk.data import Bar

MODEL = "ewma_mix3 (fit 2007-2019)"
# [EWMA span 5 of V, window mean of V, EWMA span 22 of r^2]; fitted on bars <= 2019-12-31, pooled, QLIKE.
WEIGHTS = {
    1: (0.5152102742616043, 0.1491539930086605, 0.335375590862488),
    5: (0.5017459417319351, 0.19672728857132213, 0.3303674064790931),
}
SPAN_FAST = 5
SPAN_SLOW = 22
MAX_WINDOW = 290  # bars used per symbol, newest last (the window the weights were tested with)
MIN_VALID = 21  # valid variance values needed for a forecast
FULL_WINDOW = 250  # fewer bars than this: the forecast is flagged short_history (not tested there)
VAR_FLOOR = 1e-8  # (0.01% a day)^2
MAX_LOG_GAP = 1.0  # an overnight log gap beyond this (x2.7 / -63%) is treated as bad data and skipped
_GK_K = 2 * math.log(2) - 1


def daily_variances(bars: Sequence[Bar]) -> tuple[list[dt.date], np.ndarray, np.ndarray]:
    """(dates, OHLC variance proxy, squared close-to-close log return) for the valid bars from the second bar on.
    Skipped: non-positive prices, high <= low, open or close outside [low, high], |overnight log gap| > MAX_LOG_GAP."""
    dates: list[dt.date] = []
    vs: list[float] = []
    r2s: list[float] = []
    for prev, cur in zip(bars, bars[1:], strict=False):
        o, h, lo, c, pc = (float(x) for x in (cur.o, cur.h, cur.lo, cur.c, prev.c))
        tol = 1e-6 * abs(c)
        if min(o, h, lo, c, pc) <= 0 or h <= lo or not (lo - tol <= o <= h + tol) or not (lo - tol <= c <= h + tol):
            continue
        o, c2 = min(max(o, lo), h), min(max(c, lo), h)
        gap = math.log(o / pc)
        if abs(gap) > MAX_LOG_GAP:
            continue
        gk = 0.5 * math.log(h / lo) ** 2 - _GK_K * math.log(c2 / o) ** 2
        dates.append(cur.d)
        vs.append(max(VAR_FLOOR, gap * gap + max(0.0, gk)))
        r2s.append(math.log(c / pc) ** 2)
    return dates, np.asarray(vs), np.asarray(r2s)


def _ewma(x: np.ndarray, span: int) -> float:
    lam = 1.0 - 2.0 / (span + 1.0)
    k = lam ** np.arange(len(x) - 1, -1, -1.0)
    return float(k @ x / k.sum())


def forecast_variance(bars: Sequence[Bar], horizon: int) -> float | None:
    """Forecast of the average daily variance over the next `horizon` trading days (1 or 5), or None."""
    if horizon not in WEIGHTS:
        raise ValueError(f"unsupported horizon {horizon}; use one of {sorted(WEIGHTS)}")
    _, v, r2 = daily_variances(list(bars)[-MAX_WINDOW:])
    if len(v) < MIN_VALID:
        return None
    w = WEIGHTS[horizon]
    f = w[0] * _ewma(v, SPAN_FAST) + w[1] * float(v.mean()) + w[2] * _ewma(r2, SPAN_SLOW)
    return max(VAR_FLOOR, f) if math.isfinite(f) and f > 0 else None


def forecast_universe(bars_by_symbol: Mapping[str, Sequence[Bar]], as_of_date: dt.date) -> dict[str, dict]:
    """Per symbol: 1-day and 5-day daily-vol forecasts (in %) as of as_of_date, from bars up to that date only."""
    out: dict[str, dict] = {}
    for sym, bars in sorted(bars_by_symbol.items()):
        if release_guard.is_excluded(sym):
            continue
        cut = [b for b in bars if b.d <= as_of_date][-MAX_WINDOW:]
        if not cut:
            continue
        row: dict = {"model": MODEL, "asof_bar": cut[-1].d.isoformat(), "bars_used": len(cut), "short_history": len(cut) < FULL_WINDOW}
        for h in sorted(WEIGHTS):
            var = forecast_variance(cut, h)
            row[f"vol_{h}d_pct"] = round(math.sqrt(var) * 100, 2) if var else None
        out[sym] = row
    return out
