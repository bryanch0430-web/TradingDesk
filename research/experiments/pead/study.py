"""The whole chain for one setting, and the numbers that go into summary.json."""

import math
from dataclasses import asdict, dataclass, fields, replace

import numpy as np
import pandas as pd

from pead import stats
from pead.benchmarks import Benchmark, baskets, equal_weight, spy
from pead.book import make_trades
from pead.ledger import make_ledger, position_days
from pead.loaders import Inputs
from pead.market import Endings, Floats, Ints, endings
from pead.settings import Settings, neighbours
from pead.signals import make_signals

# Settings that touch the book alone, and those that touch the signals but not the benchmarks.
BOOK_ONLY = frozenset({"hold", "fill", "slots", "cost_mult", "plan", "position_usd", "spread"})
SIGNALS_TOO = BOOK_ONLY | {"percentile", "delay", "min_pool", "quiet_days", "earnings", "shift"}
NO_LIMIT = 1_000_000  # slots


@dataclass(frozen=True, eq=False)
class Market:
    """What a run needs besides its signals."""

    end: Endings
    members: dict[int, tuple[Ints, Floats]]  # of the EW basket, by the session at whose close it is bought
    benches: dict[str, Benchmark]


@dataclass(frozen=True, eq=False)
class Result:
    rule: Settings
    signals: pd.DataFrame  # one row per filing, `status` says what became of it
    trades: pd.DataFrame
    daily: pd.DataFrame
    facts: dict[str, object]  # delistings, size of the basket
    found: pd.DataFrame  # the signals before any of them was bought
    rows: pd.DataFrame  # one row per trade and session
    market: Market


def run(data: Inputs, rule: Settings, like: Result | None = None) -> Result:
    """Filings -> signals -> trades -> daily ledger.

    `like` is an earlier run on the same data: what the changed settings cannot touch is taken from it.
    """
    changed = {f.name for f in fields(rule) if like and getattr(rule, f.name) != getattr(like.rule, f.name)}
    same_signals = like is not None and changed <= BOOK_ONLY | {"unknown_loss"}
    if rule.shift and "hold" in changed:
        same_signals = False  # moved events must keep clear of the true ones until their exit
    found = like.found if same_signals else make_signals(data, rule)
    if like is not None and changed <= SIGNALS_TOO:
        market = like.market
    else:
        end = endings(data.panel, data.sessions, data.delist, data.securities, rule.unknown_loss)
        members = baskets(data, rule)
        market = Market(end, members, {"spy": spy(data), "ew": equal_weight(data, end, members)})
    return book(data, found, market, rule)


def book(data: Inputs, found: pd.DataFrame, market: Market, rule: Settings) -> Result:
    """Signals -> trades -> daily ledger."""
    trades, status = make_trades(data, found, market.end, rule)
    rows = position_days(data, trades, market.end, rule) if len(trades) else pd.DataFrame()
    daily, trades = make_ledger(data, trades, rows, market.benches, rule)
    size = {str(data.sessions.days[t]): len(sec) for t, (sec, _) in market.members.items()}
    facts = {"series": market.end.counts, "basket_size": size}
    return Result(rule, found.assign(status=status), trades, daily, facts, found, rows, market)


def without_slots(result: Result) -> Result:
    """A run with NO_LIMIT slots, on as much capital as its fullest moment needs. No t value depends on it."""
    if result.trades.empty:
        return result
    rule = replace(result.rule, slots=int(result.daily["positions"].max()))
    parts = [c for c in result.daily if c in ("y", "E") or c.startswith("X_")]
    daily = result.daily.assign(**{c: result.daily[c] * result.rule.capital / rule.capital for c in parts})
    return replace(result, rule=rule, daily=daily)


def part_of(data: Inputs, result: Result, keep: np.ndarray) -> Result:
    """The same run with some of its trades only. Freed slots stay empty, the capital stays the same."""
    number = np.cumsum(keep) - 1
    trades = result.trades[keep].reset_index(drop=True)
    trades = trades.drop(columns=[c for c in trades if c.startswith("bench_")])
    rows = result.rows[keep[result.rows["trade"].to_numpy()]]
    rows = rows.assign(trade=number[rows["trade"].to_numpy()]).reset_index(drop=True)
    daily, trades = make_ledger(data, trades, rows, result.market.benches, result.rule)
    return replace(result, trades=trades, daily=daily, rows=rows)


def regressions(daily: pd.DataFrame, names: tuple[str, ...] = ("spy", "ew")) -> dict[str, dict[str, float]]:
    """y - E rf on X - E rf for each benchmark. The t value of the gate is the one with lag 21."""
    out = {}
    for name in names:
        y, x = excess(daily, name)
        fits = {lag: stats.newey_west(y, x, lag) for lag in stats.LAGS}
        main = fits[stats.LAGS[0]]
        out[name] = {
            "alpha_per_session": main.alpha,
            "alpha_per_year": main.alpha * stats.SESSIONS_A_YEAR,
            "beta": main.beta,
            **{f"t_lag{lag}": fit.t_alpha for lag, fit in fits.items()},
            "p_one_sided_holm": stats.holm_p(main.t_alpha),
        }
    return out


def excess(daily: pd.DataFrame, bench: str) -> tuple[np.ndarray, np.ndarray]:
    bill = (daily["E"] * daily["rf"]).to_numpy()
    return daily["y"].to_numpy() - bill, daily[f"X_{bench}"].to_numpy() - bill


def describe(result: Result, draws: int = stats.DRAWS) -> dict[str, object]:
    """All figures of one setting."""
    trades, daily, rule = result.trades, result.daily, result.rule
    out: dict[str, object] = {
        "settings": asdict(rule) | {"capital": rule.capital},
        "filings": len(result.signals),
        "status_counts": {k: int(v) for k, v in result.signals["status"].value_counts().sort_index().items()},
        "events_in_pool": int(result.signals["in_pool"].sum()),
        "thresholds": _thresholds(result.signals),
        "trades": len(trades),
    }
    if trades.empty:
        return out | {"net_profit_usd": 0.0, "alpha": {}, "sharpe": math.nan}
    pairs = {name: excess(daily, name) for name in ("spy", "ew")}
    y, _ = pairs["spy"]
    pnl = daily["pnl"].to_numpy()
    entry_day = trades["entry_day"].to_numpy()
    boot = stats.bootstrap(
        y,
        {name: x for name, (_, x) in pairs.items()},
        daily["net_of_entries"].to_numpy(),
        daily["entries"].to_numpy(),
        draws,
    )
    return out | {
        "exit_kinds": {k: int(v) for k, v in trades["exit_kind"].value_counts().sort_index().items()},
        "first_entry": str(trades["entry_day"].min())[:10],
        "last_exit": str(trades["exit_day"].max())[:10],
        "sessions": len(daily),
        "net_profit_usd": float(trades["net"].sum()),
        "gross_profit_usd": float(trades["gross"].sum()),
        "cost_usd": float(trades["cost"].sum()),
        "difference_trades_minus_days_usd": float(trades["net"].sum() - pnl.sum()),
        "alpha": regressions(daily),
        "sharpe": stats.sharpe(y),
        "monthly_profit_factor": stats.monthly_profit_factor(daily["d"].to_numpy(), pnl),
        "drawdown": stats.drawdown(pnl, rule.capital),
        "mean_part_invested": float(daily["E"].mean()),
        "net_gain_per_trade_on_1280": stats.mean_by_month(trades["net_on_position"].to_numpy(), entry_day),
        "net_gain_per_trade_on_paid": stats.mean_by_month(trades["net_on_paid"].to_numpy(), entry_day),
        "gain_over_benchmark_per_trade_on_1280": over_benchmark(result),
        "bootstrap_95": {
            "alpha_per_year_spy": _scaled(boot.get("spy")),
            "alpha_per_year_ew": _scaled(boot.get("ew")),
            "net_gain_per_trade_on_1280": boot.get("net_per_trade"),
            "draws": draws,
        },
    }


def _scaled(interval: list[float] | None) -> list[float] | None:
    return None if interval is None else [v * stats.SESSIONS_A_YEAR for v in interval]


def _thresholds(signals: pd.DataFrame) -> dict[str, dict[str, float]]:
    """Per quarter of R: events in the pool, and the threshold that applied in it."""
    out = {}
    for quarter, group in signals[signals["in_pool"]].groupby("quarter"):
        limit = group["threshold"].iloc[0]
        name = f"{1970 + int(quarter) // 4}Q{int(quarter) % 4 + 1}"
        out[name] = {"pool": len(group), "threshold": float(limit)}
    return out


def gates(period: str, main: dict[str, object], others: dict[str, dict[str, object]]) -> dict[str, object]:
    """Section 7. A figure that does not exist fails its gate."""
    alpha = main["alpha"]
    t = {name: alpha.get(name, {}).get("t_lag21", math.nan) for name in ("spy", "ew")}
    need = {"discovery": 2.0, "validation": 1.0}[period]
    rows = {
        "net_profit_usd": (main["net_profit_usd"], "> 0", main["net_profit_usd"] > 0),
        "alpha_t_spy": (t["spy"], f">= {need}", t["spy"] >= need),
        "alpha_t_ew": (t["ew"], f">= {need}", t["ew"] >= need),
    }
    if period == "validation":
        good = sum(o["alpha"].get("ew", {}).get("alpha_per_session", math.nan) > 0 for o in others.values())
        rows["sharpe"] = (main["sharpe"], ">= 0.60", main["sharpe"] >= 0.60)
        rows["neighbours_with_positive_alpha_ew"] = (good, ">= 3 of 4", len(others) == 4 and good >= 3)
    table = {k: {"value": v, "needed": n, "pass": bool(ok)} for k, (v, n, ok) in rows.items()}
    return {"rows": table, "verdict": "PASS" if all(r["pass"] for r in table.values()) else "FAIL"}


def without_unknown_loss(data: Inputs, main: Result) -> dict[str, object]:
    """Reading 10: alpha if series that end for no known reason lose nothing, in trades and basket."""
    other = run(data, replace(main.rule, unknown_loss=False), main)
    return {
        "net_profit_usd": float(other.trades["net"].sum()) if len(other.trades) else 0.0,
        "alpha": regressions(other.daily) if len(other.trades) else {},
    }


def neighbour_figures(data: Inputs, main: Result) -> dict[str, dict[str, object]]:
    """The four neighbours, without bootstrap."""
    others = neighbours(main.rule).items()
    return {name: describe(run(data, setting, main), draws=0) for name, setting in others}


def brief(result: Result) -> dict[str, object]:
    """The figures that every line of a check shows. Gains are parts of the position size."""
    trades, rule = result.trades, result.rule
    if trades.empty:
        return {"trades": 0}
    entry_day = trades["entry_day"].to_numpy()
    return {
        "trades": len(trades),
        "slots": rule.slots,
        "net_profit_usd": float(trades["net"].sum()),
        "gross_gain": float(trades["gross"].mean() / rule.position_usd),
        "cost": float(trades["cost"].mean() / rule.position_usd),
        "net_gain": stats.mean_by_month(trades["net_on_position"].to_numpy(), entry_day),
        "over_benchmark": over_benchmark(result),
        "alpha": regressions(result.daily),
    }


def over_benchmark(result: Result, weights: Floats | None = None) -> dict[str, dict[str, float]]:
    """Net gain of a trade minus what the same dollars made in the benchmark, as a part of the position."""
    trades = result.trades
    return {
        name: stats.mean_by_month(
            ((trades["net"] - trades[f"bench_{name}"]) / result.rule.position_usd).to_numpy(),
            trades["entry_day"].to_numpy(),
            weights,
        )
        for name in ("spy", "ew")
    }
