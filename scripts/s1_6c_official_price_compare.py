"""Official-price source test (E note): compare daily Open and Close between candidates on
NON-announcement days of 2024-11-15 .. 2026-11-13. Only between-source differences are output.
No pass/fail judgement (the 1 bp criterion is reported, not applied; user decides).

Candidates: (b) Massive daily o/c, (c) Nasdaq website historical, (d) yfinance daily.
(a) IBKR ticks: see s1_6b_ibkr_tick_probe.py (one attempt).
Announcement days are removed BEFORE any difference is computed.
"""

from __future__ import annotations

import itertools
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd  # noqa: E402

from s3 import audit, daily, guard, paths  # noqa: E402


def load_massive() -> pd.DataFrame:
    res = []
    for f in sorted(paths.RAW_OFFICIAL.glob("massive_QQQ_1d_p*.json")):
        res += json.loads(f.read_bytes())["results"]
    df = pd.DataFrame(res)
    df["date"] = (
        pd.to_datetime(df["t"], unit="ms", utc=True)
        .dt.tz_convert("America/New_York")
        .dt.tz_localize(None)
        .dt.normalize()
    )
    return df.set_index("date")[["o", "c"]].rename(columns={"o": "open", "c": "close"})


def load_nasdaq() -> pd.DataFrame:
    f = paths.RAW_OFFICIAL / "nasdaq_QQQ_historical_2024-11-15_2026-11-13.json"
    rows = json.loads(f.read_bytes())["data"]["tradesTable"]["rows"]
    df = pd.DataFrame(rows)
    df["date"] = pd.to_datetime(df["date"], format="%m/%d/%Y")
    for c in ("open", "close"):
        df[c] = df[c].str.replace("$", "", regex=False).str.replace(",", "", regex=False).astype(float)
    return df.set_index("date")[["open", "close"]]


def load_yf() -> pd.DataFrame:
    df = daily.load_yf_raw(paths.RAW_DAILY / "yfinance_QQQ_1d.csv")
    return df[["Open", "Close"]].rename(columns={"Open": "open", "Close": "close"})


def main() -> None:
    with audit.run(
        __file__,
        purpose="official price source test: between-source diffs, non-announcement days",
        date_range=(paths.CAL_START, paths.CAL_END),
        symbols=["QQQ"],
        notes="announcement days dropped before computing",
    ) as rec:
        mask = guard.to_date_set(pd.read_parquet(paths.CLEANED / "r2_mask_dates.parquet")["date"])
        src = {"massive_b": load_massive(), "nasdaq_c": load_nasdaq(), "yfinance_d": load_yf()}
        for k, v in src.items():
            v = v[(v.index >= paths.CAL_START) & (v.index <= paths.CAL_END)]
            src[k] = v[~pd.Series(v.index.date, index=v.index).isin(mask)]
        rep = {
            "label": "official price source test - between-source differences only, no verdict",
            "non_announcement_days_per_source": {k: int(len(v)) for k, v in src.items()},
            "auction_identifiable": {
                "massive_b": "no flag in daily bars",
                "nasdaq_c": "no flag in website table",
                "yfinance_d": "no flag",
                "ibkr_a": "see tick probe",
            },
            "pairs": {},
        }
        for (na, a), (nb, b) in itertools.combinations(src.items(), 2):
            common = a.index.intersection(b.index)
            pr = {"common_days": int(len(common))}
            for f in ("open", "close"):
                d = (a.loc[common, f] - b.loc[common, f]).abs() / b.loc[common, f] * 1e4
                top = d.sort_values(ascending=False).head(5)
                pr[f] = {
                    "mean_abs_bps": round(float(d.mean()), 3),
                    "median_abs_bps": round(float(d.median()), 3),
                    "max_abs_bps": round(float(d.max()), 3),
                    "share_le_1bp": round(float((d <= 1).mean()), 4),
                    "days_gt_1bp": int((d > 1).sum()),
                    "largest_5": {str(k.date()): round(float(v), 2) for k, v in top.items()},
                }
            rep["pairs"][f"{na} vs {nb}"] = pr
        out = paths.REPORTS / "official_price_source_test_non_announcement.json"
        out.write_text(json.dumps(rep, indent=2), encoding="utf-8")
        rec.add_output(out)
        rec.result(
            "pairs_summary",
            {k: {f: v[f]["share_le_1bp"] for f in ("open", "close")} for k, v in rep["pairs"].items()},
        )
        print(json.dumps(rep, indent=1))


if __name__ == "__main__":
    main()
