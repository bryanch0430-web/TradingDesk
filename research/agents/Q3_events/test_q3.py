"""Synthetic tests of the checker's own rules. No market data is read."""

from datetime import date, datetime

import pandas as pd
import pytest

import own_events
import slow
from common import connect, session_table
from names import alike

D = date


@pytest.mark.parametrize(
    ("utc", "report", "base", "reaction", "entry", "distance"),
    [
        # winter, Tuesday 2019-02-05 07:00 New York, before the open
        (datetime(2019, 2, 5, 12), D(2019, 2, 5), D(2019, 2, 4), D(2019, 2, 5), D(2019, 2, 6), 0),
        # same day 16:00:01 and exactly 16:00:00: the close is not strictly after, nor strictly before
        (datetime(2019, 2, 5, 21, 0, 1), D(2019, 2, 5), D(2019, 2, 5), D(2019, 2, 6), D(2019, 2, 7), 0),
        (datetime(2019, 2, 5, 21), D(2019, 2, 5), D(2019, 2, 4), D(2019, 2, 6), D(2019, 2, 7), 0),
        (datetime(2019, 2, 5, 20, 59, 59), D(2019, 2, 5), D(2019, 2, 4), D(2019, 2, 5), D(2019, 2, 6), 0),
        # summer time: 20:00:01 UTC is one second after the close
        (datetime(2019, 7, 23, 20, 0, 1), D(2019, 7, 23), D(2019, 7, 23), D(2019, 7, 24), D(2019, 7, 25), 0),
        # half day 2019-07-03, 13:30 New York, before Independence Day
        (datetime(2019, 7, 3, 17, 30), D(2019, 7, 3), D(2019, 7, 3), D(2019, 7, 5), D(2019, 7, 8), 0),
        # Friday evening
        (datetime(2019, 2, 8, 23), D(2019, 2, 8), D(2019, 2, 8), D(2019, 2, 11), D(2019, 2, 12), 0),
        # one session late: the base is the close before the report date
        (datetime(2019, 2, 6, 12), D(2019, 2, 5), D(2019, 2, 4), D(2019, 2, 6), D(2019, 2, 7), 1),
        # report date after acceptance counts as distance 0
        (datetime(2019, 2, 5, 23), D(2019, 2, 6), D(2019, 2, 5), D(2019, 2, 6), D(2019, 2, 7), 0),
        # Hurricane Sandy: reported Monday, accepted Tuesday, both without a session
        (datetime(2012, 10, 30, 14), D(2012, 10, 29), D(2012, 10, 26), D(2012, 10, 31), D(2012, 11, 1), 0),
    ],
)
def test_both_derivations(
    utc: datetime, report: date, base: date, reaction: date, entry: date, distance: int
) -> None:
    got = slow.work_out(utc, report)
    assert (got["b"], got["r"], got["entry"], got["distance"]) == (base, reaction, entry, distance)
    ses = session_table("2010-01-04")
    ev = pd.DataFrame({"cik": [1], "accession": ["a"], "used": [utc], "report": [report]})
    row = own_events.dates(connect(), ev, ses, "used").iloc[0]
    day = ses.set_index("n")["day"].dt.date
    assert (day[row["base_n"]], day[row["rn"]], day[row["entry_n"]]) == (base, reaction, entry)
    assert row["distance"] == distance


def test_clock_changes() -> None:
    assert [slow.utc_offset(D(2006, 4, 1)), slow.utc_offset(D(2006, 4, 2))] == [5, 4]
    assert [slow.utc_offset(D(2006, 10, 28)), slow.utc_offset(D(2006, 10, 29))] == [4, 5]
    assert [slow.utc_offset(D(2007, 3, 10)), slow.utc_offset(D(2007, 3, 11))] == [5, 4]
    assert [slow.utc_offset(D(2007, 11, 3)), slow.utc_offset(D(2007, 11, 4))] == [4, 5]


def test_holidays() -> None:
    assert not slow.is_session(D(2018, 3, 30))  # Good Friday
    assert slow.is_session(D(2010, 12, 31))  # New Year 2011 on a Saturday is not made up
    assert not slow.is_session(D(2012, 10, 29))
    assert slow.half_day(D(2013, 11, 29)) and not slow.half_day(D(2015, 7, 3))


def test_amendment_counts_for_the_45_days() -> None:
    ny = pd.to_datetime(["2015-01-05 08:00", "2015-03-10 08:00", "2015-04-24 08:00", "2015-04-25 08:00"])
    ev = pd.DataFrame({"cik": 7, "accession": list("abcd"), "form": ["8-K", "8-K/A", "8-K", "8-K"], "ny": ny})
    ev["t"] = ev["ny"]
    both = own_events.first_news(ev, ("8-K", "8-K/A"))
    only = own_events.first_news(ev, ("8-K",))
    assert pd.isna(both[0]) and both[2] == 45 and both[3] == 1
    assert only[2] == 109 and pd.isna(only[1])


def test_names() -> None:
    assert alike("QWEST COMMUNICATIONS INTERNATIONAL INC", "Qwest Corp") == 1.0
    assert alike("FIRST CENTURY BANCORP", "INCO LTD") == 0.0
    assert alike("US AIRWAYS GROUP INC", "LUMINA COPPER CORP") == 0.0
