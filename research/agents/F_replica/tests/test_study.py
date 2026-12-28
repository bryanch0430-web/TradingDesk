"""Regression input, gates and break-even figures."""
import numpy as np
import pandas as pd
import pytest
import statsmodels.api as sm

from replica.config import PERIODS
from replica.study import gate, regress


def test_alpha_regression_takes_interest_off_both_sides() -> None:
    rng = np.random.default_rng(0)
    n = 700
    d = pd.DataFrame({'E': rng.uniform(0, .8, n), 'rf': rng.uniform(0, 2e-4, n),
                      'X_spy': rng.normal(0, .006, n)})
    d['y'] = 1e-4 + .8 * d.X_spy + rng.normal(0, .002, n)
    left, right = d.y - d.E * d.rf, d.X_spy - d.E * d.rf
    ref = sm.OLS(left, sm.add_constant(right)).fit(cov_type='HAC', cov_kwds={'maxlags': 21})
    got = regress(d)
    assert (got['alpha_day'], got['beta'], got['t']) == pytest.approx(
        (ref.params.iloc[0], ref.params.iloc[1], ref.tvalues.iloc[0]))
    assert got['t_lag21'] == got['t']


def result(net: float = 1.0, spy: float = 2.0, ew: float = 2.0, sharpe: float = .6,
           alpha: float = 1.0) -> dict:
    return {'net_usd': net, 'sharpe': sharpe, 'alpha_spy': {'t': spy},
            'alpha_ew': {'t': ew, 'alpha_day': alpha}}


def test_gates() -> None:
    p, v = PERIODS['discovery'], PERIODS['validation']
    good = [result()] * 4
    near = dict(zip('abcd', good, strict=True))
    assert gate(p, result(), near)['PASS']
    for bad in (result(net=0), result(spy=1.99), result(ew=1.99)):
        assert not gate(p, bad, near)['PASS']
    assert gate(v, result(spy=1.0, ew=1.0), near)['PASS']
    assert not gate(v, result(sharpe=.59), near)['PASS']
    assert not gate(v, result(ew=.99), near)['PASS']
    assert gate(v, result(), near | {'a': result(alpha=-1)})['PASS']
    assert not gate(v, result(), near | {'a': result(alpha=-1), 'b': result(alpha=0)})['PASS']
