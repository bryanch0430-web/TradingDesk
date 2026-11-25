"""Step 1.3 (download only): QQQ daily bars from yfinance (primary) and Stooq (check).

Stores raw CSV with SHA-256. Prints only row counts / date ranges, never prices.
Upper date bound = 2026-11-13 (end of execution-calibration period).
"""

from __future__ import annotations

import io
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd  # noqa: E402
import yfinance as yf  # noqa: E402

from s3 import audit, net, paths  # noqa: E402

STOOQ_URL = "https://stooq.com/q/d/l/?s=qqq.us&i=d"


def main() -> None:
    with audit.run(
        __file__,
        purpose="1.3 download QQQ daily (raw only, no computation)",
        date_range=(paths.AMEX_START, paths.STAGE1_DATE_MAX),
        symbols=["QQQ"],
        notes="raw files contain all days; no values computed or printed",
    ) as rec:
        # yfinance: unadjusted for dividends (auto_adjust=False), with actions.
        t = yf.Ticker("QQQ")
        df = t.history(
            start=paths.AMEX_START,
            end="2026-11-14",
            interval="1d",
            auto_adjust=False,
            actions=True,
            back_adjust=False,
        )
        if df.empty:
            raise RuntimeError("yfinance returned no rows")
        buf = io.StringIO()
        df.to_csv(buf)
        p = audit.save_raw(
            buf.getvalue().encode(),
            "daily/yfinance_QQQ_1d.csv",
            f"yfinance {yf.__version__} Ticker('QQQ').history(start={paths.AMEX_START}, "
            "end=2026-11-14, auto_adjust=False, actions=True)",
        )
        rec.add_output(p)
        idx = pd.DatetimeIndex(df.index)
        rec.result("yfinance_rows", len(df))
        rec.result("yfinance_range", [str(idx.min().date()), str(idx.max().date())])
        print(f"yfinance: {len(df)} rows, {idx.min().date()} .. {idx.max().date()}, cols={list(df.columns)}")

        # Stooq
        r = net.get(STOOQ_URL)
        rec.result("stooq_http", r.status_code)
        ctype = r.headers.get("Content-Type", "")
        head = r.content[:60].decode("utf-8", "replace").splitlines()[0] if r.content else ""
        print(f"stooq: HTTP {r.status_code}, content-type={ctype}, first line header={head!r}")
        if r.status_code == 200 and head.lower().startswith("date"):
            p2 = audit.save_raw(r.content, "daily/stooq_QQQ_US_1d.csv", STOOQ_URL)
            rec.add_output(p2)
            s = pd.read_csv(io.BytesIO(r.content), usecols=["Date"])
            rec.result("stooq_rows", len(s))
            print(f"stooq: {len(s)} rows, {s['Date'].min()} .. {s['Date'].max()}")
        else:
            rec.result("stooq_status", "NOT_CSV")
            print("stooq: response is not CSV; not saved")


if __name__ == "__main__":
    main()
