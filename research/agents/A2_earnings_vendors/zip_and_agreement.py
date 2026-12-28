"""1) ZipLime 8-K announcements 2005-2020: coverage and dead names. 2) Do vendor report dates and flags agree with filing times?
3) Do vendor EPS surprises agree? 4) How much does split-adjusted rounding hide? No prices anywhere."""
import json, sys, glob, pandas as pd
from hf_remote import open_pq
R = sys.argv[1]; pd.set_option("display.width", 200)
f = open_pq("ZipLime/earnings-calendar", "data/announcements/part-00000.parquet")
a = f.read(columns=["cik", "form", "items", "ticker", "announced_at", "announced_date_et", "announced_time_et", "session"]).to_pandas()
a["announced_date_et"] = pd.to_datetime(a.announced_date_et); a = a[(a.announced_date_et >= "2005-01-01") & (a.announced_date_et < "2021-01-01")]
a["cik"] = a.cik.str.lstrip("0"); a["announced_date_et"] = a.announced_date_et.astype("datetime64[us]")
print("rows 2005-2020", len(a)); print(a.groupby(a.announced_date_et.dt.year).cik.agg(["size", "nunique"]).T.to_string())
names = {"806085":"Lehman","36995":"Wachovia","318771":"Genentech","709519":"Sun Micro","826083":"Dell","46640":"Heinz","816284":"Celgene","1578845":"Allergan plc","850693":"Allergan Inc","65100":"Merrill","777001":"Bear Stearns","5187":"Wyeth","1110783":"Monsanto","1122304":"Aetna"}
for k, v in names.items():
    x = a[a.cik == k]; print(f"  {v:13s} n={len(x):3d} {x.announced_date_et.min()} {x.announced_date_et.max()} tick={sorted(set(x.ticker.dropna()))} {dict(x.session.value_counts())}")
def comp(tag, v, cik):
    v = v.assign(d=v.d.astype("datetime64[us]"))
    x = a[a.cik == cik].sort_values("announced_date_et"); v = v[(v.d >= "2005-01-01") & (v.d < "2021-01-01")].sort_values("d")
    m = pd.merge_asof(v, x[["announced_date_et", "session", "announced_time_et"]].assign(k=x.announced_date_et), left_on="d", right_on="k", direction="nearest", tolerance=pd.Timedelta(days=7))
    df = (m.d - m.k).dt.days; print(tag, "vendor rows", len(v), "| matched within 7d", int(m.k.notna().sum()), "| day difference counts", dict(df.value_counts(dropna=False)))
    print("   flag vs filing session", dict(m[df == 0].groupby(["t", "session"]).size()))
    print(m[(df != 0)][["d", "t", "k", "session", "announced_time_et"]].to_string())
av = pd.DataFrame(json.load(open(R + "/av/ibm_earnings.json"))["quarterlyEarnings"]); av["d"] = pd.to_datetime(av.reportedDate); av["t"] = av.reportTime
comp("AlphaVantage IBM", av, "51143")
eo = pd.DataFrame(json.load(open(R + "/misc/eodhd_demo.json"))["earnings"]); eo["d"] = pd.to_datetime(eo.report_date); eo["t"] = eo.before_after_market.fillna("none")
comp("EODHD MSFT", eo[eo.code == "MSFT.US"], "789019"); comp("EODHD AAPL", eo[eo.code == "AAPL.US"], "320193")
# surprise agreement with DoltHub history
h = []
for p in glob.glob(R + "/dolt/*.json"):
    j = json.load(open(p))
    if "from eps_history where act_symbol='" in j["sql_query"]: h += j["rows"]
h = pd.DataFrame(h).drop_duplicates(); h[["reported", "estimate"]] = h[["reported", "estimate"]].astype(float)
av2 = av.assign(code="IBM", per=av.fiscalDateEnding, act=av.reportedEPS.astype(float), est=pd.to_numeric(av.estimatedEPS, errors="coerce"))[["code", "per", "act", "est"]]
eo2 = eo.assign(code=eo.code.str[:-3], per=eo["date"], act=eo.actual, est=eo.estimate)[["code", "per", "act", "est"]]
m = pd.concat([av2, eo2]).merge(h, left_on=["code", "per"], right_on=["act_symbol", "period_end_date"]); m = m[m.per < "2020-10-01"]
k = 1 + 3 * ((m.code == "AAPL") & (m.per < "2020-09-01")); m["zs"] = (m.reported - m.estimate) / k; m["vs"] = m.act - m.est
for c, g in m.groupby("code"):
    print(c, "n", len(g), "| median |surprise| vendor", round(g.vs.abs().median(), 4), "DoltHub", round(g.zs.abs().median(), 4), "| median abs gap between vendors", round((g.vs - g.zs).abs().median(), 4), "| max gap", round((g.vs - g.zs).abs().max(), 4), "| sign differs", int((g.vs.round(4) * g.zs.round(4) <= 0).sum()))
# zero-surprise share
for c, s in (("AAPL", 28), ("MSFT", 1)):
    g = eo2[(eo2.code == c) & (eo2.per >= "2004-12-01") & (eo2.per < "2014-06-01")].dropna(subset=["est"]); print(c, "2005-mid2014 rows", len(g), "zero surprises", int(((g.act - g.est).abs() < 1e-9).sum()), "later split factor", s)
