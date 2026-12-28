"""False closes and false opens left in the panel: a price far from the closes before and after and from the
day's average.

usage: python badclose.py
"""

import pandas as pd

from q2 import OUT, PANEL, connect, panel

pd.set_option('display.width', 220, 'display.max_columns', 30, 'display.max_rows', 200)


def main() -> None:
    c = connect()
    c.register('ch', pd.read_parquet(PANEL / 'symbol_chain.parquet')[['sid', 'kind']].drop_duplicates('sid'))
    q = f"""create table z as with a as (select sid, symbol, d, open_ok*adj o, close_ok*adj p,
    lag(close_ok*adj) over w p0,
          lead(close_ok*adj) over w p2, lead(open_ok*adj) over w o2, close_ok, open_ok, flags, n, dv /
          nullif(vol, 0) vw, hi, lo, dv, adj,
          median(dv) over (w rows between 20 preceding and 1 preceding) mdv from {panel()} window w as
          (partition by sid order by d))
        select a.*, kind, sqrt(p0 * p2) mid from a join ch using (sid) where p0 is not null and p2 is not
        null and greatest(p0 / p2, p2 / p0) < 1.25"""
    c.execute(q)
    for lim in (1.2, 1.3, 1.5):
        q = f"""select {lim} lim, case when mid / adj >= 5 and mdv >= 1e6 then 'liquid' when mid / adj >= 5
        then '5 dollars, thin' else 'cheap' end grp,
            count(*) filter (greatest(p / mid, mid / p) > {lim}) false_close, count(*) filter (greatest(p /
            mid, mid / p) > {lim} and flags & 262144 > 0) suspect,
            count(*) filter (greatest(p / mid, mid / p) > {lim} and greatest(vw * adj / mid, mid / (vw *
            adj)) < 1.1) vwap_normal,
            count(*) filter (greatest(o / mid, mid / o) > {lim} and greatest(p / mid, mid / p) < 1.1)
            false_open, count(*) n
            from z where kind in ('plain', 'class') group by 1, 2 order by 2"""
        print(c.execute(q).df().to_string())
    q = """select symbol, d, round(mid / adj, 2) normal, open_ok, close_ok, round(vw, 2) vw, lo, hi, n,
    (flags & 262144) > 0 suspect,
          (flags & 32) > 0 no16, round(mdv / 1e6, 1) mdv from z where kind in ('plain', 'class') and mid /
          adj >= 5 and mdv >= 1e6
          and greatest(p / mid, mid / p) > 1.3 order by d"""
    x = c.execute(q).df()
    x['d'] = x.d.dt.strftime('%Y-%m-%d')
    print(x.to_string())
    x.to_csv(OUT / 'false_closes_liquid.csv', index=False)
    q = """select symbol, d, round(mid / adj, 2) normal, open_ok, close_ok, round(vw, 2) vw, n, flags from z
    where kind in ('plain', 'class')
          and mid / adj >= 5 and mdv >= 1e6 and greatest(o / mid, mid / o) > 1.2 and greatest(p / mid, mid /
          p) < 1.1 order by d"""
    x = c.execute(q).df()
    x['d'] = x.d.dt.strftime('%Y-%m-%d')
    print('false opens', len(x), '\n', x.to_string())


if __name__ == '__main__':
    main()
