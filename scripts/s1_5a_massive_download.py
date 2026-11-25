"""Step 1.5 / official-price test (download only): Massive QQQ 1-minute bars and daily bars,
2024-11-15 .. 2026-11-13, unadjusted. Raw JSON pages stored with SHA-256.

Raw files contain all bars of every day (incl. announcement days after 09:30); they are stored
only. Every later loader goes through s3.guard. This script prints only counts and dates.
Free tier: <= 5 requests/minute, so requests are spaced 13 s apart.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd  # noqa: E402

from s3 import audit, net, paths  # noqa: E402

BASE = "https://api.massive.com"
SPACING_S = 13.0


def fetch_pages(rec, key: str, path: str, rel_prefix: str) -> list[Path]:
    url = BASE + path
    params = {"adjusted": "false", "sort": "asc", "limit": 50000}
    saved, page = [], 0
    while url:
        r = net.get(url, params=params, headers={"Authorization": f"Bearer {key}"}, timeout=120)
        if r.status_code != 200:
            raise RuntimeError(f"Massive HTTP {r.status_code} on page {page} of {rel_prefix}")
        p = audit.save_raw(r.content, f"{rel_prefix}_p{page:02d}.json", audit.redact(url))
        rec.add_output(p)
        saved.append(p)
        body = json.loads(r.content)
        url = body.get("next_url")
        params = None  # next_url already carries the cursor
        page += 1
        time.sleep(SPACING_S)
    return saved


def main() -> None:
    with audit.run(
        __file__,
        purpose="download Massive QQQ minute + daily bars (raw only)",
        date_range=(paths.CAL_START, paths.CAL_END),
        symbols=["QQQ"],
        notes="raw only; no values computed or printed",
    ) as rec:
        key = net.env_key("MASSIVE_API_KEY")
        # Daily bars (one request).
        dp = fetch_pages(
            rec,
            key,
            f"/v2/aggs/ticker/QQQ/range/1/day/{paths.CAL_START}/{paths.CAL_END}",
            "official_price/massive_QQQ_1d",
        )
        nd = sum(len(json.loads(p.read_bytes()).get("results", [])) for p in dp)
        rec.result("daily_bars", nd)
        print(f"daily: {nd} bars in {len(dp)} page(s)")
        # Minute bars, month by month.
        months = pd.period_range(paths.CAL_START[:7], paths.CAL_END[:7], freq="M")
        total = 0
        first_ts = last_ts = None
        for m in months:
            start = max(pd.Timestamp(paths.CAL_START), m.start_time).date()
            end = min(pd.Timestamp(paths.CAL_END), m.end_time).date()
            pages = fetch_pages(
                rec, key, f"/v2/aggs/ticker/QQQ/range/1/minute/{start}/{end}", f"minute/massive_QQQ_1m_{m}"
            )
            for p in pages:
                res = json.loads(p.read_bytes()).get("results", [])
                total += len(res)
                if res:
                    first_ts = first_ts or res[0]["t"]
                    last_ts = res[-1]["t"]
            print(f"{m}: {len(pages)} page(s)")
        rng = [
            str(pd.Timestamp(x, unit="ms", tz="UTC").tz_convert("America/New_York")) if x else None
            for x in (first_ts, last_ts)
        ]
        rec.result("minute_bars", total)
        rec.result("minute_range_et", rng)
        print(f"minute: {total} bars, {rng[0]} .. {rng[1]}")


if __name__ == "__main__":
    main()
