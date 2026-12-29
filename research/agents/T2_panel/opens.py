"""Openings: which prints were replaced, was the first trade confirmed by the first half hour, and does the treatment
depend on size or direction of the overnight gap? The gap is measured without the opening under test."""
import t2

c = t2.con()
P = f"read_parquet('{(t2.OUT / 'px_*.parquet').as_posix()}')"
c.execute(f"""create table t as select sid1 sid, symbol, d, year(d) y, o, m0, v5, q5, r30, q30, lc, c16, hi0 hi, lo0 lo, vol0 vol, dv0 dv, n0 n,
   open_ok0 a, open_ok1 b, close_ok0 ca, close_ok1 cb, pc1 * padj1 / adj1 pc, mdv, npre, flags1 f, no1a / adj1 nopen, nc1a / adj1 nclose,
   (dv0 - v30 * q30) / nullif(vol0 - q30, 0) rday, si - psi g from {P}""")
c.execute("""create table u as select *, (pc >= 5 and mdv >= 1e6) l1, (pc >= 5 and mdv >= 1e7) l10,
   coalesce(r30, v5) / pc - 1 gm, cb / pc - 1 gc from t""")
R = f"""(select symbol, d, rule from read_parquet('{(t2.NEW / 'changes.parquet').as_posix()}') where "column" = 'open_ok')"""
c.execute(f"create table x as select u.*, rule from u join {R} r on r.symbol = u.symbol and r.d = u.d where rule like '%misprint%' or rule like '%real print%'")
print('replaced openings (a: old, b: new, o: first print) by line')
t2.show(c.execute("""select rule, count(*) n, sum(l1::int) liquid1M, sum(l10::int) liquid10M,
  sum((abs(ln(o / r30)) < .07)::int) near_rest30, sum((abs(ln(o / pc)) < .07)::int) near_last,
  sum((l1 and abs(ln(o / r30)) < .07)::int) l1_near_rest30, sum((l1 and abs(ln(o / v5)) < .02 and q5 * v5 > 50000)::int) l1_solid5min
  from x group by all""").df(), w=70)
print('\nopenings above 5 dollars, 1M a day, replaced by a later price')
d = c.execute("""select symbol, d, rule[1:45] r, pc, o, m0, v5, q5, r30, q30, rday, lc, hi, lo, vol, a, b, mdv from x
  where l1 and rule like '%misprint%' order by rule, d""").df()
d.to_csv(t2.OUT / 'replaced_opens_liquid.csv', index=False)
print(len(d), d.groupby('r').size().to_dict())
print('\nliquid, new opening equals or uses the rest of the day')
t2.show(d[d.r.str.contains('no sound')].drop(columns='r').round(3), n=400)
