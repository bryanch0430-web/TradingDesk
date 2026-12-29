"""Check of panel2 against panel, the list of changes, splits.parquet, Yahoo and Q2's lists.

python check.py cells      every differing cell is one row of changes.parquet and the other way round; row counts; adj from splits
python check.py tables     missing opens before and after; Yahoo; Q2's 104 opens and his closes; known crashes
No price move by earnings date is computed; 2021 and later is not read.
"""

import sys

import numpy as np
import pandas as pd

from common import NEW, OLD, OUT, P2, Q2, YEARS, bars, connect

CELLS = ('open_ok', 'close_ok', 'adj', 'flags')
SAME = ('symbol', 'hi', 'lo', 'vol', 'dv', 'n')


def cells() -> None:
    """Rebuilds the comparison from the finished files only."""
    c = connect()
    tot = {'rows panel': 0, 'rows panel2': 0, 'changed cells': 0, 'listed cells': 0, 'not listed': 0, 'listed for nothing': 0}
    lost = []
    for y in YEARS:
        old, new = (f"'{(f / f'bars_{y}.parquet').as_posix()}'" for f in (OLD, NEW))
        c.execute(f"""create or replace temp table ch as select sid, d::date d, "column" k, old, new from '{(NEW / 'changes.parquet').as_posix()}'
          where d between '{y}-01-01' and '{y}-12-31'""")
        assert c.execute('select count(*) - count(distinct (sid, d, k)) from ch').fetchone()[0] == 0
        c.execute(f"""create or replace temp table j as select n.*, coalesce(s.old, n.sid)::int s0 from {new} n
          left join (select * from ch where k = 'sid') s on s.sid = n.sid and s.d = n.d""")
        same = ' or '.join(f'o.{k} is distinct from j.{k}' for k in SAME)
        cell = ' union all '.join(
            f"select j.sid, j.d, '{k}' k, o.{k}::double old, j.{k}::double new from j join o on o.sid = j.s0 and o.d = j.d where o.{k} is distinct from j.{k}"
            for k in CELLS
        )
        c.execute(f'create or replace temp view o as select * from {old}')
        c.execute(f"create or replace temp table df as {cell} union all select sid, d, 'sid', s0, sid from j where sid <> s0")
        r = c.execute(f"""select (select count(*) from o), (select count(*) from j), (select count(*) from df), (select count(*) from ch),
          (select count(*) from (select * from df except select * from ch)), (select count(*) from (select * from ch except select * from df)),
          (select count(*) from j left join o on o.sid = j.s0 and o.d = j.d where o.sid is null or {same}),
          (select count(*) - count(distinct (sid, d)) from j)""").fetchone()
        for k, v in zip(tot, r, strict=False):
            tot[k] += v
        assert r[6] == 0 and r[7] == 0, (y, r)
        lost.append(c.execute('select o.sid, o.symbol, o.d from o anti join j on j.s0 = o.sid and j.d = o.d').df())
    x = pd.concat(lost)
    ex, was = (c.execute(f"select reason, count(*) n from '{(f / 'excluded.parquet').as_posix()}' group by 1").df().set_index('reason').n for f in (NEW, OLD))
    ex = ex.sub(was, fill_value=0).astype(int)
    print(tot, '| rows gone', len(x), '| listed as test symbol', ex.get('test symbol', 0), 'or no sound price', ex.get('no sound price', 0))
    assert tot['not listed'] == tot['listed for nothing'] == 0
    assert len(x) == ex['test symbol'] + ex['no sound price'] == tot['rows panel'] - tot['rows panel2']
    bad = 0
    for k in range(8):
        bad += c.execute(f"""with s as (select sid, d::date d, product(factor) f from '{(NEW / 'splits.parquet').as_posix()}' group by 1, 2),
          b as (select sid, d, adj from {bars(NEW)} where sid % 8 = {k}),
          a as (select b.*, product(coalesce(s.f, 1)) over (partition by b.sid order by b.d) p from b left join s using (sid, d))
          select count(*) from a where abs(adj / p - 1) > 1e-9""").fetchone()[0]
    n = c.execute(
        f"select count(*), count(b.sid) from '{(NEW / 'splits.parquet').as_posix()}' s left join {bars(NEW)} b on b.sid = s.sid and b.d = s.d::date"
    ).fetchone()
    print('rows whose adj is not the running product of splits.parquet:', bad, '| splits', n[0], 'with a row that day', n[1])
    assert bad == 0 and n[0] == n[1]
    p = c.execute(f"""with p as (select * from '{(NEW / 'cik_periods.parquet').as_posix()}'), b as (select sid, count(*) n, min(d) a, max(d) z from {bars(NEW)} group by 1)
      select count(*) filter (p.a is null or p.a > b.a or p.z < b.z) from b left join (select sid, min(from_d) a, max(to_d) z from p group by 1) p using (sid)""").fetchone()[
        0
    ]
    print('securities whose days are not covered by cik_periods:', p)


def share(x: pd.DataFrame, by: str) -> pd.DataFrame:
    g = x.groupby(by, observed=True).agg(rows=('n', 'sum'), m0=('m0', 'sum'), m1=('m1', 'sum'))
    return pd.DataFrame({'rows': g.rows, 'missing before %': 100 * g.m0 / g.rows, 'missing now %': 100 * g.m1 / g.rows}).round(3)


def opens() -> None:
    """Share of rows without an opening price. Gap = first price against the last close, both after splits of the day."""
    c = connect()
    src = f"read_parquet('{(OUT / 'px_*.parquet').as_posix()}')"
    x = c.execute(f"""select least(5, floor(abs(ln(o / pc)) / 0.05))::int g, abs(ln(o / pc)) < 0.02 small, year(d) y, mdv >= 5e6 as big, m0 >= 600 as late,
        count(*) n, count(*) filter (open0 is null) m0, count(*) filter (open1 is null) m1
      from {src} where pc >= 5 and mdv >= 1e6 and rc <> 'X' and o > 0 group by all""").df()
    x['gap'] = np.where(x.small, 'below 2%', x.g.map({0: '2 to 5%', 1: '5 to 10%', 2: '10 to 15%', 3: '15 to 20%', 4: '20 to 25%', 5: 'above 25%'}))
    x['volume'] = np.where(x.big, '5 million and more', '1 to 5 million')
    x['period'] = pd.cut(x.y, [2003, 2006, 2009, 2012, 2016, 2020], labels=['2004-06', '2007-09', '2010-12', '2013-16', '2017-20'])
    y = x[x.big]
    print('Lines with last close >= 5 dollars and median dollar volume >= 1 million; tables by gap and period: >= 5 million')
    for t, by in ((y, 'gap'), (y, 'period'), (x, 'volume'), (y, 'late')):
        print(share(t, by).to_string(), '\n')
    print(share(y[y.gap.isin(['10 to 15%', '15 to 20%', '20 to 25%', 'above 25%'])], 'period').to_string(), ' <- gaps above 10%\n')
    r = c.execute(f"""select count(*) filter (open0 is null) m0, count(*) filter (open1 is null) m1, count(*) filter (open0 is null and open1 is not null) got,
      count(*) filter (open0 is not null and open1 is null) gone, count(*) filter (bad) bad, count(*) filter (bad and pc >= 5 and mdv >= 5e6) badbig from {src} where rc <> 'X'""").df()
    print('all rows', r.iloc[0].to_dict())


def yahoo() -> None:
    """Distance of opens and closes to Yahoo for the surviving stocks and funds of P2's list (levels fitted over 15 days)."""
    y = pd.read_parquet(P2 / 'yahoo_joined.parquet', columns=['y', 'sid', 'd', 'mdv', 'yo', 'yc', 'close_ok'])
    y = y[(y.sid.notna()) & (y.yc > 0) & (y.yo > 0)].sort_values(['y', 'sid', 'd'])
    y['s'] = (y.close_ok / y.yc).groupby([y.y, y.sid]).transform(lambda v: v.rolling(15, center=True, min_periods=5).median())
    c = connect()
    c.register('y', y.assign(d=y.d.dt.date).rename(columns={'close_ok': 'c0'}))
    x = c.execute(f"""select y.*, p.o, p.open0, p.open1, p.close0, p.close1, p.pc, p.bad, p.rc from y join read_parquet('{(OUT / 'px_*.parquet').as_posix()}') p
      on p.sid0 = y.sid and p.d = y.d::date and p.close0 = y.c0""").df()
    x['yo'], x['yc'] = x.yo * x.s, x.yc * x.s
    x = x[np.abs(np.log(x.yc / x.close1)) < 0.03]
    big = np.abs(np.log(x.yo / x.pc)) >= 0.05
    for name, pick in (('all days', x.yo > 0), ('days with a Yahoo gap of 5% or more', big)):
        z = x[pick]
        a, b = (np.abs(np.log(z[k] / z.yo)) for k in ('open0', 'open1'))
        print(name, len(z), '| no open before', int(a.isna().sum()), 'now', int(b.isna().sum()),
              '| within 0.5% of Yahoo before', f'{(a.dropna() < 0.005).mean():.4f} now {(b.dropna() < 0.005).mean():.4f}',
              '| off by more than 5% before', int((a > 0.05).sum()), 'now', int((b > 0.05).sum()), '| by more than 10% before', int((a > 0.1).sum()), 'now', int((b > 0.1).sum()))  # fmt: skip
        new = z[z.open0.isna() & z.open1.notna()]
        e = np.abs(np.log(new.open1 / new.yo))
        print(
            '   opens gained',
            len(new),
            'median distance',
            f'{e.median():.5f}',
            'within 0.5%',
            f'{(e < 0.005).mean():.4f}',
            'off by more than 5%',
            int((e > 0.05).sum()),
        )
    r = x[x.bad]
    a, b = np.abs(np.log(r.o / r.yo)), np.abs(np.log(r.open1 / r.yo))
    same = 'of these with the very print in Yahoo too'
    print(
        'first prices judged misprints',
        len(r),
        'new price nearer to Yahoo',
        int((b < a).sum()),
        'farther',
        int((b > a).sum()),
        same,
        int(((b > a) & (a < 0.005)).sum()),
    )
    z = pd.read_parquet(P2 / 'yahoo_joined.parquet', columns=['y']).y.nunique()
    print('Yahoo files', z)


CRASH = [('LEH', '2008-09-15'), ('FNM', '2008-09-08'), ('FRE', '2008-09-08'), ('DNDN', '2007-05-09'), ('WB', '2008-09-29'), ('BSC', '2008-03-14'), ('BSC', '2008-03-17'),
         ('AIG', '2008-09-15'), ('WM', '2008-09-15'), ('GTAT', '2014-10-06'), ('SAY', '2009-01-07'), ('XIV', '2018-02-06'), ('VRX', '2015-10-21'), ('CCL', '2020-03-18'), ('OXY', '2020-03-09')]  # fmt: skip


def lists() -> None:
    """Q2's lists and known crashes."""
    c = connect()
    src = f"read_parquet('{(OUT / 'px_*.parquet').as_posix()}')"
    q = pd.read_csv(Q2 / 'false_opens_liquid.csv')[['symbol', 'd', 'last_close', 'after5']]
    c.register('q', q)
    x = c.execute(f'select q.*, p.o, p.open0, p.open1, p.bad from q left join {src} p on p.symbol = q.symbol and p.d = q.d::date').df()
    before, now = (np.abs(np.log(x[k] / x.after5)) for k in ('open0', 'open1'))
    good = (now < before) & (now < 0.05)
    print(
        "Q2's false opens",
        len(x),
        'repaired (within 5% of the later price)',
        int(good.sum()),
        '| not:',
        ' '.join(f'{r.symbol}:{r.d}' for r in x[~good].sort_values(['d', 'symbol']).itertuples()),
    )
    q = pd.read_csv(Q2 / 'false_closes_liquid.csv')
    c.register('w', q)
    y = c.execute(
        f'select w.symbol, w.d, w.normal, w.suspect, p.close0, p.close1, p.rc, p.vw, p.n from w join {src} p on p.symbol = w.symbol and p.d = w.d::date'
    ).df()
    z = y[y.rc != '']
    print(
        "Q2's list of far closes",
        len(y),
        'changed',
        len(z),
        '| of these nearer to his normal price',
        int((np.abs(np.log(z.close1 / z.normal)) < np.abs(np.log(z.close0 / z.normal))).sum()),
    )
    s = y[(y.rc == '') & y.suspect]
    print(
        'labelled suspect by him and not changed',
        len(s),
        '| of these on fewer than 60 minutes with trades:',
        ' '.join(f'{r.symbol}:{r.d}' for r in s[s.n < 60].itertuples()) or 'none',
    )
    print(z.sort_values(['d', 'symbol'])[['symbol', 'd', 'normal', 'close0', 'close1', 'rc']].round(2).to_string(index=False))
    c.register('k', pd.DataFrame(CRASH, columns=['symbol', 'd']))
    k = c.execute(f'select k.*, p.close0, p.close1, p.open0, p.open1 from k left join {src} p on p.symbol = k.symbol and p.d = k.d::date order by d').df()
    print(k.to_string(index=False))
    assert (k.close0 == k.close1).all()


if __name__ == '__main__':
    if sys.argv[1] == 'cells':
        cells()
    else:
        for f in (opens, yahoo, lists):
            print('==', f.__name__)
            f()
