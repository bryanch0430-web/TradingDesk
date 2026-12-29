"""Trades -> one row per session: profit in dollars, money at work, and what a benchmark would have made."""

import numpy as np
import pandas as pd

from pead.benchmarks import Benchmark
from pead.book import PERIOD_END
from pead.loaders import Inputs
from pead.market import TICKS, DataError, Endings
from pead.settings import Settings


def position_days(data: Inputs, trades: pd.DataFrame, end: Endings, rule: Settings) -> pd.DataFrame:
    """One row per trade and session from entry to exit: `night` and `day` profit before costs, `cost`, and
    `before`, the value at the previous close (at the entry price on the entry session).

    Values come from split-free marks, not from the cash flows in `trades`, so the two can check each other.
    """
    panel = data.panel
    e, x = trades["e"].to_numpy(), trades["x"].to_numpy()
    length = x - e + 1
    k = np.repeat(np.arange(len(trades)), length)
    t = np.repeat(e - np.cumsum(length) + length, length) + np.arange(length.sum())
    sec = trades["sec"].to_numpy()[k]
    paid = trades["shares"].to_numpy() * trades["entry_ticks"].to_numpy() / TICKS
    units = trades["shares"].to_numpy() / panel.factor(trades["sec"].to_numpy(), e)

    first, final = t == e[k], t == x[k]
    fresh = panel.session[np.maximum(panel.last[sec, t], 0)] >= e[k]
    fresh &= panel.last[sec, t] >= 0
    close = np.where(fresh, units[k] * panel.mark(sec, t), paid[k])
    before = np.where(first, paid[k], np.r_[0.0, close[:-1]])
    open_ = units[k] * panel.comparable("open", sec, t)
    open_ = np.where(np.isnan(open_), before, open_)

    kind = trades["exit_kind"].to_numpy(object)[k]
    sold = np.isin(kind, ("planned", "late"))
    proceeds = np.where(kind == PERIOD_END, close, close * end.left[sec])  # delisted: part of the last price
    proceeds = np.where(sold, units[k] * panel.comparable(rule.fill, sec, t), proceeds)
    at_close = final & ((kind == PERIOD_END) | (sold & (rule.fill == "close")))
    at_open = final & ~at_close
    bought_at_close = first & (rule.fill == "close")
    open_ = np.where(at_open, proceeds, open_)
    close = np.where(final, proceeds, close)
    night = np.where(first, 0.0, open_ - before)
    day = np.where(first, close - before, close - open_)
    day = np.where(bought_at_close, 0.0, day)
    cost = first * trades["entry_total"].to_numpy()[k] + final * trades["exit_total"].to_numpy()[k]
    return pd.DataFrame(
        {
            "trade": k,
            "t": t,
            "before": before,
            "night": night,
            "day": day,
            "cost": cost,
            "bought_at_open": first & ~bought_at_close,
            "bought_at_close": bought_at_close,
            "sold_at_open": at_open,
            "final": final,
        }
    )


def benchmark_dollars(rows: pd.DataFrame, bench: Benchmark) -> np.ndarray:
    """What the value of each position-day would have earned in the benchmark over the same hours."""
    t = rows["t"].to_numpy()
    return dollars_at(rows, Benchmark(bench.night[t], bench.day[t]))


def dollars_at(rows: pd.DataFrame, own: Benchmark) -> np.ndarray:
    """The same with a benchmark of its own for every position-day: one night and one day return a row."""
    rate = np.where(rows["sold_at_open"], own.night, own.whole)
    rate = np.where(rows["bought_at_open"], own.day, rate)
    rate = np.where(rows["bought_at_close"], 0.0, rate)
    if np.isnan(rate).any():
        raise DataError("a benchmark has no return on a day with a position")
    return rows["before"].to_numpy() * rate


def per_session(rows: pd.DataFrame, value: np.ndarray) -> np.ndarray:
    """Sum of a value of every position-day by session, from the first entry to the last exit."""
    t = rows["t"].to_numpy()
    return np.bincount(t, weights=value)[t.min() :]


def make_ledger(
    data: Inputs, trades: pd.DataFrame, rows: pd.DataFrame, benches: dict[str, Benchmark], rule: Settings
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """The daily table from the first entry to the last exit, and the trades with their benchmark profit.

    y, X_* and E are parts of the fixed capital. E leaves out positions bought on the day itself.
    """
    if trades.empty:
        return pd.DataFrame(), trades
    first, final = int(trades["e"].min()), int(trades["x"].max())
    old = ~(rows["bought_at_open"] | rows["bought_at_close"]).to_numpy()
    pnl = (rows["night"] + rows["day"] - rows["cost"]).to_numpy()
    out = pd.DataFrame(
        {
            "d": data.sessions.days[first : final + 1],
            "pnl": per_session(rows, pnl),
            "pnl_night": per_session(rows, rows["night"].to_numpy()),
            "pnl_day": per_session(rows, rows["day"].to_numpy()),
            "cost": per_session(rows, rows["cost"].to_numpy()),
            "positions": per_session(rows, (~rows["final"]).to_numpy(float)),
            "entries": per_session(rows, (~old).astype(float)),
            "rf": data.rf[first : final + 1],
            "y": per_session(rows, pnl) / rule.capital,
            "E": per_session(rows, np.where(old, rows["before"], 0.0)) / rule.capital,
        }
    )
    for name, bench in benches.items():
        dollars = benchmark_dollars(rows, bench)
        out[f"X_{name}"] = per_session(rows, dollars) / rule.capital
        trades = trades.assign(
            **{f"bench_{name}": np.bincount(rows["trade"], weights=dollars, minlength=len(trades))}
        )
    entered = trades.groupby("e")["net_on_position"].sum()
    out["net_of_entries"] = entered.reindex(np.arange(first, final + 1), fill_value=0.0).to_numpy()
    return out, trades
