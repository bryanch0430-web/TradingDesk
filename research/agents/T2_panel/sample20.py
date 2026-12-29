"""100 random stock-days of the 10M lines with a move above 20% (overnight, daytime or close to close) in the new table, to judge by eye."""
import t2

c = t2.con()
P = f"read_parquet('{(t2.OUT / 'px_*.parquet').as_posix()}')"
c.execute(f"""create table t as select symbol, d, pc1 * padj1 / adj1 pc, pc2a / adj1 pc2, open_ok1 o1, close_ok1 cl, o, m0, v5, q5, r30, (dv0 - v30 * q30) / nullif(vol0 - q30, 0) rday, lc, c16, hi0 hi, lo0 lo, n0 n,
  dv0 / mdv rv, mdv / 1e6 m, nc1a / adj1 nc, no1a / adj1 nxo, adj1 / padj1 f from {P} where pc1 >= 5 and mdv >= 1e7""")
print(c.execute("select count(*) from t").fetchone())
c.execute("create table m as select *, greatest(coalesce(abs(ln(o1 / pc)), 0), coalesce(abs(ln(cl / o1)), 0), abs(ln(cl / pc))) mv from t")
print(c.execute("select count(*) filter (mv > ln(1.2)), count(*) filter (mv > ln(1.4)) from m").fetchone())
r = c.execute("select * from m where mv > ln(1.2) order by hash(symbol || d::varchar || 'T2-sample20') limit 100").df()
for i, x in enumerate(r.sort_values('d').itertuples(), 1):
    print(i, x.symbol, f'{x.d:%y%m%d}', f'|{x.pc2:.4g} {x.pc:.4g}|o{x.o1:.4g} m{x.m0:.0f} v5 {x.v5:.4g} r30 {x.r30:.4g} rest {x.rday:.4g} lc {x.lc:.4g} cl {x.cl:.4g}|{x.nxo:.4g} {x.nc:.4g}|v{x.rv:.1f} {x.m:.0f}M', '' if x.f == 1 else f'f{x.f:.3g}')
# closes that nothing else of the day or the next open supports
q = c.execute("""select symbol, d, pc, o1, r30, rday, lc, c16, cl, nxo, nc, m from m where least(abs(ln(cl / rday)), abs(ln(cl / nxo)), abs(ln(cl / pc)), coalesce(abs(ln(cl / lc)), 9)) > .04 order by d""").df()
print('closes > 4% from the last regular price, the rest of the day, the last close and the next open:', len(q))
print(q.to_string(max_rows=60))
