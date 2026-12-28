"""Second proof of the symbol, without tickers: is the closing price at the base date that of the company?

For filers whose company number the lead tied to a Yahoo file, the panel close on the BASE date (the last
close
before the filing; nothing later is read) is divided by Yahoo's split-adjusted close of the same day
times the
splits that Yahoo lists after it. For the right security this ratio is one constant per company.
"""

import json

import numpy as np
import pandas as pd

from common import DATA, EVENTS, OUT, connect

RAW = DATA / "sp/raw"


def yahoo(ticker: str) -> pd.DataFrame | None:
    """Day, close and the product of later splits. Files are cut at 2020-12-31; this is checked."""
    path = RAW / f"{ticker}.json"
    if not path.exists():
        return None
    res = json.loads(path.read_text(encoding="utf-8"))["chart"]["result"][0]
    offset = res["meta"]["gmtoffset"]
    day = pd.to_datetime(np.array(res["timestamp"]) + offset, unit="s").normalize()
    assert day.max() < pd.Timestamp("2021-01-01"), ticker
    out = pd.DataFrame({"base_date": day, "y": res["indicators"]["quote"][0]["close"]}).dropna()
    factor = np.ones(len(out))
    for s in (res.get("events") or {}).get("splits", {}).values():
        when = pd.to_datetime(s["date"] + offset, unit="s").normalize()
        factor[(out["base_date"] < when).to_numpy()] *= s["numerator"] / s["denominator"]
    return out.assign(f=factor).drop_duplicates("base_date")


def main() -> None:
    cmap = pd.read_csv(DATA / "sp/cik_map.csv")
    cmap = cmap[cmap["cik"].notna()].drop_duplicates(["ticker", "cik"])
    print("status in the lead's map:", cmap["status"].value_counts().to_dict())
    con = connect()
    d = DATA.as_posix()
    bars = " union all ".join(
        f"select sid, d, close_ok from '{d}/panel/bars_{y}.parquet'" for y in range(2004, 2021)
    )
    ev = con.execute(f"""select e.event_id, e.cik::bigint cik, e.symbol, e.base_date::timestamp
    base_date, e.dv60, b.close_ok c
        from '{EVENTS}' e join '{d}/agents/P2_series/symbol_chain_final.parquet' f
          on f.sid0 = e.sid and f.symbol = e.symbol and e.base_date between f.first_d and f.last_d
        join ({bars}) b on b.sid = f.sid and b.d = e.base_date::date
        where e.keep and b.close_ok is not null""").df()
    ev["base_date"] = ev["base_date"].astype("datetime64[ns]")
    rows = []
    for ticker, part in cmap.groupby("ticker"):
        y = yahoo(str(ticker))
        if y is None:
            continue
        y["base_date"] = y["base_date"].astype("datetime64[ns]")
        rows.append(
            ev[ev["cik"].isin(part["cik"].astype("int64"))].merge(y, on="base_date").assign(file=ticker)
        )
    t = pd.concat(rows)
    t["q"] = t["c"] / (t["y"] * t["f"])
    t["mid"] = t.groupby(["file", "cik"])["q"].transform("median")
    t["off"] = (t["q"] / t["mid"] - 1).abs()
    t["best"] = t.groupby("event_id")["off"].transform("min")
    t = t.sort_values("off").drop_duplicates("event_id")
    print("events with a Yahoo file:", len(t), "companies", t["cik"].nunique())
    for limit in (0.01, 0.03, 0.10):
        print(f"ratio within {limit:.0%} of the company's own constant: {(t['off'] <= limit).mean():.4%}")
    t.to_parquet(OUT / "yahoo_level.parquet", index=False)
    bad = t[t["off"] > 0.10]
    print(len(bad), "events off by more than 10%")
    print(
        bad.groupby(["cik", "symbol", "file"])
        .agg(
            n=("q", "size"),
            first=("base_date", "min"),
            last=("base_date", "max"),
            q=("q", "median"),
            mid=("mid", "median"),
        )
        .sort_values("n", ascending=False)
        .head(60)
        .to_string()
    )


if __name__ == "__main__":
    main()
