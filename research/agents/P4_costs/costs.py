"""Cost in USD of one order in a US stock for an Interactive Brokers Hong Kong client, 2004 to 2020.

    cost(side, shares, price, date, adv_usd, plan='fixed', mult=1.0, k_spread=1.0) -> dict

Keys: commission, exchange, regulatory, spread, total. Scalars give floats, arrays give arrays (broadcast).
`price` is the real, unadjusted price of the day, `shares` whole shares, `adv_usd` the trailing 60-day median
dollar volume of the stock in USD. `mult` multiplies every part, `k_spread` the spread only. The parts are
returned after multiplication, so they always add up to `total`.

  commission  broker commission of the plan
  exchange    Tiered: exchange fee, clearing, pass-through of NYSE and FINRA fees. Both plans: audit-trail fee
  regulatory  SEC Section 31 fee and FINRA TAF, sales only, at the rate of the trade date
  spread      half-spread plus slippage of a small order that takes the market price

Keyword-only options
  schedule  '2026'       today's broker fees in every year (default)
            'historical' the broker's own archived pages
  fill      'open'       market order in the first minutes of the session (default, the dearest)
            'auction'    order filled in an opening or closing auction
            'after0935'  market order from five minutes after the open
            'day'        market order at an average time of the day
  model     'dearest'    2018-2020 take the dearer of the 2016 and the Q1 2022 tables (default)
            'in_period'  2018-2020 take the 2016 table

Sources; [A] marks an assumption of this module:
  IB    https://www.interactivebrokers.com.hk/en/pricing/commissions-stocks.php and the exchange pages under
        /en/accounts/fees/, read 2026-12-28 by K_costs and V_costs; older pages from the Internet Archive
  FR    Federal Register: rates and document numbers in K_costs/sec31_rates.csv and K_costs/taf_rates.csv
  BCD   Bogousslavsky and Collin-Dufresne, Liquidity, Volume, and Volatility, draft of December 2019
  JPZ   Jahan-Parvar and Zikes, FEDS 2019-051, Table 4
  SEC   Order Competition Rule, Federal Register 2022-27617, Table 9, first quarter of 2022
"""

import datetime as dt

import numpy as np
from numpy.typing import ArrayLike, NDArray

Floats = NDArray[np.float64]
FIRST_DAY, LAST_DAY = np.datetime64("2004-01-01"), np.datetime64("2020-12-31")

# --- broker fees (IB)
CAT = 0.000003  # audit-trail fee per share, both sides, both plans
VENUE = {
    "open": 0.0030,
    "after0935": 0.0030,
    "day": 0.0030,
    "auction": 0.0016,
}  # Tiered, per share: dearest listing
CLEARING, CLEARING_CAP = 0.0002, 0.005  # Tiered: per share, at most this part of the trade value
PASS_THROUGH = 0.000175 + 0.000563  # Tiered: part of the commission (NYSE and FINRA)

# first day, per share up to `step` shares, step, per share beyond, minimum, maximum as part of trade value
NO_STEP = np.inf
SCHEDULES = {
    ("2026", "fixed"): ((dt.date(2004, 1, 1), 0.005, NO_STEP, 0.005, 1.00, 0.01),),
    ("2026", "tiered"): ((dt.date(2004, 1, 1), 0.0035, NO_STEP, 0.0035, 0.35, 0.01),),
    # Pages seen: 2005-04-21, 2006-01-01, 2011-12-16, 2013-02-21, 2014-01-22, 2016-03-29, 2017, 2019-10-18.
    # [A] Between two pages the dearer terms are kept; 2004 takes the terms of 2005.
    ("historical", "fixed"): (
        (dt.date(2004, 1, 1), 0.010, 500, 0.005, 1.00, 0.002),
        (dt.date(2006, 1, 1), 0.005, NO_STEP, 0.005, 1.00, 0.005),
        (dt.date(2017, 1, 1), 0.005, NO_STEP, 0.005, 1.00, 0.01),
    ),
    # No Tiered plan on the 2005 page: [A] 2004-2005 take the terms of 2006. Minimum 0.70 last seen on
    # 2014-01-22, 0.35 first seen on 2015-08-17.
    ("historical", "tiered"): (
        (dt.date(2004, 1, 1), 0.0035, NO_STEP, 0.0035, 0.70, 0.005),
        (dt.date(2015, 8, 17), 0.0035, NO_STEP, 0.0035, 0.35, 0.005),
        (dt.date(2017, 1, 1), 0.0035, NO_STEP, 0.0035, 0.35, 0.01),
    ),
}

# --- fees on sales (FR)
# USD per million sold. Where only a range of start days is known, a fall starts on the last day, a rise on
# the first.
SEC31 = (
    ("2003-04-01", 46.80),
    ("2004-02-22", 39.00),
    ("2004-04-01", 23.40),
    ("2005-01-07", 32.90),
    ("2005-04-01", 41.80),
    ("2006-05-03", 30.70),
    ("2007-05-07", 15.30),
    ("2008-01-25", 11.00),
    ("2008-04-01", 5.60),
    ("2009-04-01", 25.70),
    ("2010-01-15", 12.70),
    ("2010-04-01", 16.90),
    ("2010-10-01", 19.20),
    ("2012-02-21", 18.00),
    ("2012-04-01", 22.40),
    ("2013-05-25", 17.40),
    ("2014-03-18", 22.10),
    ("2015-02-14", 18.40),
    ("2016-02-16", 21.80),
    ("2017-07-04", 23.10),
    ("2018-05-22", 13.00),
    ("2019-04-16", 20.70),
    ("2020-02-18", 22.10),
)
# USD per share sold, maximum per trade
TAF = (
    ("2003-08-04", 0.0001, 10.00),
    ("2004-12-01", 0.000075, 3.75),
    ("2011-07-01", 0.000090, 4.50),
    ("2012-03-01", 0.000095, 4.75),
    ("2012-07-01", 0.000119, 5.95),
)

# --- the spread
# BCD Table 1: mean effective spread (FULL, bps) of the smallest, middle and largest fifth by market value.
BCD_MEAN = {
    2004: (70.18, 21.57, 8.27),
    2006: (62.76, 15.98, 6.67),
    2008: (96.68, 21.39, 8.29),
    2010: (52.73, 13.51, 5.00),
    2012: (62.69, 12.84, 4.65),
    2014: (69.56, 16.28, 4.61),
    2016: (70.32, 15.09, 4.77),
}
# BCD page 11: median daily dollar volume of a stock in the smallest and the largest fifth, USD. [A] Between
# the two years it moves in a straight line in logs, and the middle fifth is the geometric mean of the two.
BCD_ADV = {2002: (0.28e6, 41.34e6), 2017: (0.61e6, 111.68e6)}
BCD_FIRST, BCD_LAST = BCD_ADV
# BCD Table 1, median spread of the largest fifth, and Figure 9, its median from 09:30 to 09:35 (FULL, bps,
# read off the chart).
BCD_LARGE_MEDIAN = {2004: 6.59, 2006: 5.35, 2008: 6.20, 2010: 4.05, 2012: 3.65, 2014: 3.45, 2016: 3.63}
BCD_FIRST5 = {2006: 11.7, 2016: 21.1}
# JPZ Table 4, October 2003 to December 2017: mean daily dollar volume and mean effective spread (FULL, bps)
# of the S&P 600, S&P 400, S&P 500 and Dow 30.
JPZ = ((8.632e6, 19.98), (30.12e6, 9.065), (150.3e6, 6.069), (609.8e6, 4.292))
# SEC Table 9, exchange executions, not S&P 500: nine effective HALF-spreads by price group and third of share
# volume. Set against the dollar volume of the same nine groups they fall on one straight line in logs: bps at
# USD 10 million a day, power, dollar volume of the most liquid group (check_volume.py, part C, 2020).
SEC_LINE = (19.1, -0.380, 564.41e6)
# [A] Years without a printed table take the dearer of the two printed neighbours, 2017-2020 the last one.
CURVES = {
    2004: (2004,),
    2005: (2004, 2006),
    2006: (2006,),
    2007: (2006, 2008),
    2008: (2008,),
    2009: (2008, 2010),
    2010: (2010,),
    2011: (2010, 2012),
    2012: (2012,),
    2013: (2012, 2014),
    2014: (2014,),
    2015: (2014, 2016),
    2016: (2016,),
    2017: (2016,),
    2018: (2016,),
    2019: (2016,),
    2020: (2016,),
}
SEC_YEARS = (2018, 2019, 2020)
# [A] No table covers 2020: the 2016 curve times 2008 over the 2010-2016 mean, the largest of the fifths.
CRISIS_2020 = 1.74
TICK = 0.01
FILLS = tuple(VENUE)


def _loglog(adv: Floats, knots: ArrayLike, bps: ArrayLike) -> Floats:
    """Straight line in logs between knots, flat above the last, first slope continued below the first."""
    x, kx, ky = np.log(adv), np.log(np.asarray(knots, float)), np.log(np.asarray(bps, float))
    slope = (ky[1] - ky[0]) / (kx[1] - kx[0])
    return np.exp(np.where(x < kx[0], ky[0] + slope * (x - kx[0]), np.interp(x, kx, ky)))


def _knots(year: int) -> tuple[float, float, float]:
    """Dollar volume that goes with the three printed spreads of a year."""
    share = (year - BCD_FIRST) / (BCD_LAST - BCD_FIRST)
    pairs = zip(BCD_ADV[BCD_FIRST], BCD_ADV[BCD_LAST], strict=True)
    low, high = (first ** (1 - share) * last**share for first, last in pairs)
    return low, (low * high) ** 0.5, high


def _bcd(adv: Floats, table: int) -> Floats:
    return _loglog(adv, _knots(table), BCD_MEAN[table])


def _jpz(adv: Floats, table: int) -> Floats:
    """JPZ, one average for 2003-2017, moved to a year by the dearer of the BCD middle and largest fifths."""
    knots, bps = zip(*JPZ, strict=True)
    moves = (BCD_MEAN[table][i] / np.mean([row[i] for row in BCD_MEAN.values()]) for i in (1, 2))
    return max(moves) * np.exp(np.interp(np.log(adv), np.log(knots), np.log(bps)))


def _surcharge_first5(table: int) -> float:
    """Extra half-spread (bps) of large stocks from 09:30 to 09:35 over their all-day median, BCD Figure 9."""
    ratio = {y: BCD_FIRST5[y] / BCD_LARGE_MEDIAN[y] - 1 for y in BCD_FIRST5}
    now = np.interp(table, sorted(ratio), [ratio[y] for y in sorted(ratio)])
    return float(now * BCD_LARGE_MEDIAN[table] / 2)


def _sec(adv: Floats) -> Floats:
    """Half-spread of the SEC line, flat above its most liquid group."""
    level, power, top = SEC_LINE
    return level * (np.minimum(adv, top) / 1e7) ** power


def half_spread_bps(
    price: ArrayLike, date: ArrayLike, adv_usd: ArrayLike, fill: str = "open", model: str = "dearest"
) -> Floats:
    """Half-spread plus slippage of one side in bps of the trade value, before any multiplier."""
    if fill not in FILLS or model not in ("dearest", "in_period"):
        raise ValueError(f"unknown fill or model: {fill}, {model}")
    price, adv = np.asarray(price, float), np.asarray(adv_usd, float)
    price, adv, day = np.broadcast_arrays(price, adv, _days(date))
    if not (np.isfinite(price).all() and (price > 0).all() and np.isfinite(adv).all() and (adv > 0).all()):
        raise ValueError("price and adv_usd must be positive numbers")
    years = day.astype("datetime64[Y]").astype(int) + 1970
    base, extra = np.zeros(adv.shape), np.zeros(adv.shape)
    for year in np.unique(years):
        here = years == year
        level = CRISIS_2020 if year == 2020 else 1.0
        full = [source(adv[here], table) for table in CURVES[year] for source in (_bcd, _jpz)]
        curve = np.max(full, axis=0) / 2 * level
        if model == "dearest" and year in SEC_YEARS:
            curve = np.maximum(curve, _sec(adv[here]))
        base[here] = curve
        extra[here] = max(_surcharge_first5(t) for t in CURVES[year]) * level
    surcharge = {"day": 0.0 * base, "auction": base, "after0935": base, "open": np.maximum(base, extra)}[fill]
    return np.maximum(base, TICK / 2 / price * 1e4) + surcharge


def _days(date: ArrayLike) -> NDArray[np.datetime64]:
    day = np.asarray(date, dtype="datetime64[D]")
    if np.isnat(day).any() or (day < FIRST_DAY).any() or (day > LAST_DAY).any():
        raise ValueError(f"date outside {FIRST_DAY} to {LAST_DAY}")
    return day


def _in_force(day: NDArray[np.datetime64], table: tuple) -> list[Floats]:
    """Columns of a table (first day, value, ...) that apply on each day."""
    row = np.searchsorted(np.array([r[0] for r in table], dtype="datetime64[D]"), day, side="right") - 1
    return [np.array([r[i] for r in table], float)[row] for i in range(1, len(table[0]))]


def commission(
    shares: Floats, value: Floats, day: NDArray[np.datetime64], plan: str, schedule: str
) -> Floats:
    """Broker commission. On the 2026 page the maximum beats the minimum, on older pages it does not."""
    if (schedule, plan) not in SCHEDULES:
        raise ValueError(f"unknown schedule or plan: {schedule}, {plan}")
    rate, step, beyond, least, most = _in_force(day, SCHEDULES[schedule, plan])
    fee = rate * np.minimum(shares, step) + beyond * np.maximum(shares - step, 0)
    if schedule == "2026":
        return np.minimum(np.maximum(fee, least), most * value)
    return np.maximum(np.minimum(fee, most * value), least)


def exchange_fees(shares: Floats, value: Floats, paid: Floats, plan: str, fill: str) -> Floats:
    """Third-party fees of one order, `paid` is its commission. Fixed includes all but the audit trail."""
    if plan == "fixed":
        return CAT * shares
    return (
        (CAT + VENUE[fill]) * shares
        + np.minimum(CLEARING * shares, CLEARING_CAP * value)
        + PASS_THROUGH * paid
    )


def regulatory_fees(
    sale: NDArray[np.bool_], shares: Floats, value: Floats, day: NDArray[np.datetime64]
) -> Floats:
    """SEC Section 31 fee and FINRA TAF, zero for a purchase."""
    (per_million,), (rate, cap) = _in_force(day, SEC31), _in_force(day, TAF)
    return np.where(sale, per_million / 1e6 * value + np.minimum(rate * shares, cap), 0.0)


def cost(
    side: ArrayLike,
    shares: ArrayLike,
    price: ArrayLike,
    date: ArrayLike,
    adv_usd: ArrayLike,
    plan: str = "fixed",
    mult: float = 1.0,
    k_spread: float = 1.0,
    *,
    schedule: str = "2026",
    fill: str = "open",
    model: str = "dearest",
) -> dict[str, float | Floats]:
    """Cost of one order in USD, see the module docstring."""
    side = np.asarray(side)
    if not np.isin(side, ("buy", "sell")).all():
        raise ValueError("side must be 'buy' or 'sell'")
    side, shares, price, day, adv = np.broadcast_arrays(
        side, np.asarray(shares, float), np.asarray(price, float), _days(date), np.asarray(adv_usd, float)
    )
    if not (np.isfinite(shares).all() and (shares >= 1).all() and (shares == np.floor(shares)).all()):
        raise ValueError("shares must be whole and at least 1")
    if min(mult, k_spread) < 0:
        raise ValueError("multipliers cannot be negative")
    value = shares * price
    spread = half_spread_bps(price, day, adv, fill, model) / 1e4 * value
    paid = commission(shares, value, day, plan, schedule)
    parts = {
        "commission": paid,
        "exchange": exchange_fees(shares, value, paid, plan, fill),
        "regulatory": regulatory_fees(side == "sell", shares, value, day),
        "spread": k_spread * spread,
    }
    parts = {name: mult * part for name, part in parts.items()}
    parts["total"] = sum(parts.values())
    return {name: float(part) if part.ndim == 0 else part for name, part in parts.items()}
