"""Counts the rows on which E and F are known to differ. For the lead, before the first run.

    python precheck.py FOLDER

Reads the bars of 2004 to 2014 only and computes no return and no result: every line is a count of rows of the
input. All counts 0 (and the first line "ok") = none of the data-dependent differences of REPORT.md can occur.
"""

import json
import sys
from datetime import UTC, datetime
from pathlib import Path

import duckdb
import exchange_calendars as xc

LAST = "2014-12-31"


def main(folder: Path) -> int:
    db = duckdb.connect(config={"threads": 4, "memory_limit": "2GB"})
    at = folder.as_posix()
    files = [f"{at}/bars_{y}.parquet" for y in range(2004, 2015)]
    days = xc.get_calendar("XNYS", start="2003-06-02", end="2015-12-31").sessions
    db.register("sessions", days.to_frame(name="d").reset_index(drop=True))
    db.execute(f"create view bars as select sid, d::date d, open_ok, close_ok, dv from read_parquet({files})")
    db.execute(f"create view b as select * from bars where d <= date '{LAST}'")
    for name in ("events", "eps", "delist", "securities"):
        db.execute(f"create view {name} as select * from '{at}/{name}.parquet'")
    ny = "timezone('America/New_York', acceptance::timestamptz)"
    zone = db.sql("select typeof(acceptance) from events limit 1").fetchall()[0][0]
    if "TIME ZONE" not in zone and "TZ" not in zone:
        ny = "timezone('America/New_York', timezone('UTC', acceptance))"
    empty = "coalesce({}, '') = ''"
    checks = {
        "bars with a price but no dollars traded (D1)": """from b
            where close_ok is not null and coalesce(dv, 0) <= 0""",
        "bars with a price of 0 or less (D7)": "from b where open_ok <= 0 or close_ok <= 0",
        "bars on a day that is no NYSE session (D5)": "from b where d not in (select d::date from sessions)",
        "bars after last_day of delist.parquet (D6)": f"""from b join delist x using (sid)
            where b.d > x.last_day::date and x.last_day::date <= date '{LAST}'""",
        "ended series without exchange, but with one in securities.parquet (D2)": f"""from delist x
            join securities s using (sid)
            where {empty.format("x.exchange")} and not {empty.format("s.exchange")}
            and x.last_day::date <= date '{LAST}' and coalesce(x.reason, '') <> 'takeover'""",
        "eps rows whose status contradicts method and figures (D4)": """from eps where (status = 'ok') <>
            (coalesce(method, '') like 'table:%' and isfinite(coalesce(eps, 'nan'::double))
             and isfinite(coalesce(eps_year_ago, 'nan'::double)))""",
        "filings of 2004-08-23 or later without Item 2.02 (D3)": f"""from events
            where coalesce({ny}::date, filing_date::date) between date '2004-08-23' and date '{LAST}'
            and not contains(coalesce(items::varchar, ''), '2.02')""",
        "accession numbers in more than one row (D8)": """from (select accession from events
            group by 1 having count(*) > 1)""",
        "filings accepted between midnight and 05:00 New York (D9)": f"from events where hour({ny}) < 5",
    }
    chart = json.loads((folder / "irx.json").read_text(encoding="utf-8"))["chart"]["result"][0]
    first = datetime.fromtimestamp(min(chart["timestamp"]), UTC).date()
    late = str(first) >= "2003-06-02"
    print(
        f"{'F STOPS' if late else 'ok':>9}  irx.json starts on {first}; F needs a day before 2003-06-02 (D10)"
    )
    found = int(late)
    for name, query in checks.items():
        n = db.sql(f"select count(*) {query}").fetchall()[0][0]
        found += n > 0
        print(f"{n:9}  {name}")
    return int(found > 0)


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1])))
