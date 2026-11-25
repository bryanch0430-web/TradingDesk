"""Item 3: monthly aggregation and conservation checks.

Benchmark is zero (H0: E[X] <= 0); S3 has no hedge leg, so no beta adjustment.
S_m = sum of X_i for events assigned to signal month m (empty sum = 0); n_m = event count.
Checks: sum_m n_m == N ; |sum_m S_m - sum_i X_i| <= 1e-12 ; every month in the window present
(zero-event months kept).
"""

from __future__ import annotations

import pandas as pd

TOL = 1e-12


def month_index(start: str, end: str) -> pd.PeriodIndex:
    return pd.period_range(pd.Period(start, "M"), pd.Period(end, "M"), freq="M")


def monthly_counts(event_dates: pd.Series, months: pd.PeriodIndex) -> pd.Series:
    """n_m only (used in stage 1, no returns)."""
    per = pd.DatetimeIndex(event_dates).to_period("M")
    outside = ~per.isin(months)
    if outside.any():
        raise ValueError(f"{int(outside.sum())} events fall outside the month window")
    return pd.Series(per).value_counts().reindex(months, fill_value=0).rename("n_m")


def monthly_aggregate(event_dates: pd.Series, X: pd.Series, months: pd.PeriodIndex) -> pd.DataFrame:
    """Returns DataFrame indexed by month with n_m and S_m, and runs conservation checks."""
    if len(event_dates) != len(X):
        raise ValueError("event_dates and X must align")
    per = pd.DatetimeIndex(event_dates).to_period("M")
    if (~per.isin(months)).any():
        raise ValueError("events fall outside the month window")
    df = pd.DataFrame({"m": per, "X": pd.Series(X).to_numpy(dtype=float)})
    if df["X"].isna().any():
        raise ValueError("X has missing values; unknown settlements must not be filled")
    agg = df.groupby("m")["X"].agg(n_m="count", S_m="sum")
    out = agg.reindex(months).fillna({"n_m": 0, "S_m": 0.0})
    out["n_m"] = out["n_m"].astype(int)
    check_conservation(out, N=len(df), sum_X=float(df["X"].sum()), months=months)
    return out


def check_conservation(table: pd.DataFrame, N: int, sum_X: float | None, months: pd.PeriodIndex) -> None:
    if not table.index.equals(months):
        raise AssertionError("month index incomplete or out of order")
    if int(table["n_m"].sum()) != N:
        raise AssertionError("sum n_m != N")
    if sum_X is not None and abs(float(table["S_m"].sum()) - sum_X) > TOL:
        raise AssertionError("sum S_m != sum X_i")
