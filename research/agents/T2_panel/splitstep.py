"""Does the price level really move by the factor? Median close of the 6 sessions before against the 6 sessions from the second day on."""
import t2

c = t2.con()
P = f"read_parquet('{(t2.OUT / 'px_*.parquet').as_posix()}')"
c.execute(f"""create table s as select sid, d::date d, any_value(symbol) symbol, product(factor) f, string_agg(source, ' + ') src, string_agg(action, ' + ') act
  from read_parquet('{(t2.NEW / 'splits.parquet').as_posix()}') group by 1, 2""")
c.execute(f"""create table b as select sid1 sid, d::date d, close_ok1 cl, adj1 adj, dv0 dv, row_number() over (partition by sid1 order by d) k from {P} where sid1 in (select sid from s)""")
r = c.execute("""with x as (select s.*, b.k, b.adj from s join b using (sid, d)),
 y as (select x.sid, x.d, x.symbol, x.f, x.src, x.act, median(cl) filter (b.k between x.k - 6 and x.k - 1 and b.adj * 1.0001 > x.adj / x.f and b.adj * .9999 < x.adj / x.f) before,
   median(cl) filter (b.k between x.k + 1 and x.k + 6 and abs(b.adj / x.adj - 1) < 1e-4) after, median(dv) filter (b.k < x.k and b.k > x.k - 21) mdv
   from x join b on b.sid = x.sid and b.k between x.k - 21 and x.k + 6 group by all)
 select *, ln(before / after / f) miss, ln(before / after) step from y""").df()
print(len(r), 'days; no price before or after:', r.miss.isna().sum())
q = r[(r.miss.abs() > .15) & (r.miss.abs() > r.step.abs())].sort_values('mdv', ascending=False)
print('level is nearer to "no split" than to the factor:', len(q))
print(q.drop(columns=['sid']).round(4).to_string())
w = r[(r.miss.abs() > .12) & (r.miss.abs() <= r.step.abs()) & (r.mdv >= 1e6) & (r.before > 2)].sort_values('mdv', ascending=False)
print('\nlevel off the factor by more than 12%, 1M+ and above 2 dollars:', len(w))
print(w.drop(columns=['sid']).round(4).to_string())
