"""60 random moves above 40% in liquid lines whose prices R2 left as they were. Printed with raw columns and neighbours, to judge by eye."""
import t2

c = t2.con()
P = f"read_parquet('{(t2.OUT / 'px_*.parquet').as_posix()}')"
c.execute(f"""create table t as select symbol, d, sid1 sid, pc1 * padj1 / adj1 pc, pc2a / adj1 pc2, open_ok0, open_ok1 o1, close_ok0, close_ok1 cl, o, m0, v5, q5, r30, lc, c16, hi0 hi, lo0 lo, n0 n,
  dv0 / mdv rv, mdv / 1e6 m, nc1a / adj1 nc, no1a / adj1 nxo, adj0 / padj0 f0, adj1 / padj1 f from {P}
  where pc1 * padj1 / adj1 >= 5 and mdv >= 1e6 and flags1 & 65536 = 0""")
c.execute("""create table m as select *, greatest(coalesce(abs(o1 / pc - 1), 0), coalesce(abs(cl / o1 - 1), 0), abs(cl / pc - 1)) mv from t""")
print(c.execute("""select count(*), count(*) filter (same), count(*) filter (same and m >= 10) from
  (select *, close_ok0 = cl and (open_ok0 is not distinct from o1 or open_ok0 is null) and abs(f / f0 - 1) < 1e-6 same from m where mv > .4)""").fetchall())
r = c.execute("""select * from m where mv > .4 and close_ok0 = cl and (open_ok0 is not distinct from o1 or open_ok0 is null) and abs(f / f0 - 1) < 1e-6
  order by hash(symbol || d::varchar || 'T2-20261229') limit 60""").df()
for i, x in enumerate(r.sort_values('d').itertuples(), 1):
    print(i, x.symbol, f'{x.d:%Y-%m-%d}', f'| {x.pc2:.4g} {x.pc:.4g} | o {x.o1:.4g} m{x.m0:.0f} v5 {x.v5:.4g}*{(x.q5 or 0):.0f} r30 {x.r30:.4g} hi {x.hi:.4g} lo {x.lo:.4g} lc {x.lc:.4g} c16 {x.c16:.4g} cl {x.cl:.4g} | nxt {x.nxo:.4g} {x.nc:.4g} | n{x.n} v{x.rv:.1f} {x.m:.1f}M', '' if x.f == 1 else f'f{x.f:.3g}')
