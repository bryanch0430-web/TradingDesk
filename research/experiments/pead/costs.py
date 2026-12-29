"""Cost in USD of one order (readings 8, 17 and 18), and the formulas behind the frozen `spread.csv`.

A run takes its half-spreads from the frozen file. The formulas at the end of this file can write such a file
and serve the made-up worlds of the tests. They, and the rates, are copied from
research/agents/P4_costs/costs.py, sha256 faa639ea937f...fcac519 (2026-12-28). Changed: SEC and FINRA fees are
those of 2026 in all years (reading 17), and shares may be a fraction, because a reverse split can leave one.

  commission  Fixed: USD 0.005 a share, Tiered: 0.0035; minimum 1.00 or 0.35; the maximum of 1% of the trade
              beats the minimum (reading 8)
  exchange    Tiered: exchange fee, clearing, pass-through of NYSE and FINRA fees. Both: audit-trail fee
  regulatory  SEC Section 31 fee and FINRA TAF, sales only, at the rates of 2026
  spread      half-spread plus slippage of a small order that takes the market price:
              max(base, half a cent / price) + surcharge, in basis points of the trade

Sources; [A] marks an assumption of P4:
  IB   Interactive Brokers Hong Kong price pages, read 2026-12-28
  BCD  Bogousslavsky and Collin-Dufresne, Liquidity, Volume, and Volatility, draft of December 2019
  JPZ  Jahan-Parvar and Zikes, FEDS 2019-051, Table 4
  SEC  Order Competition Rule, Federal Register 2022-27617, Table 9, first quarter of 2022
"""

from dataclasses import dataclass

import numpy as np
import pandas as pd
from numpy.typing import ArrayLike, NDArray

Floats = NDArray[np.float64]
SPREAD_MODELS = ("main", "second")  # reading 18: 2018-2020 from the 2016 table, or from the SEC table of 2022
FIRST_DAY, LAST_DAY = np.datetime64("2004-01-01"), np.datetime64("2020-12-31")

# --- broker fees (IB)
# per share, minimum, maximum as part of the trade value
PLANS = {"fixed": (0.005, 1.00, 0.01), "tiered": (0.0035, 0.35, 0.01)}
CAT = 0.000003  # audit-trail fee per share, both sides, both plans
# Tiered, per share: dearest listing
VENUE = {"open": 0.0030, "auction": 0.0016}
CLEARING, CLEARING_CAP = 0.0002, 0.005  # Tiered: per share, at most this part of the trade value
PASS_THROUGH = 0.000175 + 0.000563  # Tiered: part of the commission (NYSE and FINRA)

# --- fees on sales, 2026 (reading 17)
SEC_FEE = 20.60  # USD per million sold
TAF, TAF_CAP = 0.000195, 9.79  # USD per share sold, maximum per trade

# --- the spread: what P4's formulas are made of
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


def p4_spreads(volume: Floats, year: int, model: str) -> dict[str, Floats]:
    """Base and surcharge per fill of one side in bps, by dollar volume. `model`: see SPREAD_MODELS."""
    level = CRISIS_2020 if year == 2020 else 1.0
    full = [source(volume, table) for table in CURVES[year] for source in (_bcd, _jpz)]
    base = np.max(full, axis=0) / 2 * level
    if model == "second" and year in SEC_YEARS:
        base = np.maximum(base, _sec(volume))
    first_minutes = max(_surcharge_first5(t) for t in CURVES[year]) * level
    return {"base": base, "open": np.maximum(base, first_minutes), "auction": base}


def p4_spread_rows() -> pd.DataFrame:
    """The formulas as rows of `spread.csv`, in the program's own column names."""
    volume = np.geomspace(1e6, 1e11, 501)
    parts = [
        pd.DataFrame({"model": model, "year": year, "volume": volume} | p4_spreads(volume, year, model))
        for model in SPREAD_MODELS
        for year in CURVES
    ]
    return pd.concat(parts, ignore_index=True)


@dataclass(frozen=True, eq=False)
class SpreadTable:
    """Half-spread by year of the fill and dollar volume: straight lines in logs, flat outside the knots."""

    lines: dict[int, dict[str, Floats]]  # year -> volume, base, open, auction

    def bps(self, price: Floats, day: NDArray[np.datetime64], volume: Floats, fill: str) -> Floats:
        """max(base, half a cent / price) + surcharge of the fill, for one side."""
        if fill not in VENUE:
            raise ValueError(f"unknown fill: {fill}")
        if not ((price > 0) & np.isfinite(price) & (volume > 0) & np.isfinite(volume)).all():
            raise ValueError("price and dollar volume must be positive numbers")
        years = day.astype("datetime64[Y]").astype(int) + 1970
        base, extra = np.empty(price.shape), np.empty(price.shape)
        for year in np.unique(years):
            if int(year) not in self.lines:
                raise ValueError(f"the spread table has no row for {year}")
            here, line = years == year, self.lines[int(year)]
            for out, name in ((base, "base"), (extra, fill)):
                logs = np.interp(np.log(volume[here]), np.log(line["volume"]), np.log(line[name]))
                out[here] = np.exp(logs)
        return np.maximum(base, TICK / 2 / price * 1e4) + extra


def spread_tables(rows: pd.DataFrame) -> dict[str, SpreadTable]:
    """One table per model from rows of model, year, volume, base, open, auction."""
    numbers = rows[["volume", "base", "open", "auction"]].to_numpy(float)
    if not (np.isfinite(numbers) & (numbers > 0)).all() or rows.duplicated(["model", "year", "volume"]).any():
        raise ValueError("the spread table needs numbers above zero and one row per model, year and volume")
    out: dict[str, dict[int, dict[str, Floats]]] = {}
    for (model, year), part in rows.sort_values("volume", kind="stable").groupby(["model", "year"]):
        line = {name: part[name].to_numpy(float) for name in ("volume", "base", "open", "auction")}
        out.setdefault(str(model), {})[int(year)] = line
    return {model: SpreadTable(lines) for model, lines in out.items()}


def _days(date: ArrayLike) -> NDArray[np.datetime64]:
    day = np.asarray(date, dtype="datetime64[D]")
    if np.isnat(day).any() or (day < FIRST_DAY).any() or (day > LAST_DAY).any():
        raise ValueError(f"date outside {FIRST_DAY} to {LAST_DAY}")
    return day


def commission(shares: Floats, value: Floats, plan: str) -> Floats:
    rate, least, most = PLANS[plan]
    return np.minimum(np.maximum(rate * shares, least), most * value)


def exchange_fees(shares: Floats, value: Floats, paid: Floats, plan: str, fill: str) -> Floats:
    """Third-party fees of one order, `paid` is its commission. Fixed includes all but the audit trail."""
    if plan == "fixed":
        return CAT * shares
    clearing = np.minimum(CLEARING * shares, CLEARING_CAP * value)
    return (CAT + VENUE[fill]) * shares + clearing + PASS_THROUGH * paid


def regulatory_fees(shares: Floats, value: Floats) -> Floats:
    """SEC Section 31 fee and FINRA TAF of a sale."""
    return SEC_FEE / 1e6 * value + np.minimum(TAF * shares, TAF_CAP)


def order_cost(
    sale: bool,
    shares: ArrayLike,
    price: ArrayLike,
    date: ArrayLike,
    adv_usd: ArrayLike,
    fill: str,
    table: SpreadTable,
    plan: str = "fixed",
    mult: float = 1.0,
) -> dict[str, Floats]:
    """Parts and total of orders of one side, all times `mult`. `price` is the real price of the day."""
    shares, price, day, adv = np.broadcast_arrays(
        np.asarray(shares, float), np.asarray(price, float), _days(date), np.asarray(adv_usd, float)
    )
    if not (np.isfinite(shares).all() and (shares > 0).all()) or mult < 0:
        raise ValueError("shares must be above zero, the multiplier not negative")
    value = shares * price
    paid = commission(shares, value, plan)
    parts = {
        "commission": paid,
        "exchange": exchange_fees(shares, value, paid, plan, fill),
        "regulatory": regulatory_fees(shares, value) if sale else np.zeros(shares.shape),
        "spread": table.bps(price, day, adv, fill) / 1e4 * value,
    }
    parts = {name: mult * part for name, part in parts.items()}
    return parts | {"total": sum(parts.values())}
