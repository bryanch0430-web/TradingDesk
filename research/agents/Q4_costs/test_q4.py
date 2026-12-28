"""Tests on invented orders and invented stocks. Run: python -B -m pytest -q -p no:cacheprovider <folder>"""

import datetime as dt
from fractions import Fraction as F

import judge
import numpy as np
import own_curve
import own_fees
import pandas as pd
import pytest
import size_check

DAY = dt.date(2012, 7, 2)


def test_broker_examples():
    for shares, price, fee in ((100, "25", 1.0), (1000, "25", 5.0), (1000, "0.25", 2.5), (10, "0.20", 0.02)):
        assert float(own_fees.broker(shares, F(price), DAY, "fixed", "2026")) == pytest.approx(fee)


def test_fee_round_trip_of_the_first_report():
    """K section 8 A, price 25, Tiered: 0.91 with the opening-auction fee of 0.0015 (here 0.0016)."""
    legs = [own_fees.fees(s, 51, F(25), DAY, "tiered", "2026", "auction") for s in ("buy", "sell")]
    total = float(sum(sum(leg.values()) for leg in legs))
    assert total == pytest.approx(0.91, abs=0.02)


def test_levy_uses_the_rate_of_the_day():
    before, after = (
        own_fees.fees("sell", 100, F(100), day, "fixed", "2026", "open")["regulatory"]
        for day in (dt.date(2018, 5, 21), dt.date(2018, 5, 22))
    )
    assert float(before - after) == pytest.approx((23.10 - 13.00) / 100)
    assert own_fees.fees("buy", 100, F(100), DAY, "fixed", "2026", "open")["regulatory"] == 0


def test_curve_passes_through_the_printed_points():
    low, middle, high = (v * 1e6 for v in size_check.knots(2016))
    assert own_fees.by_size(low, 2016) == pytest.approx(70.32)
    assert own_fees.by_size(middle, 2016) == pytest.approx(15.09)
    assert own_fees.by_size(high * 3, 2016) == 4.77


def test_fit_recovers_a_known_curve():
    rng = np.random.default_rng(1)
    groups = [np.exp(rng.normal(np.log(m), 0.7, 400)) for m in (0.5, 10, 120)]
    truth = [50 * g**-0.5 for g in groups]
    points, spread = own_curve.fit(groups, np.array([t.mean() for t in truth]))
    assert own_curve.curve(own_curve.ADV, points, spread) == pytest.approx(50 * own_curve.ADV**-0.5, rel=1e-6)


def test_fifths_are_sorted_by_market_value():
    stocks = pd.DataFrame({"cap": np.arange(100.0, 200.0), "dv": np.arange(100.0), "price": 10.0, "dv5": 1.0})
    table = size_check.fifths(stocks)
    assert list(table.n) == [20] * 5 and table.dv.is_monotonic_increasing


def test_opening_multiples_of_the_chart():
    assert judge.multiples(2006) == pytest.approx((11.7 / 5.35, 7.6 / 5.35))
    assert judge.multiples(2020) == pytest.approx((21.1 / 3.63, 6.9 / 3.63))
