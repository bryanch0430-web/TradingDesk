"""Which events P3 loses, whether companies that left the market lose more, and the amendments."""

import pandas as pd

from common import DATA, EVENTS, OUT


def main() -> None:
    e = pd.read_parquet(EVENTS)
    v = pd.read_parquet(OUT / "volume.parquet", columns=["event_id", "med", "traded", "c"])
    e = e.merge(v, on="event_id", how="left")
    e["eligible"] = e["keep"] & (e["med"] >= 1e7) & (e["traded"] >= 55) & (e["c"] >= 5)
    main_set = e[e["stock_set"] == "main"]
    kept = main_set[main_set["keep"]]
    print("kept main", len(kept), "eligible", int(kept["eligible"].sum()))
    print(kept.groupby("exchange").agg(kept=("keep", "size"), eligible=("eligible", "sum")).to_string())

    rare = kept[~kept["exchange"].isin(["NYSE", "NASDAQ"])]
    names = rare.groupby(["exchange", "symbol"])["eligible"].sum().loc[lambda n: n > 0]
    print("other exchange words, eligible events:", int(names.sum()))
    for word, part in names.groupby(level=0):
        print("  ", word, part.droplevel(0).to_dict())

    master = DATA / "agents/V_data/events_joined.parquet"
    j = pd.read_parquet(master, columns=["cik", "accessionNumber", "lastpricedate"])
    j = j.rename(columns={"accessionNumber": "accession"}).drop_duplicates(["cik", "accession"])
    p = main_set[~main_set["drop_reason"].str.match(r"[1-4]_")].merge(j, on=["cik", "accession"], how="left")
    state = (p["lastpricedate"] < "2020-12-15").map({True: "gone by 2020-12-15", False: "alive"})
    p["state"] = state.where(p["lastpricedate"].notna(), "no last price date")
    p["lost"] = ~p["keep"]
    print("share lost by rule 5, main set, by fate of the company in the master")
    print(p.groupby("state")["lost"].agg(["mean", "sum", "size"]).to_string())
    print(p[p["lost"]].groupby(["drop_reason", "state"]).size().unstack(fill_value=0).to_string())

    own = pd.read_parquet(
        OUT / "diff_dates.parquet", columns=["event_id", "gap_all", "gap_8k", "ok_base", "base_day"]
    )
    k = kept.merge(own, on="event_id")
    late = k["gap_all"] <= 45
    print(
        "kept main, amendment or other form within 45 days:",
        int(late.sum()),
        int((late & k["eligible"]).sum()),
    )
    print(
        "kept main, base differs from mine:",
        int((~k["ok_base"]).sum()),
        int((~k["ok_base"] & k["eligible"]).sum()),
    )
    odd = k[~k["ok_base"]].sort_values(["eligible", "accepted_ny"], ascending=[False, True])
    show = [
        "symbol",
        "accession",
        "accepted_ny",
        "report_date",
        "base_date",
        "base_day",
        "r_date",
        "eligible",
    ]
    print(odd[show].head(12).to_string(index=False))
    weak = kept[
        (kept["time_source"] != "filing_header") | (kept["accepted_ny"].dt.strftime("%H%M%S") == "000000")
    ]
    print("kept main events with a weak time:")
    print(weak[["symbol", "accession", "accepted_ny", "eligible"]].to_string(index=False))
    hits = pd.read_parquet(OUT / "panel_hits.parquet", columns=["event_id", "changed", "oe", "cr"])
    h = kept[kept["eligible"]].merge(hits, on="event_id")
    print(
        "eligible",
        len(h),
        "other number in the panel",
        int(h["changed"].sum()),
        "no usable open at entry",
        int((~h["oe"].fillna(False).astype(bool)).sum()),
        "no close at R",
        int((~h["cr"].fillna(False).astype(bool)).sum()),
    )
    twice = kept[kept.duplicated("accession", keep=False)]
    print("kept main rows sharing an accession:", len(twice), "eligible", int(twice["eligible"].sum()))
    print(twice[twice["eligible"]].groupby("symbol").size().to_dict())
    print("eligible events flagged as partnership:", int(kept.loc[kept["partnership"], "eligible"].sum()))


if __name__ == "__main__":
    main()
