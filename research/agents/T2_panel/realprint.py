"""The rows where the repair took the first print back in place of the 5-minute average: better or worse?"""
import t2

c = t2.con()
P = f"read_parquet('{(t2.OUT / 'px_*.parquet').as_posix()}')"
CH = f"read_parquet('{(t2.NEW / 'changes.parquet').as_posix()}')"
c.execute(f"""create table t as select p.symbol, p.d, o, v5, q5, r30, q30, (dv0 - v30 * q30) / nullif(vol0 - q30, 0) rday, close_ok1 cl,
  pc1 pcraw, pc1 * padj1 / adj1 pc, mdv, open_ok0 a, open_ok1 b, hi0 hi, lo0 lo from {P} p join {CH} r on r.symbol = p.symbol and r.d = p.d
  and r."column" = 'open_ok' and r.rule like '%real print%'""")
c.execute("""create table u as select *, abs(ln(b / pc)) far_last, abs(ln(b / r30)) far_30, abs(ln(b / v5)) far_5, abs(ln(b / rday)) far_day,
  abs(ln(a / r30)) a30 from t""")
for n, w in [('all', 'true'), ('5 dollars, 1M a day', 'pcraw >= 5 and mdv >= 1e6'), ('5 dollars, 10M a day', 'pcraw >= 5 and mdv >= 1e7')]:
    r = c.execute(f"""select count(*), sum((far_30 > a30)::int), sum((far_30 < a30)::int),
      sum((least(far_last, far_30, far_5, far_day) > .05)::int), sum((least(far_last, far_30, far_5, far_day) > .07)::int),
      sum((least(far_last, far_30, far_5, far_day) > .1)::int),
      sum((least(far_last, far_30, far_5, far_day) > .05 and b > pc)::int), max(least(far_last, far_30, far_5, far_day)) from u where {w}""").fetchone()
    print(n, dict(zip(['rows', 'new farther from the half hour than old', 'nearer', 'isolated print > 5%', '> 7%', '> 10%', 'of > 5%: above', 'max'], r,
                      strict=True)))
Y = f"read_parquet('{(t2.OUT / 'yahoo.parquet').as_posix()}')"
print('against Yahoo:', c.execute(f"""select count(*), sum((z.ea < z.eb)::int) old_nearer, sum((z.eb < z.ea)::int) new_nearer,
  sum((z.eb > .05)::int), sum((z.ea > .05)::int), sum((z.eb < .005)::int) new_equal, sum((z.ea < .005)::int) old_equal from u join {Y} z on z.symbol = u.symbol and z.d = u.d""").fetchone())
print('the same, isolated prints (> 5% from last close, both later averages and the 5-minute average):', c.execute(f"""select count(*),
  sum((z.ea < z.eb)::int), sum((z.eb < z.ea)::int), sum((z.eb < .005)::int), sum((z.ea < .01)::int) from u join {Y} z on z.symbol = u.symbol and z.d = u.d
  where least(far_last, far_30, far_5, far_day) > .05""").fetchone())
d = c.execute("""select symbol, d, pc, o, v5, q5, r30, q30, rday, cl, a old, b new, hi, lo, mdv from u where pcraw >= 5 and mdv >= 1e7
  and least(far_last, far_30, far_5, far_day) > .05 order by mdv desc""").df()
d.to_csv(t2.OUT / 'isolated_prints_10M.csv', index=False)
t2.show(d, n=60)
