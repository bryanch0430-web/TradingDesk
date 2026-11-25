"""Step 1.3: QQQ daily cleaning (yfinance primary, Stooq check) + data-quality checks +
QQQQ/QQQ continuity windows + gap / rolling sigma / warmup.

R2: announcement days (mask = BLS U ALFRED dates) contribute only aggregate COUNTS to any output.
Any per-day value printed or written (outliers, continuity windows, adjustment ratios) comes only
from days d where neither d nor the previous session is an announcement day.
The cleaned table is written after guard.redact_daily; open-to-close returns are never written.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from s3 import audit, daily, guard, paths  # noqa: E402

CONTINUITY_DATES = ["2004-12-01", "2011-03-23"]
WIN = 15  # sessions either side


def load_stooq(path: Path) -> pd.DataFrame:
    s = pd.read_csv(path)
    s.columns = [c.strip().capitalize() for c in s.columns]
    s["Date"] = pd.to_datetime(s["Date"])
    return s.set_index("Date").sort_index()


def dq_checks(df: pd.DataFrame, name: str, safe: pd.Series, start: str, end: str) -> dict:
    """safe: bool Series, True where per-day values may be shown (not announcement day, prev not either)."""
    sc = daily.session_check(df, start, end)
    q = daily.quality_flags(df)
    cc = df["Close"].pct_change()
    z = (cc - cc.mean()) / cc.std()
    outlier = (z.abs() > 8) | (cc.abs() > 0.20)
    ex_safe = outlier & safe
    examples = [
        {"date": str(d.date()), "cc_return": round(float(cc.loc[d]), 4), "z": round(float(z.loc[d]), 1)}
        for d in df.index[ex_safe]
    ][:10]
    return {
        "source": name,
        "rows": int(len(df)),
        "first": str(df.index.min().date()),
        "last": str(df.index.max().date()),
        "columns": list(df.columns),
        "duplicates": sc["duplicates"],
        "missing_sessions_count": len(sc["missing_sessions"]),
        "missing_sessions": sc["missing_sessions"][:50],
        "non_session_rows": sc["non_session_rows"][:50],
        "missing_open_close": int(q["missing_open_close"].sum()),
        "volume_zero": int(q["volume_zero"].sum()),
        "volume_negative": int((df["Volume"] < 0).sum()),
        "ohlc_violation": int(q["ohlc_violation"].sum()),
        "ohlc_violation_dates_safe": [str(d.date()) for d in df.index[q["ohlc_violation"] & safe]][:20],
        "ohlc_violation_on_announcement_or_next_day": int((q["ohlc_violation"] & ~safe).sum()),
        "outliers_total": int(outlier.sum()),
        "outliers_on_announcement_or_next_day": int((outlier & ~safe).sum()),
        "outlier_examples_safe_days": examples,
    }


def continuity(df: pd.DataFrame, safe: pd.Series, center: str, sessions: list) -> dict:
    c = pd.Timestamp(center)
    pos = int(np.searchsorted(np.array(sessions, dtype="datetime64[ns]"), np.datetime64(c)))
    window = sessions[max(0, pos - WIN) : pos + WIN + 1]
    w0, w1 = window[0], window[-1]
    sub = df[(df.index >= w0) & (df.index <= w1)]
    cc = df["Close"].pct_change().reindex(sub.index)
    g = (df["Open"] / df["Close"].shift(1) - 1).reindex(sub.index)
    s = safe.reindex(sub.index, fill_value=False)
    return {
        "center": center,
        "window": [str(w0.date()), str(w1.date())],
        "sessions_expected": len(window),
        "rows": int(len(sub)),
        "missing": [str(d.date()) for d in pd.DatetimeIndex(window).difference(sub.index)],
        "duplicates": int(sub.index.duplicated().sum()),
        "max_abs_cc_return_safe_days": round(float(cc[s].abs().max()), 4),
        "max_abs_gap_safe_days": round(float(g[s].abs().max()), 4),
        "days_hidden_by_R2": int((~s).sum()),
    }


def main() -> None:
    with audit.run(
        __file__,
        purpose="1.3 QQQ daily cleaning + DQ + continuity + sigma (redacted output)",
        date_range=(paths.AMEX_START, paths.STAGE1_DATE_MAX),
        symbols=["QQQ"],
        post_event_fields_internal_only=True,
        notes="announcement-day H/L/C enter only internal rolling-std / flags (user answer 1 = A)",
    ) as rec:
        mask = guard.to_date_set(pd.read_parquet(paths.CLEANED / "r2_mask_dates.parquet")["date"])
        yf = daily.load_yf_raw(paths.RAW_DAILY / "yfinance_QQQ_1d.csv")
        yf = yf[(yf.index >= paths.AMEX_START) & (yf.index <= paths.STAGE1_DATE_MAX)]
        st = load_stooq(paths.RAW_DAILY / "stooq_QQQ_US_1d.csv")
        st = st[(st.index >= paths.AMEX_START) & (st.index <= paths.STAGE1_DATE_MAX)]

        def safe_for(df):
            d = pd.Series(df.index.date, index=df.index)
            ann = d.isin(mask)
            return ~ann & ~ann.shift(1, fill_value=True)

        rep = {
            "yfinance": dq_checks(yf, "yfinance", safe_for(yf), paths.AMEX_START, paths.STAGE1_DATE_MAX),
            "stooq": dq_checks(st, "stooq", safe_for(st), paths.AMEX_START, paths.STAGE1_DATE_MAX),
        }

        # Adjustment check (safe days only): yfinance Close vs Adj Close, Stooq Close vs yfinance Close.
        common = yf.index.intersection(st.index)
        sf = safe_for(yf).reindex(common, fill_value=False)
        ratio = (st.loc[common, "Close"] / yf.loc[common, "Close"])[sf]
        adj = (yf["Adj Close"] / yf["Close"])[safe_for(yf)]
        rep["adjustment"] = {
            "yf_adjclose_over_close_first_last": [
                round(float(adj.iloc[0]), 4),
                round(float(adj.iloc[-1]), 4),
            ],
            "stooq_close_over_yf_close_first_last": [
                round(float(ratio.iloc[0]), 4),
                round(float(ratio.iloc[-1]), 4),
            ],
            "interpretation": "ratio != 1 early, -> 1 late: that series is dividend-adjusted backwards",
            "yf_split_rows": [str(d.date()) for d in yf.index[yf["Stock Splits"].fillna(0) != 0]],
        }

        sess = sorted(pd.DatetimeIndex(list(daily.sessions(paths.AMEX_START, paths.STAGE1_DATE_MAX))))
        rep["continuity"] = {
            src: [continuity(df, safe_for(df), c, sess) for c in CONTINUITY_DATES]
            for src, df in (("yfinance", yf), ("stooq", st))
        }

        # Two-source flag (internal), then the cleaned, redacted table.
        red, summ = daily.build_cleaned(yf, mask, declarations={}, second_close=st["Close"])
        rep["cleaning_summary"] = summ
        twos = red["flag_two_source_diff"]
        rep["two_source"] = {
            "common_days": int(len(common)),
            "flag_count_total": int(twos.sum()),
            "flag_rate_total": round(float(twos.sum() / len(common)), 5),
            "flag_count_on_announcement_or_next_day": int((twos & ~safe_for(yf)).sum()),
            "flag_dates_safe_days": [str(d.date()) for d in red.index[twos & safe_for(yf)]][:40],
            "yf_days_not_in_stooq": int(len(yf.index.difference(st.index))),
            "note": "ex-dividend days included; tolerance 0.5% close-to-close",
        }
        guard.assert_daily_redacted(red, mask)
        out = paths.CLEANED / "qqq_daily_cleaned_1999_2026.parquet"
        red.reset_index().to_parquet(out, index=False)
        rec.add_output(out)
        out_rep = paths.LOGS / "test_1_1_audit_summary.json"
        out_rep.write_text(json.dumps(rep, indent=2, default=str), encoding="utf-8")
        rec.add_output(out_rep)
        rec.result("cleaning_summary", summ)
        rec.result("two_source_flags", rep["two_source"]["flag_count_total"])
        print(
            json.dumps(
                {k: rep[k] for k in ("cleaning_summary", "two_source", "adjustment")}, indent=1, default=str
            )
        )


if __name__ == "__main__":
    main()
