"""All tests of section 9 and the small accounts, in one table of figures. They decide and rescue nothing."""

from dataclasses import dataclass

import pandas as pd

from pead.accounts import SMALL, small_account
from pead.controls import DRAWS, fake_dates, jumps_without_filing, other_earnings, random_control
from pead.exposures import equal_per_position, factor_exposure, industry_exposure, spy_with_dividends
from pead.loaders import Inputs
from pead.slices import (
    best_companies,
    break_even_cost,
    break_even_size,
    by_group,
    by_year,
    cost_lines,
    late_entry,
    without_best_trades,
)
from pead.study import Result, brief


@dataclass(frozen=True, eq=False)
class Extras:
    """Tables that only tests 8 and 9 need."""

    factors: pd.DataFrame  # by day: market, size, momentum
    industry: pd.Series  # by company number: first two digits of the SIC code
    dividends: pd.Series  # of SPY by ex-day, USD a share


def all_checks(data: Inputs, main: Result, extras: Extras, draws: int = DRAWS) -> dict[str, object]:
    """Every test on the main run. Without a trade there is nothing to test."""
    if main.trades.empty:
        return {"main": {"trades": 0}}
    return {
        "main": brief(main),
        "test_01_entry_one_session_later": late_entry(data, main),
        "test_02_costs": {
            "lines": cost_lines(data, main),
            "break_even_cost": break_even_cost(data, main),
            "break_even_size": break_even_size(data, main),
        },
        "test_03_concentration": {
            "by_year": by_year(data, main),
            "without_best_trades": without_best_trades(data, main),
            "best_companies": best_companies(data, main),
        },
        "test_04_random_control": random_control(data, main, draws),
        "test_05_other_earnings": other_earnings(data, main),
        "test_06_jumps_without_filing": jumps_without_filing(data, main),
        "test_07_fake_dates": fake_dates(data, main),
        "test_08_exposure": {
            "factors": factor_exposure(main, extras.factors),
            "industry": industry_exposure(data, main, extras.industry),
        },
        "test_09_spy_with_dividends": spy_with_dividends(data, main, extras.dividends),
        "test_10_groups": by_group(data, main),
        "test_11_equal_weight_per_position": equal_per_position(data, main),
        "small_accounts": {str(slots): small_account(data, main, slots, draws) for slots in SMALL},
    }
