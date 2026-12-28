"""Data facts behind the dollar-volume scale of costs.py. No return is computed.

A. Is `dv` of the minute set consolidated dollar volume? Compared with Yahoo close x volume (split-invariant).
B. Median dollar volume by fifth of operating companies above USD 5, as many stocks as in Table 1 of
   Bogousslavsky and Collin-Dufresne (BCD), next to the 1st, 3rd and 5th that costs.py uses. This sort is by
   dollar volume, BCD sort by market value, so the outer fifths differ by construction.
C. Dollar volume of the nine cells of SEC Table 9 (not S&P 500, three price groups, thirds by share volume)
   and the straight line in logs through half-spread against dollar volume that costs.py uses.
E. Sessions per monthly file against the exchange calendar, and SPY and IBM by month in the first quarter of
   2004: sessions, bars per day, dollar volume against Yahoo.
D. What the module charges: yearly median of a round trip over stock-days that pass a price and volume rule.

usage: python check_volume.py <W> A|B|C|D|E <year> [<year> ...]
"""

import json
import pathlib
import sys

import duckdb
import exchange_calendars
import numpy as np
import pandas as pd

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import costs  # noqa: E402

COMMON = "category like 'Domestic Common Stock%' and exchange in ('NYSE', 'NASDAQ', 'NYSEMKT')"
SEC_HALF = {  # SEC Table 9, exchange executions, effective half-spread in bps: low, medium, high share volume
    "<30": (53.61, 26.91, 10.25),
    "30-100": (23.60, 10.03, 4.89),
    "100+": (17.82, 10.07, 5.33),
}
# BCD Table 1: stock-days of the middle fifth in the even years
BCD_STOCK_DAYS = {
    2004: 150570,
    2006: 157936,
    2008: 137397,
    2010: 124983,
    2012: 121106,
    2014: 131846,
    2016: 129165,
}


def connect() -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    con.execute("set threads=2; set memory_limit='4GB'")
    return con


def yahoo_dollar_volume(folder: pathlib.Path, years: list[int]) -> pd.DataFrame:
    """Median daily close x volume per symbol and year from the saved Yahoo files (last day 2020-12-31)."""
    out = []
    for path in sorted(folder.glob("*.json")):
        res = (json.loads(path.read_text()).get("chart", {}).get("result") or [None])[0]
        if not res or not res.get("timestamp"):
            continue
        quote = res["indicators"]["quote"][0]
        day = pd.to_datetime(pd.Series(res["timestamp"]), unit="s")
        close, volume = (pd.Series(quote[k], dtype=float) for k in ("close", "volume"))
        frame = pd.DataFrame({"y": day.dt.year, "v": close * volume})
        frame = frame[frame.y.isin(years) & (day < "2021-01-01")]
        out.append(frame.groupby("y").v.median().rename(path.stem))
    table = pd.concat(out, axis=1).T.stack().rename("yahoo")
    return table.rename_axis(["ticker", "y"]).reset_index()


def minute_set(con: duckdb.DuckDBPyConnection, root: pathlib.Path, year: int) -> pd.DataFrame:
    """Median daily dollar volume, share volume and price per symbol of the day, one year."""
    return con.sql(f"""
        select ticker, {year} y, median(dv) dv, median(vol) shares, median(lc) price, count(*) n
        from read_parquet('{root.as_posix()}/data/research/hf/d_{year}-*.parquet')
        group by ticker having count(*) > 10""").df()


def operating_companies(con: duckdb.DuckDBPyConnection, root: pathlib.Path, year: int) -> pd.DataFrame:
    """Domestic common stock on NYSE, Nasdaq or Amex with an earnings 8-K in the year or the half before."""
    return con.sql(f"""
        select distinct ticker from '{root.as_posix()}/data/research/agents/V_data/events_joined.parquet'
        where {COMMON} and d between date '{year}-01-01' - 180 and date '{year}-12-31'""").df()


def part_a(con: duckdb.DuckDBPyConnection, root: pathlib.Path, years: list[int]) -> None:
    raw = root / "data/research"
    yahoo = pd.concat([yahoo_dollar_volume(raw / s / "raw", years) for s in ("sp", "macro")])
    print("year | symbols | minute set / Yahoo: p10 p50 p90 | SPY IBM")
    for year in years:
        both = minute_set(con, root, year).merge(yahoo[yahoo.yahoo > 0], on=["ticker", "y"])
        ratio = (both.dv / both.yahoo).set_axis(both.ticker)
        spread = " ".join(f"{q:.3f}" for q in ratio.quantile([0.1, 0.5, 0.9]))
        print(
            year, "|", len(ratio), "|", spread, "|", *(f"{ratio.get(s, np.nan):.3f}" for s in ("SPY", "IBM"))
        )


def part_b(con: duckdb.DuckDBPyConnection, root: pathlib.Path, years: list[int]) -> None:
    print("year | stocks | median dollar volume of each fifth, USD million | costs.py: 1st 3rd 5th")
    for year in years:
        table = min(BCD_STOCK_DAYS, key=lambda y: (abs(y - year), y))
        number = round(5 * BCD_STOCK_DAYS[table] / 252)
        stocks = minute_set(con, root, year).merge(operating_companies(con, root, year), on="ticker")
        stocks = stocks[stocks.price.between(5, 1000)].nlargest(number, "dv")
        medians = stocks.groupby(pd.qcut(stocks.dv, 5, labels=False)).dv.median() / 1e6
        used = " ".join(f"{x / 1e6:.2f}" for x in costs._knots(year))
        print(year, "|", len(stocks), "|", *(f"{x:.2f}" for x in medians), "|", used)


def part_c(con: duckdb.DuckDBPyConnection, root: pathlib.Path, years: list[int]) -> None:
    members = {p.stem for p in (root / "data/research/sp/raw").glob("*.json")}
    for year in years:
        stocks = minute_set(con, root, year).merge(operating_companies(con, root, year), on="ticker")
        stocks = stocks[~stocks.ticker.isin(members)]
        price_group = pd.cut(stocks.price, [0, 30, 100, np.inf], labels=list(SEC_HALF), right=False)
        cells = []
        for name, part in stocks.groupby(price_group, observed=True):
            third = pd.qcut(part.shares, 3, labels=False)
            for i, cell in part.groupby(third):
                dv = np.sort(cell.dv.to_numpy())
                weighted = dv[np.searchsorted(dv.cumsum(), dv.sum() / 2)]
                cells.append((name, i, len(cell), np.median(dv), weighted, SEC_HALF[name][int(i)]))
        table = pd.DataFrame(cells, columns=["price", "third", "n", "median_dv", "weighted_dv", "half_bps"])
        x, y = np.log(table.weighted_dv / 1e7), np.log(table.half_bps)
        slope, level = np.polyfit(x, y, 1)
        rest = y - level - slope * x
        print(year, f"line: {np.exp(level):.1f} bps at USD 10 million, power {slope:.3f},",
              f"R2 {1 - rest.var() / y.var():.2f}, dollar volume USD million (weighted median):",
              " ".join(f"{v / 1e6:.2f}" for v in table.weighted_dv),
              "| stocks", int(table.n.sum()))  # fmt: skip
        print(
            "     printed half-spread over line, same groups:",
            " ".join(f"{r:.2f}" for r in np.exp(rest)),
        )


def part_e(con: duckdb.DuckDBPyConnection, root: pathlib.Path, years: list[int]) -> None:
    calendar = exchange_calendars.get_calendar("XNYS", start="2004-01-02", end="2020-12-31")
    files, odd = 0, []
    for year in years:
        found = con.sql(f"""
            select month(d) m, count(distinct d) sessions, count(distinct ticker) symbols
            from read_parquet('{root.as_posix()}/data/research/hf/d_{year}-*.parquet')
            group by 1 order by 1""")
        for month, sessions, symbols in found.fetchall():
            files += 1
            want = sum(1 for d in calendar.sessions if (d.year, d.month) == (year, month))
            if sessions != want:
                odd.append((year, month, sessions, want, symbols))
    print(files, "months; months whose sessions differ from the calendar:", odd or "none")
    for symbol, folder in (("SPY", "macro"), ("IBM", "sp")):
        res = json.loads((root / f"data/research/{folder}/raw/{symbol}.json").read_text())["chart"]["result"][
            0
        ]
        quote = res["indicators"]["quote"][0]
        day = pd.to_datetime(pd.Series(res["timestamp"]), unit="s").dt.normalize()
        yahoo = pd.DataFrame({"d": day, "yahoo": pd.Series(quote["close"]) * pd.Series(quote["volume"])})
        bars = con.sql(f"""
            select d, n, dv, m0 from read_parquet('{root.as_posix()}/data/research/hf/d_2004-0[1-3].parquet')
            where ticker = '{symbol}'""").df()
        both = bars.assign(d=pd.to_datetime(bars.d)).merge(yahoo, on="d")
        for month, part in both.groupby(both.d.dt.month):
            ratio = part.dv / part.yahoo
            print(symbol, f"2004-{month:02d}", len(part), "sessions, median bars", int(part.n.median()),
                  "first minute", int(part.m0.max()), "at the latest, dollar volume / Yahoo",
                  f"{ratio.min():.3f} {ratio.median():.3f} {ratio.max():.3f} (min median max)")  # fmt: skip


def part_d(con: duckdb.DuckDBPyConnection, root: pathlib.Path, years: list[int]) -> None:
    print(
        "year | stock-days | adv60 USD million p25 p50 p75 | Fixed % p25 p50 p75 | Tiered p50 | in_period p50"
    )
    for year in years:
        adv = f"{root.as_posix()}/data/research/agents/P4_costs/adv60_{year}.parquet"
        con.register("stocks", operating_companies(con, root, year))
        frame = con.sql(f"""
            select a.d, a.adv60, b.o from '{adv}' a join stocks using (ticker)
            join read_parquet('{root.as_posix()}/data/research/hf/d_{year}-*.parquet') b using (ticker, d)
            where a.n60 >= 40 and a.adv60 >= 5e6 and b.o between 5 and 1280
                and hash(ticker, d) % 20 = 0""").df()
        shares = np.floor(1280 / frame.o)
        value = shares * frame.o
        got = {}
        for name, options in {
            "fixed": {},
            "tiered": {"plan": "tiered"},
            "in_period": {"model": "in_period"},
        }.items():
            legs = [
                costs.cost(s, shares, frame.o, frame.d, frame.adv60, **options)["total"]
                for s in ("buy", "sell")
            ]
            got[name] = 100 * (legs[0] + legs[1]) / value
        volume = " ".join(f"{x / 1e6:.1f}" for x in frame.adv60.quantile([0.25, 0.5, 0.75]))
        fixed = " ".join(f"{x:.2f}" for x in np.quantile(got["fixed"], [0.25, 0.5, 0.75]))
        middle = " | ".join(f"{np.median(got[k]):.2f}" for k in ("tiered", "in_period"))
        print(year, "|", len(frame), "|", volume, "|", fixed, "|", middle)


if __name__ == "__main__":
    PARTS = {"A": part_a, "B": part_b, "C": part_c, "D": part_d, "E": part_e}
    PARTS[sys.argv[2]](connect(), pathlib.Path(sys.argv[1]), [int(y) for y in sys.argv[3:]])
