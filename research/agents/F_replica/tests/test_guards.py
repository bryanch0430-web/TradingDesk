"""The program must refuse closed data, banned products, unmarked real data, changed files, unknown words."""
import json
import pathlib
import re
import shutil
import subprocess

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from replica import fake
from replica.adapter import bar_files, load
from replica.config import ClosedHoldoutError
from replica.events import surprise
from replica.run import check_freeze, main
from replica.trades import whole_shares

END = np.datetime64('2005-12-31')


@pytest.fixture(scope='module')
def source(tmp_path_factory: pytest.TempPathFactory) -> pathlib.Path:
    d = tmp_path_factory.mktemp('fake')
    fake.write(d, fake.Plan(stocks=30, first=2004, last=2005))
    for row in (3, 70, 200):                                                # three filings without a security
        for column, value in (('drop_reason', 'no_sid'), ('sid', None), ('symbol', None), ('category', None),
                              ('exchange', None)):
            put(d / 'events.parquet', column, value, row)
    fake.checksums(d)
    return d


@pytest.fixture
def folder(source: pathlib.Path, tmp_path: pathlib.Path) -> pathlib.Path:
    shutil.copytree(source, tmp_path / 'x')
    return tmp_path / 'x'


def edit(path: pathlib.Path, change) -> None:
    df = pd.read_parquet(path)
    change(df)
    df.to_parquet(path)


def put(path: pathlib.Path, column: str, value: object, row: int = 0) -> None:
    """Changes one cell and keeps the type of the column."""
    t = pq.read_table(path)
    v = t[column].to_pylist()
    v[row] = value
    i = t.schema.get_field_index(column)
    pq.write_table(t.set_column(i, t.schema.field(i), pa.array(v, t.schema.field(i).type)), path)


def test_loads(folder: pathlib.Path) -> None:
    x = load(folder, 2004, END)
    assert x.market.sess.day[x.market.end] == np.datetime64('2005-12-30')
    assert (x.warnings, len(x.silent)) == ([], 0)
    assert x.market.sids[x.market.spy] == 1
    ev, sec = pd.read_parquet(folder / 'events.parquet'), pd.read_parquet(folder / 'securities.parquet')
    assert str(ev.sid.dtype) == 'Int32'
    assert ev.sid.isna().sum() == (ev.drop_reason == 'no_sid').sum() > 0
    ok = (ev.category == 'common') & (ev.drop_reason == '')
    assert x.filings.allowed.sum() == ok.sum()
    assert (x.filings.sid[x.filings.allowed] >= 0).all()
    assert x.market.common.sum() == sec.is_common.sum() < len(sec) - 1


def test_the_format_page_and_the_adapter_agree() -> None:
    """Every column that the program needs is on the page, in the row of that very file."""
    from replica import adapter as a
    root = pathlib.Path(a.__file__).parents[4]
    page = (root / 'research/datasets/FROZEN_FORMAT.md').read_text(encoding='utf-8')
    row = {m[1]: m[2] for m in re.finditer(r'^\| `([^`]+)` \|(.*)$', page, re.M)}
    for name, columns in (('bars_YYYY.parquet', a.BAR_COLUMNS), ('events.parquet', a.EVENT_COLUMNS),
                          ('securities.parquet', a.SECURITY_COLUMNS), ('delist.parquet', a.DELIST_COLUMNS),
                          ('eps.parquet', a.EPS_COLUMNS), ('spread.csv', a.SPREAD_COLUMNS),
                          ('companies.parquet', ('cik', 'sic')), ('factors.parquet', a.FACTORS)):
        assert [c for c in columns if f'`{c}`' not in row[name]] == []
    for word in (a.CATEGORIES | a.EXCHANGES | a.REASONS | a.DROP_REASONS | a.STATUS) - {''}:
        assert f'`{word}`' in page


def test_2021_is_refused_everywhere(folder: pathlib.Path) -> None:
    with pytest.raises(ClosedHoldoutError):
        load(folder, 2004, np.datetime64('2021-01-04'))
    late = folder / 'bars_2021.parquet'
    shutil.copy(folder / 'bars_2005.parquet', late)
    with pytest.raises(ClosedHoldoutError):                                 # the file alone is enough
        load(folder, 2004, END)
    late.unlink()
    day = pd.Timestamp('2021-01-04')
    for name, column, value in (
            ('bars_2005.parquet', 'd', day.date()), ('delist.parquet', 'last_day', day),
            ('events.parquet', 'acceptance', pd.Timestamp('2021-01-04 13:00', tz='UTC')),
            ('factors.parquet', 'd', day)):
        keep = (folder / name).read_bytes()
        put(folder / name, column, value, 3)
        with pytest.raises(ClosedHoldoutError):
            load(folder, 2004, END)
        (folder / name).write_bytes(keep)
    for name in ('irx.json', 'spy.json'):
        keep = (folder / name).read_bytes()
        j = json.loads(keep)
        j['chart']['result'][0]['timestamp'][-1] = 1609770000
        (folder / name).write_text(json.dumps(j))
        with pytest.raises(ClosedHoldoutError):
            load(folder, 2004, END)
        (folder / name).write_bytes(keep)


def test_new_year_eve_in_utc_is_not_2021(folder: pathlib.Path) -> None:
    """2020-12-31 20:00 in New York is 2021 in UTC, but it is a filing of 2020."""
    put(folder / 'events.parquet', 'acceptance', pd.Timestamp('2021-01-01 01:00', tz='UTC'))
    load(folder, 2004, END)


def test_nasdaq_100_products_are_refused(folder: pathlib.Path) -> None:
    edit(folder / 'bars_2005.parquet',
         lambda df: df.__setitem__('symbol', df.symbol.where(df.sid != 1001, 'TQQQ')))
    with pytest.raises(ValueError, match='Nasdaq-100'):
        load(folder, 2004, END)


@pytest.mark.parametrize(('file', 'column', 'what'), [
    ('events.parquet', 'category', 'category'), ('events.parquet', 'exchange', 'exchange'),
    ('events.parquet', 'drop_reason', 'drop_reason'), ('events.parquet', 'form', 'form'),
    ('securities.parquet', 'category', 'category'), ('securities.parquet', 'exchange', 'exchange'),
    ('delist.parquet', 'reason', 'reason'), ('delist.parquet', 'exchange', 'exchange'),
    ('eps.parquet', 'status', 'eps status')])
@pytest.mark.parametrize('word', ['something new', 'Common', 'nyse'])
def test_unknown_words_stop_the_run(folder: pathlib.Path, file: str, column: str, what: str,
                                    word: str) -> None:
    put(folder / file, column, word)
    with pytest.raises(ValueError, match=f'{what}: words .*{word}'):
        load(folder, 2004, END)


@pytest.mark.parametrize(('file', 'column'), [
    ('bars_2004.parquet', 'open_ok'), ('events.parquet', 'acceptance'), ('eps.parquet', 'method'),
    ('securities.parquet', 'is_common'), ('delist.parquet', 'last_day'), ('factors.parquet', 'Mom')])
def test_a_missing_column_stops_the_run(folder: pathlib.Path, file: str, column: str) -> None:
    t = pq.read_table(folder / file)
    pq.write_table(t.drop_columns([column]), folder / file)
    with pytest.raises(KeyError, match=column):
        load(folder, 2004, END)


def test_later_years_are_not_opened(folder: pathlib.Path) -> None:
    """A Discovery run must work although the file of the following year cannot even be read."""
    (folder / 'bars_2006.parquet').write_bytes(b'not a parquet file')
    load(folder, 2004, END)


def same_bars(a, b) -> None:
    for c in ('key', 'open', 'close', 'adj', 'dv'):
        np.testing.assert_array_equal(getattr(a, c), getattr(b, c))
    for c in ('next_open', 'next_close', 'prev_close'):
        np.testing.assert_array_equal(getattr(a, c).to, getattr(b, c).to)


def test_symbols_do_not_matter_only_the_security_number(folder: pathlib.Path) -> None:
    """Symbol change (one stock, two names) and reuse (two stocks, one name) leave every price in place."""
    a = load(folder, 2004, END).market.bars

    def change(df: pd.DataFrame) -> None:
        df.loc[df.sid == 1001, 'symbol'] = 'S00002'                         # reuse
        df.loc[(df.sid == 1003) & (df.d.astype(str) > '2005-06'), 'symbol'] = 'NEW'
    edit(folder / 'bars_2005.parquet', change)
    same_bars(a, load(folder, 2004, END).market.bars)


def test_order_of_rows_and_type_of_day_do_not_matter(folder: pathlib.Path) -> None:
    """Rows sorted by day instead of by security, the day as a time stamp, prices in single precision."""
    want = load(folder, 2004, END).market.bars
    for y in (2004, 2005):
        t = pd.read_parquet(folder / f'bars_{y}.parquet').sort_values(['d', 'symbol'])
        t['d'] = pd.to_datetime(t.d).astype('datetime64[us]')
        t.to_parquet(folder / f'bars_{y}.parquet')
    same_bars(want, load(folder, 2004, END).market.bars)


def test_days_may_be_dates_or_time_stamps(folder: pathlib.Path) -> None:
    want = load(folder, 2004, END)
    for name, column in (('events.parquet', 'filing_date'), ('events.parquet', 'report_date'),
                         ('delist.parquet', 'last_day')):
        edit(folder / name, lambda df, c=column: df.__setitem__(c, pd.to_datetime(df[c]).dt.date))
    edit(folder / 'events.parquet',
         lambda df: df.__setitem__('acceptance', df.acceptance.dt.tz_localize(None)))
    got = load(folder, 2004, END)                                           # UTC without a zone, too
    pd.testing.assert_frame_equal(got.filings, want.filings)
    np.testing.assert_array_equal(got.market.last_day, want.market.last_day)


def test_two_bars_for_one_day_stop_the_run(folder: pathlib.Path) -> None:
    t = pq.read_table(folder / 'bars_2005.parquet')
    pq.write_table(pa.concat_tables([t, t.slice(400, 1)]), folder / 'bars_2005.parquet')
    with pytest.raises(ValueError, match='two bars'):
        load(folder, 2004, END)


def test_a_split_factor_that_is_upside_down_stops_the_run(folder: pathlib.Path) -> None:
    assert load(folder, 2004, END).notes['splits']['price / adj would fit better'] == 0
    for y in (2004, 2005):
        edit(folder / f'bars_{y}.parquet', lambda df: df.__setitem__('adj', 1 / df.adj))
    with pytest.raises(ValueError, match='upside down'):
        load(folder, 2004, END)


def test_real_data_needs_the_word_of_the_lead(folder: pathlib.Path, tmp_path: pathlib.Path) -> None:
    (folder / 'MADE_UP').unlink()
    with pytest.raises(SystemExit, match='only the lead'):
        main(['--input', str(folder), '--out', str(tmp_path / 'out')])
    with pytest.raises(SystemExit):
        main(['--out', str(tmp_path / 'out')])                              # there is no default folder
    assert not (tmp_path / 'out').exists()


def test_every_file_must_have_the_frozen_checksum(folder: pathlib.Path) -> None:
    bars = bar_files(folder, 2004, 2005)
    found, loud = check_freeze(folder, bars)
    assert (len(found), loud) == (2 + 9, [])
    sums = folder / 'checksums.txt'
    good = sums.read_text()
    sums.write_text(good.replace('  spy.json', '  other.json'))
    with pytest.raises(SystemExit, match=r'not in checksums\.txt, or changed since: spy\.json'):
        check_freeze(folder, bars)
    sums.write_text(good)
    with open(folder / 'spread.csv', 'a') as h:
        h.write('\n')
    with pytest.raises(SystemExit, match=r'changed since: spread\.csv'):
        check_freeze(folder, bars)
    (folder / 'eps.parquet').unlink()
    with pytest.raises(SystemExit, match=r'not in the frozen folder: eps\.parquet'):
        check_freeze(folder, bars)


def test_the_lines_of_checksums_txt(folder: pathlib.Path) -> None:
    """The format page: SHA-256, two spaces, file name. Anything else, or a second line for a file: stop."""
    bars, sums = bar_files(folder, 2004, 2005), folder / 'checksums.txt'
    good = sums.read_text()
    for bad in (re.sub(r'^(\S+)  (\S+)$', r'\2  \1', good, flags=re.M), good.replace('  ', ' '),
                good.replace('  ', ' *'), '# made on Monday\n' + good, good[1:]):
        sums.write_text(bad)
        with pytest.raises(SystemExit, match=r'checksums\.txt, line 1: it must be a SHA-256, two spaces'):
            check_freeze(folder, bars)
    sums.write_text('\ufeff' + good.replace('\n', '\r\n') + '\r\n', encoding='utf-8', newline='')
    assert len(check_freeze(folder, bars)[0]) == 2 + 9                      # as Windows programs may write it
    sums.write_text(good + '0' * 64 + '  eps.parquet\n')
    with pytest.raises(SystemExit, match=r'two lines for eps\.parquet'):
        check_freeze(folder, bars)


def test_price_files_of_other_years_are_not_hashed(folder: pathlib.Path) -> None:
    """Section 12a, reading 34. Of files that are not read only the names are compared with checksums.txt."""
    (folder / 'bars_2004.parquet').write_bytes(b'junk with the wrong sum')  # before the years needed
    (folder / 'bars_2006.parquet').write_bytes(b'junk without a line')      # after them
    sums = folder / 'checksums.txt'
    sums.write_text(sums.read_text() + '0' * 64 + '  bars_2007.parquet\n')
    found, loud = check_freeze(folder, bar_files(folder, 2005, 2005))
    assert [n for n in found if n.startswith('bars')] == ['bars_2005.parquet']
    assert loud == ["files without a line in checksums.txt, not opened: ['bars_2006.parquet']",
                    "files of checksums.txt that are not in the folder, not opened: ['bars_2007.parquet']"]
    with pytest.raises(SystemExit, match=r'changed since: bars_2004\.parquet'):
        check_freeze(folder, bar_files(folder, 2004, 2005))


def test_validation_needs_the_committed_verdict_and_there_is_no_holdout(folder: pathlib.Path,
                                                                        tmp_path: pathlib.Path) -> None:
    base = ['--input', str(folder), '--out', str(tmp_path / 'out'), '--period']
    with pytest.raises(SystemExit, match='needs --verdict'):
        main([*base, 'validation'])
    head = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=pathlib.Path(__file__).parent, check=True,
                          capture_output=True, text=True).stdout.strip()
    file = tmp_path / 'verdict.txt'
    for text, message in ((f'{head} FAIL', 'PASS, not FAIL'), (head, 'PASS, not FAIL'),
                          ('PASS', '40 characters'), ('a' * 40 + ' PASS', 'not in the history')):
        file.write_text(text)
        with pytest.raises(SystemExit, match=message):
            main([*base, 'validation', '--verdict', str(file)])
    file.write_text(f'Discovery: PASS\ncommit {head}\n')
    with pytest.raises(FileNotFoundError, match='between 2014 and 2020'):   # this folder has no such years
        main([*base, 'validation', '--verdict', str(file)])
    with pytest.raises(SystemExit):
        main([*base, 'holdout'])


def test_delisting_reasons_and_exchanges(folder: pathlib.Path) -> None:
    """Takeover 0. Bankruptcy, removal for cause or no known reason: 30% on NYSE and AMEX, 55% on Nasdaq; an
    empty exchange gets the larger loss."""
    rows = [('takeover', 'NASDAQ', 0), ('bankruptcy', 'NYSE', .30), ('cause', 'AMEX', .30),
            ('unknown', 'NASDAQ', .55), ('unknown', 'NYSE', .30), ('bankruptcy', '', .55),
            ('takeover', None, 0)]
    pd.DataFrame([{'sid': 1001 + i, 'last_day': np.datetime64('2005-08-06', 's'), 'reason': r, 'exchange': e}
                  for i, (r, e, _) in enumerate(rows)]).to_parquet(folder / 'delist.parquet')
    m = load(folder, 2004, END).market
    seen = 0
    for i, (reason, _, loss) in enumerate(rows):
        code = np.flatnonzero(m.sids == 1001 + i)
        if len(code):                                                       # a fund is not loaded
            seen += 1
            assert (m.haircut[code[0]], bool(m.no_reason[code[0]])) == (loss, reason == 'unknown')
            assert str(m.sess.day[m.last_day[code[0]]]) == '2005-08-05'     # a Saturday counts as the Friday
    assert seen >= 6
    put(folder / 'delist.parquet', 'last_day', None)
    with pytest.raises(ValueError, match='no last_day'):
        load(folder, 2004, END)


def test_interest_is_the_previous_known_close(folder: pathlib.Path) -> None:
    j = json.loads((folder / 'irx.json').read_text())['chart']['result'][0]
    rf = load(folder, 2004, END).market.rf
    level = j['indicators']['quote'][0]['close']    # one value before the first session
    assert level[8] is None
    assert rf[0] == pytest.approx(2.0 / 25200)
    assert rf[5] == pytest.approx(level[5] / 25200)
    assert rf[8] == pytest.approx(level[7] / 25200)                         # the gap: one close further back


def test_spy_dividends_and_factors(folder: pathlib.Path) -> None:
    x = load(folder, 2004, END)
    day = x.market.sess.day
    first = int(np.flatnonzero(day >= np.datetime64('2004-01-01'))[0])
    assert x.spy_dividends[first + 50] == pytest.approx(.35)                # 0.50 less 30%
    assert x.spy_dividends[first + 51] == 0
    f = pd.read_parquet(folder / 'factors.parquet')
    want = f.loc['2005-03-01', ['Mkt-RF', 'SMB', 'Mom']].tolist()
    assert x.factors[x.market.sess.exact(np.array(['2005-03-01'], 'M8[D]'))[0]].tolist() == want
    f.reset_index().to_parquet(folder / 'factors.parquet')                  # the day as a column
    np.testing.assert_array_equal(load(folder, 2004, END).factors, x.factors)
    (f * 100).to_parquet(folder / 'factors.parquet')
    with pytest.raises(ValueError, match='percent'):
        load(folder, 2004, END)


def test_status_decides_and_must_not_contradict_the_other_columns(folder: pathlib.Path) -> None:
    """Section 12a, reading 1. ok = both figures from a table. Those of an unreadable release are not used."""
    path, names = folder / 'eps.parquet', ['eps', 'eps_year_ago', 'method', 'status']

    def change(df: pd.DataFrame) -> None:
        df.loc[df.index[0], names] = [2, 1, 'sentence:x', 'unreadable']
        df.loc[df.index[1], names] = [2, 1, 'table:x', 'ok']
        df.loc[df.index[2], names] = [2, 1, 'table:x', 'unreadable']
        df.loc[df.index[3], names] = [np.nan, 1, None, 'unreadable']
    edit(path, change)
    x = load(folder, 2004, END)
    kind, up = surprise(x.eps, x.eps.accession.to_numpy()[:4])
    assert kind.tolist() == ['unreadable', 'eps', 'unreadable', 'unreadable']
    assert up.tolist() == [False, True, False, False]
    assert x.notes['eps status']['of these with both figures from a table, not used'] == 1
    keep = path.read_bytes()
    for column, value in (('method', 'sentence:x'), ('method', None), ('eps', None)):
        put(path, column, value, 1)
        with pytest.raises(ValueError, match='say ok without a table'):
            load(folder, 2004, END)
        path.write_bytes(keep)


def test_a_price_with_noise_of_single_precision_buys_the_right_number_of_shares(folder: pathlib.Path) -> None:
    """12.80 stored as the double 12.800000190734863: 1280 / 12.80 is 100 shares, not 99."""
    def change(df: pd.DataFrame) -> None:
        df['open_ok'], df['close_ok'] = df.open_ok.astype('float32'), df.close_ok.astype('float32')
        df.loc[df.sid == 1004, ['open_ok', 'close_ok']] = np.float32(12.8)
    for y in (2004, 2005):
        edit(folder / f'bars_{y}.parquet', change)
    m = load(folder, 2004, END).market
    own = m.bars.key // 8192 == np.flatnonzero(m.sids == 1004)[0]
    assert set(whole_shares(1280, m.bars.open[own])) == {100.0}
    assert set(m.bars.close[own]) == {12.8}


def test_only_listed_common_stocks_can_be_events(folder: pathlib.Path) -> None:
    sec = pd.read_parquet(folder / 'securities.parquet')
    a = sec.sid[sec.is_common].tolist()

    def change(df: pd.DataFrame) -> None:
        df['drop_reason'] = ''
        df.loc[df.sid == a[0], 'category'] = 'adr'
        df.loc[df.sid == a[1], 'category'] = 'partnership'                  # the name in force on that day
        df.loc[df.sid == a[2], 'exchange'] = ''
        df.loc[df.sid == a[3], 'drop_reason'] = 'wrong_company'
        df.loc[df.sid == a[4], 'drop_reason'] = 'other_share_class'
        df.loc[df.sid == a[5], 'form'] = '8-K/A'
        df.loc[df.sid == a[6], 'drop_reason'] = None
    edit(folder / 'events.parquet', change)
    x = load(folder, 2004, END)
    f = x.filings[x.filings.filing_day >= '2004-08-23']
    by = f.groupby('cik')[['allowed', 'is_8k']].all()
    assert by.allowed[a[:7]].tolist() == [False] * 5 + [True] * 2
    assert not by.is_8k[a[5]]
    assert by.is_8k[a[6]]
    assert any('no security and no drop_reason' in w for w in x.warnings)   # the no_sid rows lost their word


def test_old_item_12_counts_as_a_filing_but_is_never_an_event(folder: pathlib.Path) -> None:
    x = load(folder, 2004, END)
    old = (x.filings.filing_day < '2004-08-20').to_numpy()
    assert old.sum() > 20
    assert not x.filings.is_8k[old].any()
    n = len(x.filings)
    put(folder / 'events.parquet', 'items', '7,12', n - 1)             # a late filing with the old number
    y = load(folder, 2004, END)
    assert len(y.filings) == n
    assert '1 filings have the item number of the other period' in y.warnings[0]
    put(folder / 'events.parquet', 'items', '8.01,9.01', 0)
    with pytest.raises(ValueError, match=r'neither Item 2\.02'):
        load(folder, 2004, END)


def test_is_common_and_category_must_agree(folder: pathlib.Path) -> None:
    sec = pd.read_parquet(folder / 'securities.parquet')
    row = int(np.flatnonzero(sec.is_common)[0])
    put(folder / 'securities.parquet', 'is_common', False, row)
    with pytest.raises(ValueError, match='do not agree in 1 rows'):
        load(folder, 2004, END)
    put(folder / 'securities.parquet', 'exchange', '', row)            # no exchange: the rule still holds
    with pytest.raises(ValueError, match='do not agree in 1 rows'):
        load(folder, 2004, END)
    put(folder / 'securities.parquet', 'is_common', True, row)         # a common stock, but not in the basket
    m = load(folder, 2004, END).market
    assert int(sec.sid[row]) not in m.sids[m.common]


def test_a_gap_among_whole_numbers_does_not_lose_every_security(folder: pathlib.Path) -> None:
    """A null in a sid column without pandas notes in the file comes back as 1001.0. All are still found."""
    want = load(folder, 2004, END)
    for name in ('delist.parquet', 'events.parquet', 'securities.parquet'):
        t = pq.read_table(folder / name)
        if name == 'delist.parquet':
            t = pa.concat_tables([t, t.slice(0, 1).set_column(0, t.schema.field(0), pa.nulls(1, pa.int32()))])
        pq.write_table(t.replace_schema_metadata(None), folder / name)
    x = load(folder, 2004, END)
    pd.testing.assert_frame_equal(x.filings, want.filings)
    np.testing.assert_array_equal(x.market.last_day, want.market.last_day)
    np.testing.assert_array_equal(x.market.haircut, want.market.haircut)


@pytest.mark.parametrize('period', ['discovery', 'validation'])
def test_command_line_as_on_real_data(tmp_path: pathlib.Path, period: str) -> None:
    """The path of the real run, with made-up files that carry no mark."""
    first, last = {'discovery': (2004, 2014), 'validation': (2014, 2020)}[period]
    d = tmp_path / 'in'
    fake.write(d, fake.Plan(stocks=330, first=first, last=last, drift=0.05, seed=5))
    (d / 'MADE_UP').unlink()
    for y in {first - 1, min(last + 1, 2020)} - {last}:                     # nobody may open these two
        (d / f'bars_{y}.parquet').write_bytes(b'junk')
    head = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=pathlib.Path(__file__).parent, check=True,
                          capture_output=True, text=True).stdout.strip()
    (tmp_path / 'verdict').write_text(f'{head} PASS')
    args = ['--input', str(d), '--out', str(tmp_path / 'out'), '--real', '--core']
    s = main([*args, '--period', period, '--verdict', str(tmp_path / 'verdict')]
             if period == 'validation' else args)                           # Discovery is the default
    assert s['gate']['PASS']
    assert (s['period'], s['made up']) == (period, False)
    t = pd.read_csv(tmp_path / 'out' / 'trades_main.csv')
    b, e = {'discovery': ('2005-01-03', '2014-12-31'), 'validation': ('2015-01-02', '2020-12-31')}[period]
    assert b <= t.b_date.min() < str(int(b[:4]) + 1)
    assert t.exit_date.max() <= e
    assert len(s['input sha256']) == last - first + 1 + 9
    assert (tmp_path / 'out' / 'series_without_end_row.csv').exists()


def test_a_release_that_was_never_read_stops_the_whole_run(tmp_path: pathlib.Path) -> None:
    """Section 12a, reading 26, from the command line: two accessions named, a list, no result file."""
    d, out = tmp_path / 'in', tmp_path / 'out'
    fake.write(d, fake.Plan(stocks=330, first=2004, last=2014, drift=0.05, seed=5))
    s = main(['--input', str(d), '--out', str(out), '--core'])
    t = pd.read_csv(out / 'trades_main.csv')
    five = pd.read_csv(out / 'trades_N3_top_fifth.csv')
    lost = sorted([t.accession[0], five.accession[~five.accession.isin(t.accession)].iloc[0]])
    assert s['main']['trades'] == len(t)
    e = pd.read_parquet(d / 'eps.parquet')
    e[~e.accession.isin(lost)].to_parquet(d / 'eps.parquet')
    fake.checksums(d)
    shutil.rmtree(out)
    with pytest.raises(SystemExit, match=f'STOPPED before any result. 2 filings .*{lost[0]} {lost[1]}'):
        main(['--input', str(d), '--out', str(out), '--core'])
    assert [f.name for f in out.iterdir()] == ['not_read.csv']
    need = pd.read_csv(out / 'not_read.csv').set_index('accession').needed_by
    assert 'main' in need[t.accession[0]].split()
    assert need.drop(t.accession[0]).iloc[0].startswith('N')           # the other one only for neighbours
