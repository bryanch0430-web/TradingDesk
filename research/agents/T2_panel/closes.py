"""Closes: which were changed, by size and sign of the day's move, and is any true close lost? The next day's price is used
only to judge."""
import t2

c = t2.con()
P = f"read_parquet('{(t2.OUT / 'px_*.parquet').as_posix()}')"
CH = f"read_parquet('{(t2.NEW / 'changes.parquet').as_posix()}')"
c.execute(f"""create table t as select sid1 sid, symbol, d, o, v5, r30, lc, c16, q16, hi0 hi, lo0 lo, vol0 vol, dv0 dv, dv0 / nullif(vol0, 0) vw,
   close_ok0 ca, close_ok1 cb, pc1 * padj1 / adj1 pc, mdv, no1a / adj1 nopen, nc1a / adj1 nclose, n0 n from {P}""")
c.execute(f"create table x as select t.*, r.rule from t join {CH} r on r.symbol = t.symbol and r.d = t.d and r.\"column\" = 'close_ok'")
print('changed closes, distance to the next close in logs before and after')
t2.show(c.execute("""select rule, count(*) n, sum((abs(ln(cb / nclose)) < abs(ln(ca / nclose)))::int) nearer, sum((abs(ln(cb / nclose)) > abs(ln(ca / nclose)))::int) farther,
   sum((mdv >= 1e6 and pc >= 5)::int) liquid, sum((ca > pc)::int) old_above_last, sum((ca < pc)::int) old_below_last,
   sum((abs(ln(ca / vw)) < .15)::int) old_near_vwap from x group by all""").df(), w=80)
print('changed closes in lines above 5 dollars and 1M a day')
t2.show(c.execute("select symbol, d, pc, o, vw, hi, lo, lc, c16, ca, cb, nopen, nclose, vol, rule[8:60] r from x where mdv >= 1e6 and pc >= 5 order by d").df())
print('changed closes farther from the next close, at least 20,000 dollars traded that day')
t2.show(c.execute("""select symbol, d, pc, o, vw, hi, lo, lc, c16, ca, cb, nopen, nclose, vol, rule[8:60] r from x
   where abs(ln(cb / nclose)) > abs(ln(ca / nclose)) and dv > 20000 order by d""").df())
print('closes left: more than 40% off the last close, undone by more than 30% at the next close, and 15% off the VWAP; 5 dollars and up, 200k a day')
t2.show(c.execute("""select symbol, d, pc, o, vw, hi, lo, lc, c16, ca, cb, nopen, nclose, vol, mdv from t
   where greatest(pc, cb) >= 5 and mdv >= 2e5 and abs(ln(cb / pc)) > .34 and abs(ln(nclose / cb)) > .25 and sign(ln(cb / pc)) <> sign(ln(nclose / cb))
   and abs(ln(nclose / pc)) < .15 order by d""").df(), n=150)
