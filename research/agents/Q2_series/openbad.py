"""Opens that the builder set to null although the stock traded by 09:35 (OPEN_BAD): were the prices really
bad?

usage: python openbad.py
"""

import numpy as np
import pandas as pd

from q2 import OUT, PANEL, connect, panel, raw_files

pd.set_option('display.width', 220, 'display.max_columns', 40, 'display.max_rows', 300)


def main() -> None:
    c = connect()
    c.register('ch', pd.read_parquet(PANEL / 'symbol_chain.parquet')[['sid', 'kind']].drop_duplicates('sid'))
    q = f"""create table b as with a as (select p.sid, p.symbol, p.d, p.flags, p.open_ok, p.close_ok, p.adj,
          lag(p.close_ok * p.adj) over w / p.adj pc, median(p.dv) over (partition by p.sid order by p.d rows
          between 20 preceding and 1 preceding) mdv
          from {panel()} p window w as (partition by p.sid order by p.d))
        select a.*, r.o, r.m0, r.v5, r.q5, r.v30, r.hi, r.lo, r.n from a join ch using (sid)
        join read_parquet({raw_files()}) r on r.d = a.d and r.ticker = a.symbol
        where kind in ('plain', 'class') and (a.flags & 4) > 0"""
    c.execute(q)
    x = c.execute('select * from b order by sid, d').df()
    x['d'] = x.d.astype('datetime64[ns]')
    print('OPEN_BAD rows', len(x), 'liquid', int(((x.pc >= 5) & (x.mdv >= 1e6)).sum()))
    y = pd.read_parquet(OUT / 'yahoo_panel.parquet')[['sid', 'd', 'y', 'yo', 'yc', 'k']]
    z = x.merge(y, on=['sid', 'd'])
    z['good'] = np.log(z.o / (z.yo * z.k)).abs() < 0.01
    z['good5'] = np.log(z.v5 / (z.yo * z.k)).abs() < 0.02
    z['gap'] = np.log(z.yo * z.k / z.pc)
    z['year'] = z.d.dt.year
    print(
        'with Yahoo',
        len(z),
        'first price within 1% of the Yahoo open',
        round(z.good.mean(), 3),
        'five-minute average within 2%',
        round(z.good5.mean(), 3),
    )
    print(
        z.groupby('year')
        .agg(n=('good', 'size'), good=('good', 'mean'), gap=('gap', 'median'))
        .round(3)
        .T.to_string()
    )
    lq = x[(x.pc >= 5) & (x.mdv >= 1e6)].copy()
    lq['near30'] = np.log(lq.o / lq.v30).abs() < 0.03
    lq['near5'] = np.log(lq.o / lq.v5).abs() < 0.02
    print('liquid OPEN_BAD: first price within 3% of the half-hour average', round(lq.near30.mean(), 3))
    print(
        lq.groupby(lq.d.dt.year)
        .agg(n=('near30', 'size'), near30=('near30', 'mean'), q5=('q5', 'median'))
        .round(2)
        .T.to_string()
    )
    print('days with most', lq.d.dt.strftime('%Y-%m-%d').value_counts().head(12).to_dict())
    calm = lq[~lq.d.between('2020-02-20', '2020-04-30') & ~lq.d.between('2008-09-01', '2008-12-31')]
    print(
        'outside autumn 2008 and spring 2020', len(calm), 'near the half-hour average', int(calm.near30.sum())
    )
    s = calm[calm.near30].sample(30, random_state=3).sort_values('d')
    print(s[['symbol', 'd', 'pc', 'o', 'm0', 'v5', 'q5', 'v30', 'close_ok', 'mdv']].round(2).to_string())


if __name__ == '__main__':
    main()
