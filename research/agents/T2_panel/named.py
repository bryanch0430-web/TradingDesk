"""Named corporate actions I know, looked up in the split table (two sessions either side) and in the prices."""
import csv

import t2

c = t2.con()
c.execute(f"create table s as select sid, symbol, d::date d, factor, action, source from read_parquet('{(t2.NEW / 'splits.parquet').as_posix()}')")
P = f"read_parquet('{(t2.OUT / 'px_*.parquet').as_posix()}')"
for r in csv.DictReader(open(t2.W / 'research/agents/T2_panel/named_actions.csv', encoding='utf8')):
    if not r['day']:
        continue
    g = c.execute("select d, factor, action, source from s where symbol[1:length(?)] = ? and length(symbol) <= length(?) + 2 and abs(datediff('day', d, ?::date)) <= 5 "
                  "order by d", [r['symbol'], r['symbol'], r['symbol'], r['day']]).fetchall()
    p = c.execute(f"""select sid1, symbol, d, pc1, open_ok1, close_ok1, adj1 / padj1 f, open_ok1 * adj1 / (pc1 * padj1) - 1 from {P} where symbol = ?
      and d = ?::date""", [r['symbol'], r['day']]).fetchall()
    want = r['factor']
    if want == 'v':
        ok = any(x[2] == 'value' for x in g)
    elif want == '1':
        ok = not g
    elif want:
        ok = any(x[2] == 'share_split' and abs(x[1] / float(want) - 1) < .01 for x in g)
    else:
        ok = None
    if not ok:
        print('MISS' if ok is False else 'look', r['symbol'], r['day'], r['what'], want, '| table:', [(str(x[0]), round(x[1], 4), x[2], x[3]) for x in g],
              '| prices:', [(x[0], x[3], x[4], x[5], round(x[6] or 0, 4), f'{(x[7] or 0):+.1%}') for x in p])
