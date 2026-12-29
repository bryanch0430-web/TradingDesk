"""From filings to signals: double filings, share classes, eligibility, thresholds, earnings figures."""
import numpy as np
import pandas as pd
import pytest
from helpers import SESS, market

from replica import events as ev
from replica.config import MAIN

R = 1000


def filing(name_code: int, t: int, acc: str, cik: int = 1, hour: int = -2, **more: object) -> dict:
    """Accepted two hours before the open of session t unless told otherwise."""
    return {'accession': acc, 'cik': cik, 'sid': name_code, 'known': True,
            'acc_ns': int(SESS.open_ns[t]) + hour * 3600 * 10**9, 'filing_day': SESS.day[t].astype('M8[s]'),
            'report_day': SESS.day[t].astype('M8[s]'), 'is_8k': True, 'allowed': True} | more


def eps(*rows: tuple) -> pd.DataFrame:
    names = ['accession', 'eps', 'eps_year_ago']
    return pd.DataFrame([dict(zip(names, r, strict=True)) for r in rows], columns=names)


def stock(p: float, a: int = R - 80, z: int = R + 80) -> dict[int, tuple[float, float]]:
    return {t: (p, p) for t in range(a, z + 1)}


def build(m, rows: list[dict], e: pd.DataFrame | None = None, shift: int = 0) -> tuple[pd.DataFrame, dict]:
    return ev.build_events(pd.DataFrame(rows), eps() if e is None else e, m, shift)


def test_ear_by_hand_with_a_split_between_base_and_reaction() -> None:
    a = stock(50) | {R - 1: (50, 52), R: (28, 29)}
    spy = stock(100) | {R: (101, 103)}
    m = market({'SPY': spy, 'A': a}, R + 80, {'A': {R: 2.0}})
    f, _ = build(m, [filing(1, R, 'x')])
    assert (f.b[0], f.R[0]) == (R - 1, R)
    assert f.ear[0] == pytest.approx(58 / 52 - 1 - .03)
    assert f.close_b[0] == 52    # the real price, not a corrected one


@pytest.mark.parametrize(('days', 'stays'), [(44, False), (45, False), (46, True)])
def test_second_filing_inside_45_calendar_days(days: int, stays: bool) -> None:
    first = np.datetime64('2010-03-01')
    later = first + np.timedelta64(days, 'D')
    noon = [int(pd.Timestamp(str(d), tz='America/New_York').value) + 7 * 3600 * 10**9 for d in (first, later)]
    cik, day = np.array([5, 5]), np.array([first, later])
    late = ev.not_first_news(cik, day, np.array(noon), np.array(['a', 'b'], object))
    assert late.tolist() == [False, not stays]
    other = ev.not_first_news(np.array([5, 6]), day, np.array(noon), np.array(['a', 'b'], object))
    assert not other.any()


def test_a_dropped_filing_still_blocks_and_same_day_filings_leave_one() -> None:
    m = market({'SPY': stock(100), 'A': stock(50)}, R + 80)
    rows = [filing(1, R - 10, 'a', allowed=False), filing(1, R, 'b'),    # a not tradable, b not first
            filing(1, R + 40, 'c'), filing(1, R + 40, 'd', hour=-1)]        # 58 days after b
    f, funnel = build(m, rows)
    assert f.accession.tolist() == ['c']
    assert funnel['drop: not first news'] == 2


def test_unknown_time_keeps_its_place_in_the_45_day_rule() -> None:
    """Unknown time on day D, known time on D + 1: the one of day D is the first news. On the same day the
    filing with a known time comes first."""
    m = market({'SPY': stock(100), 'A': stock(50)}, R + 80)
    unknown = filing(1, R, 'u', known=False, acc_ns=0)
    f, _ = build(m, [filing(1, R + 1, 'k'), unknown])
    assert (f.accession.tolist(), f.R.tolist()) == (['u'], [R + 1])
    assert build(m, [unknown, filing(1, R, 'k')])[0].accession.tolist() == ['k']


def test_stale_and_missing_report_dates_are_dropped() -> None:
    m = market({'SPY': stock(100), 'A': stock(50)}, R + 80)
    day = {k: SESS.day[R - k].astype('M8[s]') for k in (0, 1, 2)}
    for k, n in ((0, 1), (1, 1), (2, 0)):
        assert len(build(m, [filing(1, R, 'x', report_day=day[k])])[0]) == n
    f, _ = build(m, [filing(1, R, 'x', report_day=day[1])])
    assert f.b[0] == R - 2                                                  # before the report date
    assert len(build(m, [filing(1, R, 'x', report_day=np.datetime64('NaT', 's'))])[0]) == 0


def test_only_the_share_class_with_the_highest_volume() -> None:
    m = market({'SPY': stock(100), 'A': stock(50), 'B': stock(60)}, R + 80, dv={'A': 2e7, 'B': 3e7})
    f, _ = build(m, [filing(1, R, 'x'), filing(2, R, 'x')])
    assert f.sid.tolist() == [2]
    m = market({'SPY': stock(100), 'A': stock(50), 'B': stock(4)}, R + 80, dv={'A': 2e7, 'B': 3e7})
    assert len(build(m, [filing(1, R, 'x'), filing(2, R, 'x')])[0]) == 0    # B is chosen, then too cheap


def test_price_and_volume_limits() -> None:
    def n(p: float, dv: float, missing: int = 0, also: tuple[int, ...] = ()) -> int:
        a = {t: v for t, v in stock(p).items() if not (R - 60 <= t < R - 60 + missing) and t not in also}
        return len(build(market({'SPY': stock(100), 'A': a}, R + 80, dv={'A': dv}), [filing(1, R, 'x')])[0])

    assert [n(5.0, 1e7), n(4.99, 1e7), n(5.0, 9_999_999)] == [1, 0, 0]
    assert [n(50, 1e7, 5), n(50, 1e7, 6)] == [1, 0]                         # 55 and 54 of the 60 days
    assert [n(50, 1e7, also=(R - 1,)), n(50, 1e7, also=(R,))] == [0, 0]     # no price at b, no price on R


@pytest.mark.parametrize(('empty', 'n'), [(5, 1), (6, 0)])
def test_a_bar_without_volume_is_no_day_of_trading(empty: int, n: int) -> None:
    """60 bars to b, of which 5 or 6 have no volume: traded in 55 or 54 of the 60 sessions."""
    m = market({'SPY': stock(100), 'A': stock(50)}, R + 80)
    b = m.bars
    b.dv[(b.key // 8192 == 1) & (b.key % 8192 >= R - 30) & (b.key % 8192 < R - 30 + empty)] = 0
    f, funnel = build(m, [filing(1, R, 'x')])
    assert (len(f), funnel['drop: fewer than 55 of 60 days']) == (n, 1 - n)


@pytest.mark.parametrize(('day', 'stays'), [('2004-08-27', False), ('2004-08-30', True)])
def test_old_item_12_filings_count_for_the_45_day_rule(day: str, stays: bool) -> None:
    """Item 12 on 14 July 2004 (never an event itself), Item 2.02 after 44 or 47 calendar days."""
    old, new = (int(np.flatnonzero(SESS.day == np.datetime64(d))[0]) for d in ('2004-07-14', day))
    a, z = new - 80, new + 40
    m = market({'SPY': stock(100, a, z), 'A': stock(50, a, z)}, z)
    f, funnel = build(m, [filing(1, old, 'item12', is_8k=False), filing(1, new, 'item202')])
    assert f.accession.tolist() == (['item202'] if stays else [])
    assert funnel['drop: not first news'] == (0 if stays else 1)


def test_the_median_counts_untraded_days_as_zero() -> None:
    a = stock(50)
    del a[R - 20]
    m = market({'SPY': stock(100), 'A': a}, R + 80)
    b = m.bars
    b.dv[(b.key // 8192 == 1) & (b.key % 8192 >= R - 30)] = 8e6             # 29 days low, 30 high, 1 without
    med, n = b.liquidity(np.array([1]), np.array([R - 1]))
    assert (med[0], n[0]) == ((8e6 + 5e7) / 2, 59)


def many(n: int, quarter_start: int, seed: int = 0) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    return pd.DataFrame({'ear': rng.normal(0, .05, n), 'quarter': quarter_start, 'up': True, 'kind': 'eps'})


def test_threshold_comes_from_the_quarter_before_and_needs_200_events() -> None:
    q = int(SESS.quarter[R])
    e = pd.concat([many(200, q), many(199, q + 1, 1)], ignore_index=True)
    cut = ev.thresholds(e, .9)
    assert list(cut) == [q + 1]
    assert cut[q + 1] == pytest.approx(np.quantile(e.ear[:200], .9))
    s = ev.signals(ev.above(e, MAIN), 'up')
    assert set(s.quarter) == {q + 1}                                        # none in q (no cut) or q + 2
    assert (s.ear > cut[q + 1]).all()


def test_earnings_surprise() -> None:
    """Higher, level (no signal), one figure missing, a smaller loss, both missing, a filing without a row."""
    nan = np.nan
    e = eps(('a', .31, .30), ('b', .30, .30), ('c', nan, .30), ('d', -.10, -.20), ('e', nan, nan))
    kind, up = ev.surprise(e, np.array(list('abcdef'), object))
    assert kind.tolist() == ['eps', 'eps', 'unreadable', 'eps', 'unreadable', 'not_read']
    assert up.tolist() == [True, False, False, True, False, False]
    assert ev.surprise(eps(), np.array(['a'], object))[0].tolist() == ['not_read']


def test_a_release_above_the_cut_off_that_was_never_read_stops_the_run() -> None:
    """Section 12a, reading 26. a: below the cut-off, so its figures are not needed. b: read, unreadable: no
    signal. c, d: above the cut-off without a row: the run stops and names both. e: jump below zero."""
    e = pd.DataFrame({'accession': list('abcde'), 'ear': [.04, .06, .07, .08, -.01], 'quarter': 7,
                      'kind': ['not_read', 'unreadable', 'not_read', 'not_read', 'not_read'], 'up': False})
    a = ev.above(e, MAIN, {7: .05})
    assert a.accession.tolist() == ['b', 'c', 'd']
    for group in ('up', 'not_up', 'unreadable'):
        with pytest.raises(ev.NotReadError, match=r'2 filings .*eps\.parquet: c d$'):
            ev.signals(a, group)
    assert ev.signals(a, 'any').accession.tolist() == ['b', 'c', 'd']            # test 6 needs no figures
    assert ev.signals(a[:1], 'unreadable').accession.tolist() == ['b']
    assert len(ev.signals(a[:1], 'up')) == 0
    assert ev.above(e, MAIN, {7: -.05}).accession.tolist() == ['a', 'b', 'c', 'd']


def test_fake_dates_move_everything_by_30_sessions() -> None:
    rng = np.random.default_rng(3)
    a = {t: tuple(50 * np.exp(rng.normal(0, .05, 2))) for t in range(R - 100, R + 20)}
    m = market({'SPY': stock(100, R - 100), 'A': a}, R + 20)
    f, _ = build(m, [filing(1, R, 'x')], shift=-30)
    assert (f.b[0], f.R[0], bool(f.real[0])) == (R - 31, R - 30, False)
    assert f.ear[0] == pytest.approx(a[R - 30][1] / a[R - 31][1] - 1)
