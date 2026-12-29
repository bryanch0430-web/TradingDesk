"""Fees and spread of one order. Every figure on the right hand side was worked out on paper from section 12a,
readings 8, 17 and 18, and from FROZEN_FORMAT.md."""
import numpy as np
import pytest

from replica.costs import SpreadTable, fees


def one(n: float, p: float, sale: bool = False, plan: str = 'fixed', auction: bool = False) -> float:
    return float(fees(np.array([float(n)]), np.array([float(p)]), sale, plan, np.array([auction]))[0])


def test_fixed_plan() -> None:
    """100 shares at 12.80: minimum 1.00, audit trail 100 x 0.000003; on a sale 1280 x 20.60 / 1,000,000 and
    100 x 0.000195."""
    assert one(100, 12.80) == pytest.approx(1.0003)
    assert one(100, 12.80, True) == pytest.approx(1.0003 + 0.026368 + 0.0195)
    assert one(100, 12.80, auction=True) == one(100, 12.80)                 # no venue fee in this plan


@pytest.mark.parametrize(('auction', 'venue'), [(False, 0.30), (True, 0.16)])
def test_tiered_plan(auction: bool, venue: float) -> None:
    """100 shares at 12.80: 0.0035 x 100 = 0.35 = minimum; pass-through 0.35 x 0.000738; exchange 0.0030 or
    0.0016 a share; clearing 0.02; audit trail 0.0003."""
    buy = 0.35 + 0.0002583 + venue + 0.02 + 0.0003
    assert one(100, 12.80, plan='tiered', auction=auction) == pytest.approx(buy)
    assert one(100, 12.80, True, 'tiered', auction) == pytest.approx(buy + 0.026368 + 0.0195)


def test_tiered_plan_above_the_minimum() -> None:
    """256 shares at 5.00: 0.896; pass-through 0.000661248; 0.768; 0.0512; 0.000768."""
    assert one(256, 5, plan='tiered') == pytest.approx(0.896 + 0.000661248 + 0.768 + 0.0512 + 0.000768)


def test_limits() -> None:
    assert one(256, 5) == pytest.approx(1.28 + 0.000768)
    assert one(200, 6.4) == pytest.approx(1.0 + 0.0006)
    assert one(25, 2.0) == pytest.approx(0.50 + 0.000075)                   # after a collapse: 1% of 50 USD
    assert one(2560, 0.05) == pytest.approx(1.28 + 0.00768)                 # 1% of 128 USD, not 12.80
    # Tiered, 1000 shares at 0.03 = 30 USD: commission 1% = 0.30 and pass-through on that; exchange 3.00;
    # clearing 0.20 is cut to 0.5% of the trade = 0.15; audit trail 0.003
    assert one(1000, 0.03, plan='tiered') == pytest.approx(0.30 + 0.0002214 + 3.00 + 0.15 + 0.003)
    # the FINRA fee has a ceiling: 100,000 x 0.000195 = 19.50 is cut to 9.79; the audit trail has none
    assert one(100_000, 50, True) == pytest.approx(500 + 5e6 * 20.60e-6 + 9.79 + 0.3)


def table() -> SpreadTable:
    """2010: 10 million -> base 8, surcharges 4 and 2; 100 million -> 2, 1 and 0.5. 2011: one row, 9, 3, 1."""
    return SpreadTable({('main', 2010): np.log([[1e7, 1e8], [8, 2], [4, 1], [2, .5]]),
                        ('main', 2011): np.log([[1e7], [9], [3], [1]]),
                        ('second', 2010): np.log([[1e7], [16], [8], [4]])})


def half(dv: float, price: float, auction: bool, year: int = 2010, model: str = 'main') -> float:
    return float(table().half_spread(model, np.array([year]), np.array([dv]), np.array([price]),
                                     np.array([auction]))[0])


def test_spread_between_two_volumes() -> None:
    """Half way between 10 and 100 million in the logs lies 31.6 million: base sqrt(8 x 2) = 4, surcharges
    sqrt(4 x 1) = 2 and sqrt(2 x 0.5) = 1. At a price of 50 half a cent is 1 bp, less than the base."""
    mid = 10**7.5
    assert half(mid, 50, False) == pytest.approx(6)
    assert half(mid, 50, True) == pytest.approx(5)
    assert half(1e7, 50, False) == pytest.approx(12)
    assert half(10**7.25, 50, True) == pytest.approx(8 / 2**.5 + 2 / 2**.5)     # a quarter of the way


def test_half_cent_floor_replaces_the_base_only() -> None:
    """At 5.00 half a cent is 10 bp: 10 + 2, not 4 + 2 and not the larger of 6 and 10."""
    assert half(10**7.5, 5, False) == pytest.approx(12)
    assert half(10**7.5, 5, True) == pytest.approx(11)
    assert half(10**7.5, 12.5, False) == pytest.approx(6)                   # exactly equal: 4 bp


def test_outside_the_grid_other_years_and_the_second_model() -> None:
    assert half(1e5, 500, False) == pytest.approx(12)
    assert half(1e12, 500, False) == pytest.approx(3)
    assert half(1e12, 500, True, 2011) == pytest.approx(10)
    assert half(1e12, 500, True, model='second') == pytest.approx(20)
    with pytest.raises(ValueError, match="no rows for model 'second' in 2011"):
        half(1e7, 50, False, 2011, 'second')
    both = table().half_spread('main', np.array([2010, 2011]), np.array([1e7, 1e7]), np.array([50., 50.]),
                               np.array([False, True]))
    assert both.tolist() == pytest.approx([12, 10])
