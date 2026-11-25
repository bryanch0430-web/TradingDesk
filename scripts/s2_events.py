"""Items 2.1 + 2.2: no-return event tables (development H0 + Amex descriptive H1), proxy event
counts, monthly n_m skeleton, SHA-256 freeze.

Column projection: only events.ALLOWED_DAILY_COLUMNS are read from the cleaned daily table
(announcement-day High/Low/Close are never loaded). Return columns are created NULL.
SSR: descriptive column only (user answer 4). Method in s3.daily.ssr_prev_day_flag.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd  # noqa: E402

from s3 import audit, daily, events, paths  # noqa: E402


def main() -> None:
    with audit.run(
        __file__,
        purpose="2.1/2.2 event tables (no returns) + counts + freeze",
        date_range=(paths.AMEX_START, paths.DEV_END),
        symbols=["QQQ", "CPI", "EMPSIT"],
        notes="EVENT_COUNT_ONLY; column projection; returns NULL",
    ) as rec:
        cal_days = pd.read_parquet(paths.CLEANED / "announcement_days.parquet")
        raw_cal = pd.read_parquet(paths.CLEANED / "macro_release_calendar_1999_2026.parquet")
        raw_cal = raw_cal[raw_cal["match"] != "ALFRED_ONLY"]
        dly = pd.read_parquet(
            paths.CLEANED / "qqq_daily_cleaned_1999_2026.parquet", columns=events.ALLOWED_DAILY_COLUMNS
        )
        sess = daily.sessions(paths.AMEX_START, paths.DEV_END)
        early = daily.early_closes(paths.AMEX_START, paths.DEV_END)
        ev = events.build_event_table(
            cal_days, dly, sess, early, (paths.AMEX_START, paths.AMEX_END), (paths.DEV_START, paths.DEV_END)
        )
        bad = [c for c in ev.columns if c in events.FORBIDDEN_DAILY_COLUMNS]
        if bad or any(ev[c].notna().any() for c in events.RETURN_COLUMNS):
            raise RuntimeError("event table contains forbidden or non-null return columns")

        out_pq = paths.CLEANED / "s3_historical_event_list_no_returns.parquet"
        out_csv = paths.CLEANED / "s3_historical_event_list_no_returns.csv"
        ev.to_parquet(out_pq, index=False)
        ev.to_csv(out_csv, index=False)

        reports = {}
        skeleton = None
        for part, (a, b) in {
            "DEVELOPMENT_H0": (paths.DEV_START, paths.DEV_END),
            "AMEX_DESCRIPTIVE_H1": (paths.AMEX_START, paths.AMEX_END),
        }.items():
            rep, n_m = events.counts_report(ev, raw_cal, part, a, b)
            reports[part] = rep
            if part == "DEVELOPMENT_H0":
                skeleton = n_m.rename_axis("month").reset_index()
                skeleton["month"] = skeleton["month"].astype(str)
        reports["notes"] = {
            "calendar": "BLS archive primary, ALFRED secondary; release time not verified per release",
            "signal": "daily Open gap proxy g = O_t / C_{t-1} - 1 (all historical results are PROXY)",
            "dividends": "no declaration dates available -> every ex-date DIV_UNKNOWN, not adjusted",
            "ssr_flag": "descriptive only: Low_{t-1} <= 0.9*Close_{t-2}; NA before 2011-11-10; "
            "not computed when t-1 or t-2 is an announcement day; same-day trigger not checked",
            "N_settled": "not computed in stage 1 (no returns touched)",
        }
        out_rep = paths.CLEANED / "s3_c5_event_counts_report.json"
        out_rep.write_text(json.dumps(reports, indent=2, default=str), encoding="utf-8")
        out_sk = paths.CLEANED / "dev_monthly_counts_skeleton.csv"
        skeleton.to_csv(out_sk, index=False)
        if len(skeleton) != 240 or int(skeleton["n_m"].sum()) != reports["DEVELOPMENT_H0"]["N_triggered"]:
            raise RuntimeError("monthly skeleton check failed")
        for p, lab in (
            (out_pq, "event list parquet"),
            (out_csv, "event list csv"),
            (out_rep, "C5 counts report"),
            (out_sk, "dev monthly n_m skeleton"),
        ):
            rec.add_output(p)
            audit.freeze(p, lab)
        rec.result("action_type", "EVENT_COUNT_ONLY")
        rec.result(
            "counts",
            {
                k: {
                    x: v[x]
                    for x in ("N_triggered", "N_triggered_long", "N_triggered_short", "months_with_events")
                }
                for k, v in reports.items()
                if k != "notes"
            },
        )
        print(json.dumps(reports, indent=1, default=str))


if __name__ == "__main__":
    main()
