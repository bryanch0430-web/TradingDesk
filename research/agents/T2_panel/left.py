"""What false returns are left in lines of 5 dollars and 10 million a day? Own limits, on the NEW table."""
import numpy as np
import pandas as pd

import t2

c = t2.con()
P = f"read_parquet('{(t2.OUT / 'px_*.parquet').as_posix()}')"
CH = f"read_parquet('{(t2.NEW / 'changes.parquet').as_posix()}')"
SC = f"read_parquet('{(t2.NEW / 'symbol_chain.parquet').as_posix()}')"
c.execute(f"""create table t as select sid1 sid, symbol, psym, d, o, m0, v5, q5, r30, q30, lc, c16, hi0 hi, lo0 lo, vol0 vol,
   (dv0 - v30 * q30) / nullif(vol0 - q30, 0) rday, open_ok0 a, open_ok1 b, close_ok1 cl, pc1 * padj1 / adj1 pc, pc1 pcraw, adj1 / padj1 f,
   no1a / adj1 nopen, nc1a / adj1 nclose, mdv, si - psi g, npre from {P} where pc1 is not null""")
c.execute("create table u as select * from t where pcraw >= 5 and mdv >= 1e7")
print('stock-days', c.execute('select count(*), count(b), count(distinct sid) from u').fetchone())
c.execute("""create table z as select *, ln(b / pc) on_, ln(cl / b) dt, ln(cl / pc) cc,
   least(coalesce(abs(ln(b / r30)), 9), coalesce(abs(ln(b / rday)), 9), abs(ln(b / pc)), coalesce(abs(ln(b / cl)), 9)) near,
   least(coalesce(abs(ln(b / r30)), 9), coalesce(abs(ln(b / rday)), 9), coalesce(abs(ln(b / cl)), 9)) near_later from u""")
for k, w in [('overnight > 25%', 'abs(on_) > .25'), ('daytime > 25%', 'abs(dt) > .25'), ('close to close > 25%', 'abs(cc) > .25'),
             ('overnight undone: open > 7% from last close and from every later average, close back within half',
              'near > .07'),
             ('open > 5% from all', 'near > .05'),
             ('close undone next day: cc and next cc above 20%, back within 8%',
              'abs(cc) > .2 and abs(ln(nclose / cl)) > .15 and abs(ln(nclose / pc)) < .08')]:
    n = c.execute(f'select count(*) from z where {w}').fetchone()[0]
    print(k, n)
c.execute(f"""copy (select z.*, r.rule from z left join (select symbol, d, rule from {CH} where "column" = 'open_ok') r using (symbol, d)
  where near > .05 or abs(on_) > .2 or abs(dt) > .2 or abs(cc) > .2) to '{(t2.OUT / 'cand10M.parquet').as_posix()}' (format parquet)""")
d = pd.read_parquet(t2.OUT / 'cand10M.parquet')
d['d'] = pd.to_datetime(d.d)
d['n5'] = np.log(d.b / d.v5).abs().fillna(9)
s = d[(d.near > .07) & (d.near < 9) & (d.n5 > .05)].sort_values('d')
print('\nopen more than 7% from the last close, the average 09:35-10:00, the rest of the day and the close, 5% from the 5-minute average:', len(s))
s['rule'] = s.rule.fillna('').str[6:30]
t2.show(s[['symbol', 'd', 'pc', 'o', 'v5', 'q5', 'r30', 'q30', 'rday', 'a', 'b', 'cl', 'hi', 'lo', 'vol', 'near', 'rule']], n=300, w=26)
print(s.groupby(np.sign(s.on_)).size().to_dict(), s.d.dt.year.value_counts().sort_index().to_dict())
