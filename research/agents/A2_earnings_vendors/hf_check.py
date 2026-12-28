"""Coverage of public earnings datasets for event dates 2005-2020 only. No price column exists or is read."""
import pandas as pd, sys
from hf_remote import open_pq
pd.set_option("display.width", 220); pd.set_option("display.max_columns", 20)
def yr(df, col, sym): 
    y = pd.to_datetime(df[col], errors="coerce", utc=True).dt.year
    return df.assign(y=y)[(y >= 2005) & (y <= 2020)].groupby("y")[sym].agg(["size", "nunique"]).T
which = sys.argv[1]
if which == "sovai":
    f = open_pq("sovai/earnings_surprise", "earnings_surprise.parquet")
    d = f.read(columns=["ticker", "date", "actual_earning_result", "estimated_earning", "eps_surprise", "date_pub"]).to_pandas()
    print("min date", d.date.min(), "min date_pub", d.date_pub.min()); d = d[d.date < "2021-01-01"]
    print("rows pre-2021", len(d), "tickers", d.ticker.nunique()); print("null share\n", d.isna().mean().round(3))
    a = d.dropna(subset=["actual_earning_result", "date_pub"]); a = a.drop_duplicates(["ticker", "date_pub"]); print("distinct ticker+date_pub", len(a)); print(yr(a, "date_pub", "ticker").to_string())
    print("with estimate:", a.estimated_earning.notna().mean())
    for t in ["LEH","WB","DNA","JAVA","SUNW","DELL","HNZ","CELG","AGN","MER","BSC","WYE","TWX","AET","MON","IBM","MSFT","AAPL"]:
        x = a[a.ticker == t].sort_values("date_pub"); print(t, len(x), x.date_pub.min(), x.date_pub.max())
    for t in ["IBM", "AAPL"]: print(a[a.ticker == t].sort_values("date_pub").tail(6).to_string())
    a.to_parquet(sys.argv[2] + "/sovai_pre2021.parquet")
elif which == "finz":
    d = open_pq("FinzData/sec-earnings-release-dates", "data/earnings_dates.parquet").read().to_pandas()
    print("min filed", d.filed.min()); d = d[d.filed < "2021-01-01"]; print(len(d)); print(yr(d, "filed", "cik").to_string()); print(d.timing.value_counts().to_string()); print(d.head(3).to_string())
    n = {"806085":"Lehman","36995":"Wachovia","318771":"Genentech","709519":"Sun Microsystems","826083":"Dell Inc","46640":"Heinz","816284":"Celgene","1578845":"Allergan plc","850693":"Allergan Inc","65100":"Merrill","1318605":"Tesla","51143":"IBM"}
    c = d.cik.str.lstrip("0")
    for k, v in n.items(): x = d[c == k]; print(k, v, len(x), x.filed.min(), x.filed.max(), x.ticker.unique()[:3])
    d.to_parquet(sys.argv[2] + "/finz_pre2021.parquet")
elif which == "zip":
    f = open_pq("ZipLime/earnings-calendar", "data/announcements/part-00000.parquet"); print(f.metadata.num_rows, [(x.name, str(x.type)) for x in f.schema_arrow])
    g = open_pq("ZipLime/earnings-calendar", "data/earnings/part-00000.parquet"); print(g.metadata.num_rows, [(x.name, str(x.type)) for x in g.schema_arrow])
