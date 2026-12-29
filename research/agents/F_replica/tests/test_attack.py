"""Cases worked out by hand by the attacker of this program, before it was run on them. The numbers on the
right hand side come from paper (section 3-5 of the specification), not from the program."""
from dataclasses import replace

import numpy as np
import pandas as pd
import pytest
import statsmodels.api as sm
from helpers import SESS, cuts, event, frame, market, period
from test_events import eps, filing

from replica import bench
from replica.config import MAIN, PERIODS, Period
from replica.costs import fees
from replica.events import build_events, not_first_news, thresholds
from replica.market import Market
from replica.study import daily, regress
from replica.trades import run

R = 1000
FREE = replace(MAIN, cost_mult=0.0)
DISCOVERY = PERIODS['discovery']


def on(day: str) -> int:
    i = int(SESS.exact(np.array([day], 'M8[D]'))[0])
    assert i >= 0, day
    return i


def day(i: int) -> str:
    return str(SESS.day[i])


def same(a: int, z: int, p: float) -> dict[int, tuple[float, float]]:
    return dict.fromkeys(range(a, z + 1), (p, p))


def ns(stamp: str) -> int:
    return pd.Timestamp(stamp, tz='America/New_York').as_unit('ns').value


def one_filing(accepted: str | None, report: str, filed: str | None = None,
               p: Period = DISCOVERY) -> list[str] | None:
    """b, R, entry and exit of one filing whose stock jumps 10% on R, or None if there is no trade."""
    t = int(SESS.last_on_or_before(np.array([(filed or accepted)[:10]], 'M8[D]'))[0])
    known = accepted is not None
    row = filing(1, R, 'x', known=known, acc_ns=ns(accepted) if known else 0,
                 filing_day=np.datetime64((filed or accepted)[:10], 's'),
                 report_day=np.datetime64(report, 's'))
    for r in (t, t + 1):                                          # the jump is put where the program sees it
        a = same(t - 80, r - 1, 50.0) | same(r, t + 40, 55.0)
        m = market({'SPY': same(t - 80, t + 40, 100.0), 'A': a}, t + 40)
        f, _ = build_events(pd.DataFrame([row]), eps(('x', 2, 1)), m)
        if len(f) and f.R[0] == r:
            t_ = run(m, f, FREE, replace(p, last_exit=min(p.last_exit, SESS.day[t + 40])), cuts()).trades
            return None if not len(t_) else [str(v)[:10] for v in t_.loc[0, ['b_date', 'R_date', 'entry_date',
                                                                             'exit_date']]]
    return None


@pytest.mark.parametrize(('accepted', 'report', 'dates'), [
    ('2010-07-20 06:30', '2010-07-20', ['2010-07-19', '2010-07-20', '2010-07-21', '2010-08-18']),
    # Friday before Labor Day
    ('2010-09-03 16:30', '2010-09-03', ['2010-09-03', '2010-09-07', '2010-09-08', '2010-10-06']),
    # summer time began on 14 March; Good Friday is inside the holding period
    ('2010-03-15 10:00', '2010-03-15', ['2010-03-12', '2010-03-15', '2010-03-16', '2010-04-14']),
    ('2010-11-26 13:05', '2010-11-26', ['2010-11-26', '2010-11-29', '2010-11-30', '2010-12-29']),  # half day
    ('2010-11-26 12:30', '2010-11-26', ['2010-11-24', '2010-11-26', '2010-11-29', '2010-12-28']),
    ('2010-11-26 08:00', '2010-11-24', ['2010-11-23', '2010-11-26', '2010-11-29', '2010-12-28']),
    ('2010-07-19 07:00', '2010-07-15', None),                          # two sessions: stale
    # Good Friday: the SEC is open, the exchange is not
    ('2010-04-02 08:00', '2010-04-01', ['2010-04-01', '2010-04-05', '2010-04-06', '2010-05-04']),
    # borders of the Discovery period: first base session and last planned exit
    ('2005-01-03 07:00', '2005-01-03', None),
    ('2005-01-03 17:00', '2005-01-03', ['2005-01-03', '2005-01-04', '2005-01-05', '2005-02-03']),
    ('2014-12-01 07:00', '2014-12-01', ['2014-11-28', '2014-12-01', '2014-12-02', '2014-12-31']),
    ('2014-12-01 17:00', '2014-12-01', None),
])
def test_dates_from_filing_to_exit(accepted: str, report: str, dates: list[str] | None) -> None:
    assert one_filing(accepted, report) == dates


def test_unknown_time_from_filing_to_exit() -> None:
    """Filed on Friday 16 July: as if after its close, so R = Monday and the purchase waits until Tuesday."""
    want = ['2010-07-16', '2010-07-19', '2010-07-20', '2010-08-17']
    assert one_filing(None, '2010-07-16', '2010-07-16') == want


def test_split_before_the_reaction_and_another_one_while_held() -> None:
    a = same(R - 80, R - 1, 60.0) | {R: (32.0, 33.0)}
    a |= same(R + 1, R + 10, 33.5) | same(R + 11, R + 40, 25.0)
    spy = same(R - 80, R - 1, 100.0) | same(R, R + 40, 101.0)
    m = market({'SPY': spy, 'A': a}, R + 40, {'A': {R: 2.0, R + 11: 3.0}}, bps=8)
    f, _ = build_events(pd.DataFrame([filing(1, R, 'x')]), eps(('x', 2, 1)), m)
    assert f.ear[0] == pytest.approx(66 / 60 - 1 - 0.01)
    t = run(m, f, MAIN, period(R - 60, R + 40), cuts()).trades.iloc[0]
    assert (t.shares, t.invested, t.shares_out, t.gross) == (38, 1273.0, 57, 152.0)
    # 38 shares at 33.50, 57 at 25.00; 8 bp are more than half a cent; audit-trail fee on both sides
    assert t.net == pytest.approx(152 - (1 + 1.0184 + .000114) - (1 + 0.029355 + 0.011115 + 1.14 + .000171))


def test_reverse_split_and_the_one_percent_cap() -> None:
    a = same(R - 80, R, 6.4) | {R + 1: (6.4, 5.0)} | same(R + 2, R + 9, 0.3) | same(R + 10, R + 40, 3.0)
    m = market({'SPY': same(R - 80, R + 40, 100.0), 'A': a}, R + 40, {'A': {R + 10: 0.1}})
    t = run(m, frame([event(m, 'A', R)]), MAIN, period(R - 60, R + 40), cuts()).trades.iloc[0]
    assert (t.shares, t.shares_out, t.fee_in) == (200, pytest.approx(20), pytest.approx(1.0006))
    # half a cent a share: 1.00 for 200 shares, 0.10 for 20
    assert t.net == pytest.approx(60 - 1280 - (1.0006 + 1.00) - (0.60 + 0.001236 + 0.0039 + 0.00006 + 0.10))
    for n, p, usd in ((1280, 1.0, 6.40384), (3200, 0.4, 12.8096), (99, 1.0, 0.990297), (101, 1.0, 1.000303)):
        assert fees(np.array([n]), np.array([p]), False, 'fixed', np.array([False]))[0] == pytest.approx(usd)


@pytest.mark.parametrize(('last', 'loss', 'net'), [
    (4.0, 0.55, 180 - 1280 - 1.5003 - (1.5003 + 0.003708 + 0.0195)),
    (4.0, 0.30, 280 - 1280 - 1.5003 - (1.5003 + 0.005768 + 0.0195)),
    (15.0, 0.0, 1500 - 1280 - 1.5003 - (1.5003 + 0.0309 + 0.0195))])
def test_bankruptcy_and_takeover_while_held(last: float, loss: float, net: float) -> None:
    """100 shares at 12.80: one side costs 1.00, 0.0003 audit-trail fee and 0.50 spread (half a cent a share).
    SPY opens 2% below the close before on the morning the money arrives."""
    a = same(R - 80, R + 5, 12.8) | {R + 6: (9.0, last)}
    spy = same(R - 80, R + 40, 100.0) | {R + 7: (98.0, 100.0)}
    m = market({'SPY': spy, 'A': a}, R + 40, gone={'A': (R + 6, loss)})
    r = run(m, frame([event(m, 'A', R)]), MAIN, period(R - 60, R + 40), cuts())
    d = daily(m, r, bench.spy(m), bench.spy(m))
    assert r.trades.net[0] == pytest.approx(net)
    assert (r.trades.exit_kind[0], day(R + 7)) == ('delisted', str(r.trades.exit_date[0])[:10])
    assert (d.E.iloc[-1] * 128_000, d.X_spy.iloc[-1] * 128_000) == pytest.approx((100 * last, -2.0 * last))
    assert d.pnl.sum() == pytest.approx(net)


def test_halt_over_the_exit_day() -> None:
    """Planned exit R + 21, no trade from R + 19 to R + 24: sold at the open of R + 25 for 44."""
    a = same(R - 80, R + 17, 50.0) | {R + 18: (50.0, 51.0), R + 25: (44.0, 60.0)}
    m = market({'SPY': same(R - 80, R + 40, 100.0), 'A': a}, R + 40)
    r = run(m, frame([event(m, 'A', R)]), FREE, period(R - 60, R + 40), cuts())
    d = daily(m, r, bench.spy(m), bench.spy(m)).set_index('date')
    assert (r.trades.gross[0], str(r.trades.exit_date[0])[:10]) == (-150.0, day(R + 25))
    assert (d.E[SESS.day[R + 22]] * 128_000, d.pnl[SESS.day[R + 25]]) == pytest.approx((1275.0, -175.0))


def test_one_slot() -> None:
    """The better signal has no opening price, so the other one is bought. A company may be bought again at
    the very open at which its first position is sold; the slot is free at that open too."""
    a, z = R - 80, R + 60
    b = same(a, z, 50.0) | {R + 1: (None, 50.0)}
    m = market({'SPY': same(a, z, 100.0), 'A': same(a, z, 50.0), 'B': b, 'C': same(a, z, 50.0)}, z)
    ev = [event(m, 'A', R, .10), event(m, 'B', R, .30), event(m, 'C', R + 19, .9), event(m, 'A', R + 20, .10)]
    t = run(m, frame(ev), replace(MAIN, slots=1), period(R - 60, z), cuts()).trades
    assert t.accession.tolist() == [f'A-{R}', f'A-{R + 20}']
    assert t.exit_date[0] == t.entry_date[1]


def test_daily_dollars_when_one_position_replaces_another() -> None:
    """A: 25 shares, bought at 50, closes 51 and 52, sold at 53. B: 20 shares bought at 64 at that open."""
    two, a, z = replace(FREE, hold=2), R - 80, R + 8
    spy = same(a, z, 100.0) | {R + 1: (100.0, 101.0), R + 2: (101.5, 102.0), R + 3: (103.0, 104.0)}
    first = same(a, z, 50.0) | {R + 1: (50.0, 51.0), R + 2: (40.0, 52.0), R + 3: (53.0, 9.0)}
    m = market({'SPY': spy, 'A': first, 'B': same(a, z, 64.0) | {R + 3: (64.0, 66.0)}}, z)
    r = run(m, frame([event(m, 'A', R), event(m, 'B', R + 2)]), two, period(R - 60, z), cuts())
    d = daily(m, r, bench.spy(m), bench.spy(m)).iloc[:3]
    assert (d.pnl.tolist(), (d.E * 128_000).tolist()) == ([25.0, 25.0, 65.0], pytest.approx([0, 1275, 1300]))
    assert (d.X_spy * 128_000).tolist() == pytest.approx([12.5, 1275 / 101, 1300 / 102 + 1280 / 103])
    assert d.positions.tolist() == [1, 1, 1]                      # one slot is never shown as two positions


def test_basket_with_a_stock_that_dies_in_mid_month() -> None:
    """One dollar each in A (10), B (20) and C (40) at the close of 30 June 2010. B last trades on 14 July at
    16 and is worth 70% of that the next morning; C splits 2 for 1 on 15 July; A does not trade on 16 July."""
    a, q, z = on('2010-03-01'), on('2010-07-15'), on('2010-08-31')
    end = on('2010-06-30')
    price = {'SPY': same(a, z, 100.0),
             'A': same(a, end, 10.0) | same(end + 1, q - 1, 11.0) | {q: (11.0, 12.1)} | same(q + 2, z, 12.1),
             'B': same(a, end, 20.0) | same(end + 1, q - 1, 16.0),
             'C': same(a, end, 40.0) | same(end + 1, q - 1, 44.0) | {q: (22.0, 21.0), q + 1: (21.0, 23.1)}
             | same(q + 2, z, 23.1)}
    m = market(price, z, {'C': {q: 2.0}}, gone={'B': (q - 1, 0.30)})
    u = bench.universe(m, end, z)
    assert [day(t) for t in u.ends] == ['2010-06-30', '2010-07-30', '2010-08-31']
    assert [len(v) for v in u.members] == [3, 2, 2]
    r = bench.equal_weight(m, u, z)
    assert (r.cc[end + 1], r.cc[end + 2]) == pytest.approx((3.0 / 3 - 1, 0))
    assert (r.co[q], r.oc[q], r.cc[q]) == pytest.approx((2.76 / 3 - 1, 2.82 / 2.76 - 1, 2.82 / 3 - 1))
    assert (r.co[q + 1], r.cc[q + 1]) == pytest.approx((0, 2.925 / 2.82 - 1))


def test_alpha_on_thirty_days_with_statsmodels() -> None:
    rng = np.random.default_rng(77)
    d = pd.DataFrame({'y': rng.normal(.0004, .004, 30), 'E': rng.uniform(0, .5, 30), 'rf': .04 / 252,
                      'X_spy': rng.normal(0, .005, 30)})
    got = regress(d)
    for lag in (10, 21):
        ref = sm.OLS(d.y - d.E * .04 / 252, sm.add_constant(d.X_spy - d.E * .04 / 252)).fit(
            cov_type='HAC', cov_kwds={'maxlags': lag, 'use_correction': False})
        assert got[f't_lag{lag}'] == pytest.approx(ref.tvalues.iloc[0])
    assert got['alpha_day'] == pytest.approx(ref.params.iloc[0])


def test_chain_of_filings_and_the_quarter_of_a_reaction() -> None:
    """Forty days apart each: only the first is first news, although the second was itself dropped. A reaction
    on 1 July belongs to the third quarter and is measured against the events of the second."""
    d = np.array(['2010-01-04', '2010-02-13', '2010-03-25', '2010-05-10'], 'M8[D]')
    late = not_first_news(np.full(4, 9), d, np.arange(4), np.array(list('abcd'), object))
    assert late.tolist() == [False, True, True, False]
    m = market({'SPY': same(on('2010-02-01'), on('2010-07-30'), 100.0),
                'A': same(on('2010-02-01'), on('2010-07-30'), 50.0)}, on('2010-07-30'))
    for stamp, q in (('2010-06-30 07:00', 2), ('2010-06-30 17:00', 3)):
        row = filing(1, R, 'x', acc_ns=ns(stamp), filing_day=np.datetime64('2010-06-30', 's'),
                     report_day=np.datetime64('2010-06-30', 's'))
        f, _ = build_events(pd.DataFrame([row]), eps(('x', 2, 1)), m)
        assert f.quarter[0] == 40 * 4 + q - 1
    e = pd.DataFrame({'ear': np.arange(200) / 1000, 'quarter': 7})
    assert thresholds(e, 0.9) == {8: pytest.approx(0.1791)}       # place 199 x 0.9 = 179.1


def delisted_but_still_quoted() -> Market:
    a, z = R - 80, R + 60
    return market({'SPY': same(a, z, 100.0), 'A': same(a, z, 50.0)}, z, gone={'A': (R - 3, 0.3)})


def test_no_event_after_the_last_trading_day() -> None:
    """Section 12a, reading 20. Even if bars went on after the last trading day: the basket leaves the stock
    out, so the event table (and with it the threshold) must do the same."""
    m = delisted_but_still_quoted()
    f, funnel = build_events(pd.DataFrame([filing(1, R, 'x')]), eps(), m)
    assert (len(f), funnel['drop: after the last trading day']) == (0, 1)
