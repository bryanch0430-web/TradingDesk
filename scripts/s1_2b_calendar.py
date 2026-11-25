"""Step 1.2: BLS archive (primary) vs ALFRED vintage dates (secondary), per release, 1999-03-10 ..
2026-11-13. Dates only; reads no market data.

BLS release date = date code in the archive file name (archives/<p>_MMDDYYYY.htm|pdf,
history/<p>_MMDDYY(YY).txt). One <li> per release.
Reconcile per release type:
  MATCHED            BLS date also an ALFRED vintage date
  BLS_ONLY           excluded (recorded)
  ALFRED_ONLY        recorded (never an event: BLS is primary)
Same-day dedup: CPI and EMPSIT on the same date -> one announcement day "CPI+EMPSIT"; the day is
MISMATCH if any of its BLS releases is BLS_ONLY.
R2 mask set = every BLS date and every ALFRED date in range (both types).
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd  # noqa: E402
from bs4 import BeautifulSoup  # noqa: E402

from s3 import audit, paths  # noqa: E402

PAGES = {"CPI": ("cpi", "Consumer Price Index"), "EMPSIT": ("empsit", "Employment Situation")}


def parse_code(code: str) -> pd.Timestamp:
    if len(code) == 8:
        return pd.Timestamp(f"{code[4:]}-{code[:2]}-{code[2:4]}")
    yy = int(code[4:])
    year = 1900 + yy if yy >= 90 else 2000 + yy
    return pd.Timestamp(f"{year}-{code[:2]}-{code[2:4]}")


def parse_bls(path: Path, prefix: str, title: str, rtype: str) -> tuple[pd.DataFrame, list]:
    soup = BeautifulSoup(path.read_bytes().decode("utf-8", "replace"), "lxml")
    pat = re.compile(rf"(?:archives|history)/{prefix}_(\d{{8}}|\d{{6}})[a-z]?\.(?:htm|pdf|txt)", re.I)
    rows, odd = [], []
    for li in soup.find_all("li"):
        text = li.get_text(" ", strip=True)
        if title not in text:
            continue
        codes = sorted(
            {m.group(1) for a in li.find_all("a", href=True) for m in [pat.search(a["href"])] if m}
        )
        if not codes:
            continue
        dates = sorted({parse_code(c) for c in codes})
        if len(dates) != 1:
            odd.append({"release_type": rtype, "label": text[:80], "dates": [str(d.date()) for d in dates]})
        label = text.split(title)[0].strip()
        rows.append(
            {"date": dates[0], "release_type": rtype, "reference_label": label, "n_date_codes": len(dates)}
        )
    return pd.DataFrame(rows), odd


def main() -> None:
    with audit.run(
        __file__,
        purpose="1.2 BLS archive vs ALFRED reconciliation (calendar only)",
        date_range=(paths.AMEX_START, paths.CAL_END),
        symbols=["CPI", "EMPSIT"],
    ) as rec:
        frames, odd_all = [], []
        for rtype, (prefix, title) in PAGES.items():
            df, odd = parse_bls(paths.RAW_CALENDAR / f"bls_archive_{prefix}.htm", prefix, title, rtype)
            frames.append(df)
            odd_all += odd
            rec.result(f"bls_{rtype}_all_releases", len(df))
            rec.result(f"bls_{rtype}_range", [str(df["date"].min().date()), str(df["date"].max().date())])
        bls = pd.concat(frames, ignore_index=True)
        dup = bls.duplicated(["date", "release_type"])
        rec.result("bls_duplicate_rows", int(dup.sum()))
        bls = bls[~dup]
        rec.result("li_with_multiple_date_codes", odd_all)

        lo, hi = pd.Timestamp(paths.AMEX_START), pd.Timestamp(paths.CAL_END)
        bls = bls[(bls["date"] >= lo) & (bls["date"] <= hi)].copy()
        alf = pd.read_parquet(paths.CLEANED / "alfred_vintage_dates.parquet")
        alf = alf[(alf["date"] >= lo) & (alf["date"] <= hi)]

        recs = []
        for rtype in PAGES:
            b = set(bls.loc[bls["release_type"] == rtype, "date"])
            a = set(alf.loc[alf["release_type"] == rtype, "date"])
            recs += [{"date": d, "release_type": rtype, "match": "MATCHED"} for d in b & a]
            recs += [{"date": d, "release_type": rtype, "match": "BLS_ONLY"} for d in b - a]
            recs += [{"date": d, "release_type": rtype, "match": "ALFRED_ONLY"} for d in a - b]
        cal = pd.DataFrame(recs).sort_values(["date", "release_type"]).reset_index(drop=True)
        cal = cal.merge(
            bls[["date", "release_type", "reference_label"]], how="left", on=["date", "release_type"]
        )
        out_raw = paths.CLEANED / "macro_release_calendar_1999_2026.parquet"
        cal.to_parquet(out_raw, index=False)
        rec.add_output(out_raw)

        mism = cal[cal["match"] != "MATCHED"].copy()
        mism["date"] = mism["date"].dt.date
        out_mm = paths.LOGS / "test_1_3_a_calendar_mismatches.csv"
        mism.to_csv(out_mm, index=False)
        rec.add_output(out_mm)

        bls_rel = cal[cal["match"] != "ALFRED_ONLY"]
        days = (
            bls_rel.groupby("date")
            .agg(
                types=("release_type", lambda s: "+".join(sorted(s))),
                any_bls_only=("match", lambda s: (s == "BLS_ONLY").any()),
            )
            .reset_index()
        )
        days["release_type"] = days["types"].map(
            {"CPI": "CPI", "EMPSIT": "EMPSIT", "CPI+EMPSIT": "CPI+EMPSIT"}
        )
        days["calendar_status"] = days["any_bls_only"].map({True: "MISMATCH", False: "MATCHED"})
        days = days[["date", "release_type", "calendar_status"]]
        out_days = paths.CLEANED / "announcement_days.parquet"
        days.to_parquet(out_days, index=False)
        rec.add_output(out_days)

        mask = sorted(set(cal["date"]))
        out_mask = paths.CLEANED / "r2_mask_dates.parquet"
        pd.DataFrame({"date": mask}).to_parquet(out_mask, index=False)
        rec.add_output(out_mask)

        summary = {
            "match_counts": {
                f"{k[0]}:{k[1]}": int(v) for k, v in cal.groupby(["release_type", "match"]).size().items()
            },
            "announcement_days_after_dedup": int(len(days)),
            "same_day_cpi_and_empsit": int((days["release_type"] == "CPI+EMPSIT").sum()),
            "days_excluded_mismatch": int((days["calendar_status"] == "MISMATCH").sum()),
            "r2_mask_dates": len(mask),
        }
        for k, v in summary.items():
            rec.result(k, v)
        print(summary)
        if odd_all:
            print("li with >1 date code:", odd_all)


if __name__ == "__main__":
    main()
