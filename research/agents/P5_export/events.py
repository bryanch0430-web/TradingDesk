"""events.parquet: one row per 8-K or 8-K/A with Item 2.02 (Item 12 before 2004-08-23), with its security.

No rule of the study is applied. The security is chosen at the last close strictly before acceptance (filing without
a header time: at the close of the filing date, reading 5). Nothing after that close is read.
"""

import re

import numpy as np
import pandas as pd

import cal
import mapping
from config import HAND, INPUTS, OLD_ITEMS_UNTIL, TEST_FILERS, YEARS, db, lost_hand_lines
from words import Companies, alike

FIRST_FILING = '2004-01-01'  # the price files begin on 2004-01-02
CARRIED = ('carried_forward', 'carried_back')


def population() -> pd.DataFrame:
    """Every (company, filing). `acceptance` only from the filing header."""
    p = {k: INPUTS[k].as_posix() for k in ('filings', 'announcements', 'events_joined')}
    token = "list_contains(string_split(replace(items, ' ', ''), ','), '{}')"
    d = (
        db()
        .execute(f"""
    with f as (select cik::bigint cik, accessionNumber accession, form, filingDate filing_date, reportDate rep, items
               from '{p['filings']}' where form in ('8-K', '8-K/A') and filingDate between '{FIRST_FILING}'
               and '2020-12-31' and ({token.format('2.02')} or (filingDate < '{OLD_ITEMS_UNTIL}'
               and {token.format('12')}))),
    z as (select cik::bigint cik, accession_number accession, announced_at acceptance, ticker zip_ticker,
                 ticker_confidence confidence from '{p['announcements']}'),
    e as (select cik, accessionNumber accession, category m_category, exchange m_exchange,
                 permaticker m_permaticker, base m_ticker from '{p['events_joined']}')
    select f.*, z.acceptance, z.zip_ticker, z.confidence, e.m_category, e.m_exchange, e.m_permaticker, e.m_ticker
    from f left join z using (cik, accession) left join e using (cik, accession)
    where cik not in {TEST_FILERS} order by cik, filing_date, accession""")
        .df()
    )
    assert not d.duplicated(['cik', 'accession']).any()
    d['acceptance'] = pd.to_datetime(d.acceptance, utc=True).astype('datetime64[us, UTC]')
    d['report_date'] = pd.to_datetime(d.rep.where(d.rep.str.len() == 10), errors='coerce').astype('datetime64[s]')
    d['filing_date'] = pd.to_datetime(d.filing_date).astype('datetime64[s]')
    d['m_permaticker'] = d.m_permaticker.astype('string')
    return fill_master(d).drop(columns='rep')


def fill_master(d: pd.DataFrame) -> pd.DataFrame:
    """The joined table has no 8-K/A and nothing before 2004-08-23: take the row of the company's nearest filing."""
    cols = ['m_category', 'm_exchange', 'm_permaticker', 'm_ticker']
    d = d.sort_values(['filing_date', 'cik', 'accession'], ignore_index=True)
    have = d.loc[d.m_permaticker.notna(), ['cik', 'filing_date', *cols]]
    near = pd.merge_asof(d[['cik', 'filing_date']], have, on='filing_date', by='cik', direction='nearest')
    for c in cols:
        d[c] = d[c].fillna(near[c])
    return d.sort_values(['cik', 'filing_date', 'accession'], ignore_index=True)


def last_close_before(d: pd.DataFrame) -> np.ndarray:
    """Index in cal.days() of the last session whose close is strictly before the news."""
    day, _, close = cal.sessions()
    ends = pd.DatetimeIndex(day) + pd.to_timedelta(close, unit='m')
    ends = ends.tz_localize(cal.NY).tz_convert('UTC').tz_localize(None).to_numpy('datetime64[us]')
    known = d.acceptance.notna().to_numpy()
    acc = d.acceptance.dt.tz_localize(None).to_numpy('datetime64[us]')
    by_clock = np.searchsorted(ends, np.where(known, acc, ends[0]), side='left') - 1
    by_date = np.searchsorted(day, d.filing_date.to_numpy('datetime64[D]'), side='right') - 1
    return np.where(known, by_clock, by_date)


def company_classes(c: pd.DataFrame, best: pd.DataFrame) -> np.ndarray:
    """Is the candidate another class of the same company as the best-proven security of its event?

    The master files strangers and notes under a company (CDL and RCD, two funds, for Reading and Ready Capital),
    so besides one company number a spelling of the class or an entry in hand/classes.csv is needed.
    """
    b = best.reindex(c.eid)
    company = c.cik_master.eq(b.cik_master.to_numpy()) | c.permaticker.eq(b.permaticker.to_numpy()).fillna(False)
    klass = c.category.fillna('').str.contains('Class') & b.category.fillna('').str.contains('Class').to_numpy()
    groups = [set(x.split()) for x in pd.read_csv(HAND / 'classes.csv').symbols]
    names = list(zip(c.symbol, b.symbol, strict=True))
    pairs = {p: any(set(p) <= g for g in groups) for p in set(names)}
    listed = np.array([pairs[x] for x in names], bool)
    letters = np.array([mapping.same_letters(x, y) for x, y in names], bool)
    return ((company & klass).to_numpy(bool) & letters) | (company.to_numpy(bool) & listed)


def pick(c: pd.DataFrame) -> pd.DataFrame:
    """One security per event: the best-proven one, then its company's class with the highest median volume."""
    c = c.sort_values(['eid', 'rank', 'med', 'sid'], ascending=[True, False, False, True])
    if 'sister' not in c:
        c['sister'] = False
    best = c[~c.sister].drop_duplicates('eid').set_index('eid')
    c = c[c.eid.isin(best.index)]
    itself = c.sid.eq(c.eid.map(best.sid)).to_numpy()
    klass = company_classes(c, best)
    same = c.cik_master.eq(c.eid.map(best.cik_master)) | c.permaticker.eq(c.eid.map(best.permaticker)).fillna(False)
    rival = c[~same.to_numpy(bool) & ~itself].groupby('eid')['rank'].max()
    c = c[klass | itself]
    c = c.assign(n_class=c.groupby('eid').sid.transform('size'))
    c = c.sort_values(['eid', 'med', 'sid'], ascending=[True, False, True]).drop_duplicates('eid').set_index('eid')
    c['rank_best'] = best['rank'].reindex(c.index)
    c['anchored'] = best.anchored.reindex(c.index)
    c['margin'] = (best['rank'] - rival).reindex(c.index).fillna(99).astype(int)
    return c


def refuted(best: pd.DataFrame, cik: pd.Series, chain: pd.DataFrame) -> set[int]:
    """Securities whose `cik_zip` is wrong: two or more events of that filer while the symbol traded, most of them on
    another security. Cause: the ticker table carries a ticker back before its first observation."""
    x = pd.DataFrame({'cik': cik.reindex(best.index).astype(float), 'at': best['at'], 'sid': best.sid})
    c = db()
    c.register('x', x)
    c.register('ch', chain[chain.cik_zip.notna()])
    q = c.execute("""select ch.sid from ch join x on x.cik = ch.cik_zip and x.at between ch.s0 and ch.s1
                     group by 1 having count(*) >= 2 and avg((x.sid <> ch.sid)::int) > .5""")
    return {int(r[0]) for r in q.fetchall()}


def sisters(c: pd.DataFrame, stocks: pd.DataFrame) -> pd.DataFrame:
    """Other classes of the best-proven security's company that trade on that day and are no candidates yet, because
    the ticker table gives them another company number or none (GOOGL for Google Inc, FOXA for Fox, FCE.A)."""
    best = pick(c.assign(med=0.0))
    q = db()
    q.register('b', best[['sid', 'cik', 'at', 'cik_master', 'permaticker']].reset_index())
    q.register('ch', stocks)
    x = q.execute("""select b.eid, b.cik, b.at, ch.sid, ch.symbol, ch.kind, ch.category, ch.exchange, ch.permaticker,
                          ch.name, ch.cik_master, ch.cik_zip
                   from (select b.eid, ch.sid, ch.s0 from b join ch on ch.cik_master = b.cik_master
                           where ch.sid <> b.sid and b.at between ch.s0 and ch.s1
                         union select b.eid, ch.sid, ch.s0 from b join ch on ch.permaticker = b.permaticker
                           where ch.sid <> b.sid and b.at between ch.s0 and ch.s1) u
                   join b using (eid) join ch on ch.sid = u.sid and ch.s0 = u.s0""").df()
    x = x[company_classes(x, best)]
    known = pd.MultiIndex.from_frame(c[['eid', 'sid']])
    x = x[~pd.MultiIndex.from_frame(x[['eid', 'sid']]).isin(known)]
    flags = {
        k: False for k in ('by_ticker', 'by_filer', 'by_own', 'by_perma', 'by_master', 'as_of', 'anchored', 'observed')
    }
    return x.assign(rank=0, sister=True, no_filer=x.cik_zip.isna(), **flags)


def by_hand(d: pd.DataFrame, stocks: pd.DataFrame) -> pd.DataFrame:
    """hand/mapped.csv: company, symbol and filing days whose security was looked up by hand. It is the only
    candidate then. A line that matches no filing stops the build."""
    h = pd.read_csv(HAND / 'mapped.csv', parse_dates=['first', 'last'])
    x = d[['cik', 'filing_date', 'k']].reset_index(names='eid').merge(h.reset_index(names='line'), on='cik')
    x = x[x.filing_date.between(x['first'], x['last'])]
    x = x[['eid', 'cik', 'k', 'symbol', 'line']].merge(stocks.drop(columns='cik', errors='ignore'), on='symbol')
    x = x[x.k.between(x.s0, x.s1)]
    assert x.eid.is_unique
    if lost := set(h.index) - set(x.line):
        lost_hand_lines(f'hand/mapped.csv has lines without a filing:\n{h.loc[sorted(lost)].to_string()}')
    flags = {k: False for k in ('by_ticker', 'by_filer', 'by_own', 'by_perma', 'by_master', 'as_of')}
    x = x.rename(columns={'k': 'at'}).assign(rank=50, sister=False, anchored=True, observed=True, **flags)
    cols = ['eid', 'cik', 'at', 'sid', 'symbol', 'kind', 'category', 'exchange', 'permaticker', 'name', 'cik_master']
    return x[[*cols, 'cik_zip', 'rank', 'sister', 'anchored', 'observed', *flags]].assign(no_filer=x.cik_zip.isna())


def choose(d: pd.DataFrame, chain: pd.DataFrame) -> pd.DataFrame:
    """Candidates of every event with their volume, reduced by `pick`. Two passes, as in P3's module."""
    ev = pd.DataFrame(
        {
            'eid': d.index,
            'cik': d.cik.astype(float),
            'zkey': d.zip_ticker.map(mapping.key),
            'mkey': d.m_ticker.map(mapping.key),
            'perma': d.m_permaticker.fillna(''),
            'as_of': d.confidence.eq('as_of'),
            'at': d.k,
        }
    )
    stocks = chain[chain.kind.isin(mapping.STOCK_KINDS)]
    first = pick(mapping.candidates(ev, stocks).assign(med=0.0))
    bad = refuted(first, d.cik, stocks)
    c = mapping.candidates(ev, stocks.assign(cik_zip=stocks.cik_zip.mask(stocks.sid.isin(bad))))
    c = c[c.category.fillna('Common Stock').str.contains('Common Stock') | c.observed]
    h = by_hand(d, stocks)
    c = pd.concat([c[~c.eid.isin(h.eid)].assign(sister=False), h], ignore_index=True)
    c = pd.concat([c, sisters(c, stocks)], ignore_index=True)
    c = c.merge(mapping.volume(c[['eid', 'sid', 'at']]), on=['eid', 'sid'], how='left')
    c = c.fillna({'med': 0.0, 'traded': 0})
    c['has_bar'] = c.has_bar.eq(True)
    return c


def cross_filer(d: pd.DataFrame, near: int = 45, far: int = 120) -> pd.Series:
    """Another filer has better evidence for the security within `near` days, or on both sides within `far` days."""
    x = d.loc[d.sid.notna(), ['sid', 'cik', 'accession', 'filing_date', 'rank_best']].reset_index(names='eid')
    c = db()
    c.register('x', x)
    q = c.execute(f"""
    with j as (select a.eid, a.rank_best ra, b.rank_best rb,
                      date_diff('day', a.filing_date::date, b.filing_date::date) dd
               from x a join x b on a.sid = b.sid and a.cik <> b.cik and a.accession <> b.accession
               where abs(date_diff('day', a.filing_date::date, b.filing_date::date)) <= {far})
    select eid, bool_or(rb > ra and abs(dd) <= {near})
                or (bool_or(rb > ra and dd <= 0) and bool_or(rb > ra and dd >= 0)) conflict
    from j group by 1""").df()
    return q.set_index('eid').conflict.reindex(d.index).eq(True)


def hand_pairs(d: pd.DataFrame) -> np.ndarray:
    """Rows whose (company, symbol, filing day) stands in hand/wrong_company.csv."""
    h = pd.read_csv(HAND / 'wrong_company.csv', parse_dates=['first', 'last'])
    x = d[['cik', 'symbol', 'filing_date']].reset_index(names='eid').merge(h, on=['cik', 'symbol'])
    hit = x[x.filing_date.between(x['first'], x['last'])]
    return d.index.isin(hit.eid)


def refuse(d: pd.DataFrame, facts: Companies) -> pd.Series:
    """Why the chosen security belongs to another company; '' if nothing speaks against it.

    hand      hand/wrong_company.csv
    carried   the only link is a ticker carried over from another day (never observed with this security), and neither
              the SEC number nor any name of the filer fits the security
    unproven  the filer's own observed ticker is another one; only the master's present lists tie it to the symbol
    conflict  another filer has better evidence for the security near that day
    hand/right_company.csv lists the pairs read by hand that are right all the same.
    """
    score = {}
    pairs = d.loc[d.sid.notna(), ['cik', 'name']].drop_duplicates()
    for cik, name in zip(pairs.cik, pairs.name, strict=True):
        score[cik, name] = (
            max((alike(a, name) for a in facts.names(cik)), default=0.0) if isinstance(name, str) else np.nan
        )
    d['name_score'] = [score.get(x, np.nan) for x in zip(d.cik, d.name, strict=True)]
    z, k = d.zip_ticker.map(mapping.key), d.symbol.fillna('').str.replace('.', '', regex=False)
    alike_ticker = np.array([a.startswith(b) for a, b in zip(k, z, strict=True)], bool)
    has = d.sid.notna()
    seen = d.confidence.isin(['as_of', 'carried_forward']) & z.ne('')
    unproven = has & seen & ~alike_ticker & d.rank_best.lt(6)
    carried = has & d.by_ticker.eq(True) & ~d.observed.eq(True) & ~d.anchored.eq(True)
    carried &= d.cik_master.ne(d.cik) & d.name_score.lt(0.5)
    right = pd.read_csv(HAND / 'right_company.csv')
    fine = pd.MultiIndex.from_frame(d[['cik', 'symbol']]).isin(pd.MultiIndex.from_frame(right[['cik', 'symbol']]))
    rules = [hand_pairs(d), carried & ~fine, unproven & ~fine, cross_filer(d) & ~fine]
    return pd.Series(np.select(rules, ['hand', 'carried', 'unproven', 'conflict'], ''), d.index)


CHOSEN = ['sid', 'symbol', 'category', 'exchange', 'permaticker', 'name', 'cik_master', 'cik_zip', 'by_ticker']
CHOSEN += ['by_own', 'observed', 'anchored', 'rank_best', 'n_class', 'med', 'traded', 'has_bar', 'bar_symbol']


def attach(d: pd.DataFrame, chain: pd.DataFrame, facts: Companies) -> pd.DataFrame:
    """Security of every row. A refused security is taken out with the other classes of its
    company, and the next best candidate is tried."""
    c = choose(d, chain)
    refused = pd.Series('', d.index)
    first = pd.Series(None, d.index, dtype=object)
    for _ in range(4):
        x = d.join(pick(c)[CHOSEN])
        why = refuse(x, facts)
        bad = why.ne('')
        if not bad.any():
            break
        refused = refused.where(~bad | refused.ne(''), why)
        first = first.where(~bad | first.notna(), x.symbol)
        c = c[~c.eid.isin(x.index[bad]) | ~(c.sid.eq(c.eid.map(x.sid)) | company_classes(c, x))]
    else:
        raise AssertionError('wrong companies keep coming back')
    x['refused'], x['refused_symbol'] = refused, first
    return x


def only_listed(d: pd.DataFrame, chain: pd.DataFrame) -> pd.DataFrame:
    """Rows of companies that ever had a listed stock. Before `one_per_accession`, so that a subsidiary without a
    stock never takes the place of its parent on a shared filing."""
    ours = chain[chain.base.isin(['common', 'partnership', 'canadian', 'adr'])]
    numbers = [d.cik[d.sid.notna()], ours.cik_zip.dropna(), ours.cik_master.dropna()]
    return d[d.cik.isin(set(pd.concat(numbers).astype(int)))]


def one_per_accession(d: pd.DataFrame) -> pd.DataFrame:
    """Several companies on one filing: a security comes first, then the higher volume, then the better evidence."""
    d = d.assign(none=d.sid.isna(), had=d.refused.ne(''), r=d.rank_best.fillna(0), m=d.med.fillna(-1))
    order = ['accession', 'none', 'm', 'r', 'had', 'cik']
    d = d.sort_values(order, ascending=[True, True, False, False, True, True], kind='stable')
    return d.drop_duplicates('accession').drop(columns=['none', 'had', 'r', 'm'])


def add_words(d: pd.DataFrame, chain: pd.DataFrame, facts: Companies) -> pd.DataFrame:
    """Category and exchange of the security on the day of the last close before the news. chain: `with_words`."""
    c = db()
    c.register('d', d.loc[d.sid.notna(), ['sid', 'k']].reset_index(names='eid').astype({'sid': int}))
    c.register('ch', chain[['sid', 's0', 's1', 'base', 'ex']])
    q = c.execute('select eid, base, ex from d join ch on ch.sid = d.sid and d.k between ch.s0 and ch.s1').df()
    assert q.eid.is_unique and len(q) == d.sid.notna().sum()
    q = q.set_index('eid').reindex(d.index)
    day = cal.days()[d.k.to_numpy()].astype(str)
    has = d.sid.notna().to_numpy()
    d['word'] = [facts.word(a, b, w) if h else '' for a, b, w, h in zip(d.cik, day, q.base, has, strict=True)]
    d['ex'] = q.ex.fillna('')
    return d


def base_session(d: pd.DataFrame) -> np.ndarray:
    """Session b of readings 2 and 5: k, or the session before the report date when that lies one session earlier."""
    day = cal.days()
    ny = d.acceptance.dt.tz_convert(cal.NY).dt.tz_localize(None).to_numpy('datetime64[D]')
    acc = np.where(d.acceptance.notna().to_numpy(), ny, d.filing_date.to_numpy('datetime64[D]'))
    rep = d.report_date.to_numpy('datetime64[D]')
    known = ~np.isnat(rep)
    rep = np.where(known, rep, acc)
    away = np.searchsorted(day, acc, side='right') - np.searchsorted(day, rep, side='right')
    before = np.searchsorted(day, rep, side='left') - 1
    return np.where(known & (away == 1), np.minimum(before, d.k), d.k)


def prove(d: pd.DataFrame, chain: pd.DataFrame) -> pd.DataFrame:
    """Reads the panel's bars again: does the security trade on session b (`b`) and k under this symbol?

    bar_b, bar_k: the panel's symbol on that day, null without a bar. wrong_bar: a bar exists under another symbol
    that is no symbol of the security's own chain on that day.
    """
    d['b'] = base_session(d)
    x = d.loc[d.sid.notna(), ['sid', 'symbol', 'k', 'b']].reset_index(names='eid').astype({'sid': int})
    c = db()
    c.register('x', x)
    c.register('days', pd.DataFrame({'d': cal.days().astype('datetime64[us]'), 'si': np.arange(len(cal.days()))}))
    c.register('ch', chain[['sid', 'symbol', 's0', 's1']])
    files = [INPUTS[f'bars_{y}'].as_posix() for y in YEARS]
    c.execute(f"""create table p as select b.sid, b.symbol, s.si from read_parquet({files}) b
                  join (select d::date d, si from days) s using (d)
                  where (b.sid, s.si) in (select (sid, k) from x union select (sid, b) from x)""")
    q = c.execute("""select x.eid, pk.symbol bar_k, pb.symbol bar_b, cb.symbol chain_b
                     from x left join p pk on pk.sid = x.sid and pk.si = x.k
                     left join p pb on pb.sid = x.sid and pb.si = x.b
                     left join ch cb on cb.sid = x.sid and x.b between cb.s0 and cb.s1""").df()
    assert q.eid.is_unique
    d = d.join(q.set_index('eid'))
    d['fails'] = (d.bar_k.notna() & d.bar_k.ne(d.symbol)) | (d.bar_b.notna() & d.bar_b.ne(d.chain_b))
    return d


def bare(symbol: str) -> str:
    """The bars keep Nasdaq's fifth letter E (late report), D (new shares) and Q (bankruptcy); the chain does not."""
    return re.sub(r'\.[DEQ]$', '', symbol)


COLUMNS = ['event_id', 'cik', 'accession', 'form', 'symbol', 'sid', 'category', 'exchange', 'acceptance']
COLUMNS += ['filing_date', 'report_date', 'items', 'drop_reason']


def finish(d: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """The columns of the format page, and the side table with everything behind them.

    d: rows after `attach`, `only_listed`, `one_per_accession`, `add_words` and `prove`. A row whose security trades
    on b or k under another symbol than its own loses the security (no_sid). A refused row is wrong_company, without
    security and with the refused symbol, so that no program can trade it by mistake. A row without security
    has the category 'other' and no exchange, since the page has no word for it.
    """
    other = d.bar_k.notna() & (d.bar_k.map(bare, na_action='ignore') != d.symbol)
    other |= d.bar_b.notna() & (d.bar_b.map(bare, na_action='ignore') != d.chain_b)
    d['fails'] = other.astype(bool)
    has = d.sid.notna() & ~d.fails
    d['drop_reason'] = np.select([has, d.refused.ne('')], ['', 'wrong_company'], 'no_sid')
    d['chain_symbol'] = d.symbol
    on_b = d.bar_b.fillna(d.chain_b).fillna(d.symbol)  # as the bars spell it on b, else as the chain does
    d['symbol'] = on_b.where(has, d.refused_symbol).astype('string')
    d['sid'] = d.sid.where(has).astype('Int32')
    d['category'], d['exchange'] = d.word.where(has, 'other'), d.ex.where(has, '')
    d['event_id'] = d.cik.astype(str) + '_' + d.accession
    d = d.sort_values(['filing_date', 'accession'], ignore_index=True)
    return d[COLUMNS], d
