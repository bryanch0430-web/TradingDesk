"""Canadian companies left in the main set: business address and place of incorporation in submissions.zip."""

import json
import zipfile

import pandas as pd

from common import DATA, OUT

CANADA = {"A0", "A1", "A2", "A3", "A4", "A5", "A6", "A7", "A8", "A9", "B0", "Z4"}


def main() -> None:
    k = pd.read_parquet(OUT / "kinds.parquet", columns=["event_id", "cik", "symbol", "name_then"])
    rows = []
    with zipfile.ZipFile(DATA / "sec/submissions.zip") as z:
        for cik in sorted(k["cik"].unique()):
            j = json.loads(z.read(f"CIK{int(cik):010d}.json"))
            rows.append(
                (cik, j.get("stateOfIncorporation"), j["addresses"]["business"].get("stateOrCountry"))
            )
    s = pd.DataFrame(rows, columns=["cik", "inc", "seat"])
    k = k.merge(s, on="cik")
    k["inc_ca"], k["seat_ca"] = k["inc"].isin(CANADA), k["seat"].isin(CANADA)
    print(
        "companies", len(s), "no place of incorporation", int(s["inc"].isna().sum() + (s["inc"] == "").sum())
    )
    print(
        k.groupby(["inc_ca", "seat_ca"]).agg(events=("cik", "size"), companies=("cik", "nunique")).to_string()
    )
    x = k[k["inc_ca"] | k["seat_ca"]].groupby(["symbol", "name_then", "inc", "seat"], dropna=False).size()
    print(x.sort_values(ascending=False).head(40).to_string())
    k.to_parquet(OUT / "country.parquet", index=False)


if __name__ == "__main__":
    main()
