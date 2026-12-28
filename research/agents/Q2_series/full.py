"""Whole-panel checks: row accounting, equality with the raw files, opening rule re-computed, adj re-computed.

usage: python full.py rows|counts|match|open|adj
"""

import sys

import pandas as pd

from q2 import OUT, PANEL, YEARS, connect, panel, raw_files

pd.set_option('display.width', 250, 'display.max_columns', 40, 'display.max_rows', 400)


def rows(c) -> None:
    """Raw rows against panel plus excluded rows, per year; sessions and security numbers."""
    out = []
    for y in YEARS:
        n = c.execute(f'select count(*) from read_parquet({raw_files([y])})').fetchone()[0]
        q = 'select count(*), count(distinct sid), count(distinct d), '
        q += f'count(*) - count(distinct (sid, d)) from {panel([y])}'
        p = c.execute(q).fetchone()
        e = c.execute(
            f"select count(*) from '{PANEL.as_posix()}/excluded.parquet' where year(d) = {y}"
        ).fetchone()[0]
        out.append((y, n, p[0], e, n - p[0] - e, p[1], p[2], p[3]))
    x = pd.DataFrame(out, columns=['y', 'raw', 'panel', 'excluded', 'missing', 'sids', 'sessions', 'twice'])
    print(x.to_string())
    print(x[['raw', 'panel', 'excluded', 'missing', 'sessions', 'twice']].sum().to_dict())
    print('sids', c.execute(f'select count(distinct sid) from {panel()}').fetchone()[0])


def counts(c) -> None:
    """Headline numbers of the side tables."""
    p = PANEL.as_posix()
    print(
        c.execute(f"select reason, count(*), count(distinct symbol) from '{p}/excluded.parquet' group by 1")
        .df()
        .to_string()
    )
    print(
        c.execute(
            f'select count(*), count(*) filter (lowconf), '
            f"count(*) filter (factor > 1) from '{p}/splits.parquet'"
        ).df()
    )
    print(c.execute(f"select tier, count(*) from '{p}/unresolved.parquet' group by 1").df().to_string())
    q = f"select link, count(*) from '{p}/symbol_chain.parquet' where link <> '' group by 1 order by 2 desc"
    print(c.execute(q).df().T.to_string())
    print(
        c.execute(f"""select year(d) y, count(*) filter (open_ok is null) nulls,
        count(*) filter (flags & 4 > 0) open_bad, count(*) filter (flags & 2 > 0) open_vwap,
        count(*) filter (open_ok is null and dv > 1e6) nulls_1m, count(*) filter (dv > 1e6) n_1m
        from {panel()} group by 1 order by 1""")
        .df()
        .to_string()
    )


MATCH = """
create or replace table m as
with p as (select * from {p}), r as (select * from read_parquet({f}))
select p.sid, p.symbol, p.d, r.ticker, p.open_ok, p.close_ok, p.flags, p.adj, r.o, r.m0, r.v5, r.q5, r.v30,
r.lc, r.c16,
  r.hi rhi, r.lo rlo, r.vol rvol, r.dv rdv, r.n rn, p.hi, p.lo, p.vol, p.dv, p.n
from p left join r on r.ticker = p.symbol and r.d = p.d
"""


def match(c) -> None:
    """Every panel row against the raw row of the same spelling; the rest by equal numbers on the same day."""
    out, left = [], []
    for y in YEARS:
        c.execute(MATCH.format(p=panel([y]), f=raw_files([y])))
        q = """select count(*), count(ticker),
          count(*) filter (ticker is not null and (vol is distinct from rvol or dv is distinct from rdv or n
          is distinct from rn
            or hi is distinct from rhi or lo is distinct from rlo)) diff,
          count(*) filter (ticker is not null and open_ok is not null and open_ok <> o and open_ok is
          distinct from v5) open_other,
          count(*) filter (ticker is not null and open_ok is not null and m0 > 574) open_after_0935,
          count(*) filter (ticker is not null and close_ok is distinct from lc and close_ok is distinct from
          c16) close_vwap,
          count(*) filter (ticker is not null and close_ok is distinct from lc and close_ok is distinct from
          c16
            and abs(close_ok / (dv / vol) - 1) > 1e-9) close_other from m"""
        out.append((y, *c.execute(q).fetchone()))
        left.append(c.execute('select sid, symbol, d, vol, dv, n, hi, lo from m where ticker is null').df())
    x = pd.DataFrame(
        out, columns=['y', 'n', 'same_name', 'diff', 'open_other', 'open_late', 'close_vwap', 'close_other']
    )
    print(x.to_string(), x.sum().to_dict(), sep='\n')
    u = pd.concat(left, ignore_index=True)
    c.register('u', u)
    f = [z for z in raw_files() if z[-15:-8] in ('2017-10', '2017-11', '2020-04', '2020-12')]
    f = f or [z for z in raw_files() if any(k in z for k in ('2017-10', '2017-11', '2020-04', '2020-12'))]
    q = f"""select u.symbol, u.d, u.sid, list(r.ticker) names, count(r.ticker) k from u left join
    read_parquet({f}) r
      on r.d = u.d and r.vol = u.vol and r.dv = u.dv and r.n = u.n group by all"""
    v = c.execute(q).df()
    print('rows under another spelling', len(u), 'matches by numbers', v.k.value_counts().to_dict())
    v['letters'] = [
        any(
            a.replace('.', '').replace('PR', 'p').upper() == s.replace('.', '').replace('PR', 'p').upper()
            for a in n
            if a
        )
        for s, n in zip(v.symbol, v.names, strict=True)
    ]
    print('same letters', int(v.letters.sum()))
    print(v[~v.letters].groupby(['symbol', v.names.astype(str)]).size().head(60))
    v.to_parquet(OUT / 'respelled.parquet')


OPEN = """
create or replace table j as
with p as (select * from {p}), r as (select * from read_parquet({f})),
h as (select p.sid, p.symbol, p.d, p.open_ok, p.close_ok, p.flags, p.dv, r.ticker, r.o, r.m0, r.v5, r.q5
  from p left join r on r.ticker = p.symbol and r.d = p.d),
w as (select *, lag(close_ok) over s pc, median(dv) over (partition by sid order by d rows between 20
preceding and 1 preceding) mdv
  from h window s as (partition by sid order by d))
select *, greatest(o / greatest(coalesce(pc, v5), v5), least(coalesce(pc, v5), v5) / o) - 1 ex,
  greatest(o / v5, v5 / o) - 1 dev5, greatest(v5 / pc, pc / v5) - 1 g5, greatest(o / pc, pc / o) - 1 g0,
  v5 * q5 / nullif(mdv, 0) s5, coalesce(m0 <= 574 and v5 is not null, false) early
from w where year(d) = {y} and ticker is not null
"""


def open_rule(c) -> None:
    """The opening rule from the report, from the first price, the 5-minute VWAP and earlier days only."""
    out, bad = [], []
    for y in YEARS:
        ys = [k for k in (y - 1, y) if k >= 2004]
        c.execute(OPEN.format(p=panel(ys), f=raw_files(ys), y=y))
        c.execute("""create or replace table k as select *, case when not early then null
          when ex > 0.07 and g5 > 0.10 and not coalesce(s5 >= 0.05 and dev5 <= 0.25, false) then null
          when coalesce(s5, 1) < 0.003 and greatest(coalesce(g5, 0), coalesce(g0, 0)) > 0.10 then null
          when ex > 0.07 then v5 else o end mine from j""")
        q = """select count(*), count(*) filter (mine is distinct from open_ok),
          count(*) filter (mine is distinct from open_ok and flags & 65536 = 0 and pc is not null) from k"""
        out.append((y, *c.execute(q).fetchone()))
        bad.append(c.execute('select * from k where mine is distinct from open_ok').df())
    print(pd.DataFrame(out, columns=['y', 'rows', 'differ', 'differ_not_first']).to_string())
    b = pd.concat(bad, ignore_index=True)
    b.to_parquet(OUT / 'open_rule_diff.parquet')
    print(b.head(40).to_string())


def adj(c) -> None:
    """adj against the running product of the split factors with ex-date up to the day."""
    c.execute(f"create table s as select sid, d::date d, factor from '{PANEL.as_posix()}/splits.parquet'")
    for y in YEARS:
        q = f"""with a as (select distinct sid from s), p as (select b.sid, b.d, b.adj, b.flags from
        {panel([y])} b join a using (sid)),
          e as (select p.sid, p.d, p.adj, p.flags, product(s.factor) f, bool_or(s.d = p.d) is_ex from p left
          join s
            on s.sid = p.sid and s.d <= p.d group by all)
          select count(*), count(*) filter (abs(adj / coalesce(f, 1) - 1) > 1e-9),
            count(*) filter ((flags & 4096 > 0) <> coalesce(is_ex, false)) from e"""
        z = c.execute(
            f'select count(*) from {panel([y])} where adj <> 1 and sid not in (select sid from s)'
        ).fetchone()[0]
        print(y, *c.execute(q).fetchone(), 'adj without split', z)


if __name__ == '__main__':
    {'rows': rows, 'counts': counts, 'match': match, 'open': open_rule, 'adj': adj}[sys.argv[1]](connect())
