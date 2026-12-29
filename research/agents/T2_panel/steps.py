"""Steps on normal volume that hold all day: the mark of a missed split, stock dividend, spin-off or a wrong join. Lines of 5 dollars and 1 million a day."""
import t2

c = t2.con()
P = f"read_parquet('{(t2.OUT / 'px_*.parquet').as_posix()}')"
c.execute(f"""create table t as select symbol, psym, d, sid1 sid, pc1 * padj1 / adj1 pc, open_ok1 b, close_ok1 cl, r30, mdv, vol0 / mv rs, dv0 / mdv rv, nc1a / adj1 nc, adj1 / padj1 f, si - psi g
  from (select *, median(vol0 / adj1) over (partition by sid1 order by d rows between 20 preceding and 1 preceding) * adj1 mv from {P})
  where pc1 >= 5 and mdv >= 1e6 and pc1 is not null""")
c.execute("create table m as select d, median(ln(cl / pc)) m, quantile_cont(abs(ln(cl / pc) - 0), .9) w from t group by 1")
r = c.execute("""select t.*, ln(b / pc) x, m, w from t join m using (d) where abs(ln(b / pc)) > .13 and abs(ln(cl / pc)) > .13 and ln(b / pc) * ln(cl / pc) > 0
  and abs(ln(cl / b)) < .06 and rv < 2.2 and w < .06 and g <= 3 order by d""").df()
print(len(r))
for x in r.itertuples():
    print(x.symbol, f'{x.d:%y%m%d}', *(f'{v:.4g}' for v in [x.pc, x.b, x.cl, x.nc]), f'v{x.rv:.1f} {x.mdv / 1e6:.1f}M r{x.pc / x.b:.3f}', '' if x.f == 1 else f'f{x.f:.3g}')
