"""Overnight (close to open) and day (open to close) returns of SPY and of the equal-weight basket EW."""

from dataclasses import dataclass

import numpy as np

from pead.loaders import Inputs
from pead.market import TICKS, DataError, Endings, Floats, Ints, volume_rule
from pead.settings import Settings


@dataclass(frozen=True, eq=False)
class Benchmark:
    """One value per session with data, NaN where the benchmark does not exist yet."""

    night: Floats
    day: Floats

    @property
    def whole(self) -> Floats:
        """Close to close."""
        return (1 + self.night) * (1 + self.day) - 1


def spy(data: Inputs, paid_out: Floats | None = None) -> Benchmark:
    """`paid_out`: dollars a share that go ex on each session; they belong to the night before."""
    panel = data.panel
    when = np.arange(panel.length)
    sec = np.full(panel.length, panel.spy)
    open_, close = panel.comparable("open", sec, when), panel.comparable("close", sec, when)
    if np.isnan(open_).any() or np.isnan(close).any():
        raise DataError("SPY needs an open and a close on every session")
    night = np.full(panel.length, np.nan)
    extra = np.zeros(panel.length) if paid_out is None else paid_out
    night[1:] = (open_ + extra)[1:] / close[:-1] - 1
    return Benchmark(night, close / open_ - 1)


def month_ends(data: Inputs) -> Ints:
    """Sessions that are the last of their calendar month (the calendar reaches past the limit)."""
    month = data.sessions.days.astype("datetime64[M]")
    return np.flatnonzero(month[: data.panel.length] != month[1 : data.panel.length + 1])


def basket_members(data: Inputs, session: int, rule: Settings) -> tuple[Ints, Floats]:
    """All listed common stocks that pass the price and volume rule at this close (reading 13), and their
    median dollar volume."""
    panel, table = data.panel, data.securities
    listed = table[table["is_common"] & table["exchange"].notna()]["sid"]
    sec = np.unique(panel.locate(listed))
    sec = sec[sec >= 0]
    close = panel.ticks("close", sec, np.full(len(sec), session))
    sec = sec[close >= round(rule.min_price * TICKS)]
    median, traded = volume_rule(panel, sec, np.full(len(sec), session), rule.window)
    good = (median >= rule.min_dollar_volume) & (traded >= rule.min_traded)
    return sec[good], median[good]


def baskets(data: Inputs, rule: Settings) -> dict[int, tuple[Ints, Floats]]:
    """Members and their dollar volume by the session at whose close they are bought: every month end."""
    ends = month_ends(data)
    return {int(t): basket_members(data, int(t), rule) for t in ends[ends >= rule.window - 1]}


def equal_weight(data: Inputs, end: Endings, members: dict[int, tuple[Ints, Floats]]) -> Benchmark:
    """Bought in equal dollars at the last close of a month, held to the last close of the next one.

    Weights drift. A stock without a price keeps its last one, at the open as at the close. A delisted stock
    turns into cash at the open after its last trade and stays cash until the month ends. No costs.
    """
    panel = data.panel
    night, day = np.full(panel.length, np.nan), np.full(panel.length, np.nan)
    for start, stop in months(data, members):
        sec = members[start][0]
        if len(sec) == 0:
            continue
        at_open, at_close = (part.mean(axis=0) for part in values(data, end, sec, start, stop))
        night[start + 1 : stop + 1] = at_open / at_close[:-1] - 1
        day[start + 1 : stop + 1] = at_close[1:] / at_open - 1
    return Benchmark(night, day)


def months(data: Inputs, members: dict[int, tuple[Ints, Floats]]) -> list[tuple[int, int]]:
    """First and last close of every basket."""
    ends = [*members, data.panel.length - 1]
    return [(a, b) for a, b in zip(ends[:-1], ends[1:], strict=True) if b > a]


def values(data: Inputs, end: Endings, sec: Ints, start: int, stop: int) -> tuple[Floats, Floats]:
    """Value of one dollar put into each stock: at every open after `start`, and at every close from it."""
    panel = data.panel
    when = np.arange(start, stop + 1)[None, :]
    who = sec[:, None]
    mark = panel.mark(who, when)
    left = np.where(when >= end.session[who], end.left[who], 1.0)
    close = mark * left
    open_ = panel.comparable("open", who, when[:, 1:])
    open_ = np.where(np.isnan(open_), mark[:, :-1] * left[:, 1:], open_)
    first = mark[:, :1]
    return open_ / first, close / first
