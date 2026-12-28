"""Order proofs on every dated row of P3's table, in UTC, with my session table; calendar against SPY bars."""

import numpy as np
import pandas as pd

from common import DATA, EVENTS, connect, session_table


def order(ev: pd.DataFrame, ses: pd.DataFrame) -> dict[str, tuple[int, int]]:
    """Violations (all rows, kept rows) of each rule."""
    opens, closes = ses.set_index("day")["open_utc"], ses.set_index("day")["close_utc"]
    number = ses.set_index("day")["n"]
    t = ev["accepted_utc"].dt.tz_convert("UTC").dt.tz_localize(None)
    base, r, entry = (ev[c].map(number) for c in ("base_date", "r_date", "entry_date"))
    d0 = ev["base_d0_date"].map(number)
    before_r = (r - 1).map(ses.set_index("n")["close_utc"])
    has = ev["entry_date"].notna()
    bad = {
        "base, R or entry is no session": base.isna() | r.isna() | (has & entry.isna()),
        "close(base) >= acceptance": ev["base_date"].map(closes) >= t,
        "close(base) > acceptance": ev["base_date"].map(closes) > t,
        "close(R) <= acceptance": ev["r_date"].map(closes) <= t,
        "R is not the first such session": before_r > t,
        "entry is not R + 1": has & (entry != r + 1),
        "open(entry) <= acceptance": has & (ev["entry_date"].map(opens) <= t),
        "base >= R": base >= r,
        "base_d0 not before the report date": ev["base_d0_date"] >= ev["report_date"],
        "base_d0 later than base": d0 > base,
        "no entry date but entry in 2020 or before": ~has
        & (r + 1).map(ses.set_index("n")["day"]).lt("2021-01-01"),
        "entry or R in 2021 on a kept row": ev["keep"] & (~has | (ev["r_date"] >= "2021-01-01")),
    }
    return {name: (int(x.sum()), int((x & ev["keep"]).sum())) for name, x in bad.items()}


def slack(ev: pd.DataFrame, ses: pd.DataFrame) -> pd.Series:
    """Hours from acceptance to the opening of the entry session, kept rows."""
    k = ev[ev["keep"]]
    t = k["accepted_utc"].dt.tz_convert("UTC").dt.tz_localize(None)
    return (k["entry_date"].map(ses.set_index("day")["open_utc"]) - t).dt.total_seconds() / 3600


def calendar(ses: pd.DataFrame) -> None:
    con = connect()
    spy = con.execute(f"""select d::timestamp as day, m0, m1, n from read_parquet('{
        (DATA / "hf").as_posix()
    }/d_*.parquet')
                          where ticker = 'SPY' order by d""").df()
    s = ses[(ses["day"] >= "2004-01-01") & (ses["day"] < "2021-01-01")].merge(spy, on="day", how="outer")
    print(
        "sessions",
        len(s),
        "without SPY",
        int(s["m1"].isna().sum()),
        "SPY without session",
        int(s["n_x"].isna().sum()),
    )
    print(
        "half days in the calendar",
        int(s["half"].sum()),
        "their last SPY minutes",
        s.loc[s["half"].astype(bool), "m1"].value_counts().to_dict(),
    )
    odd = s[~s["half"].astype(bool) & (s["m1"] < 950)]
    print(
        "full days on which SPY stops early:",
        odd[["day", "m1"]].to_string(index=False) if len(odd) else "none",
    )


def clock(ev: pd.DataFrame) -> None:
    """The rush of filings after 16:00 must stand at the same New York minute in summer and winter."""
    t = ev["accepted_ny"]
    summer = (
        t.dt.tz_localize("America/New_York", ambiguous=True).dt.tz_convert("UTC").dt.hour - t.dt.hour
    ) % 24 == 4
    minute = t.dt.hour * 60 + t.dt.minute
    for name, part in (("summer time", summer), ("winter time", ~summer)):
        share = [float(np.mean((minute[part] >= a) & (minute[part] < a + 5))) for a in range(945, 985, 5)]
        print(name, int(part.sum()), "share per 5 minutes from 15:45:", [f"{x:.3f}" for x in share])
    print(
        "before 06:00 or from 22:00:",
        int(((minute < 360) | (minute >= 1320)).sum()),
        "kept",
        int((((minute < 360) | (minute >= 1320)) & ev["keep"]).sum()),
    )


if __name__ == "__main__":
    table, sessions = pd.read_parquet(EVENTS), session_table()
    print("rows", len(table), "kept", int(table["keep"].sum()))
    for rule, count in order(table, sessions).items():
        print(f"{rule:45s} all {count[0]:6d} kept {count[1]:6d}")
    print("hours from acceptance to entry, kept:", slack(table, sessions).describe().round(2).to_dict())
    calendar(sessions)
    clock(table)
