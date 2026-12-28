"""How often the reason of a series end can matter: events whose series ends soon after entry. Dates only."""

import pandas as pd

from common import EVENTS, OUT, P3


def main() -> None:
    e = pd.read_parquet(EVENTS)
    e = e[e["keep"] & (e["stock_set"] == "main")]
    v = pd.read_parquet(OUT / "volume.parquet", columns=["event_id", "med", "traded", "c"])
    e = e.merge(v, on="event_id", how="left")
    e = e[(e["med"] >= 1e7) & (e["traded"] >= 55) & (e["c"] >= 5)]
    d = pd.read_parquet(P3 / "delist.parquet")
    x = e.merge(d[["series_id", "last_day", "reason", "end_type", "payoff"]], on="series_id")
    x["days"] = (x["last_day"] - x["entry_date"]).dt.days
    for limit in (31, 62):
        near = x[x["days"].between(0, limit)]
        print(f"eligible events with the series ending within {limit} calendar days after entry:", len(near))
        print(near.groupby(["end_type", "reason", "payoff"]).size().to_string())
    odd = x[x["days"].between(0, 62) & (x["payoff"] < 1)]
    print(odd[["symbol", "entry_date", "last_day", "reason", "payoff"]].to_string(index=False))

    miss = pd.read_parquet(OUT / "ends_missing.parquet")
    hits = pd.read_parquet(OUT / "panel_hits.parquet", columns=["event_id", "new_sid"])
    m = e.merge(hits, on="event_id").merge(miss, left_on="new_sid", right_on="sid", suffixes=("", "_end"))
    m["days"] = (pd.to_datetime(m["last_bar"]) - m["entry_date"]).dt.days
    print(
        "ends missing in delist.parquet: eligible events on these series",
        len(m),
        "ending within 62 days after entry",
        int(m["days"].between(0, 62).sum()),
    )
    print(m[m["days"].between(0, 62)][["symbol", "entry_date", "last_bar"]].to_string(index=False))


if __name__ == "__main__":
    main()
