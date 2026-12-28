"""Recall of splits from SEC filings: a company that restates earlier share counts by a usual factor has
split.

Event: one filing whose diluted shares for two or more earlier periods, or one period and its EPS, are all
restated by the same
usual factor (within 3%). The split lies between the last report on the old basis and the filing. The panel
is right if the
product of its factors in that window is the restated factor. Price and volume are those of the day with the
closest overnight
ratio in the window.
usage: python restated.py
"""

import numpy as np
import pandas as pd

from q2 import OUT, PANEL, SEC, connect, nearest, panel

pd.set_option('display.width', 250, 'display.max_columns', 40, 'display.max_rows', 500)


def events(f: pd.DataFrame) -> pd.DataFrame:
    """Filings that restate earlier periods by one usual factor; f holds cik, tag, start, end, val, filed."""
    f = f[f.tag.isin(['shd', 'epsd', 'epsb', 'epsbd']) & (f.val != 0) & (f.filed < '2021')]
    f = f.assign(filed=pd.to_datetime(f.filed)).drop_duplicates(['cik', 'tag', 'start', 'end', 'filed'])
    f = f.sort_values(['cik', 'tag', 'start', 'end', 'filed'])
    g = f.groupby(['cik', 'tag', 'start', 'end'])
    f['v0'], f['f0'] = g.val.shift(), g.filed.shift()
    f = f[f.v0.notna() & (np.sign(f.val) == np.sign(f.v0))]
    f['q'] = np.where(f.tag == 'shd', f.val / f.v0, f.v0 / f.val)
    f = f[np.log(f.q).abs() > np.log(1.2)]
    f['sh'] = f.tag == 'shd'
    e = (
        f.groupby(['cik', 'filed'])
        .agg(
            q=('q', 'median'),
            lo=('q', 'min'),
            hi=('q', 'max'),
            k=('q', 'size'),
            n_sh=('sh', 'sum'),
            f0=('f0', 'max'),
        )
        .reset_index()
    )
    e['factor'], e['miss'] = nearest(1 * e.q.to_numpy())
    e = e[(e.miss.abs() <= 0.03) & (e.n_sh >= 1) & (e.k >= 2) & (np.log(e.hi / e.lo) < 0.2)]
    return e.sort_values(['cik', 'filed']).drop_duplicates(['cik', 'f0'])


def main() -> None:
    f = pd.read_parquet(SEC / 'facts.parquet', columns=['cik', 'tag', 'start', 'end', 'val', 'filed'])
    e = events(f).reset_index(drop=True)
    ch = pd.read_parquet(PANEL / 'symbol_chain.parquet')
    ch = ch[ch.kind.isin(['plain', 'class']) & ch.category.fillna('').str.contains('Common')]
    c0 = (
        ch.groupby(['cik', 'sid'])
        .agg(a=('first_d', 'min'), z=('last_d', 'max'), symbol=('symbol', 'last'), name=('name', 'last'))
        .reset_index()
    )
    e['ev'] = e.index
    x = e.merge(c0, on='cik')
    x = x[(x.a <= x.f0) & (x.z >= x.filed)]
    s = pd.read_parquet(PANEL / 'splits.parquet')[['sid', 'd', 'factor']].rename(columns={'factor': 'f_p'})
    m = x.merge(s, on='sid', how='left')
    m = m[(m.d > m.f0 - pd.Timedelta(days=5)) & (m.d <= m.filed + pd.Timedelta(days=5))]
    got = m.groupby(['ev', 'sid']).f_p.prod().rename('panel').reset_index()
    x = x.merge(got, on=['ev', 'sid'], how='left')
    c = connect()
    c.register('x', x[['ev', 'sid', 'f0', 'filed', 'factor']])
    q = f"""with p as (select sid, d, symbol, close_ok, open_ok, flags, lag(close_ok) over w pc,
          median(dv) over (w rows between 20 preceding and 1 preceding) mdv from {panel()} where sid in
          (select sid from x)
          window w as (partition by sid order by d))
        select x.ev, x.sid, arg_min(p.d, abs(ln(p.pc / coalesce(p.open_ok, p.close_ok) / x.factor))) d,
          min(abs(ln(p.pc / coalesce(p.open_ok, p.close_ok) / x.factor))) best,
          arg_min(p.pc, abs(ln(p.pc / coalesce(p.open_ok, p.close_ok) / x.factor))) pc,
          arg_min(p.close_ok, abs(ln(p.pc / coalesce(p.open_ok, p.close_ok) / x.factor))) c,
          arg_min(p.mdv, abs(ln(p.pc / coalesce(p.open_ok, p.close_ok) / x.factor))) mdv
        from x join p on p.sid = x.sid and p.d > x.f0 and p.d <= x.filed group by all"""
    x = x.merge(c.execute(q).df(), on=['ev', 'sid'], how='left')
    x['dead'] = x.z < '2020-12-01'
    x['right'] = np.log(x.panel / x.factor).abs() < 0.03
    x['state'] = np.select([x.right, x.panel.notna()], ['right', 'other factor'], 'none')
    x = x.sort_values(['ev', 'right', 'best'], ascending=[True, False, True]).drop_duplicates('ev')
    seen = x[x.best < 0.35]
    print(
        'restatement events',
        len(e),
        'with a series over the window',
        len(x),
        'with a price step of that size',
        len(seen),
    )
    seen = seen.assign(
        size=np.select(
            [(seen.pc >= 5) & (seen.mdv >= 1e6), seen.pc >= 5], ['5 dollars, 1M', '5 dollars'], 'below 5'
        )
    )
    print(seen.groupby(['size', 'dead', 'state']).size().unstack(fill_value=0))
    print(seen.groupby([seen.filed.dt.year, 'state']).size().unstack(fill_value=0))
    k = seen[(seen.state != 'right') & (seen.pc >= 5)]
    print(
        k[
            [
                'symbol',
                'name',
                'f0',
                'filed',
                'q',
                'factor',
                'panel',
                'd',
                'best',
                'pc',
                'c',
                'mdv',
                'k',
                'n_sh',
                'dead',
            ]
        ].to_string()
    )
    x.to_parquet(OUT / 'restated.parquet')


if __name__ == '__main__':
    main()
