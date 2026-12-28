import cal
import numpy as np
import pandas as pd
import pytest
from timing import AFTER, CLOSED, IN, PRE, repeats, timing


def one(acc: str, rep: str | None) -> dict:
    t = (
        timing(pd.Series([pd.Timestamp(acc)]), pd.Series([pd.Timestamp(rep) if rep else pd.NaT]))
        .iloc[0]
        .to_dict()
    )
    for k in ('r', 'base', 'base_d0', 'entry'):
        t[k] = str(cal.days()[t[k]])
    return t


CASES = [
    # accepted (New York), report date, session, base, r, entry, drop
    ('2010-03-03 07:00:00', '2010-03-03', PRE, '2010-03-02', '2010-03-03', '2010-03-04', ''),
    ('2010-03-03 09:29:59', '2010-03-03', PRE, '2010-03-02', '2010-03-03', '2010-03-04', ''),
    ('2010-03-03 09:30:00', '2010-03-03', IN, '2010-03-02', '2010-03-03', '2010-03-04', ''),
    ('2010-03-03 15:59:59', '2010-03-03', IN, '2010-03-02', '2010-03-03', '2010-03-04', ''),
    ('2010-03-03 16:00:00', '2010-03-03', AFTER, '2010-03-03', '2010-03-04', '2010-03-05', ''),
    ('2010-03-05 17:00:00', '2010-03-05', AFTER, '2010-03-05', '2010-03-08', '2010-03-09', ''),
    # report date one session earlier: base is the close before the report date
    ('2010-03-03 07:00:00', '2010-03-02', PRE, '2010-03-01', '2010-03-03', '2010-03-04', ''),
    ('2010-03-03 17:00:00', '2010-03-02', AFTER, '2010-03-01', '2010-03-04', '2010-03-05', ''),
    ('2010-03-08 08:00:00', '2010-03-05', PRE, '2010-03-04', '2010-03-08', '2010-03-09', ''),
    ('2010-03-08 08:00:00', '2010-03-07', PRE, '2010-03-05', '2010-03-08', '2010-03-09', ''),
    # two sessions earlier, later than acceptance, missing
    ('2010-03-03 07:00:00', '2010-03-01', PRE, None, '2010-03-03', '2010-03-04', 'stale'),
    ('2010-03-03 07:00:00', '2010-03-04', PRE, None, '2010-03-03', '2010-03-04', 'report_after_acceptance'),
    ('2010-03-03 07:00:00', None, PRE, None, '2010-03-03', '2010-03-04', 'no_report_date'),
    # half day 2010-11-26 closes at 13:00
    ('2010-11-26 12:59:59', '2010-11-26', IN, '2010-11-24', '2010-11-26', '2010-11-29', ''),
    ('2010-11-26 13:00:00', '2010-11-26', AFTER, '2010-11-26', '2010-11-29', '2010-11-30', ''),
    # Good Friday 2010-04-02: EDGAR open, exchange closed; a Saturday
    ('2010-04-02 08:00:00', '2010-04-02', CLOSED, '2010-04-01', '2010-04-05', '2010-04-06', ''),
    ('2010-04-02 08:00:00', '2010-04-01', CLOSED, '2010-03-31', '2010-04-05', '2010-04-06', ''),
    ('2010-03-06 10:00:00', '2010-03-06', CLOSED, '2010-03-05', '2010-03-08', '2010-03-09', ''),
    # hurricane closure 2012-10-29 and 30, president's funeral 2018-12-05
    ('2012-10-29 08:00:00', '2012-10-29', CLOSED, '2012-10-26', '2012-10-31', '2012-11-01', ''),
    ('2018-12-05 08:00:00', '2018-12-04', CLOSED, '2018-12-03', '2018-12-06', '2018-12-07', ''),
]


@pytest.mark.parametrize('acc,rep,ses,base,r,entry,drop', CASES)
def test_cases(acc, rep, ses, base, r, entry, drop):
    t = one(acc, rep)
    assert (t['session'], t['r'], t['entry'], t['timing_drop']) == (ses, r, entry, drop)
    if base:
        assert t['base'] == base


def test_daylight_saving_uses_wall_time():
    utc = pd.Series(
        pd.to_datetime(
            ['2010-03-12 21:30', '2010-03-15 20:30', '2010-11-05 20:30', '2010-11-08 21:30'], utc=True
        )
    )
    ny = utc.dt.tz_convert(cal.NY).dt.tz_localize(None)
    t = timing(ny, ny.dt.normalize())
    assert (ny.dt.strftime('%H:%M') == '16:30').all() and (t.session == AFTER).all()


def test_order_always_holds():
    rng = np.random.default_rng(1)
    acc = pd.Series(
        pd.Timestamp('2005-01-01') + pd.to_timedelta(rng.integers(0, 15 * 365 * 86400, 20000), unit='s')
    )
    rep = acc.dt.normalize() - pd.to_timedelta(rng.integers(0, 4, 20000), unit='D')
    t = timing(acc, rep)
    day, close = cal.days(), cal.sessions()[2]
    end = day.astype('datetime64[m]') + close
    a = acc.to_numpy('datetime64[s]')
    assert (end[t.r] > a).all() and (end[t.r - 1] <= a).all()
    assert (t.base_d0 <= t.base).all() and (t.base < t.r).all() and (t.entry == t.r + 1).all()
    assert (day[t.base_d0] < rep.to_numpy('datetime64[D]')).all()


def test_calendar():
    d, o, c = cal.sessions()
    assert d[0] == np.datetime64('2003-06-02') and set(o) == {570} and set(c) == {780, 960}
    for x in ('2004-06-11', '2007-01-02', '2012-10-29', '2012-10-30', '2018-12-05', '2010-04-02'):
        assert np.datetime64(x) not in d


def test_repeats():
    cik = pd.Series([1, 1, 1, 1, 2, 2])
    t = pd.Series(
        pd.to_datetime(
            [
                '2010-01-01 08:00',
                '2010-01-31 08:00',
                '2010-03-02 08:00',
                '2010-06-01 08:00',
                '2010-01-10 16:05',
                '2010-01-10 16:05',
            ]
        )
    )
    x = repeats(cik, t, pd.Series(['a', 'b', 'c', 'd', 'f', 'e']))
    assert x.repeat.tolist() == [False, True, True, False, True, False]
    assert x.repeat_greedy.tolist() == [False, True, False, False, True, False]
    assert x.prev_days.tolist() == [-1, 30, 30, 91, 0, -1]
    y = repeats(
        pd.Series([1, 1]), pd.Series(pd.to_datetime(['2010-01-01', '2010-02-15'])), pd.Series(['a', 'b'])
    )
    assert y.repeat.tolist() == [False, True]
    y = repeats(
        pd.Series([1, 1]), pd.Series(pd.to_datetime(['2010-01-01', '2010-02-16'])), pd.Series(['a', 'b'])
    )
    assert y.repeat.tolist() == [False, False]
