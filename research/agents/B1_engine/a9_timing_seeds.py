"""Item 1 of a8 over 40 random worlds, minus the equal-weight average of the same stocks. Also fixed-dollar versus compounding, and gross versus a true zero-cost run."""
from common import *
import ref, strategies as s, rounds
T, N = 1000, 20; R = {k: [] for k in ('return of day t', 'overnight t->t+1 (future)', 'intraday t+1 (future)', 'intraday t+1 with delay 1')}
nx = lambda x: np.vstack([x[1:], np.full((1, N), np.nan)])
def pick(x):
    W = np.zeros((T, N)); W[np.arange(T), np.nanargmax(np.where(np.isnan(x), -9, x), 1)] = 1; return W
for sd in range(40):
    O, C, DV = synth(T, N, seed=100 + sd, div=.02); P = panel(O, C, DV); b = np.nan_to_num(P['r']).mean(1)[5:].mean()
    f = lambda x, **k: 252e2 * (esim(P, pick(x), 1280, mult=0, **k)['net'][5:].mean() - b)
    for k, v in zip(R, (f(P['r']), f(nx(P['on'])), f(nx(P['id'])), f(nx(P['id']), delay=1))): R[k].append(v)
print('Excess over the equal-weight average, %/yr, mean and standard error over 40 worlds')
for k, v in R.items(): print(f"  signal = {k:28s} {np.mean(v):+8.1f} +- {np.std(v)/40**.5:.1f}")

print('Fixed USD 1,280 per position (profit / capital, no reinvestment) versus the engine, fund rules on 2000-2020 data; costs per plan')
def alpha(x, g, st): m = e.seg(g, st); return e.alpha(x[m] - e.RF[m], e.SPY[m] - e.RF[m])
dt_, da = [], []
for R_ in (s.R1, s.R2, s.R3):
    for k, v in R_.items():
        P, W, sl, lev = v[1](*v[2][0]); hs = {e.half(x) for x in P['syms']}
        if lev is not None or len(hs) > 1: continue
        cap = 1280. * sl; st = rounds.first(W); a = e.sim(P, W, cap); b = ref.run(P['O'], P['C'], P['DV'], W, ref.Cfg(cap=cap, half=hs.pop(), size='fixed', cost_scale='actual')); x = np.r_[0, np.diff(b['eq'])] / cap; z = e.sim(P, W, cap, mult=0)
        for g in ('DISC', 'VAL'):
            m = e.seg(g, st); A, B = alpha(a['net'], g, st), alpha(x, g, st); dt_.append(B[1] - A[1]); da.append(100 * (B[0] - A[0])); gg = 100 * (np.prod(1 + a['gross'][m]) ** (252 / m.sum()) - np.prod(1 + z['net'][m]) ** (252 / m.sum()))
            if g == 'VAL' or abs(B[1] - A[1]) > .3: print(f"  {k} {g}: alpha/t engine {100*A[0]:+.2f}/{A[1]:+.2f} fixed-dollar {100*B[0]:+.2f}/{B[1]:+.2f} | engine 'gross' CAGR minus zero-cost run {gg:+.2f} | engine CAGR {100*(np.prod(1+a['net'][m])**(252/m.sum())-1):+.2f} simple average {252e2*a['net'][m].mean():+.2f} fixed-dollar profit/cap per year {252e2*x[m].mean():+.2f}")
print('  |t change| median', round(float(np.median(np.abs(dt_))), 2), 'max', round(float(np.abs(dt_).max()), 2), '; alpha change median abs', round(float(np.median(np.abs(da))), 2), 'max', round(float(np.abs(da).max()), 2))
