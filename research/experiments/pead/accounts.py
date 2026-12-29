"""What a small account would have earned: 10 or 2 slots, with 1,000 random fillings (section 3)."""

import numpy as np

from pead import stats
from pead.book import TRADED, candidates, cash_flows, fill_slots
from pead.ledger import position_days
from pead.loaders import Inputs
from pead.settings import SEED
from pead.study import Result

SMALL = (10, 2)  # slots
DRAWS = 1000
LIMIT = 0.25  # drawdown of section 7


def small_account(data: Inputs, main: Result, slots: int, draws: int = DRAWS) -> dict[str, object]:
    """The signals of the main run in an account of `slots` positions of the same size.

    With more signals at one open than free slots, a random filling takes them in random order. The rule
    itself takes the highest EAR first. Exits still go before entries, and one position per company holds.
    """
    rule = main.rule
    todo, _ = candidates(data, main.found, main.market.end, rule)
    todo = todo.reset_index(drop=True)
    if todo.empty:
        return {"slots": slots, "signals": 0}
    flows = cash_flows(data, todo, main.market.end, rule)
    rows = position_days(data, flows, main.market.end, rule)
    owner = rows["trade"].to_numpy()
    when = rows["t"].to_numpy() - rows["t"].min()
    pnl = (rows["night"] + rows["day"] - rows["cost"]).to_numpy()
    e, x, cik = (todo[c].to_numpy() for c in ("e", "x", "cik"))
    capital = float(slots * rule.position_usd)
    years = (when.max() + 1) / stats.SESSIONS_A_YEAR

    def outcome(order: np.ndarray) -> tuple[float, float, float, float]:
        got = np.zeros(len(order), bool)
        got[order] = fill_slots(e[order], x[order], cik[order], slots) == TRADED
        daily = np.bincount(when, weights=np.where(got[owner], pnl, 0.0))
        profit = float(daily.sum())
        return int(got.sum()), profit, profit / capital / years, stats.drawdown(daily, capital)

    names = ("trades", "net_profit_usd", "net_gain_per_year", "drawdown")
    rng = np.random.default_rng(SEED)
    table = np.array([outcome(np.lexsort((rng.random(len(e)), e))) for _ in range(draws)], float)
    low, middle, high = np.quantile(table, [0.05, 0.5, 0.95], axis=0)
    return {
        "slots": slots,
        "capital_usd": capital,
        "signals": len(todo),
        "years": years,
        "highest_ear_first": dict(zip(names, outcome(np.arange(len(e))), strict=True)),
        "random_fillings": {
            "draws": draws,
            **{
                name: {"low5": low[i], "median": middle[i], "high95": high[i]} for i, name in enumerate(names)
            },
            "worst_drawdown": float(table[:, 3].max()),
            "share_with_a_loss": float((table[:, 1] < 0).mean()),
            "share_with_drawdown_over_25_percent": float((table[:, 3] > LIMIT).mean()),
        },
    }
