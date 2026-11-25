"""Step 1.3: QQQ daily cleaning, gap and rolling sigma (computed internally over ALL days per user
answer 1 = A), then R2 redaction before anything is written.

Definitions (Appendix A event_formula, warmup_rule, missing_data_rule):
  prev_close_adj_t = Close_{t-1} - Div_t   if t is an ex-date AND the dividend was declared before
                                            the close of t-1 (declaration date < date of t-1);
                   = Close_{t-1}           otherwise; ex-dates without a usable declaration date are
                                            flagged DIV_UNKNOWN (not adjusted).
  g_t  = Open_t / prev_close_adj_t - 1
  oc_t = Close_t / Open_t - 1                 (internal only; never written)
  sigma_g(t), sigma_oc(t) = sample std (ddof=1) of the last 250 VALID observations strictly before t.
  Data-error day (EXCLUDE_DATA_ERROR): Open or Close missing, Volume == 0, OHLC violation, or
  two-source close-to-close return difference > 0.5% (unresolved).
  g_t is invalid if t or t-1 is a data-error day.
Implementation choices not written in the spec (flagged in the report): ddof=1; window counts
valid observations; g invalid when t-1 is a data-error day; declaration on the same date as t-1
counts as not-known-before-close.
"""

from __future__ import annotations

import datetime as dt
import io
from pathlib import Path

import exchange_calendars as xcals
import numpy as np
import pandas as pd

from s3 import guard

WINDOW = 250
TWO_SOURCE_TOL = 0.005
RULE201_COMPLIANCE = pd.Timestamp("2011-11-10")


def load_yf_raw(path: Path) -> pd.DataFrame:
    df = pd.read_csv(path, index_col=0)
    idx = pd.to_datetime(df.index, utc=True).tz_convert("America/New_York").tz_localize(None).normalize()
    df.index = pd.DatetimeIndex(idx, name="date")
    return df


def session_check(df: pd.DataFrame, start: str, end: str) -> dict:
    cal = xcals.get_calendar("XNYS", start="1990-01-01")
    sessions = cal.sessions_in_range(start, end)
    sess = (
        pd.DatetimeIndex(sessions).tz_localize(None)
        if sessions.tz is not None
        else pd.DatetimeIndex(sessions)
    )
    idx = df.index[(df.index >= start) & (df.index <= end)]
    dup = idx[idx.duplicated()]
    missing = sess.difference(idx)
    extra = idx.difference(sess)
    return {
        "sessions": len(sess),
        "rows": len(idx),
        "duplicates": [str(d.date()) for d in dup],
        "missing_sessions": [str(d.date()) for d in missing],
        "non_session_rows": [str(d.date()) for d in extra],
    }


def early_closes(start: str, end: str) -> set[dt.date]:
    cal = xcals.get_calendar("XNYS", start="1990-01-01")
    ec = cal.early_closes
    ec = pd.DatetimeIndex(ec)
    ec = ec[(ec >= start) & (ec <= end)]
    return {d.date() for d in ec}


def sessions(start: str, end: str) -> set[dt.date]:
    cal = xcals.get_calendar("XNYS", start="1990-01-01")
    return {d.date() for d in pd.DatetimeIndex(cal.sessions_in_range(start, end))}


def quality_flags(df: pd.DataFrame) -> pd.DataFrame:
    o, h, lo, c, v = (df[k] for k in ("Open", "High", "Low", "Close", "Volume"))
    f = pd.DataFrame(index=df.index)
    f["missing_open_close"] = o.isna() | c.isna()
    f["volume_zero"] = v.fillna(0) == 0
    f["ohlc_violation"] = (
        (h < np.maximum(o, c))
        | (lo > np.minimum(o, c))
        | (lo > h)
        | (df[["Open", "High", "Low", "Close"]] <= 0).any(axis=1)
    )
    return f


def two_source_flag(close_a: pd.Series, close_b: pd.Series) -> pd.Series:
    """True where |r_a - r_b| > 0.5% on common dates (close-to-close). Internal; only the flag leaves."""
    common = close_a.index.intersection(close_b.index)
    ra = close_a.loc[common].pct_change()
    rb = close_b.loc[common].pct_change()
    flag = (ra - rb).abs() > TWO_SOURCE_TOL
    return flag.reindex(close_a.index, fill_value=False)


def prev_close_adjusted(
    df: pd.DataFrame, declarations: dict[dt.date, dt.date | None]
) -> tuple[pd.Series, pd.Series]:
    """Returns (prev_close_adj, div_status) with div_status in {"", "ADJUSTED", "DIV_UNKNOWN"}."""
    prev_close = df["Close"].shift(1)
    prev_date = pd.Series(df.index, index=df.index).shift(1)
    div = df.get("Dividends", pd.Series(0.0, index=df.index)).fillna(0.0)
    adj = prev_close.copy()
    status = pd.Series("", index=df.index, dtype=object)
    for t in df.index[div > 0]:
        decl = declarations.get(t.date())
        pdate = prev_date.loc[t]
        if decl is not None and pd.notna(pdate) and decl < pd.Timestamp(pdate).date():
            adj.loc[t] = prev_close.loc[t] - div.loc[t]
            status.loc[t] = "ADJUSTED"
        else:
            status.loc[t] = "DIV_UNKNOWN"
    return adj, status


def rolling_sigma_before(x: pd.Series, valid: pd.Series, window: int = WINDOW) -> pd.Series:
    """std (ddof=1) of the last `window` valid observations strictly before each date."""
    s = x[valid & x.notna()]
    roll = s.rolling(window, min_periods=window).std(ddof=1)
    return roll.reindex(x.index).ffill().shift(1)


def ssr_prev_day_flag(df: pd.DataFrame, mask: frozenset) -> pd.Series:
    """Descriptive only. SSR in force at 09:25 on t if Low_{t-1} <= 0.9 * Close_{t-2}
    (Rule 201 carry-over from t-1). Same-day pre-09:25 triggers are NOT checked.
    Values: SSR_TRUE / SSR_FALSE; 'NA_PRE_RULE201' before 2011-11-10; 'NOT_COMPUTED_ANNOUNCEMENT_INPUT' if
    t-1 or t-2 is an announcement day (their Low/Close may not be used)."""
    low1 = df["Low"].shift(1)
    close2 = df["Close"].shift(2)
    d1 = pd.Series(df.index, index=df.index).shift(1)
    d2 = pd.Series(df.index, index=df.index).shift(2)
    out = pd.Series(index=df.index, dtype=object)
    for t in df.index:
        if t < RULE201_COMPLIANCE:
            out.loc[t] = "NA_PRE_RULE201"
        elif pd.isna(d2.loc[t]):
            out.loc[t] = "NOT_COMPUTED_NO_HISTORY"
        elif pd.Timestamp(d1.loc[t]).date() in mask or pd.Timestamp(d2.loc[t]).date() in mask:
            out.loc[t] = "NOT_COMPUTED_ANNOUNCEMENT_INPUT"
        elif pd.isna(low1.loc[t]) or pd.isna(close2.loc[t]):
            out.loc[t] = "NOT_COMPUTED_MISSING"
        else:
            out.loc[t] = "SSR_TRUE" if low1.loc[t] <= 0.9 * close2.loc[t] else "SSR_FALSE"
    return out


def build_cleaned(
    df: pd.DataFrame, mask: frozenset, declarations: dict, second_close: pd.Series | None
) -> tuple[pd.DataFrame, dict]:
    """Compute everything internally, return (redacted table, aggregate-only summary)."""
    q = quality_flags(df)
    if second_close is not None:
        q["two_source_diff"] = two_source_flag(df["Close"], second_close)
    else:
        q["two_source_diff"] = False
    excl = q.any(axis=1)
    prev_adj, div_status = prev_close_adjusted(df, declarations)
    g = df["Open"] / prev_adj - 1
    g_valid = ~excl & ~excl.shift(1, fill_value=True) & g.notna()
    oc = df["Close"] / df["Open"] - 1  # internal only
    oc_valid = ~excl & oc.notna()
    sigma_g = rolling_sigma_before(g, g_valid)
    sigma_oc = rolling_sigma_before(oc, oc_valid)
    n_valid_before = g_valid.astype(int).cumsum().shift(1, fill_value=0)
    out = pd.DataFrame(index=df.index)
    for c in ("Open", "High", "Low", "Close", "Volume", "Dividends", "Stock Splits"):
        if c in df.columns:
            out[c] = df[c]
    out["prev_close_adj"] = prev_adj
    out["div_status"] = div_status
    out["g"] = g.where(g_valid)
    out["sigma_g"] = sigma_g
    out["sigma_oc"] = sigma_oc
    out["warmup_ok"] = (n_valid_before >= WINDOW) & sigma_g.notna() & sigma_oc.notna()
    out["exclude_data_error"] = excl
    for c in q.columns:
        out[f"flag_{c}"] = q[c]
    out["ssr_prev_day_flag"] = ssr_prev_day_flag(df, mask)
    # R2 redaction. prev_close_adj / g on the day after an announcement embed that day's close; they
    # are kept only where the day itself is an announcement day (spec event_formula needs g there).
    day = pd.Series(out.index.date, index=out.index)
    is_ann = day.isin(mask)
    after_ann = is_ann.shift(1, fill_value=False) & ~is_ann
    red = guard.redact_daily(out, mask)
    for c in ("prev_close_adj", "g"):
        red.loc[after_ann, c] = np.nan
    guard.assert_daily_redacted(red, mask)
    summary = {
        "rows": int(len(df)),
        "exclude_data_error": int(excl.sum()),
        "by_reason": {c: int(q[c].sum()) for c in q.columns},
        "div_events": int((df.get("Dividends", 0) > 0).sum()),
        "div_adjusted": int((div_status == "ADJUSTED").sum()),
        "div_unknown": int((div_status == "DIV_UNKNOWN").sum()),
        "first_warmup_ok_date": str(out.index[out["warmup_ok"]].min().date())
        if out["warmup_ok"].any()
        else None,
        "consecutive_announcement_days_g_kept": int((is_ann & is_ann.shift(1, fill_value=False)).sum()),
    }
    return red, summary


def csv_bytes(df: pd.DataFrame) -> bytes:
    buf = io.StringIO()
    df.to_csv(buf)
    return buf.getvalue().encode()
