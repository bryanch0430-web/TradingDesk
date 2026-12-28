"""Is the half-spread at the open too low or too high? Module against ranges built from the same few sources.

Range for 09:30-09:35 on the entry day, one side, in bps:
  low  = my all-day curve x the 09:35-09:40 multiple of large stocks (1.42 in 2006, 1.90 in 2016)
  high = my all-day curve x the 09:30-09:35 multiple of large stocks (2.19 in 2006, 5.81 in 2016) x 1.18
1.18 is 1.5 to the power 0.4: realised volatility half as high again as normal (an assumption) times the
elasticity of BCD Table 3. Multiples move in a straight line between 2006 and 2016. The range is a statement
about how little the sources fix, not a confidence interval.

usage: python -B judge.py <W> R|D|G|S [<year> ...]
  R  the ranges by dollar volume and year        D  median round trip over ordinary stock-days, own sample
  G  opening-auction impact model against fill='auction'    S  the largest 500 stocks in 2018-2019
"""

import datetime as dt
import pathlib
import sys

import numpy as np
import own_curve
import own_fees
import pandas as pd
import size_check

ADV = np.array([2, 5, 10, 25, 50, 100], float)
CHART = {2006: (5.35, 11.7, 7.6), 2016: (3.63, 21.1, 6.9)}  # large stocks: all day, 09:30, 09:35 (full, bps)
UPLIFT = 1.5**0.4
AUCTION = {"large": (1.34, 5.30), "small": (1.70, 9.70), "micro": (3.34, 12.57)}  # NYSE, extra for Nasdaq


def multiples(year: int) -> tuple[float, float]:
    """All-day to 09:30-09:35 and to 09:35-09:40."""
    t = min(max((year - 2006) / 10, 0), 1)
    first, second = ([CHART[y][i] / CHART[y][0] for y in (2006, 2016)] for i in (1, 2))
    return first[0] + (first[1] - first[0]) * t, second[0] + (second[1] - second[0]) * t


def module(year: int, volume: float, fill: str, model: str) -> float:
    """The builder's figure; compare.py shows that own_fees repeats his code exactly."""
    return own_fees.half_spread(1e9, dt.date(year, 7, 1), volume * 1e6, fill, model)


def ranges(con, root: pathlib.Path, years: list[int]) -> None:
    for year in years:
        first, second = multiples(year)
        table = {2018: 2016, 2019: 2016, 2020: 2016}.get(year, year)
        level = (29.3 / 15.8) ** 0.4 if year == 2020 else 1.0
        if table >= 2012:
            stocks = size_check.market_values(con, root, table)
            fifth = pd.qcut(stocks.cap, 5, labels=False)
            printed = np.array([own_fees.SMALL[table], own_fees.MIDDLE[table], own_fees.LARGE[table]])
            groups = [stocks.dv[fifth == i].to_numpy() for i in (0, 2, 4)]
            base = own_curve.curve(ADV, *own_curve.fit(groups, printed)) / 2 * level
            source = "own curve"
        else:
            base, source = np.array([module(year, v, "day", "in_period") for v in ADV]), "builder's curve"
        print(f"{year} ({source}; multiples 09:35 {second:.2f}, 09:30 {first:.2f})")
        rows = {
            "all day, mine": base,
            "all day, module": [module(year, v, "day", "in_period") for v in ADV],
            "low": base * second,
            "high": base * first * UPLIFT,
            "module 09:35": [module(year, v, "after0935", "in_period") for v in ADV],
            "module open": [module(year, v, "open", "in_period") for v in ADV],
        }
        if year >= 2018:
            rows["module open, dearest"] = [module(year, v, "open", "dearest") for v in ADV]
        print(pd.DataFrame(rows, index=ADV.astype(int)).T.round(1).to_string())


def ordinary_days(con, root: pathlib.Path, year: int, number: int) -> pd.DataFrame:
    data = root.as_posix() + "/data/research"
    return con.sql(f"""
        select b.ticker, b.d::date d, b.o, a.adv60 from read_parquet('{data}/hf/d_{year}-*.parquet') b
        join '{data}/agents/P4_costs/adv60_{year}.parquet' a on a.ticker = b.ticker and a.d = b.d
        where a.n60 >= 40 and a.adv60 >= 5e6 and b.o between 5 and 1280 and b.ticker in (
          select ticker from '{data}/agents/V_data/events_joined.parquet' where {size_check.COMMON}
            and d between date '{year}-01-01' - 180 and date '{year}-12-31')
        order by hash(b.ticker, b.d, 4242) limit {number}""").df()


def round_trip(row, model: str, plan: str, factor: float | None = None) -> float:
    """Percent of the value, own arithmetic. `factor`: opening multiple used instead of the module's rule."""
    price, day = f"{row.o:.4f}", pd.Timestamp(row.d).date()
    shares = int(1280 // row.o)
    legs = [
        own_fees.order(s, shares, price, day, row.adv60, plan, 1.0, 1.0, "2026", "open", model)
        for s in ("buy", "sell")
    ]
    total = sum(leg["total"] for leg in legs)
    if factor is not None:
        half = own_fees.half_spread(row.o, day, row.adv60, "day", "in_period") * factor
        total += 2 * half / 1e4 * shares * row.o - sum(leg["spread"] for leg in legs)
    return 100 * total / (shares * row.o)


def medians(con, root: pathlib.Path, years: list[int]) -> None:
    print(
        "year | sample | median volume | Fixed dearest, in_period | Tiered dearest |"
        " Fixed in_period with the 09:30 multiple of large stocks for every stock"
    )
    for year in years:
        rows = list(ordinary_days(con, root, year, 3000).itertuples())
        ways = [("dearest", "fixed"), ("in_period", "fixed"), ("dearest", "tiered")]
        ways.append(("in_period", "fixed", multiples(year)[0]))
        got = [np.median([round_trip(r, *way) for r in rows]) for way in ways]
        volume = np.median([r.adv60 for r in rows]) / 1e6
        print(
            year,
            "|",
            len(rows),
            f"| {volume:.1f} |",
            " ".join(f"{g:.2f}" for g in got[:2]),
            "|",
            f"{got[2]:.2f} | {got[3]:.2f}",
        )


def auctions() -> None:
    print("size | volume USD m | impact of USD 1,280, NYSE, Nasdaq | fill=auction 2012, 2016, 2018 dearest")
    for name, volume in (
        ("micro", 0.6),
        ("micro", 2),
        ("small", 2),
        ("small", 5),
        ("small", 20),
        ("large", 10),
        ("large", 25),
        ("large", 100),
    ):
        nyse, extra = AUCTION[name]
        root_part = (1280 / (volume * 1e6)) ** 0.5 * 100
        print(
            name,
            "|",
            volume,
            f"| {nyse * root_part:.1f} {(nyse + extra) * root_part:.1f} |",
            " ".join(f"{module(year, volume, 'auction', 'dearest'):.1f}" for year in (2012, 2016, 2018)),
        )


def largest(con, root: pathlib.Path) -> None:
    for year in (2018, 2019):
        stocks = size_check.market_values(con, root, year)
        top = set(stocks.nlargest(500, "cap").ticker)
        days = ordinary_days(con, root, year, 20000)
        inside = days.ticker.isin(top)
        figures = {
            m: np.median([module(year, v / 1e6, "day", m) for v in days.adv60[inside][:3000]])
            for m in ("dearest", "in_period")
        }
        print(
            f"{year}: {100 * inside.mean():.0f}% of ordinary stock-days are in the 500 largest; all-day"
            f" half-spread there, median: dearest {figures['dearest']:.1f},"
            f" in_period {figures['in_period']:.1f} bps;"
            " SEC table for S&P 500 stocks 1.3 to 2.5"
        )


if __name__ == "__main__":
    ROOT, PART, YEARS = pathlib.Path(sys.argv[1]), sys.argv[2], [int(y) for y in sys.argv[3:]]
    CON = size_check.connect()
    {
        "R": lambda: ranges(CON, ROOT, YEARS),
        "D": lambda: medians(CON, ROOT, YEARS),
        "G": auctions,
        "S": lambda: largest(CON, ROOT),
    }[PART]()
