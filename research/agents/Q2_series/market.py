"""Check 5: market-wide return of the panel by year against SPY and the French market factor. Nothing here is
tied to events.

usage: python market.py
"""

import numpy as np
import pandas as pd

from q2 import OUT, PANEL, W, connect, panel

pd.set_option('display.width', 220, 'display.max_columns', 40, 'display.max_rows', 300)


def year(x: pd.Series) -> pd.Series:
    """Compounded percent change by year of a daily return series."""
    return (np.exp(np.log1p(x).groupby(x.index.year).sum()) - 1) * 100


def main() -> None:
    c = connect()
    ch = pd.read_parquet(PANEL / 'symbol_chain.parquet')
    ch = ch.sort_values('last_d').groupby('sid').agg(kind=('kind', 'last'), category=('category', 'last'))
    ch['common'] = ch.category.fillna('').str.contains('Common')
    c.register('ch', ch.reset_index())
    q = f"""create table r as with a as (select sid, symbol, d, close_ok * adj p, flags, lag(close_ok * adj)
    over w p0, lag(close_ok) over w c0,
          median(dv) over (w rows between 21 preceding and 1 preceding) mdv, lag(d) over w d0 from {panel()}
          window w as (partition by sid order by d))
        select a.*, p / p0 - 1 r, (flags & 2048) > 0 late, kind, common from a join ch using (sid) where p0
        is not null and kind in ('plain', 'class')"""
    c.execute(q)
    liq = 'c0 >= 5 and mdv >= 1e6'
    q = f"""select d, avg(r) filter ({liq} and common) eq_common, avg(greatest(least(r, 0.5), -0.5)) filter
    ({liq} and common) win_common,
        sum(r * mdv) filter ({liq} and common) / sum(mdv) filter ({liq} and common) dvw_common,
        sum(greatest(least(r, 0.5), -0.5) * mdv) filter ({liq} and common) / sum(mdv) filter ({liq} and
        common) dvw_win,
        avg(r) eq_all, avg(greatest(least(r, 0.5), -0.5)) win_all, max(r) filter (symbol = 'SPY') spy, max(r)
        filter (symbol = 'IWM') iwm,
        count(*) filter ({liq} and common) n from r group by 1 order by 1"""
    x = c.execute(q).df()
    x['d'] = x.d.astype('datetime64[ns]')
    x = x.set_index('d')
    f = pd.read_parquet(W / 'data/research/french/factors.parquet')
    f.index = pd.to_datetime(f['d'] if 'd' in f else f.index)
    f = f[f.index < '2021-01-01']
    mk = [k for k in f.columns if k.lower().startswith('mkt')][0]
    rf = [k for k in f.columns if k.lower() == 'rf'][0]
    sc = 100.0 if f[mk].abs().max() > 1 else 1.0
    x['french'] = (f[mk] + f[rf]) / sc
    t = pd.DataFrame(
        {
            k: year(x[k].dropna())
            for k in (
                'spy',
                'french',
                'dvw_common',
                'dvw_win',
                'eq_common',
                'win_common',
                'iwm',
                'eq_all',
                'win_all',
            )
        }
    )
    t['n'] = x.groupby(x.index.year).n.median()
    print(t.round(1).to_string())
    print(
        'correlation with the French market',
        x[['spy', 'dvw_common', 'win_common', 'eq_common', 'win_all']].corrwith(x.french).round(4).to_dict(),
    )
    print(
        'tracking error of dollar-volume weights by year (daily, bp)',
        ((x.dvw_win - x.french).groupby(x.index.year).std() * 1e4).round(0).to_dict(),
    )
    g = c.execute(f"""select year(d) y, count(*) filter (abs(r) > 0.5) large, count(*) filter (r > 1)
    doubled, count(*) n,
        sum(r) filter (abs(r) > 0.5) / count(distinct d) * 100 eq_sum_pct from r where {liq} and common group
        by 1 order by 1""").df()
    print(
        'rows with a move over 50% and what they add to the yearly equal-weight sum: divide by n per day\n',
        g.to_string(),
    )
    top = c.execute(
        f'select symbol, d, c0, p0, p, r, late from r where {liq} and common order by r desc limit 25'
    ).df()
    print(top.to_string())
    e = c.execute(f"""with z as (select sid, max(d) z, arg_max({liq}, d) l, bool_or(common) common, count(*)
    n from r group by 1)
        select year(z) y, count(*) ended, count(*) filter (l and common) liquid_common from z where z < date
        '2020-12-01' group by 1 order by 1""").df()
    print('series endings by year\n', e.T.to_string())
    x.to_parquet(OUT / 'market.parquet')


if __name__ == '__main__':
    main()
