"""Made-up rows only: symbols, words of the day, base session, share class, series ends, format page."""

import json
import re

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

import cal
import delist
import events
import mapping
import summary
import words

DAY = cal.days()
PLAIN, FIRST, SECOND = (
    'Domestic Common Stock',
    'Domestic Common Stock Primary Class',
    'Domestic Common Stock Secondary Class',
)


def ix(d: str) -> int:
    return int(np.searchsorted(DAY, np.datetime64(d)))


def utc(s: str) -> pd.Timestamp:
    return pd.Timestamp(s, tz='America/New_York').tz_convert('UTC')


# ------------------------------------------------------------------------------------------------ words
def test_keys_of_symbols():
    assert [mapping.key(x) for x in ('brk-b', 'CMCSA', 'CBKM.OB', 'CMS.B')] == ['BRKB', 'CMCSA', 'CBKM', 'CMSB']
    assert [mapping.key(x) for x in ('SCE-PN', 'ETI-P', 'QSP.UN', None, '')] == [''] * 5


def test_class_letters():
    assert mapping.same_letters('GOOG', 'GOOGL') and mapping.same_letters('FOX', 'FOXA')
    assert mapping.same_letters('BF.A', 'BF.B') and not mapping.same_letters('CDL', 'RDI')


def test_exchange_word():
    assert words.exchange_word('NYSEMKT', 'ABCD') == 'AMEX'
    assert words.exchange_word('NASDAQ', 'F') == 'NASDAQ'
    assert [words.exchange_word('OTC', x) for x in ('BSC', 'LEHM', 'CMG.B')] == ['NYSE', 'NASDAQ', 'NYSE']


def test_partnership_by_the_name_of_the_day():
    former = json.dumps([{'name': 'KKR & Co. L.P.', 'from': '2010-01-01T00', 'to': '2018-07-02T00'}])
    table = pd.DataFrame({'cik': [1], 'name': ['KKR & Co. Inc.'], 'former': [former], 'inc': ['DE'], 'seat': ['NY']})
    c = words.Companies(table)
    assert c.word(1, '2015-01-02', 'common') == 'partnership' and c.word(1, '2019-01-02', 'common') == 'common'
    assert c.word(1, '2015-01-02', 'fund') == 'fund' and c.word(None, '2015-01-02', 'common') == 'common'


def test_canadian_by_incorporation_not_by_seat():
    table = pd.DataFrame({'cik': [1, 2, 3], 'name': list('abc'), 'former': ['[]'] * 3})
    c = words.Companies(table.assign(inc=['A1', 'DE', ''], seat=['WA', 'A6', 'A6']))
    assert [c.word(i, '2010-01-04', 'common') for i in (1, 2, 3)] == ['canadian', 'common', 'canadian']


def test_bdc_is_fund_until_withdrawal():
    table = pd.DataFrame(
        {
            'cik': [1, 2],
            'name': ['BDC A', 'BDC B'],
            'former': ['[]', '[]'],
            'inc': ['DE', 'DE'],
            'seat': ['NY', 'NY'],
            'bdc_first': ['2008-03-01', '2006-01-10'],
            'bdc_exit_last': [None, '2012-06-01'],
        }
    )
    c = words.Companies(table)
    assert c.word(1, '2008-02-29', 'common') == 'common'
    assert c.word(1, '2008-03-01', 'common') == 'fund'
    assert c.word(2, '2010-01-04', 'common') == 'fund'
    assert c.word(2, '2012-06-01', 'common') == 'common'


def test_mode_goes_to_the_later_word():
    assert words.mode_later(['partnership', 'common']) == 'common'
    assert words.mode_later(['partnership', 'partnership', 'common']) == 'partnership'


# ----------------------------------------------------------------------------------------------- events
@pytest.mark.parametrize(
    ('accepted', 'last_close'),
    [
        ('2015-03-04 07:00', '2015-03-03'),
        ('2015-03-04 15:59', '2015-03-03'),
        ('2015-03-04 16:00', '2015-03-03'),  # at the close itself: not strictly before
        ('2015-03-04 16:01', '2015-03-04'),
        ('2015-03-07 10:00', '2015-03-06'),
        ('2015-11-27 13:30', '2015-11-27'),  # short day, close at 13:00
    ],
)
def test_last_close_before(accepted, last_close):
    d = pd.DataFrame({'acceptance': [utc(accepted)], 'filing_date': [pd.Timestamp(accepted[:10])]})
    assert str(DAY[events.last_close_before(d)[0]]) == last_close


def test_base_session():
    def b(accepted, report, filed=None):
        t = utc(accepted) if accepted else pd.NaT
        d = pd.DataFrame(
            {'acceptance': pd.to_datetime([t], utc=True), 'filing_date': [pd.Timestamp(filed or accepted[:10])]}
        )
        d['report_date'] = pd.to_datetime([report])
        d['k'] = events.last_close_before(d)
        return str(DAY[events.base_session(d)[0]])

    assert b('2015-03-04 17:00', '2015-03-04') == '2015-03-04'
    assert b('2015-03-04 07:00', '2015-03-03') == '2015-03-02'  # reported the evening before
    assert b('2015-03-04 17:00', '2015-03-02') == '2015-03-04'  # two sessions: stale, left to the programs
    assert b(None, '2015-03-04', '2015-03-04') == '2015-03-04'  # no header time: after the close of the filing date


def stocks(rows: list[tuple]) -> pd.DataFrame:
    """sid, symbol, first day, last day, permaticker, cik_master, cik_zip, category"""
    d = pd.DataFrame(rows, columns=['sid', 'symbol', 'a', 'z', 'permaticker', 'cik_master', 'cik_zip', 'category'])
    d['s0'], d['s1'] = d.a.map(ix), d.z.map(ix)
    d['key'] = d.symbol.str.replace('.', '', regex=False)
    d['exchange'], d['name'], d['kind'] = 'NYSE', d.symbol, 'plain'
    return d.astype({'cik_master': float, 'cik_zip': float, 'permaticker': 'string'}).drop(columns=['a', 'z'])


def rows_of(rows: list[tuple]) -> pd.DataFrame:
    """cik, key of the ticker, observed on that day, day"""
    d = pd.DataFrame(rows, columns=['cik', 'zkey', 'as_of', 'day']).assign(mkey='', perma='')
    return d.assign(eid=range(len(d)), cik=d.cik.astype(float), at=d.day.map(ix)).drop(columns='day')


def test_the_class_with_the_higher_volume_wins_even_with_another_company_number():
    ch = stocks(
        [
            (1, 'GOOG', '2014-04-03', '2020-12-31', '9', 50, 10, SECOND),
            (2, 'GOOGL', '2014-04-03', '2017-10-18', '9', 50, 50, FIRST),
        ]
    )
    c = mapping.candidates(rows_of([(10, 'GOOG', True, '2014-07-16')]), ch).assign(sister=False)
    assert c.sid.tolist() == [1]
    c = pd.concat([c, events.sisters(c, ch)], ignore_index=True)
    assert events.pick(c.assign(med=c.sid.map({1: 5.0, 2: 6.0}))).sid.tolist() == [2]
    assert events.pick(c.assign(med=c.sid.map({1: 6.0, 2: 5.0}))).sid.tolist() == [1]


def test_a_note_of_the_company_is_no_class():
    ch = stocks(
        [
            (1, 'RDI', '2004-01-02', '2020-12-31', '9', 10, 10, FIRST),
            (2, 'CDL', '2004-01-02', '2020-12-31', '9', 10, None, SECOND),
        ]
    )
    c = mapping.candidates(rows_of([(10, 'RDI', True, '2010-03-01')]), ch).assign(sister=False)
    assert events.pick(c.assign(med=c.sid.map({1: 1.0, 2: 9.0}))).sid.tolist() == [1]


def test_a_listed_company_keeps_its_filing():
    d = pd.DataFrame(
        {'cik': [5, 6, 7], 'accession': ['a', 'a', 'b'], 'sid': [np.nan, np.nan, 1], 'refused': ['', 'hand', '']}
    )
    d['rank_best'], d['med'] = np.nan, np.nan
    chain = pd.DataFrame({'base': ['common'], 'cik_zip': [6.0], 'cik_master': [np.nan]})
    x = events.one_per_accession(events.only_listed(d, chain))
    assert sorted(x.cik) == [6, 7]  # 5 never had a stock, although it has the lower number


def test_two_companies_on_one_filing():
    d = pd.DataFrame({'cik': [1, 2], 'accession': ['a', 'a'], 'sid': [11, 12], 'refused': ['', '']})
    x = events.one_per_accession(d.assign(rank_best=[28, 28], med=[1.0, 2.0]))
    assert x.cik.tolist() == [2]


def test_late_report_letter():
    assert [events.bare(x) for x in ('ABCD.E', 'ULTE.Q', 'BRK.B', 'ED')] == ['ABCD', 'ULTE', 'BRK.B', 'ED']


# ----------------------------------------------------------------------------------------------- delist
def end_rows(**filings) -> pd.DataFrame:
    kinds = ('d_103', 'd_201', 'd_501', 'd_301', 'd_docs', 'd_425', 'd_25', 'd_15')
    d = pd.DataFrame({k: [filings.get(k, np.nan)] for k in kinds})
    return d.assign(cik=1.0, how=filings.get('how', ''), off_list=filings.get('off_list', False))


@pytest.mark.parametrize(
    ('filings', 'reason'),
    [
        ({'d_201': 1, 'd_301': 1, 'd_docs': -60, 'd_25': 1}, 'takeover'),
        ({'d_103': -30, 'd_docs': -60, 'd_201': 1, 'd_25': 1}, 'takeover'),  # reading 25
        ({'d_103': 0, 'd_301': 2}, 'bankruptcy'),
        ({'d_103': 0, 'how': 'gap'}, 'bankruptcy'),
        ({'d_301': -5}, 'cause'),
        ({'d_301': -5, 'd_201': -90}, 'cause'),  # sale of a business, then removal
        ({'d_301': -5, 'how': 'renamed'}, 'takeover'),  # reading 22
        ({'d_301': -5, 'how': 'gap'}, 'takeover'),
        ({'d_301': -5, 'how': 'gap', 'off_list': True}, 'cause'),  # only over the counter afterwards
        ({'d_25': 3}, 'unknown'),
        ({}, 'unknown'),
    ],
)
def test_reason_of_an_end(filings, reason):
    assert delist.classify(end_rows(**filings)).reason.tolist() == [reason]


def test_how_a_company_trades_on():
    chain = pd.DataFrame(
        [
            (1, 'AAA', '2005-01-03', '2006-01-31', '1'),
            (2, 'AAB', '2006-02-01', '2010-01-29', '1'),  # another symbol the next day
            (3, 'CCC', '2005-01-03', '2006-01-31', '3'),
            (4, 'CCC', '2006-06-01', '2006-12-29', '3'),  # the same symbol, later renamed
            (4, 'CCD', '2007-01-03', '2010-01-29', '3'),
            (5, 'EEE', '2005-01-03', '2006-01-31', '5'),
            (6, 'EEE', '2006-03-01', '2010-01-29', '6'),  # the symbol of another company
        ],
        columns=['sid', 'symbol', 'a', 'z', 'permaticker'],
    )
    chain['s0'], chain['s1'], chain['sid0'], chain['name'] = chain.a.map(ix), chain.z.map(ix), chain.sid, ''
    sec = pd.DataFrame({'sid': range(1, 7), 'cik': [1.0, 1, 3, 3, 5, 6], 'category': 'common', 'exchange': 'NYSE'})
    d = delist.ends(chain, sec.assign(src='', n_events=0))
    how = delist.goes_on(d, chain, sec).set_index('sid').how
    assert how.loc[[1, 3, 5]].tolist() == ['renamed', 'gap', '']


# ------------------------------------------------------------------------------------------- the format page
@pytest.fixture
def folder(tmp_path):
    e = pd.DataFrame(
        {
            'event_id': ['1_a', '2_b'],
            'cik': np.array([1, 2], 'int64'),
            'accession': ['a', 'b'],
            'form': ['8-K', '8-K/A'],
            'symbol': pd.array(['AAA', None], 'string'),
            'sid': pd.array([1, None], 'Int32'),
            'category': ['common', 'other'],
            'exchange': ['NYSE', ''],
            'acceptance': pd.to_datetime(['2005-02-01T21:05', None], utc=True),
            'filing_date': pd.to_datetime(['2005-02-01', '2004-02-02']),
            'report_date': pd.to_datetime(['2005-02-01', None]),
            'items': ['2.02,9.01', '7,12'],
            'drop_reason': ['', 'no_sid'],
        }
    )
    s = pd.DataFrame({'sid': np.array([1, 2], 'int32'), 'cik': pd.array([1, None], 'Int64'), 'symbol': ['AAA', 'SPY']})
    s['category'], s['exchange'], s['is_common'] = ['common', 'other'], ['NYSE', ''], [True, False]
    d = pd.DataFrame({'sid': np.array([1], 'int32'), 'last_day': pd.to_datetime(['2005-12-30']), 'reason': ['cause']})
    d['exchange'] = 'NYSE'
    c = pd.DataFrame({'cik': [1, 2], 'sic': pd.array([10, None], 'Int32')})
    for name, t in {'events': e, 'securities': s, 'delist': d, 'companies': c}.items():
        t.to_parquet(tmp_path / f'{name}.parquet', index=False)
    for y in summary.YEARS:
        days = pd.to_datetime([f'{y}-12-30']).date if y != 2006 else [pd.Timestamp('2006-12-29').date()]
        b = [(1, 'AAA', days[0])] if y < 2006 else []
        day = DAY[(DAY <= np.datetime64(f'{y}-12-31'))][-1]
        b = [(i, n, day.astype(object)) for i, n, _ in b] + [(2, 'SPY', day.astype(object))]
        cols = list(zip(*b, strict=True))
        t = {'sid': pa.array(cols[0], 'int32'), 'symbol': pa.array(cols[1]), 'd': pa.array(cols[2], pa.date32())}
        t |= {k: pa.array([1.0] * len(b)) for k in ('open_ok', 'close_ok', 'dv', 'adj')}
        pq.write_table(pa.table(t), tmp_path / f'bars_{y}.parquet')
    return tmp_path


def change(folder, name, **columns):
    t = pd.read_parquet(folder / f'{name}.parquet')
    t.assign(**columns).to_parquet(folder / f'{name}.parquet', index=False)


def test_the_format_page_holds(folder):
    summary.check(folder)


@pytest.mark.parametrize(
    ('name', 'columns', 'words_of_error'),
    [
        ('events', {'accession': ['a', 'a']}, 'one row per filing'),
        ('events', {'items': ['7.01', '12']}, 'Item 2.02'),
        ('events', {'items': ['12', '12']}, 'Item 2.02'),
        ('events', {'category': ['stock', 'other']}, 'words'),
        ('events', {'drop_reason': ['', '']}, 'without security'),
        ('events', {'filing_date': pd.to_datetime(['2021-01-04', '2004-02-02'])}, 'after 2020'),
        ('securities', {'is_common': [False, False]}, 'is_common'),
        ('securities', {'exchange': ['', '']}, 'exchange'),
        ('delist', {'reason': ['merger']}, 'words'),
        ('delist', {'last_day': pd.to_datetime(['2005-12-29'])}, 'last bar'),
        ('delist', {'sid': np.array([2], 'int32')}, 'last bar'),
        ('companies', {'cik': [1, 3]}, 'every cik'),
    ],
)
def test_a_broken_table_is_refused(folder, name, columns, words_of_error):
    change(folder, name, **columns)
    with pytest.raises(AssertionError, match=re.escape(words_of_error)):
        summary.check(folder)


def test_a_bar_under_another_symbol_is_refused(folder):
    path = folder / 'bars_2005.parquet'
    t = pq.read_table(path).to_pandas()
    base = t[t.symbol.eq('AAA')].assign(symbol='AAB', d=pd.Timestamp('2005-02-01').date())
    t = pa.Table.from_pandas(pd.concat([t, base]), schema=pq.read_schema(path), preserve_index=False)
    pq.write_table(t, path)
    with pytest.raises(AssertionError, match='another symbol'):
        summary.check(folder)


def test_a_silent_end_is_refused(folder):
    d = pd.read_parquet(folder / 'delist.parquet')
    d.iloc[:0].to_parquet(folder / 'delist.parquet', index=False)
    with pytest.raises(AssertionError, match='without a row'):
        summary.check(folder)
