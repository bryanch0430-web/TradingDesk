"""Tests 8, 9 and 11 of section 9: factors, own industry, SPY with dividends, equal weight per position."""

import numpy as np
import pandas as pd

from pead import stats
from pead.benchmarks import Benchmark, months, spy, values
from pead.controls import company_of
from pead.ledger import benchmark_dollars, dollars_at, per_session
from pead.loaders import Inputs, days_of
from pead.market import DataError, Floats
from pead.study import Result, regressions

KEPT_OF_DIVIDENDS = 0.70  # after 30% tax
MIN_PEERS = 5  # other stocks of the same industry


def factor_exposure(result: Result, factors: pd.DataFrame) -> dict[str, object]:
    """Test 8: y - E rf on market, size and momentum, each times E, the part of the capital at work.

    The factors run from close to close and contain dividends; the trades do not. So alpha is too low by about
    the dividend yield of the stocks held.
    """
    daily = result.daily
    table = factors.reindex(pd.DatetimeIndex(daily["d"]))
    if table.isna().any(axis=None):
        raise DataError(f"factors are missing on {int(table.isna().any(axis=1).sum())} sessions")
    part = daily["E"].to_numpy()
    y = daily["y"].to_numpy() - part * daily["rf"].to_numpy()
    lag = stats.LAGS[0]
    coef, error = stats.newey_west_many(y, table.to_numpy(float) * part[:, None], lag)
    names = list(table.columns)
    return {
        "alpha_per_session": float(coef[0]),
        "alpha_per_year": float(coef[0]) * stats.SESSIONS_A_YEAR,
        "t_lag21": float(coef[0] / error[0]),
        "loadings": {
            n: {"beta": float(coef[i]), "t": float(coef[i] / error[i])} for i, n in enumerate(names, 1)
        },
    }


def with_series(result: Result, name: str, dollars: Floats) -> dict[str, object]:
    """Alpha and gain per trade against one more benchmark, given as dollars per position-day."""
    trades, rule = result.trades, result.rule
    daily = result.daily.assign(**{f"X_{name}": per_session(result.rows, dollars) / rule.capital})
    own = np.bincount(result.rows["trade"], weights=dollars, minlength=len(trades))
    gain = (trades["net"].to_numpy() - own) / rule.position_usd
    return {
        "alpha": regressions(daily, (name,))[name],
        "over_benchmark": stats.mean_by_month(gain, trades["entry_day"].to_numpy()),
    }


def industry_exposure(data: Inputs, result: Result, industry: pd.Series) -> dict[str, object]:
    """Test 8: against the other stocks of the EW basket with the same first two digits of the SIC code.

    With fewer than five of them, or without a code, the whole EW basket stands in. The codes are those of
    today, not of the time.
    """
    dollars, own_part = industry_dollars(data, result, industry)
    return with_series(result, "industry", dollars) | {"part_of_position_days_with_peers": own_part}


def industry_dollars(data: Inputs, result: Result, industry: pd.Series) -> tuple[Floats, float]:
    rows, trades, market = result.rows, result.trades, result.market
    t, trade = rows["t"].to_numpy(), rows["trade"].to_numpy()
    code = industry.reindex(company_of(data)).fillna(0).to_numpy(np.int64)
    own_code = industry.reindex(trades["cik"]).fillna(0).to_numpy(np.int64)[trade]
    sec = trades["sec"].to_numpy(np.int64)[trade]
    whole = market.benches["ew"]
    night, day = whole.night[t].copy(), whole.day[t].copy()
    found = np.zeros(len(rows), bool)
    for start, stop in months(data, market.members):
        here = np.flatnonzero((t > start) & (t <= stop) & (own_code > 0))
        if len(here) == 0:
            continue
        members = market.members[start][0]
        at_open, at_close = values(data, market.end, members, start, stop)
        for group in np.unique(own_code[here]):
            peers = np.flatnonzero(code[members] == group)
            mine = here[own_code[here] == group]
            step = t[mine] - start - 1  # column of the session in at_open; the close before in at_close
            place = np.minimum(np.searchsorted(members[peers], sec[mine]), max(len(peers) - 1, 0))
            inside = np.zeros(len(mine), bool) if len(peers) == 0 else members[peers][place] == sec[mine]
            enough = len(peers) - inside >= MIN_PEERS
            if not enough.any():
                continue
            mine, step, place, inside = mine[enough], step[enough], peers[place[enough]], inside[enough]
            before, open_, close = (
                table[peers].sum(axis=0)[column] - np.where(inside, table[place, column], 0.0)
                for table, column in ((at_close, step), (at_open, step), (at_close, step + 1))
            )
            night[mine], day[mine], found[mine] = open_ / before - 1, close / open_ - 1, True
    return dollars_at(rows, Benchmark(night, day)), float(found.mean())


def spy_with_dividends(data: Inputs, result: Result, dividends: pd.Series) -> dict[str, object]:
    """Test 9: SPY with 70% of every dividend, paid to whoever held it in the night before the ex-day."""
    days = data.sessions.days[: data.panel.length]
    ex = days_of(dividends)
    at = np.searchsorted(days, ex)
    if len(ex) == 0 or (at >= len(days)).any() or (days[np.minimum(at, len(days) - 1)] != ex).any():
        raise DataError("SPY dividends must exist and go ex on sessions of the period")
    paid = np.zeros(len(days))
    paid[at] = KEPT_OF_DIVIDENDS * dividends.to_numpy(float)
    dollars = benchmark_dollars(result.rows, spy(data, paid))
    inside = (ex >= days[result.rows["t"].min()]) & (ex <= days[result.rows["t"].max()])
    return with_series(result, "spy_dividends", dollars) | {"ex_days_in_the_period": int(inside.sum())}


def equal_per_position(data: Inputs, result: Result) -> dict[str, object]:
    """Test 11: every session is the plain average of the positions of that day, whatever they are worth.

    A position counts on every session from its entry to its exit. Sessions without one are zero.
    """
    rows = result.rows
    worth = rows["before"].to_numpy()
    gain = ((rows["night"] + rows["day"] - rows["cost"]) / worth).to_numpy()
    count = np.maximum(per_session(rows, np.ones(len(rows))), 1.0)
    old = ~(rows["bought_at_open"] | rows["bought_at_close"]).to_numpy()
    bill = result.daily["rf"].to_numpy() * per_session(rows, old.astype(float)) / count
    y = per_session(rows, gain) / count
    out: dict[str, object] = {"net_gain_per_year": float(y.mean()) * stats.SESSIONS_A_YEAR}
    for name, bench in result.market.benches.items():
        x = per_session(rows, benchmark_dollars(rows, bench) / worth) / count
        fit = stats.newey_west(y - bill, x - bill, stats.LAGS[0])
        out[name] = {
            "alpha_per_session": fit.alpha,
            "alpha_per_year": fit.alpha * stats.SESSIONS_A_YEAR,
            "beta": fit.beta,
            "t_lag21": fit.t_alpha,
        }
    return out
