"""Own event table from filings, header times and the calendar. Written before P3's code was opened.

Rules: RESEARCH_PLAN.md sections 3 and 12a (readings 2 to 5).
  R      first session whose close is strictly after acceptance
  b      last session whose close is strictly before acceptance; if exactly one session lies after
         the report date and up to the New York day of acceptance: last session before the report date
  entry  the session after R
  first  no Item 2.02 or Item 12 filing (8-K or 8-K/A) of the same company in the 45 calendar days before
"""

import duckdb
import pandas as pd

from common import FILINGS, OWN, ZIPLIME, connect, session_table

ITEM = r"(^|[,; ])(2\.02|12)([,; ]|$)"


def filings(con: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    """All earnings 8-Ks with the header time; the SEC zip time is kept beside it."""
    return con.execute(f"""
        with z as (select accession_number a, cik::bigint cik, min(announced_at) t, max(announced_at) t2
                   from '{ZIPLIME}' group by all)
        select f.cik, f.accessionNumber accession, f.form, f.items, f.filingDate::date filed,
               try_cast(nullif(f.reportDate, '') as date) report,
               z.t::timestamp header, z.t is distinct from z.t2 two_times,
               try_cast(nullif(f.acceptanceDateTime, '') as timestamptz)::timestamp zip_time
        from '{FILINGS}' f left join z on z.a = f.accessionNumber and z.cik = f.cik
        where f.form in ('8-K', '8-K/A') and regexp_matches(f.items, '{ITEM}')""").df()


def dates(con: duckdb.DuckDBPyConnection, ev: pd.DataFrame, ses: pd.DataFrame, clock: str) -> pd.DataFrame:
    """b, R, entry and the distance for the time column `clock`, by range joins on the session table."""
    con.register("ev", ev)
    con.register("ses", ses)
    return con.execute(f"""
        -- x: last session up to the day of acceptance; y: up to the report date; z: before the report date
        with e as (select row_number() over (order by cik, accession) id, *, {clock} t,
                          timezone('America/New_York', timezone('UTC', {clock})) ny from ev),
        r as (select e.id, s.n rn from e asof join ses s on e.t < s.close_utc),
        b as (select e.id, s.n bn from e asof join ses s on e.t > s.close_utc),
        x as (select e.id, s.n xn from e asof join ses s on e.ny::date >= s.day),
        y as (select e.id, s.n yn from e asof join ses s on e.report >= s.day),
        z as (select e.id, s.n zn from e asof join ses s on e.report > s.day)
        select e.* exclude (id), r.rn, b.bn, case when yn is not null then greatest(xn - yn, 0) end distance,
               yn > xn as report_later, zn, case when xn - yn = 1 then zn else bn end base_n, rn + 1 entry_n
        from e left join r using (id) left join b using (id) left join x using (id)
               left join y using (id) left join z using (id)
        order by id""").df()


def first_news(ev: pd.DataFrame, forms: tuple[str, ...], days: int = 45) -> pd.Series:
    """Calendar days in New York since the filing before it of the same company, among the given forms."""
    use = ev[ev["form"].isin(forms)].sort_values(["cik", "t", "accession"], kind="stable")
    gap = use["ny"].dt.normalize().groupby(use["cik"]).diff().dt.days
    return gap.reindex(ev.index)


def build() -> pd.DataFrame:
    con = connect()
    ses = session_table()
    ev = filings(con)
    ev["used"] = ev["header"].fillna(ev["zip_time"])
    out = dates(con, ev, ses, "used")
    out["gap_all"] = first_news(out, ("8-K", "8-K/A"))
    out["gap_8k"] = first_news(out, ("8-K",))
    day = ses.set_index("n")["day"]
    for name, col in (("base_day", "base_n"), ("r_day", "rn"), ("entry_day", "entry_n"), ("strict_b", "bn")):
        out[name] = out[col].map(day)
    return out


if __name__ == "__main__":
    table = build()
    table.to_parquet(OWN, index=False)
    print(len(table), table["form"].value_counts().to_dict())
    print("header missing", int(table["header"].isna().sum()), "no report", int(table["report"].isna().sum()))
    print("two header times", int(table["two_times"].sum()))
    print("null b/R/distance", table[["bn", "rn", "distance"]].isna().sum().to_dict())
    print(table["distance"].clip(upper=3).value_counts().to_dict())
