"""Check 4: open_ok and close_ok against Yahoo, with my own mapping of Yahoo files to panel securities.

Mapping: the panel security that holds the letters of the Yahoo file in December 2020. Yahoo's prices are put
back to the level of the day with Yahoo's own split events. Months where the two closes differ by a constant
(spin-off factors in Yahoo) are scaled by the median ratio of the closes, so an adjustment fault is not
counted as an opening fault. Months where the closes still disagree (JCI is another company) are left out.
usage: python opens.py map | open | null
"""

import sys

import numpy as np
import pandas as pd

from q2 import OUT, PANEL, connect, panel, raw_files, yahoo

pd.set_option('display.width', 220, 'display.max_columns', 40, 'display.max_rows', 300)


def mapped() -> None:
    c = connect()
    bars = pd.concat([yahoo('sp')[0], yahoo('macro')[0]], ignore_index=True).drop_duplicates(['y', 'd'])
    bars['root'] = bars.y.str.replace('-', '')
    c.register('y', bars)
    ch = pd.read_parquet(PANEL / 'symbol_chain.parquet')
    ch['root'] = ch.symbol.str.replace('.', '', regex=False)
    now = ch[ch.last_d >= '2020-12-01']
    c.register('ch', now[['sid', 'root']].drop_duplicates())
    q = f"""create table m as select y.y, y.src, y.d, p.sid, p.symbol, y.open yo, y.high yh, y.low yl,
    y.close yc, y.volume yv, p.open_ok, p.close_ok, p.flags,
        p.hi, p.lo, p.vol, p.dv, p.n from y join ch using (root) join {panel()} p on p.sid = ch.sid and p.d =
        y.d"""
    c.execute(q)
    q = """select *, median(close_ok / yc) over (partition by y, sid, date_trunc('month', d)) k from m"""
    x = c.execute(q).df()
    x['d'] = x.d.astype('datetime64[ns]')
    x.to_parquet(OUT / 'yahoo_panel.parquet')
    print(
        'Yahoo files',
        bars.y.nunique(),
        'mapped',
        x.y.nunique(),
        'rows',
        len(x),
        'of',
        len(bars),
        'months with a level other than one',
        round(float((x.k.sub(1).abs() > 0.02).mean()), 4),
    )


def table(x: pd.DataFrame, col: str, ref: str, by: list) -> pd.DataFrame:
    e = np.log(x[col] / (x[ref] * x.k)).abs()
    z = pd.DataFrame(
        {
            'n': 1,
            'null': x[col].isna(),
            'has': x[col].notna(),
            'gt0.5': e > np.log(1.005),
            'gt1': e > np.log(1.01),
            'gt5': e > np.log(1.05),
            'gt20': e > np.log(1.2),
        }
    )
    g = z.groupby(by).agg(
        n=('n', 'sum'),
        null=('null', 'mean'),
        k=('has', 'sum'),
        a=('gt0.5', 'sum'),
        b=('gt1', 'sum'),
        c=('gt5', 'sum'),
        c20=('gt20', 'sum'),
    )
    return (
        g.assign(null=g.null * 100, a=g.a / g.k * 100, b=g.b / g.k * 100, c=g.c / g.k * 100)
        .round(3)
        .rename(columns={'null': 'null %', 'a': '>0.5 %', 'b': '>1 %', 'c': '>5 %', 'c20': 'rows >20%'})
    )


def compare() -> None:
    x = pd.read_parquet(OUT / 'yahoo_panel.parquet')
    x = x[(x.yo > 0) & (x.yc > 0)].reset_index(drop=True)
    miss = np.log(x.close_ok / (x.yc * x.k)).abs()
    good = miss.groupby([x.y, x.sid, x.d.dt.to_period('M')]).transform('median') < 0.003
    print(
        'rows in months whose closes agree',
        int(good.sum()),
        'left out',
        int((~good).sum()),
        x[~good].groupby('y').size().nlargest(12).to_dict(),
    )
    x = x[good].reset_index(drop=True)
    for col, ref in (('open_ok', 'yo'), ('close_ok', 'yc')):
        print(f'== {col} against Yahoo')
        print(table(x, col, ref, [x.src]).to_string())
        print(table(x, col, ref, [x.d.dt.year]).to_string())
        print(table(x, col, ref, [pd.cut(x.dv, [0, 1e6, 1e7, 1e8, 1e12])]).to_string())
    e = np.log(x.open_ok / (x.yo * x.k)).abs()
    big = x[(e > np.log(1.05))].copy()
    c = connect()
    c.register('b', big[['y', 'd', 'sid']].assign(i=big.index))
    raw = (
        c.execute(f"""select b.i, r.o, r.m0, r.v5, r.q5, r.v30, r.hi rh, r.lo rl, r.vol rv from b join
        {panel()} p on p.sid = b.sid and p.d = b.d
        join read_parquet({raw_files()}) r on r.d = p.d and r.vol = p.vol and r.dv = p.dv and r.n = p.n and
        r.hi = p.hi""")
        .df()
        .drop_duplicates('i')
    )
    big = big.join(raw.set_index('i'))
    big['yo2'], big['yl2'], big['yh2'] = big.yo * big.k, big.yl * big.k, big.yh * big.k
    tol = 1.01
    big['ours_in_yahoo'] = (big.open_ok <= big.yh2 * tol) & (big.open_ok >= big.yl2 / tol)
    big['yahoo_in_raw'] = (big.yo2 <= big.rh * tol) & (big.yo2 >= big.rl / tol)
    big['v30_side'] = np.where(
        np.log(big.open_ok / big.v30).abs() < np.log(big.yo2 / big.v30).abs(), 'ours', 'yahoo'
    )
    print(
        'open more than 5% apart',
        len(big),
        big.groupby(['ours_in_yahoo', 'yahoo_in_raw', 'v30_side']).size().to_string(),
    )
    big.to_parquet(OUT / 'open_5pct.parquet')
    s = big.sample(60, random_state=1).sort_values('d')
    print(
        s[
            [
                'y',
                'd',
                'open_ok',
                'yo2',
                'o',
                'm0',
                'v5',
                'q5',
                'v30',
                'yl2',
                'yh2',
                'rl',
                'rh',
                'close_ok',
                'flags',
            ]
        ]
        .round(2)
        .to_string()
    )


def nulls() -> None:
    """Is a missing open more likely after a large overnight move? Size by Yahoo's open, or by v30."""
    x = pd.read_parquet(OUT / 'yahoo_panel.parquet').sort_values(['sid', 'd'])
    x['pc'] = x.groupby('sid').yc.shift()
    x['g'] = np.log(x.yo / x.pc).abs()
    ok = x[(x['flags'] & 4096) == 0]
    b = pd.cut(ok.g, [-1, 0.01, 0.03, 0.05, 0.1, 0.2, 0.3, 9])
    z = pd.DataFrame(
        {'n': 1, 'null': ok.open_ok.isna(), 'bad': (ok['flags'] & 4) > 0, 'vwap': (ok['flags'] & 2) > 0}
    )
    print(
        'large survivors, Yahoo gap',
        z.groupby([ok.d.dt.year >= 2009, b], observed=True)
        .agg({'n': 'sum', 'null': 'mean', 'bad': 'mean', 'vwap': 'mean'})
        .round(4)
        .to_string(),
    )
    c = connect()
    c.register('ch', pd.read_parquet(PANEL / 'symbol_chain.parquet')[['sid', 'kind']].drop_duplicates('sid'))
    q = f"""with a as (select p.sid, p.d, p.open_ok, p.flags, p.close_ok, lag(p.close_ok*p.adj) over w /
    p.adj pc, r.v30, r.o, r.m0,
          median(p.dv) over (partition by p.sid order by p.d rows between 20 preceding and 1 preceding) mdv
          from {panel()} p join read_parquet({raw_files()}) r on r.d = p.d and r.ticker = p.symbol window w
          as (partition by p.sid order by p.d))
        select d >= date '2009-01-01' late, case when abs(ln(v30 / pc)) < 0.03 then 'a <3%' when abs(ln(v30 /
        pc)) < 0.1 then 'b 3-10%'
          when abs(ln(v30 / pc)) < 0.2 then 'c 10-20%' when abs(ln(v30 / pc)) < 0.35 then 'd 20-35%' else
          'e >35%' end g, count(*) n,
          round(100 * avg((open_ok is null)::int), 2) null_pct, round(100 * avg(((flags & 4) > 0)::int), 2)
          bad_pct,
          round(100 * avg((open_ok is null and m0 <= 574)::int), 2) null_although_traded_pct
        from a join ch using (sid) where kind in ('plain', 'class') and mdv >= 1e6 and pc >= 5 and v30 is not
        null and (flags & 4096) = 0
        group by 1, 2 order by 1, 2"""
    print(c.execute(q).df().to_string())


if __name__ == '__main__':
    {'map': mapped, 'open': compare, 'null': nulls}[sys.argv[1]]()
