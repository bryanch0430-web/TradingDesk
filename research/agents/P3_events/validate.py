"""Facts about events.parquet for the report. Dates, clocks and counts only: no price, no return.

usage: python validate.py
"""

import cal
import numpy as np
import pandas as pd
import symbols
from paths import OUT, SEC


def assertions(o: pd.DataFrame) -> dict[str, int]:
    """Violations of the ordering rules among kept events; every number must be 0."""
    k = o[o.keep]
    day, _, close = cal.sessions()
    acc = k.accepted_ny.to_numpy('datetime64[s]')

    def moment(col: str, minute: np.ndarray | int) -> np.ndarray:
        i = np.searchsorted(day, k[col].to_numpy('datetime64[D]'))
        m = minute if isinstance(minute, int) else minute[i]
        return day[i].astype('datetime64[m]') + np.asarray(m).astype('timedelta64[m]')

    d0 = k.report_date.to_numpy('datetime64[D]')
    earlier = d0 < acc.astype('datetime64[D]')
    ix = {c: np.searchsorted(day, k[c + '_date'].to_numpy('datetime64[D]')) for c in ('base', 'r', 'entry')}
    return {
        'entry open not after acceptance': int((moment('entry_date', 570) <= acc).sum()),
        'reaction close not after acceptance': int((moment('r_date', close) <= acc).sum()),
        'base close after acceptance': int((moment('base_date', close) > acc).sum()),
        'base not before an earlier report date': int((earlier & (day[ix['base']] >= d0)).sum()),
        'entry not the session after reaction': int((ix['entry'] != ix['r'] + 1).sum()),
        'entry after 2020': int((k.entry_date > '2020-12-31').sum()),
        'duplicate company and filing': int(o.duplicated(['cik', 'accession']).sum()),
        'two kept events of one security within 45 days': int(close_pairs(k)),
        'missing category or symbol': int((k.symbol.isna() | k.stock_set.eq('')).sum()),
    }


def close_pairs(k: pd.DataFrame) -> int:
    x = k.sort_values(['series_id', 'accepted_ny'])
    gap = (x.accepted_ny.dt.normalize() - x.accepted_ny.dt.normalize().shift()).dt.days
    return int(((x.series_id == x.series_id.shift()) & (gap <= 45)).sum())


def edges(o: pd.DataFrame) -> dict[str, int]:
    """How often the special clock rules decide, over all real Item 2.02 events of the main set."""
    x = o[o.stock_set.eq('main')]
    day, _, close = cal.sessions()
    half = pd.to_datetime(day[close == 780])
    t = x.accepted_ny.dt.strftime('%H:%M:%S')
    on_half = x.accepted_ny.dt.normalize().isin(half)
    return {
        'exactly 09:30:00': int(t.eq('09:30:00').sum()),
        'exactly 16:00:00': int(t.eq('16:00:00').sum()),
        'half day, 13:00 to 15:59': int((on_half & (t >= '13:00:00') & (t < '16:00:00')).sum()),
        'no session that day': int(x.session.eq('no_session_day').sum()),
        'report date earlier but no session between': int(
            (x.lag.eq(0) & (x.report_date < x.accepted_ny.dt.normalize())).sum()
        ),
    }


def habit(o: pd.DataFrame) -> pd.Series:
    """Share of after-close, same-day-dated events of companies that filed at least 75% of their other Item
    2.02 8-Ks of that and the two neighbouring years before the close: probably morning news filed late."""
    x = o[o.stock_set.eq('main')].copy()
    x['late'] = x.session.eq('after_close')
    by = x.groupby(['cik', 'year']).late.agg(['sum', 'size'])
    tot = by.copy()
    for s in (-1, 1):
        y = by.rename(index=lambda v, s=s: v + s, level='year')
        tot = tot.add(y.reindex(tot.index), fill_value=0)
    x = x.join(tot, on=['cik', 'year'])
    other = x['size'] - 1
    x['morning'] = (other >= 4) & ((x['sum'] - x.late) / other.clip(lower=1) <= 0.25)
    q = x[x.keep & x.late & x.lag.eq(0) & (x.report_date == x.accepted_ny.dt.normalize())]
    return (100 * q.groupby('year').morning.mean()).round(1)


def followed(o: pd.DataFrame, days: int) -> pd.Series:
    """Share of kept main events with another Item 2.02 event of the company within `days` calendar days."""
    x = o[~o.drop_reason.str.startswith('1_')].sort_values(['cik', 'accepted_ny', 'accession'])
    nxt = (x.accepted_ny.dt.normalize().shift(-1) - x.accepted_ny.dt.normalize()).dt.days
    x['next'] = nxt.where(x.cik.eq(x.cik.shift(-1)))
    k = x[x.keep & x.stock_set.eq('main')]
    return (100 * k.next.le(days).groupby(k.year).mean()).round(1)


def preview_share(o: pd.DataFrame) -> dict[str, float]:
    """Of the events dropped as repeats: does a 10-Q or 10-K follow within 10 days of the repeat but not of
    the event before it? Then the kept one was a preview and the dropped one the full report."""
    f = pd.read_parquet(SEC / 'filings.parquet', columns=['cik', 'form', 'filingDate'])
    f = f[f.form.isin(['10-Q', '10-K', '10-KSB', '10-QSB', '10-K405'])]
    f = pd.DataFrame({'cik': f.cik, 'per': pd.to_datetime(f.filingDate).astype('datetime64[s]')}).sort_values(
        'per'
    )
    x = o[o.stock_set.eq('main')][['cik', 'accepted_ny', 'repeat', 'prev_days', 'drop_reason']].copy()
    x['day'] = x.accepted_ny.dt.normalize().astype('datetime64[s]')
    x = x.sort_values('day')
    x = pd.merge_asof(x, f, left_on='day', right_on='per', by='cik', direction='forward')
    to = (x.per - x.day).dt.days
    r = x.drop_reason.eq('3_repeat_45d')
    return {
        'repeats, main set': int(r.sum()),
        'repeat has a 10-Q/10-K within 10 days, %': round(100 * to[r].le(10).mean(), 1),
        'and the event before it was more than 10 days from that report, %': round(
            100 * ((to <= 10) & (to + x.prev_days > 10))[r].mean(), 1
        ),
        'kept events with a 10-Q/10-K within 10 days, %': round(
            100 * to[x.drop_reason.eq('')].le(10).mean(), 1
        ),
    }


def main() -> None:
    o = pd.read_parquet(OUT / 'events.parquet')
    m = o[o.stock_set.eq('main')]
    k = o[o.keep & o.stock_set.eq('main')]
    print('violations', assertions(o))
    print('edges', edges(o))
    print('kept main', len(k), 'companies', k.cik.nunique(), 'securities', k.series_id.nunique())
    print('\nsession of acceptance, % of kept main events')
    print((100 * pd.crosstab(k.year, k.session, normalize='index')).round(1).T.to_string())
    print('\nsessions from base to reaction close, % of kept main events')
    print((100 * pd.crosstab(k.year, k.reaction_sessions, normalize='index')).round(1).T.to_string())
    print('\nlag in sessions, % of main events with a usable date (dropped when above 1)')
    print((100 * pd.crosstab(m.year, m.lag.clip(-1, 6), normalize='index')).round(1).T.to_string())
    print('\nafter-close events of morning filers, %', habit(o).to_dict())
    print('\nkept events followed by another Item 2.02 within 30 days, %', followed(o, 30).to_dict())
    print('within 45 days, %', followed(o, 45).to_dict())
    print('\n45-day rule', preview_share(o))
    first = ~m.drop_reason.str.startswith(('1_', '2_'))
    print(
        'dropped by the literal reading',
        int(m[first].repeat.sum()),
        'by the greedy one',
        int(m[first].repeat_greedy.sum()),
    )
    same = k.symbol.str.replace('.', '', regex=False) == k.zip_ticker.map(symbols.key)
    print(
        '\nsymbol equals the ticker of the filing day, %',
        (100 * same.groupby(k.ticker_confidence.fillna('none')).mean()).round(2).to_dict(),
        k.ticker_confidence.fillna('none').value_counts().to_dict(),
    )
    print('evidence margin', k.map_margin.clip(upper=10).value_counts().sort_index().to_dict())
    print(
        'category from', k.cat_source.value_counts().to_dict(), 'classes', k.n_class.value_counts().to_dict()
    )
    print('exchange', k.exchange.value_counts().to_dict())
    print('time from', k.time_source.value_counts().to_dict(), 'next-day date', int(k.next_day_date.sum()))
    n = k.groupby(['cik', 'year']).size()
    print(
        'kept events per company and year, %',
        (100 * n.clip(upper=6).value_counts(normalize=True)).round(1).to_dict(),
    )
    q = [0.05, 0.25, 0.5, 0.75]
    print('daily dollar volume before the event, quantiles by year')
    print(k.groupby('year').dv60.quantile(q).unstack().round(0).to_string())


if __name__ == '__main__':
    main()
