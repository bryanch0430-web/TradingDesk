"""Fees against the figures of V_costs/REPORT.md section 3, and the limits of the plan."""
import numpy as np
import pytest

from replica.costs import SpreadTable, fees


def one(n: float, p: float, sale: bool = False, plan: str = 'fixed') -> float:
    return float(fees(np.array([float(n)]), np.array([float(p)]), sale, plan)[0])


@pytest.mark.parametrize(('price', 'fixed', 'fixed_bps', 'tiered', 'tiered_bps'), [
    (5, 2.64, 20.6, 2.74, 21.4), (10, 2.05, 16.0, 1.38, 10.8), (25, 2.04, 16.0, 0.91, 7.1),
    (50, 2.03, 16.2, 0.82, 6.5), (100, 2.03, 16.9, 0.77, 6.4), (400, 2.03, 16.9, 0.74, 6.1)])
def test_published_round_trips(price: float, fixed: float, fixed_bps: float, tiered: float,
                               tiered_bps: float) -> None:
    n = 1280 // price
    for plan, usd, bps in (('fixed', fixed, fixed_bps), ('tiered', tiered, tiered_bps)):
        got = one(n, price, plan=plan) + one(n, price, True, plan)
        assert round(got, 2) == usd
        assert round(got / (n * price) * 1e4, 1) == bps


def test_minimum_per_share_and_maximum() -> None:
    assert one(128, 10) == 1.0                                              # 0.64 is below the minimum
    assert one(256, 5) == pytest.approx(1.28)
    assert one(200, 6.4) == 1.0
    assert one(25, 2.0) == pytest.approx(0.50)                              # after a collapse: 1% of 50 USD
    assert one(2560, 0.05) == pytest.approx(1.28)                           # 1% of 128 USD, not 12.80
    assert one(25, 2.0, plan='tiered') == pytest.approx(0.35 * 1.000735 + 25 * 0.0017)


def test_sale_fees_only_on_the_sale() -> None:
    assert one(25, 50) == 1.0
    assert one(25, 50, True) == pytest.approx(1.0 + 1250 * 20.60e-6 + 25 * 0.000195)
    assert one(100_000, 50, True) == pytest.approx(500 + 5e6 * 20.60e-6 + 9.79)   # the TAF has a ceiling


def table(cut: float = 1e8) -> SpreadTable:
    return SpreadTable(np.array(['2003-01-01', '2003-01-01', '2010-01-01'], 'datetime64[D]'),
                       np.array(['2009-12-31', '2009-12-31', '2020-12-31'], 'datetime64[D]'),
                       np.array([0.0, cut, 0.0]), np.array([1e8, np.inf, np.inf]), np.array([14.0, 5.0, 3.0]))


def test_spread_table() -> None:
    days = np.array(['2009-12-31', '2009-12-31', '2010-01-04'], 'datetime64[D]')
    assert table().lookup(np.array([9.99e7, 1e8, 1e7]), days).tolist() == [14.0, 5.0, 3.0]
    with pytest.raises(ValueError, match='gives 0 rows'):                   # a hole is never filled
        table(2e8).lookup(np.array([1.5e8]), days[:1])
    with pytest.raises(ValueError, match='gives 2 rows'):
        table(5e7).lookup(np.array([6e7]), days[:1])
