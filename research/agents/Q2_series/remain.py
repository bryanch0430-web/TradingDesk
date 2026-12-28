"""How many large returns stay in the panel, how many of them carry the
builder's warning, and what my labelled faults carry.

usage: python remain.py
"""

import pandas as pd

from census import labels
from q2 import PANEL, connect, panel

pd.set_option('display.width', 200, 'display.max_columns', 30)


def main() -> None:
    c = connect()
    c.register('ch', pd.read_parquet(PANEL / 'symbol_chain.parquet')[['sid', 'kind']].drop_duplicates('sid'))
    c.execute(f"""create table r as with a as (select sid, symbol, d, close_ok, flags, close_ok*adj p,
    lag(close_ok*adj) over w p0,
        lag(close_ok) over w c0, lead(close_ok*adj) over w p2, median(dv) over (w rows between 20 preceding
        and 1 preceding) mdv
        from {panel()} window w as (partition by sid order by d))
      select a.*, p / p0 q, p2 / p q2, kind, (flags & 131072) > 0 unres, (flags & 4096) > 0 ex from a join ch
      using (sid)
      where p / p0 < 0.6 or p / p0 > 1.6""")
    q = """select case when c0 >= 5 and mdv >= 1e6 then '1 liquid' when c0 >= 5 then '2 5 dollars, thin' when
    mdv >= 1e6 then '3 cheap, traded'
        else '4 cheap, thin' end grp, count(*) filter (q < 0.53) fell_half, count(*) filter (q < 0.53 and
        unres) fell_flagged,
        count(*) filter (q > 1.85) doubled, count(*) filter (q > 1.85 and unres) doubled_flagged,
        count(*) filter ((q > 1.85 and q2 < 0.62) or (q < 0.53 and q2 > 1.7)) undone_next_day,
        count(*) filter (ex) on_ex_dates from r where kind in ('plain', 'class') group by 1 order by 1"""
    print(c.execute(q).df().to_string())
    q = """select year(d) y, count(*) filter (q < 0.53) fell_half, count(*) filter (q > 1.85) doubled from r
        where kind in ('plain', 'class') and c0 >= 5 and mdv >= 1e6 group by 1 order by 1"""
    print(c.execute(q).df().T.to_string())
    lab = labels()
    c.register('lab', lab)
    q = f"""select label, count(*) n, count(p.sid) rows, count(*) filter ((flags & 131072) > 0)
    flag_unresolved,
        count(*) filter ((flags & 32768) > 0) flag_jump, count(*) filter ((flags & 8192) > 0) flag_lowconf
        from lab left join {panel()} p on p.symbol = lab.symbol and p.d = lab.d group by 1 order by 1"""
    print(c.execute(q).df().to_string())
    c.register('un', pd.read_parquet(PANEL / 'unresolved.parquet'))
    print(c.execute('describe un').df()[['column_name', 'column_type']].values.tolist())
    q = 'select label, count(*) n, count(un.d) listed, count(*) filter (un.tier = 1) tier1 '
    q += 'from lab left join un using (symbol, d) group by 1 order by 1'
    print(c.execute(q).df().to_string())
    q = """select symbol, d, c0, close_ok, q, q2, unres from r where kind in ('plain', 'class') and c0 >= 5
    and mdv >= 1e6
        and ((q > 1.6 and q2 < 0.68) or (q < 0.6 and q2 > 1.5)) order by d"""
    print('close undone the next day in liquid lines\n', c.execute(q).df().round(3).to_string())


if __name__ == '__main__':
    main()
