"""Every figure of REPORT.md that events.py, delist.py, validate.py and crosscheck.py do not print themselves.

Prices are read once only: the range of SPY and IBM in 2004, to see that the early files are normal.

usage: python checks.py
"""

import cal
import numpy as np
import pandas as pd
import symbols
from paths import OUT, SEC, VD, db, hf_files

BIG = 1e7  # USD a day


def show(name: str, value: object) -> None:
    print(f'{name}: {value}')


def early_2004() -> None:
    q = f"""select ticker, count(*) n_days, min(coalesce(c16, lc)) low, max(coalesce(c16, lc)) high,
            min(d) first, max(d) last_day from read_parquet({hf_files('2004-01', '2004-12')})
            where ticker in ('SPY', 'IBM') group by 1"""
    print('closing prices of 2004, not adjusted\n' + db().execute(q).df().to_string())


def calendar() -> None:
    d = db().execute(f"select d from read_parquet({hf_files()}) where ticker = 'SPY' order by d").df().d
    spy = set(d.to_numpy('datetime64[D]'))
    days = {x for x in cal.days() if np.datetime64('2004-01-02') <= x <= np.datetime64('2020-12-31')}
    show(
        'sessions 2004-2020, SPY days, missing, extra',
        (len(days), len(spy), len(days - spy), len(spy - days)),
    )


def chain_figures() -> None:
    m = pd.read_parquet(OUT / 'series_map.parquet')
    j = m[m.groupby('sid').sid_p2.transform('nunique') > 1]
    common = j[j.category.fillna('').str.contains('Common')]
    show('joined series, of these common stock', (j.sid.nunique(), common.sid.nunique()))
    y = m[~m.inner & m.permaticker.notna()]
    p = y.merge(y, on='permaticker')
    p = p[(p.sid_x < p.sid_y) & (p.s0_x <= p.s1_y) & (p.s0_y <= p.s1_x)]
    show('pairs of stretches with one master number on the same days', len(p))
    q = f"""select d >= date '2017-10-19' and d <= date '2017-11-03' in_window, avg(n) dotted from
            (select d, count(*) filter (contains(ticker, '.')) n
             from read_parquet({hf_files('2017-10', '2017-11')}) group by 1) group by 1 order by 1"""
    print('symbols with a dot per day, autumn 2017\n' + db().execute(q).df().to_string())


def event_figures(o: pd.DataFrame, names: pd.Series) -> None:
    k = o[o.keep & o.stock_set.eq('main')]
    m = o[o.stock_set.eq('main')]
    big = k.dv60.ge(BIG) & k.n60.ge(55)
    show('kept, companies, series', (len(k), k.cik.nunique(), k.series_id.nunique()))
    show('kept with 10 million a day and 55 days', int(big.sum()))
    show('partnerships, companies', (int(k.partnership.sum()), k[k.partnership].cik.nunique()))
    show('base differs from base_d0, %', round(100 * k.base_date.ne(k.base_d0_date).mean(), 1))
    show('SEC zip time, next-day date', (int(k.time_source.eq('sec_zip').sum()), int(k.next_day_date.sum())))
    by = {'rank below 6, %': k.map_rank.lt(6), 'fewer than 55 days, %': k.n60.lt(55)}
    for name, flag in by.items():
        show(name, flag.groupby(k.year).mean().mul(100).round(1).to_dict())
    x = o[o.drop_reason.eq('2_symbol_without_master_row')]
    dv = x.groupby('cik').dv60.median()
    show('no master row: companies, over 1 million', (x.cik.nunique(), int(dv.gt(1e6).sum())))
    y = x[x.dv60.ge(BIG)]
    show('no master row, events of 10 million a day', y.cik.map(names).value_counts().to_dict())
    late = m[m.dv60.ge(BIG) & m.drop_reason.str.startswith('5') & m.drop_reason.ne('5_entry_after_2020')]
    show('step 5 at 10 million a day', late.drop_reason.value_counts().to_dict())
    z = late[late.drop_reason.eq('5_symbol_of_another_filer')]
    owner = k.assign(name=k.cik.map(names)).groupby('series_id').name.agg(lambda s: s.mode().iloc[0])
    z = z.assign(name=z.cik.map(names), owner=z.series_id.map(owner))
    t = z.groupby(['name', 'symbol', 'owner'], dropna=False).agg(
        n=('year', 'size'), a=('year', 'min'), z=('year', 'max')
    )
    print('filers behind 5_symbol_of_another_filer\n' + t.sort_values('n', ascending=False).to_string())


def loss_by_fate(o: pd.DataFrame) -> None:
    j = pd.read_parquet(VD / 'events_joined.parquet', columns=['cik', 'accessionNumber', 'lastpricedate'])
    x = o[
        o.stock_set.eq('main')
        & ~o.drop_reason.str[:1].isin(list('1234'))
        & o.drop_reason.ne('5_entry_after_2020')
    ]
    x = x.merge(j.rename(columns={'accessionNumber': 'accession'}), on=['cik', 'accession'], how='left')
    x['fate'] = np.where(x.lastpricedate.lt('2020-12-15'), 'gone by 2020-12-15', 'alive then')
    x['fate'] = x.fate.mask(x.lastpricedate.isna(), 'no date')
    t = x.groupby('fate').keep.agg(['size', 'mean'])
    print(
        'events that reach step 5, loss in %\n' + t.assign(loss=(100 - 100 * t['mean']).round(1)).to_string()
    )


def missing_symbols(o: pd.DataFrame) -> None:
    x = o[o.stock_set.eq('main') & o.drop_reason.eq('5_no_symbol_in_price_files')]
    r = pd.read_parquet(OUT / 'symbol_chain_used.parquet', columns=['symbol', 'first_d', 'last_d'])
    r['key'] = r.symbol.str.replace('.', '', regex=False)
    m = x.assign(key=x.zip_ticker.map(symbols.key)).merge(r, on='key', how='inner')
    live = m[(m.base_date >= m.first_d) & (m.base_date <= m.last_d)]
    show('no symbol, of these alive that day', (len(x), live.event_id.nunique()))


def ends(o: pd.DataFrame) -> None:
    e = pd.read_parquet(OUT / 'delist.parquet')
    e = e[e.category.fillna('').str.startswith('Domestic Common')]
    show('ended rows, not really ended', (len(e), int(e.end_type.ne('ended').sum())))
    a = e[e.end_type.eq('ended')]
    x = a[a.last_day.ge('2020-12-10') & a.payoff.lt(1)]
    print(
        'ends 2020-12-10 to 12-14 with a haircut\n'
        + x[['symbol', 'name', 'last_day', 'reason', 'n_events']].to_string()
    )
    y = a[a.reason.eq('delisting_notice') & (a.d_201.notna() | a.d_501.notna())]
    show(
        'one takeover item beside a notice, counted as notice; with events',
        (len(y), int(y.n_events.gt(0).sum())),
    )
    z = a[a.n_events.gt(0)]
    show('payoff, ended series with events', z.groupby(['reason', 'payoff']).size().to_dict())
    k = o[o.keep & o.stock_set.eq('main')]
    d = a.set_index('series_id')
    gap = (k.series_id.map(d.last_day) - k.entry_date).dt.days
    near = k[gap.between(0, 31)]
    for name, q in {'all': near, '10 million a day': near[near.dv60.ge(BIG)]}.items():
        show(
            f'series ends within 31 days after entry, {name}',
            (len(q), q.series_id.map(d.reason).value_counts().to_dict()),
        )


def main() -> None:
    o = pd.read_parquet(OUT / 'events.parquet')
    names = pd.read_parquet(SEC / 'companies.parquet', columns=['cik', 'name']).set_index('cik').name
    early_2004()
    calendar()
    chain_figures()
    event_figures(o, names)
    loss_by_fate(o)
    missing_symbols(o)
    ends(o)


if __name__ == '__main__':
    main()
