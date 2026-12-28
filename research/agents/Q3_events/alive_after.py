"""'Takeovers' whose company still has public shareholders 120 to 700 days later: insider forms, proxy,
own ticker.

Reads submissions.zip for series that P3 pays in full as a takeover and that keep reporting; dates to
2020-12-31.
"""

import zipfile

import pandas as pd

from common import DATA, OUT
from delist80 import filings


def main() -> None:
    j = pd.read_parquet(OUT / "delist_pop.parquet")
    x = j[j["reason"].isin(["acquisition", "acquisition_docs"]) & (j["quarters"] >= 1) & (j["n_events"] > 0)]
    rows = []
    with zipfile.ZipFile(DATA / "sec/submissions.zip") as z:
        for _, r in x.iterrows():
            name, _, t = filings(z, int(r["cik"]))
            day = (pd.to_datetime(t["filingDate"]) - pd.Timestamp(r["last_day"])).dt.days
            late = t[day.between(120, 700)]
            n = late["form"].value_counts()
            notice = sorted(day[t["items"].str.contains("3.01", regex=False) & day.between(-120, 30)])
            rows.append(
                {
                    "symbol": r["symbol"],
                    "filer": name[:60],
                    "last_day": r["last_day"],
                    "reason": r["reason"],
                    "f4": int(n.get("4", 0)),
                    "proxy": int(n.get("DEF 14A", 0)),
                    "g13": int(n.get("SC 13G", 0) + n.get("SC 13G/A", 0)),
                    "quarters": r["quarters"],
                    "d_201": r["d_201"],
                    "d_501": r["d_501"],
                    "d_docs": r["d_docs"],
                    "n301": notice[:4],
                    "dv": r["dv"],
                }
            )
    out = pd.DataFrame(rows)
    out.to_csv(OUT / "alive_after.csv", index=False)
    pub = out[(out["f4"] >= 3) & (out["proxy"] > 0) | (out["f4"] >= 10)]
    print(len(out), "read;", len(pub), "with insider forms and a proxy, or ten insider forms, later")
    print(pub.sort_values("dv", ascending=False).to_string(index=False))


if __name__ == "__main__":
    main()
