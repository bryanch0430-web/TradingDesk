"""Step 1.2 (secondary source): ALFRED vintage dates for CPIAUCSL and PAYEMS.

Saves raw JSON (SHA-256 logged) and a parsed parquet of vintage dates within
1999-03-10 .. 2026-11-13. Reads no market data.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd  # noqa: E402

from s3 import audit, net, paths  # noqa: E402

SERIES = {"CPI": "CPIAUCSL", "EMPSIT": "PAYEMS"}
URL = "https://api.stlouisfed.org/fred/series/vintagedates"


def main() -> None:
    with audit.run(
        __file__,
        purpose="1.2 ALFRED vintage dates (calendar only)",
        date_range=(paths.AMEX_START, paths.CAL_END),
        symbols=list(SERIES.values()),
    ) as rec:
        key = net.env_key("FRED_API_KEY")
        rows = []
        for rtype, sid in SERIES.items():
            params = {
                "series_id": sid,
                "file_type": "json",
                "api_key": key,
                "realtime_start": "1776-07-04",
                "realtime_end": "9999-12-31",
                "limit": 10000,
            }
            r = net.get(URL, params=params)
            rec.result(f"http_{sid}", r.status_code)
            if r.status_code != 200:
                raise RuntimeError(f"ALFRED {sid} HTTP {r.status_code}")
            src = f"{URL}?series_id={sid}&file_type=json&realtime_start=1776-07-04&limit=10000"
            p = audit.save_raw(r.content, f"calendar/alfred_vintagedates_{sid}.json", src)
            rec.add_output(p)
            dates = json.loads(r.content)["vintage_dates"]
            rows += [{"date": d, "release_type": rtype, "series_id": sid} for d in dates]
        df = pd.DataFrame(rows)
        df["date"] = pd.to_datetime(df["date"])
        df = df[(df["date"] >= paths.AMEX_START) & (df["date"] <= paths.CAL_END)]
        out = paths.CLEANED / "alfred_vintage_dates.parquet"
        df.to_parquet(out, index=False)
        rec.add_output(out)
        counts = df.groupby("release_type").size().to_dict()
        rec.result("vintage_counts_in_range", counts)
        print("ALFRED vintage dates in range:", counts)


if __name__ == "__main__":
    main()
