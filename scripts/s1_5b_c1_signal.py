"""Step 1.5 (S3-C1, describe only): 09:25 minute-bar signal vs daily-Open signal,
2024-11-15 .. 2026-11-13.

Only minute bars starting BEFORE 09:30 ET are loaded (every day). P_0925 proxy = close of the
09:24 bar (last trade in [09:24:00, 09:25:00)); no 09:24 bar -> UNAVAILABLE (never filled).
g_pre = P_0925 / prev_close_adj - 1 ; g_proxy = daily Open / prev_close_adj - 1 (same prev close,
same sigma_g). Days whose prev_close is hidden by R2 (day after an announcement day) -> R2_HIDDEN.
Outputs: signal confusion tables (all / non-announcement / announcement days) and the
distribution of delta = g_proxy - g_pre. Descriptive only; these dates leave the confirmation set.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd  # noqa: E402

from s3 import audit, guard, minute, paths  # noqa: E402


def sig(g: pd.Series, s: pd.Series) -> pd.Series:
    out = pd.Series("NONE", index=g.index, dtype=object)
    out[(g.abs() >= s) & (g > 0)] = "LONG"
    out[(g.abs() >= s) & (g < 0)] = "SHORT"
    out[g.isna() | s.isna()] = "UNAVAILABLE"
    return out


def table(df: pd.DataFrame) -> dict:
    ct = pd.crosstab(df["sig_pre"], df["sig_proxy"])
    agree = df[(df["sig_pre"] != "UNAVAILABLE") & (df["sig_proxy"] != "UNAVAILABLE")]
    d = agree["delta"]
    return {
        "n_days": int(len(df)),
        "crosstab_pre_rows_x_proxy_cols": {r: ct.loc[r].to_dict() for r in ct.index},
        "n_both_available": int(len(agree)),
        "trigger_or_direction_disagree": int((agree["sig_pre"] != agree["sig_proxy"]).sum()),
        "direction_flip_long_short": int(
            ((agree["sig_pre"] == "LONG") & (agree["sig_proxy"] == "SHORT")).sum()
            + ((agree["sig_pre"] == "SHORT") & (agree["sig_proxy"] == "LONG")).sum()
        ),
        "delta_bps_quantiles": {
            q: round(float(d.quantile(q)) * 1e4, 2) for q in (0.01, 0.05, 0.25, 0.5, 0.75, 0.95, 0.99)
        }
        if len(d)
        else None,
        "delta_abs_bps_mean": round(float(d.abs().mean()) * 1e4, 2) if len(d) else None,
    }


def main() -> None:
    with audit.run(
        __file__,
        purpose="1.5 C1 09:25 vs open signal consistency (pre-09:30 data only)",
        date_range=(paths.CAL_START, paths.CAL_END),
        symbols=["QQQ"],
        notes="minute bars >= 09:30 ET never loaded; daily Open and t-1 data only",
    ) as rec:
        mask = guard.to_date_set(pd.read_parquet(paths.CLEANED / "r2_mask_dates.parquet")["date"])
        bars = minute.load_massive_minutes(mask, pre_open_only=True)
        rec.result("premarket_bars_loaded", int(len(bars)))
        b924 = bars[(bars["ts_et"].dt.hour == 9) & (bars["ts_et"].dt.minute == 24)].set_index("date")["c"]
        d = pd.read_parquet(
            paths.CLEANED / "qqq_daily_cleaned_1999_2026.parquet",
            columns=["date", "Open", "prev_close_adj", "g", "sigma_g", "exclude_data_error"],
        )
        d = d[(d["date"] >= paths.CAL_START) & (d["date"] <= paths.CAL_END)].set_index("date")
        is_ann = pd.Series(d.index.date, index=d.index).isin(mask)
        r2_hidden = d["prev_close_adj"].isna() & ~d["exclude_data_error"]
        d["P0925"] = b924.reindex(d.index)
        d["g_pre"] = d["P0925"] / d["prev_close_adj"] - 1
        d["sig_pre"] = sig(d["g_pre"], d["sigma_g"])
        d["sig_proxy"] = sig(d["g"], d["sigma_g"])
        d["delta"] = d["g"] - d["g_pre"]
        usable = ~r2_hidden & ~d["exclude_data_error"]
        rep = {
            "label": "S3-C1 descriptive; minute-bar proxy of the 09:25 quote (not the IBKR snapshot)",
            "trading_days": int(len(d)),
            "days_with_0924_bar": int(d["P0925"].notna().sum()),
            "days_without_0924_bar": int(d["P0925"].isna().sum()),
            "r2_hidden_days_after_announcement": int(r2_hidden.sum()),
            "data_error_days": int(d["exclude_data_error"].sum()),
            "all_usable_days": table(d[usable]),
            "non_announcement_days": table(d[usable & ~is_ann]),
            "announcement_days": table(d[usable & is_ann]),
        }
        out = paths.CLEANED / "calibration_s3_c1_signal_confusion.json"
        out.write_text(json.dumps(rep, indent=2, default=str), encoding="utf-8")
        rec.add_output(out)
        rec.result(
            "summary",
            {k: rep[k] for k in ("trading_days", "days_with_0924_bar", "r2_hidden_days_after_announcement")},
        )
        print(json.dumps(rep, indent=1, default=str))


if __name__ == "__main__":
    main()
