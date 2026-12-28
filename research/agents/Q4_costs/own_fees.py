"""Own calculation of one order's cost, written without the builder's module. Scalars and exact fractions.

Fees come from K_costs/REPORT.md sections 3-5 and 10 and V_costs/REPORT.md section 3. Where those reports were
rounded or silent, the saved page or Federal Register text was read again (see REPORT.md of this folder).
The spread is typed again from the printed tables (BCD Table 1, FEDS 2019-051 Table 4) and follows the prose
of section 4 of the builder's report. A match therefore shows that code and report agree, not that the model
is right.
"""

import datetime as dt
import math
from fractions import Fraction as F

# USD per million sold: rate and first day. Rates read by me in the orders saved in K_costs/fr.
SEC = [
    (dt.date(2003, 4, 1), "46.80"),
    (dt.date(2004, 2, 22), "39.00"),
    (dt.date(2004, 4, 1), "23.40"),
    (dt.date(2005, 1, 7), "32.90"),
    (dt.date(2005, 4, 1), "41.80"),
    (dt.date(2006, 5, 3), "30.70"),
    (dt.date(2007, 5, 7), "15.30"),
    (dt.date(2008, 1, 25), "11.00"),
    (dt.date(2008, 4, 1), "5.60"),
    (dt.date(2009, 5, 6), "25.70"),
    (dt.date(2010, 1, 15), "12.70"),
    (dt.date(2010, 4, 1), "16.90"),
    (dt.date(2011, 5, 6), "19.20"),
    (dt.date(2012, 2, 21), "18.00"),
    (dt.date(2012, 4, 1), "22.40"),
    (dt.date(2013, 5, 25), "17.40"),
    (dt.date(2014, 3, 18), "22.10"),
    (dt.date(2015, 2, 14), "18.40"),
    (dt.date(2016, 2, 16), "21.80"),
    (dt.date(2017, 7, 4), "23.10"),
    (dt.date(2018, 5, 22), "13.00"),
    (dt.date(2019, 4, 16), "20.70"),
    (dt.date(2020, 2, 18), "22.10"),
]
TAF = [
    (dt.date(2003, 8, 4), "0.0001", "10"),
    (dt.date(2004, 12, 1), "0.000075", "3.75"),
    (dt.date(2011, 7, 1), "0.00009", "4.50"),
    (dt.date(2012, 3, 1), "0.000095", "4.75"),
    (dt.date(2012, 7, 1), "0.000119", "5.95"),
]
# The reports give only a range for the start of these two rises: K takes the last day, the builder the first.
OPEN_START = [(dt.date(2009, 4, 1), dt.date(2009, 5, 6)), (dt.date(2010, 10, 1), dt.date(2011, 5, 6))]

SMALL = {2004: 70.18, 2006: 62.76, 2008: 96.68, 2010: 52.73, 2012: 62.69, 2014: 69.56, 2016: 70.32}
MIDDLE = {2004: 21.57, 2006: 15.98, 2008: 21.39, 2010: 13.51, 2012: 12.84, 2014: 16.28, 2016: 15.09}
LARGE = {2004: 8.27, 2006: 6.67, 2008: 8.29, 2010: 5.00, 2012: 4.65, 2014: 4.61, 2016: 4.77}
LARGE_MEDIAN = {2004: 6.59, 2006: 5.35, 2008: 6.20, 2010: 4.05, 2012: 3.65, 2014: 3.45, 2016: 3.63}
INDEX = [(8.632e6, 19.98), (30.12e6, 9.065), (150.3e6, 6.069), (609.8e6, 4.292)]


def last_before(table: list, day: dt.date) -> tuple:
    return max((row for row in table if row[0] <= day), key=lambda row: row[0])


def broker(shares: int, price: F, day: dt.date, plan: str, schedule: str) -> F:
    """Commission. Older terms: K section 10, V section 7, caps from the saved archive pages."""
    value = shares * price
    if schedule == "2026":
        rate, least = (F("0.005"), F(1)) if plan == "fixed" else (F("0.0035"), F("0.35"))
        return min(max(rate * shares, least), value / 100)
    cap = F("0.005") if day.year < 2017 else F("0.01")
    if plan == "tiered":
        least = F("0.70") if day < dt.date(2015, 8, 17) else F("0.35")
        return max(least, min(F("0.0035") * shares, cap * value))
    if day.year < 2006:
        fee = F("0.01") * min(shares, 500) + F("0.005") * max(shares - 500, 0)
        return max(F(1), min(fee, F("0.002") * value))
    return max(F(1), min(F("0.005") * shares, cap * value))


def fees(side: str, shares: int, price: F, day: dt.date, plan: str, schedule: str, fill: str) -> dict[str, F]:
    value = shares * price
    paid = broker(shares, price, day, plan, schedule)
    venue = F("0.000003") * shares
    if plan == "tiered":
        venue += (F("0.0016") if fill == "auction" else F("0.0030")) * shares
        venue += min(F("0.0002") * shares, value / 200) + paid * F("0.000738")
    levy = F(0)
    if side == "sell":
        levy = F(last_before(SEC, day)[1]) * value / 10**6
        _, rate, most = last_before(TAF, day)
        levy += min(F(rate) * shares, F(most))
    return {"commission": paid, "exchange": venue, "regulatory": levy}


def line(x: float, x0: float, y0: float, x1: float, y1: float) -> float:
    """Value at x of the straight line in logs through two points."""
    return y0 * (x / x0) ** (math.log(y1 / y0) / math.log(x1 / x0))


def table_years(year: int) -> list[int]:
    if year >= 2016:
        return [2016]
    return [year] if year % 2 == 0 else [year - 1, year + 1]


def by_size(volume: float, table: int) -> float:
    """Full spread, curve through the smallest, middle and largest fifth."""
    t = (table - 2002) / 15
    low, high = 0.28e6 * (0.61 / 0.28) ** t, 41.34e6 * (111.68 / 41.34) ** t
    middle = math.sqrt(low * high)
    if volume >= high:
        return LARGE[table]
    if volume >= middle:
        return line(volume, middle, MIDDLE[table], high, LARGE[table])
    return line(volume, low, SMALL[table], middle, MIDDLE[table])


def by_index(volume: float, table: int) -> float:
    """Full spread of the S&P indices moved to a year; flat outside the four points."""
    move = max(row[table] / (sum(row.values()) / len(row)) for row in (MIDDLE, LARGE))
    volume = min(max(volume, INDEX[0][0]), INDEX[-1][0])
    for (x0, y0), (x1, y1) in zip(INDEX, INDEX[1:], strict=False):
        if volume <= x1:
            return move * line(volume, x0, y0, x1, y1)
    raise AssertionError


def first_minutes(table: int) -> float:
    """Extra half-spread from 09:30 to 09:35, Figure 9: 11.7 bps full in 2006 and 21.1 in 2016."""
    early, late = 11.7 / 5.35 - 1, 21.1 / 3.63 - 1
    t = min(max((table - 2006) / 10, 0), 1)
    return (early + (late - early) * t) * LARGE_MEDIAN[table] / 2


def half_spread(price: float, day: dt.date, volume: float, fill: str, model: str) -> float:
    tables, crisis = table_years(day.year), 1.74 if day.year == 2020 else 1.0
    base = max(max(by_size(volume, t), by_index(volume, t)) for t in tables) / 2 * crisis
    if model == "dearest" and day.year >= 2018:
        base = max(base, 19.1 * (min(volume, 564.41e6) / 1e7) ** -0.38)
    extra = max(first_minutes(t) for t in tables) * crisis
    surcharge = {"day": 0.0, "open": max(base, extra)}.get(fill, base)
    return max(base, 50 / price) + surcharge


def order(
    side: str,
    shares: int,
    price: str,
    day: dt.date,
    volume: float,
    plan: str,
    mult: float,
    k_spread: float,
    schedule: str,
    fill: str,
    model: str,
) -> dict[str, float]:
    parts = {k: float(v) * mult for k, v in fees(side, shares, F(price), day, plan, schedule, fill).items()}
    half = half_spread(float(price), day, volume, fill, model)
    parts["spread"] = half / 1e4 * shares * float(price) * mult * k_spread
    parts["total"] = sum(parts.values())
    return parts
