"""16:00 prints that nothing supports, against Yahoo's close; and value days whose factor rests on an odd first print."""
import t2

c = t2.con()
P = f"read_parquet('{(t2.OUT / 'px_*.parquet').as_posix()}')"
Y = f"read_parquet('{(t2.OUT / 'yahoo.parquet').as_posix()}')"
for lim in (1e6, 1e7):
    c.execute(f"""create or replace table m as select symbol, d, sid1 sid, pc1 * padj1 / adj1 pc, open_ok1 o1, r30, (dv0 - v30 * q30) / nullif(vol0 - q30, 0) rday, lc, c16, q16, vol0 vol, close_ok1 cl,
      nc1a / adj1 nc, no1a / adj1 nxo, mdv / 1e6 m, close_ok0 c0 from {P} where pc1 >= 5 and mdv >= {lim}""")
    c.execute("""create or replace table z as select *, least(abs(ln(cl / rday)), abs(ln(cl / nxo)), abs(ln(cl / pc)), coalesce(abs(ln(cl / lc)), 9)) far from m""")
    print(f'\nlines of {lim / 1e6:.0f}M:', c.execute("select count(*), count(*) filter (far > .03 and far < 9), count(*) filter (far > .04 and far < 9), count(*) filter (far > .07 and far < 9), count(*) filter (far > .1 and far < 9) from z").fetchone())
v = c.execute(f"""select z.symbol, z.d, z.pc, rday, z.lc, z.cl, z.nxo, y.ycp yclose, z.q16 / z.vol share16, z.m, far from z join {Y} y on y.symbol = z.symbol and y.d = z.d where far > .03 and far < 9 order by far desc""").df()
v['yahoo_agrees_with'] = ['the 16:00 print' if abs(a / b - 1) < .01 else ('last regular price' if abs(a / x - 1) < .01 else 'neither') for a, b, x in zip(v.yclose, v.cl, v.lc, strict=True)]
print(v.yahoo_agrees_with.value_counts())
print(v.round(4).to_string())
a = c.execute("select symbol, sid, d, pc, rday, lc, c16, cl, nxo, m, share, far from (select *, q16 / vol share from z) where far > .07 and far < 9 order by far desc").df()
print(a.to_string())
a.to_csv(t2.OUT / 'odd_closes_10M.csv', index=False)
