"""Step 1.4 (S3-C4): H_max = max over development-period NON-announcement days of
max((O - L)/O, (H - O)/O); stress = max(10%, H_max). Frozen (SHA-256) per spec 1.4.

Input set excludes: every R2 mask date (BLS U ALFRED, which includes calendar-mismatch dates) and
EXCLUDE_DATA_ERROR days. Acceptance: intersection with announcement dates == 0; stress >= 0.10.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd  # noqa: E402

from s3 import audit, guard, paths  # noqa: E402


def main() -> None:
    with audit.run(
        __file__,
        purpose="1.4 C4 H_max on development non-announcement days",
        date_range=(paths.DEV_START, paths.DEV_END),
        symbols=["QQQ"],
    ) as rec:
        mask = guard.to_date_set(pd.read_parquet(paths.CLEANED / "r2_mask_dates.parquet")["date"])
        d = pd.read_parquet(
            paths.CLEANED / "qqq_daily_cleaned_1999_2026.parquet",
            columns=["date", "Open", "High", "Low", "exclude_data_error"],
        )
        d = d[(d["date"] >= paths.DEV_START) & (d["date"] <= paths.DEV_END)]
        is_ann = d["date"].dt.date.isin(mask)
        n_ann_in_range = int(is_ann.sum())
        s = d[~is_ann & ~d["exclude_data_error"]].copy()
        inter = int(s["date"].dt.date.isin(mask).sum())
        if inter != 0 or s[["Open", "High", "Low"]].isna().any().any():
            raise RuntimeError("input set touches announcement days or has missing values")
        s["adv"] = pd.concat(
            [(s["Open"] - s["Low"]) / s["Open"], (s["High"] - s["Open"]) / s["Open"]], axis=1
        ).max(axis=1)
        i = s["adv"].idxmax()
        h_max = float(s.loc[i, "adv"])
        side = (
            "down (O-L)/O"
            if (s.loc[i, "Open"] - s.loc[i, "Low"]) >= (s.loc[i, "High"] - s.loc[i, "Open"])
            else "up (H-O)/O"
        )
        stress = max(0.10, h_max)
        out = paths.CLEANED / "calibration_s3_c4_stress.json"
        payload = {
            "label": "S3-C4 (development non-announcement days; daily-bar proxy)",
            "date_range": [paths.DEV_START, paths.DEV_END],
            "n_days_used": int(len(s)),
            "announcement_days_removed": n_ann_in_range,
            "data_error_days_removed": int((~is_ann & d["exclude_data_error"]).sum()),
            "intersection_with_announcement_days": inter,
            "H_max": h_max,
            "H_max_date": str(s.loc[i, "date"].date()),
            "H_max_side": side,
            "stress": stress,
            "stress_rule": "max(10%, H_max)",
            "acceptance": {"intersection_eq_0": inter == 0, "stress_ge_0.10": stress >= 0.10},
            "caveat": "historical maximum is not an upper bound on future loss (spec)",
        }
        out.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        rec.add_output(out)
        digest = audit.freeze(out, "S3-C4 stress")
        rec.result("H_max", h_max)
        rec.result("stress", stress)
        rec.result("frozen_sha256", digest)
        print(json.dumps(payload, indent=1))


if __name__ == "__main__":
    main()
