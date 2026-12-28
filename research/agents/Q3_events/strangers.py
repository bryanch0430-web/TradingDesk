"""Kept events that sit on another company's symbol: my reading of the 99 pairs whose names do not match.

Each line: filer number, symbol, first and last base date of the wrong stretch. Judged from the two
names, the
dates and general knowledge of the companies; the uncertain one is marked.
"""

import pandas as pd

from common import EVENTS, OUT

WRONG = [
    (1124676, "N", "2006-11-01", "2006-11-30", "First Century Bancorp (bank in Georgia) on Inco"),
    (1355001, "H", "2009-11-01", "2009-11-30", "Realogy, private since 2007, on Hyatt"),
    (19252, "CHA", "2006-01-01", "2006-12-31", "Chaparral Resources on China Telecom"),
    (1407161, "TAM", "2013-04-01", "2013-05-31", "Titanium Asset Management on Taminco"),
    (354964, "PRB", "2005-11-01", "2006-12-31", "HSBC Finance on PRB Energy"),
    (201533, "CMSB", "2013-01-01", "2014-12-31", "Consumers Energy on CMS Bancorp"),
    (701345, "LCC", "2004-08-23", "2005-08-31", "US Airways (then UAIR) on Lumina / Regalito Copper"),
    (1121785, "SLS", "2005-03-01", "2005-03-01", "SLS International on Selas"),
    (1176373, "TIER", "2007-06-01", "2007-06-30", "Behringer Harvard REIT on Tier Technologies"),
    (1289863, "PED", "2009-03-01", "2009-03-31", "SmartPros on Petroflow Energy (uncertain)"),
    (1052045, "SVM", "2009-01-01", "2015-12-31", "ServiceMaster, private since 2007, on Silvercorp Metals"),
    (739708, "CCU", "2010-01-01", "2018-12-31", "Clear Channel, private since 2008, on a Chilean brewer"),
    (1116521, "AV", "2012-01-01", "2016-12-31", "Avaya, private since 2007, on Aviva"),
    (99771, "RTRS.Y", "2005-01-01", "2007-12-31", "Trinity Capital on Reuters"),
    (898660, "STN", "2008-08-01", "2010-12-31", "Station Casinos, private since 2007, on Stantec"),
    (1400431, "PTI", "2011-01-01", "2012-12-31", "Patheon (listed in Toronto) on Patni"),
    (71508, "ENO", "2005-05-01", "2005-05-31", "Entergy New Orleans on Enodis"),
]


def main() -> None:
    ev = pd.read_parquet(EVENTS)
    ev = ev[ev["keep"]]
    v = pd.read_parquet(OUT / "volume.parquet", columns=["event_id", "med", "traded", "c"])
    ev = ev.merge(v, on="event_id", how="left")
    ev["eligible"] = (ev["med"] >= 1e7) & (ev["traded"] >= 55) & (ev["c"] >= 5)
    parts = [
        ev[(ev["cik"] == c) & (ev["symbol"] == s) & ev["base_date"].between(a, z)].assign(why=w)
        for c, s, a, z, w in WRONG
    ]
    t = pd.concat(parts)
    print(
        t.groupby(["stock_set", "why", "ticker_confidence"])
        .agg(n=("cik", "size"), eligible=("eligible", "sum"))
        .to_string()
    )
    print("all", t.groupby("stock_set").agg(n=("cik", "size"), eligible=("eligible", "sum")).to_dict())
    t[["event_id", "symbol", "stock_set", "base_date", "eligible", "why"]].to_csv(
        OUT / "strangers.csv", index=False
    )


if __name__ == "__main__":
    main()
