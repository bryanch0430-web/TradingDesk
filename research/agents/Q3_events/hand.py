"""Seeded cases from my own strata, worked out by slow.py and laid beside the dates of P3; then all rows."""

from datetime import date

import numpy as np
import pandas as pd

import slow
from common import OUT, session_table

SEED = 20261228


def strata(d: pd.DataFrame, ses: pd.DataFrame) -> dict[str, pd.Series]:
    day = d["ny"].dt.normalize()
    clock = d["ny"].dt.strftime("%H:%M:%S")
    days = ses["day"].reset_index(drop=True)
    gap = (days.shift(-1) - days).dt.days
    holiday_eve = days[(gap > 1) & ~((days.dt.day_of_week == 4) & (gap == 3))]
    half = ses.loc[ses["half"], "day"]
    dst = {pd.Timestamp(slow.nth_weekday(y, 3, 6, 2)) for y in range(2007, 2021)}
    dst |= {pd.Timestamp(slow.nth_weekday(y, 11, 6, 1)) for y in range(2007, 2021)}
    dst |= {pd.Timestamp(slow.nth_weekday(y, 4, 6, 1)) for y in range(2004, 2007)}
    dst |= {
        x for y in (2004, 2005, 2006) for x in pd.date_range(f"{y}-10-25", f"{y}-10-31") if x.weekday() == 6
    }
    closed = ~day.isin(days) & (day.dt.day_of_week < 5)
    near = pd.DatetimeIndex(sorted({x + pd.Timedelta(days=k) for x in dst for k in (-2, 1)}))
    return {
        "accepted 16:00:00 sharp": clock == "16:00:00",
        "accepted 09:30:00 sharp": clock == "09:30:00",
        "half day, 13:00 or later": day.isin(half) & (clock >= "13:00:00"),
        "half day, before 13:00": day.isin(half) & (clock < "13:00:00"),
        "eve of a holiday, after close": day.isin(holiday_eve) & ~day.isin(half) & (clock >= "16:00:00"),
        "no session on that day": ~day.isin(days),
        "Friday before or Monday after a clock change": day.isin(near),
        "report date on a weekend": d["report_date"].dt.day_of_week >= 5,
        "Friday evening": (day.dt.day_of_week == 4) & (clock >= "17:30:00"),
        "one session late": d["distance"] == 1,
        "stale, two or more": d["distance"] >= 2,
        "report date after acceptance": d["report_date"] > day,
        "weekday without session, report date one or more days before": closed & (d["report_date"] < day),
    }


def draw(d: pd.DataFrame, groups: dict[str, pd.Series], each: int = 5) -> pd.DataFrame:
    rng, parts, used = np.random.default_rng(SEED), [], set()
    for name, mask in groups.items():
        rows = [i for i in d.index[mask.fillna(False)] if i not in used]
        take = sorted(rng.choice(rows, size=min(each, len(rows)), replace=False))
        used |= set(take)
        parts.append(d.loc[take].assign(stratum=name))
    return pd.concat(parts)


def compute(d: pd.DataFrame) -> pd.DataFrame:
    rows = [
        slow.work_out(t.to_pydatetime(), r.date())
        for t, r in zip(
            d["used"].dt.floor("s"), d["report_date"].clip(lower=pd.Timestamp("1995-01-01")), strict=True
        )
    ]
    return pd.DataFrame(rows, index=d.index)


def main() -> None:
    d = pd.read_parquet(OUT / "diff_dates.parquet")
    ses = session_table()
    ses = ses[ses["day"] >= "2004-01-01"]
    mine = {x for x in pd.date_range("2004-01-01", "2021-12-31") if slow.is_session(x.date())}
    print("my holiday rules against exchange_calendars:", len(mine ^ set(ses["day"])), "days differ")
    halves = {x for x in mine if slow.half_day(x.date())}
    print("half days that differ:", sorted(str(x.date()) for x in halves ^ set(ses.loc[ses["half"], "day"])))
    x = d[d["drop_reason"] != "1_test_filer"]
    s = compute(x)
    for col, own in (("base_date", "b"), ("r_date", "r"), ("entry_date", "entry"), ("accepted_ny", "ny")):
        theirs = x[col] if col != "accepted_ny" else x[col].dt.floor("s")
        bad = theirs.notna() & (pd.to_datetime(s[own]) != theirs)
        print(
            f"slow loop, {len(x)} rows, {col}:",
            f"differs in {int(bad.sum())}, kept {int((bad & x['keep']).sum())}",
        )
    pick = draw(x, strata(x, ses))
    w = compute(pick)
    show = pd.DataFrame(
        {
            "stratum": pick["stratum"],
            "cik": pick["cik"],
            "sym": pick["symbol"],
            "report": pick["report_date"].dt.date,
            "accepted NY": pick["accepted_ny"].dt.strftime("%a %Y-%m-%d %H:%M:%S"),
            "lag": pick["lag"],
            "my dist": w["distance"],
            "b": w["b"],
            "R": w["r"],
            "e": w["entry"],
            "P3 b": pick["base_date"].dt.date,
            "P3 R": pick["r_date"].dt.date,
            "P3 e": pick["entry_date"].dt.date,
            "P3 result": pick["drop_reason"].replace("", "kept"),
        }
    )
    show["agree"] = (show["b"] == show["P3 b"]) & (show["R"] == show["P3 R"]) & (show["e"] == show["P3 e"])
    show.to_csv(OUT / "hand60.csv", index=False)
    print(len(show), "cases, agree", int(show["agree"].sum()))
    print(show.drop(columns=["cik"]).to_string(index=False))


if __name__ == "__main__":
    assert slow.easter(2018) == date(2018, 4, 1)
    main()
