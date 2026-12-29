"""Statistics of section 5, on plain arrays."""

import math
from dataclasses import dataclass

import numpy as np
import pandas as pd
from scipy.stats import norm, t

from pead.market import Floats
from pead.settings import SEED

SESSIONS_A_YEAR = 252
LAGS = (21, 10, 63)  # the first one decides
BLOCK = 63
DRAWS = 10_000
HOLM_FACTOR = 3  # F01, F02 and H1 reached a holdout


@dataclass(frozen=True)
class Fit:
    alpha: float  # per session
    beta: float
    se_alpha: float
    t_alpha: float


def newey_west(y: Floats, x: Floats, lag: int) -> Fit:
    """Regression on a constant and x, Bartlett weights, no small-sample correction (reading 14)."""
    if len(x) < 3 or np.ptp(x) == 0:
        return Fit(math.nan, math.nan, math.nan, math.nan)
    coef, error = newey_west_many(y, x[:, None], lag)
    return Fit(float(coef[0]), float(coef[1]), float(error[0]), _ratio(coef[0], error[0]))


def _ratio(value: float, error: float) -> float:
    return float(value / error) if error > 0 else math.nan


def newey_west_many(y: Floats, x: Floats, lag: int) -> tuple[Floats, Floats]:
    """Coefficients and their standard errors, the constant first. One column of `x` per factor."""
    design = np.column_stack([np.ones(len(x)), x])
    inverse = np.linalg.inv(design.T @ design)
    coef = inverse @ design.T @ y
    score = design * (y - design @ coef)[:, None]
    middle = score.T @ score
    for k in range(1, min(lag, len(x) - 1) + 1):
        gamma = score[k:].T @ score[:-k]
        middle += (1 - k / (lag + 1)) * (gamma + gamma.T)
    return coef, np.sqrt(np.maximum(np.diag(inverse @ middle @ inverse), 0.0))


def sharpe(excess: Floats) -> float:
    """Mean over standard deviation (n - 1) times root 252."""
    spread = excess.std(ddof=1) if len(excess) > 1 else 0.0
    return float(excess.mean() / spread * math.sqrt(SESSIONS_A_YEAR)) if spread > 0 else math.nan


def monthly_profit_factor(days: np.ndarray, pnl: Floats) -> float:
    """Dollars of the winning calendar months over dollars of the losing ones."""
    month = np.asarray(days, "datetime64[M]")
    total = pd.Series(pnl).groupby(month).sum().to_numpy()
    lost = -total[total < 0].sum()
    return float(total[total > 0].sum() / lost) if lost > 0 else math.nan


def drawdown(pnl: Floats, capital: float) -> float:
    """Largest fall of capital + running profit from its peak, as a part of the peak, start included."""
    wealth = capital + np.r_[0.0, np.cumsum(pnl)]
    peak = np.maximum.accumulate(wealth)
    return float(((peak - wealth) / peak).max())


def _block_sums(columns: Floats, length: int) -> Floats:
    """Sum of `length` rows from every start, going round at the end."""
    wrapped = np.vstack([np.zeros((1, columns.shape[1])), columns, columns[:length]])
    total = np.cumsum(wrapped, axis=0)
    return total[length : length + len(columns)] - total[: len(columns)]


def bootstrap(
    y: Floats, benches: dict[str, Floats], gains: Floats, entries: Floats, draws: int = DRAWS
) -> dict[str, list[float]]:
    """95% intervals of every alpha (per session) and of the net gain per trade (reading 15).

    Circular blocks of 63 sessions, the last one cut so that a draw has as many rows as the sample. Whole rows
    are drawn together; `gains` and `entries` are the sum of net gains and the number of trades by entry day.
    """
    n = len(y)
    if n <= BLOCK or draws == 0:
        return {}
    names = list(benches)
    columns = [np.ones(n), y, gains, entries]
    for name in names:
        columns += [benches[name], benches[name] ** 2, benches[name] * y]
    table = np.column_stack(columns)
    whole, rest = divmod(n, BLOCK)
    starts = np.random.default_rng(SEED).integers(0, n, size=(draws, whole + (rest > 0)))
    total = _block_sums(table, BLOCK)[starts[:, :whole]].sum(axis=1)
    if rest:
        total += _block_sums(table, rest)[starts[:, whole]]
    count, sum_y, gain, trades = total[:, :4].T
    out = {}
    for i, name in enumerate(names):
        sum_x, sum_xx, sum_xy = total[:, 4 + 3 * i : 7 + 3 * i].T
        beta = (count * sum_xy - sum_x * sum_y) / (count * sum_xx - sum_x**2)
        out[name] = _interval((sum_y - beta * sum_x) / count)
    out["net_per_trade"] = _interval(gain[trades > 0] / trades[trades > 0])
    return out


def _interval(values: Floats) -> list[float]:
    return [float(v) for v in np.quantile(values, [0.025, 0.975])]


def mean_by_month(values: Floats, entry_day: np.ndarray, weights: Floats | None = None) -> dict[str, float]:
    """Mean with a cluster standard error by entry month (G/(G-1)) and a Student t interval (reading 38)."""
    weights = np.ones(len(values)) if weights is None else weights
    whole = float(weights.sum())
    if whole == 0:
        return {"mean": math.nan, "se": math.nan, "t": math.nan, "low95": math.nan, "high95": math.nan}
    mean = float((weights * values).sum() / whole)
    month = np.asarray(entry_day, "datetime64[M]")
    group = pd.Series(weights * (values - mean)).groupby(month).sum().to_numpy()
    g = len(group)
    if g < 2:
        return {"mean": mean, "se": math.nan, "t": math.nan, "low95": math.nan, "high95": math.nan}
    se = math.sqrt(float((group**2).sum()) * g / (g - 1)) / whole
    half = float(t.ppf(0.975, g - 1)) * se
    return {
        "mean": mean,
        "se": se,
        "t": _ratio(mean, se),
        "low95": mean - half,
        "high95": mean + half,
    }


def holm_p(t: float) -> float:
    """One-sided p of the alpha times three."""
    return float(min(1.0, HOLM_FACTOR * norm.sf(t))) if math.isfinite(t) else math.nan
