"""Print the days around SYMBOL:DAY arguments, from the new table and the raw columns."""
import sys

import t2

c = t2.con()
P = f"read_parquet('{(t2.OUT / 'px_*.parquet').as_posix()}')"
for a in sys.argv[1:]:
    s, d, *k = a.split(':')
    k = int(k[0]) if k else 4
    r = c.execute(f"""select symbol, sid0, sid1, d, pc1, open_ok1, close_ok1, round(adj1 / padj1, 4) f, vol0, dv0 / 1e6 dvM, hi0, lo0, m0, flags1 from {P} where symbol = ?
      and d between ?::date - interval {k} day and ?::date + interval {k} day order by d""", [s, d, d]).df()
    print(r.to_string(index=False), '\n')
