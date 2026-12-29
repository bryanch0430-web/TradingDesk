"""Attack on the PEAD simulator: cases worked out by hand, a second program written from the text of the plan,
a cut-the-future test and poisoned files. Made-up prices only.

In a row of a hand case the second entry was worked out from sections 3 to 5 and the readings of 12a, with
exact fractions and without the program. The world of the hand cases: 200 stocks whose reactions are 0.1%,
0.2% ... 20.0%, so that the threshold of the next quarter is 18.01%, and a spread of 6 + 4 basis points a side
(N4: 6 + 2).
"""

import bisect
import datetime as dt
import json
import math
import shutil
import statistics
import sys
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import statsmodels.api as sm

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pead_fake as fake  # noqa: E402
import pead_slow as slow  # noqa: E402
from pead import stats  # noqa: E402
from pead.costs import commission, p4_spread_rows, spread_tables  # noqa: E402
from pead.loaders import Inputs, assemble, load, load_dividends, load_factors  # noqa: E402
from pead.sessions import calendar_of  # noqa: E402
from pead.settings import Period, Settings  # noqa: E402
from pead.study import Result, describe, regressions, run  # noqa: E402

SPY, POOL = 1, 1000
SPREADS = spread_tables(
    pd.DataFrame(
        [
            {"model": m, "year": y, "volume": v, "base": 6.0, "open": 4.0, "auction": 2.0}
            for m in ("main", "second")
            for y in range(2004, 2015)
            for v in (1e6, 1e10)
        ]
    )
)


class Toy:
    """Flat prices, changed by hand. One array of open, close, dollars and split factor per stock."""

    def __init__(self, load_from: str, first_base: str, limit: str) -> None:
        days = (np.datetime64(d) for d in (load_from, first_base, limit))
        self.period = Period("discovery", *days)
        calendar = calendar_of(self.period)
        self.days = calendar.days[: calendar.first_after(self.period.limit)]
        self.px: dict[int, np.ndarray] = {}
        self.home: dict[int, str | None] = {}
        self.events: list[dict] = []
        self.eps: list[tuple] = []
        self.gone: list[tuple] = []
        self.stock(SPY, 150.0, None)

    def at(self, day: str) -> int:
        k = int(np.searchsorted(self.days, np.datetime64(day)))
        assert self.days[k] == np.datetime64(day), f"{day} is no session"
        return k

    def stock(self, sid: int, price: float, home: str | None = "NYSE") -> None:
        self.px[sid] = np.array([[price], [price], [20e6], [1.0]]).repeat(len(self.days), axis=1)
        self.home[sid] = home

    def level(self, sid: int, first: str, price: float, adj: float | None = None) -> None:
        """Open and close from this day on."""
        self.px[sid][:2, self.at(first) :] = price
        if adj is not None:
            self.px[sid][3, self.at(first) :] = adj

    def one(self, sid: int, day: str, open_: float | None = None, close: float | None = None) -> None:
        for row, value in ((0, open_), (1, close)):
            if value is not None:
                self.px[sid][row, self.at(day)] = value

    def silent(self, sid: int, first: str, last: str | None = None) -> None:
        """No row from first to last (default: for good)."""
        stop = len(self.days) if last is None else self.at(last) + 1
        self.px[sid][:, self.at(first) : stop] = np.nan

    def end(self, sid: int, last_day: str, reason: str) -> None:
        self.silent(sid, str(self.days[self.at(last_day) + 1]))
        self.gone.append((sid, last_day, reason, self.home[sid]))

    def filing(
        self, sid: int, moment: str | None, report: str, filed: str | None = None, **more: object
    ) -> str:
        """A filing at this New York time; without a time `filed` is needed."""
        day = filed or str(moment)[:10]
        name = str(more.pop("accession", f"T-{sid}-{day}"))
        now, before = more.pop("eps", (1.10, 1.00))
        accepted = pd.NaT if moment is None else fake.utc(moment[:10], moment[11:])
        row = {"cik": 50_000 + sid, "sid": sid, "accession": name, "filed": day, "report": report}
        self.events.append(row | {"accepted": accepted, "exchange": self.home[sid] or "NYSE"} | more)
        self.eps.append((name, now, before, "table:diluted"))
        return name

    def pool(self, day: str, first_sid: int = POOL) -> None:
        """200 filings before the open of `day` with reactions of 0.1% to 20.0%."""
        for i in range(1, 201):
            self.stock(first_sid + i, 100.0)
            self.level(first_sid + i, day, 100.0 + i / 10)
            self.filing(first_sid + i, f"{day} 07:00", day)

    def signal(
        self, sid: int, moment: str | None, report: str, b_price: float, r_price: float, r_day: str, **m
    ):
        """A stock at b_price until the reaction and at r_price from then on, with its filing."""
        self.stock(sid, b_price, m.pop("home", "NYSE"))
        self.level(sid, r_day, r_price)
        return self.filing(sid, moment, report, **m)

    def inputs(self) -> Inputs:
        parts = []
        for sid, (open_, close, dv, adj) in self.px.items():
            here = ~np.isnan(adj)
            table = {"d": self.days[here].astype("datetime64[s]"), "open": open_[here], "close": close[here]}
            parts.append(pd.DataFrame(table | {"dv": dv[here], "adj": adj[here], "sid": sid}))
        bars = pd.concat(parts, ignore_index=True)
        bars["symbol"] = np.where(bars["sid"] == SPY, "SPY", "X")
        sids = np.array(list(self.px))
        homes = [self.home[int(s)] for s in sids]
        securities = pd.DataFrame({"sid": sids, "cik": 50_000 + sids, "symbol": "X", "exchange": homes})
        securities = securities.assign(category="common", is_common=sids != SPY)
        index = pd.DatetimeIndex(np.r_[self.days[0] - np.timedelta64(3, "D"), self.days].astype("M8[s]"))
        return assemble(
            self.period,
            bars,
            fake.event_table(self.events),
            pd.DataFrame(self.eps, columns=["accession", "eps", "eps_year_ago", "method"]),
            securities,
            fake.delist_table(self.gone),
            pd.Series(5.04, index=index),
            SPREADS,
        )

    def run(self, **rule: object) -> Result:
        return run(self.inputs(), Settings(**rule))


def year_2012() -> Toy:
    toy = Toy("2011-07-01", "2012-01-03", "2013-02-28")
    for i, day in enumerate(("2011-11-16", "2012-02-15", "2012-05-16", "2012-09-12")):
        toy.pool(day, POOL * (i + 1))
    return toy


def trade_of(result: Result, name: str) -> pd.Series:
    row = result.trades[result.trades["accession"] == name]
    assert len(row) == 1, result.signals.set_index("accession").loc[name, "status"]
    return row.iloc[0]


def status_of(result: Result, name: str) -> str:
    return result.signals.set_index("accession").loc[name, "status"]


def on(result: Result, day: str, column: str) -> float:
    """A column of the daily table in dollars."""
    return float(result.daily.set_index("d").loc[pd.Timestamp(day), column]) * 128_000


# ---------------------------------------------------------------- dates

# acceptance in New York, report date, first day at the new price: b, R, entry, exit
DATES = {
    "before the open, Tuesday": (
        ("2012-07-24 07:00", "2012-07-24"),
        ("2012-07-23", "2012-07-24", "2012-07-25", "2012-08-22"),
    ),
    "in session": (
        ("2012-07-24 11:30", "2012-07-24"),
        ("2012-07-23", "2012-07-24", "2012-07-25", "2012-08-22"),
    ),
    "after the close": (
        ("2012-07-24 16:05", "2012-07-24"),
        ("2012-07-24", "2012-07-25", "2012-07-26", "2012-08-23"),
    ),
    "exact second of the close": (
        ("2012-07-24 16:00", "2012-07-24"),
        ("2012-07-23", "2012-07-25", "2012-07-26", "2012-08-23"),
    ),
    "half day 12:59": (
        ("2012-11-23 12:59", "2012-11-23"),
        ("2012-11-21", "2012-11-23", "2012-11-26", "2012-12-24"),
    ),
    "half day 13:05": (
        ("2012-11-23 13:05", "2012-11-23"),
        ("2012-11-23", "2012-11-26", "2012-11-27", "2012-12-26"),
    ),
    "Friday 16:30": (
        ("2012-07-27 16:30", "2012-07-27"),
        ("2012-07-27", "2012-07-30", "2012-07-31", "2012-08-28"),
    ),
    "holiday, 4 July": (
        ("2012-07-04 10:00", "2012-07-04"),
        ("2012-07-03", "2012-07-05", "2012-07-06", "2012-08-03"),
    ),
    "Saturday, reported Friday": (
        ("2012-07-28 10:00", "2012-07-27"),
        ("2012-07-27", "2012-07-30", "2012-07-31", "2012-08-28"),
    ),
    # reading 2: no session between report date and acceptance, so b is the close of Thursday
    "Good Friday, reported Thursday": (
        ("2012-04-06 08:00", "2012-04-05"),
        ("2012-04-05", "2012-04-09", "2012-04-10", "2012-05-08"),
    ),
    "reported Friday, accepted Monday": (
        ("2012-07-23 08:00", "2012-07-20"),
        ("2012-07-19", "2012-07-23", "2012-07-24", "2012-08-21"),
    ),
    "Christmas and New Year while held": (
        ("2012-12-12 16:05", "2012-12-12"),
        ("2012-12-12", "2012-12-13", "2012-12-14", "2013-01-15"),
    ),
    "two storm days without trading": (
        ("2012-10-01 16:30", "2012-10-01"),
        ("2012-10-01", "2012-10-02", "2012-10-03", "2012-11-02"),
    ),
    "20:30 UTC on Friday 9 March, winter time": (
        ("2012-03-09 15:30", "2012-03-09"),
        ("2012-03-08", "2012-03-09", "2012-03-12", "2012-04-10"),
    ),
    "20:30 UTC on Monday 12 March, summer time": (
        ("2012-03-12 16:30", "2012-03-12"),
        ("2012-03-12", "2012-03-13", "2012-03-14", "2012-04-12"),
    ),
    # R in the second quarter: the threshold is that of the first
    "last day of a quarter, after the close": (
        ("2012-03-30 16:30", "2012-03-30"),
        ("2012-03-30", "2012-04-02", "2012-04-03", "2012-05-02"),
    ),
}


Row = tuple[str, object, object]  # what, by hand, by the program


def date_cases() -> list[Row]:
    toy, names = year_2012(), {}
    for i, (name, ((moment, report), days)) in enumerate(DATES.items()):
        names[name] = toy.signal(100 + i, moment, report, 100.0, 125.0, days[1])
    names["unknown time"] = toy.signal(
        200, None, "2012-07-24", 100.0, 125.0, "2012-07-25", filed="2012-07-24"
    )
    result = toy.run()
    found, days = result.signals.set_index("accession"), calendar_of(toy.period).days
    rows: list[Row] = []
    for name, accession in names.items():
        # reading 5: R = first session after the filing date, entry the session after
        hand = DATES[name][1] if name in DATES else ("2012-07-24", "2012-07-25", "2012-07-26", "2012-08-23")
        trade, signal = trade_of(result, accession), found.loc[accession]
        got = [str(days[signal["b"]]), str(days[signal["R"]])]
        got += [str(trade["entry_day"])[:10], str(trade["exit_day"])[:10]]
        rows.append((name, hand, tuple(got)))
    return rows


def drop_cases() -> list[Row]:
    """Filings that may not become an event, each with a reaction of 25%."""
    toy = year_2012()
    stale = toy.signal(300, "2012-07-23 08:00", "2012-07-19", 100.0, 125.0, "2012-07-23")
    for sid, first in ((301, "2012-06-08"), (302, "2012-06-07")):  # 45 and 46 days before 23 July
        toy.signal(sid, "2012-07-23 08:00", "2012-07-23", 100.0, 125.0, "2012-07-23")
        toy.filing(sid, f"{first} 08:00", first, form="8-k/a")
    last = toy.signal(303, "2012-07-23 16:30", "2012-07-23", 100.0, 125.0, "2012-07-24")
    toy.end(303, "2012-07-23", "takeover")
    level = toy.signal(304, "2012-07-23 08:00", "2012-07-23", 100.0, 125.0, "2012-07-23", eps=(1.0, 1.0))
    under = toy.signal(305, "2012-07-23 08:00", "2012-07-23", 100.0, 118.00, "2012-07-23")
    above = toy.signal(306, "2012-07-23 08:00", "2012-07-23", 100.0, 118.02, "2012-07-23")
    dear = toy.signal(307, "2012-07-23 08:00", "2012-07-23", 1000.0, 1300.0, "2012-07-23")
    cheap = toy.signal(308, "2012-07-23 08:00", "2012-07-23", 4.99, 6.50, "2012-07-23")
    five = toy.signal(309, "2012-07-23 08:00", "2012-07-23", 5.00, 6.50, "2012-07-23")
    result = toy.run()
    threshold = float(result.signals.set_index("accession").loc[under, "threshold"])
    return [
        ("90th percentile of 0.1% to 20.0%", 0.1801, round(threshold, 12)),
        ("reported Thursday, accepted Monday", "stale_filing", status_of(result, stale)),
        ("amendment 45 days before", "filing_in_45_days_before", status_of(result, "T-301-2012-07-23")),
        ("amendment 46 days before", "traded", status_of(result, "T-302-2012-07-23")),
        ("b is the last day of the stock", "no_close_on_R", status_of(result, last)),
        ("earnings as last year", "earnings_not_up", status_of(result, level)),
        ("reaction of 18.00%", "ear_not_above_threshold", status_of(result, under)),
        ("reaction of 18.02%", "traded", status_of(result, above)),
        ("one share costs 1,300", "no_whole_share", status_of(result, dear)),
        ("4.99 at b", "price_below_5", status_of(result, cheap)),
        ("5.00 at b", "traded", status_of(result, five)),
    ]


def money_cases() -> list[Row]:
    """Entry at the open of 25 July 2012, planned exit at the open of 22 August."""
    toy = year_2012()
    filed = ("2012-07-24 07:00", "2012-07-24")

    def signal(sid: int, b_price: float, entry: float, home: str = "NYSE") -> str:
        name = toy.signal(sid, *filed, b_price, b_price * 1.25, filed[1], home=home)
        toy.level(sid, "2012-07-25", entry)
        return name

    # 25 shares at 50, 2 for 1 on 6 August, 50 shares sold at 27
    split = signal(400, 40.0, 50.0)
    toy.level(400, "2012-08-06", 25.0, adj=2.0)
    toy.one(400, "2012-08-22", open_=27.0)
    # 213 shares at 6, 1 for 10, 21.3 shares sold at 63
    reverse = signal(401, 5.0, 6.0)
    toy.level(401, "2012-08-06", 60.0, adj=0.1)
    toy.one(401, "2012-08-22", open_=63.0)
    # 32 shares at 40, no trade on 22 and 23 August, sold on the 24th at 30
    halt = signal(402, 32.0, 40.0)
    toy.level(402, "2012-08-21", 39.0)
    toy.silent(402, "2012-08-22", "2012-08-23")
    toy.level(402, "2012-08-24", 30.0)
    # 100 shares at 12.80, last close 2.00 on 8 August
    ends = {}
    for sid, home, reason in (
        (403, "NASDAQ", "bankruptcy"),
        (404, "NYSE", "cause"),
        (405, "AMEX", "unknown"),
        (406, "NASDAQ", "unknown"),
    ):
        ends[sid] = signal(sid, 10.0, 12.80, home)
        toy.level(sid, "2012-08-08", 2.0)
        toy.end(sid, "2012-08-08", reason)
    # 50 shares at 25.60, bought by another company at 33.10
    takeover = signal(407, 20.0, 25.60, "NASDAQ")
    toy.level(407, "2012-08-08", 33.10)
    toy.end(407, "2012-08-08", "takeover")
    # the last trade is on the day before the planned exit
    eve = signal(408, 20.0, 25.60)
    toy.level(408, "2012-08-21", 33.10)
    toy.end(408, "2012-08-21", "takeover")
    # the last trade is on the day of the planned exit: sold before anything is known
    same = signal(409, 20.0, 25.60)
    toy.one(409, "2012-08-22", open_=33.10, close=1.0)
    toy.end(409, "2012-08-22", "bankruptcy")
    # one share at 700, sold at 704
    single = signal(410, 600.0, 700.0)
    toy.one(410, "2012-08-22", open_=704.0)
    # bought at 25.60, no price in the last minutes of that day, taken over at once: 25.60 is the last price
    only = signal(411, 20.0, 25.60)
    toy.one(411, "2012-07-25", close=np.nan)
    toy.end(411, "2012-07-25", "takeover")
    result = toy.run()

    def net(name: str) -> tuple[str, float]:
        trade = trade_of(result, name)
        return str(trade["exit_day"])[:10], round(float(trade["net"]), 6)

    one = trade_of(result, single)
    parts = tuple(round(100 * float(one[c]), 5) for c in ("net_on_paid", "net_on_position"))
    bankrupt = trade_of(result, ends[403])
    return [
        ("2 for 1 split while held", ("2012-08-22", 95.362215), net(split)),
        ("1 for 10 while held", ("2012-08-22", 58.8844), net(reverse)),
        ("halt over the exit", ("2012-08-24", -324.266208), net(halt)),
        ("bankruptcy, Nasdaq", ("2012-08-09", -1193.737954), net(ends[403])),
        ("its commission is the 1% cap", 0.90, round(float(bankrupt["exit_commission"]), 9)),
        ("removal for cause, NYSE", ("2012-08-09", -1143.858984), net(ends[404])),
        ("no known reason, AMEX", ("2012-08-09", -1143.858984), net(ends[405])),
        ("no known reason, Nasdaq", ("2012-08-09", -1193.737954), net(ends[406])),
        ("takeover", ("2012-08-09", 370.020857), net(takeover)),
        ("takeover, last trade on the eve of the exit", ("2012-08-22", 370.020857), net(eve)),
        ("bankruptcy, last trade on the exit day", ("2012-08-22", 370.020857), net(same)),
        ("no close after the entry", ("2012-07-26", -4.596418), net(only)),
        ("one share at 700: gain on 700 and on 1,280, percent", (0.08304, 0.04541), parts),
    ]


def halt_benchmark_case() -> list[Row]:
    """A position of 1,248 that does not trade on 22 and 23 August still has its benchmark."""
    toy = year_2012()
    toy.signal(402, "2012-07-24 07:00", "2012-07-24", 32.0, 40.0, "2012-07-24")
    toy.level(402, "2012-08-21", 39.0)
    toy.silent(402, "2012-08-22", "2012-08-23")
    toy.level(402, "2012-08-24", 30.0)
    # SPY: +1% on the 22nd, -0.5% on the 23rd, +0.2% in the night to the 24th, then a fall that may not count
    toy.px[SPY][:2] = 1000.0
    toy.level(SPY, "2012-08-22", 1010.0)
    toy.level(SPY, "2012-08-23", 1004.95)
    toy.level(SPY, "2012-08-24", 900.0)
    toy.one(SPY, "2012-08-24", open_=1006.9599)
    result = toy.run()
    got = tuple(round(on(result, f"2012-08-{d}", "X_spy"), 4) for d in (22, 23, 24))
    return [("halt: SPY dollars of the three days", (12.48, -6.24, 2.496), got)]


def one_day_case() -> list[Row]:
    """22 August: A sold at the open (1,200 to 1,232), B bought (1,280 to 1,270), C held (1,300 to 1,330)."""
    toy = year_2012()
    a = toy.signal(500, "2012-07-24 07:00", "2012-07-24", 32.0, 40.0, "2012-07-24")
    toy.level(500, "2012-08-21", 37.5)
    toy.one(500, "2012-08-22", open_=38.5)
    b = toy.signal(501, "2012-08-21 07:00", "2012-08-21", 10.0, 12.8, "2012-08-21")
    toy.one(501, "2012-08-22", close=12.7)
    c = toy.signal(502, "2012-07-31 07:00", "2012-07-31", 20.0, 25.6, "2012-07-31")
    toy.level(502, "2012-08-21", 26.0)
    toy.level(502, "2012-08-22", 26.6)
    toy.px[SPY][:2] = 100.0
    toy.one(SPY, "2012-08-22", open_=101.0, close=100.5)
    result = toy.run()
    assert [status_of(result, n) for n in (a, b, c)] == ["traded"] * 3
    day = "2012-08-22"
    rf = float(result.daily.set_index("d").loc[pd.Timestamp(day), "rf"])
    return [
        ("one day: profit", 47.455985, round(on(result, day, "y"), 6)),
        ("one day: SPY dollars", 12.163366, round(on(result, day, "X_spy"), 6)),
        ("one day: money at work", 2500.0, round(on(result, day, "E"), 6)),
        ("bill yield 5.04%", 0.0002, round(rf, 12)),
    ]


def reaction_cases() -> list[Row]:
    """close(R) / close(b) without the split, minus 1% of SPY on that day."""
    toy = year_2012()
    toy.level(SPY, "2012-07-24", 151.5)
    names = []
    # 100 to 56 with 2 new shares for 1 old; 10 to 60 with 1 new for 5 old
    for sid, before, after, adj in ((800, 100.0, 56.0, 2.0), (801, 10.0, 60.0, 0.2)):
        names.append(toy.signal(sid, "2012-07-24 07:00", "2012-07-24", before, after, "2012-07-24"))
        toy.level(sid, "2012-07-24", after, adj=adj)
    result = toy.run()
    ear = result.signals.set_index("accession")["ear"]
    return [
        ("reaction with a 2 for 1 split on R", 0.11, round(float(ear[names[0]]), 12)),
        ("reaction with a 1 for 5 reverse split on R", 0.19, round(float(ear[names[1]]), 12)),
        ("shares after the reverse split", 21, int(trade_of(result, names[1])["shares"])),
    ]


def slot_cases() -> list[Row]:
    filed = ("2012-07-24 07:00", "2012-07-24")
    toy = year_2012()
    low = toy.signal(600, *filed, 100.0, 125.0, filed[1], accession="A")
    high = toy.signal(601, *filed, 100.0, 130.0, filed[1], accession="B")
    tie = toy.signal(602, *filed, 100.0, 130.0, filed[1], accession="C")
    # entry on 22 August, the day on which the winner is sold
    follow = toy.signal(603, "2012-08-21 07:00", "2012-08-21", 100.0, 125.0, "2012-08-21")
    eve = toy.signal(604, "2012-08-20 07:00", "2012-08-20", 100.0, 125.0, "2012-08-20")
    one = toy.run(slots=1)
    again = year_2012()
    first = again.signal(605, *filed, 100.0, 125.0, filed[1])
    again.level(605, "2012-09-10", 160.0)
    second = again.filing(605, "2012-09-10 07:00", "2012-09-10")  # 48 days later, entry on 11 September
    long, short = again.run(hold=40), again.run(hold=33)
    names = (low, high, tie, follow, eve)
    return [
        (
            "one slot: lower reaction, higher, equal but later number, entry at the exit, the day before",
            ("no_free_slot", "traded", "no_free_slot", "traded", "no_free_slot"),
            tuple(status_of(one, n) for n in names),
        ),
        ("same company while held", ("traded", "company_already_held"), _both(long, first, second)),
        ("same company, sold and bought at one open", ("traded", "traded"), _both(short, first, second)),
    ]


def _both(result: Result, *names: str) -> tuple[str, ...]:
    return tuple(status_of(result, n) for n in names)


def border_cases() -> list[Row]:
    """Discovery ends on 31 December 2014: an exit on that day counts, one session later does not."""
    toy = Toy("2014-05-01", "2014-10-01", "2014-12-31")
    toy.pool("2014-08-13")
    inside = toy.signal(700, "2014-12-01 07:00", "2014-12-01", 100.0, 125.0, "2014-12-01")
    outside = toy.signal(701, "2014-12-01 16:30", "2014-12-01", 100.0, 125.0, "2014-12-02")
    # halted from 30 December: 32 shares at 40, last price 45. No row in the table: it trades again in 2015
    halted = toy.signal(702, "2014-12-01 07:00", "2014-12-01", 32.0, 40.0, "2014-12-01")
    toy.level(702, "2014-12-29", 45.0)
    toy.silent(702, "2014-12-30")
    # bankrupt after its last trade on 30 December: booked on the last session, 32 shares at 31.50
    broke = toy.signal(705, "2014-12-01 07:00", "2014-12-01", 32.0, 40.0, "2014-12-01")
    toy.level(705, "2014-12-29", 45.0)
    toy.end(705, "2014-12-30", "bankruptcy")
    before = toy.signal(703, "2014-10-01 07:00", "2014-10-01", 100.0, 125.0, "2014-10-01")
    first = toy.signal(704, "2014-10-01 16:30", "2014-10-01", 100.0, 125.0, "2014-10-02")
    result = toy.run()
    trade, late, lost = (trade_of(result, name) for name in (inside, halted, broke))
    return [
        (
            "exit on the last session",
            ("2014-12-02", "2014-12-31"),
            (str(trade["entry_day"])[:10], str(trade["exit_day"])[:10]),
        ),
        ("exit after the last session", "planned_exit_after_the_period", status_of(result, outside)),
        # reading 11, with the costs of the main rule: fill type "open" (reading 17)
        (
            "halted at the end of the period",
            ("period_end", "2014-12-31", 155.243904),
            (late["exit_kind"], str(late["exit_day"])[:10], round(float(late["net"]), 6)),
        ),
        (
            "bankruptcy booked on the last session",
            ("bankruptcy", "2014-12-31", -276.315197),
            (lost["exit_kind"], str(lost["exit_day"])[:10], round(float(lost["net"]), 6)),
        ),
        ("b on the day before the period", "base_before_the_period", status_of(result, before)),
        ("b on its first day", "traded", status_of(result, first)),
    ]


def basket_case() -> list[Row]:
    """Four stocks from 31 August 2012. The third falls by 20%, never trades again and loses 30% more."""
    toy = Toy("2012-05-01", "2012-07-02", "2012-09-28")
    for sid in range(10, 14):
        toy.stock(sid, 100.0)
        toy.px[sid][2] = 20e6
    toy.stock(14, 100.0)
    toy.px[14][2] = 9.99e6  # too thin
    toy.stock(15, 100.0)
    toy.silent(15, "2012-08-31", "2012-08-31")  # no close on the day of the choice
    for sid in (14, 15):
        toy.level(sid, "2012-09-04", 300.0)
    for sid, closes in ((10, (105.0, 110.0, 110.0)), (11, (100.0, 98.0, 98.0)), (13, (100.0, 100.0, 105.0))):
        for day, before, close in zip(
            ("2012-09-04", "2012-09-05", "2012-09-06"), (100.0, *closes), closes, strict=False
        ):
            toy.level(sid, day, close)
            toy.one(sid, day, open_=before)
    toy.level(12, "2012-09-04", 80.0)
    toy.one(12, "2012-09-04", open_=100.0)
    toy.end(12, "2012-09-04", "cause")
    toy.filing(10, "2012-08-01 08:00", "2012-08-01")
    result = run(toy.inputs(), Settings())
    bench = result.market.benches["ew"]
    k = toy.at("2012-09-04")
    got = [bench.whole[k], bench.night[k + 1], bench.day[k + 1], bench.whole[k + 2]]
    month = np.prod(1 + bench.whole[k : len(toy.days)]) - 1
    return [
        (
            "basket: day 1, night 2 with the loss, day 2, day 3, month (percent)",
            (-3.75, -6.2338, 0.831, 1.3736, -7.75),
            tuple(round(100 * float(v), 4) for v in (*got, month)),
        )
    ]


def plain_cases() -> list[Row]:
    wealth = np.array([-1000.0, 3000.0, -5200.0])  # 128,000, 127,000, 130,000, 124,800
    small = commission(
        np.array([3200.0, 640.0, 256.0, 20.0]), np.array([1280.0, 1280.0, 1280.0, 80.0]), "fixed"
    )
    return [
        ("drawdown", 0.04, round(stats.drawdown(wealth, 128_000.0), 12)),
        (
            "commission of 3,200, 640, 256 shares for 1,280 and of 20 shares for 80",
            (12.80, 3.20, 1.28, 0.80),
            tuple(np.round(small, 9).tolist()),
        ),
    ]


CASES = (
    date_cases,
    drop_cases,
    money_cases,
    reaction_cases,
    halt_benchmark_case,
    one_day_case,
    slot_cases,
    border_cases,
    basket_case,
    plain_cases,
)


@pytest.mark.parametrize("group", CASES, ids=lambda f: f.__name__)
def test_cases_worked_out_by_hand(group):
    wrong = [row for row in group() if row[1] != row[2]]
    assert not wrong


def test_alpha_of_thirty_invented_days():
    """The regression of section 5 on y - E rf and X - E rf, against statsmodels."""
    t = np.arange(30)
    part, rf = 0.5 + 0.01 * t, 0.0002 + 0.00001 * np.sin(t)
    x = 0.0100 * np.sin(1.7 * t) + 0.0010
    y = 0.0004 + 0.9 * x + 0.0030 * np.cos(2.3 * t) + 0.0010 * np.sin(0.4 * t)
    daily = pd.DataFrame({"y": y + part * rf, "X_ew": x + part * rf, "E": part, "rf": rf})
    got = regressions(daily, ("ew",))["ew"]
    assert got["alpha_per_session"] == pytest.approx(0.00042836, abs=5e-9)
    for lag, hand in ((10, 1.568648), (21, 1.899103)):
        fit = sm.OLS(y, sm.add_constant(x)).fit(
            cov_type="HAC", cov_kwds={"maxlags": lag, "use_correction": False}
        )
        assert got[f"t_lag{lag}"] == pytest.approx(hand, abs=1e-6)
        assert got[f"t_lag{lag}"] == pytest.approx(fit.tvalues[0], rel=1e-9)


# ---------------------------------------------------------------- a second program


FEW = {"min_pool": 60}
PAIRS = {
    "H1": (Settings(**FEW), slow.Rule(**FEW)),
    "N1": (Settings(hold=10, **FEW), slow.Rule(hold=10, **FEW)),
    "N2": (Settings(hold=40, slots=200, **FEW), slow.Rule(hold=40, slots=200, **FEW)),
    "N3": (Settings(percentile=0.8, slots=200, **FEW), slow.Rule(percentile=0.8, slots=200, **FEW)),
    "N4": (Settings(fill="close", **FEW), slow.Rule(at_close=True, **FEW)),
    "one session later": (Settings(delay=1, **FEW), slow.Rule(delay=1, **FEW)),
    "4 slots": (Settings(slots=4, percentile=0.6, **FEW), slow.Rule(slots=4, percentile=0.6, **FEW)),
    "all large": (Settings(slots=900, percentile=0.05, **FEW), slow.Rule(slots=900, percentile=0.05, **FEW)),
    "all large, close": (
        Settings(slots=30, percentile=0.05, fill="close", **FEW),
        slow.Rule(slots=30, percentile=0.05, at_close=True, **FEW),
    ),
}


TABLE = {
    year: rows.sort_values("volume").to_dict("list")
    for year, rows in p4_spread_rows().query("model == 'main'").groupby("year")
}


def half_spread(price: float, day: dt.date, volume: float, fill: str) -> float:
    """max(base, half a cent / price) + surcharge, from the rows of the file, straight lines in logs."""
    rows = TABLE[day.year]
    k = min(max(bisect.bisect_right(rows["volume"], volume), 1), len(rows["volume"]) - 1)
    low, high = rows["volume"][k - 1], rows["volume"][k]
    part = min(max(math.log(volume / low) / math.log(high / low), 0.0), 1.0)
    base, extra = (rows[c][k - 1] ** (1 - part) * rows[c][k] ** part for c in ("base", fill))
    return max(base, 0.005 / price * 10_000) + extra


@pytest.fixture(scope="module")
def nasty():
    world = slow.nasty_world(8)
    # make the delist exchange explicit so this fixture is independent of the empty-exchange rule (D2)
    home = world.securities.set_index("sid")["exchange"]
    exchange = world.delist["exchange"].where(
        world.delist["exchange"].notna(), world.delist["sid"].map(home).fillna("NASDAQ")
    )
    return world.but(delist=world.delist.assign(exchange=exchange))


@pytest.fixture(scope="module")
def second(nasty):
    return slow.Slow(nasty, half_spread)


@pytest.mark.parametrize("name", PAIRS)
def test_second_program_gives_the_same_result(nasty, second, name):
    rule, slow_rule = PAIRS[name]
    ours, theirs = run(nasty.inputs(), rule), second.run(slow_rule)
    assert set(ours.signals.query("in_pool")["accession"]) == theirs.pool
    assert set(ours.found.query("status == 'signal'")["accession"]) == theirs.signals
    trades = ours.trades.set_index("accession")
    assert set(trades.index) == set(theirs.trades) and len(trades) > 25
    for column in ("e", "x", "shares", "net"):
        other = [theirs.trades[k][column] for k in trades.index]
        assert np.allclose(trades[column], other, atol=1e-9, rtol=0), column
    days = pd.DataFrame.from_dict(theirs.days, orient="index")
    assert [str(d) for d in days.index] == ours.daily["d"].astype("str").str[:10].tolist()
    for column in days:
        assert np.allclose(days[column], ours.daily[column], atol=1e-12, rtol=0), column
    # and the t value of the gate, by statsmodels, from the second program's own days
    got = regressions(ours.daily)
    for bench in ("spy", "ew"):
        bill = days["E"] * days["rf"]
        x = sm.add_constant((days[f"X_{bench}"] - bill).to_numpy())
        fit = sm.OLS((days["y"] - bill).to_numpy(), x).fit(
            cov_type="HAC", cov_kwds={"maxlags": 21, "use_correction": False}
        )
        assert got[bench]["t_lag21"] == pytest.approx(fit.tvalues[0], rel=1e-8)
    if name == "all large":
        assert set(trades["exit_kind"]) >= {
            "planned",
            "late",
            "period_end",
            "takeover",
            "bankruptcy",
            "cause",
        }


@pytest.mark.parametrize("name", ["H1", "N4", "all large"])
def test_headline_figures_from_the_second_program(nasty, second, name):
    """What the gates read, from the trades and days of the second program with plain formulas."""
    rule, slow_rule = PAIRS[name]
    figures, theirs = describe(run(nasty.inputs(), rule), draws=0), second.run(slow_rule)
    capital = 1280 * rule.slots
    days = pd.DataFrame.from_dict(theirs.days, orient="index")
    dollars = [float(v) * capital for v in days["y"]]
    trades = list(theirs.trades.values())
    assert figures["trades"] == len(trades)
    assert figures["net_profit_usd"] == pytest.approx(sum(t["net"] for t in trades), abs=1e-6)
    assert figures["net_profit_usd"] == pytest.approx(sum(dollars), abs=1e-6)
    gain = [t["net"] / 1280 for t in trades]
    assert figures["net_gain_per_trade_on_1280"]["mean"] == pytest.approx(statistics.mean(gain))
    paid = [t["net"] / (t["shares"] * t["ticks"] / 10_000) for t in trades]
    assert figures["net_gain_per_trade_on_paid"]["mean"] == pytest.approx(statistics.mean(paid))
    extra = (days["y"] - days["E"] * days["rf"]).tolist()
    sharpe = statistics.mean(extra) / statistics.stdev(extra) * math.sqrt(252)
    assert figures["sharpe"] == pytest.approx(sharpe)
    month, peak, wealth, worst = {}, float(capital), float(capital), 0.0
    for day, value in zip(days.index, dollars, strict=True):
        month[day.year, day.month] = month.get((day.year, day.month), 0.0) + value
        wealth += value
        peak = max(peak, wealth)
        worst = max(worst, 1 - wealth / peak)
    won, lost = (sum(v for v in month.values() if v * sign > 0) for sign in (1, -1))
    assert figures["monthly_profit_factor"] == pytest.approx(-won / lost)
    assert figures["drawdown"] == pytest.approx(worst)


def test_unknown_endings_without_loss_are_takeovers(nasty):
    """Reading 10, the second line of alpha: in the trades and in the basket."""
    rule = replace(PAIRS["all large"][0], unknown_loss=False)
    paid = nasty.but(delist=nasty.delist.replace({"reason": {"unknown": "takeover"}}))
    one, two = run(nasty.inputs(), rule), run(paid.inputs(), replace(rule, unknown_loss=True))
    assert (one.trades["net"] == two.trades["net"]).all()
    pd.testing.assert_frame_equal(one.daily, two.daily)
    assert not one.daily["X_ew"].equals(run(nasty.inputs(), PAIRS["all large"][0]).daily["X_ew"])


def test_only_ratios_of_the_split_factor_count(nasty):
    """A factor counted from another day (one normed to today would know later splits) changes nothing."""
    factor = 1 + nasty.bars["sid"] % 17 / 3
    other = nasty.but(bars=nasty.bars.assign(adj=nasty.bars["adj"] * factor))
    one, two = (run(w.inputs(), PAIRS["all large"][0]) for w in (nasty, other))
    pd.testing.assert_frame_equal(one.daily, two.daily, rtol=1e-9)
    assert one.trades["accession"].tolist() == two.trades["accession"].tolist()
    assert (one.trades["shares"] == two.trades["shares"]).all()


# ---------------------------------------------------------------- the future


def other_future(world: fake.World, day: pd.Timestamp, seed: int) -> fake.World:
    """The same past up to the close of `day`, then other prices, splits, halts, ends, filings and yields."""
    rng = np.random.default_rng(seed)
    bars, late = world.bars.copy(), (world.bars["d"] > day).to_numpy()
    stock = (bars["sid"] != slow.SPY_SID).to_numpy()
    for name in ("open", "close", "dv"):
        bars.loc[late, name] = (bars.loc[late, name] * rng.uniform(0.2, 5, late.sum())).round(4)
    bars.loc[late & stock, "adj"] *= rng.choice([0.1, 1.0, 3.0], (late & stock).sum())
    bars.loc[late & stock & (rng.random(len(bars)) < 0.1), "open"] = np.nan
    # Reading 9 books the end of a series right after its last trade, however late one hears of it. So only
    # stocks that trade on the day itself may die: a silent one would change the past by definition.
    alive = np.unique(bars["sid"][stock & (bars["d"] == day).to_numpy()])
    dead = rng.permutation(alive)[: len(alive) // 3]
    bars = bars[
        ~(late & bars["sid"].isin(dead).to_numpy()) & ~(late & stock & (rng.random(len(bars)) < 0.05))
    ]
    known = world.delist[world.delist["last_day"] <= day]
    seen = bars.groupby("sid")["d"].max()
    ends = [(s, seen[s], "bankruptcy", "NASDAQ") for s in dead if s not in set(known["sid"])]
    # everything public by the close of the day stays; the rest is another filing with other earnings
    new = (world.events["accepted"].fillna(world.events["filed"] + pd.Timedelta("29h"))) > day + pd.Timedelta(
        "21h"
    )
    events = world.events[~new | (rng.random(len(new)) < 0.6)]
    eps = world.eps.copy()
    changed = eps["accession"].isin(world.events[new]["accession"])
    eps.loc[changed, "eps"] = eps.loc[changed, "eps_year_ago"] + rng.choice([-1.0, 1.0], changed.sum())
    yields = world.yields.where(world.yields.index <= day, 9.0)
    return world.but(
        bars=bars,
        events=events,
        eps=eps,
        delist=pd.concat([known, fake.delist_table(ends)], ignore_index=True),
        yields=yields,
    )


KNOWN = ["accession", "b", "R", "e", "ear", "dollar_volume", "threshold", "eps", "eps_year_ago", "in_pool"]
FUTURE_DAYS = (
    "2011-01-31",
    "2011-04-01",
    "2011-07-29",
    "2011-11-25",
    "2012-02-10",
    "2012-06-15",
    "2012-09-28",
)


@pytest.mark.parametrize("day", FUTURE_DAYS)
def test_nothing_before_a_day_knows_what_comes_after(nasty, day):
    """Signals, choice under four slots, basket, money at work and profit up to a close, in two futures."""
    cut, rule = pd.Timestamp(day), Settings(slots=4, percentile=0.5, min_pool=60)
    one = run(nasty.inputs(), rule)
    k = int(np.searchsorted(np.sort(nasty.bars["d"].unique()), cut.to_datetime64()))
    for seed in (1, 2):
        two = run(other_future(nasty, cut, seed).inputs(), rule)
        assert not two.trades["net"].sum() == pytest.approx(one.trades["net"].sum())  # it is another future
        past = [r.found[r.found["R"] <= k].reset_index(drop=True) for r in (one, two)]
        assert len(past[0]) > 150
        pd.testing.assert_frame_equal(past[0][KNOWN], past[1][KNOWN], check_exact=True)
        wanted = [p["status"].tolist() for p in past]
        assert wanted[0] == wanted[1] and "signal" in wanted[0]
        # who was bought by the open of this day, also with all slots in use
        bought = [
            r.trades[r.trades["e"] <= k][["accession", "e", "shares", "entry_total"]] for r in (one, two)
        ]
        pd.testing.assert_frame_equal(*(b.reset_index(drop=True) for b in bought), check_exact=True)
        sold = [r.trades[r.trades["x"] <= k][["accession", "x", "net", "bench_ew"]] for r in (one, two)]
        pd.testing.assert_frame_equal(*(s.reset_index(drop=True) for s in sold), rtol=1e-12)
        for part in ("night", "day"):
            a, b = (getattr(r.market.benches["ew"], part)[: k + 1] for r in (one, two))
            assert np.array_equal(a, b, equal_nan=True)
        days = [r.daily[r.daily["d"] <= cut].drop(columns="net_of_entries") for r in (one, two)]
        pd.testing.assert_frame_equal(*days, rtol=1e-12)
        assert len(days[0]) > 5


# ---------------------------------------------------------------- files


@pytest.fixture(scope="module")
def folders(tmp_path_factory):
    """The same made-up study twice. In the second folder every file also holds rows from after 2014."""
    plan = fake.Plan(seed=5, limit="2014-12-31", stocks=230, drift=0.02, splits=20)
    world = fake.make_world(plan)
    clean, poisoned = (tmp_path_factory.mktemp(n) / "data" for n in ("clean", "poisoned"))
    fake.write_frozen(world, clean)
    fake.write_frozen(world, poisoned)
    poison(poisoned)
    return clean, poisoned


def poison(folder: Path) -> None:
    """Rows of 2015 to 2020 that would change results at once if anything looked at them."""
    later = pd.date_range("2015-01-02", "2015-03-31", freq="B")

    def add(name: str, make) -> None:
        old = pd.read_parquet(folder / name)
        pd.concat([old, make(old)], ignore_index=True).to_parquet(folder / name, index=False)

    def bars(old: pd.DataFrame) -> pd.DataFrame:
        last = old[old["d"] == old["d"].max()]
        parts = [last.assign(d=d.date(), open_ok=9999.0, close_ok=9999.0, dv=1e12, adj=50.0) for d in later]
        return pd.concat(parts)

    def events(old: pd.DataFrame) -> pd.DataFrame:
        new = old.tail(40).assign(report_date=pd.Timestamp("2015-01-05"), event_id=range(10**6, 10**6 + 40))
        new = new.assign(accession=[f"P-{i}" for i in range(40)], acceptance=pd.Timestamp("2015-01-05 13:00"))
        # half of them carry a filing date of 2014
        return new.assign(
            filing_date=[pd.Timestamp(d) for d in ("2014-12-31", "2015-01-05") for _ in range(20)]
        )

    ends = pd.DataFrame({"sid": range(100, 330), "last_day": pd.Timestamp("2015-01-02")})
    add("bars_2014.parquet", bars)
    (folder / "bars_2015.parquet").write_bytes(b"never to be opened")
    add("events.parquet", events)
    add("eps.parquet", lambda old: old.tail(40).assign(accession=[f"P-{i}" for i in range(40)], eps=99.0))
    add("delist.parquet", lambda old: ends.assign(reason="bankruptcy", exchange="NASDAQ"))
    spread = pd.read_csv(folder / "spread.csv")
    spread.loc[spread["year"] > 2014, ["base_bps", "surcharge_open_bps"]] = 5000.0
    spread.to_csv(folder / "spread.csv", index=False)
    for name, more in (("irx.json", 99.0), ("spy.json", 77.0)):
        chart = json.loads((folder / name).read_text(encoding="utf-8"))
        result = chart["chart"]["result"][0]
        stamps = [int(d.timestamp()) + 15 * 3600 for d in later]
        if name == "irx.json":
            result["timestamp"] += stamps
            result["indicators"]["quote"][0]["close"] += [more] * len(stamps)
        else:
            result["events"]["dividends"] |= {str(s): {"amount": more, "date": s} for s in stamps}
        (folder / name).write_text(json.dumps(chart), encoding="utf-8")
    factors = pd.read_parquet(folder / "factors.parquet")
    row = pd.DataFrame(1.0, index=later.rename(factors.index.name), columns=factors.columns)
    pd.concat([factors, row]).to_parquet(folder / "factors.parquet")
    fake.write_sums(folder)


def test_no_loader_shows_a_row_after_the_period(folders):
    clean, poisoned = (load(f, "discovery") for f in folders)
    for name in ("events", "eps", "securities", "delist"):
        pd.testing.assert_frame_equal(getattr(clean, name), getattr(poisoned, name))
    for name in ("sids", "session", "open", "close", "dv", "adj", "row", "last"):
        one, two = getattr(clean.panel, name), getattr(poisoned.panel, name)
        assert np.array_equal(one, two), name
    assert np.array_equal(clean.rf, poisoned.rf)
    one, two = (
        [
            load_factors(f / "factors.parquet", clean.period),
            load_dividends(f / "spy.json", clean.period).to_frame(),
        ]
        for f in folders
    )
    for a, b in zip(one, two, strict=True):
        pd.testing.assert_frame_equal(a, b, check_freq=False, check_index_type=False)


def test_a_price_row_without_a_symbol_is_not_lost(folders, tmp_path):
    """Series are found by sid. SQL drops a row whose symbol is NULL from `symbol not in (...)`."""
    clean = folders[0]
    whole = load(clean, "discovery").panel
    for file in clean.iterdir():
        shutil.copy(file, tmp_path)
    path = tmp_path / "bars_2010.parquet"
    bars = pd.read_parquet(path)
    bars["symbol"] = bars["symbol"].astype("object").where(bars["sid"] != 150, None)
    bars.to_parquet(path, index=False)
    assert np.array_equal(load(tmp_path, "discovery").panel.row, whole.row)
