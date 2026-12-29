"""True jumps kept? Yahoo's opening is 15% or more from the last close, the first half hour trades there. And closes changed by size and sign of the move."""
import t2

c = t2.con()
Y = f"read_parquet('{(t2.OUT / 'yahoo.parquet').as_posix()}')"
P = f"read_parquet('{(t2.OUT / 'px_*.parquet').as_posix()}')"
c.execute(f"create table n as select symbol, d::date d, pc, o, r30, a, b, yop, cb, mdv from {Y} where abs(ln(yop / pc)) >= ln(1.15) and pc >= 5 and mdv >= 1e6 and m0 < 600 and abs(ln(r30 / yop)) < .07")
print('true jumps of 15%+ of surviving stocks:', c.execute("select count(*), count(*) filter (b = o), count(*) filter (abs(ln(b / yop)) < .01), count(*) filter (abs(ln(b / yop)) > .05), count(*) filter (a is null) from n").fetchone(),
      '(all, new opening = first trade, within 1% of Yahoo, off 5%, missing in the old table)')
t2.show(c.execute("select * from n order by hash(symbol || d::varchar || 'T2-news') limit 30").df().sort_values('d'))
t2.show(c.execute("select * from n where b <> o or abs(ln(b / yop)) > .05 order by d").df())
print('\ncloses changed by size and sign of the move of the OLD close, lines of 5 dollars and up')
t2.show(c.execute(f"""select case when mdv >= 1e6 then '1M+' else 'below' end line, case when x < .1 then '0-10' when x < .2 then '10-20' when x < .5 then '20-50' else '50+' end move, sign(y) sgn, count(*) n,
   count(*) filter (c0 <> c1) changed, round(1e5 * count(*) filter (c0 <> c1) / count(*), 2) per_100k from
   (select mdv, close_ok0 c0, close_ok1 c1, ln(close_ok0 * adj1 / (pc1 * padj1)) y, abs(y) x from {P} where pc1 >= 5) where y is not null group by all order by 1, 2, 3""").df())
print('missing closes in the new table:', c.execute(f"select count(*) from {P} where close_ok1 is null").fetchone())
