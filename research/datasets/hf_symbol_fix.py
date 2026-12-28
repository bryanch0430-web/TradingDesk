"""The minute data changed its spelling of share classes on 2020-12-15 (CMCS.A became CMCSA).

Pairs each symbol with a dot that ends on 2020-12-14 with its form without the dot that starts on 2020-12-15,
if the price continues. Without this the old symbol looks like a delisting.

usage: python hf_symbol_fix.py <folder with d_2020-1x.parquet> <out.csv>
"""
import sys

import duckdb

Q = '''with t as (select ticker, min(d) a, max(d) b, arg_max(lc, d) last, arg_min(coalesce(o, lc), d) first,
  median(dv) dv from x group by 1)
select p.ticker as old, n.ticker as new, p.last, n.first, p.dv from t p join t n
  on replace(p.ticker, '.', '') = n.ticker and p.ticker <> n.ticker
where p.b = date '2020-12-14' and n.a = date '2020-12-15' and n.first / p.last between 0.7 and 1.4
order by p.dv desc'''
LEFT = '''select ticker, count(*) as n_days, median(dv) as dv, max(lc) as px from x group by 1
having max(d) = date '2020-12-14' and median(dv) >= 1e6 order by 3 desc'''


def main(folder, out):
    c = duckdb.connect()
    c.execute(f"create view x as select * from read_parquet('{folder}/d_2020-1[12].parquet')")
    r = c.execute(Q).df()
    r.to_csv(out, index=False)
    left = c.execute(LEFT).df()
    left = left[~left.ticker.isin(r.old)]
    print('pairs', len(r), 'of these with 10 million dollars a day', int((r.dv >= 1e7).sum()))
    print('liquid symbols that end on 2020-12-14 and stay unmatched', len(left))
    print(left.head(40).to_string(index=False))


if __name__ == '__main__':
    main(*sys.argv[1:3])
