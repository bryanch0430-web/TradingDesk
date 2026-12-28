"""Trailing 60-day median dollar volume per symbol and day, the `adv_usd` argument of costs.cost.

The window holds the last 60 rows of the symbol BEFORE the day, so the figure is known at its open.
The minute set has the symbol of the day: after a change of symbol the window starts again. Days without a
trade have no row and are skipped, which overstates the volume of a stock that does not trade every day.
  n60        rows in the window
  first_day  first date in the window. After a long halt, or when another company takes over a symbol, it lies
             far back: drop windows that span more than about 100 calendar days.

usage: python adv.py <folder with d_YYYY-MM.parquet> <out folder> <first year> <last year>
"""

import pathlib
import sys

import duckdb

SQL = """
select * from (
  select ticker, d, median(dv) over w adv60, count(dv) over w n60, min(d) over w first_day from {source}
  window w as (partition by ticker order by d rows between {window} preceding and 1 preceding)
) where d between date '{first}' and date '{last}'
"""


def trailing_adv(con: duckdb.DuckDBPyConnection, source: str, first: str, last: str, window: int = 60):
    """Relation ticker, d, adv60 (USD), n60, first_day. `source`: ticker, d, dv from 5 months earlier on."""
    return con.sql(SQL.format(source=source, window=int(window), first=first, last=last))


def main(folder: pathlib.Path, out: pathlib.Path, years: range) -> None:
    out.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect()
    con.execute("set threads=2; set memory_limit='4GB'")
    for year in years:
        months = [f"{year - 1}-{m:02d}" for m in (8, 9, 10, 11, 12)] + [
            f"{year}-{m:02d}" for m in range(1, 13)
        ]
        files = [p.as_posix() for m in months if (p := folder / f"d_{m}.parquet").exists()]
        source = f"(select ticker, d, dv from read_parquet({files}))"
        target = out / f"adv60_{year}.parquet"
        trailing_adv(con, source, f"{year}-01-01", f"{year}-12-31").write_parquet(
            target.as_posix(), compression="zstd"
        )
        print(
            year,
            len(files),
            "files",
            con.sql(f"select count(*), median(adv60) from '{target.as_posix()}'").fetchall()[0],
        )


if __name__ == "__main__":
    main(pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2]), range(int(sys.argv[3]), int(sys.argv[4]) + 1))
