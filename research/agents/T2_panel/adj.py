"""adj against the running product of splits.parquet, value days, share classes, continuity of adj inside a sid."""
import t2

c = t2.con()
P = f"read_parquet('{(t2.OUT / 'px_*.parquet').as_posix()}')"
S = f"read_parquet('{(t2.NEW / 'splits.parquet').as_posix()}')"
S0 = f"read_parquet('{(t2.OLD / 'splits.parquet').as_posix()}')"
print(c.execute(f"select action, source, count(*), min(factor), max(factor) from {S} group by all order by 1, 3 desc").df().to_string())
c.execute(f"create table s as select sid, symbol, d::date d, factor, action, source, pc, p0, v30, close_ok, kind from {S}")
c.execute("create table e as select sid, d, product(factor) f, count(*) n, string_agg(action, '+') act, string_agg(source, '+') src from s group by all")
c.execute(f"""create table j as select p.sid1 sid, p.symbol, p.d, adj1, padj1, pc1, o, v30, r30, open_ok1, close_ok1, mdv, coalesce(e.f, 1) f, e.act, e.src, e.n
   from {P} p left join e on e.sid = p.sid1 and e.d = p.d""")
print('events without a row:', c.execute(f"select count(*) from e anti join (select sid1 sid, d from {P}) p using (sid, d)").fetchone(),
      'days with two events', c.execute('select count(*) from e where n > 1').fetchone())
print('first rows with adj other than its event:', c.execute('select count(*) from j where padj1 is null and abs(adj1 / f - 1) > 1e-9').fetchone())
print('rows where adj / adj before is not the event factor:', c.execute('select count(*) from j where padj1 is not null and abs(adj1 / padj1 / f - 1) > 1e-6').fetchone())
t2.show(c.execute('select * from j where padj1 is not null and abs(adj1 / padj1 / f - 1) > 1e-6 limit 10').df())
print('\nvalue days: factor against last close / first price')
v = c.execute("""select j.*, pc1 / open_ok1 r_open, pc1 / v30 r_v30, pc1 / close_ok1 r_close from j where act like '%value%' order by d""").df()
v.to_csv(t2.OUT / 'value_days.csv', index=False)
one = v[v.n == 1]
print(len(v), 'single', len(one), 'factor below 1:', int((one.f < 1).sum()), 'off the first price by > 1%:', int((abs(one.f / one.r_open - 1) > .01).sum()),
      '> 5%:', int((abs(one.f / one.r_open - 1) > .05).sum()))
t2.show(one[(one.f < 1) | (abs(one.f / one.r_open - 1) > .02)][['symbol', 'd', 'pc1', 'open_ok1', 'v30', 'close_ok1', 'f', 'src', 'mdv']])
print('\ndays with two events')
t2.show(v[v.n > 1][['symbol', 'd', 'pc1', 'open_ok1', 'v30', 'close_ok1', 'f', 'act', 'src']])
print('\nshare splits: product of factor and price ratio far from 1 at the first price (10%), price 5 and more')
t2.show(c.execute("""select symbol, d, pc1, open_ok1, v30, close_ok1, f, src, mdv, open_ok1 * f / pc1 - 1 on_ from j where act = 'share_split' and pc1 >= 5
   and abs(ln(open_ok1 * f / pc1)) > .1 order by abs(ln(open_ok1 * f / pc1)) desc""").df(), n=60)
print('\nold splits not in the new table')
t2.show(c.execute(f"""select o.symbol, o.d::date d, o.factor, o.pc, o.p0, o.close_ok, n.factor nf, n.action, n.source from {S0} o left join s n on n.symbol = o.symbol and n.d = o.d::date
   where n.symbol is null or abs(n.factor / o.factor - 1) > 1e-6 order by o.d""").df(), n=60)
