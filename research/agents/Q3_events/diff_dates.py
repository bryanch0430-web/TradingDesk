"""Compares my b, R, entry, distance and repeat flag with P3's, row by row, and names every difference."""

import pandas as pd

from common import EVENTS, OUT, OWN


def joined() -> pd.DataFrame:
    own = pd.read_parquet(OWN)
    own = own[(own["form"] == "8-K") & own["items"].str.contains(r"(?:^|[,; ])2\.02", regex=True)]
    p3 = pd.read_parquet(EVENTS)
    return p3.merge(own, on=["cik", "accession"], how="outer", suffixes=("", "_own"), indicator=True)


def same(a: pd.Series, b: pd.Series) -> pd.Series:
    return (a == b) | (a.isna() & b.isna())


def main() -> None:
    d = joined()
    print("rows", len(d), d["_merge"].value_counts().to_dict())
    d["accepted_utc"] = d["accepted_utc"].dt.tz_convert("UTC").dt.tz_localize(None)
    checks = {
        "time_utc": same(d["accepted_utc"], d["used"]),
        "time_ny": same(d["accepted_ny"], d["ny"]),
        "report": same(d["report_date"], d["report"]),
        "r": same(d["r_date"], d["r_day"]),
        "base": same(d["base_date"], d["base_day"]),
        "entry": same(d["entry_date"], d["entry_day"].where(d["entry_day"] < "2021-01-01")),
        "lag": same(d["lag"].astype(float), d["distance"].astype(float)),
        "zip_vs_header": same(d["header"], d["zip_time"]) | d["header"].isna(),
    }
    for name, ok in checks.items():
        d["ok_" + name] = ok
        print(f"{name:14s} different: all {int((~ok).sum()):7d}   kept {int((~ok & d['keep']).sum()):7d}")
    d.to_parquet(OUT / "diff_dates.parquet", index=False)


if __name__ == "__main__":
    main()
