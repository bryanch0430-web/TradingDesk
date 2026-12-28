"""A) AAPL vendor EPS (split-adjusted, rounded) vs as-reported XBRL EPS. B) Vendor report dates vs 8-K acceptance dates, all tickers 2017-2020."""
import json, sys, numpy as np, pandas as pd
from hf_remote import open_pq
R = sys.argv[1]; pd.set_option("display.width", 200)
g = open_pq("ZipLime/earnings-calendar", "data/earnings/part-00000.parquet").read(columns=["cik", "announced_date_et", "period_end", "quarters", "eps_diluted"]).to_pandas()
g["cik"] = g.cik.str.lstrip("0"); g["ad"] = pd.to_datetime(g.announced_date_et); g = g[(g.ad >= "2005-01-01") & (g.ad < "2014-06-01")]
x = g[(g.cik == "320193") & (g.quarters == 1)].drop_duplicates("ad").set_index("ad").eps_diluted
eo = pd.DataFrame(json.load(open(R + "/misc/eodhd_demo.json"))["earnings"]); eo = eo[eo.code == "AAPL.US"]; eo.index = pd.to_datetime(eo.report_date)
j = eo[["actual", "estimate"]].join(x.rename("as_reported"), how="inner").dropna(); j["as_reported_div28"] = j.as_reported / 28
j["error_in_original_dollars"] = (j.actual * 28 - j.as_reported).round(3); j["surprise_x28"] = ((j.actual - j.estimate) * 28).round(3)
print(j.round(4).to_string()); print("median |rounding error| in original dollars", j.error_in_original_dollars.abs().median(), "max", j.error_in_original_dollars.abs().max())
e = eo[(eo.index >= "2005-01-01") & (eo.index < "2014-06-01")].dropna(subset=["estimate"]); print("AAPL estimate values 2005-mid2014:", sorted(e.estimate.unique())[:25])
a = open_pq("ZipLime/earnings-calendar", "data/announcements/part-00000.parquet").read(columns=["ticker", "announced_date_et", "session"]).to_pandas()
a["k"] = pd.to_datetime(a.announced_date_et).astype("datetime64[us]"); a = a[(a.k >= "2016-12-01") & (a.k < "2021-01-01")].dropna(subset=["ticker"])
s = pd.read_parquet(R + "/misc/sovai_pre2021.parquet"); s["d"] = pd.to_datetime(s.date_pub).dt.normalize().astype("datetime64[us]"); s = s[(s.d >= "2017-01-01") & (s.d < "2020-12-20")]
m = pd.merge_asof(s.sort_values("d"), a[["ticker", "k", "session"]].sort_values("k"), left_on="d", right_on="k", by="ticker", direction="nearest", tolerance=pd.Timedelta(days=5))
df = (m.d - m.k).dt.days; print("vendor rows 2017-2020", len(m), "| with an 8-K within 5 days", round(m.k.notna().mean(), 3)); print((df.value_counts(normalize=True).sort_index()).round(3).to_string())
print("same-day share by year\n", (df == 0).where(m.k.notna()).astype(float).groupby(m.d.dt.year).mean().round(3).to_string())
# point in time test: does the estimate change after publication, for the same ticker+period?
