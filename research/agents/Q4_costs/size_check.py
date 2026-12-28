"""Dollar volume of the fifths by MARKET VALUE, the sort used by the source of the builder's spread curve.

The builder could sort by dollar volume only and set the middle point of each yearly curve at the geometric
mean of the two printed outer points. Diluted share counts (tag shd of the SEC facts) give market
value, so the sort of Bogousslavsky and Collin-Dufresne can be repeated: price 5 to 1,000, market value above
USD 100 million, at least 100 days in the year. No return is computed.

usage: python -B size_check.py <W> <year> [<year> ...]
"""

import pathlib
import sys

import duckdb
import numpy as np
import pandas as pd

COMMON = "category like 'Domestic Common Stock%' and exchange in ('NYSE', 'NASDAQ', 'NYSEMKT')"
PRINTED = {2002: (0.28, 41.34), 2017: (0.61, 111.68)}
SHOWN = [0.1, 0.25, 0.5, 0.75, 0.9]


def connect() -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    con.execute("set threads=3; set memory_limit='4GB'")
    return con


def market_values(con: duckdb.DuckDBPyConnection, root: pathlib.Path, year: int) -> pd.DataFrame:
    """One row per symbol: median price, dollar volume, first five minutes, market value (USD m)."""
    base = root.as_posix() + "/data/research"
    return con.sql(f"""
        with pairs as (
          select ticker, arg_max(cik, d) cik from '{base}/agents/V_data/events_joined.parquet'
          where {COMMON} and d between date '{year}-01-01' - 200 and date '{year}-12-31' + 100
              and d < date '2021-01-01' group by ticker
        ), shares as (
          select cik, median(val) shares from '{base}/sec/facts.parquet'
          where tag = 'shd' and "end" between '{year}-01-01' and '{year}-12-31' and val > 1e5
              and date_diff('day', "start"::date, "end"::date) between 80 and 100
          group by cik
        ), days as (
          select ticker, median(lc) price, median(dv) / 1e6 dv, median(q5 * v5) / 1e6 dv5, count(*) n
          from read_parquet('{base}/hf/d_{year}-*.parquet') group by ticker
        )
        select ticker, price, dv, dv5, n, price * shares / 1e6 cap from days join pairs using (ticker)
        join shares using (cik) where n >= 100 and price between 5 and 1000 and price * shares >= 1e8""").df()


def fifths(stocks: pd.DataFrame) -> pd.DataFrame:
    """Median of each fifth by market value."""
    fifth = pd.qcut(stocks.cap, 5, labels=False) + 1
    return stocks.groupby(fifth).agg(
        n=("dv", "size"),
        cap=("cap", "median"),
        dv=("dv", "median"),
        price=("price", "median"),
        dv5=("dv5", "median"),
    )


def knots(year: int) -> tuple[float, float, float]:
    """The builder's three points in USD million, own arithmetic."""
    t = (year - 2002) / 15
    low, high = (a * (b / a) ** t for a, b in zip(PRINTED[2002], PRINTED[2017], strict=True))
    return low, (low * high) ** 0.5, high


def main(root: pathlib.Path, years: list[int]) -> None:
    con = connect()
    print(
        "year | stocks | median market value USD bn, fifth 1 3 5 | median dollar volume USD m, fifths 1-5 |"
        " builder's points 1 3 5 | middle: mine / builder"
    )
    for year in years:
        stocks = market_values(con, root, year)
        table = fifths(stocks)
        print(
            year,
            "|",
            len(stocks),
            "|",
            *(f"{table.cap[i] / 1e3:.2f}" for i in (1, 3, 5)),
            "|",
            *(f"{v:.2f}" for v in table.dv),
            "|",
            *(f"{v:.2f}" for v in knots(year)),
            "|",
            f"{table.dv[3] / knots(year)[1]:.2f}",
        )
        middle = stocks[pd.qcut(stocks.cap, 5, labels=False) == 2].dv
        print(
            "     dollar volume inside the middle fifth, p10 p25 p50 p75 p90:",
            " ".join(f"{v:.1f}" for v in np.quantile(middle, SHOWN)),
        )


if __name__ == "__main__":
    main(pathlib.Path(sys.argv[1]), [int(y) for y in sys.argv[2:]])
