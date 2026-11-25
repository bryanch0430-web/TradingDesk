"""C2 / C3 placebo stop calibration on NON-announcement days - code only.

User decision 2026-11-14: (a) day selection, (b) entry reference price, (c) 09:30-bar handling are
not locked (handed to A). They are parameters here. Do NOT run on real data; do NOT freeze
stop_slippage. Tested with synthetic data only.

Stop window (exit_rule): starts at the opening cross, ends at T_cancel_stop where
  T_moc_deadline = 16:00 - max(T_ib_offset, 10 min) - 15 s ; T_cancel_stop = T_moc_deadline - 45 s
  main version T_ib_offset = 15 min -> 15:44:00 ; alternative 10 min -> 15:49:00 (describe only).
Minute bars use bar START time (Massive t). A bar is inside the window only if
[start, start+60s) lies entirely inside [09:30:00, T_cancel_stop). A bar straddling a boundary that
touches K is UNKNOWN (B round 5). Days with no regular-session minute bars are NO_MINUTE_DATA
(never treated as zero, never replaced by daily bars).
Slippage of a stop hit, positive = adverse:
  VWAP version (cost proxy, B):  dir * (K - vw) / denom
  LOW/HIGH version (A, describe): dir * (K - low) / denom (long) / dir * (K - high) / denom (short)
  denom is a parameter ("P_ENTRY" or "K") - not specified in the spec (flagged).
stop_slippage = max(5 bps, mean of VWAP-version slippage) ; None if no valid observation.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

import numpy as np
import pandas as pd

BPS = 1e-4
FLOOR = 5 * BPS
OPEN_T = dt.time(9, 30)

DAY_SELECTION = ("ALL_NON_ANNOUNCEMENT", "TRIGGER_LIKE")  # (a)
ENTRY_SOURCES = ("MASSIVE_DAILY_OPEN", "YF_DAILY_OPEN", "MINUTE_0930_OPEN")  # (b)
FIRST_BAR_POLICIES = ("UNKNOWN_IF_TOUCHED", "INCLUDE")  # (c)
DENOMS = ("P_ENTRY", "K")


@dataclass(frozen=True, kw_only=True)
class StopParams:
    day_selection: str
    entry_source: str
    first_bar_policy: str
    ib_offset_min: float = 15.0
    slip_denominator: str

    def __post_init__(self) -> None:
        assert self.day_selection in DAY_SELECTION
        assert self.entry_source in ENTRY_SOURCES
        assert self.first_bar_policy in FIRST_BAR_POLICIES
        assert self.slip_denominator in DENOMS


def cancel_stop_time(ib_offset_min: float) -> dt.time:
    close = dt.datetime(2000, 1, 1, 16, 0)
    deadline = close - dt.timedelta(minutes=max(ib_offset_min, 10.0)) - dt.timedelta(seconds=15)
    return (deadline - dt.timedelta(seconds=45)).time()


def _secs(t: dt.time) -> float:
    return t.hour * 3600 + t.minute * 60 + t.second + t.microsecond / 1e6


@dataclass
class DayResult:
    date: dt.date
    direction: int
    P_entry: float
    K: float
    status: str  # STOP_HIT / NO_STOP / UNKNOWN / NO_MINUTE_DATA / NO_ENTRY_PRICE
    hit_bar_start: str | None = None
    slip_vwap: float | None = None
    slip_extreme: float | None = None


def simulate_day(
    day: dt.date, direction: int, P_entry: float, sigma_oc: float, bars: pd.DataFrame, p: StopParams
) -> DayResult:
    """bars: one day's minute bars with columns ts_et (tz-aware NY), o, h, l, c, vw."""
    if not np.isfinite(P_entry):
        return DayResult(day, direction, P_entry, float("nan"), "NO_ENTRY_PRICE")
    K = P_entry * (1 - direction * sigma_oc)
    ts = pd.DatetimeIndex(bars["ts_et"]) if len(bars) else pd.DatetimeIndex([])
    if len(bars) == 0:
        return DayResult(day, direction, P_entry, K, "NO_MINUTE_DATA")
    start_s = np.array([t.hour * 3600 + t.minute * 60 + t.second for t in ts])
    end_s = start_s + 60
    w0, w1 = _secs(OPEN_T), _secs(cancel_stop_time(p.ib_offset_min))
    regular = (start_s >= w0) & (start_s < 16 * 3600)
    if not regular.any():
        return DayResult(day, direction, P_entry, K, "NO_MINUTE_DATA")
    inside = (start_s >= w0) & (end_s <= w1)
    straddle = (start_s < w1) & (end_s > w1)
    lo, hi = bars["l"].to_numpy(float), bars["h"].to_numpy(float)
    touched = (lo <= K) if direction == 1 else (hi >= K)
    denom = P_entry if p.slip_denominator == "P_ENTRY" else K
    for i in np.argsort(start_s):
        if not (inside[i] or straddle[i]) or not touched[i]:
            continue
        stamp = str(ts[i])
        if straddle[i]:
            return DayResult(day, direction, P_entry, K, "UNKNOWN", stamp)
        if start_s[i] == w0 and p.first_bar_policy == "UNKNOWN_IF_TOUCHED":
            return DayResult(day, direction, P_entry, K, "UNKNOWN", stamp)
        vw = float(bars["vw"].iloc[i])
        ext = lo[i] if direction == 1 else hi[i]
        return DayResult(
            day,
            direction,
            P_entry,
            K,
            "STOP_HIT",
            stamp,
            slip_vwap=direction * (K - vw) / denom,
            slip_extreme=direction * (K - ext) / denom,
        )
    return DayResult(day, direction, P_entry, K, "NO_STOP")


def select_days(daily: pd.DataFrame, announcement_mask: frozenset, p: StopParams) -> pd.DataFrame:
    """daily: index = trading date, columns g, sigma_g, sigma_oc, exclude flag. Non-announcement only."""
    d = daily.copy()
    dates = pd.Series(pd.DatetimeIndex(d.index).date, index=d.index)
    keep = ~dates.isin(announcement_mask) & d["sigma_g"].notna() & d["sigma_oc"].notna() & d["g"].notna()
    keep &= ~d["exclude_data_error"].astype(bool)
    keep &= d["g"] != 0
    if p.day_selection == "TRIGGER_LIKE":
        keep &= d["g"].abs() >= d["sigma_g"]
    out = d.loc[keep].copy()
    out["direction"] = np.sign(out["g"]).astype(int)
    return out


def calibrate(results: list[DayResult]) -> dict:
    hits = [r for r in results if r.status == "STOP_HIT"]
    status_counts = pd.Series([r.status for r in results]).value_counts().to_dict() if results else {}
    if not hits:
        return {
            "status_counts": status_counts,
            "n_valid": 0,
            "stop_slippage": None,
            "note": "no valid observation; not treated as zero",
        }
    v = np.array([r.slip_vwap for r in hits])
    e = np.array([r.slip_extreme for r in hits])
    return {
        "status_counts": status_counts,
        "n_valid": len(hits),
        "mean_slip_vwap": float(v.mean()),
        "mean_slip_extreme": float(e.mean()),
        "stop_slippage": max(FLOOR, float(v.mean())),
    }


def daily_vs_minute(day_results: list[DayResult], daily_hl: pd.DataFrame) -> dict:
    """C3 (describe only): daily-bar touch vs minute-window touch, per non-announcement day.
    daily_hl: index date, columns High, Low (non-announcement days only)."""
    rows = []
    for r in day_results:
        if r.status in ("NO_MINUTE_DATA", "NO_ENTRY_PRICE"):
            continue
        hl = daily_hl.loc[pd.Timestamp(r.date)]
        daily_touch = bool(hl["Low"] <= r.K) if r.direction == 1 else bool(hl["High"] >= r.K)
        rows.append((daily_touch, r.status))
    if not rows:
        return {"n": 0}
    df = pd.DataFrame(rows, columns=["daily_touch", "minute_status"])
    return {"n": len(df), "crosstab": pd.crosstab(df["daily_touch"], df["minute_status"]).to_dict()}
