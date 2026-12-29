"""Openings by size and sign of the overnight move, before and after the repair. The move is measured with the median of
three averages (first five minutes, 09:35-10:00, rest of the day), never with the opening under test.
no_open: null although a trade came before 10:00. not_first: opening is not the first trade.
confirmed: 5-minute average holds 100,000 dollars or more and lies within 10% of the first trade, so the first trade is real."""
import t2

c = t2.con()
P = f"read_parquet('{(t2.OUT / 'px_*.parquet').as_posix()}')"
c.execute(f"""create table t as select symbol, d, year(d) y, o, m0, v5, q5, r30, q30, vol0 vol, open_ok0 a, open_ok1 b, close_ok1 cl,
   pc1 * padj1 / adj1 pc, mdv, (dv0 - v30 * q30) / nullif(vol0 - q30, 0) rday from {P}
   where pc1 * padj1 / adj1 >= 5 and mdv >= 1e6 and m0 < 600 and si - psi <= 3""")
c.execute("""create table u as select *, list_aggregate(list_filter([v5, r30, rday], lambda x: x is not null and not isnan(x)),
   'median') / pc - 1 g from t""")
BINS = """case when abs(g) < .02 then '0 to 2' when abs(g) < .05 then '2 to 5' when abs(g) < .1 then '5 to 10'
  when abs(g) < .15 then '10 to 15' when abs(g) < .2 then '15 to 20' when abs(g) < .3 then '20 to 30' else '30 and more' end"""
ORD = 'min(abs(g))'
for name, w in [('price >= 5, 1M a day', 'true'), ('price >= 5, 10M a day', 'mdv >= 1e7')]:
    print('\n', name)
    t2.show(c.execute(f"""select {BINS} move_pct, case when g >= 0 then 'up' else 'down' end sign, count(*) ndays,
      round(100 * avg((a is null)::int), 3) no_open_old, round(100 * avg((b is null)::int), 3) no_open_new,
      round(100 * avg((a is not null and a <> o)::int), 3) not_first_old, round(100 * avg((b is not null and b <> o)::int), 3) not_first_new,
      sum((q5 * v5 >= 1e5 and abs(ln(o / v5)) < .1)::int) confirmed,
      sum((q5 * v5 >= 1e5 and abs(ln(o / v5)) < .1 and b is distinct from o)::int) confirmed_altered_new,
      sum((q5 * v5 >= 1e5 and abs(ln(o / v5)) < .1 and a is distinct from o)::int) confirmed_altered_old
      from u where {w} group by 1, 2 order by {ORD}, 2""").df())
print('\nconfirmed first trades that were replaced, 10M a day: by direction of the move and of the replacement')
t2.show(c.execute("""select case when o > pc then 'open above last close' else 'open below' end way,
   case when b > o then 'new price higher' else 'new price lower' end repl, count(*) n, median(abs(ln(b / o))) med, max(abs(ln(b / o))) mx
   from u where q5 * v5 >= 1e5 and abs(ln(o / v5)) < .1 and b <> o group by all""").df())
r = c.execute("""select symbol, d, pc, o, v5, q5, r30, rday, cl, a old, b new, mdv from u
   where q5 * v5 >= 1e5 and abs(ln(o / v5)) < .1 and b <> o order by d""").df()
r.to_csv(t2.OUT / 'true_opens_replaced.csv', index=False)
t2.show(r, n=200)
print('\nlate first trades (09:35 to 09:59) replaced although the rest of the half hour agrees within 10%')
r = c.execute("""select symbol, d, m0, pc, o, r30, q30, rday, cl, a old, b new, mdv from u
   where m0 >= 575 and q30 * r30 >= 5e4 and abs(ln(o / r30)) < .1 and b <> o order by d""").df()
r.to_csv(t2.OUT / 'late_opens_replaced.csv', index=False)
print(len(r))
t2.show(r, n=100)
