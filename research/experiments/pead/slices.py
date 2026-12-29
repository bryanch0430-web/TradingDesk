"""Tests 1, 2, 3 and 10 of section 9: late entry, costs, years, best trades, best companies, groups."""

import math
from dataclasses import replace

import numpy as np
import pandas as pd

from pead.book import cash_flows
from pead.loaders import Inputs
from pead.market import TICKS, Floats
from pead.study import Result, brief, part_of, regressions, run

SIZES = (160, 320, 640, 1280, 2560, 5120, 12_800, 25_600, 128_000)  # USD, shown in the report
SMALLEST, LARGEST, STEPS = 100, 1_000_000, 300  # USD, search for the break-even size
BEST_PART = 0.01
BEST_COMPANIES = 10
# Fixed before any result. Dollar volume at b, real price at the entry.
VOLUME_GROUPS = ((0.0, 25e6, "10-25 m"), (25e6, 100e6, "25-100 m"), (100e6, math.inf, "over 100 m"))
PRICE_GROUPS = ((0, 10, "under 10"), (10, 25, "10-25"), (25, 50, "25-50"), (50, math.inf, "50 and over"))


def late_entry(data: Inputs, main: Result) -> dict[str, object]:
    """Test 1: entry, and with it the exit, one session later."""
    return brief(run(data, replace(main.rule, delay=1), main))


def cost_lines(data: Inputs, main: Result) -> dict[str, object]:
    """Test 2: the same trades under other costs."""
    rule = main.rule
    lines = {
        "no_costs": replace(rule, cost_mult=0.0),
        "x1": rule,
        "x1.5": replace(rule, cost_mult=1.5),
        "x2": replace(rule, cost_mult=2.0),
        "tiered": replace(rule, plan="tiered"),
        "second_spread": replace(rule, spread="second"),
    }
    return {name: brief(run(data, setting, main)) for name, setting in lines.items()}


def break_even_cost(data: Inputs, main: Result) -> dict[str, float | None]:
    """How many times the costs of section 4 bring the result to zero. None: it loses before costs.

    Trades do not depend on costs, so net profit and alpha fall in a straight line with the multiplier.
    """
    trades, rule = main.trades, main.rule
    gross, cost = float(trades["gross"].sum()), float(trades["cost"].sum())
    out: dict[str, float | None] = {
        "gross_gain_per_trade": gross / len(trades) / rule.position_usd,
        "cost_per_trade": cost / len(trades) / rule.position_usd,
        "multiplier_net_profit": gross / cost if gross > 0 else None,
    }
    free = regressions(run(data, replace(rule, cost_mult=0.0), main).daily)
    paid = regressions(main.daily)
    for name in ("spy", "ew"):
        before, after = free[name]["alpha_per_session"], paid[name]["alpha_per_session"]
        out[f"multiplier_alpha_{name}"] = before / (before - after) if before > 0 else None
    return out


def gain_by_size(data: Inputs, main: Result, sizes: np.ndarray) -> dict[str, Floats]:
    """Average net gain of the same trades at other position sizes, alone and over EW, as parts of the size.

    Whole shares; a trade that cannot buy one share is left out. The spread does not grow with the order.
    """
    trades = main.trades
    ew = (trades["bench_ew"] / trades["paid"]).to_numpy()
    net, over = np.empty(len(sizes)), np.empty(len(sizes))
    for i, usd in enumerate(sizes):
        rule = replace(main.rule, position_usd=int(usd))
        shares = rule.position_usd * TICKS // trades["entry_ticks"].to_numpy()
        some = shares > 0
        flows = cash_flows(data, trades[some].assign(shares=shares[some]), main.market.end, rule)
        gain = flows["net"].to_numpy()
        net[i] = gain.mean() / usd if some.any() else math.nan
        over[i] = (gain - ew[some] * flows["paid"].to_numpy()).mean() / usd if some.any() else math.nan
    return {"net": net, "over_ew": over}


def break_even_size(data: Inputs, main: Result) -> dict[str, object]:
    """Smallest position from which on the average trade wins at every larger size that was tried."""
    grid = np.unique(np.rint(np.geomspace(SMALLEST, LARGEST, STEPS)).astype(np.int64))
    fine = gain_by_size(data, main, grid)
    shown = gain_by_size(data, main, np.array(SIZES))
    out: dict[str, object] = {
        "table": [
            {"position_usd": usd, "net": float(shown["net"][i]), "over_ew": float(shown["over_ew"][i])}
            for i, usd in enumerate(SIZES)
        ],
        "tried_from_usd": SMALLEST,
        "tried_to_usd": LARGEST,
    }
    for name, gain in fine.items():
        lost = np.flatnonzero(~(gain > 0))
        above = 0 if len(lost) == 0 else int(lost[-1]) + 1
        out[f"break_even_usd_{name}"] = int(grid[above]) if above < len(grid) else None
    return out


def by_year(data: Inputs, main: Result) -> dict[str, dict[str, object]]:
    """Test 3: trades by the year of their entry."""
    year = pd.DatetimeIndex(main.trades["entry_day"]).year.to_numpy()
    return {str(y): brief(part_of(data, main, year == y)) for y in np.unique(year)}


def without_best_trades(data: Inputs, main: Result) -> dict[str, object]:
    """Test 3: the best 1% of the trades taken away, the worst ones kept. Harsh on purpose."""
    net = main.trades["net"].to_numpy()
    count = math.ceil(BEST_PART * len(net))
    best = np.argsort(-net, kind="stable")[:count]
    keep = np.ones(len(net), bool)
    keep[best] = False
    return {"removed": count, "their_profit_usd": float(net[best].sum())} | brief(part_of(data, main, keep))


def best_companies(data: Inputs, main: Result) -> dict[str, object]:
    """Test 3: how much of the profit comes from the ten best companies."""
    trades = main.trades
    profit = trades.groupby("cik")["net"].sum().sort_values(ascending=False, kind="stable")
    best = profit.head(BEST_COMPANIES)
    whole = float(profit.sum())
    keep = ~trades["cik"].isin(best.index).to_numpy()
    return {
        "companies": len(profit),
        "profit_of_the_ten_usd": float(best.sum()),
        "share_of_net_profit": float(best.sum()) / whole if whole > 0 else None,
        "without_them": brief(part_of(data, main, keep)),
    }


def by_group(data: Inputs, main: Result) -> dict[str, dict[str, dict[str, object]]]:
    """Test 10: dollar volume at b, real price at the entry, and both together."""
    trades = main.trades
    volume = _label(trades["dollar_volume"].to_numpy(), VOLUME_GROUPS)
    price = _label(trades["entry_price"].to_numpy(), PRICE_GROUPS)
    out: dict[str, dict[str, dict[str, object]]] = {"volume": {}, "price": {}, "both": {}}
    for _, _, name in VOLUME_GROUPS:
        out["volume"][name] = brief(part_of(data, main, volume == name))
    for _, _, name in PRICE_GROUPS:
        out["price"][name] = brief(part_of(data, main, price == name))
    for _, _, v in VOLUME_GROUPS:
        for _, _, p in PRICE_GROUPS:
            out["both"][f"{v}, {p}"] = brief(part_of(data, main, (volume == v) & (price == p)))
    return out


def _label(values: Floats, groups: tuple[tuple[float, float, str], ...]) -> np.ndarray:
    out = np.full(len(values), "", object)
    for low, high, name in groups:
        out[(values >= low) & (values < high)] = name
    return out
