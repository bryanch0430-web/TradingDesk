"""Tests on made-up rows. python -m pytest -q test_r2.py -o addopts=''"""

import duckdb
import numpy as np
import pandas as pd
import pytest

import ciks
import prices
from events import fits, nice, tolerance, whole
from finish import rules_sql
from series import assign

DAYS = 60


def line(sid: int, px: float = 20.0, days: int = DAYS, first: int = 1, vol: float = 1e6, wiggle: float = 0.01) -> pd.DataFrame:
    """A calm stock: every price of the day near px, 390 minutes with trades."""
    k = np.arange(days)
    c = px * np.exp(wiggle * np.where(k % 2, 1, -1) / 2)
    x = pd.DataFrame({'sid0': sid, 'symbol': f'T{sid}', 'd': pd.Timestamp('2010-01-04') + pd.to_timedelta(k, 'D'), 'si': first + k})
    x['close0'], x['c16'], x['lc'], x['o'], x['v5'], x['v30'] = c, c, c, c, c, c
    x['open0'], x['hi'], x['lo'], x['vol'] = c, c * 1.01, c * 0.99, vol
    x['q5'], x['q30'], x['q16'] = 0.02 * vol, 0.1 * vol, 0.1 * vol
    x['dv'], x['n'], x['adj0'], x['flags0'], x['m0'], x['m1'] = c * vol, 390, 1.0, 0, 570, 960
    return x


def run(x: pd.DataFrame, shares=(), hand=(), mo: float = 0.005) -> pd.DataFrame:
    c = duckdb.connect()
    c.register('src', x)
    span = x.groupby('sid0').si.agg(['min', 'max']).reset_index()
    c.register('pieces', pd.DataFrame({'sid0': span.sid0, 'lo': span['min'], 'hi': span['max'], 'sid': span.sid0}))
    c.register('shares', pd.DataFrame(list(shares) or [(-1, -1, 1.0)], columns=['sid', 'si', 'f']))
    c.register('hand', pd.DataFrame(list(hand) or [('', -1, '')], columns=['symbol', 'si', 'act']))
    c.register('noise', pd.DataFrame({'si': range(2, 400), 'mo': mo, 'mc': 0.008}))
    return c.execute(prices.sql('src') + ' order by sid, si').df()


def day(x: pd.DataFrame, i: int, **v) -> pd.DataFrame:
    for k, w in v.items():
        x[k] = x[k].astype(float) if x[k].dtype != object and isinstance(w, float) else x[k]
        x.loc[x.index[i], k] = w
    return x


def whole_day(x: pd.DataFrame, i: int, p: float, vol: float = 5e6, **v) -> pd.DataFrame:
    """The stock trades at p all day."""
    return day(x, i, **{'o': p, 'v5': p, 'v30': p, 'lc': p, 'c16': p, 'close0': p, 'open0': p, 'hi': p, 'lo': p, 'vol': vol, 'dv': p * vol, 'q5': 0.02 * vol, 'q30': 0.1 * vol, 'q16': 0.1 * vol, **v})  # fmt: skip


def test_calm_line_is_left_alone():
    r = run(line(1))
    assert len(r) == DAYS  # the first session has no market noise and must stay
    assert (r.close1 == r.close0).all() and (r.open1 == r.o).all() and not r.bad.any()


def test_open_misprint_takes_the_later_average():
    r = run(day(line(1), 50, o=30.0, v5=20.1, q5=2e4)).iloc[50]
    assert r.bad and r.open1 == pytest.approx(r.af) and abs(r.open1 / 20 - 1) < 0.02


def test_open_on_real_news_is_kept():
    r = run(whole_day(line(1), 50, 32.0)).iloc[50]
    assert not r.bad and r.open1 == 32 and r.close1 == 32 and r.rc == ''


def test_open_that_fades_after_solid_trading_is_kept():
    """Up 30% on real volume in the first five minutes, back to the old price by the end of the day."""
    x = day(line(1), 50, o=26.0, v5=25.5, q5=2e5, v30=22.0, q30=6e5, vol=3e6, dv=20.5 * 3e6)
    assert not run(x).bad.iloc[50]


def test_later_prices_change_an_open_only_within_the_day():
    """Rows after the day change nothing."""
    x = day(line(1), 50, o=30.0, v5=20.1, q5=2e4)
    a, b = run(x), run(x.iloc[:51])
    cols = ['open1', 'close1', 'bad', 'rc']
    assert a.iloc[:51][cols].reset_index(drop=True).equals(b[cols])


@pytest.mark.parametrize('minute, there', [(599, True), (600, False), (700, False)])
def test_first_trade_by_ten(minute, there):
    x = day(line(1), 50, m0=minute, v5=np.nan, q5=0.0)
    x.loc[50, 'open0'] = np.nan
    assert run(x).open1.notna().iloc[50] == there


def test_lone_false_close_at_four():
    """One print at 16:00 far from everything else of the day."""
    r = run(day(line(1), 50, c16=40.0, close0=40.0, q16=100.0)).iloc[50]
    assert r.rc == 'A' and abs(r.close1 / 20 - 1) < 0.02


def test_crash_is_kept_and_so_is_the_day_after():
    x = whole_day(line(1), 50, 4.0, vol=3e7, o=19.0, v5=12.0, v30=9.0, hi=19.0, dv=6.0 * 3e7)
    for i in range(51, DAYS):
        x = whole_day(x, i, 4.0)
    r = run(x)
    assert (r.close1 == r.close0).all()


def test_hundred_thousand_dollar_print_and_the_next_day():
    x = day(line(1), 50, c16=199999.99, close0=199999.99, lc=199999.99, hi=199999.99, dv=20e6 + 199999.99 * 100)
    r = run(x)
    assert r.rc.iloc[50] == 'B' and abs(r.close1.iloc[50] / 20 - 1) < 0.02
    assert (r.close1.iloc[51:] == r.close0.iloc[51:]).all()


def test_row_of_junk_prints_carries_the_last_close():
    x = whole_day(line(1), 50, 0.11, vol=100.0)
    r = run(x)
    assert r.rc.iloc[50] == 'C' and r.close1.iloc[50] == r.close1.iloc[49]
    assert (r.close1.iloc[51:] == r.close0.iloc[51:]).all()


def test_a_junk_first_row_does_not_hurt_the_second():
    x = whole_day(line(1), 0, 504.55, vol=700.0)
    x = whole_day(x, 1, 9.35, vol=400.0)
    assert run(x).close1.iloc[1] == 9.35


@pytest.mark.parametrize('first, bad', [(12.0, True), (17.0, False)])
def test_lone_first_print_on_a_wild_day(first, bad):
    """The market opened 11% down; the first print of the stock at 09:45 has no volume behind it."""
    x = whole_day(line(1), 50, 18.0, o=first, v5=float('nan'), q5=0.0, v30=float('nan'), q30=0.0, m0=585)
    assert run(x, mo=0.11).bad.iloc[50] == bad


def test_junk_day_has_no_opening():
    """Close carried because the row holds only junk: the junk first price must not stay as the opening (PTIE 2008-11-13)."""
    r = run(whole_day(line(1), 50, 0.01, vol=100.0)).iloc[50]
    assert r.rc == 'C' and r.close1 == pytest.approx(r.pc) and r.bad and pd.isna(r.open1)


def test_first_price_far_from_both_closes_is_a_misprint_even_on_volume():
    x = day(line(1), 50, o=420.0, v5=417.0, q5=2e5, hi=420.0)
    r = run(x).iloc[50]
    assert r.bad and abs(r.open1 / 20 - 1) < 0.05


def test_crash_day_keeps_its_far_opening():
    """Open at 0.5 after 20, close at 0.1: the close moved too, so nothing is a misprint (LEH and its preferred lines)."""
    r = run(whole_day(line(1), 50, 0.1, vol=3e7, o=0.5, v5=0.5, hi=0.5)).iloc[50]
    assert not r.bad and r.open1 == 0.5 and r.close1 == 0.1


def test_first_row_with_placeholder_only_leaves_the_table():
    x = whole_day(line(1), 0, 199999.99, vol=100.0)
    r = run(x)
    assert r.rc.iloc[0] == 'X' and (r.close1.iloc[1:] == r.close0.iloc[1:]).all()


def test_first_row_takes_the_sound_price():
    x = day(line(1), 0, c16=39830.0, close0=39830.0)
    r = run(x).iloc[0]
    assert r.rc == 'F' and r.close1 == r.lc


def test_split_day_is_no_misprint():
    x = line(1)
    for i in range(50, DAYS):
        x = whole_day(x, i, 10.0, vol=2e6)
    r = run(x, shares=[(1, 51, 2.0)])
    assert (r.close1 == r.close0).all() and not r.bad.any() and r.pc.iloc[50] == pytest.approx(r.close1.iloc[49] / 2)


def test_hand_list():
    x = whole_day(line(1), 50, 2.0, vol=100.0)
    assert run(x, hand=[('T1', 51, 'keep')]).close1.iloc[50] == 2


def test_assign_cuts_and_links():
    span = pd.DataFrame({'sid0': [1, 2, 3], 'lo': [1, 11, 1], 'hi': [10, 20, 20]})
    h = pd.DataFrame({'sid0': [2, 3], 'si': [11, 5], 'to': ['1', 'NEW'], 'share': 1.0, 'value': 0, 'why': ''})
    p, links = assign(span, h, 100)
    assert p[['sid0', 'lo', 'hi', 'sid']].to_numpy().tolist() == [[1, 1, 10, 1], [2, 11, 20, 1], [3, 1, 4, 3], [3, 5, 20, 100]]
    assert links.sid.tolist() == [1]


def test_assign_refuses_overlap():
    span = pd.DataFrame({'sid0': [1, 2], 'lo': [1, 5], 'hi': [10, 20]})
    with pytest.raises(AssertionError):
        assign(span, pd.DataFrame({'sid0': [2], 'si': [5], 'to': ['1'], 'share': 1.0, 'value': 0, 'why': ''}), 100)


def test_split_helpers():
    assert nice(1.667) == pytest.approx(5 / 3) and nice(1.9048) == 1.9048
    assert whole(pd.Series([39.5, 55.9, 7.1, 33.0])).tolist() == [40, 55, 7, 33]
    x = pd.DataFrame({'pc': [20.0, 20.0], 'o': [10.1, 14.0], 'v30': [10.0, 14.0], 'close0': [9.9, 14.0]})
    assert fits(x, 2.0, 0.1).tolist() == [True, False]
    assert tolerance(np.array([2.0]))[0] == pytest.approx(0.3466, abs=1e-3) and tolerance(np.array([1.25]))[0] < 0.06


def test_flag_rule_text_is_sql():
    assert 'close1' in rules_sql()


# ---- company numbers
T = pd.Timestamp


def per(rows) -> pd.DataFrame:
    x = pd.DataFrame(rows, columns=['sid', 'cik', 'from_d', 'to_d'])
    return x.assign(from_d=pd.to_datetime(x.from_d), to_d=pd.to_datetime(x.to_d), common=True, evidence='master list')


def test_pairs_run_both_ways_through_a_chain_of_numbers():
    pairs = pd.DataFrame({'old': [1, 2], 'new': [2, 3], 'date': [T('2009-01-01'), T('2014-01-01')], 'why': ''})
    for cik in (1, 2, 3):
        p = ciks.apply_pairs(per([(7, cik, '2004-01-02', '2020-12-31')]), pairs, set()).sort_values('from_d')
        assert p.cik.tolist() == [1, 2, 3]
        assert p.from_d.tolist() == [T('2004-01-02'), T('2009-01-01'), T('2014-01-01')]
        assert p.to_d.tolist() == [T('2008-12-31'), T('2013-12-31'), T('2020-12-31')]


def test_pairs_leave_fixed_and_other_lines():
    pairs = pd.DataFrame({'old': [1], 'new': [2], 'date': [T('2009-01-01')], 'why': ''})
    p = per([(7, 1, '2004-01-02', '2020-12-31'), (8, 5, '2004-01-02', '2020-12-31'), (9, 1, '2004-01-02', '2008-01-02')])
    q = ciks.apply_pairs(p, pairs, {7})
    assert q.cik.tolist() == [1, 5, 1]


def test_shorter_line_loses_a_number_used_twice():
    chain = pd.DataFrame({'sid': [1, 2, 2], 'symbol': ['S', 'FON', 'S'], 'kind': 'plain'})
    p = per([(1, 10, '2004-01-02', '2005-03-24'), (2, 10, '2004-01-02', '2020-03-31')])
    q = ciks.drop_doubles(p, chain, set())
    assert q.cik.isna().tolist() == [True, False]


def test_number_unknown_before_the_first_paper():
    f = pd.DataFrame({'first': ['2008-01-10'], 'last_rep': ['2015-01-01']}, index=[10])
    q = ciks.outside_papers(per([(1, 10, '2004-01-02', '2010-12-31'), (2, 10, '2007-06-01', '2010-12-31'), (3, 10, '2017-01-03', '2018-01-03')]), f, set())
    q = q.sort_values(['sid', 'from_d'])
    assert q.cik.isna().tolist() == [True, False, False, True]
    assert q.to_d.iloc[0] == T('2008-01-09')


def test_reading36_confirmed_first_trade_kept_over_large_gap():
    """First trade before 09:35 confirmed by 5-min volume (>= $100k, <=7%) or half-hour stays regardless of gap size (AIG/APRN/OCG/PSTV)."""
    # APRN-like: +60% gap at open, fades back to previous close by end of day
    x = day(line(1), 50, m0=570, o=32.0, v5=31.4, q5=5e5, v30=32.2, q30=1e6, vol=5e6, dv=22.0 * 5e6, close0=20.0, lc=20.0, c16=20.0)
    r = run(x).iloc[50]
    assert not r.bad and r.open1 == 32.0
    # AIG-like: -64% gap at open, massive 5-min volume within 0.5 * eo, fades back by close
    x2 = day(line(1, px=5.0), 50, m0=570, o=1.84, v5=1.63, q5=4e7, v30=2.35, q30=8e7, vol=5e8, dv=3.1 * 5e8, close0=3.94, lc=3.94, c16=3.95)
    r2 = run(x2).iloc[50]
    assert not r2.bad and r2.open1 == 1.84


def test_reading36_odd_first_print_replaced_by_half_hour():
    """Print >7% from pc, v5, and af while those three agree within 3% is a misprint replaced by af."""
    x = day(line(1, px=20.0, wiggle=0.0), 50, m0=570, o=21.6, v5=20.1, q5=2e4, v30=20.05, q30=1e5)
    r = run(x).iloc[50]
    assert r.bad and r.open1 == pytest.approx(r.af)


def test_reading36_kind_d_misprint_in_half_hour_average():
    """If af itself holds another misprint (>5% from pc and >3% from v5/r2 while v5/r2 is within 7% of pc), use the nearer of v5 and r2."""
    x = day(line(1, px=20.0, wiggle=0.0), 50, m0=570, o=40.0, v5=20.0, q5=1e4, v30=22.0, q30=5e4)
    r = run(x).iloc[50]
    assert r.bad and r.open1 == pytest.approx(20.0, abs=0.2)


def test_hand_close_lc_and_pc():
    x = day(line(1, px=20.0, wiggle=0.0), 50, lc=20.5, c16=25.0, close0=25.0)
    assert run(x, hand=[('T1', 51, 'lc')]).close1.iloc[50] == 20.5
    assert run(x, hand=[('T1', 51, 'pc')]).close1.iloc[50] == pytest.approx(20.0)


def test_reading36_post_0935_first_trade_not_confirmed_by_half_hour():
    """First trade at or after 09:35 (m0 >= 575) must NOT be confirmed by the 09:35-10:00 average."""
    x = day(line(1, px=20.0, wiggle=0.0), 50, m0=576, o=32.0, v5=np.nan, q5=0.0, v30=31.0, q30=1e5, close0=20.0, lc=20.0, c16=20.0)
    assert run(x).bad.iloc[50]
