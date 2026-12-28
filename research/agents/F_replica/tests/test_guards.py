"""The program must refuse closed data, banned products, unfrozen real data and changed files."""
import hashlib
import json
import pathlib
import shutil

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from replica import fake
from replica.adapter import Inputs, load
from replica.config import ClosedHoldoutError
from replica.events import surprise
from replica.run import made_up, main
from replica.trades import whole_shares

END = np.datetime64('2005-12-31')


@pytest.fixture(scope='module')
def source(tmp_path_factory: pytest.TempPathFactory) -> pathlib.Path:
    d = tmp_path_factory.mktemp('fake')
    fake.write(d, fake.Plan(stocks=30, first=2004, last=2005))
    return d


@pytest.fixture
def folder(source: pathlib.Path, tmp_path: pathlib.Path) -> pathlib.Path:
    shutil.copytree(source, tmp_path / 'x')
    return tmp_path / 'x'


def edit(path: pathlib.Path, change) -> None:
    df = pd.read_parquet(path)
    change(df)
    df.to_parquet(path)


def test_loads(folder: pathlib.Path) -> None:
    x = load(made_up(folder), 2004, END)
    assert x.market.sess.day[x.market.end] == np.datetime64('2005-12-30')
    assert x.notes['securities with bars after their delisting day'] == 0


def test_2021_is_refused_everywhere(folder: pathlib.Path) -> None:
    i = made_up(folder)
    with pytest.raises(ClosedHoldoutError):
        load(i, 2004, np.datetime64('2021-01-04'))
    late = folder / 'panel' / 'bars_2021.parquet'
    shutil.copy(folder / 'panel' / 'bars_2005.parquet', late)
    with pytest.raises(ClosedHoldoutError):                                 # the file alone is enough
        load(i, 2004, END)
    late.unlink()

    def day(df: pd.DataFrame, column: str, value: object) -> None:
        df[column] = df[column].astype(object)
        df.loc[df.index[3], column] = value
        df[column] = pd.to_datetime(df[column], utc=column == 'acceptance_utc')

    for name, column in (('panel/bars_2005.parquet', 'd'), ('delist.parquet', 'last_day')):
        keep = (folder / name).read_bytes()
        edit(folder / name, lambda df, c=column: day(df, c, pd.Timestamp('2021-01-04')))
        with pytest.raises(ClosedHoldoutError):
            load(i, 2004, END)
        (folder / name).write_bytes(keep)
    keep = (folder / 'events.parquet').read_bytes()
    edit(folder / 'events.parquet', lambda df: (
        day(df, 'acceptance_utc', pd.Timestamp('2021-01-04 13:00', tz='UTC')), df.pop('acceptance_ny')))
    with pytest.raises(ClosedHoldoutError):
        load(i, 2004, END)
    (folder / 'events.parquet').write_bytes(keep)
    j = json.loads((folder / 'irx.json').read_text())
    j['chart']['result'][0]['timestamp'][-1] = 1609770000
    (folder / 'irx.json').write_text(json.dumps(j))
    with pytest.raises(ClosedHoldoutError):
        load(i, 2004, END)


def test_new_year_eve_in_utc_is_not_2021(folder: pathlib.Path) -> None:
    """2020-12-31 20:00 in New York is 2021 in UTC, but it is a filing of 2020."""
    def change(df: pd.DataFrame) -> None:
        df.loc[0, 'acceptance_utc'] = pd.Timestamp('2021-01-01 01:00', tz='UTC')
        df.loc[0, 'acceptance_ny'] = pd.Timestamp('2020-12-31 20:00')
    edit(folder / 'events.parquet', change)
    load(made_up(folder), 2004, END)


def test_nasdaq_100_products_are_refused(folder: pathlib.Path) -> None:
    def change(df: pd.DataFrame) -> None:
        df.loc[df.sid == 'S00001', 'symbol'] = 'TQQQ'
    edit(folder / 'panel' / 'bars_2005.parquet', change)
    with pytest.raises(ValueError, match='Nasdaq-100'):
        load(made_up(folder), 2004, END)


def test_times_that_do_not_agree_and_unknown_reasons_stop_the_run(folder: pathlib.Path) -> None:
    keep = (folder / 'events.parquet').read_bytes()

    def hour(df: pd.DataFrame) -> None:
        df['acceptance_ny'] += pd.Timedelta('1h')
    edit(folder / 'events.parquet', hour)
    with pytest.raises(ValueError, match='do not agree'):
        load(made_up(folder), 2004, END)
    (folder / 'events.parquet').write_bytes(keep)

    def reason(df: pd.DataFrame) -> None:
        df.loc[0, 'drop_reason'] = 'adr;strange'
    edit(folder / 'events.parquet', reason)
    with pytest.raises(ValueError, match='strange'):
        load(made_up(folder), 2004, END)


def test_later_years_are_not_opened(folder: pathlib.Path) -> None:
    """A Discovery run must work although the file of the following year cannot even be read."""
    (folder / 'panel' / 'bars_2006.parquet').write_bytes(b'not a parquet file')
    load(made_up(folder), 2004, END)


def test_symbols_do_not_matter_only_the_security_number(folder: pathlib.Path) -> None:
    """Symbol change (one stock, two names) and reuse (two stocks, one name) leave every price in place."""
    a = load(made_up(folder), 2004, END).market.bars

    def change(df: pd.DataFrame) -> None:
        df.loc[df.sid == 'S00001', 'symbol'] = 'S00002'                     # reuse
        df.loc[(df.sid == 'S00003') & (df.d.astype(str) > '2005-06'), 'symbol'] = 'NEW'
    edit(folder / 'panel' / 'bars_2005.parquet', change)
    b = load(made_up(folder), 2004, END).market.bars
    for x, y in zip(a.__dict__.values(), b.__dict__.values(), strict=True):
        np.testing.assert_array_equal(x, y)


def test_real_data_needs_the_freeze_and_unchanged_files(folder: pathlib.Path, tmp_path: pathlib.Path) -> None:
    names = {'bars': 'panel', 'events': 'events.parquet', 'delist': 'delist.parquet', 'eps': 'eps.parquet',
             'irx': 'irx.json', 'spread': 'spread.csv', 'companies': 'companies.parquet'}
    args = [v for k, n in names.items() for v in ('--' + k, str(folder / n))]
    args += ['--period', 'discovery', '--out', str(tmp_path / 'out')]
    with pytest.raises(SystemExit, match='needs --freeze'):
        main(args)
    files = Inputs(**{k: folder / n for k, n in names.items()}).files()
    sums = tmp_path / 'SHA256SUMS'
    sums.write_text(''.join(f'{hashlib.sha256(f.read_bytes()).hexdigest()}  {f.name}\n' for f in files))
    with open(folder / 'spread.csv', 'a') as h:
        h.write('\n')
    with pytest.raises(SystemExit, match=r'changed since.*spread\.csv'):
        main([*args, '--freeze', str(sums)])
    sums.write_text(''.join(f'{hashlib.sha256(f.read_bytes()).hexdigest()}  {f.name}\n' for f in files))
    with pytest.raises(SystemExit, match='needs --securities'):
        main([*args, '--freeze', str(sums)])
    (folder / 'MADE_UP').unlink()
    with pytest.raises(SystemExit, match='not marked as made-up'):
        main(['--input', str(folder), '--period', 'discovery', '--out', str(tmp_path / 'out')])


def test_validation_needs_the_committed_verdict_and_there_is_no_holdout(folder: pathlib.Path,
                                                                        tmp_path: pathlib.Path) -> None:
    base = ['--input', str(folder), '--out', str(tmp_path / 'out'), '--period']
    with pytest.raises(SystemExit, match='verdict'):
        main([*base, 'validation'])
    with pytest.raises(SystemExit):
        main([*base, 'holdout'])


def test_delisting_reasons_and_exchanges(folder: pathlib.Path) -> None:
    """Takeover 0. Bankruptcy, removal for cause or no known reason: 30% on NYSE and AMEX, 55% on Nasdaq; an
    unknown exchange gets the larger loss."""
    rows = [('takeover', 'NASDAQ', 0), ('bankruptcy', 'NYSE', .30), ('removal for cause', 'AMEX', .30),
            ('unknown', 'NASDAQ', .55), (None, 'NYSE', .30), ('bankruptcy', 'Nasdaq Global Select', .55),
            ('unknown', None, .55), ('', 'NYSE American', .30)]
    sat = np.datetime64('2005-08-06', 's')
    pd.DataFrame([{'sid': f'S{i:05d}', 'last_day': sat, 'reason': r, 'exchange': e}
                  for i, (r, e, _) in enumerate(rows)]).to_parquet(folder / 'delist.parquet')
    m = load(made_up(folder), 2004, END).market
    for i, (_, _, loss) in enumerate(rows):
        code = list(m.sids).index(f'S{i:05d}')
        assert m.haircut[code] == loss
        assert str(m.sess.day[m.last_day[code]]) == '2005-08-05'            # a Saturday counts as the Friday


def test_interest_is_the_previous_known_close(folder: pathlib.Path) -> None:
    j = json.loads((folder / 'irx.json').read_text())['chart']['result'][0]
    rf = load(made_up(folder), 2004, END).market.rf
    level = j['indicators']['quote'][0]['close']    # one value before the first session
    assert level[8] is None
    assert rf[0] == pytest.approx(2.0 / 25200)
    assert rf[5] == pytest.approx(level[5] / 25200)
    assert rf[8] == pytest.approx(level[7] / 25200)                         # the gap: one close further back


@pytest.mark.parametrize(('file', 'column', 'what'), [
    ('events.parquet', 'category', 'category'), ('events.parquet', 'exchange', 'exchange'),
    ('securities.parquet', 'category', 'category'), ('delist.parquet', 'exchange', 'exchange'),
    ('eps.parquet', 'status', 'eps status')])
def test_unknown_words_stop_the_run(folder: pathlib.Path, file: str, column: str, what: str) -> None:
    def change(df: pd.DataFrame) -> None:
        df.loc[df.index[0], column] = 'something new'
    edit(folder / file, change)
    with pytest.raises(ValueError, match=f'(?i){what}: values .*something new'):
        load(made_up(folder), 2004, END)


def test_only_earnings_per_share_from_a_table_count(folder: pathlib.Path) -> None:
    """Section 12a, reading 1: no figures from loose sentences, no fallback to net income."""
    def change(df: pd.DataFrame) -> None:
        names = ['eps', 'eps_year_ago', 'net_income', 'net_income_year_ago', 'status', 'method']
        df.loc[0, names] = [2, 1, 2, 1, 'ok', 'sentence:x']
        df.loc[1, names] = [np.nan, np.nan, 2, 1, 'ok', 'net_income:x']
        df.loc[2, names] = [2, 1, np.nan, np.nan, 'ok', 'table:x']
        df.loc[3, names] = [2, 1, 2, 1, 'ok', None]
    edit(folder / 'eps.parquet', change)
    e = load(made_up(folder), 2004, END).eps
    assert surprise(e, e.accession.to_numpy()[:4])[0].tolist() == ['none', 'none', 'eps', 'none']
    edit(folder / 'eps.parquet', lambda df: df.pop('method'))
    with pytest.raises(KeyError, match='method'):
        load(made_up(folder), 2004, END)


def test_a_price_with_noise_of_single_precision_buys_the_right_number_of_shares(folder: pathlib.Path) -> None:
    """12.80 stored as the double 12.800000190734863: 1280 / 12.80 is 100 shares, not 99."""
    def change(df: pd.DataFrame) -> None:
        df.loc[df.sid == 'S00003', ['open_ok', 'close_ok']] = float(np.float32(12.8))
    for y in (2004, 2005):
        edit(folder / 'panel' / f'bars_{y}.parquet', change)
    m = load(made_up(folder), 2004, END).market
    own = m.bars.key // 8192 == m.sids.tolist().index('S00003')
    assert set(whole_shares(1280, m.bars.open[own])) == {100.0}
    assert set(m.bars.close[own]) == {12.8}


def test_figures_of_an_unreadable_release_are_not_used(folder: pathlib.Path) -> None:
    def change(df: pd.DataFrame) -> None:
        names = ['eps', 'eps_year_ago', 'net_income', 'net_income_year_ago', 'status']
        df.loc[0, names] = [2, 1, 2, 1, 'failed']
        df.loc[1, names] = [2, 1, 2, 1, 'ok']
    edit(folder / 'eps.parquet', change)
    e = load(made_up(folder), 2004, END).eps
    kind, up = surprise(e, e.accession.to_numpy()[:2])
    assert (kind.tolist(), up.tolist()) == (['none', 'eps'], [False, True])


def test_a_series_that_ends_without_a_delisting_row_is_a_delisting(folder: pathlib.Path) -> None:
    """Section 12a, reading 10. One takeover is taken out of the file: 30% or 55% loss by its exchange, booked
    after its last trade. Stocks that trade to the end of the loaded data are not touched."""
    note = 'stocks whose bars stop before the end without a delisting row, taken as delisted'
    want = load(made_up(folder), 2004, END).market
    assert load(made_up(folder), 2004, END).notes[note] == 0
    gone = pd.read_parquet(folder / 'delist.parquet')
    gone.iloc[1:].to_parquet(folder / 'delist.parquet')
    x = load(made_up(folder), 2004, END)
    code = x.market.sids.tolist().index(gone.sid[0])
    assert (x.notes[note], x.notes['the first 200 of them']) == (1, [gone.sid[0]])
    assert x.market.haircut[code] == (.55 if gone.exchange[0] == 'NASDAQ' else .30)
    assert x.market.no_reason[code]
    np.testing.assert_array_equal(x.market.last_day, want.last_day)
    np.testing.assert_array_equal(np.delete(x.market.haircut, code), np.delete(want.haircut, code))


def test_only_listed_common_stocks(folder: pathlib.Path) -> None:
    def change(df: pd.DataFrame) -> None:
        df.loc[df.sid == 'S00001', 'category'] = 'ADR'
        df.loc[df.sid == 'S00002', 'exchange'] = 'NYSE Arca'
        df.loc[df.sid == 'S00003', 'exchange'] = 'OTC'
        df.loc[df.sid == 'S00004', 'drop_reason'] = 'canadian;stale'
        df.loc[df.sid == 'S00005', 'drop_reason'] = 'stale'                 # this program decides that itself
        df.loc[df.sid == 'S00006', 'form'] = '8-K/A'
    edit(folder / 'events.parquet', change)
    f = load(made_up(folder), 2004, END).filings
    by = f.groupby('cik')[['allowed', 'is_8k']].all()
    assert [bool(by.allowed[1000 + i]) for i in range(1, 7)] == [False, False, False, False, True, True]
    assert not by.is_8k[1006]


@pytest.mark.parametrize('period', ['discovery', 'validation'])
def test_command_line_from_frozen_files(tmp_path: pathlib.Path, period: str) -> None:
    """The path of the real run, with made-up files that carry no mark."""
    first, last = {'discovery': (2004, 2014), 'validation': (2014, 2020)}[period]
    d = tmp_path / 'in'
    fake.write(d, fake.Plan(stocks=330, first=first, last=last, drift=0.05, seed=5))
    (d / 'MADE_UP').unlink()
    names = {'bars': 'panel', 'events': 'events.parquet', 'delist': 'delist.parquet', 'eps': 'eps.parquet',
             'irx': 'irx.json', 'spread': 'spread.csv', 'companies': 'companies.parquet',
             'securities': 'securities.parquet'}
    files = Inputs(**{k: d / n for k, n in names.items()}).files()
    sums = [f'{hashlib.sha256(f.read_bytes()).hexdigest()}  {f.name}\n' for f in files]
    (d / 'SUMS').write_text(''.join(sums))
    args = [v for k, n in names.items() for v in ('--' + k, str(d / n))]
    args += ['--freeze', str(d / 'SUMS'), '--period', period, '--out', str(tmp_path / 'out'), '--core']
    s = main([*args, '--verdict-commit', 'HEAD'] if period == 'validation' else args)
    assert s['gate']['PASS']
    t = pd.read_csv(tmp_path / 'out' / 'trades_main.csv')
    b, e = {'discovery': ('2005-01-03', '2014-12-31'), 'validation': ('2015-01-02', '2020-12-31')}[period]
    assert b <= t.b_date.min() < str(int(b[:4]) + 1)
    assert t.exit_date.max() <= e
    assert len(s['input sha256']) == len(files)


def test_a_gap_among_whole_numbers_does_not_lose_every_delisting(folder: pathlib.Path) -> None:
    """Security numbers 1001, 1002, ... One row without a number turns the column into 1001.0 when it is read
    (no pandas notes in the file). All other rows must still be found."""
    want = load(made_up(folder), 2004, END).market

    def whole(path: pathlib.Path, gap: bool) -> None:
        t = pq.read_table(path).to_pandas()
        t = pd.concat([t, t.iloc[:1]], ignore_index=True) if gap else t
        number = [1 if s == 'SPYX' else 1001 + int(s[1:]) for s in t.sid]
        if gap:
            number[-1] = None
        t = pa.Table.from_pandas(t.drop(columns='sid'), preserve_index=False)
        t = t.append_column('sid', pa.array(number, pa.int64()))
        pq.write_table(t.replace_schema_metadata(None), path)

    for name in ('panel/bars_2004.parquet', 'panel/bars_2005.parquet'):
        whole(folder / name, False)
    for name in ('delist.parquet', 'events.parquet', 'securities.parquet'):
        whole(folder / name, True)
    x = load(made_up(folder), 2004, END)
    got = x.market
    assert got.sids.tolist() == ['1', *(str(1001 + i) for i in range(30))]
    assert got.last_day[1:].tolist() == want.last_day[:-1].tolist()       # SPY is first here, last there
    assert got.haircut[1:].tolist() == want.haircut[:-1].tolist()
    assert int(got.common.sum()) == 30
    assert int((x.filings.sid < 0).sum()) == 1


def test_a_delisting_without_a_day_or_with_an_unknown_reason_stops_the_run(folder: pathlib.Path) -> None:
    keep = (folder / 'delist.parquet').read_bytes()
    edit(folder / 'delist.parquet', lambda df: df.__setitem__('reason', 'Takeover (cash)'))
    with pytest.raises(ValueError, match=r'delisting reason: .*takeover \(cash\)'):
        load(made_up(folder), 2004, END)
    (folder / 'delist.parquet').write_bytes(keep)
    edit(folder / 'delist.parquet', lambda df: df.__setitem__('last_day', df.last_day.where(df.index != 0)))
    with pytest.raises(ValueError, match='no last trading day'):
        load(made_up(folder), 2004, END)
