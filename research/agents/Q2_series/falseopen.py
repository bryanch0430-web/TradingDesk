"""False first prices that the opening rule lets through: open_ok far from the last close while the half-hour
average is not.

This looks at prices after 09:35 on purpose: it is a judgement of the rule, not a rule.
usage: python falseopen.py
"""

import pandas as pd

from q2 import OUT, PANEL, connect, panel, raw_files

pd.set_option('display.width', 220, 'display.max_columns', 40, 'display.max_rows', 300)


def main() -> None:
    c = connect()
    c.register('ch', pd.read_parquet(PANEL / 'symbol_chain.parquet')[['sid', 'kind']].drop_duplicates('sid'))
    q = f"""create table b as with a as (select p.sid, p.symbol, p.d, p.flags, p.open_ok, p.close_ok, p.vol,
    p.n,
          lag(p.close_ok * p.adj) over w / p.adj pc, median(p.dv) over (partition by p.sid order by p.d rows
          between 20 preceding and 1 preceding) mdv
          from {panel()} p window w as (partition by p.sid order by p.d))
        select a.*, r.o, r.m0, r.v5, r.q5, r.v30, r.q30, (r.v30 * r.q30 - r.v5 * r.q5) / nullif(r.q30 - r.q5,
        0) after5
        from a join ch using (sid) join read_parquet({raw_files()}) r on r.d = a.d and r.ticker = a.symbol
        where kind in ('plain', 'class') and open_ok is not null and greatest(open_ok / pc, pc / open_ok) >
        1.12"""
    c.execute(q)
    c.execute("""create table f as select *, greatest(open_ok / pc, pc / open_ok) x, v5 * q5 dollars, pc * q5
    dollars_at_close, pc >= 5 and mdv >= 1e6 liquid
        from b where greatest(coalesce(after5, close_ok) / pc, pc / coalesce(after5, close_ok)) < 1.06
        and greatest(open_ok / close_ok, close_ok / open_ok) > 1.08""")
    q = """select liquid, count(*) n, count(*) filter (x > 1.2) x20, count(*) filter (x > 1.5) x50, count(*)
    filter (x > 3) x200,
        median(q5) shares, count(*) filter (q5 <= 500) few_shares, count(*) filter (dollars > 3 *
        dollars_at_close) passes_by_own_price from f group by 1"""
    print(c.execute(q).df().to_string())
    q = """select year(d) y, count(*) n, count(*) filter (x > 1.2) x20, count(*) filter (x > 1.5) x50
        from f where liquid group by 1 order by 1"""
    print(c.execute(q).df().T.to_string())
    q = """select symbol, d, round(pc, 2) last_close, open_ok, round(v5, 2) v5, q5, round(after5, 2) after5,
    close_ok, round(mdv / 1e6, 1) mdv, flags
        from f where liquid and x > 1.2 order by d"""
    x = c.execute(q).df()
    x['d'] = x.d.dt.strftime('%Y-%m-%d')
    x.to_csv(OUT / 'false_opens_liquid.csv', index=False)
    print(x.to_string())


if __name__ == '__main__':
    main()
