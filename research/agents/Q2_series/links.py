"""Check 3: symbol changes that must be one security, and symbols that two companies used.

renames.csv and reuses.csv hold what I know from memory, with the month. The exact days are pinned in the raw
files.
usage: python links.py renames | reuses | yahoo
"""

import sys

import numpy as np
import pandas as pd

from q2 import OUT, PANEL, connect, panel, raw_files, yahoo

HERE = OUT.parents[3] / 'research/agents/Q2_series'
pd.set_option('display.width', 220, 'display.max_columns', 40, 'display.max_rows', 300)


def dotted(s: str) -> list[str]:
    """Spellings of a Nasdaq five-letter class symbol in the files."""
    return [s, s[:4] + '.' + s[4]] if len(s) == 5 and s != 'GOOGL' else [s]


def renames() -> None:
    c = connect()
    w = pd.read_csv(HERE / 'renames.csv', keep_default_na=False)
    w = w[w.old != w.new]
    out = []
    for r in w.itertuples():
        a, b = pd.Timestamp(r.about) - pd.Timedelta(days=45), pd.Timestamp(r.about) + pd.Timedelta(days=80)
        q = f"""select symbol, d, sid, close_ok*adj p, dv from {panel(range(a.year, min(b.year, 2020) + 1))}
            where symbol in ({','.join(repr(x) for x in dotted(r.old) + dotted(r.new))}) and d between
            '{a:%Y-%m-%d}' and '{b:%Y-%m-%d}' order by d"""
        x = c.execute(q).df()
        o, n = x[x.symbol.isin(dotted(r.old))], x[x.symbol.isin(dotted(r.new))]
        best = None
        for d1 in n.d:
            po = o[o.d < d1].tail(1)
            if len(po) and (d1 - po.d.iloc[0]).days <= 6 and not (o.d == d1).any():
                pn = n[n.d == d1].iloc[0]
                key = abs(np.log(pn.p / po.p.iloc[0]))
                if best is None or key < best[0]:
                    best = (key, po.d.iloc[0], d1, int(po.sid.iloc[0]), int(pn.sid), po.p.iloc[0], pn.p)
        out.append([r.old, r.new, r.about, *(best[1:] if best else [None] * 6)])
    t = pd.DataFrame(
        out, columns=['old', 'new', 'about', 'last_old', 'first_new', 'sid_old', 'sid_new', 'p0', 'p1']
    )
    t['joined'] = t.sid_old == t.sid_new
    print(t.to_string())
    ok = t[t.first_new.notna()]
    print(
        'pinned',
        len(ok),
        'joined',
        int(ok.joined.sum()),
        'not joined',
        ok[~ok.joined][['old', 'new']].values.tolist(),
    )
    t.to_csv(OUT / 'renames_checked.csv', index=False)


def reuses() -> None:
    c = connect()
    w = pd.read_csv(HERE / 'reuses.csv', keep_default_na=False)
    names = pd.read_parquet(PANEL / 'symbol_chain.parquet')
    for r in w.itertuples():
        x = c.execute(f"""select sid, min(d) a, max(d) z, count(*) n, arg_min(close_ok, d) p0,
        arg_max(close_ok, d) p1, median(dv) mdv from {panel()}
            where symbol = '{r.symbol}' group by 1 having count(*) > 20 order by 2""").df()
        g = names[names.symbol == r.symbol].groupby('sid').name.last()
        t = [
            f'{int(k.sid)}:{k.a:%y%m%d}-{k.z:%y%m%d} {k.p0:.0f}>{k.p1:.0f} [{str(g.get(k.sid))[:22]}]'
            for k in x.itertuples()
        ]
        print(
            f'{r.symbol:5s} {r.first_company[:22]} until {r.first_until} '
            f'/ {r.second_company[:24]} from {r.second_from}\n       ' + '; '.join(t)
        )


def survivors() -> None:
    """Yahoo carries one history through every rename of a survivor. Where the panel series of
    today's symbol starts later than
    Yahoo's bars, look for the raw symbol whose closes equal Yahoo's on the days before: that is a link the
    panel lacks."""
    c = connect()
    bars = pd.concat([yahoo('sp')[0], yahoo('macro')[0]], ignore_index=True).drop_duplicates(['y', 'd'])
    bars = bars[bars.d >= '2004-01-02']
    bars['root'] = bars.y.str.replace('-', '')
    m = pd.read_parquet(OUT / 'yahoo_panel.parquet', columns=['y', 'sid', 'symbol', 'd'])
    n = m.groupby('y').agg(
        first=('d', 'min'), days=('d', 'nunique'), names=('symbol', 'nunique'), sids=('sid', 'nunique')
    )
    f = bars.groupby('y').agg(start=('d', 'min'), end=('d', 'max'), n=('d', 'size')).join(n)
    print(
        'files',
        len(f),
        'without a panel series',
        int(f['first'].isna().sum()),
        'series with more than one symbol',
        int((f.names > 1).sum()),
    )
    late = f[(f['first'] - f.start).dt.days > 7]
    print('panel series starts later than Yahoo', len(late))
    c.register(
        'b',
        bars[bars.y.isin(late.index) | bars.y.isin(f[f['first'].isna()].index)]
        .merge(late['first'].rename('s').reset_index(), on='y', how='left')
        .query('s.isna() or d < s')[['y', 'd', 'close', 'volume']],
    )
    q = f"""with last as (select *, row_number() over (partition by y order by d desc) k from b qualify k <=
    40)
        select l.y, r.ticker, count(*) n, max(l.d) z, median(abs(ln(coalesce(r.c16, r.lc) / l.close))) e from
        last l
        join read_parquet({raw_files()}) r on r.d = l.d and abs(ln(coalesce(r.c16, r.lc) / l.close)) < 0.004
        and r.dv > 1e6
        group by 1, 2 having count(*) >= 20 order by 1"""
    r = c.execute(q).df()
    t = late.join(r.set_index('y')[['ticker', 'n', 'z']], rsuffix='_match')
    print(t[['start', 'first', 'ticker', 'n_match', 'z']].to_string())
    none = f[f['first'].isna()].join(r.set_index('y')[['ticker']])
    print('no panel series under the letters of today', none[['start', 'end', 'ticker']].to_string())


if __name__ == '__main__':
    {'renames': renames, 'reuses': reuses, 'yahoo': survivors}[sys.argv[1]]()
