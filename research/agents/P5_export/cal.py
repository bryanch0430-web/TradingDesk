"""New York session calendar 2003-06..2021-01 as plain arrays. Dates only, no prices.

A session is an index into DAYS. OPEN and CLOSE are minutes after midnight, New York time (570 = 09:30,
960 = 16:00, 780 = 13:00 on half days). January 2021 exists only to say "in the closed holdout".
"""

import functools

import exchange_calendars as xc
import numpy as np
import pandas as pd

NY = 'America/New_York'
FIRST, LAST = '2003-06-02', '2021-01-29'
HOLDOUT = np.datetime64('2021-01-01')


@functools.cache
def sessions() -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(dates, open minute, close minute) of every NYSE session between FIRST and LAST."""
    c = xc.get_calendar('XNYS', start=FIRST, end=LAST)
    s = c.schedule.loc[FIRST:LAST]

    def minute(t: pd.Series) -> np.ndarray:
        x = t.dt.tz_convert(NY)
        return (x.dt.hour * 60 + x.dt.minute).to_numpy(int)

    return s.index.to_numpy('datetime64[D]'), minute(s['open']), minute(s['close'])


def days() -> np.ndarray:
    return sessions()[0]


def first_on_or_after(d: np.ndarray) -> np.ndarray:
    """Index of the first session on or after each calendar date."""
    return np.searchsorted(days(), d.astype('datetime64[D]'), side='left')


def last_before(d: np.ndarray) -> np.ndarray:
    """Index of the last session strictly before each calendar date."""
    return first_on_or_after(d) - 1


def sessions_between(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Number of sessions s with a < s <= b (negative when b is before a)."""
    x = days()
    return np.searchsorted(x, b.astype('datetime64[D]'), 'right') - np.searchsorted(
        x, a.astype('datetime64[D]'), 'right'
    )


def to_date(i: np.ndarray) -> np.ndarray:
    return days()[i]
