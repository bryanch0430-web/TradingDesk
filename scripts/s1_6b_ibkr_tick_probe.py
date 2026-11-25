"""Official-price candidate (a): IBKR historical trade ticks with condition codes. ONE attempt,
read-only connection, no retries, no subscriptions.

Day: 2026-11-12 (verified below: XNYS full session, not in the R2 mask, previous session not in the
mask either). One session, two requests: ticks from 09:29:55 and from 15:59:55 ET (TRADES,
useRth=False). If IBKR replies that market-data permissions are missing, the result is recorded
as "未測:需訂閱" (NOT_TESTED_NEEDS_SUBSCRIPTION).
Account ids masked; prints only condition-code summaries.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd  # noqa: E402

from s3 import audit, daily, guard, paths  # noqa: E402

DAY = "2026-11-12"
SUB_CODES = {354, 10089, 10090, 10167, 10168, 162, 10197}
# attempt 1 (2026-11-14): windows hit the 1,000-tick cap before the crosses.
# attempt 2 (user-approved 2026-11-15): start exactly at 09:30:00 and 16:00:00 ET.
ATTEMPTS = {"1": ("09:29:55", "15:59:55"), "2": ("09:30:00", "16:00:00")}
# attempt 3 (user-approved 2026-11-15): open only, endDateTime 09:30:01 ET (ticks ending there).
END_ONLY = {"3": "09:30:01"}
# attempt 4 (user-approved 2026-11-15, final): open only, one request from 09:30:01 ET; only ticks up
# to 09:30:10 ET are examined, and only for opening-auction codes. No prices printed.
WINDOW_ONLY = {"4": ("09:30:01", "09:30:10")}
OPEN_CODES = set("OQ")


def main() -> None:
    attempt = sys.argv[1] if len(sys.argv) > 1 else "1"
    if attempt in WINDOW_ONLY:
        w0, w1 = WINDOW_ONLY[attempt]
        t_open, t_close = f"{w0}-{w1}", "not requested"
        requests = [("open", f"{DAY.replace('-', '')} {w0} US/Eastern", "")]
    elif attempt in END_ONLY:
        t_open, t_close = f"end {END_ONLY[attempt]}", "not requested"
        requests = [("open", "", f"{DAY.replace('-', '')} {END_ONLY[attempt]} US/Eastern")]
    else:
        t_open, t_close = ATTEMPTS[attempt]
        requests = [
            ("open", f"{DAY.replace('-', '')} {t_open} US/Eastern", ""),
            ("close", f"{DAY.replace('-', '')} {t_close} US/Eastern", ""),
        ]
    with audit.run(
        __file__,
        purpose=f"official price candidate (a): IBKR tick probe, attempt {attempt} ({t_open}, {t_close} ET)",
        date_range=(DAY, DAY),
        symbols=["QQQ"],
        notes="non-announcement day; read-only",
    ) as rec:
        mask = guard.to_date_set(pd.read_parquet(paths.CLEANED / "r2_mask_dates.parquet")["date"])
        sess = sorted(daily.sessions("2026-11-01", DAY))
        day = pd.Timestamp(DAY).date()
        if (
            day not in sess
            or day in mask
            or sess[sess.index(day) - 1] in mask
            or day in daily.early_closes(DAY, DAY)
        ):
            raise RuntimeError("probe day is not a clean non-announcement full session")

        from ib_async import IB, Stock

        ib = IB()
        errors: list[dict] = []
        ib.errorEvent += lambda reqId, code, msg, contract: errors.append(
            {"code": code, "msg": audit.redact(str(msg))}
        )
        ib.connect("127.0.0.1", 7497, clientId=918, readonly=True, timeout=15)
        try:
            accts = list(ib.managedAccounts())
            rec.result("managed_accounts_masked", [a[:2] + "***" + a[-2:] for a in accts])
            qqq = Stock("QQQ", "SMART", "USD", primaryExchange="NASDAQ")
            ib.qualifyContracts(qqq)
            out = {}
            for label, start, end in requests:
                ticks = ib.reqHistoricalTicks(
                    qqq,
                    startDateTime=start,
                    endDateTime=end,
                    numberOfTicks=1000,
                    whatToShow="TRADES",
                    useRth=False,
                    ignoreSize=False,
                )
                ib.sleep(1)
                out[label] = [
                    {
                        "time": str(t.time),
                        "price": t.price,
                        "size": t.size,
                        "exchange": t.exchange,
                        "conditions": t.specialConditions,
                        "pastLimit": t.tickAttribLast.pastLimit,
                        "unreported": t.tickAttribLast.unreported,
                    }
                    for t in (ticks or [])
                ]
            raw = json.dumps({"day": DAY, "ticks": out, "errors": errors}, indent=1).encode()
            p = audit.save_raw(
                raw,
                f"official_price/ibkr_QQQ_ticks_{DAY}"
                + ("" if attempt == "1" else f"_attempt{attempt}")
                + ".json",
                f"ib_async reqHistoricalTicks QQQ TRADES {DAY} {t_open} and {t_close} ET, 1000 ticks",
            )
            rec.add_output(p)
        finally:
            ib.disconnect()

        need_sub = any(e["code"] in SUB_CODES for e in errors)
        n_open, n_close = len(out.get("open", [])), len(out.get("close", []))
        if need_sub and n_open == 0 and n_close == 0:
            status = "未測:需訂閱 (NOT_TESTED_NEEDS_SUBSCRIPTION)"
        elif n_open == 0 and n_close == 0:
            status = "NO_TICKS_RETURNED"
        else:
            status = "TICKS_RECEIVED"
        summary = {"status": status, "errors": errors, "n_ticks": {"open": n_open, "close": n_close}}
        if attempt in WINDOW_ONLY:
            w0, w1 = WINDOW_ONLY[attempt]
            lo = pd.Timestamp(f"{DAY} {w0}", tz="America/New_York")
            hi = pd.Timestamp(f"{DAY} {w1}", tz="America/New_York")
            df = pd.DataFrame(out.get("open", []), columns=["time", "exchange", "conditions", "size"])
            ts = pd.to_datetime(df["time"], utc=True).dt.tz_convert("America/New_York")
            win = df[(ts >= lo) & (ts <= hi)]
            hits = win[win["conditions"].fillna("").map(lambda s: bool(OPEN_CODES & set(s)))]
            summary = {
                "status": status,
                "non_farm_errors": [e for e in errors if e["code"] not in (2104, 2106, 2158)],
                "n_ticks_returned": n_open,
                "returned_time_range_et": [str(ts.min()), str(ts.max())] if n_open else None,
                "window_et": [w0, w1],
                "window_fully_covered": bool(n_open and ts.max() >= hi),
                "n_ticks_in_window": int(len(win)),
                "condition_chars_in_window": dict(
                    pd.Series([c for s in win["conditions"].fillna("") for c in s if c != " "])
                    .value_counts()
                    .astype(int)
                ),
                "opening_auction_hits_no_price": hits.assign(time=hits["time"].astype(str)).to_dict(
                    "records"
                ),
            }
            rec.result("summary", summary)
            print(json.dumps(summary, indent=1, ensure_ascii=False, default=str))
            return
        for label in ("open", "close"):
            ticks = out.get(label, [])
            if ticks:
                df = pd.DataFrame(ticks)
                summary[f"{label}_time_range"] = [df["time"].min(), df["time"].max()]
                summary[f"{label}_condition_combos"] = (
                    df.groupby(["exchange", "conditions"])
                    .size()
                    .sort_values(ascending=False)
                    .head(15)
                    .rename_axis(["exchange", "conditions"])
                    .reset_index(name="n")
                    .to_dict("records")
                )
        rec.result("summary", summary)
        print(json.dumps(summary, indent=1, ensure_ascii=False, default=str))


if __name__ == "__main__":
    main()
