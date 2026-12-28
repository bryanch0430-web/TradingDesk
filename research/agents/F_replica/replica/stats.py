"""Regression with Newey-West errors, ratios, bootstrap, from the formulas (statsmodels only in the tests)."""
from dataclasses import dataclass

import numpy as np
from scipy.stats import norm
from scipy.stats import t as student


@dataclass(frozen=True)
class Fit:
    coef: np.ndarray
    se: np.ndarray

    @property
    def t(self) -> np.ndarray:
        return self.coef / self.se


def newey_west(y: np.ndarray, x: np.ndarray, lag: int) -> Fit:
    """y = a + x b. S = G0 + sum_l (1 - l / (L + 1)) (Gl + Gl'), Gl = sum_t u_t u_{t-l} z_t z_{t-l}'.
    No small-sample factor (the statsmodels default)."""
    z = np.column_stack([np.ones(len(y)), x])
    inv = np.linalg.inv(z.T @ z)
    coef = inv @ (z.T @ y)
    h = z * (y - z @ coef)[:, None]
    s = h.T @ h
    for k in range(1, min(lag, len(y) - 1) + 1):
        g = h[k:].T @ h[:-k]
        s += (1 - k / (lag + 1)) * (g + g.T)
    return Fit(coef, np.sqrt(np.diag(inv @ s @ inv)))


def sharpe(r: np.ndarray) -> float:
    sd = np.std(r, ddof=1)
    return float(np.mean(r) / sd * np.sqrt(252)) if sd > 0 else float('nan')


def profit_factor(pnl: np.ndarray, month: np.ndarray) -> float:
    total = np.bincount(month - month.min(), pnl)
    loss = -total[total < 0].sum()
    return float(total[total > 0].sum() / loss) if loss > 0 else float('inf')


def drawdown(pnl: np.ndarray, capital: float) -> float:
    """Largest fall from the peak, as a share of the peak. The starting capital counts as a peak."""
    v = capital + np.r_[0.0, np.cumsum(pnl)]
    peak = np.maximum.accumulate(v)
    return float(np.max((peak - v) / peak))


def clustered_mean(x: np.ndarray, group: np.ndarray) -> dict[str, float]:
    """Mean with errors grouped by entry month, factor G / (G - 1), t distribution with G - 1 degrees."""
    m = float(np.mean(x))
    _, g = np.unique(group, return_inverse=True)
    k = int(g.max()) + 1
    if k < 2:
        return {'mean': m, 'se': float('nan'), 't': float('nan'), 'low': float('nan'), 'high': float('nan')}
    se = float(np.sqrt(k / (k - 1) * np.sum(np.bincount(g, x - m) ** 2)) / len(x))
    q = float(student.ppf(0.975, k - 1))
    return {'mean': m, 'se': se, 't': m / se, 'low': m - q * se, 'high': m + q * se}


def block_sums(cols: np.ndarray, block: int, draws: int, seed: int) -> np.ndarray:
    """Circular block bootstrap. cols: sessions x k. Returns draws x k sums, each resample as long as cols."""
    n = len(cols)
    block = min(block, n)
    full, rest = divmod(n, block)
    run = np.vstack([np.zeros(cols.shape[1]), np.cumsum(np.vstack([cols, cols]), axis=0)])
    start = np.random.default_rng(seed).integers(0, n, (draws, full + (rest > 0)))
    out = (run[start[:, :full] + block] - run[start[:, :full]]).sum(axis=1)
    return out + (run[start[:, full] + rest] - run[start[:, full]] if rest else 0.0)


def interval(x: np.ndarray) -> list[float]:
    x = x[np.isfinite(x)]
    return [float(v) for v in np.percentile(x, [2.5, 97.5])] if len(x) else [float('nan')] * 2


def alpha_draws(y: np.ndarray, x: np.ndarray, block: int, draws: int, seed: int) -> np.ndarray:
    s = block_sums(np.column_stack([y, x, x * y, x * x]), block, draws, seed) / len(y)
    beta = (s[:, 2] - s[:, 0] * s[:, 1]) / (s[:, 3] - s[:, 1] ** 2)
    return s[:, 0] - beta * s[:, 1]


def sharpe_draws(r: np.ndarray, block: int, draws: int, seed: int) -> np.ndarray:
    s = block_sums(np.column_stack([r, r * r]), block, draws, seed) / len(r)
    return s[:, 0] / np.sqrt((s[:, 1] - s[:, 0] ** 2) * len(r) / (len(r) - 1)) * np.sqrt(252)


def holm_pass(t_spy: float, t_ew: float, factor: int = 3, level: float = 0.05) -> bool:
    """One-sided, the larger p of the two benchmarks, times the number of hypotheses."""
    return bool(max(norm.sf(t_spy), norm.sf(t_ew)) * factor < level)
