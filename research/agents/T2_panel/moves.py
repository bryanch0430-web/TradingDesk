"""Large moves on ordinary volume in lines of 5 dollars and up: a missed split, spin-off or a wrong join moves the price
without heavy trading. And share splits on heavy volume: a true move may have been taken for a split."""
import sys

import t2

c = t2.con()
P = f"read_parquet('{(t2.OUT / 'px_*.parquet').as_posix()}')"
S = f"read_parquet('{(t2.NEW / 'splits.parquet').as_posix()}')"
c.execute(f"""create table t as select sid1 sid, symbol, psym, d, pc1 pcraw, pc1 * padj1 / adj1 pc, adj1 / padj1 f, open_ok1 b, close_ok1 cl, r30,
  mdv, dv0 dv, dv0 / mdv rv, nc1a / adj1 nc, hi0 hi, lo0 lo, si - psi g from {P} where pc1 is not null""")
if sys.argv[1] == 'quiet':
    r = c.execute(f"""select symbol, d, pcraw, b, cl, nc, round(rv, 2) rv, mdv / 1e6 mdvM, round(f, 4) f from t where pcraw >= 5 and mdv >= {sys.argv[2]}
      and least(abs(ln(b / pc)), abs(ln(cl / pc))) > {sys.argv[3]} and rv < {sys.argv[4]} order by d""").df()
    print(len(r))
    for x in r.itertuples():
        print(x.symbol, f'{x.d:%y%m%d}', *(f'{v:.4g}' for v in [x.pcraw, x.b, x.cl, x.nc]), f'v{x.rv:.1f} {x.mdvM:.1f}M', '' if x.f == 1 else f'f{x.f}')
else:
    r = c.execute(f"""select s.symbol, s.d::date d, s.source, s.factor, t.pcraw, t.b, t.cl, t.nc, t.rv, t.mdv / 1e6 mdvM from {S} s join t on t.sid = s.sid and t.d = s.d::date
      where action = 'share_split' and t.mdv >= {sys.argv[2]} and t.rv * 1 >= {sys.argv[3]} order by rv desc""").df()
    print(len(r))
    for x in r.itertuples():
        print(x.symbol, f'{x.d:%y%m%d}', x.source, f'{x.factor:.4g} |', *(f'{v:.4g}' for v in [x.pcraw, x.b, x.cl, x.nc]), f'v{x.rv:.1f} {x.mdvM:.1f}M')
