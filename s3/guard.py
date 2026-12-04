"""R2 guard: keep announcement-day post-09:30 information out of every stage-1 output.

User decision (2026-11-14, answer 1 = A):
  * sigma_g / sigma_oc are rolling over ALL trading days up to t-1, including past announcement
    days. Announcement-day open-to-close returns may only enter as rolling-std inputs, inside the
    cleaning module. They are never extracted, written, summarised, printed or plotted.
  * Any file written by stage 1 must not contain, for an announcement day, its High, Low, Close,
    Adj Close, any return that uses those prices, or any value from which the day's close can be
    read directly (e.g. the next day's prev_close / gap).

The mask set is conservative: union of BLS dates and ALFRED dates (any date either source calls
a CPI / Employment Situation release), so calendar mismatches are masked too.
"""

from __future__ import annotations

import datetime as dt
from typing import Iterable

import pandas as pd

POST_OPEN_DAILY_COLS = ("High", "Low", "Close", "Adj Close")


class R2Violation(AssertionError):
    pass


def to_date_set(dates: Iterable) -> frozenset[dt.date]:
    return frozenset(pd.Timestamp(d).date() for d in dates)


def redact_daily(
    df: pd.DataFrame, mask_dates: frozenset[dt.date], next_day_cols: Iterable[str] = ()
) -> pd.DataFrame:
    """Return a copy with announcement-day post-open columns set to NA.

    df must have a DatetimeIndex (trading days) or a 'date' column.
    next_day_cols: columns on the trading day AFTER an announcement day that embed the
    announcement-day close (prev_close, gap); they are nulled too.
    """
    out = df.copy()
    idx = pd.DatetimeIndex(out["date"] if "date" in out.columns else out.index)
    day = pd.Series(idx.date, index=out.index)
    is_ann = day.isin(mask_dates)
    for col in out.columns:
        if col in POST_OPEN_DAILY_COLS or col.startswith(("ret_", "oc_", "cc_", "diff_")):
            out[col] = out[col].astype("float64")
            out.loc[is_ann, col] = float("nan")
    prev_is_ann = is_ann.shift(1, fill_value=False)
    for col in next_day_cols:
        out[col] = out[col].astype("float64")
        out.loc[prev_is_ann, col] = float("nan")
    return out


def assert_daily_redacted(
    df: pd.DataFrame, mask_dates: frozenset[dt.date], next_day_cols: Iterable[str] = ()
) -> None:
    idx = pd.DatetimeIndex(df["date"] if "date" in df.columns else df.index)
    day = pd.Series(idx.date, index=df.index)
    is_ann = day.isin(mask_dates)
    for col in df.columns:
        if col in POST_OPEN_DAILY_COLS or col.startswith(("ret_", "oc_", "cc_", "diff_")):
            if df.loc[is_ann, col].notna().any():
                raise R2Violation(f"column {col!r} has values on announcement days")
    prev_is_ann = is_ann.shift(1, fill_value=False)
    for col in next_day_cols:
        if df.loc[prev_is_ann, col].notna().any():
            raise R2Violation(f"column {col!r} has values on the day after an announcement")


def drop_post_open_minutes(
    bars: pd.DataFrame, mask_dates: frozenset[dt.date], ts_col: str = "ts_et"
) -> pd.DataFrame:
    """Drop minute bars whose start time is >= 09:30 ET on announcement days."""
    ts = pd.DatetimeIndex(bars[ts_col])
    if ts.tz is None or str(ts.tz) != "America/New_York":
        raise ValueError("ts_col must be tz-aware America/New_York")
    is_ann = pd.Series(ts.date, index=bars.index).isin(mask_dates)
    minutes = ts.hour * 60 + ts.minute
    post_open = pd.Series(minutes >= 9 * 60 + 30, index=bars.index)
    return bars.loc[~(is_ann & post_open)].copy()


def assert_minutes_redacted(
    bars: pd.DataFrame, mask_dates: frozenset[dt.date], ts_col: str = "ts_et"
) -> None:
    ts = pd.DatetimeIndex(bars[ts_col])
    is_ann = pd.Series(ts.date, index=bars.index).isin(mask_dates)
    minutes = pd.Series(ts.hour * 60 + ts.minute, index=bars.index)
    if (is_ann & (minutes >= 570)).any():
        raise R2Violation("minute bars at/after 09:30 ET present on announcement days")


def forbid_columns(columns: Iterable[str], forbidden: Iterable[str]) -> None:
    bad = sorted(set(columns) & set(forbidden))
    if bad:
        raise R2Violation(f"forbidden columns loaded: {bad}")


# API output gate (added 2026-12-03 for the read-only S3 status API). Every /api/s3/* response
# passes through check_api_payload: process status only, never prices, returns or P&L.
# This is the second line of defence; the first is the per-endpoint response models in
# s3api/app.py (allowlist of keys and value types, extra fields forbidden). Extended 2026-12-04
# (review M1): substring rules so that e.g. qqq_close, prev_close, gap, fill_px, avg_fill, vwap
# are refused, not only the bare words.
API_FORBIDDEN_KEYS = frozenset({"high", "low", "close", "adj close", "adj_close", "open", "results"})
API_FORBIDDEN_PREFIXES = ("ret_", "oc_", "cc_", "diff_")
API_FORBIDDEN_SUBSTRINGS = (
    "price",
    "pnl",
    "p&l",
    "profit",
    "return",
    "close",
    "high",
    "low",
    "open",
    "gap",
    "fill",
    "vwap",
)
# Audit flags whose names contain a forbidden word but which are flags, not values: the value
# must be a real bool, or None (unknown / absent). Numbers and strings are refused.
API_BOOL_FLAG_KEYS = frozenset({"post_event_returns_touched"})


def check_api_payload(payload):
    """Raise R2Violation if any dict key (at any depth) names a price, return or P&L field.
    Returns the payload unchanged when it passes."""

    def walk(obj, path: str) -> None:
        if isinstance(obj, dict):
            for k, v in obj.items():
                key = str(k).strip().lower()
                if key in API_BOOL_FLAG_KEYS:
                    if v is not None and not isinstance(v, bool):
                        raise R2Violation(f"flag {path}/{k} must be a boolean or null")
                    continue
                if (
                    key in API_FORBIDDEN_KEYS
                    or key.startswith(API_FORBIDDEN_PREFIXES)
                    or any(s in key for s in API_FORBIDDEN_SUBSTRINGS)
                ):
                    raise R2Violation(f"forbidden key in API payload: {path}/{k}")
                walk(v, f"{path}/{k}")
        elif isinstance(obj, (list, tuple)):
            for i, v in enumerate(obj):
                walk(v, f"{path}[{i}]")

    walk(payload, "")
    return payload
