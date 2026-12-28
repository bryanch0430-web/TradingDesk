"""Quality check of the daily bars built from the minute data. Prints counts only, no strategy result.

usage: python hf_check.py <folder with d_YYYY-MM.parquet>
"""
import sys

import duckdb
import exchange_calendars as xc
import pandas as pd


def main(folder):
    c = duckdb.connect()
    c.execute('set threads=3; set memory_limit=\'3GB\'')
    c.execute(f"create view a as select * from read_parquet('{folder}/d_*.parquet')")
    print(c.execute('describe a').df()[['column_name', 'column_type']].T.to_string(header=False))
    n, lo, hi, k = c.execute('select count(*), min(d), max(d), count(distinct ticker) from a').fetchone()
    print('rows', n, 'from', lo, 'to', hi, 'symbols', k)
    assert str(hi)[:10] < '2021-01-01'
    q = 'select count(*) from (select 1 from a group by ticker, d having count(*)>1)'
    print('duplicate keys', c.execute(q).fetchone()[0])
    have = set(pd.to_datetime(c.execute('select distinct d from a').df().d).dt.date)
    months = {(x.year, x.month) for x in have}
    nyse = xc.get_calendar('XNYS', start='2003-06-02')
    cal = [x.date() for x in nyse.sessions_in_range(str(lo)[:10], str(hi)[:10])]
    cal = [x for x in cal if (x.year, x.month) in months]
    print('sessions missing', [str(x) for x in cal if x not in have][:20])
    print('days that are no session', [str(x) for x in sorted(have - set(cal))][:20])
    q = '''select year(d) y, count(*) n, count(distinct ticker) sym, sum((o is null)::int) no_open,
      sum((o<=0 or lo<=0 or lc<=0)::int) not_pos,
      sum((hi<greatest(o,lc)-1e-6 or lo>least(o,lc)+1e-6)::int) ohlc,
      sum((vol<=0)::int) no_vol, sum((m0>575)::int)/count(*) late_first,
      sum((c16 is null)::int)/count(*) no_c16
      from a group by 1 order by 1'''
    print(c.execute(q).df().round(3).to_string(index=False))
    q = '''with b as (select ticker, d, o, lc, dv, hi, lo, lag(lc) over w p,
      lag(d) over w pd
      from a window w as (partition by ticker order by d))
      select year(d) y, count(*) n, sum((abs(o/p-1)>.2)::int) jump20,
      sum((abs(o/p-1)>.2 and abs(lc/p-1)<.05)::int) bad_open_like, sum((abs(lc/p-1)>.2)::int) close20,
      sum((d-pd>10)::int) gap10d from b where p>=5 and dv>=5e6 group by 1 order by 1'''
    print('liquid only (previous close >= 5, dollar volume of the day >= 5 million)')
    print(c.execute(q).df().to_string(index=False))
    r = c.execute("select d, o, coalesce(c16, lc) c, vol from a where ticker='SPY' order by d").df()
    x = r.c.pct_change()
    print('SPY days', len(r), 'largest move', f'{x.abs().max():.3f}', r.d[x.abs().idxmax()])


if __name__ == '__main__':
    main(sys.argv[1])
