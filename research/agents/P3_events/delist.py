"""Why each common stock's price series ends before 2020-12-15, and what a holder is assumed to receive.

end_type: ended; gap (same company and symbol trade again within 180 days, no bankruptcy: thin trading or a
halt); class_ended (another class of the company goes on trading); renamed (another symbol of the company
starts around the last day). `resumes_on`: first later day of the same company and symbol, however late.

reason: SEC filings of the company from 120 days before to 30 days after the last trading day, first match:
  bankruptcy        8-K item 1.03 (item 3 before 2004-08-23)
  acquisition       8-K item 2.01 or 5.01 (items 2 and 1 before 2004-08-23), see `doubtful_takeover`
  acquisition_docs  no such item, but a merger proxy, tender offer or going-private filing within 365 days
                    before, or merger communications (Form 425) in that time together with a Form 25 or 15
  delisting_notice  8-K item 3.01 alone
  form_25_15        Form 25 or 15 alone (15 days before to 30 days after)
  unknown           none of these
No price is read. `payoff` is a PROPOSAL: the share of the last price that a holder keeps. It is 1 for
take-overs and for series that go on elsewhere, else 0.70 (NYSE, AMEX) or 0.45 (Nasdaq). `payoff_high` cuts
only bankruptcies and delisting notices, for a sensitivity run.

usage: python delist.py            writes delist.parquet, delist_by_year.csv
"""

import cal
import numpy as np
import pandas as pd
from chain import load_chain
from paths import OUT, db

END = np.datetime64('2020-12-15')
BEFORE, AFTER, DOCS = 120, 30, 365
MERGER_FORMS = ('DEFM14A', 'DEFM14C', 'PREM14A', 'PREM14C', 'SC TO-T', 'SC 14D9', 'SC 13E3')
KEEP = {'NYSE': 0.70, 'NYSEMKT': 0.70, 'NASDAQ': 0.45}  # Shumway 1997: -30%; Shumway and Warther 1999: -55%


def ended(chain: pd.DataFrame, last_session: int) -> pd.DataFrame:
    """Last stretch of every security that ends before END and before the last session of the price files."""
    d = chain.sort_values(['sid', 's1']).drop_duplicates('sid', keep='last')
    first = chain.groupby('sid').s0.min()
    day = cal.days()
    d = d[(day[d.s1] < END) & (d.s1 < last_session)].copy()
    d['first_day'] = day[first.reindex(d.sid)].astype('datetime64[s]')
    d['last_day'] = day[d.s1].astype('datetime64[s]')
    return d


def add_company(d: pd.DataFrame, ev: pd.DataFrame, chain: pd.DataFrame) -> pd.DataFrame:
    """SEC number: filer of the last event on the security, else the chain's filer, else the master's company.

    When filer and master disagree and the filer's company trades on elsewhere, the master is right: the
    symbol was carried back to a time when another company used it. A number from the master alone is dropped
    when the company trades under another symbol at that time and the master knows only one class: then the
    present ticker belonged to somebody else.
    """
    good = ev[ev.sid.notna() & ~ev.sid_conflict].sort_values('accepted_utc')
    last = good.dropna(subset=['category']).drop_duplicates('sid', keep='last').set_index('sid')
    span = chain.groupby('sid').agg(s0=('s0', 'min'), s1=('s1', 'max'))
    one = chain.sort_values('s1').drop_duplicates('sid', keep='last').set_index('sid')
    e = pd.Series(span.index, span.index).map(last.cik).astype(float)
    end = one.groupby('cik_zip').s1.max()
    wrong = one.cik_master.notna() & one.cik_zip.ne(one.cik_master) & (one.cik_zip.map(end) > one.s1 + 5)
    filer = one.cik_zip.mask(wrong)
    span['cik'] = e.fillna(filer).fillna(one.cik_master)
    span['src'] = np.select(
        [e.notna(), filer.reindex(span.index).notna(), span.cik.notna()],
        ['event', 'filer', 'master'],
        '',
    )
    span['symbol'] = one.symbol
    span['n_events'] = good.groupby('sid').size().reindex(span.index).fillna(0).astype(int)
    d['cik'], d['cik_source'] = d.sid.map(span.cik), d.sid.map(span.src)
    d['n_events'] = d.sid.map(span.n_events)
    d['category'] = d.sid.map(last.category).fillna(d.category)
    d['exchange'] = d.sid.map(last.exchange).fillna(d.exchange)
    d['permaticker'] = d.sid.map(last.permaticker).fillna(d.permaticker)
    c = db()
    c.register('d', d[['sid', 'symbol', 'cik', 's1', 'cik_source']])
    c.register('o', span.reset_index().dropna(subset=['cik']))
    c.register('e', ev[['cik', 'accepted_ny']])
    c.register('l', d[['sid', 'cik', 'last_day']])
    q = (
        c.execute("""select d.sid, min(o.s0) filter (o.symbol = d.symbol and o.s0 > d.s1) resume,
        bool_or(o.s0 <= d.s1 - 20 and o.s1 > d.s1 + 5) other,
        bool_or(o.symbol <> d.symbol and o.s0 between d.s1 - 19 and d.s1 + 25 and o.s1 > d.s1 + 5) renamed,
        arg_min(o.sid, abs(o.s0 - d.s1)) filter (o.s1 > d.s1 + 5) next_sid
        from d join o on o.cik = d.cik and o.sid <> d.sid group by 1""")
        .df()
        .set_index('sid')
    )
    q = q.reindex(d.sid)
    day = cal.days()
    s2 = q.resume.fillna(0).astype(int).to_numpy()
    d['resumes_on'] = pd.Series(day[s2].astype('datetime64[s]'), d.index).where(s2 > 0)
    flag = {k: q[k].fillna(False).astype(bool).to_numpy() for k in ('other', 'renamed')}
    flag['gap'] = ((d.resumes_on - d.last_day).dt.days <= 180).to_numpy()
    klass = d.category.fillna('').str.contains('Class').to_numpy()
    doubtful = flag['other'] & d.cik_source.eq('master').to_numpy() & ~klass
    d['end_type'] = np.select(
        [doubtful, flag['gap'], flag['renamed'], flag['other']],
        ['ended', 'gap', 'renamed', 'class_ended'],
        'ended',
    )
    d['next_sid'] = pd.Series(q.next_sid.to_numpy(), d.index).where(d.end_type.ne('ended')).astype('Int64')
    d['cik'] = d.cik.mask(doubtful).astype('Int64')
    d['cik_source'] = d.cik_source.mask(doubtful, 'doubtful')
    late = (
        c.execute("""select distinct l.sid from l join e on e.cik = l.cik
                        and e.accepted_ny > l.last_day + interval 60 day""")
        .df()
        .sid
    )
    d['reports_later'] = d.sid.isin(late)
    return d


def evidence(d: pd.DataFrame, items: pd.DataFrame) -> pd.DataFrame:
    """Days from the last trading day to the nearest filing of each kind (empty when none in the window)."""
    c = db()
    c.register('d', d.loc[d.cik.notna(), ['sid', 'cik', 'last_day']].astype({'cik': 'int64'}))
    c.register('i', items)
    item = "form = '8-K' and (list_contains(codes, '{}') or (old and list_contains(codes, '{}')))"
    kinds = {
        'd_103': (item.format('1.03', '3'), -BEFORE, AFTER),
        'd_201': (item.format('2.01', '2'), -BEFORE, AFTER),
        'd_501': (item.format('5.01', '1'), -BEFORE, AFTER),
        'd_301': (item.format('3.01', '3.01'), -BEFORE, AFTER),
        'd_docs': (f'form in {MERGER_FORMS}', -DOCS, AFTER),
        'd_425': ("form = '425'", -DOCS, AFTER),
        'd_25': ("form in ('25', '25-NSE')", -15, AFTER),
        'd_15': ("form like '15%'", -15, AFTER),
        'd_late': ("form like 'NT 10%'", -DOCS, AFTER),
    }
    cols = ', '.join(
        f'arg_min(dd, abs(dd)) filter ({w} and dd between {a} and {b}) {k}' for k, (w, a, b) in kinds.items()
    )
    q = f"""with j as (select d.sid, i.form, i.filed, string_split(replace(i.items, ' ', ''), ',') codes,
                         i.filed < '2004-08-23' old,
                         date_diff('day', d.last_day::date, i.filed::date) dd from d join i on i.cik = d.cik)
            select sid, {cols} from j where dd between -{DOCS} and {AFTER} group by sid"""
    return d.merge(c.execute(q).df(), on='sid', how='left')


def doubtful_takeover(d: pd.DataFrame) -> pd.Series:
    """One takeover item beside a delisting notice and no merger papers: usually the sale of a business or a
    change of control before a failure (TOUSA, Tronox). A closing files both on one day, 0 to 4 days after the
    last trade (KeySpan, TIB Financial)."""
    one = d.d_201.notna() ^ d.d_501.notna()
    item = d.d_201.fillna(d.d_501)
    closing = item.eq(d.d_301).fillna(False) & item.between(0, 4).fillna(False)
    return one & d.d_301.notna() & d.d_docs.isna() & d.d_425.isna() & ~closing.astype(bool)


def classify(d: pd.DataFrame) -> pd.DataFrame:
    h = {k: d[k].notna() for k in ('d_103', 'd_201', 'd_501', 'd_301', 'd_docs', 'd_425', 'd_25', 'd_15')}
    papers = h['d_25'] | h['d_15']
    d['reason'] = np.select(
        [
            h['d_103'],
            (h['d_201'] | h['d_501']) & ~doubtful_takeover(d),
            h['d_docs'] | (h['d_425'] & papers),
            h['d_301'],
            papers,
        ],
        ['bankruptcy', 'acquisition', 'acquisition_docs', 'delisting_notice', 'form_25_15'],
        'unknown',
    )
    taken = d.reason.str.startswith('acquisition') & d.end_type.eq('class_ended')
    d.loc[(d.reason.eq('bankruptcy') & d.end_type.eq('gap')) | taken, 'end_type'] = 'ended'
    d['next_sid'] = d.next_sid.where(d.end_type.ne('ended'))
    d.loc[d.cik.isna(), 'reason'] = 'no_company_number'
    d['window_cut'] = d.last_day > pd.Timestamp('2020-12-31') - pd.Timedelta(days=AFTER)
    paid = d.reason.str.startswith('acquisition') | d.end_type.ne('ended')
    d['payoff'] = np.where(paid, 1.0, d.exchange.map(KEEP).fillna(0.70))
    known_bad = d.reason.isin(['bankruptcy', 'delisting_notice']) & d.end_type.eq('ended')
    d['payoff_high'] = d.payoff.where(known_bad, 1.0)
    return d


def build() -> pd.DataFrame:
    ev = pd.read_parquet(OUT / 'events.parquet')
    ev['sid'] = ev.series_id
    chain = load_chain()
    items = pd.read_parquet(OUT / 'sec_items.parquet')
    d = classify(evidence(add_company(ended(chain, int(chain.s1.max())), ev, chain), items))
    keep = [
        'series_id',
        'sid',
        'symbol',
        'name',
        'cik',
        'cik_source',
        'permaticker',
        'category',
        'exchange',
        'first_day',
        'last_day',
        'n_events',
        'reason',
        'end_type',
        'next_series_id',
        'resumes_on',
        'reports_later',
        'd_103',
        'd_201',
        'd_501',
        'd_301',
        'd_docs',
        'd_425',
        'd_25',
        'd_15',
        'd_late',
        'window_cut',
        'payoff',
        'payoff_high',
    ]
    d = d.rename(columns={'sid': 'series_id', 'sid_p2': 'sid', 'next_sid': 'next_series_id'})
    return d[keep].sort_values(['last_day', 'symbol'], ignore_index=True)


def main() -> None:
    d = build()
    d.to_parquet(OUT / 'delist.parquet', index=False)
    x = d[d.category.fillna('').str.startswith('Domestic Common')]
    t = pd.crosstab(
        x.reason.where(x.end_type.eq('ended'), 'not_ended_' + x.end_type), x.last_day.dt.year, margins=True
    )
    t.to_csv(OUT / 'delist_by_year.csv')
    print(len(d), 'ended series,', len(x), 'domestic common')
    print(t.to_string())
    y = x[x.n_events > 0]
    print('with events in the event table', len(y))
    print(
        pd.crosstab(
            y.reason.where(y.end_type.eq('ended'), 'not_ended_' + y.end_type), y.last_day.dt.year
        ).to_string()
    )
    print('payoff, series with events')
    print(pd.crosstab(y.payoff, y.last_day.dt.year, margins=True).to_string())
    print(pd.crosstab(d.category.fillna('none'), d.reason).to_string())


if __name__ == '__main__':
    main()
