"""NYSE sessions with exact opening and closing times in UTC (half days and daylight saving included)."""
from dataclasses import dataclass

import exchange_calendars as xc
import numpy as np


@dataclass(frozen=True)
class Sessions:
    day: np.ndarray        # datetime64[D], sorted
    open_ns: np.ndarray    # int64, UTC
    close_ns: np.ndarray   # int64, UTC

    def __len__(self) -> int:
        return len(self.day)

    def exact(self, days: np.ndarray) -> np.ndarray:
        """Index of the session on that date, or -1."""
        days = np.asarray(days, 'datetime64[D]')
        i = np.searchsorted(self.day, days)
        hit = (i < len(self.day)) & (self.day[np.minimum(i, len(self.day) - 1)] == days)
        return np.where(hit, i, -1)

    def last_on_or_before(self, days: np.ndarray) -> np.ndarray:
        return np.searchsorted(self.day, np.asarray(days, 'datetime64[D]'), 'right') - 1

    def last_before(self, days: np.ndarray) -> np.ndarray:
        return np.searchsorted(self.day, np.asarray(days, 'datetime64[D]'), 'left') - 1

    def first_on_or_after(self, day: np.datetime64) -> int:
        return int(np.searchsorted(self.day, day, 'left'))

    @property
    def quarter(self) -> np.ndarray:
        """Running number of the calendar quarter."""
        m = self.day.astype('datetime64[M]').astype(np.int64)
        return m // 3

    @property
    def month(self) -> np.ndarray:
        return self.day.astype('datetime64[M]').astype(np.int64)

    def month_ends(self, first: int, last: int) -> np.ndarray:
        """Last session of each calendar month, between two session numbers."""
        m = self.month
        end = np.flatnonzero(np.r_[m[1:] != m[:-1], True])
        return end[(end >= first) & (end <= last)]


def nyse(first: str = '2003-06-02', last: str = '2020-12-31') -> Sessions:
    s = xc.get_calendar('XNYS', start=first, end=last).schedule
    ns = [s[c].astype('datetime64[ns, UTC]').astype('int64').to_numpy() for c in ('open', 'close')]
    return Sessions(s.index.to_numpy().astype('datetime64[D]'), ns[0], ns[1])
