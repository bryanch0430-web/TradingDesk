"""P3's stale and repeat rules against mine; what the stale rule throws away."""

import pandas as pd

from common import OUT


def main() -> None:
    d = pd.read_parquet(OUT / "diff_dates.parquet")
    d = d[d["drop_reason"] != "1_test_filer"]
    stale = d["distance"] >= 2
    print("stale, P3 by mine:")
    print(pd.crosstab(d["timing_drop"].replace("", "none"), stale))
    r8, ra = d["gap_8k"] <= 45, d["gap_all"] <= 45
    print(
        "repeat: P3",
        int(d["repeat"].sum()),
        "same rule, mine",
        int(r8.sum()),
        "differ",
        int((d["repeat"] != r8).sum()),
        "| with amendments",
        int(ra.sum()),
    )
    main_set = d[d["stock_set"] == "main"]
    s = main_set[main_set["drop_reason"] == "4_stale"]
    rep = pd.to_datetime(s["report"])
    end = rep.dt.is_month_end
    lag = s["distance"]
    print(
        "stale in the main set",
        len(s),
        "report date is the last day of a month",
        int(end.sum()),
        "distance 2:",
        int((lag == 2).sum()),
        "3 to 5:",
        int(lag.between(3, 5).sum()),
        "over 5:",
        int((lag > 5).sum()),
        "month end and over 5:",
        int((end & (lag > 5)).sum()),
    )
    clean = main_set[main_set["drop_reason"].isin(["", "4_stale"])]
    print(
        "share stale of (kept + stale) by year:",
        clean.groupby("year")["drop_reason"]
        .apply(lambda x: round(float((x == "4_stale").mean()), 3))
        .to_dict(),
    )
    alive = main_set[(main_set["drop_reason"] == "4_report_after_acceptance")]
    print(alive[["symbol", "accepted_ny", "report", "filed", "lag"]].to_string(index=False))


if __name__ == "__main__":
    main()
