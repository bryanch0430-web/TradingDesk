"""Synthetic price files and chains: identity of the symbol, share class, no look ahead, series ends."""

import cal
import chain as chain_module
import events
import numpy as np
import pandas as pd
import pytest
import symbols
from delist import add_company, classify, doubtful_takeover, ended, evidence

DAY = cal.days()


def ix(d: str) -> int:
    return int(np.searchsorted(DAY, np.datetime64(d)))


def chain_rows(rows: list[tuple]) -> pd.DataFrame:
    """rows: sid, symbol, first day, last day, permaticker, cik_master, cik_zip, category."""
    d = pd.DataFrame(
        rows, columns=['sid', 'symbol', 'a', 'z', 'permaticker', 'cik_master', 'cik_zip', 'category']
    )
    d['s0'], d['s1'] = d.a.map(ix), d.z.map(ix)
    d['key'] = d.symbol.str.replace('.', '', regex=False)
    d['exchange'], d['name'], d['kind'] = 'NYSE', d.symbol, 'plain'
    d['permaticker'] = d.permaticker.astype('string')
    d['sid_p2'], d['inner'] = d.sid, False
    return d.astype({'cik_master': float, 'cik_zip': float}).drop(columns=['a', 'z'])


def event_rows(rows: list[tuple]) -> pd.DataFrame:
    """rows: cik, zkey, mkey, perma, as_of, day."""
    d = pd.DataFrame(rows, columns=['cik', 'zkey', 'mkey', 'perma', 'as_of', 'day'])
    return d.assign(eid=range(len(d)), cik=d.cik.astype(float), at=d.day.map(ix)).drop(columns='day')


def best(ev: pd.DataFrame, ch: pd.DataFrame, dv: dict[int, float] | None = None) -> list[str]:
    c = symbols.candidates(ev, ch)
    return events.pick(c.assign(dv60=c.sid.map(dv or {}).fillna(0.0))).symbol.tolist()


PLAIN, FIRST, SECOND = (
    'Domestic Common Stock',
    'Domestic Common Stock Primary Class',
    'Domestic Common Stock Secondary Class',
)


def test_key():
    assert [symbols.key(x) for x in ('brk-b', 'CMCSA', 'CBKM.OB', 'CMS.B')] == [
        'BRKB',
        'CMCSA',
        'CBKM',
        'CMSB',
    ]
    assert [symbols.key(x) for x in ('SCE-PN', 'ETI-P', 'QSP.UN', None, '')] == [''] * 5


def test_carried_back_ticker_of_another_company_is_not_used():
    # Company 1 traded as OLDA and took over the symbol T of company 2 in December 2005.
    ch = chain_rows(
        [
            (10, 'OLDA', '2004-01-02', '2005-11-30', '901', 1, 1, PLAIN),
            (10, 'T', '2005-12-01', '2006-12-29', '901', 1, 1, PLAIN),
            (20, 'T', '2004-01-02', '2005-11-18', '902', 2, 1, PLAIN),
        ]
    )
    ev = event_rows([(1, 'T', 'T', '901', False, '2005-04-20'), (1, 'T', 'T', '901', True, '2006-04-20')])
    assert best(ev, ch) == ['OLDA', 'T']


def test_present_ticker_used_earlier_by_another_filer_is_rejected():
    # The master files company 1 under its present ticker NEW, which belonged to filer 2 in 2005.
    ch = chain_rows(
        [
            (10, 'OLD', '2004-01-02', '2006-12-29', None, None, 1, None),
            (20, 'NEW', '2004-01-02', '2006-12-29', '901', 1, 2, PLAIN),
        ]
    )
    assert best(event_rows([(1, 'OLD', 'NEW', '901', True, '2005-04-20')]), ch) == ['OLD']


def test_most_traded_class_wins_and_other_companies_do_not():
    ch = chain_rows(
        [
            (10, 'XX.A', '2004-01-02', '2006-12-29', '901', 1, 1, FIRST),
            (11, 'XX.B', '2004-01-02', '2006-12-29', '902', 1, None, SECOND),
            (12, 'ZZ', '2004-01-02', '2006-12-29', '903', 3, 3, SECOND),
        ]
    )
    ev = event_rows([(1, 'XXA', 'XXB', '902', True, '2005-04-20')])
    assert best(ev, ch, {10: 5.0, 11: 9.0, 12: 99.0}) == ['XX.B']
    assert best(ev, ch, {10: 9.0, 11: 5.0, 12: 99.0}) == ['XX.A']


def test_equal_evidence_for_two_companies_is_marked():
    c = pd.DataFrame(
        {
            'eid': [0, 0, 1],
            'sid': [1, 2, 1],
            'rank': [3, 3, 5],
            'dv60': [1.0, 2.0, 0.0],
            'category': [PLAIN] * 3,
            'cik_master': [1.0, 2.0, 1.0],
            'permaticker': ['1', '2', '1'],
            'symbol': ['AA', 'BB', 'AA'],
        }
    )
    assert events.pick(c).margin.tolist() == [0, 99]


@pytest.fixture
def price_files(tmp_path, monkeypatch):
    """One symbol, one bar a day, dollar volume 100; the bar of 2005-04-22 is missing."""
    ch = chain_rows([(10, 'AAA', '2004-01-02', '2006-12-29', '901', 1, 1, PLAIN)])
    monkeypatch.setattr(chain_module, 'load_bars', lambda: ch)

    def write(dv_after: float) -> None:
        for m in pd.period_range('2004-09', '2005-12', freq='M'):
            d = DAY[
                (DAY.astype('datetime64[M]') == np.datetime64(str(m))) & (DAY != np.datetime64('2005-04-22'))
            ]
            dv = np.where(d > np.datetime64('2005-04-20'), dv_after, 100.0)
            x = pd.DataFrame(
                {'ticker': 'AAA', 'd': d.astype('datetime64[us]'), 'dv': dv, 'o': 1.0, 'lc': 1.0}
            )
            x.assign(c16=np.nan, d=x.d.dt.date).to_parquet(tmp_path / f'd_{m}.parquet')

    def files(first='2004-01', last='2020-12'):
        return [f.as_posix() for f in sorted(tmp_path.glob('d_*.parquet')) if first <= f.stem[2:] <= last]

    monkeypatch.setattr(symbols, 'hf_files', files)
    return write


def test_dollar_volume_never_sees_later_days(price_files):
    q = pd.DataFrame({'eid': [0], 'sid': [10], 'base': [ix('2005-04-20')]})
    price_files(100.0)
    a = symbols.dollar_volume(q)
    price_files(1e9)
    b = symbols.dollar_volume(q)
    pd.testing.assert_frame_equal(a, b)
    assert a.dv60[0] == 100 and a.n60[0] == 60 and a.has_base[0]


def test_existence_is_boolean_and_finds_the_hole(price_files):
    price_files(100.0)
    b = ix('2005-04-20')
    q = pd.DataFrame({'eid': [0, 1], 'sid': 10, 'base': [b, b - 1], 'r': [b + 1, b], 'entry': [b + 2, b + 1]})
    x = symbols.exists_after(q).sort_values('eid')
    assert x.columns.tolist() == ['eid', 'sid', 'has_r', 'has_entry']
    assert x.has_r.tolist() == [True, True] and x.has_entry.tolist() == [False, True]


def test_two_filers_on_one_security():
    d = pd.DataFrame(
        {
            'sid': [1, 1, 1, 1, 2, 2],
            'cik': [7, 8, 7, 8, 5, 6],
            'accession': list('abcdef'),
            'accepted_ny': pd.to_datetime(
                ['2010-01-20', '2010-02-25', '2010-04-20', '2010-07-20', '2010-01-05', '2010-04-05']
            ),
            'rank': [9, 3, 9, 3, 7, 9],
        }
    )
    x = events.cross_filer(d)
    # filer 8 is wrong while 7 reports on both sides; 5 -> 6 is a change of number, not a conflict
    assert x.sid_conflict.tolist() == [False, True, False, False, False, False]


def test_series_end_reasons():
    ch = chain_rows(
        [
            (1, 'DEAL', '2004-01-02', '2006-03-31', '1', 101, 101, PLAIN),
            (2, 'BUST', '2004-01-02', '2006-03-31', '2', 102, 102, PLAIN),
            (3, 'PAPER', '2004-01-02', '2006-03-31', '3', 103, 103, PLAIN),
            (4, 'THIN', '2004-01-02', '2006-03-31', '4', 104, 104, PLAIN),
            (5, 'THIN', '2006-06-01', '2010-12-31', '4', 104, 104, PLAIN),
            (6, 'NONE', '2004-01-02', '2006-03-31', '6', 106, 106, PLAIN),
            (7, 'LIVE', '2004-01-02', '2010-12-31', '7', 107, 107, PLAIN),
        ]
    )
    items = pd.DataFrame(
        [
            (101, '8-K', '2006-04-03', '2.01,3.01,5.01'),
            (102, '8-K', '2006-04-03', '1.03,2.01'),
            (103, '425', '2005-12-01', ''),
            (103, '25-NSE', '2006-04-05', ''),
            (106, '8-K', '2006-05-15', '5.01'),
            (106, '8-K', '2005-11-15', '1.03'),
        ],
        columns=['cik', 'form', 'filed', 'items'],
    )
    ev = pd.DataFrame(
        {
            'sid': pd.array([1], 'Int64'),
            'cik': [101],
            'sid_conflict': [False],
            'category': [PLAIN],
            'exchange': ['NYSE'],
            'permaticker': ['1'],
            'accepted_utc': pd.to_datetime(['2006-02-01'], utc=True),
            'accepted_ny': pd.to_datetime(['2006-02-01']),
            'base_date': pd.to_datetime(['2006-01-31']),
        }
    )
    d = classify(evidence(add_company(ended(ch, int(ch.s1.max())), ev, ch), items)).set_index('symbol')
    assert 'LIVE' not in d.index
    assert d.reason.to_dict() == {
        'DEAL': 'acquisition',
        'BUST': 'bankruptcy',
        'PAPER': 'acquisition_docs',
        'THIN': 'unknown',
        'NONE': 'unknown',
    }
    assert d.end_type.to_dict()['THIN'] == 'gap' and d.end_type.drop('THIN').eq('ended').all()
    assert d.payoff.to_dict() == {'DEAL': 1.0, 'BUST': 0.7, 'PAPER': 1.0, 'THIN': 1.0, 'NONE': 0.7}


def test_vendor_spelling_windows_are_joined():
    rows = [
        (10, 'ZZ.A', '2004-01-02', '2017-10-18', '1', 1, None, FIRST),
        (20, 'ZZA', '2017-10-19', '2017-11-03', None, None, None, None),
        (30, 'ZZ.A', '2017-11-06', '2020-12-31', '1', 1, None, FIRST),
        (40, 'ZZA', '2020-04-29', '2020-04-30', None, None, None, None),
        (50, 'YY', '2004-01-02', '2017-10-18', '5', 5, None, PLAIN),  # another company takes the letters
        (60, 'YY', '2017-11-06', '2020-12-31', '6', 6, None, PLAIN),
        (70, 'WW', '2004-01-02', '2010-03-01', None, None, None, PLAIN),  # no window here
        (80, 'WW', '2010-03-12', '2020-12-31', None, None, None, PLAIN),
        (90, 'VV.A', '2004-01-02', '2017-10-18', '9', 9, None, FIRST),  # the chain goes on with class B
        (91, 'VV.B', '2004-01-02', '2017-10-18', '8', 9, None, SECOND),
        (92, 'VV.A', '2017-11-06', '2020-12-31', '9', 9, None, FIRST),
        (90, 'VV.B', '2017-11-06', '2020-12-31', '9', 9, None, FIRST),
    ]
    d = chain_module.join_spellings(chain_rows(rows).drop(columns=['sid_p2', 'inner']))
    v = d[d.symbol.str.startswith('VV')]
    assert v.groupby('symbol').sid.nunique().tolist() == [1, 1] and v.sid.nunique() == 2
    d = d.drop(v.index).set_index('sid_p2')
    assert d.sid.to_dict() == {10: 10, 20: 10, 30: 10, 40: 10, 50: 50, 60: 60, 70: 70, 80: 80}
    assert d.index[d.inner].tolist() == [40]
    assert d.category[20] == FIRST and d.cik_master[20] == 1


def test_ticker_observed_that_day_beats_a_spin_off_that_takes_the_symbol():
    # AA until 2016-10-31, then ARNC, which the master lists as a preferred stock; AA goes to the spin-off
    ch = chain_rows(
        [
            (1, 'AA', '2004-01-02', '2020-12-31', '901', 1, 1, FIRST),
            (2, 'ARNC', '2016-11-01', '2020-12-31', '902', 1, 1, 'Domestic Preferred Stock'),
        ]
    )
    ev = event_rows(
        [(1, 'AA', 'HWM', '901', True, '2016-04-08'), (1, 'ARNC', 'HWM', '901', True, '2017-04-25')]
    )
    assert best(ev, ch) == ['AA', 'ARNC']


@pytest.mark.parametrize(
    ('own', 'sibling', 'number', 'chosen'),
    [
        ('GOOG', 'GOOGL', '901', 'GOOGL'),  # a real second class with more volume, same number in the chain
        ('UA', 'UAA', '902', 'UAA'),
        ('BF.A', 'BF.B', '902', 'BF.B'),
        ('RDI', 'CDL', '902', 'RDI'),  # a fund that the master files under the company
        ('NRCI', 'NRC', '901', 'NRCI'),  # another company's symbol, listed under this one today
    ],
)
def test_only_a_real_class_of_the_company_competes(own, sibling, number, chosen):
    span = ('2004-01-02', '2020-12-31')
    ch = chain_rows([(1, own, *span, '901', 1, 1, FIRST), (2, sibling, *span, number, 1, None, SECOND)])
    ev = event_rows([(1, own, own, '901', True, '2016-04-08')])
    assert best(ev, ch, {1: 5.0, 2: 9.0}) == [chosen]


def test_symbol_that_rests_on_present_day_lists_is_unproven():
    d = pd.DataFrame(
        [
            ('AXST', 'as_of', 'AFT', 5),  # a fund with a later name of the company
            ('LBTY', 'as_of', 'LBTY.K', 2),  # the ticker plus its class letter
            ('SXCI', 'as_of', 'CTRX', 10),  # this filer was seen with that security on another day
            ('NUAN', 'carried_back', 'SSFT', 5),  # the later ticker of the company, carried back
            (None, None, 'POT', 2),  # no ticker known: the master is all there is
        ],
        columns=['zip_ticker', 'ticker_confidence', 'symbol', 'rank_best'],
    )
    assert events.unproven(d).tolist() == [True, False, False, False, False]


def test_takeover_item_beside_a_notice_needs_papers_or_a_closing_day():
    names = ['d_201', 'd_501', 'd_301', 'd_docs', 'd_425']
    rows = [
        (-105, None, 4, None, None),  # sale of a business before a failure
        (2, None, 2, None, None),  # closing: both on one day after the last trade
        (-60, None, -15, -100, None),  # merger papers exist
        (0, 0, 0, None, None),  # both items
        (1, None, None, None, None),  # no notice at all
        (None, -80, -8, None, None),  # change of control, then removal
    ]
    d = pd.DataFrame(rows, columns=names).astype('Int64')
    assert doubtful_takeover(d).tolist() == [True, False, False, False, False, True]


def test_bars_are_looked_up_without_the_dot_inside_the_windows_only():
    rows = [
        (1, 'ZZ.A', '2004-01-02', '2020-12-31', '1', 1, None, FIRST),
        (2, 'YY.A', '2004-01-02', '2019-12-31', '2', 2, None, FIRST),
        (3, 'YYA', '2010-01-04', '2020-12-31', '3', 3, None, PLAIN),  # a company of its own
    ]
    b = chain_module.spellings(chain_rows(rows))
    x = b[b.symbol.eq('ZZA')]
    assert x.s0.tolist() == [ix('2017-10-18'), ix('2020-04-28'), ix('2020-12-15')]
    assert x.s1.tolist()[:2] == [ix('2017-11-06'), ix('2020-05-01')] and x.sid.eq(1).all()
    assert b[b.symbol.eq('YYA')].sid.tolist() == [3]
