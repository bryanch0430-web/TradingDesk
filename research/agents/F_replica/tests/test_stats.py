"""Own formulas against statsmodels, numpy and plain loops."""
import numpy as np
import pandas as pd
import pytest
import statsmodels.api as sm

from replica import stats
from replica.events import linear_quantile


def series(n: int = 900, seed: int = 3) -> tuple[np.ndarray, np.ndarray]:
    rng = np.random.default_rng(seed)
    x = rng.normal(0, 0.01, n)
    e = rng.normal(0, 0.004, n)
    return 0.0002 + 0.9 * x + e + 0.5 * np.r_[0, e[:-1]], x


@pytest.mark.parametrize('lag', [0, 1, 10, 21, 63])
def test_newey_west_is_statsmodels(lag: int) -> None:
    y, x = series()
    mine = stats.newey_west(y, x, lag)
    ref = sm.OLS(y, sm.add_constant(x)).fit(cov_type='HAC', cov_kwds={'maxlags': lag})
    np.testing.assert_allclose(mine.coef, ref.params, rtol=1e-9)
    np.testing.assert_allclose(mine.t, ref.tvalues, rtol=1e-9)
    many = np.column_stack([x, x**2, np.roll(x, 3)])
    ref = sm.OLS(y, sm.add_constant(many)).fit(cov_type='HAC', cov_kwds={'maxlags': lag})
    np.testing.assert_allclose(stats.newey_west(y, many, lag).t, ref.tvalues, rtol=1e-7)


def test_clustered_mean_is_statsmodels() -> None:
    rng = np.random.default_rng(1)
    g = rng.integers(0, 40, 500)
    x = rng.normal(0.3, 2, 500) + rng.normal(0, 1, 40)[g]
    ref = sm.OLS(x, np.ones(500)).fit(cov_type='cluster', cov_kwds={'groups': g, 'use_correction': False})
    assert stats.clustered_mean(x, g)['se'] == pytest.approx(ref.bse[0] * np.sqrt(40 / 39), rel=1e-9)


def test_quantile_is_numpy_linear() -> None:
    rng = np.random.default_rng(2)
    for n in (1, 2, 200, 201, 777):
        x = rng.normal(size=n)
        for q in (0.8, 0.9, 1 / 3):
            assert linear_quantile(x, q) == pytest.approx(np.quantile(x, q, method='linear'), abs=1e-15)


def test_drawdown_counts_the_start() -> None:
    assert stats.drawdown(np.array([-10.0, 5.0]), 100) == pytest.approx(0.10)
    assert stats.drawdown(np.array([100.0, -50.0, 10.0, -60.0]), 100) == pytest.approx(0.50)
    assert stats.drawdown(np.array([1.0, 1.0]), 100) == 0


def test_profit_factor_by_month() -> None:
    assert stats.profit_factor(np.array([5.0, -2.0, -1.0, 4.0, -3.0]), np.array([1, 1, 2, 4, 5])) == 7 / 4
    assert stats.profit_factor(np.array([1.0]), np.array([1])) == float('inf')


def test_sharpe() -> None:
    y, _ = series()
    assert stats.sharpe(y) == pytest.approx(pd.Series(y).mean() / pd.Series(y).std() * 252**0.5)


def test_bootstrap_blocks_are_plain_resampling() -> None:
    y, x = series(200)
    draws, block = 50, 63
    start = np.random.default_rng(7).integers(0, 200, (draws, 4))
    a, s = stats.alpha_draws(y, x, block, draws, 7), stats.sharpe_draws(y, block, draws, 7)
    for i in range(draws):
        k = np.concatenate([(start[i, j] + np.arange(63 if j < 3 else 11)) % 200 for j in range(4)])
        assert a[i] == pytest.approx(np.polyfit(x[k], y[k], 1)[1], rel=1e-8)
        assert s[i] == pytest.approx(stats.sharpe(y[k]), rel=1e-8)


def test_holm_uses_the_worse_benchmark() -> None:
    assert stats.holm_pass(2.2, 2.2)          # 0.0139 x 3 = 0.042
    assert not stats.holm_pass(5.0, 2.0)      # 0.0228 x 3 = 0.068
