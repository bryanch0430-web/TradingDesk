"""Rerun round 4 (its registered price-only rules, unchanged) on the development stock files (to 2020-12-31), panel written to this agent's data folder.
Reads data/research/sp/raw; writes nothing outside data/research/agents/B1_engine.   usage: a12_round4.py build | cut2000 | run"""
from common import *
import json, sys, time, stocks
OUT = ROOT / 'data/research/agents/B1_engine'
class Where:            # stands in for stocks.B: inputs from the shared folder, panel.npz in ours
    def __truediv__(self, x): return OUT / 'panel.npz' if x == 'panel.npz' else ROOT / 'data/research/sp' / x
stocks.B = Where()
KEY = lambda x: (x[0], tuple(x[2]), x[3], json.dumps(x[4]), x[5])
def job(a):
    import round4 as r, ref
    i, p, k, kw, full = a; W = r.R[i][1](k, *p); st = np.nonzero(~np.isnan(W).all(1))[0][0] + 1; a_ = e.sim(r.P, W, 1280 * k, **kw); out = {}
    V = {'engine': a_['net']}
    if full:
        V['band0'] = e.sim(r.P, W, 1280 * k, band=0)['net']; V['nocost'] = e.sim(r.P, W, 1280 * k, mult=0)['net']
        u = np.nonzero(np.nan_to_num(W).any(0))[0]; b = ref.run(r.P['O'][:, u], r.C[:, u], r.P['DV'][:, u], W[:, u], ref.Cfg(cap=1280. * k)); V['ref_same'] = b['net']
        V['strict'] = ref.run(r.P['O'][:, u], r.C[:, u], r.P['DV'][:, u], W[:, u], ref.Cfg(cap=1280. * k, nofund=True, div='cash', size='fixed', cost_scale='actual'))
        x = np.zeros(e.T); x[1:] = np.diff(V['strict']['eq']) / (1280. * k); V['strict'] = x
        out['maxexp'] = float(a_['exp'][st:].max()); out['maxdiff'] = float(np.abs(V['ref_same'] - a_['net']).max())
    for g in ('DISC', 'VAL'):
        m = e.seg(g, st); z = e.stats(a_, m); out[g] = {n: (e.alpha(x[m] - e.RF[m], e.SPY[m] - e.RF[m])[1], e.alpha(x[m] - e.RF[m], r.EW[m] - e.RF[m])[1], 252e2 * x[m].mean()) for n, x in V.items()}
        out[g]['cagr'], out[g]['ntr'], out[g]['tr'] = z['cagr'], z['ntr'], z['tr']
    return (i, p, k, kw), out
if __name__ == '__main__':
    if sys.argv[1] == 'cut2000':     # the stored run used files that start on 2000-01-01; the development files start earlier
        z = dict(np.load(OUT / 'panel.npz')); z['A'][e.D < '2000-01-01'] = np.nan; np.savez_compressed(OUT / 'panel.npz', **z); print('bars before 2000 removed'); sys.exit()
    if sys.argv[1] == 'build':
        t = time.time(); stocks.build(); P = stocks.load(); print('stocks', len(P['syms']), 'last day', e.DAYS[-1], 'seconds', round(time.time() - t)); print({int(y): round(float(100 * P['cov'][e.YEARFRAC == y].sum() / P['tot'][e.YEARFRAC == y].sum())) for y in (2000, 2005, 2010, 2015, 2020)}); sys.exit()
    from concurrent.futures import ProcessPoolExecutor
    import round4 as r
    t = time.time(); J = [(i, p, 5, {}, p == ()) for i, v in r.R.items() for p in v[2]] + [(i, (), k, {}, False) for i in r.R for k in (10,)]
    with ProcessPoolExecutor(6) as ex: Q = list(ex.map(job, J, chunksize=1))
    old = {KEY(x): x[6] for x in json.load(open(ROOT / 'research/results/round4.json', encoding='utf-8'))}
    print('seconds', round(time.time() - t)); print('rule    seg | stored CAGR / t SPY / t EW / trades / avg trade | rerun on dev data | band 0 t | no-cost t | strict fixed-dollar t | max exposure')
    dt = []
    for (i, p, k, kw), o in Q:
        for g in ('DISC', 'VAL'):
            s = old[(i, tuple(p), k, json.dumps(kw), g)]; z = o[g]; en = z['engine']; dt.append((abs(en[0] - s['t']), abs(en[1] - s['ewt']), abs(z['cagr'] - s['cagr']), (i, p, k, g)))
            if 'band0' in z: print(f"{i} {g:4s} | {s['cagr']:+6.1f} {s['t']:+.2f} {s['ewt']:+.2f} {s['ntr']:5d} {s['tr']:+.2f}% | {z['cagr']:+6.1f} {en[0]:+.2f} {en[1]:+.2f} {z['ntr']:5d} {z['tr']:+.2f}% | {z['band0'][0]:+.2f} {z['band0'][1]:+.2f} | {z['nocost'][0]:+.2f} {z['nocost'][1]:+.2f} | {z['strict'][0]:+.2f} {z['strict'][1]:+.2f} | {o['maxexp']:.3f}")
    print('largest |stored - rerun|: t SPY', max(dt)[0::3], ' t EW', max((x[1], x[3]) for x in dt), ' CAGR', max((x[2], x[3]) for x in dt)); print('reference = engine on the real stock panel, max |daily diff|', max(o.get('maxdiff', 0) for _, o in Q))
    P2 = lambda o, g, lim: o[g]['engine'][0] >= lim and o[g]['engine'][1] >= lim
    print('configurations passing DISC and VAL on the rerun:', [c for c, o in Q if P2(o, 'DISC', 2) and P2(o, 'VAL', 1)]); json.dump(Q, open(OUT / 'round4_rerun.json', 'w'), default=float)
