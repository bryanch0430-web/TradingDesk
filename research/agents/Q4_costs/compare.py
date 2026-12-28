"""60 random orders, rate-change days and a grid: builder's module against own_fees.py.

usage: python -B compare.py <W> <out csv>
"""

import datetime as dt
import importlib.util
import itertools
import pathlib
import sys

import numpy as np
import own_fees
import pandas as pd

PLANS, SCHEDULES = ("fixed", "tiered"), ("2026", "historical")
FILLS, MODELS = ("open", "auction", "after0935", "day"), ("dearest", "in_period")


def builder(root: pathlib.Path):
    spec = importlib.util.spec_from_file_location("builder", root / "research/agents/P4_costs/costs.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def random_orders(number: int, seed: int) -> list[dict]:
    rng = np.random.default_rng(seed)
    out = []
    for i in range(number):
        price = f"{np.exp(rng.uniform(np.log(1.2), np.log(900))):.2f}"
        day = dt.date(2004 + i % 17, 1, 1) + dt.timedelta(days=int(rng.integers(0, 365)))
        shares = max(int(1280 / float(price)), 1) if i % 4 else int(rng.integers(1, 3000))
        out.append(
            {
                "side": ("buy", "sell")[int(rng.integers(2))],
                "shares": shares,
                "price": price,
                "day": day,
                "volume": round(float(np.exp(rng.uniform(np.log(1e5), np.log(2e9)))), 0),
                "plan": PLANS[int(rng.integers(2))],
                "mult": float(rng.choice([1, 1, 1.5, 2])),
                "k_spread": float(rng.choice([1, 1, 1.5, 2])),
                "schedule": SCHEDULES[int(rng.integers(2))],
                "fill": FILLS[int(rng.integers(4))],
                "model": MODELS[int(rng.integers(2))],
            }
        )
    return out


def boundary_orders() -> list[dict]:
    days = {row[0] + dt.timedelta(days=k) for row in own_fees.SEC + own_fees.TAF for k in (-1, 0)}
    days |= {dt.date(y, m, d) for y in range(2004, 2021) for m, d in ((1, 1), (12, 31))}
    return [
        grid_order("sell", 256, "5.00", day, 5e6, plan, "historical", "open", "dearest")
        for day in sorted(days)
        if day >= dt.date(2004, 1, 1)
        for plan in PLANS
    ]


def grid_order(side, shares, price, day, volume, plan, schedule, fill, model) -> dict:
    return {
        "side": side,
        "shares": shares,
        "price": price,
        "day": day,
        "volume": volume,
        "plan": plan,
        "mult": 1.0,
        "k_spread": 1.0,
        "schedule": schedule,
        "fill": fill,
        "model": model,
    }


def grid_orders() -> list[dict]:
    prices = (("5.00", 256), ("9.99", 128), ("25.00", 51), ("50.00", 25), ("400.00", 3), ("0.80", 1600))
    volumes = (2e5, 1e6, 5e6, 8.632e6, 2.5e7, 1e8, 5.6441e8, 3e9)
    return [
        grid_order("sell", n, p, dt.date(y, 7, 1), v, plan, sched, fill, model)
        for (p, n), v, y, plan, sched, fill, model in itertools.product(
            prices, volumes, range(2004, 2021), PLANS, SCHEDULES, FILLS, MODELS
        )
    ]


def compare(module, orders: list[dict]) -> pd.DataFrame:
    rows = []
    for o in orders:
        mine = own_fees.order(**o)
        his = module.cost(
            o["side"],
            o["shares"],
            float(o["price"]),
            o["day"],
            o["volume"],
            o["plan"],
            o["mult"],
            o["k_spread"],
            schedule=o["schedule"],
            fill=o["fill"],
            model=o["model"],
        )
        rows.append(o | {f"mine_{k}": v for k, v in mine.items()} | {f"his_{k}": v for k, v in his.items()})
    table = pd.DataFrame(rows)
    parts = ("commission", "exchange", "regulatory", "spread", "total")
    for part in parts:
        table[f"gap_{part}"] = table[f"his_{part}"] - table[f"mine_{part}"]
    table["worst"] = table[[f"gap_{p}" for p in parts]].abs().max(axis=1)
    table["open_start"] = [any(a <= d < b for a, b in own_fees.OPEN_START) for d in table.day]
    return table


def main(root: pathlib.Path, out: pathlib.Path) -> None:
    module = builder(root)
    sets = {"random": random_orders(60, 20261228), "boundary": boundary_orders(), "grid": grid_orders()}
    for name, orders in sets.items():
        table = compare(module, orders)
        off = table[table.worst > 1e-6]
        print(
            f"{name}: {len(table)} orders, {len(off)} differ by more than 1e-6 USD,",
            f"of these {int(off.open_start.sum())} on days with an uncertain SEC start; largest gap",
            f"{table.worst.max():.6f} USD, elsewhere {table[~table.open_start].worst.max():.2e}",
        )
        if name == "random":
            table.to_csv(out, index=False)
            print(
                table[
                    [
                        "side",
                        "shares",
                        "price",
                        "day",
                        "volume",
                        "plan",
                        "schedule",
                        "fill",
                        "model",
                        "mine_total",
                        "his_total",
                    ]
                ]
                .head(12)
                .round(4)
                .to_string(index=False)
            )


if __name__ == "__main__":
    main(pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2]))
