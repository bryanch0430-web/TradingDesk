"""Upper bound on what any COST error can do to a past verdict: does a configuration pass both gates with costs removed completely (stored gross t)?"""
from common import *
import json
L = lambda i: json.load(open(ROOT / f'research/results/round{i}.json', encoding='utf-8'))
print('== rounds 1-3, stored results. Gates: DISC t>=2 and net CAGR>0; VAL t>=1, CAGR>0, Sharpe>=0.6. main = first parameter set')
D = {}
for i in (1, 2, 3):
    for k, nm, p, plan, m, dl, g, z in L(i):
        if plan == 'fixed' and m == 1 and dl == 0: D.setdefault((i, k, tuple(p)), {})[g] = z
n = 0
for k, v in D.items():
    a, b = v['DISC'], v['VAL']; net = a['t'] >= 2 and b['t'] >= 1; gr = a['gt'] >= 2 and b['gt'] >= 1; n += 1
    if gr or net: print(f"  {k}: DISC t net {a['t']:.2f} gross {a['gt']:.2f} | VAL t net {b['t']:.2f} gross {b['gt']:.2f} Sharpe VAL {b['sharpe']:.2f}  -> passes t gates net {net}, gross {gr}")
print('  configurations', n)
print('  gross t in DISC >= 2:', sum(v['DISC']['gt'] >= 2 for v in D.values()), ' net:', sum(v['DISC']['t'] >= 2 for v in D.values()))
print('== round 4, stored results, k=5. Gates: both t (SPY and equal weight) >=2 in DISC, >=1 in VAL')
E = {}
for i, nm, p, k, kw, g, z in L(4):
    if not kw: E.setdefault((i, tuple(p), k), {})[g] = z
for k, v in E.items():
    a, b = v['DISC'], v['VAL']
    gr = a['gt'] >= 2 and a['ewgt'] >= 2
    if gr or (a['t'] >= 2 and a['ewt'] >= 2): print(f"  {k}: DISC net t {a['t']:.2f}/{a['ewt']:.2f} gross t {a['gt']:.2f}/{a['ewgt']:.2f} | VAL net {b['t']:.2f}/{b['ewt']:.2f} gross {b['gt']:.2f}/{b['ewgt']:.2f}  -> all gates gross {gr and b['gt']>=1 and b['ewgt']>=1}")
print('  configurations', len(E), ' main k=5 rows with VAL gross t>=1 on both:', [k for k, v in E.items() if v['VAL']['gt'] >= 1 and v['VAL']['ewgt'] >= 1])
import collections
op = [(k, v['VAL']['ntr']) for k, v in E.items()]; print('  trades in VAL per configuration: min', min(x[1] for x in op), 'max', max(x[1] for x in op), '| a k-slot rule has up to k trades still open on 2020-12-31, which close at 2021+ prices')
print('  largest possible share of VAL trades with a 2021+ exit:', max((round(100 * min(k[2], n) / max(n, 1), 1), k) for k, n in op))
