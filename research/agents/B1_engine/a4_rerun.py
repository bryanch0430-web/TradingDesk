"""Rerun rounds 1-3 (funds) with the ORIGINAL code on data that stops at 2020-12-31 and compare with the stored results, which were computed with data to 2026. Nothing is written into research/results."""
from common import *
import json, rounds, strategies as s, time
from concurrent.futures import ProcessPoolExecutor
OUT = ROOT / 'data/research/agents/B1_engine'
def job(a): return rounds.one(a)
if __name__ == '__main__':
    t0 = time.time(); J = [(k, p, i == 0) for R in (s.R1, s.R2, s.R3) for k, v in R.items() for i, p in enumerate(v[2])]
    with ProcessPoolExecutor(6) as ex: Q = [x for r in ex.map(job, J) for x in r]
    json.dump(Q, open(OUT / 'rerun_rounds.json', 'w'), default=float)
    old = [x for i in (1, 2, 3) for x in json.load(open(ROOT / f'research/results/round{i}.json', encoding='utf-8'))]
    key = lambda x: (x[0], tuple(x[2]), x[3], x[4], x[5], x[6]); A = {key(x): x[7] for x in old}; B = {key(x): x[7] for x in Q}
    print('configurations stored', len(A), 'rerun', len(B), 'same keys', set(A) == set(B)); worst = {}
    for k in A:
        for f in A[k]:
            a, b = A[k][f], B[k][f]
            if a is None or b is None or a != a or b != b: d = 0 if (a != a) == (b != b) else 9e9
            else: d = 0. if a == b else abs(a - b)
            if d > worst.get(f, (0,))[0]: worst[f] = (d, k, a, b)
    for f, w in worst.items(): print(f"{f:8s} max |stored-rerun| {w[0]:.3g}  at {w[1]}  stored {w[2]:.4f} rerun {w[3]:.4f}")
    print('fields without any difference:', [f for f in A[k] if f not in worst])
    for g, f, th in (('DISC', 't', 2), ('VAL', 't', 1)):
        print(g, 'verdict changes', sum((A[k][f] >= th) != (B[k][f] >= th) for k in A if k[5] == g))
    tr = [(k, A[k]['ntr'], B[k]['ntr'], A[k]['tr'], B[k]['tr']) for k in A if k[5] == 'VAL' and A[k]['ntr'] != B[k]['ntr']]
    print('VAL rows whose closed-trade count changes when 2021+ data is absent:', len(tr), 'of', sum(k[5] == 'VAL' for k in A)); [print('  ', x) for x in tr[:8]]
    dt_ = [(k, A[k]['ntr'], B[k]['ntr']) for k in A if k[5] == 'DISC' and A[k]['ntr'] != B[k]['ntr']]; print('same for DISC:', len(dt_)); print('seconds', round(time.time() - t0))
