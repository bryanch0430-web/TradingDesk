"""Figures of the report of P3 counted again: population, sets, partnerships, series ends near the entry."""

import pandas as pd

from common import EVENTS, OUT, P3


def main() -> None:
    e = pd.read_parquet(EVENTS)
    own = pd.read_parquet(OUT / "own_events.parquet")
    mine = own[(own["form"] == "8-K") & own["items"].str.contains(r"\b2\.02\b")]
    ny = mine["ny"].dt.strftime("%Y-%m-%d")
    print(
        "8-K with Item 2.02:",
        len(mine),
        "in the window",
        int(ny.between("2004-08-23", "2020-12-31").sum()),
        "P3 rows",
        len(e),
    )
    amended = own[(own["form"] == "8-K/A") & own["items"].str.contains(r"\b2\.02\b")]
    print("8-K/A with Item 2.02:", len(amended))
    k = e[e["keep"]]
    print("kept by set", k["stock_set"].value_counts().to_dict())
    m = k[k["stock_set"] == "main"]
    print(
        "companies",
        m["cik"].nunique(),
        "securities",
        m["series_id"].nunique(),
        "partnership",
        int(m["partnership"].sum()),
        m.loc[m["partnership"], "cik"].nunique(),
    )
    print("dv60 >= 10m and n60 >= 55:", int(((m["dv60"] >= 1e7) & (m["n60"] >= 55)).sum()))
    d = pd.read_parquet(P3 / "delist.parquet")
    dom = d[d["category"].fillna("").str.startswith("Domestic Common")]
    print("series ends", len(d), "domestic common", len(dom), dom["end_type"].value_counts().to_dict())
    print(dom.loc[dom["end_type"] == "ended", "reason"].value_counts().to_dict())
    x = m.merge(d[["series_id", "last_day", "reason", "end_type"]], on="series_id")
    x["days"] = (x["last_day"] - x["entry_date"]).dt.days
    x = x[x["days"].between(0, 31)]
    big = (x["dv60"] >= 1e7) & (x["n60"] >= 55)
    print("series ends within 31 days after entry:", len(x), "of them liquid", int(big.sum()))
    print(
        x.groupby("end_type").size().to_dict(),
        x.loc[x["end_type"] == "ended", "reason"].value_counts().to_dict(),
    )
    print(
        "no header time:",
        int((e["time_source"] != "filing_header").sum()),
        "kept",
        int((k["time_source"] != "filing_header").sum()),
    )
    print(
        "one session late or base before the report date:",
        round(float((m["base_date"] != m["base_d0_date"]).mean()), 4),
    )


if __name__ == "__main__":
    main()
