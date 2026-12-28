"""Engine versus reference with identical assumptions, on clean synthetic data. Any difference above rounding noise is an engine or reference bug."""
from common import *
import ref
print('case                                   max|net diff|   max|gross-net-cost/eq|  trades eng/ref  max|trade diff|  cash min  exp max')
bad = 0
for lab, dv, kw, cf in [
    ('no cost, no dividend', 0., dict(mult=0), dict(mult=0.)),
    ('Fixed', 0., {}, {}),
    ('Fixed, dividends', .03, {}, {}),
    ('Fixed 2x, dividends', .03, dict(mult=2), dict(mult=2.)),
    ('Tiered 0.45, dividends', .03, dict(plan='tiered'), dict(comm=ref.comm_engine(.45))),
    ('Fixed, delay 1', .03, dict(delay=1), dict(delay=1)),
    ('Fixed, band 0', .03, dict(band=0), dict(band=0.)),
    ('small orders, 1% cap binds (cap 150)', .03, dict(cap=150.), dict(cap=150.))]:
    for seed in range(5):
        O, C, DV = synth(seed=seed, div=dv); W = randW(*O.shape, seed=seed); P = panel(O, C, DV); kk = dict(kw); cap = kk.pop('cap', 3840.)
        a = esim(P, W, cap, **kk); b = ref.run(O, C, DV, W, ref.Cfg(**{'cap': cap, **cf}))
        d = np.abs(a['net'] - b['net']).max(); e0 = np.r_[1, b['eq'][:-1]]; g = np.abs(a['gross'] - a['net'] - b['cost'] / e0)[1:].max()
        x = {(t[0], t[1], t[2]): t[3] for t in a['trades']}; y = {(t[0], t[1], t[2]): t[3] for t in b['trades']}
        td = max(abs(x[q] - y[q]) for q in x) if set(x) == set(y) and x else float('nan')
        tu = np.abs(a['turn'] - b['turn']).max(); ex = np.abs(a['exp'] - b['exp']).max()
        ok = d < 1e-10 and g < 1e-10 and td < 1e-10 and tu < 1e-10 and ex < 1e-10; bad += not ok
        if seed == 0 or not ok: print(f"{lab:38s} {d:12.1e} {g:14.1e} {len(x):14d}/{len(y):<5d} {td:12.1e}   {b['cash'].min()/cap:+.3f}    {a['exp'].max():.3f}  {'OK' if ok else 'DIFFERENT'}")
print('cases that differ:', bad)
