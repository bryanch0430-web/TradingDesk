"""Round-trip cost tables for REPORT.md. Buy and sell at the same price, on 1 July, whole shares, percent of
the value actually bought. Writes cost_table.csv and prints tables.md.

usage: python make_tables.py <out folder>
"""

import itertools
import pathlib
import sys

import numpy as np
import pandas as pd
from costs import cost, half_spread_bps

BUDGET = 1280
PRICES = (5, 10, 25, 50, 100, 400)
VOLUMES = (2, 5, 10, 25, 50, 100, 500)
YEARS = (2006, 2008, 2012, 2018)


def round_trip(price: float, adv_million: float, year: int, **options) -> dict[str, float]:
    """Buy plus sell in USD and percent of the purchase."""
    shares = BUDGET // price
    legs = [cost(s, shares, price, f"{year}-07-01", adv_million * 1e6, **options) for s in ("buy", "sell")]
    usd = {part: legs[0][part] + legs[1][part] for part in legs[0]}
    return usd | {"pct": 100 * usd["total"] / (shares * price)}


def all_cases() -> pd.DataFrame:
    rows = []
    for plan, fill, model, schedule, mult, year, price, adv in itertools.product(
        ("fixed", "tiered"), ("open", "auction", "after0935", "day"), ("dearest", "in_period"),
        ("2026", "historical"), (1.0, 1.5, 2.0), YEARS, PRICES, VOLUMES,
    ):  # fmt: skip
        case = dict(plan=plan, fill=fill, model=model, schedule=schedule, mult=mult)
        rows.append(
            case | dict(year=year, price=price, adv_million=adv) | round_trip(price, adv, year, **case)
        )
    return pd.DataFrame(rows)


def show(title: str, columns: list, rows: dict) -> None:
    print(f"\n**{title}**\n\n| {' | '.join(map(str, columns))} |\n|{'---:|' * len(columns)}")
    for name, cells in rows.items():
        print(f"| {name} | {' | '.join(cells)} |")


def grid(year: int, **options) -> dict[str, list[str]]:
    return {f"{p}": [f"{round_trip(p, v, year, **options)['pct']:.2f}" for v in VOLUMES] for p in PRICES}


def main(out: pathlib.Path) -> None:
    head = ["Price \\ USD million a day", *VOLUMES]
    for plan in ("fixed", "tiered"):
        for year in YEARS:
            show(f"{plan.capitalize()}, {year}, round trip in %", head, grid(year, plan=plan))
    show("Fixed, 2018, model='in_period', round trip in %", head, grid(2018, model="in_period"))
    show("Fixed, 2018, price 50: all-day, auction, 09:35 and open fills, both models, round trip in %",
         ["Fill, model", *VOLUMES],
         {f"{f}, {m}": [f"{round_trip(50, v, 2018, fill=f, model=m)['pct']:.2f}" for v in VOLUMES]
          for f in ("day", "auction", "after0935", "open") for m in ("in_period", "dearest")})  # fmt: skip
    show("Half-spread of one side at the open, bps, price 50", ["Year", *VOLUMES],
         {y: [f"{x:.1f}" for x in half_spread_bps(50, f"{y}-07-01", np.array(VOLUMES) * 1e6)]
          for y in range(2004, 2021)})  # fmt: skip
    show("All-day half-spread, bps, price 50", ["Year", *VOLUMES],
         {y: [f"{x:.1f}" for x in half_spread_bps(50, f"{y}-07-01", np.array(VOLUMES) * 1e6, 'day')]
          for y in range(2004, 2021)})  # fmt: skip
    parts = ("commission", "exchange", "regulatory", "spread", "total")
    show("Parts of a round trip in USD, 2012, USD 25 million a day", ["Plan, price", *parts, "%"],
         {f"{plan}, {p}": [f"{r[k]:.2f}" for k in (*parts, "pct")] for plan in ("fixed", "tiered")
          for p in PRICES for r in [round_trip(p, 25, 2012, plan=plan)]})  # fmt: skip
    show("Stress: Fixed, 2012, price 25, round trip in %", ["mult", *VOLUMES],
         {m: [f"{round_trip(25, v, 2012, mult=m)['pct']:.2f}" for v in VOLUMES]
          for m in (1.0, 1.5, 2.0)})  # fmt: skip
    table = all_cases()
    table.round(6).to_csv(out / "cost_table.csv", index=False, lineterminator="\n")
    print("\nrows in cost_table.csv:", len(table))


if __name__ == "__main__":
    main(pathlib.Path(sys.argv[1]))
