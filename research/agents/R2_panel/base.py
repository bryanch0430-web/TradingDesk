"""Step 1: one wide row per panel row: old values (open0, close0, adj0, flags0) next to the raw measures of the day.

Nothing is changed here. Files base_YYYY.parquet are sorted by sid0, si. usage: python base.py [year ...]
"""

import sys

from common import OLD, OUT, YEARS, connect, raw_files

SQL = """
copy (
  select p.sid sid0, p.symbol, p.d, s.si, p.open_ok open0, p.close_ok close0, p.hi, p.lo, p.vol, p.dv, p.n,
    p.adj adj0, p.flags flags0, r.o, r.m0, r.v5, r.q5, r.v30, r.q30, r.lc, r.m1, r.c16, r.q16
  from '{bars}' p join '{ses}' s using (d) left join read_parquet({raw}) r on r.ticker = p.symbol and r.d = p.d
  order by p.sid, s.si
) to '{out}' (format parquet, compression zstd, row_group_size 60000)
"""


def main(years: list[int]) -> None:
    c = connect()
    for y in years:
        src, out = (OLD / f'bars_{y}.parquet').as_posix(), (OUT / f'base_{y}.parquet').as_posix()
        c.execute(SQL.format(bars=src, ses=(OLD / 'sessions.parquet').as_posix(), raw=raw_files(y), out=out))
        n, k, u = c.execute(f"select count(*), count(*) filter (coalesce(o, c16) is null), count(distinct (sid0, si)) from '{out}'").fetchone()
        n0 = c.execute(f"select count(*) from '{src}'").fetchone()[0]
        assert n == n0 == u and k == 0, (y, n, n0, u, k)
        print(y, n, 'rows', flush=True)


if __name__ == '__main__':
    main([int(y) for y in sys.argv[1:]] or list(YEARS))
