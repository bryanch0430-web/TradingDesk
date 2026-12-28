"""How many companies that stopped reporting before mid-2014 are in Alpha Vantage's delisted list as of 2014-07-10?"""
import sys, pandas as pd; from hf_remote import open_pq
R = sys.argv[1]
a = open_pq("ZipLime/earnings-calendar", "data/announcements/part-00000.parquet").read(columns=["cik", "ticker", "announced_date_et"]).to_pandas()
a["d"] = pd.to_datetime(a.announced_date_et); a = a[(a.d >= "2005-01-01") & (a.d < "2021-01-01")]
g = a.groupby("cik").agg(n=("d", "size"), last=("d", "max"), t=("ticker", lambda s: set(s.dropna())))
gone = g[(g.n >= 4) & (g["last"] < "2014-04-01") & (g.t.str.len() > 0)]
v = pd.read_csv(R + "/av/listing_delisted_2014.csv"); st = v[v.assetType == "Stock"]; s = set(st.symbol.astype(str))
hit = gone.t.apply(lambda x: bool(x & s))
print("AV delisted list 2014-07-10: rows", len(v), "stocks", len(st)); print("companies with >=4 releases since 2005, a ticker, and none after 2014-04-01:", len(gone), "| symbol found in AV list:", int(hit.sum()), f"({hit.mean():.1%})")
gg = g[(g.n >= 4)]; print("companies with >=4 releases 2005-2020:", len(gg), "| still releasing in H2 2020:", int((gg["last"] >= "2020-07-01").sum()))
