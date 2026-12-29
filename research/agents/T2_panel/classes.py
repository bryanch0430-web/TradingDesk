"""Share classes of one company must split on the same day by the same factor. Also pauses inside a line."""
import t2

c = t2.con()
P = f"read_parquet('{(t2.OUT / 'px_*.parquet').as_posix()}')"
c.execute(f"create table k as select sid, cik, from_d::date a, to_d::date z from read_parquet('{(t2.NEW / 'cik_periods.parquet').as_posix()}') where cik is not null")
c.execute(f"create table s as select sid, symbol, d::date d, factor, action, source from read_parquet('{(t2.NEW / 'splits.parquet').as_posix()}')")
c.execute(f"create table h as select symbol, sid, first_d::date a, last_d::date z, category cat, name from read_parquet('{(t2.NEW / 'symbol_chain.parquet').as_posix()}')")
c.execute(f"create table p as select sid1 sid, symbol, d::date d, pc1, open_ok1 o, close_ok1 cl, adj1 / padj1 f, mdv, si - psi g from {P}")
r = c.execute("""select s.d, s.symbol, s.factor, s.action, s.source, p.symbol other, p.pc1, p.o, p.cl, round(p.f, 4) f, round(p.pc1 / p.cl, 3) step, p.mdv / 1e6 m from s join k on k.sid = s.sid and s.d between k.a and k.z
  join k k2 on k2.cik = k.cik and k2.sid <> k.sid and s.d between k2.a and k2.z join p on p.sid = k2.sid and p.d = s.d
  join h on h.sid = p.sid and h.symbol = p.symbol and p.d between h.a and h.z
  where split_part(p.symbol, '.', 1) = split_part(s.symbol, '.', 1) or h.cat like '%Common%'""").df()
print('split or value days with another line of the same company trading:', len(r))
bad = r[(r.f / r.factor - 1).abs() > .001]
print('with another factor:', len(bad))
print(bad.sort_values('d').to_string())
q = c.execute("""select p.sid, p.symbol, p.d, g, pc1, o, cl, mdv / 1e6 m, h.name from p left join h on h.sid = p.sid and h.symbol = p.symbol and p.d between h.a and h.z
  where g > 5 and mdv >= 1e6 and pc1 >= 1 order by g desc""").df()
print('\npauses of more than 5 sessions inside a line, 1M+:', len(q))
print(q.head(90).to_string())
