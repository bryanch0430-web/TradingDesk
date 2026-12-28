"""Tests on synthetic data. Run: pytest -q test_series.py"""

import re

import duckdb
import numpy as np
import pandas as pd
import pytest
from chain import assign_sid, attach_master, candidates, cut_runs, pick, siblings
from clean import BITS, WILD, close_sql, flags_sql, price_sql
from common import TEST, kind, norm, split_flag
from finalize import adj_table, apply_cuts, find_cuts
from spelling import RENAME, undotted
from splits import Rule, decide
from unresolved import select


@pytest.mark.parametrize(
    ('raw', 'want'),
    [
        ('BRK-B', 'BRK.B'),
        ('CMCSA', 'CMCS.A'),
        ('LEHMQ', 'LEHM.Q'),
        ('CB1', 'CB'),
        ('XYZ.OB', 'XYZ'),
        ('BAC-PB', 'BAC.PRB'),
        ('GOOGL', 'GOOGL'),
        ('aapl', 'AAPL'),
    ],
)
def test_norm(raw, want):
    assert norm(raw) == want


def test_kind_and_flags():
    assert split_flag('WHLR.D') == ('WHLR.D', '') and kind('WHLR.D') == 'other'
    assert [kind(s) for s in ('IBM', 'ARBA.D', 'BRK.B', 'C.PRF', 'XYZ.WS', 'ABC.WI', 'FFF.U', 'BPOP.M')] == [
        'plain',
        'plain',
        'class',
        'preferred',
        'warrant',
        'when-issued',
        'unit',
        'letter',
    ]
    assert split_flag('ARBA.D') == ('ARBA', 'D') and split_flag('BRK.B') == ('BRK.B', '')


def test_spelling_of_october_2017():
    around = {'HEI', 'HEI.A', 'ABR.PRA', 'CMCS.A', 'AB.CD', 'ABC.D', 'TIA'}
    inside = {'HEI', 'HEIA', 'ABRPR.A', 'CMCSA', 'ABCD', 'TIA', 'NEWCO'}
    assert undotted(inside, around) == {'HEIA': 'HEI.A', 'ABRPR.A': 'ABR.PRA', 'CMCSA': 'CMCS.A'}


def test_december_spelling():
    c = duckdb.connect()
    c.execute(
        "create table h as select * from (values ('CMCSA', date '2020-12-15'), ('CMCSA', date '2020-12-14'), "
        "('JPMpC', date '2020-12-18'), "
        "('BMYr', date '2020-12-18'), ('BRK.B', date '2020-12-18')) t(ticker, d)"
    )
    got = [x[0] for x in c.execute(f'select {RENAME} from h').fetchall()]
    assert got == ['CMCS.A', 'CMCSA', 'JPM.PRC', 'BMYr', 'BRK.B']


def test_exchange_test_symbols():
    s = pd.Series(
        ['ZVZZ.T', 'ZXZZ.T', 'ZTEST', 'ZVV', 'ZION', 'TEST', 'TESTX', 'ZZZZ', 'CTEST.A', 'OTC:GBTC', 'CBOE']
    )
    assert [bool(re.search(TEST, x)) for x in s] == [
        True,
        True,
        True,
        True,
        False,
        True,
        False,
        True,
        True,
        True,
        False,
    ]


# ---------------------------------------------------------------- splits


def row(pc, first, half, close, ld=0.0, mad=0.01, **k):
    vw = k.pop('vw', (half + close) / 2)
    d = {
        'pc': pc,
        'p0': first,
        'rf': np.log(pc / first),
        'r3': np.log(pc / half),
        'rc': np.log(pc / close),
        'rv': np.log(pc / vw),
        'ld': ld,
        'mad': mad,
        'mn': 300.0,
        'n': 300.0,
        'mdv': 1e7,
        'nprev': 20,
        'd_start': False,
        'link_day': False,
        'breadth': 0.01,
        'earn': False,
        'gap': 1,
        'kind': 'plain',
        'symbol': 'X',
        'close_ok': close,
    }
    d['r'] = float(np.median([d['rf'], d['r3'], d['rc']]))
    d['r2'] = d['r']
    return {**d, **k}


CASES = [
    ('2 for 1', row(80, 40.3, 40.1, 40.6, 0.2), 2.0),
    ('3 for 2', row(45, 30.1, 30.3, 29.8, 0.4), 1.5),
    ('5 for 4', row(50, 40.1, 40.2, 39.9, 0.1), 1.25),
    ('first print false', row(94, 51.2, 47.2, 47.7, -0.2), 2.0),
    ('1 for 10', row(0.50, 5.1, 4.9, 4.7, 0.5, 0.03), 0.1),
    ('1 for 7 on Nasdaq D', row(0.49, 3.3, 3.4, 3.5, 3.5, 0.03, d_start=True), 1 / 7),
    ('crash by half on heavy volume', row(40, 20.1, 19.9, 20.3, 3.5, 0.02), None),
    ('earnings fall of 20%', row(37, 29.7, 29.6, 29.1, 2.2, 0.03), None),
    ('bankruptcy', row(2.0, 0.5, 0.4, 0.3, 3.0, 0.08), None),
    ('buyout doubles the price', row(16, 31.9, 32.0, 32.0, 4.5, 0.03), None),
    ('no change after a false print', row(20, 10.0, 20.1, 20.0, 0.0), None),
    ('special dividend, no usual factor', row(20.24, 11.86, 11.9, 12.18, 0.3), None),
    ('previous close was false', row(27.5, 13.6, 13.5, 13.1, 0.8, r2=0.02), None),
    ('spin-off of 85%', row(15.07, 2.279, 2.279, 2.45, 0.66), None),
    ('liquid stock halves at twice the usual volume', row(81.75, 44.05, 43.0, 41.33, 2.04, 0.014), None),
    ('falls by a third after earnings', row(67, 46.98, 46.85, 40.89, 1.02, 0.024, earn=True), None),
    ('2 for 1 on an earnings day', row(59.76, 30.02, 30.1, 30.2, 0.19, earn=True), 2.0),
    ('drug refused, down 60%', row(17.72, 7.3, 7.21, 6.34, 0.76, 0.034), None),
    ('collapse during the day', row(8.96, 4.555, 7.99, 4.44, 0.02, vw=4.555), None),
    ('collapse, then a trading halt', row(16.33, 12.2, 12.2, 12.3, -0.2, n=40.0), None),
    ('fraud found, down 75%', row(26.2, 6.739, 6.739, 6.4, 1.645, 0.036), None),
    ('oil stock halves while the market gaps', row(14.1, 7.17, 7.13, 7.3, 0.52, 0.028, breadth=0.41), None),
    ('quiet fall in a market crash', row(17.52, 13.6, 13.7, 14.03, -0.23, 0.016, breadth=0.31), None),
    (
        '2 for 1 of a restless stock on a bad day',
        row(53.91, 26.23, 27.758, 27.45, 0.449, 0.028, breadth=0.028),
        2.0,
    ),
    ('2 for 1 while the market gaps', row(31.06, 14.81, 15.37, 14.6, -0.75, 0.01, breadth=0.31), 2.0),
    ('collapse overnight, opens late', row(71.13, 11.7, np.nan, 12.24, -0.66, 0.016, vw=11.9), None),
    ('false print at the close', row(28.47, 53.8, 31.6, 93.6, 0.68, 0.023), None),
    ('thin fund, false prints', row(13.61, 27.22, 27.22, 27.22, -0.9, 0.027, mn=2.0), None),
    ('cheap stock halves', row(4.0, 2.0, 2.0, 2.02, 1.0, 0.04), None),
]


@pytest.mark.parametrize(('name', 'r', 'want'), CASES, ids=[c[0] for c in CASES])
def test_split_rule(name, r, want):
    y = decide(pd.DataFrame([r]), Rule()).iloc[0]
    assert bool(y.split) == (want is not None), (name, y.why, y.factor)
    if want:
        assert y.factor == pytest.approx(want)


def test_unresolved_lists_the_special_dividend():
    x = decide(
        pd.DataFrame([row(20.24, 11.86, 11.9, 12.18, 0.3), row(37, 29.7, 29.6, 29.1, 2.2, 0.03)]), Rule()
    )
    assert select(x).index.tolist() == [0]


# ---------------------------------------------------------------- open and close


def bars(rows, half=False, q16=1000):
    """rows: (o, m0, v5, q5, v30, lc, c16, hi, lo, dv, vol); 20 quiet days at 10 dollars come first."""
    quiet = (10, 570, 10, 5000, 10, 10, 10, 10.1, 9.9, 1e6, 1e5)
    c = duckdb.connect()
    d = pd.DataFrame(
        [quiet] * 20 + rows, columns=['o', 'm0', 'v5', 'q5', 'v30', 'lc', 'c16', 'hi', 'lo', 'dv', 'vol']
    )
    d['sid'], d['si'], d['n'], d['half'] = 1, np.arange(1, len(d) + 1), 300, half
    d['q16'] = q16
    c.register('d0', d)
    q = f"""with w as (select *, {WILD} wild from d0), a as (select *, {close_sql()} close_ok from w),
        {price_sql()} select si, open_ok, close_ok, {flags_sql()} flags from r order by si"""
    return c.execute(q).df().iloc[20:].reset_index(drop=True)


def test_open_rule():
    r = bars([(10.1, 570, 10.1, 5000, 10.1, 10.1, 10.1, 10.2, 10, 1e6, 1e5)])
    assert r.open_ok[0] == 10.1 and r['flags'][0] == 0
    r = bars([(20.0, 570, 10.1, 5000, 10.1, 10.1, 10.1, 20, 10, 1e6, 1e5)])  # false first print
    assert r.open_ok[0] == 10.1 and r['flags'][0] & BITS['OPEN_VWAP']
    r = bars([(8.0, 570, 7.9, 90000, 7.8, 7.7, 7.7, 8.1, 7.5, 9e6, 1.15e6)])  # real gap on volume
    assert r.open_ok[0] == 8.0
    r = bars([(5.0, 570, 5.0, 100, 10, 10, 10, 10.1, 5, 1e6, 1e5)])  # jump on next to no volume
    assert np.isnan(r.open_ok[0]) and r['flags'][0] & BITS['OPEN_BAD']
    r = bars([(10.0, 580, None, None, 10, 10, 10, 10.1, 9.9, 1e6, 1e5)])  # first trade at 09:40
    assert np.isnan(r.open_ok[0]) and r['flags'][0] & BITS['OPEN_LATE']


def test_open_uses_nothing_after_0935():
    a = bars([(10.1, 570, 10.1, 5000, 10.1, 10.1, 10.1, 10.2, 10, 1e6, 1e5)])
    b = bars([(10.1, 570, 10.1, 5000, 3.0, 3.0, 3.0, 10.2, 3.0, 9e7, 2e7)])
    assert a.open_ok[0] == b.open_ok[0]


def test_close_rule():
    q = (10, 570, 10, 5000, 10)
    r = bars(
        [
            (*q, 10.0, 10.05, 10.1, 9.9, 1e6, 1e5),
            (*q, 10.0, 12.0, 10.1, 9.9, 1e6, 1e5),
            (*q, 20.0, 10.0, 20.0, 9.9, 1e6, 1e5),
            (*q, 10.0, None, 10.1, 9.9, 1e6, 1e5),
            (*q, None, 10.2, None, None, 1e6, 1e5),
        ]
    )
    assert r.close_ok.tolist() == [10.05, 10.0, 10.0, 10.0, 10.2]
    f = r['flags'].tolist()
    assert f[1] & BITS['CLOSE_LAST'] and f[3] & BITS['CLOSE_NO16'] and f[4] & BITS['CLOSE_ONLY16']


def test_close_rule_weighs_the_volume_at_16():
    q = (10, 570, 10, 5000, 10)
    near, far = (*q, 10.0, 10.05, 10.1, 9.9, 1e6, 1e5), (*q, 10.0, 10.8, 10.1, 9.9, 1e6, 1e5)
    false = (*q, 10.0, 290.0, 10.1, 9.9, 1e6, 1e5)
    assert bars([near, far, false], q16=1000).close_ok.tolist() == [10.05, 10.0, 10.0]
    assert bars([near, far, false], q16=10).close_ok.tolist() == [10.0, 10.0, 10.0]  # next to no volume
    assert bars([near, far, false], q16=30000).close_ok.tolist() == [10.05, 10.8, 10.0]  # an auction


def test_half_day_close():
    q = (10, 570, 10, 5000, 10)
    late = (*q, 8.1, None, 10.1, 8.1, 1e6, 1e5)  # one thin print at 15:40 after the 13:00 close
    drift = (*q, 9.9, None, 10.2, 9.85, 1e6, 1e5)
    wide = (*q, 8.1, None, 10.1, 7.0, 1e6, 1e5)  # the false prints themselves widen the range
    r = bars([late, drift, wide], half=True)
    assert r.close_ok.tolist() == [10.0, 9.9, 10.0] and r['flags'][0] & BITS['CLOSE_VWAP']
    assert bars([late]).close_ok.tolist() == [8.1]
    spoiled = (*q[:4], 90.0, 10.1, None, 999.0, 9.9, 5e6, 1e5)  # a false print at 999 in the VWAP
    assert bars([spoiled], half=True).close_ok.tolist() == [10.1]


# ---------------------------------------------------------------- chain

DAY = pd.bdate_range('2010-01-01', periods=400)


def run(rid, t, sa, sz, fp0, c1, mdv=1e6):
    return {
        'rid': rid,
        't': t,
        'run': 1,
        'a': DAY[sa],
        'z': DAY[sz],
        'sa': sa,
        'sz': sz,
        'n': sz - sa + 1,
        'fp0': fp0,
        'c1': c1,
        'mdv0': mdv,
        'mdv1': mdv,
        'mdv': mdv,
    }


def pairs(ta, tb):
    return pd.DataFrame([{'ta': ta, 'tb': tb, 'lo': DAY[0], 'hi': DAY[-1], 'ev': 'M'}])


def linked(b):
    r = pd.DataFrame([run(0, 'OLD', 1, 100, 10, 20.0), b])
    k = pick(candidates(r, pairs('OLD', 'NEW')))
    return assign_sid(r, list(zip(k.rid_a, k.rid_b, strict=True))).tolist()


def test_chain_links_only_continuous_prices():
    assert linked(run(1, 'NEW', 101, 200, 20.3, 25)) == [1, 1]
    assert linked(run(1, 'NEW', 101, 200, 45.0, 25, 1e8)) == [1, 2]  # price and volume both jump
    assert linked(run(1, 'NEW', 101, 200, 200.0, 25)) == [1, 1]  # 1 for 10 together with the new name
    assert linked(run(1, 'NEW', 140, 200, 20.3, 25)) == [1, 2]  # gap
    assert linked(run(1, 'OTHER', 101, 200, 20.3, 25)) == [1, 2]  # no evidence of identity


def test_cut_run_gives_two_numbers():
    r = pd.DataFrame([run(0, 'T', 1, 200, 25, 30)])
    cut, new = cut_runs(
        r, pd.DataFrame([{'rid_b': 0, 'si': 100, 'ps': 99, 'd': DAY[100], 'pc': 25.0, 'fp': 24.9}])
    )
    assert len(cut) == 2 and len(new) == 1 and sorted(assign_sid(cut, [])) == [1, 2]


def test_siblings():
    assert siblings('BWIN.A', 'BWIN.B') and siblings('FOX', 'FOXA')
    assert not siblings('BPOP', 'BPOP.M') and not siblings('BK', 'BNY') and not siblings('T', 'TE')


def test_master_id_goes_to_the_security_with_the_company_number():
    ch = pd.DataFrame(
        {
            'sid': [1, 2],
            'symbol': ['CB', 'ACE'],
            'kind': 'plain',
            'first_d': DAY[0],
            'last_d': DAY[300],
            'mdv': [9e7, 8e7],
        }
    )
    base = {'exchange': 'NYSE', 'category': 'Domestic Common Stock', 'first': DAY[0], 'last': DAY[399]}
    nm = pd.DataFrame(
        [
            {'permaticker': 7, 'cik': 896159.0, 'sym': 'CB', 'own': True, 'name': 'CHUBB LTD', **base},
            {'permaticker': 7, 'cik': 896159.0, 'sym': 'ACE', 'own': False, 'name': 'CHUBB LTD', **base},
            {'permaticker': 8, 'cik': 20171.0, 'sym': 'CB', 'own': True, 'name': 'CHUBB CORP', **base},
        ]
    )
    g = attach_master(ch, nm, pd.Series({1: 20171, 2: 896159})).set_index('sid')
    assert g.permaticker[1] == 8 and g.permaticker[2] == 7


# ---------------------------------------------------------------- adjustment


def test_adj_is_forward_only():
    ch = pd.DataFrame({'sid': [1], 'sa': [1], 'sz': [100]})
    s = pd.DataFrame({'sid': [1, 1], 'si': [20, 60], 'factor': [2.0, 0.1]})
    a = adj_table(ch, s)
    at = [float(a[(a.lo <= i) & (a.hi >= i)].adj.iloc[0]) for i in (1, 19, 20, 59, 60, 100)]
    assert at == pytest.approx([1, 1, 2, 2, 0.2, 0.2])
    early = adj_table(ch, s.iloc[:1])
    assert early[early.lo < 60].adj.tolist() == a[a.lo < 60].adj.tolist()


def test_unexplained_jump_cuts_the_series():
    ch = pd.DataFrame(
        {'sid': [1], 'symbol': ['PBCP'], 'sa': [1], 'sz': [100], 'link': [''], 'permaticker': [5.0]}
    )
    x = decide(pd.DataFrame([row(48.4, 10.75, 11, 11.5, 5.1, d_start=True)]), Rule()).assign(
        sid=1, si=10, d=DAY[10]
    )
    cuts = find_cuts(x, ch)
    assert cuts.cut.tolist() == ['D']
    out = apply_cuts(ch, cuts)
    assert out[['sid', 'sa', 'sz']].to_numpy().tolist() == [[1, 1, 9], [2, 10, 100]]
