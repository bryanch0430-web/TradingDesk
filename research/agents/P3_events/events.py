"""One table of tradable earnings events from Item 2.02 8-Ks, 2004-08-23..2020-12-31.

Order of the rules (each event keeps the FIRST reason it fails, plus a flag for every rule):
  1 population   form 8-K with Item 2.02, not an EDGAR test filer, accepted in the window
  2 security     a common stock of the security master (domestic, ADR and Canadian are three separate sets)
  3 repeat       an earlier Item 2.02 event of the company within 45 calendar days (any event, kept or not)
  4 report date  missing, after the acceptance date, or more than one session before it
  5 bars         price files: symbol known at the base session; bars at base, reaction, entry; entry in 2020
The share class with the highest mean dollar volume in the 60 sessions up to the base session is kept.

usage: python events.py [fallback]   writes events.parquet, waterfall_*.csv; fallback works without P2's chain
"""

import json
import sys

import cal
import numpy as np
import pandas as pd
import symbols
from chain import freeze, load_bars, load_chain, load_stretches
from paths import FIRST_DAY, HF, LAST_DAY, OUT, SEC, TEST_FILERS, VD, db
from timing import repeats, timing

SETS = {'Domestic Common Stock': 'main', 'ADR Common Stock': 'adr', 'Canadian Common Stock': 'canadian'}
# By the company's present name at the SEC; the security master files units of partnerships as common stock.
PARTNERSHIP = r'\bL\.?\s?P\.?\s*(?:$|[,/(])|LIMITED PARTNERSHIP'


def population() -> pd.DataFrame:
    """Every (company, filing) of form 8-K with Item 2.02 (Item 12 before 2004-08-23, only to look back)."""
    c = db()
    d = c.execute(f"""
    with f as (select cik, accessionNumber accession, filingDate filed, reportDate rep,
                 acceptanceDateTime t, items,
                 list_contains(string_split(replace(items, ' ', ''), ','), '2.02') i202
               from read_parquet('{SEC.as_posix()}/filings.parquet') where form = '8-K'),
    z as (select cik::bigint cik, accession_number accession, announced_at, ticker zip_ticker,
                 ticker_confidence
          from read_parquet('{VD.as_posix()}/zip_announcements.parquet')),
    e as (select cik, accessionNumber accession, category m_category, exchange m_exchange,
                 permaticker m_permaticker, base m_ticker
          from read_parquet('{VD.as_posix()}/events_joined.parquet'))
    select f.*, coalesce(z.announced_at, f.t::timestamptz) accepted_utc,
           case when z.announced_at is null then 'sec_zip' else 'filing_header' end time_source,
           z.zip_ticker, z.ticker_confidence, e.m_category, e.m_exchange, e.m_permaticker, e.m_ticker
    from f left join z using (cik, accession) left join e using (cik, accession)
    order by cik, accepted_utc, accession""").df()
    assert not d.duplicated(['cik', 'accession']).any()
    d['accepted_utc'] = pd.to_datetime(d.accepted_utc, utc=True).astype('datetime64[s, UTC]')
    d['accepted_ny'] = d.accepted_utc.dt.tz_convert(cal.NY).dt.tz_localize(None)
    d['report_date'] = pd.to_datetime(d.rep.where(d.rep.str.len() == 10), errors='coerce').astype(
        'datetime64[s]'
    )
    d['m_permaticker'] = d.m_permaticker.astype('string')
    return d.drop(columns=['t', 'rep'])


CLASS_LETTERS = 'ABCKL'


def same_letters(a: str, b: str) -> bool:
    """Two symbols that differ by a class letter only: GOOG and GOOGL, CENT and CENT.A, BF.A and BF.B."""
    a, b = sorted((a.replace('.', ''), b.replace('.', '')), key=len)
    if len(a) == len(b):
        return a == b or (
            len(a) > 2 and a[:-1] == b[:-1] and a[-1] in CLASS_LETTERS and b[-1] in CLASS_LETTERS
        )
    return b[:-1] == a and b[-1] in CLASS_LETTERS


def pick(c: pd.DataFrame) -> pd.DataFrame:
    """One security per event: the best-proven one, then its company's class with the most dollar volume.

    c: candidate rows (eid, sid, rank, dv60, category, cik_master). Returns one row per eid. `margin` is the
    rank of the best candidate minus that of the best one of ANOTHER company: 0 is ambiguous, 99 no rival.
    Two classes of one company differ by a class letter only. The master's numbers cannot tell: they put
    strangers under a company (CDL and RCD, two funds, for Reading and Ready Capital; NRC beside NRCI).
    """
    c = c.sort_values(['eid', 'rank', 'dv60', 'sid'], ascending=[True, False, False, True])
    best = c.drop_duplicates('eid').set_index('eid')
    klass = c.category.fillna('').str.contains('Class') & c.eid.map(best.category).fillna('').str.contains(
        'Class'
    )
    company = c.cik_master.eq(c.eid.map(best.cik_master)) | c.permaticker.eq(
        c.eid.map(best.permaticker)
    ).fillna(False)
    itself = c.sid.eq(c.eid.map(best.sid))
    rival = c[~company & ~itself].groupby('eid')['rank'].max()
    names = zip(c.symbol, c.eid.map(best.symbol), strict=True)
    alike = np.array([same_letters(x, y) for x, y in names], bool)
    c = c[(company & klass & alike) | itself]
    c = c.assign(n_class=c.groupby('eid').sid.transform('size'))
    c = (
        c.sort_values(['eid', 'dv60', 'sid'], ascending=[True, False, True])
        .drop_duplicates('eid')
        .set_index('eid')
    )
    c['rank_best'] = best['rank'].reindex(c.index)
    c['margin'] = (best['rank'] - rival).reindex(c.index).fillna(99).astype(int)
    return c


def refuted(best: pd.DataFrame, cik: pd.Series, chain: pd.DataFrame) -> set[int]:
    """Securities whose `cik_zip` is wrong: at least two events of that filer while the symbol traded, most of
    them on another security. Cause: the ticker table carries a ticker back before its first observation."""
    x = pd.DataFrame({'cik': cik.reindex(best.index).astype(float), 'at': best['at'], 'sid': best.sid})
    c = db()
    c.register('x', x)
    c.register('ch', chain[chain.cik_zip.notna()])
    q = c.execute("""select ch.sid from ch join x on x.cik = ch.cik_zip and x.at between ch.s0 and ch.s1
                     group by 1 having count(*) >= 2 and avg((x.sid <> ch.sid)::int) > .5""")
    return {int(r[0]) for r in q.fetchall()}


def choose_security(d: pd.DataFrame) -> pd.DataFrame:
    """Candidates of every event with their dollar volume up to the base session, reduced by `pick`.

    Two passes: the first shows which symbols the ticker table gave to the wrong filer, the second drops them.
    """
    ev = pd.DataFrame(
        {
            'eid': d.index,
            'cik': d.cik.astype(float),
            'zkey': d.zip_ticker.map(symbols.key),
            'mkey': d.m_ticker.map(symbols.key),
            'perma': d.m_permaticker.fillna(''),
            'as_of': d.ticker_confidence.eq('as_of'),
            'at': d.base,
        }
    )
    chain = load_chain()
    first = pick(symbols.candidates(ev, chain).assign(dv60=0.0))
    first['at'] = d.base.reindex(first.index)
    bad = refuted(first, d.cik, chain)
    print('symbols given to the wrong filer:', len(bad))
    c = symbols.candidates(ev, chain.assign(cik_zip=chain.cik_zip.mask(chain.sid.isin(bad))))
    c = c[c.category.fillna('Common Stock').str.contains('Common Stock') | c.observed]
    q = c[['eid', 'sid']].merge(d[['base']], left_on='eid', right_index=True)
    c = c.merge(symbols.dollar_volume(q), on=['eid', 'sid'], how='left')
    return pick(c.fillna({'dv60': 0.0, 'n60': 0, 'has_base': False}))


def set_of(category: pd.Series) -> pd.Series:
    base = category.fillna('').str.replace(r' (Primary|Secondary) Class$', '', regex=True)
    return base.map(SETS).fillna('')


def attach_security(d: pd.DataFrame) -> pd.DataFrame:
    c = choose_security(d)
    d = d.join(
        c[
            [
                'sid',
                'sid_p2',
                'symbol',
                'category',
                'exchange',
                'permaticker',
                'by_ticker',
                'by_filer',
                'by_master',
                'by_own',
                'by_perma',
                'rank',
                'rank_best',
                'n_class',
                'margin',
                'dv60',
                'n60',
                'has_base',
            ]
        ]
    )
    # The chain's master row counts when it names this company and a common stock; else the row found by the
    # filer's own number (the master gives ARNC and HWM to a preferred stock of the same company).
    named = d.by_perma.eq(True) | d.by_master.eq(True)
    own = named & d.category.fillna('').str.contains('Common Stock')
    d['cat_source'] = np.select([own | d.m_category.notna(), d.category.notna()], ['filer', 'symbol'], '')
    for k in ('category', 'exchange', 'permaticker'):
        d[k] = d[k].where(own, d['m_' + k].fillna(d[k]))
    d['stock_set'] = set_of(d.category)
    for k in ('has_base', 'by_ticker', 'by_filer', 'by_master', 'by_own', 'by_perma'):
        d[k] = d[k].fillna(False).astype(bool)
    x = (
        d[d.sid.notna()]
        .reset_index()[['index', 'sid', 'base', 'r', 'entry']]
        .rename(columns={'index': 'eid'})
    )
    x['sid'] = x.sid.astype(int)
    e = symbols.exists_after(x).set_index('eid')
    d['has_r'] = e.has_r.reindex(d.index).fillna(False).astype(bool)
    d['has_entry'] = e.has_entry.reindex(d.index).fillna(False).astype(bool)
    return d


def cross_filer(d: pd.DataFrame, near: int = 45, far: int = 120) -> pd.DataFrame:
    """Two filers on one security.

    sid_conflict: another filer has better evidence for the symbol within `near` days, or on both sides within
    `far` days (one side only is a change of SEC number, which is legitimate).
    sid_repeat: equal evidence and later within `near` days: first news counts across two SEC numbers.
    """
    x = d[d.sid.notna()][['sid', 'cik', 'accession', 'accepted_ny', 'rank']].reset_index(names='eid')
    c = db()
    c.register('x', x)
    q = (
        c.execute(f"""
    with j as (select a.eid, a.rank ra, b.rank rb,
                      date_diff('day', a.accepted_ny::date, b.accepted_ny::date) dd,
                      (b.accepted_ny, b.cik) < (a.accepted_ny, a.cik) earlier
               from x a join x b on a.sid = b.sid and a.cik <> b.cik
               where abs(date_diff('day', a.accepted_ny::date, b.accepted_ny::date)) <= {far})
    select eid, bool_or(rb > ra and abs(dd) <= {near})
                or (bool_or(rb > ra and dd <= 0) and bool_or(rb > ra and dd >= 0)) conflict,
           bool_or(rb = ra and earlier and abs(dd) <= {near}) sid_repeat
    from j group by 1""")
        .df()
        .set_index('eid')
    )
    d['sid_conflict'] = q.conflict.reindex(d.index).fillna(False).astype(bool)
    d['sid_repeat'] = q.sid_repeat.reindex(d.index).fillna(False).astype(bool)
    return d


def unproven(d: pd.DataFrame) -> pd.Series:
    """The chosen symbol rests on the master's present-day lists alone, although the filer's ticker was
    observed that day or before and is another one (not the chosen one less its class letter). Such matches
    include funds and strangers (AFT for Axesstel, FIEE for Zhone)."""
    z = d.zip_ticker.map(symbols.key)
    k = d.symbol.fillna('').str.replace('.', '', regex=False)
    alike = np.array([a.startswith(b) for a, b in zip(k, z, strict=True)], bool)
    seen = d.ticker_confidence.isin(['as_of', 'carried_forward']) & z.ne('')
    return seen & ~alike & d.rank_best.lt(6)


def reasons(d: pd.DataFrame, last_session: int) -> pd.Series:
    """First failed rule, '' when the event is kept."""
    day = cal.days()
    rules = [
        ('1_test_filer', d.cik.isin(TEST_FILERS)),
        ('1_outside_window', d.outside),
        ('2_symbol_without_master_row', d.stock_set.eq('') & d.sid.notna() & d.category.isna()),
        ('2_no_listed_common_stock', d.stock_set.eq('')),
        ('2_other_exchange', d.exchange.eq('OTC')),
        ('3_repeat_45d', d.repeat),
        ('4_' + d.timing_drop, d.timing_drop.ne('')),
        ('5_entry_after_2020', day[d.entry] > np.datetime64(LAST_DAY)),
        ('5_not_yet_built', d.entry > last_session),
        ('5_no_symbol_in_price_files', d.sid.isna()),
        ('5_symbol_ambiguous', d.margin.eq(0)),
        ('5_symbol_unproven', unproven(d)),
        ('5_symbol_of_another_filer', d.sid_conflict),
        ('5_repeat_other_cik_45d', d.sid_repeat),
        ('5_no_bar_at_base', ~d.has_base),
        ('5_no_bar_at_reaction', ~d.has_r),
        ('5_no_bar_at_entry', ~d.has_entry),
    ]
    return pd.Series(np.select([m for _, m in rules], [n for n, _ in rules], ''), d.index)


def build(without_p2: bool = False) -> tuple[pd.DataFrame, dict]:
    sha = freeze(without_p2)
    d = population()
    d = d.join(timing(d.accepted_ny, d.report_date))
    d = d.join(repeats(d.cik, d.accepted_ny, d.accession))
    ad = d.accepted_ny.dt.strftime('%Y-%m-%d')
    # Accepted in the evening, dated and filed on the next session: the news is not older than the acceptance.
    d['next_day_date'] = (
        d.timing_drop.eq('report_after_acceptance') & d.lag.eq(-1) & d.report_date.eq(pd.to_datetime(d.filed))
    )
    d['timing_drop'] = d.timing_drop.mask(d.next_day_date, '')
    d = d[d.i202].copy()
    d['outside'] = (ad < FIRST_DAY) | (ad > LAST_DAY)
    last_file = max(HF.glob('d_*.parquet')).stem[2:]
    last_session = int(np.flatnonzero(cal.days().astype('datetime64[M]').astype(str) <= last_file)[-1])
    d = d.reset_index(drop=True)
    d['base'] = np.where(d.timing_drop.eq(''), d.base, d.r - 1)
    d = cross_filer(attach_security(d))
    d['drop_reason'] = reasons(d, last_session)
    info = {
        'chain_sha256': sha,
        'price_months': len(list(HF.glob('d_*.parquet'))),
        'last_price_month': last_file,
    }
    return d, info


def output(d: pd.DataFrame) -> pd.DataFrame:
    """Dates instead of session indices; sessions in 2021 become empty."""
    day = cal.days().astype('datetime64[s]')
    o = pd.DataFrame(
        {'event_id': d.cik.astype(str) + '_' + d.accession, 'cik': d.cik, 'accession': d.accession}
    )
    o['year'] = d.accepted_ny.dt.year
    o['stock_set'], o['symbol'] = d.stock_set, d.symbol
    o['sid'], o['series_id'] = d.sid_p2.astype('Int64'), d.sid.astype('Int64')
    names = pd.read_parquet(SEC / 'companies.parquet', columns=['cik', 'name']).set_index('cik').name
    o['partnership'] = d.cik.map(names).fillna('').str.contains(PARTNERSHIP, case=False)
    o['permaticker'], o['category'], o['exchange'], o['cat_source'] = (
        d.permaticker,
        d.category,
        d.exchange,
        d.cat_source,
    )
    o['map_rank'], o['map_margin'] = d['rank'].astype('Int64'), d.margin.astype('Int64')
    o['n_class'] = d.n_class.astype('Int64')
    for k in (
        'by_ticker',
        'by_filer',
        'by_master',
        'by_own',
        'by_perma',
        'zip_ticker',
        'ticker_confidence',
        'accepted_utc',
        'accepted_ny',
        'time_source',
        'session',
        'report_date',
        'lag',
        'items',
    ):
        o[k] = d[k]
    for k in ('base', 'base_d0', 'r', 'entry'):
        x = pd.Series(day[d[k]], d.index)
        o[k + '_date'] = x.where(x < pd.Timestamp('2021-01-01'))
    o['reaction_sessions'] = d.r - d.base
    for k in (
        'dv60',
        'n60',
        'has_base',
        'has_r',
        'has_entry',
        'prev_days',
        'repeat',
        'repeat_greedy',
        'timing_drop',
        'next_day_date',
        'sid_conflict',
        'sid_repeat',
        'drop_reason',
    ):
        o[k] = d[k]
    o['keep'] = o.drop_reason.eq('')
    return o.sort_values(['accepted_utc', 'cik', 'accession'], ignore_index=True)


def waterfall(o: pd.DataFrame, which: str | None = None) -> pd.DataFrame:
    x = o if which is None else o[o.stock_set.eq(which)]
    t = pd.crosstab(x.drop_reason.replace('', '9_kept'), x.year)
    t['all'] = t.sum(axis=1)
    return t


def main(*args: str) -> None:
    d, info = build('fallback' in args)
    o = output(d)
    o.to_parquet(OUT / 'events.parquet', index=False)
    load_stretches().to_parquet(OUT / 'series_map.parquet', index=False)
    load_bars().to_parquet(OUT / 'series_bars.parquet', index=False)
    waterfall(o).to_csv(OUT / 'waterfall_all.csv')
    waterfall(o, 'main').to_csv(OUT / 'waterfall_main.csv')
    (OUT / 'events_info.json').write_text(json.dumps(info, indent=1))
    print(info)
    print(waterfall(o).to_string())
    print(o[o.keep].stock_set.value_counts().to_dict())


if __name__ == '__main__':
    main(*sys.argv[1:])
