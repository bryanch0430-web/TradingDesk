"""Partnerships, funds and foreign companies among the eligible events: P3's flag against names and SIC."""

import json
import re

import pandas as pd

from common import COMPANIES, EVENTS, OUT

LP = re.compile(r"\bL\.? ?P\.?($|[ /,])|\bPARTNERS\b|\bPARTNERSHIP\b|\bMLP\b", re.I)
TIGHT = re.compile(r"\bL\.? ?P\.?($|[ /,])|\bPARTNERSHIP\b|\bLIMITED PARTNERSHIP\b", re.I)


def main() -> None:
    v = pd.read_parquet(OUT / "volume.parquet")
    v = v[(v["stock_set"] == "main") & (v["med"] >= 1e7) & (v["traded"] >= 55) & (v["c"] >= 5)]
    day = pd.read_parquet(EVENTS, columns=["event_id", "base_date"])
    v = v.merge(day, on="event_id")
    c = pd.read_parquet(COMPANIES).drop_duplicates("cik").set_index("cik")
    print("eligible events", len(v), "flagged as partnership", int(v["partnership"].sum()))

    def name_then(cik: int, when: pd.Timestamp) -> str:
        row = c.loc[cik]
        for old in json.loads(row["formerNames"] or "[]"):
            if old["from"][:10] <= str(when.date()) <= old["to"][:10]:
                return str(old["name"])
        return str(row["name"])

    v["name_then"] = [name_then(a, b) for a, b in zip(v["cik"], v["base_date"], strict=True)]
    v["lp_then"] = v["name_then"].str.contains(TIGHT)
    print(
        "legal name of the day says L.P.:",
        int(v["lp_then"].sum()),
        "of them not flagged",
        int((v["lp_then"] & ~v["partnership"]).sum()),
    )
    cols = ["cik", "symbol", "name_then"]
    print(
        v[v["lp_then"] & ~v["partnership"]]
        .groupby(cols)
        .size()
        .sort_values(ascending=False)
        .head(25)
        .to_string()
    )
    print("flagged, but the name of the day has no L.P.:")
    print(
        v[~v["lp_then"] & v["partnership"]]
        .groupby(cols)
        .size()
        .sort_values(ascending=False)
        .head(25)
        .to_string()
    )
    v["sic"] = v["cik"].map(c["sic"])
    fund = v[
        v["sic"].isin(["6726", "6722", "6799", "6770"]) | v["name_then"].str.contains(r"\bFUND\b", case=False)
    ]
    print("fund-like (SIC 6722, 6726, 6770, 6799 or FUND in the name):", len(fund))
    print(fund.groupby([*cols, "sic"]).size().sort_values(ascending=False).head(25).to_string())
    v.to_parquet(OUT / "kinds.parquet", index=False)


if __name__ == "__main__":
    main()
