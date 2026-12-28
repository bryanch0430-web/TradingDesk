"""Event dates: before the open, after the close, in session, unknown, half days, holidays, summer time."""
import numpy as np
import pandas as pd
import pytest
from helpers import SESS

from replica.events import date_events


def dates(accepted: str | None, report: str, filed: str | None = None) -> tuple[str, str, int]:
    known = accepted is not None
    ns = pd.Timestamp(accepted, tz='America/New_York').as_unit('ns').value if known else 0
    day = np.array([filed or accepted[:10]], 'datetime64[D]')
    r = date_events(np.array([known]), np.array([ns]), day, np.array([report], 'datetime64[D]'), SESS)
    return str(SESS.day[r['b'][0]]), str(SESS.day[r['R'][0]]), int(r['k'][0])


@pytest.mark.parametrize(('accepted', 'report', 'b', 'reaction', 'k'), [
    ('2010-07-21 07:00', '2010-07-21', '2010-07-20', '2010-07-21', 0),      # before the open
    ('2010-07-21 16:05', '2010-07-21', '2010-07-21', '2010-07-22', 0),      # after the close
    ('2010-07-21 11:30', '2010-07-21', '2010-07-20', '2010-07-21', 0),      # in session
    ('2010-07-21 15:59:59', '2010-07-21', '2010-07-20', '2010-07-21', 0),
    ('2010-07-21 16:00:00', '2010-07-21', '2010-07-20', '2010-07-22', 0),   # exactly at the close
    ('2010-07-21 21:45', '2010-07-21', '2010-07-21', '2010-07-22', 0),      # late evening
    ('2010-07-22 07:00', '2010-07-21', '2010-07-20', '2010-07-22', 1),      # news the day before
    ('2010-07-22 17:00', '2010-07-21', '2010-07-20', '2010-07-23', 1),
    ('2010-07-23 07:00', '2010-07-21', '2010-07-22', '2010-07-23', 2),      # stale, dropped later
    ('2010-07-26 07:00', '2010-07-23', '2010-07-22', '2010-07-26', 1),      # Friday to Monday is one session
    ('2010-07-26 07:00', '2010-07-24', '2010-07-23', '2010-07-26', 1),      # news on a Saturday
    ('2010-07-24 10:00', '2010-07-23', '2010-07-23', '2010-07-26', 0),      # accepted on a Saturday
    ('2010-11-26 12:59', '2010-11-26', '2010-11-24', '2010-11-26', 0),      # half day, still open
    ('2010-11-26 13:30', '2010-11-26', '2010-11-26', '2010-11-29', 0),      # half day, closed at 13:00
    ('2010-11-25 09:00', '2010-11-25', '2010-11-24', '2010-11-26', 0),      # Thanksgiving
    ('2012-10-29 08:00', '2012-10-26', '2012-10-26', '2012-10-31', 0),      # storm closure of two days
    ('2010-03-12 16:01', '2010-03-12', '2010-03-12', '2010-03-15', 0),      # winter time, close = 21:00 UTC
    ('2010-03-15 15:59', '2010-03-15', '2010-03-12', '2010-03-15', 0),      # summer time, close = 20:00 UTC
    ('2010-03-15 16:01', '2010-03-15', '2010-03-15', '2010-03-16', 0),
    ('2010-07-21 07:00', '2010-07-30', '2010-07-20', '2010-07-21', 0),      # report date after acceptance
])
def test_known_times(accepted: str, report: str, b: str, reaction: str, k: int) -> None:
    assert dates(accepted, report) == (b, reaction, k)


@pytest.mark.parametrize(('filed', 'report', 'b', 'reaction', 'k'), [
    ('2010-07-21', '2010-07-21', '2010-07-21', '2010-07-22', 0),
    ('2010-07-21', '2010-07-20', '2010-07-19', '2010-07-22', 1),
    ('2010-07-24', '2010-07-23', '2010-07-23', '2010-07-26', 0),            # a Saturday
    ('2010-07-21', '2010-07-19', '2010-07-21', '2010-07-22', 2),
])
def test_unknown_time_waits_one_more_session(filed: str, report: str, b: str, reaction: str, k: int) -> None:
    assert dates(None, report, filed) == (b, reaction, k)


def test_against_a_plain_search() -> None:
    """20,000 random acceptance times: the definitions of R and b by looking at every session in turn."""
    rng = np.random.default_rng(4)
    ns = np.sort(rng.integers(SESS.close_ns[300], SESS.close_ns[4000], 20_000))
    ns[::50] = SESS.close_ns[rng.integers(300, 4000, 400)]                  # exactly at a close
    day = pd.DatetimeIndex(pd.to_datetime(ns, utc=True)).tz_convert('America/New_York').tz_localize(None)
    day = day.to_numpy().astype('datetime64[D]')
    back = day - rng.integers(0, 4, len(ns))
    r = date_events(np.ones(len(ns), bool), ns, day, back, SESS)
    for i in range(0, len(ns), 10):
        later = [t for t in range(int(r['R'][i]) - 9, int(r['R'][i]) + 3) if SESS.close_ns[t] > ns[i]]
        assert r['R'][i] == later[0]
        between = [t for t in range(290, 4010) if back[i] < SESS.day[t] <= day[i]] if i % 200 == 0 else None
        if between is not None:
            assert len(between) == r['k'][i]
        if r['k'][i] == 1:
            assert SESS.day[r['b'][i]] < back[i] <= SESS.day[r['b'][i] + 1]
        else:
            assert SESS.close_ns[r['b'][i]] < ns[i] <= SESS.close_ns[r['b'][i] + 1]
    assert np.all(SESS.open_ns[r['R'] + 1] > ns)                            # entry is always after the news
    assert np.all(r['b'] < r['R'])
