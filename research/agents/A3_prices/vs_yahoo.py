"""Daily closes built from the HF minute set against the lead's pre-2021 Yahoo files (read only, already on disk).
Compares one-day price returns, so split scaling cancels. usage: vs_yahoo.py part.parquet sp_raw_dir"""
import json, pathlib, sys
import numpy as np, pandas as pd
d = pd.read_parquet(sys.argv[1]); raw = pathlib.Path(sys.argv[2])
piv = lambda s, c: d[d.sess == s].pivot(index='date', columns='ticker', values=c)
R, C = piv('R', 'close'), piv('C', 'close'); O = piv('R', 'open'); V = piv('R', 'vol').add(piv('C', 'vol').reindex_like(R), fill_value=0); Copen = piv('C','open')
rows = []
for t in R.columns:
    f = raw / f'{t}.json'
    if not f.exists(): continue
    r = json.loads(f.read_text())['chart']['result'][0]; q = r['indicators']['quote'][0]
    y = pd.DataFrame(q, index=pd.to_datetime(r['timestamp'], unit='s').normalize()).loc[R.index[0]:R.index[-1]]
    if y.empty: continue  # this ticker has no Yahoo rows in the month
    assert y.index.max() < pd.Timestamp('2021-01-01')
    x = pd.DataFrame({'t': t, 'yc': y.close, 'yo': y.open, 'yv': y.volume, 'r959': R[t], 'c16': C[t] if t in C else np.nan, 'c16o': Copen[t] if t in Copen else np.nan, 'o': O[t], 'v': V[t]}).dropna(subset=['yc', 'r959'])
    x['c'] = x.c16.fillna(x.r959)
    k = (x.yc / x.r959).median(); 
    for c in ('r959', 'c16', 'c'): x['e_' + c] = (x[c] * k / x.yc - 1).abs() * 1e4
    x['e_o'] = (x.o * k / x.yo - 1).abs() * 1e4; x['vr'] = x.v * 1 / x.yv / k; x['k'] = k; rows.append(x)
if not rows: sys.exit('no overlap')
z = pd.concat(rows); print(sys.argv[1], 'tickers', z.t.nunique(), 'ticker-days', len(z), 'days', R.shape[0])
# set aside only what is proven not comparable: a split or spin-off inside the month, or another company under the symbol today.
# (An earlier version set aside every ticker with an unstable scale; that hid real closing-price errors on 2008-09-29.)
KNOWN = {'2005-03': ['DHI', 'EOG'], '2008-09': ['CB', 'EP', 'ES', 'GIC', 'TFC', 'WM'], '2014-06': ['AAPL', 'UNP'], '2019-03': ['FMC']}
bad = next(v for k, v in KNOWN.items() if k in sys.argv[1]); print('set aside:', bad)
g = z[~z.t.isin(bad)]
print('kept ticker-days', len(g), g[['e_r959', 'e_c16', 'e_c', 'e_o']].quantile([.5, .9, .99]).round(1).to_string())
print('share of closes within 10 / 50 / 100 bp of Yahoo:', [round(float((g.e_c <= b).mean()), 3) for b in (10, 50, 100)], ' opens:', [round(float((g.e_o <= b).mean()), 3) for b in (10, 50, 100)])
print('share of ticker-days with a 16:00 bar', round(float(z.c16.notna().mean()), 3))
sp = set(); k = z.groupby('t').k.first(); print('tickers whose Yahoo scale is not 1 (later splits or spin-offs):', int(((k - 1).abs() > .005).sum()), 'of', len(k))
u = z[z.k.between(.995, 1.005)]; print('volume HF/Yahoo where scale is 1: median', round(float((u.v / u.yv).median()), 3))
print('days with the worst mean close error:', g.groupby(level=0).e_c.mean().sort_values(ascending=False).head(3).round(0).to_dict())
big = g[g.e_c > 500]; print('closes off by more than 5%:', len(big), sorted(set(big.t)), '; opens off by more than 5%:', int((g.e_o > 500).sum()))
