"""An independent all-day spread curve, and the straight line behind the builder's 2018-2020 default.

A. Printed: the mean spread of each fifth by market value. A spread curve is wanted whose AVERAGE over
   the stocks of each fifth equals the printed mean. The builder puts the mean at one point (the
   middle one at the geometric mean of the outer two); here the measured volumes of all stocks in the
   fifth are used (size_check.py).
B. SEC Table 9 (Q1 2022, not S&P 500, exchange column, half-spreads): refit on the 2020 dollar volumes.

usage: python -B own_curve.py <W> <out csv>
"""

import datetime as dt
import pathlib
import sys

import numpy as np
import own_fees
import pandas as pd
import size_check

ADV = np.array([1, 2, 5, 10, 25, 50, 100, 200, 500], float)  # USD million
SEC_HALF = {(0, 30): (53.61, 26.91, 10.25), (30, 100): (23.60, 10.03, 4.89), (100, 1e9): (17.82, 10.07, 5.33)}


def curve(volume: np.ndarray, points: np.ndarray, spread: np.ndarray) -> np.ndarray:
    """Straight lines in logs through three points, both end slopes continued."""
    x, px, py = np.log(volume), np.log(points), np.log(spread)
    slope = np.diff(py) / np.diff(px)
    return np.exp(np.where(x < px[1], py[1] + slope[0] * (x - px[1]), py[1] + slope[1] * (x - px[1])))


def fit(groups: list[np.ndarray], printed: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Points at the median volume of each group; spreads such that group averages equal the printed means."""
    points, spread = np.array([np.median(g) for g in groups]), printed.astype(float).copy()
    for _ in range(500):
        spread *= printed / np.array([curve(g, points, spread).mean() for g in groups])
    return points, spread


def part_a(con, root: pathlib.Path) -> pd.DataFrame:
    rows = []
    for year in (2012, 2014, 2016):
        stocks = size_check.market_values(con, root, year)
        fifth = pd.qcut(stocks.cap, 5, labels=False)
        groups = [stocks.dv[fifth == i].to_numpy() for i in (0, 2, 4)]
        printed = np.array([own_fees.SMALL[year], own_fees.MIDDLE[year], own_fees.LARGE[year]])
        points, spread = fit(groups, printed)
        mine = curve(ADV, points, spread) / 2
        day = dt.date(year, 7, 1)
        his = [own_fees.half_spread(1e9, day, v * 1e6, "day", "in_period") for v in ADV]
        rows += [(year, v, m, h, h / m) for v, m, h in zip(ADV, mine, his, strict=True)]
    names = ["year", "adv_musd", "mine_half_bps", "builder_half_bps", "builder_over_mine"]
    return pd.DataFrame(rows, columns=names)


def part_b(con, root: pathlib.Path, year: int, drop: str) -> str:
    """Power law whose dollar-weighted average over each cell is nearest to the nine printed figures."""
    stocks = size_check.market_values(con, root, year)
    if drop == "top500":
        stocks = stocks.sort_values("cap").iloc[:-500]
    else:
        listed = {p.stem for p in (root / "data/research/sp/raw").glob("*.json")}
        stocks = stocks[~stocks.ticker.isin(listed)]
    cells, printed = [], []
    for (low, high), row in SEC_HALF.items():
        part = stocks[(stocks.price >= low) & (stocks.price < high)]
        third = pd.qcut(part.dv / part.price, 3, labels=False)
        cells += [part.dv[third == i].to_numpy() for i in range(3)]
        printed += list(row)
    target = np.log(printed)
    best = (np.inf, 0.0, 0.0)
    for power in np.arange(-0.80, 0.001, 0.005):
        shape = np.log([np.average((c / 10) ** power, weights=c) for c in cells])
        level = (target - shape).mean()
        error = float(((target - shape - level) ** 2).mean())
        best = min(best, (error, float(np.exp(level)), float(power)))
    miss = best[0] ** 0.5
    return (
        f"{year}, S&P 500 removed by {drop}: {len(stocks)} stocks, {best[1]:.1f} bps at USD 10 million,"
        f" power {best[2]:.3f}, typical miss of a cell {100 * (np.exp(miss) - 1):.0f}%"
    )


def main(root: pathlib.Path, out: pathlib.Path) -> None:
    con = size_check.connect()
    table = part_a(con, root)
    table.to_csv(out, index=False)
    for column in ("mine_half_bps", "builder_half_bps", "builder_over_mine"):
        print(column)
        print(table.pivot(index="year", columns="adv_musd", values=column).round(2).to_string())
    for year in (2018, 2020):
        for drop in ("list", "top500"):
            print(part_b(con, root, year, drop))


if __name__ == "__main__":
    main(pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2]))
