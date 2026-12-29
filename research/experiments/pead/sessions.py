"""NYSE sessions with their closing times in UTC, and the sessions b and R of a filing."""

from dataclasses import dataclass
from functools import lru_cache

import exchange_calendars
import numpy as np
import pandas as pd
from numpy.typing import NDArray

from pead.settings import ONE_DAY, Period

NEW_YORK = "America/New_York"
Days = NDArray[np.datetime64]
Ints = NDArray[np.int64]


@dataclass(frozen=True, eq=False)
class Sessions:
    days: Days  # datetime64[D]
    close_utc: Days  # datetime64[ns]: 21:00 or 20:00, earlier on half days

    def first_after(self, day: Days) -> Ints:
        """Number of the first session later than the day."""
        return np.searchsorted(self.days, np.asarray(day, "datetime64[D]"), side="right")

    def last_before(self, day: Days) -> Ints:
        return np.searchsorted(self.days, np.asarray(day, "datetime64[D]"), side="left") - 1


@lru_cache(maxsize=4)
def nyse(first: np.datetime64, last: np.datetime64) -> Sessions:
    """Sessions from first to last, both included. A calendar holds no prices, so it may pass the limit."""
    cal = exchange_calendars.get_calendar("XNYS", start=str(first), end=str(last))
    closes = cal.closes
    return Sessions(
        closes.index.to_numpy().astype("datetime64[D]"),
        closes.dt.tz_convert("UTC").dt.tz_localize(None).to_numpy().astype("datetime64[ns]"),
    )


def calendar_of(period: Period) -> Sessions:
    """Sessions from the first loaded day to one year past the limit."""
    return nyse(period.load_from, period.limit + 366 * ONE_DAY)


def public_day(accepted: Days, filed: Days) -> Days:
    """Calendar day in New York of the acceptance, or the filing date if the time is missing."""
    ny = pd.DatetimeIndex(accepted).tz_localize("UTC").tz_convert(NEW_YORK).tz_localize(None)
    return np.where(
        np.isnat(accepted), np.asarray(filed, "datetime64[D]"), ny.to_numpy().astype("datetime64[D]")
    )


def base_and_reaction(ses: Sessions, accepted: Days, filed: Days, report: Days) -> tuple[Ints, Ints, Ints]:
    """b, R and the number of sessions from the report date to the acceptance (readings 2, 3 and 5).

    A missing acceptance time counts as "after the close of the filing date". Rows without a report date get
    distance -1. b is -1 if it lies before the first session.
    """
    accepted, filed = np.asarray(accepted, "datetime64[ns]"), np.asarray(filed, "datetime64[D]")
    report = np.asarray(report, "datetime64[D]")
    unknown, day = np.isnat(accepted), public_day(accepted, filed)
    after = ses.first_after(filed)
    reaction = np.where(unknown, after, np.searchsorted(ses.close_utc, accepted, side="right"))
    before_acceptance = np.where(unknown, after, np.searchsorted(ses.close_utc, accepted, side="left")) - 1
    distance = np.maximum(ses.first_after(day) - ses.first_after(report), 0)
    distance = np.where(np.isnat(report), -1, distance)
    base = np.where(distance == 1, ses.last_before(report), before_acceptance)
    return base.astype(np.int64), reaction.astype(np.int64), distance.astype(np.int64)
