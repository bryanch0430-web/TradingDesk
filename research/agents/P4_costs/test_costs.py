"""Tests of costs.py on invented orders. Run: python -m pytest -q <this file>"""

import csv
import pathlib

import costs
import numpy as np
import pytest
from costs import cost, half_spread_bps

DAY = "2012-07-02"
PRICES = np.array([5, 10, 25, 50, 100, 400], float)
VOLUMES = np.array([0.2, 0.5, 1, 2, 3, 5, 8, 10, 15, 25, 30, 50, 75, 100, 200, 500, 1000, 5000]) * 1e6
YEARS = range(2004, 2021)


def test_ibkr_published_examples():
    """Examples on the broker's page: 100 and 1,000 shares at 25, 1,000 at 0.25, 10 at 0.20 (1% cap)."""
    for shares, price, fee in ((100, 25, 1.00), (1000, 25, 5.00), (1000, 0.25, 2.50), (10, 0.20, 0.02)):
        assert cost("buy", shares, price, DAY, 1e8)["commission"] == pytest.approx(fee)


def test_minimum_commission():
    assert cost("buy", 25, 50, DAY, 1e8)["commission"] == pytest.approx(1.00)
    assert cost("buy", 25, 50, DAY, 1e8, plan="tiered")["commission"] == pytest.approx(0.35)


def test_per_share_part():
    assert cost("buy", 256, 5, DAY, 1e8)["commission"] == pytest.approx(1.28)
    assert cost("buy", 256, 5, DAY, 1e8, plan="tiered")["commission"] == pytest.approx(0.896)


def test_cap_is_one_percent_of_value():
    for plan in ("fixed", "tiered"):
        assert cost("buy", 1000, 0.10, DAY, 1e8, plan=plan)["commission"] == pytest.approx(1.00)
        assert cost("buy", 3, 5, DAY, 1e8, plan=plan)["commission"] == pytest.approx(0.15)


def test_fee_round_trips_agree_with_both_cost_reports():
    """K_costs section 8 A and V_costs section 3: fees only, 2026 rates, Nasdaq opening auction at 0.0015."""
    fixed, tiered = (2.64, 2.05, 2.04, 2.03, 2.03, 2.03), (2.74, 1.38, 0.91, 0.82, 0.77, 0.74)
    day = costs._days(DAY)
    for price, want_fixed, want_tiered in zip(PRICES, fixed, tiered, strict=True):
        shares = np.floor(1280 / price)
        value = shares * price
        sale = 20.6e-6 * value + 0.000195 * shares
        for plan, want in (("fixed", want_fixed), ("tiered", want_tiered)):
            paid = costs.commission(shares, value, day, plan, "2026")
            other = costs.exchange_fees(shares, value, paid, plan, "auction")
            if plan == "tiered":
                other += (0.0015 - costs.VENUE["auction"]) * shares
            assert 2 * (paid + other) + sale == pytest.approx(want, abs=0.0051)


def test_regulatory_fees_only_on_sales():
    for plan in ("fixed", "tiered"):
        buy, sell = (cost(side, 128, 10, DAY, 1e7, plan=plan) for side in ("buy", "sell"))
        assert buy["regulatory"] == 0
        assert sell["regulatory"] == pytest.approx(22.40e-6 * 1280 + 0.000119 * 128)
        for part in ("commission", "exchange", "spread"):
            assert buy[part] == sell[part]


def test_regulatory_rates_change_on_the_day():
    before, after = (cost("sell", 100, 100, day, 1e8)["regulatory"] for day in ("2018-05-21", "2018-05-22"))
    assert before == pytest.approx(23.10e-6 * 1e4 + 0.0119)
    assert after == pytest.approx(13.00e-6 * 1e4 + 0.0119)
    assert cost("sell", 1_000_000, 5, DAY, 1e9)["regulatory"] == pytest.approx(22.40e-6 * 5e6 + 5.95)


def test_rates_match_the_files_of_the_first_cost_report():
    folder = pathlib.Path(__file__).resolve().parents[1] / "K_costs"
    if not folder.exists():
        pytest.skip("K_costs not present")
    rises = {
        "2009-05-06": "2009-04-01",
        "2011-05-06": "2010-10-01",
    }  # earliest instead of latest possible day
    rows = list(csv.DictReader((folder / "sec31_rates.csv").open(encoding="utf-8")))
    want = [(rises.get(r["effective"], r["effective"]), float(r["usd_per_million"])) for r in rows]
    assert list(costs.SEC31) == [r for r in want if r[0] < "2021"]
    rows = list(csv.DictReader((folder / "taf_rates.csv").open(encoding="utf-8")))
    want = [(r["effective"], float(r["usd_per_share"]), float(r["cap_per_trade"])) for r in rows]
    assert list(costs.TAF) == [r for r in want if r[0] < "2021"]


@pytest.mark.parametrize("model", ["dearest", "in_period"])
@pytest.mark.parametrize("fill", costs.FILLS)
def test_never_dearer_in_a_more_liquid_stock(fill, model):
    fine = np.geomspace(5e4, 5e9, 400)
    for year in YEARS:
        for price in (2, 5, 10, 29.99, 30, 50, 99, 100, 400):
            bps = half_spread_bps(price, f"{year}-07-01", fine, fill, model)
            assert (np.diff(bps) <= 1e-9).all(), (year, price)


def test_spread_never_below_half_a_tick_and_fills_are_ordered():
    for year in YEARS:
        for price in PRICES:
            day, late, first = (
                half_spread_bps(price, f"{year}-07-01", VOLUMES, f) for f in ("day", "after0935", "open")
            )
            assert (day >= 0.005 / price * 1e4 - 1e-12).all()
            assert (day <= late).all() and (late <= first).all()


def test_spread_reproduces_the_printed_tables_at_their_own_points():
    """All-day half-spread = half of the printed full spread, or more where the second source is dearer."""
    for year in costs.BCD_MEAN:
        for adv, full in zip(costs._knots(year), costs.BCD_MEAN[year], strict=True):
            other = costs._jpz(np.array(adv), year)
            assert half_spread_bps(1e6, f"{year}-07-01", adv, "day") == pytest.approx(max(full, other) / 2)
    assert costs._knots(2002)[::2] == pytest.approx((0.28e6, 41.34e6))
    assert costs._knots(2017)[::2] == pytest.approx((0.61e6, 111.68e6))
    for adv, full in costs.JPZ:
        mean = np.mean([costs._bcd(np.array(adv), y) for y in costs.BCD_MEAN])
        assert 0.6 < full / mean < 1.6  # the two sources describe the same market


def test_opening_surcharge_reproduces_the_chart():
    for year in (2006, 2016):
        extra = costs._surcharge_first5(year)
        assert extra + costs.BCD_LARGE_MEDIAN[year] / 2 == pytest.approx(costs.BCD_FIRST5[year] / 2)


def test_parts_add_up_and_nothing_is_counted_twice():
    for plan in ("fixed", "tiered"):
        for mult, k in ((1, 1), (1.5, 1), (2, 1), (1.5, 3)):
            got = cost("sell", 51, 25, DAY, 1e7, plan, mult, k)
            assert set(got) == {"commission", "exchange", "regulatory", "spread", "total"}
            assert got["total"] == pytest.approx(sum(got[p] for p in got if p != "total"))
    fixed = cost("buy", 51, 25, DAY, 1e7)
    assert fixed["exchange"] < 0.001  # the Fixed price includes exchange and clearing fees
    assert fixed["spread"] == pytest.approx(half_spread_bps(25, DAY, 1e7) / 1e4 * 51 * 25)  # one side, once


def test_mult_scales_everything_and_k_spread_only_the_spread():
    one = cost("sell", 51, 25, DAY, 1e7, "tiered")
    two = cost("sell", 51, 25, DAY, 1e7, "tiered", mult=2.0)
    wide = cost("sell", 51, 25, DAY, 1e7, "tiered", k_spread=2.0)
    for part in one:
        assert two[part] == pytest.approx(2 * one[part])
    for part in ("commission", "exchange", "regulatory"):
        assert wide[part] == one[part]
    assert wide["spread"] == pytest.approx(2 * one["spread"])
    assert cost("buy", 51, 25, DAY, 1e7, k_spread=0)["spread"] == 0


def test_tiered_fees_match_the_fill():
    slow, fast = (cost("buy", 1000, 10, DAY, 1e8, "tiered", fill=f)["exchange"] for f in ("auction", "open"))
    assert fast - slow == pytest.approx((0.0030 - 0.0016) * 1000)


def test_historical_schedule():
    def paid(shares, price, day, plan):
        return cost("buy", shares, price, day, 1e8, plan, schedule="historical")["commission"]

    assert paid(256, 5, "2005-12-30", "fixed") == pytest.approx(2.56)
    assert paid(1000, 25, "2005-06-01", "fixed") == pytest.approx(7.50)  # 500 at 0.01, 500 at 0.005
    assert paid(256, 5, "2006-01-03", "fixed") == pytest.approx(1.28)
    assert paid(25, 50, "2015-08-14", "tiered") == pytest.approx(0.70)
    assert paid(25, 50, "2015-08-17", "tiered") == pytest.approx(0.35)
    assert paid(2, 10, "2010-01-04", "fixed") == pytest.approx(
        1.00
    )  # older pages: the minimum beats the maximum


def test_arrays_give_the_same_as_scalars():
    sides, shares = np.array(["buy", "sell", "buy"]), np.array([256, 51, 3])
    price, adv = np.array([5.0, 25.0, 400.0]), np.array([2e6, 2.5e7, 5e8])
    days = np.array(["2006-07-03", "2008-10-10", "2020-03-16"], dtype="datetime64[D]")
    both = cost(sides, shares, price, days, adv, "tiered", 1.5, 2.0)
    for i in range(3):
        one = cost(sides[i], shares[i], price[i], days[i], adv[i], "tiered", 1.5, 2.0)
        for part in one:
            assert isinstance(one[part], float)
            assert both[part][i] == pytest.approx(one[part])


@pytest.mark.parametrize(
    "change",
    [
        {"side": "short"},
        {"shares": 0},
        {"shares": 1.5},
        {"shares": np.nan},
        {"price": 0},
        {"price": np.nan},
        {"adv_usd": 0},
        {"adv_usd": np.nan},
        {"date": "2021-01-04"},
        {"date": "2003-12-31"},
        {"date": "NaT"},
        {"plan": "lite"},
        {"mult": -1},
        {"schedule": "1999"},
        {"fill": "noon"},
        {"model": "cheap"},
    ],
)
def test_bad_input_is_refused(change):
    order = {"side": "buy", "shares": 10, "price": 100, "date": DAY, "adv_usd": 1e8} | change
    with pytest.raises(ValueError):
        cost(**order)
