"""Step 8: data checks of the finished panel. No price after an earnings event is read or summarised.

usage: python validate.py prices|spy|sample|coverage|events|spinoffs|evidence|eventcover
"""

import sys

import numpy as np
import pandas as pd
from common import EVENTS, OUT, PANEL, SEC, connect
from splits import PLAIN

DST = PANEL if OUT.name == 'P2_series' else OUT


def bp_table(x: pd.DataFrame, ours: str, yahoo: str) -> pd.DataFrame:
    """Deviation from Yahoo in basis points, after removing Yahoo's later splits (one scale per file and
    quarter).
    """
    x = x[x[yahoo] > 0].copy()
    x['q'] = x.d.dt.to_period('Q')
    x['lv'] = np.log(x[ours] * x.fy / x[yahoo])
    g = x.groupby(['y', 'sid', 'q']).lv
    x['bp'] = 1e4 * (x.lv - g.transform('median'))
    ok = x.groupby(['y', 'sid', 'q']).bp.transform(lambda s: s.abs().median()) < 30
    x = x[ok]
    a = x.bp.abs()
    return pd.DataFrame(
        {
            'rows': x.groupby(x.d.dt.year).size(),
            'null_pct': 100 * x[ours].isna().groupby(x.d.dt.year).mean(),
            'median_bp': x.groupby(x.d.dt.year).bp.median(),
            'mean_abs_bp': a.groupby(x.d.dt.year).mean(),
            'within_10bp': 100 * (a[a.notna()] <= 10).groupby(x.d.dt.year).mean(),
            'within_50bp': 100 * (a[a.notna()] <= 50).groupby(x.d.dt.year).mean(),
            **{f'n_over_{k}pct': (a > 100 * k).groupby(x.d.dt.year).sum() for k in (1, 2, 5, 20)},
        }
    )


def prices() -> None:
    j = pd.read_parquet(OUT / 'yahoo_joined.parquet')
    j['raw_open'] = j.o
    j['raw_close'] = j.c16.fillna(j.lc)
    for src in ('sp', 'macro'):
        x = j[j.src == src]
        for ours, yahoo in (
            ('open_ok', 'yo'),
            ('raw_open', 'yo'),
            ('close_ok', 'yc'),
            ('raw_close', 'yc'),
            ('lc', 'yc'),
        ):
            t = bp_table(x, ours, yahoo)
            t.to_csv(OUT / f'val_{ours}_{src}.csv')
            print(src, ours), print(t.round(3).to_string())


def spy() -> None:
    c = connect()
    a = c.execute(
        f"select d::timestamp d, open_ok, close_ok, adj from read_parquet('{DST.as_posix()}/bars_*.parquet')"
        " where symbol = 'SPY' order by d"
    ).df()
    b = pd.read_parquet(OUT / 'yahoo_bars.parquet')
    b = b[b.y == 'SPY'][['d', 'open', 'close']]
    a['d'], b['d'] = a.d.astype('datetime64[ns]'), b.d.astype('datetime64[ns]')
    x = a.merge(b, on='d', how='outer', indicator=True)
    print(
        x._merge.value_counts().to_dict(),
        'adj',
        a.adj.min(),
        a.adj.max(),
        'missing open',
        int(a.open_ok.isna().sum()),
    )
    x = x[x._merge == 'both']
    r = pd.DataFrame(
        {
            'y': x.d.dt.year,
            'c': 1e4 * (x.close_ok.pct_change(fill_method=None) - x.close.pct_change()),
            'oc': 1e4 * ((x.close_ok / x.open_ok) - (x.close / x.open)),
            'us': x.close_ok.pct_change(fill_method=None),
            'yh': x.close.pct_change(),
        }
    )
    g = r.groupby('y')
    print(
        pd.DataFrame(
            {
                'days': g.size(),
                'close_ret_mean_bp': g.c.mean(),
                'close_ret_mean_abs_bp': g.c.apply(lambda s: s.abs().mean()),
                'close_ret_max_abs_bp': g.c.apply(lambda s: s.abs().max()),
                'open_to_close_mean_abs_bp': g.oc.apply(lambda s: s.abs().mean()),
                'open_to_close_max_abs_bp': g.oc.apply(lambda s: s.abs().max()),
                'corr': g.apply(lambda t: t.us.corr(t.yh), include_groups=False),
            }
        )
        .round(3)
        .to_string()
    )
    print(r.assign(d=x.d)[r.c.abs() > 25][['d', 'us', 'yh', 'c']].round(5).to_string())


def sample(n: int = 60) -> None:
    """Splits of companies that stopped trading before 2020-12, with SEC evidence to read by eye."""
    p = pd.read_parquet(OUT / 'val_facts_precision.parquet')
    p = p[p.dead & p.cik.notna()].sample(n, random_state=20201231).sort_values('d')
    f = pd.read_parquet(SEC / 'filings.parquet', columns=['cik', 'form', 'filingDate', 'items'])
    f = f[(f.filingDate < '2021-01-01') & f.form.str.startswith('8-K')]
    f['fd'] = pd.to_datetime(f.filingDate)
    rows = []
    for r in p.itertuples():
        w = f[
            (f.cik == r.cik) & (f.fd >= r.d - pd.Timedelta(days=60)) & (f.fd <= r.d + pd.Timedelta(days=10))
        ]
        rows.append(
            {
                'symbol': r.symbol,
                'name': str(r.name)[:28],
                'd': r.d.date(),
                'factor': round(r.factor, 4),
                'pc': r.pc,
                'close': r.close_ok,
                'ld': round(r.ld, 2),
                'sec_ratio': r.sec,
                'verdict': r.verdict,
                '8-K items 60 days before to 10 after': ' | '.join(
                    f'{int((a - r.d).days)}d:{b}' for a, b in zip(w.fd, w['items'].fillna(''), strict=True)
                )[:110],
            }
        )
    t = pd.DataFrame(rows)
    t.to_csv(OUT / 'val_sample_dead.csv', index=False)
    print(t.verdict.value_counts().to_dict())
    print(t.to_string())


def coverage() -> None:
    """Share of the master's common stocks that have a series, dead and alive, by last price year."""
    from chain import load_master

    ch = pd.read_parquet(OUT / 'symbol_chain_final.parquet')
    m = load_master()
    m = m[m.category.str.contains('Common') & (m['first'] <= '2020-11-30') & (m['last'] >= '2004-02-01')]
    m = m[~m.ticker.str.replace(r'\d+$', '', regex=True).isin(['QQQ', 'TQQQ', 'SQQQ'])]
    k = (
        ch[ch.permaticker.notna()]
        .groupby('permaticker')
        .agg(a=('first_d', 'min'), z=('last_d', 'max'), sids=('sid', 'nunique'))
    )

    x = m.merge(k, left_on='permaticker', right_index=True, how='left')
    x['lo'], x['hi'] = (
        x['first'].clip(lower=pd.Timestamp('2004-01-02')),
        x['last'].clip(upper=pd.Timestamp('2020-12-31')),
    )
    x['found'] = x.a.notna()
    x['start_ok'] = x.found & ((x.a - x.lo).dt.days <= 10)
    x['end_ok'] = x.found & ((x.hi - x.z).dt.days.abs() <= 10)
    x['one'] = x.sids == 1
    x['listed'] = x.exchange.isin(['NYSE', 'NASDAQ', 'NYSEMKT', 'NYSEARCA', 'BATS'])
    x['dead'] = x['last'] < '2020-12-15'
    x['year'] = x.hi.dt.year
    x[
        [
            'ticker',
            'name',
            'exchange',
            'category',
            'lo',
            'hi',
            'a',
            'z',
            'sids',
            'found',
            'start_ok',
            'end_ok',
            'dead',
        ]
    ].to_csv(OUT / 'val_coverage.csv', index=False)
    c = ['found', 'start_ok', 'end_ok', 'one']
    print(
        x.groupby(['listed', 'dead'])[c]
        .agg('mean')
        .join(x.groupby(['listed', 'dead']).size().rename('n'))
        .round(3)
        .to_string()
    )
    print(
        x[x.dead]
        .groupby('year')[c]
        .mean()
        .join(x[x.dead].groupby('year').size().rename('n'))
        .round(3)
        .to_string()
    )


def events() -> None:
    """Counts only: how often a detected split falls on the day of, or after, an earnings 8-K."""
    s = pd.read_parquet(OUT / 'splits.parquet')
    ch = pd.read_parquet(OUT / 'symbol_chain_final.parquet').drop_duplicates('sid')
    s = s.merge(ch[['sid', 'cik_zip', 'cik_master']], on='sid')
    s['cik'] = s.cik_zip.fillna(s.cik_master)
    ses = pd.read_parquet(OUT / 'sessions.parquet')
    e = (
        connect()
        .execute(f"select cik, d::timestamp d from '{EVENTS.as_posix()}' where d < '2021-01-01'")
        .df()
    )
    i = np.searchsorted(pd.to_datetime(ses.d).to_numpy(), pd.to_datetime(e.d).dt.normalize().to_numpy())
    e['si'] = ses.si.to_numpy()[np.minimum(i, len(ses) - 1)]
    k = set(zip(e.cik, e.si, strict=True)) | set(zip(e.cik, e.si + 1, strict=True))
    s = s[s.cik.isin(set(e.cik)) & s.kind.isin(PLAIN)]
    s['hit'] = [t in k for t in zip(s.cik.astype('int64'), s.si, strict=True)]
    s['type'] = np.where(s.factor > 1, 'forward', 'reverse')
    print('splits of companies with events', len(s), 'on an event day or the session after', int(s.hit.sum()))
    print(s.groupby(['type', s.factor.round(3)]).hit.agg(['size', 'sum']).to_string())
    print(s[s.hit][['symbol', 'd', 'factor', 'pc', 'p0', 'e', 'ld', 'mad']].round(3).to_string())


def spinoffs() -> None:
    """Yahoo's odd factors and its dividends of 7% or more: what became of these days here."""
    x = pd.read_parquet(OUT / 'split_candidates.parquet')
    x['d'] = pd.to_datetime(x.d).astype('datetime64[ns]')
    u = pd.read_parquet(OUT / 'unresolved.parquet')
    un = set(zip(u.sid0, u.si, strict=True))
    j = pd.read_parquet(
        OUT / 'yahoo_joined.parquet', columns=['y', 'sid', 'd', 'si', 'pc', 'fy', 'yc', 'close_ok']
    )
    j['d'] = j.d.astype('datetime64[ns]')
    v = pd.read_parquet(OUT / 'yahoo_dividends.parquet').rename(columns={'ex': 'd'})
    v['d'] = v.d.astype('datetime64[ns]')
    v = v.merge(j, on=['y', 'd'])
    v['share'] = v.amount / (v.yc + v.amount)
    v = v[v.share >= 0.07].merge(
        x[['sid', 'si', 'split', 'why', 'r', 'ld']].rename(columns={'sid': 'sid_c'}),
        left_on=['sid', 'si'],
        right_on=['sid_c', 'si'],
        how='left',
    )
    v['listed'] = [k in un for k in zip(v.sid, v.si, strict=True)]
    v['split'] = v.split.fillna(False).astype(bool)
    print(
        'Yahoo dividends of 7% or more',
        len(v),
        'listed as unresolved',
        int(v.listed.sum()),
        'taken for a split',
        int(v.split.sum()),
    )
    print(v[['y', 'd', 'amount', 'share', 'pc', 'r', 'ld', 'why', 'split', 'listed']].round(3).to_string())
    t = pd.read_csv(OUT / 'val_yahoo_events.csv', parse_dates=['ex'])
    t = t[~t.usual]
    t['listed'] = [k in un for k in zip(t.sid, t.si, strict=True)]
    print('odd Yahoo factors', len(t), 'listed', int(t.listed.sum()), 'taken for a split', int(t.hit.sum()))
    print(t[['y', 'ex', 'factor', 'hit', 'found', 'listed', 'pc']].round(3).to_string())


def evidence() -> None:
    """Table split_evidence: what Yahoo and the SEC share counts say about each split. NOT point in time."""
    s = pd.read_parquet(OUT / 'splits.parquet')[
        ['sid0', 'sid', 'symbol', 'd', 'factor', 'lowconf', 'pc', 'kind']
    ]
    t = pd.read_csv(OUT / 'val_yahoo_events.csv', parse_dates=['ex', 'd'])
    t = t[t.hit].rename(columns={'factor': 'yahoo', 'sid': 'sid0'})[['sid0', 'si_s', 'yahoo']]
    s['si_s'] = pd.read_parquet(OUT / 'splits.parquet').si.astype(float)
    s = s.merge(t.drop_duplicates(['sid0', 'si_s']), on=['sid0', 'si_s'], how='left')
    f = pd.read_parquet(OUT / 'val_facts_precision.parquet')[['sid', 'd', 'sec', 'k', 'verdict', 'in_yahoo']]
    s = s.merge(
        f.rename(columns={'sec': 'sec_ratio', 'k': 'sec_n', 'verdict': 'sec_says'}),
        on=['sid', 'd'],
        how='left',
    )
    s.drop(columns=['sid0', 'si_s']).sort_values(['d', 'sid']).to_parquet(DST / 'split_evidence.parquet')
    s['type'] = np.where(s.factor > 1, 'forward', 'reverse') + np.where(s.pc >= 5, ' >=5', ' <5')
    print(pd.crosstab(s.type, s.sec_says.fillna('not asked')).to_string())
    print('with a Yahoo event', int(s.yahoo.notna().sum()), 'of', len(s))


def event_cover() -> None:
    """Counts only: share of earnings 8-Ks whose company has a panel row on the event's session."""
    ch = pd.read_parquet(OUT / 'symbol_chain_final.parquet')
    ch['cik'] = ch.cik_zip.fillna(ch.cik_master)
    ch = ch[ch.kind.isin(PLAIN) & ch.cik.notna()]
    c = connect()
    c.register('ch', ch[['cik', 'sid', 'sa', 'sz', 'mdv']])
    c.execute(f"create table ses as select si, d::date d from '{(OUT / 'sessions.parquet').as_posix()}'")
    q = f"""
    with e as (
      select cik, d::date d, priced from '{EVENTS.as_posix()}' where d::date between
        (select min(d) from ses) and (select max(d) from ses)
    ), f as (select e.*, s.si from e asof join ses s on s.d >= e.d
    ), g as (
      select f.cik, f.d, any_value(priced) priced, count(ch.sid) k from f left join ch
        on ch.cik = f.cik and f.si between ch.sa and ch.sz group by 1, 2
    )
    select year(d) y, count(*) events, avg((k > 0)::int) covered, avg((k > 1)::int) more_than_one,
      avg((k > 0)::int) filter (priced) covered_of_master
    from g group by 1 order by 1
    """
    print(c.execute(q).df().round(3).to_string())


if __name__ == '__main__':
    {
        'prices': prices,
        'spy': spy,
        'sample': sample,
        'coverage': coverage,
        'events': events,
        'spinoffs': spinoffs,
        'evidence': evidence,
        'eventcover': event_cover,
    }[sys.argv[1]]()
