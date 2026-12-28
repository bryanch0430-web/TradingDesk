"""Data checks: trailing volume, the printed cost table, volatility, share volume near earnings, the open.

No price of any stock on or after an earnings announcement is used. Part V counts SHARES only.

usage: python -B checks.py <W> A|T|X|V|O|F [<year> ...]
  A  recompute adv60 for 400 random symbol-days from the daily files
  T  recompute every row of the builder's cost_table.csv with own_fees.py
  X  volatility index: means by year and for the worst months, and the spread multiple they imply
  V  share volume on the reaction day and the entry day, as a multiple of the 60 sessions before
  O  first regular price of the minute set against Yahoo's open, surviving stocks without a later split
  F  share of ordinary stock-days whose first trade comes after 09:30
"""

import datetime as dt
import json
import pathlib
import sys

import numpy as np
import own_fees
import pandas as pd
import size_check

ELASTICITY = 0.40  # spread on realised volatility, large stocks: 0.25 to 0.45 in 2004-2017 (BCD Table 3a)
BUCKETS = "case when a.adv60 < 5e6 then '1: 1-5' when a.adv60 < 25e6 then '2: 5-25' else '3: 25+' end"


def part_a(con, root: pathlib.Path) -> None:
    data = root.as_posix() + "/data/research"
    rows = con.sql(f"""
        select ticker, d, adv60, n60, first_day from read_parquet('{data}/agents/P4_costs/adv60_*.parquet')
        order by hash(ticker, d, 77) limit 400""").df()
    con.register("pick", rows[["ticker", "d"]])
    old = con.sql(f"""
        select p.d pd, b.ticker, b.d, b.dv from read_parquet('{data}/hf/d_*.parquet') b
        join pick p on b.ticker = p.ticker and b.d < p.d::date and b.d > p.d::date - 330""").df()
    worst, wrong_n = 0.0, 0
    for row in rows.itertuples():
        past = old[(old.ticker == row.ticker) & (old.pd == row.d)].sort_values("d").tail(60)
        mine = float(past.dv.median()) if len(past) else np.nan
        if len(past) != row.n60:
            wrong_n += 1
        elif len(past):
            worst = max(worst, abs(mine / row.adv60 - 1))
    print(f"adv60: 400 symbol-days, {wrong_n} with another number of rows, largest relative gap {worst:.1e}")
    for low, high in ((0, 1e6), (1e6, 5e6), (5e6, 1e12)):
        full = con.sql(f"""
            select count(*) n, avg((n60 < 40)::int) short, avg((n60 = 60 and d - first_day > 100)::int) wide
            from read_parquet('{data}/agents/P4_costs/adv60_*.parquet')
            where adv60 >= {low} and adv60 < {high} and d >= date '2004-04-01'""").fetchall()[0]
        print(
            f"  adv60 from {low / 1e6:.0f}m: {full[0]} rows, fewer than 40 rows in the window",
            f"{100 * full[1]:.2f}%, window longer than 100 days {100 * full[2]:.2f}%",
        )


def part_t(root: pathlib.Path) -> None:
    table = pd.read_csv(root / "data/research/agents/P4_costs/cost_table.csv", dtype={"schedule": str})
    print(list(table.columns))
    print(table.head(2).to_string())
    volume = "adv_usd" if "adv_usd" in table else next(c for c in table if "adv" in c or "volume" in c)
    worst = 0.0
    for row in table.itertuples():
        price, day = f"{row.price:.2f}", dt.date(row.year, 7, 1)
        shares, adv = int(1280 // row.price), float(getattr(row, volume))
        adv = adv * 1e6 if adv < 1e5 else adv
        legs = [
            own_fees.order(
                side, shares, price, day, adv, row.plan, row.mult, 1.0, row.schedule, row.fill, row.model
            )["total"]
            for side in ("buy", "sell")
        ]
        worst = max(worst, abs(100 * sum(legs) / (shares * row.price) - row.pct))
    print(f"{len(table)} rows, largest gap in percent of the trade {worst:.1e}")


def yahoo(path: pathlib.Path) -> pd.DataFrame:
    result = json.loads(path.read_text())["chart"]["result"][0]
    quote = result["indicators"]["quote"][0]
    day = pd.to_datetime(pd.Series(result["timestamp"]), unit="s").dt.normalize()
    frame = pd.DataFrame({"d": day, "open": quote["open"], "close": quote["close"]}).dropna()
    frame.attrs["splits"] = result.get("events", {}).get("splits", {})
    return frame[frame.d < "2021-01-01"]


def part_x(root: pathlib.Path) -> None:
    vix = yahoo(root / "data/research/macro/raw/_VIX.json")
    year = vix.groupby(vix.d.dt.year).close.mean()
    month = vix.groupby(vix.d.dt.strftime("%Y-%m")).close.mean()
    print("year mean:", " ".join(f"{y}:{year[y]:.1f}" for y in range(2004, 2021)))
    for name in ("2008-10", "2008-11", "2020-03", "2020-04", "2020-05", "2020-08"):
        own = (month[name] / year[int(name[:4])]) ** ELASTICITY
        calm = (month[name] / year[2016]) ** ELASTICITY
        print(
            f"{name}: {month[name]:.1f}; spread multiple (elasticity {ELASTICITY}) over its year"
            f" {own:.2f}, over 2016 {calm:.2f}"
        )
    ratio = {y: (year[y] / year[2016]) ** ELASTICITY for y in (2007, 2008, 2009, 2018, 2019, 2020)}
    print("spread multiple of the year over 2016:", " ".join(f"{y}:{r:.2f}" for y, r in ratio.items()))


def part_v(con, root: pathlib.Path, years: list[int]) -> None:
    data = root.as_posix() + "/data/research"
    print(
        "year | volume bucket USD m | events | median SHARE volume as a multiple of the 60 sessions before:"
        " reaction day, entry day (next session) | same for 09:30-09:35: reaction, entry |"
        " 1,280 as % of normal first five minutes"
    )
    for year in years:
        files = f"{data}/hf/d_{year}-*.parquet"
        found = con.sql(f"""
            with bars as (
              select ticker, d, vol, q5, q5 * v5 dv5, row_number() over (partition by ticker order by d) i,
                median(vol) over w v60, median(q5) over w q60, median(q5 * v5) over w dv60
              from read_parquet('{files}')
              window w as (partition by ticker order by d rows between 60 preceding and 1 preceding)
            ), news as (
              select distinct ticker, first_tradeable_session::date as sess
              from '{data}/agents/V_data/zip_announcements.parquet'
              where year(first_tradeable_session::date) = {year}
            )
            select {BUCKETS} bucket, count(*) n, median(b.vol / b.v60) r0, median(c.vol / b.v60) r1,
              median(b.q5 / b.q60) f0, median(c.q5 / b.q60) f1, median(1280 / b.dv60) part
            from news join bars b on b.ticker = news.ticker and b.d = news.sess
            join bars c on c.ticker = b.ticker and c.i = b.i + 1
            join '{data}/agents/P4_costs/adv60_{year}.parquet' a on a.ticker = b.ticker and a.d = b.d
            where a.n60 >= 40 and a.adv60 >= 1e6 and b.v60 > 0 and b.q60 > 0
            group by 1 order by 1""").fetchall()
        for bucket, n, r0, r1, f0, f1, part in found:
            print(f"{year} | {bucket} | {n} | {r0:.2f} {r1:.2f} | {f0:.2f} {f1:.2f} | {100 * part:.2f}")


def part_o(con, root: pathlib.Path, years: list[int]) -> None:
    frames = []
    for path in sorted((root / "data/research/sp/raw").glob("*.json")):
        try:
            frame = yahoo(path)
        except (KeyError, TypeError, IndexError):
            continue
        last = max((int(k) for k in frame.attrs["splits"]), default=0)
        frame = frame[(frame.d > pd.Timestamp(last, unit="s")) & frame.d.dt.year.isin(years)]
        frames.append(frame.assign(ticker=path.stem))
    con.register("y", pd.concat(frames))
    print("year | adv bucket | symbol-days | within 1 cent | |first price / Yahoo open - 1|, bps: p50 p90")
    for year in years:
        for bucket, n, same, p50, p90 in con.sql(f"""
            select {BUCKETS} b, count(*), avg((abs(h.o - y.open) < 0.0101)::int),
              quantile_cont(abs(h.o / y.open - 1) * 1e4, 0.5), quantile_cont(abs(h.o / y.open - 1) * 1e4, 0.9)
            from read_parquet('{root.as_posix()}/data/research/hf/d_{year}-*.parquet') h
            join y on y.ticker = h.ticker and y.d::date = h.d
            join '{root.as_posix()}/data/research/agents/P4_costs/adv60_{year}.parquet' a
              on a.ticker = h.ticker and a.d = h.d
            where abs(h.lc / y.close - 1) < 0.02 and y.open > 0 group by 1 order by 1""").fetchall():
            print(f"{year} | {bucket} | {n} | {same:.2f} | {p50:.1f} {p90:.1f}")


def part_f(con, root: pathlib.Path, years: list[int]) -> None:
    data = root.as_posix() + "/data/research"
    print("year | adv bucket | stock-days | first trade after 09:30 | no trade before 09:35")
    for year in years:
        for bucket, n, late, none in con.sql(f"""
            select {BUCKETS} b, count(*), avg((h.m0 > 570)::int), avg((h.q5 is null)::int)
            from read_parquet('{data}/hf/d_{year}-*.parquet') h
            join '{data}/agents/P4_costs/adv60_{year}.parquet' a on a.ticker = h.ticker and a.d = h.d
            where a.adv60 >= 1e6 and a.n60 >= 40 and h.o >= 5 group by 1 order by 1""").fetchall():
            print(f"{year} | {bucket} | {n} | {late:.3f} | {none:.4f}")


if __name__ == "__main__":
    ROOT, PART, YEARS = pathlib.Path(sys.argv[1]), sys.argv[2], [int(y) for y in sys.argv[3:]]
    CON = size_check.connect()
    {
        "A": lambda: part_a(CON, ROOT),
        "T": lambda: part_t(ROOT),
        "X": lambda: part_x(ROOT),
        "V": lambda: part_v(CON, ROOT, YEARS),
        "O": lambda: part_o(CON, ROOT, YEARS),
        "F": lambda: part_f(CON, ROOT, YEARS),
    }[PART]()
