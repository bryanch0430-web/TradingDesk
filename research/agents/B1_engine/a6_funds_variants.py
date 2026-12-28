"""Real fund runs of rounds 1-3 (data to 2020-12-31) through the reference simulator: engine assumptions, no band, and stricter money accounting. Which t values move, and does any gate change?"""
from common import *
import ref, strategies as s, rounds, sys, json, time
from concurrent.futures import ProcessPoolExecutor
def st(net, start):
    o = {}
    for g in ('DISC', 'VAL'):
        m = e.seg(g, start); a, t, b = e.alpha(net[m] - e.RF[m], e.SPY[m] - e.RF[m]); x = net[m] - e.RF[m]; o[g] = (100 * a, t, x.mean() / x.std() * 252 ** .5 if x.std() else 0, 100 * (np.prod(1 + net[m]) ** (252 / m.sum()) - 1))
    return o
def job(a):
    k, p = a; f = {**s.R1, **s.R2, **s.R3}[k][1]; P, W, sl, lev = f(*p); cap = 1280. * sl; start = rounds.first(W)
    if lev is not None: return None
    hs = [e.half(x) for x in P['syms']]
    r = e.sim(P, W, cap); m = np.arange(T0) >= start; out = {'cfg': (k, p), 'maxexp': r['exp'][m].max(), 'p99exp': np.quantile(r['exp'][m], .99), 'meanexp': r['exp'][m].mean(), 'engine': st(r['net'], start)}
    out['band0'] = st(e.sim(P, W, cap, band=0)['net'], start)
    if True:
        q = {'ref_same': {}, 'ref_strict': dict(cost_scale='actual', nofund=True, div='cash'), 'ref_strict_tax0': dict(cost_scale='actual', nofund=True, div='cash', wht=0.)}
        for n, kw in q.items():
            b = ref.run(P['O'], P['C'], P['DV'], W, ref.Cfg(cap=cap, half=hs, **kw)); out[n] = st(b['net'], start)
            if n == 'ref_same': out['maxdiff'] = float(np.abs(b['net'] - r['net']).max())
    return out
if __name__ == '__main__':
    t0 = time.time(); J = [(k, p) for R in (s.R1, s.R2, s.R3) for k, v in R.items() for p in v[2]]
    with ProcessPoolExecutor(8) as ex: Q = [x for x in ex.map(job, J, chunksize=1) if x]
    print('configurations', len(Q), 'seconds', round(time.time() - t0)); json.dump(Q, open(ROOT / 'data/research/agents/B1_engine/variants.json', 'w'), default=float)
    print('reference (engine assumptions) versus engine on real fund data: checked', sum('maxdiff' in q for q in Q), 'max |daily net diff|', max(q.get('maxdiff', 0) for q in Q))
    print('largest exposure:', sorted(((round(q['maxexp'], 3), round(q['p99exp'], 3), q['cfg']) for q in Q), reverse=True)[:8])
    gate = lambda x: (x['DISC'][1] >= 2 and x['DISC'][3] > 0, x['VAL'][1] >= 1 and x['VAL'][2] >= .6 and x['VAL'][3] > 0)
    for v in ('band0', 'ref_strict', 'ref_strict_tax0'):
        H = [q for q in Q if v in q]; d = [abs(q[v][g][1] - q['engine'][g][1]) for q in H for g in ('DISC', 'VAL')]; c = [abs(q[v][g][3] - q['engine'][g][3]) for q in H for g in ('DISC', 'VAL')]
        s_ = [q[v][g][3] - q['engine'][g][3] for q in H for g in ('DISC', 'VAL')]
        print(f"{v:16s} n={len(H)} |t change| median {np.median(d):.2f} max {max(d):.2f}; CAGR change %/yr mean {np.mean(s_):+.2f} min {min(s_):+.2f} max {max(s_):+.2f}")
        for q in H:
            a, b = gate(q['engine']), gate(q[v])
            if a != b: print('   gate change', q['cfg'], 'engine (DISC,VAL)', a, '->', b, ' t', [round(q['engine'][g][1], 2) for g in ('DISC', 'VAL')], '->', [round(q[v][g][1], 2) for g in ('DISC', 'VAL')])
    print('engine: pass both', [q['cfg'] for q in Q if all(gate(q['engine']))])
