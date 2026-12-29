"""Changes of letters inside a line that could join two companies: a pause of 2 sessions or more, or a step above 6%, or volume and count of trades
that jump by ten times. Lines of 0.3 million a day before or after. Suffix changes (.D, .E, .Q ...) of the same letters are left out."""
import t2

c = t2.con()
P = f"read_parquet('{(t2.OUT / 'px_*.parquet').as_posix()}')"
SC = f"read_parquet('{(t2.NEW / 'symbol_chain.parquet').as_posix()}')"
c.execute(f"""create table a as select sid1 sid, symbol, psym, d::date d, si - psi g, pc1, pc1 * padj1 / adj1 pc, open_ok1 o, close_ok1 cl, adj1 / padj1 f, mdv, dv0 dv,
  median(dv0) over (partition by sid1 order by d rows between 1 following and 20 following) mdv2 from {P}""")
x = c.execute(f"""select a.sid, psym, a.symbol, d, g, pc1, o, cl, round(f, 4) f, round(ln(cl / pc), 3) step, mdv / 1e6 m1, mdv2 / 1e6 m2, n1.name name_before, n2.name name_after
  from a left join {SC} n1 on n1.sid = a.sid and n1.symbol = psym and n1.last_d < a.d and n1.last_d > a.d - interval 40 day
  left join {SC} n2 on n2.sid = a.sid and n2.symbol = a.symbol and n2.first_d = a.d
  where psym <> a.symbol and split_part(psym, '.', 1) <> split_part(a.symbol, '.', 1) and greatest(mdv, coalesce(mdv2, 0)) >= 3e5
   and (g >= 2 or abs(ln(cl / pc)) > .06 or abs(ln(mdv2 / mdv)) > ln(10)) order by d""").df()
print(len(x), 'of', c.execute("select count(*) from a where psym <> symbol and split_part(psym, '.', 1) <> split_part(symbol, '.', 1) and greatest(mdv, coalesce(mdv2, 0)) >= 3e5").fetchone())
for r in x.itertuples():
    print(r.sid, r.psym, '->', r.symbol, r.d, f'g{r.g} {r.pc1:.4g} | {r.o:.4g} {r.cl:.4g} f{r.f} {r.step:+.2f} {r.m1:.2f}M {r.m2:.2f}M', '|', r.name_before, '|', r.name_after)
