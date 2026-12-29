"""Asserts the format page (research/datasets/FROZEN_FORMAT.md) on the tables and prints what is in them.

usage: python summary.py          checks and prints data/research/frozen
No price is printed; prices are only used to see whether a bar exists.
"""

import pandas as pd
import pyarrow.parquet as pq

import cal
import events
from config import BANNED, END, FROZEN, HAND, OLD_ITEMS_UNTIL, OUT, YEARS, db, sha
from words import CATEGORIES, DROPS, EXCHANGES, REASONS

COLUMNS = {
    'events': 'event_id cik accession form symbol sid category exchange acceptance filing_date report_date items'
    ' drop_reason',
    'securities': 'sid cik symbol category exchange is_common',
    'delist': 'sid last_day reason exchange',
    'companies': 'cik sic',
}
BAR_TYPES = {'sid': 'int32', 'symbol': 'string', 'd': 'date32[day]', 'open_ok': 'double', 'close_ok': 'double'}
BAR_TYPES |= {'dv': 'double', 'adj': 'double'}
NOT_COMMON = 'ETF|ETN|FUNDS?|WARRANTS?|PREFERRED|PFD|DEPOSITARY|DEBENTURES?|ISHARES|SPDR|PROSHARES'
LISTED = rf'(?:^|[^A-Z])(?:{NOT_COMMON})(?:[^A-Z]|$)'
FINE = r'PREFERRED BANK|PREFERRED APARTMENT|TECHNOLOGY VALUE FUND|ROYALE ENERGY FUNDS'  # read by hand: common stocks


def need(ok: object, text: str) -> None:
    if not bool(ok):
        raise AssertionError(text)


def bar_files(folder: object, bars: dict | None) -> dict:
    return bars or {y: folder / f'bars_{y}.parquet' for y in YEARS}


def symbols_on_base(q: object, e: pd.DataFrame) -> tuple[int, int]:
    """Rows with a bar on their base session b, and how many of these bars carry another symbol than the row."""
    x = e[e.sid.notna()].copy()
    x['k'] = events.last_close_before(x)
    b = cal.days()[events.base_session(x)]
    q.register('x', pd.DataFrame({'sid': x.sid.astype(int), 'own': x.symbol, 'd': b.astype('datetime64[us]')}))
    return q.execute("""select count(*), count(*) filter (b.symbol <> x.own)
                        from x join b on b.sid = x.sid and b.d = x.d::date""").fetchone()


def check(folder: object, bars: dict | None = None) -> None:
    """Every rule of the format page that can be tested. Raises on the first one that is broken."""
    t = {k: pd.read_parquet(folder / f'{k}.parquet') for k in COLUMNS}
    for name, columns in COLUMNS.items():
        need(list(t[name].columns) == columns.split(), f'{name}: columns {list(t[name].columns)}')
    e, s, d, c = t['events'], t['securities'], t['delist'], t['companies']
    files = bar_files(folder, bars)

    need(e.cik.dtype == 'int64' and e.sid.dtype == 'Int32', 'events: cik int64, sid Int32')
    need(str(e.acceptance.dtype).endswith('UTC]'), 'events: acceptance is UTC')
    need(e.event_id.is_unique and e.accession.is_unique, 'events: one row per filing')
    need(e[['event_id', 'cik', 'accession', 'form', 'filing_date', 'items', 'drop_reason']].notna().all().all(), 'null')
    need(set(e.form) <= {'8-K', '8-K/A'}, 'events: forms')
    token = e['items'].str.replace(' ', '').str.split(',')
    old = e.filing_date < OLD_ITEMS_UNTIL
    need(all('2.02' in x or (o and '12' in x) for x, o in zip(token, old, strict=True)), 'events: Item 2.02 or 12')
    need(set(e.category) <= set(CATEGORIES) and set(e.exchange) <= {*EXCHANGES, ''}, 'events: words')
    need(set(e.drop_reason) <= set(DROPS), 'events: drop_reason')
    need((e.sid.isna() == e.drop_reason.ne('')).all(), 'events: a row without security has a drop_reason')
    need(e.exchange[e.sid.notna() & e.category.eq('common')].ne('').all(), 'events: a common stock has an exchange')
    stop = pd.Timestamp(END) + pd.Timedelta(days=1)
    need((e.filing_date < stop).all() and (e.report_date.dropna() < stop).all(), 'events: a date after 2020')
    need(
        (e.acceptance.dropna().dt.tz_convert(cal.NY).dt.tz_localize(None) < stop).all(), 'events: acceptance after 2020'
    )
    need(set(e.sid.dropna()) <= set(s.sid), 'events: a sid that securities does not have')

    need(s.sid.is_unique and s.sid.dtype == 'int32' and s.is_common.dtype == bool, 'securities: sid, is_common')
    need(s[['symbol', 'category', 'exchange']].notna().all().all(), 'securities: null')
    need(set(s.category) <= set(CATEGORIES) and set(s.exchange) <= {*EXCHANGES, ''}, 'securities: words')
    need((s.is_common == s.category.eq('common')).all(), 'securities: is_common is the category common')
    need(s.exchange[s.is_common].ne('').all(), 'securities: a common stock has an exchange')

    need(d.sid.is_unique and d.notna().all().all(), 'delist: one row per sid, no null')
    need(set(d.reason) <= set(REASONS) and set(d.exchange) <= set(EXCHANGES), 'delist: words')
    need((d.last_day <= END).all(), 'delist: a date after 2020')
    need(c.cik.is_unique and set(e.cik) <= set(c.cik), 'companies: every cik once')

    for y, path in files.items():
        have = {f.name: str(f.type) for f in pq.read_schema(path)}
        need(all(have.get(k) == v for k, v in BAR_TYPES.items()), f'bars_{y}: columns {have}')
    q = db()
    q.execute(f'create view b as select sid, symbol, d from read_parquet({[p.as_posix() for p in files.values()]})')
    low, high = q.execute('select min(d)::varchar, max(d)::varchar from b').fetchone()
    need(low >= '2004-01-01' and high <= END, f'bars: {low} to {high}')
    for y, path in files.items():
        n, m = q.execute(f"select count(*), count(distinct (sid, d)) from read_parquet('{path.as_posix()}')").fetchone()
        need(n == m, f'bars_{y}: two rows for one security and day')
    need(not q.execute(f'select count(*) from b where symbol in {BANNED}').fetchone()[0], 'bars: a Nasdaq-100 product')
    need(q.execute("select count(distinct sid) from b where symbol = 'SPY'").fetchone()[0] == 1, 'bars: SPY')
    last = q.execute('select sid, max(d)::timestamp last from b group by 1').df().set_index('sid')['last']
    need(set(last.index) == set(s.sid), 'securities and bars: not the same sids')
    off = d[d.last_day.to_numpy() != last.reindex(d.sid).to_numpy()]
    need(off.empty, f'delist: last_day is not the last bar\n{off.head().to_string()}')
    days = q.execute('select distinct d::timestamp d from b').df().d
    need(set(days) <= set(pd.DatetimeIndex(cal.days())), 'bars: a day that is no session')
    n, wrong = symbols_on_base(q, e)
    need(wrong == 0, f'events: {wrong} of {n} rows have a bar on session b under another symbol')
    ended = last[last < pd.Timestamp('2020-12-14')].index
    silent = s[s.is_common & s.sid.isin(ended) & ~s.sid.isin(d.sid)]
    need(silent.empty, f'common stocks that end before 2020-12-14 without a row: {silent.symbol.tolist()[:20]}')


def report(folder: object) -> None:
    e, s, d, c = (pd.read_parquet(folder / f'{k}.parquet') for k in COLUMNS)
    year = e.filing_date.dt.year
    print(f'\nevents {len(e)} rows, {e.cik.nunique()} companies, {e.sid.nunique()} securities;', end=' ')
    print(f'{int(e.acceptance.isna().sum())} without acceptance, {int(e.report_date.isna().sum())} without report date')
    print(pd.crosstab(year, e.category.where(e.drop_reason.eq(''), e.drop_reason), margins=True).to_string())
    print('drop_reason', e.drop_reason.replace('', '(none)').value_counts().to_dict())
    print(
        'form', e.form.value_counts().to_dict(), 'exchange', e.exchange.replace('', '(none)').value_counts().to_dict()
    )
    print(f'\nsecurities {len(s)}; common {int(s.is_common.sum())}')
    print(pd.crosstab(s.category, s.exchange.replace('', '(none)'), margins=True).to_string())
    print(f'\ndelist {len(d)}')
    print(pd.crosstab(d.last_day.dt.year, d.reason, margins=True).to_string())
    print(f'\ncompanies {len(c)}, without industry code {int(c.sic.isna().sum())}')
    print('\nSHA-256')
    for p in sorted(folder.glob('*')):
        if p.suffix in ('.parquet', '.csv', '.json'):
            print(sha(p), p.name)


def side() -> None:
    """What the tables cannot show: refused rows, late ends without a row, names that look like funds."""
    e, d = pd.read_parquet(OUT / 'side_events.parquet'), pd.read_parquet(OUT / 'side_delist.parquet')
    s = pd.read_parquet(OUT / 'side_securities.parquet')
    chain = pd.read_parquet(OUT / 'side_chain.parquet')
    print('\nwrong_company by rule', e.refused[e.drop_reason.eq('wrong_company')].value_counts().to_dict())
    h = e[e.sid.notna()]
    print(
        f'bar on session k: {int(h.bar_k.notna().sum())} of {len(h)}; on session b: {int(h.bar_b.notna().sum())};',
        end=' ',
    )
    print(f'a bar under a foreign symbol: {int(e.fails.sum())}')
    late = d[d.wanted & ~d.row]
    print(f'{len(late)} common series stop from 2020-12-14 on without a filing behind it, no row:', *late.symbol)
    x = chain[chain.sid.isin(s.sid[s.is_common]) & chain.base.eq('common')]
    name = x.name.fillna('').str.upper()
    odd = x[name.str.contains(LISTED, regex=True) & ~name.str.contains(FINE) | ~x.kind.isin(['plain', 'class'])]
    print(f'{len(odd)} common stocks with the name or symbol of a fund, warrant, unit or preferred:', *odd.symbol)
    need(odd.empty, 'read them and put them into hand/categories.csv')
    print('hand lists', {p.name: len(pd.read_csv(p)) for p in sorted(HAND.glob('*.csv'))})


if __name__ == '__main__':
    check(FROZEN)
    print('the format page holds')
    report(FROZEN)
    side()
