"""Look-ahead and timing of the simulator itself, tie breaking, statistics."""
from common import *
import ref, strategies as s, math
T, N = 1500, 20; O, C, DV = synth(T, N, seed=3, div=.02); P = panel(O, C, DV)
def pick(x):   # hold the best name of row t, decided at close t
    W = np.full((T, N), 0.); W[np.arange(T), np.nanargmax(np.where(np.isnan(x), -9, x), 1)] = 1; return W
ann = lambda r: 252 * r['net'][5:].mean() * 100
nx = lambda x: np.vstack([x[1:], np.full((1, N), np.nan)])
print('1. What a signal can capture (zero cost, % per year, random prices):')
print('   signal = return of day t itself            ', round(ann(esim(P, pick(P['r']), 1280, mult=0)), 1), ' (must be about 0)')
print('   signal = overnight move t -> t+1 (future)  ', round(ann(esim(P, pick(nx(P['on'])), 1280, mult=0)), 1), ' (must be about 0: the fill is after this move)')
print('   signal = intraday move of t+1 (future)     ', round(ann(esim(P, pick(nx(P['id'])), 1280, mult=0)), 1), ' (must be large: this is the first return after the fill)')
print('   same with delay=1                          ', round(ann(esim(P, pick(nx(P['id'])), 1280, mult=0, delay=1)), 1), ' (must be about 0)')
W = randW(T, N, 1); a = esim(P, W, 3840); ok = True
for cut in (200, 700, 1300):
    O2, C2, D2 = O.copy(), C.copy(), DV.copy(); g = np.random.default_rng(9); O2[cut:] *= g.uniform(.5, 1.5, O2[cut:].shape); C2[cut:] *= g.uniform(.5, 1.5, C2[cut:].shape); W2 = W.copy(); W2[cut:] = np.nan
    b = esim(panel(O2, C2, D2), W2, 3840); ok &= np.array_equal(a['net'][:cut], b['net'][:cut]) and np.array_equal(a['exp'][:cut], b['exp'][:cut])
print('2. Results before day X do not change when prices from day X on are scrambled:', ok)
O2, C2, D2 = O.copy(), C.copy(), DV.copy(); W1 = np.full((T, N), np.nan); W1[9, 0] = 1; W1[29, 0] = 0; r = esim(P, W1, 1280, mult=0)
print('3. Signal at close 9, exit signal at close 29. Trade record', tuple(int(v) for v in r['trades'][0][:3]), ' first non-zero return day', int(np.nonzero(r['net'])[0][0]), ' equals close/open of day 10:', bool(np.isclose(r['net'][10], C[10, 0] / O[10, 0] - 1)), ' last return day', int(np.nonzero(r['net'])[0][-1]))
sh = O[30, 0]; hand = 1.
for t in range(10, 30): hand *= (1 + (.7 * DV[t, 0] / O[t, 0] if t > 10 else 0))
print('   hand check of the trade return: engine', round(float(r['trades'][0][3]), 10), 'hand', round(float((hand * (1 + .7 * DV[30, 0] / O[30, 0])) * O[30, 0] / O[10, 0] - 1), 10))
print('4. Dividend on the entry day is not paid to a buyer at that open:', end=' ')
O3 = np.full((10, 1), 100.); C3 = O3.copy(); D3 = np.zeros((10, 1)); D3[3] = 5; W3 = np.full((10, 1), np.nan); W3[2] = 1; print(esim(panel(O3, C3, D3), W3, 1280, mult=0)['net'].sum() == 0, '| holder at the previous close gets 70%:', end=' ')
W3[:] = np.nan; W3[0] = 1; W3[2] = 0; print(np.isclose(esim(panel(O3, C3, D3), W3, 1280, mult=0)['net'].sum(), .035))
print('5. 12 equal-ranked signals on one day, 5 slots. strategies.slots takes columns:', end=' ')
en = np.zeros((30, 12), bool); en[5] = True; old = s.T; s.T = 30; w = s.slots(dict(C=np.ones((30, 12))), en, np.zeros((30, 12)), np.zeros((30, 12), bool), 5, 10); s.T = old; print(np.nonzero(np.nan_to_num(w[5]))[0].tolist(), '(column order = alphabetical in the stock panel)')
en = np.zeros((30, 300), bool); en[5] = True; s.T = 30; w = s.slots(dict(C=np.ones((30, 300))), en, np.zeros((30, 300)), np.zeros((30, 300), bool), 5, 10); s.T = old; print('   the same with 300 tied signals:', np.nonzero(np.nan_to_num(w[5]))[0].tolist())
print('6. Two exits and two entries on the same open:', end=' '); W4 = np.full((T, N), np.nan); W4[9] = 0; W4[9, :2] = .5; W4[19] = 0; W4[19, 2:4] = .5; r = esim(P, W4, 2560); print('exposure day 19', round(r['exp'][19], 4), 'day 20', round(r['exp'][20], 4), 'turnover day 20', round(r['turn'][20], 4), '(two-way: sales plus buys)')
# statistics
print('7. Statistics against a separate textbook implementation (plain loops):')
def nwt(y, x, L=10):
    n = len(y); mx, my = sum(x) / n, sum(y) / n; b = sum((x[i] - mx) * (y[i] - my) for i in range(n)) / sum((x[i] - mx) ** 2 for i in range(n)); a = my - b * mx; u = [y[i] - a - b * x[i] for i in range(n)]
    Sxx = [[n, sum(x)], [sum(x), sum(v * v for v in x)]]; det = Sxx[0][0] * Sxx[1][1] - Sxx[0][1] ** 2; I = [[Sxx[1][1] / det, -Sxx[0][1] / det], [-Sxx[0][1] / det, Sxx[0][0] / det]]
    z = [(I[0][0] + I[0][1] * x[i]) * u[i] for i in range(n)]; v = sum(q * q for q in z)     # influence of each day on alpha
    for k in range(1, L + 1): v += 2 * (1 - k / (L + 1)) * sum(z[i] * z[i - k] for i in range(k, n))
    return a * 252, a / math.sqrt(v), b
m = e.seg('VAL'); g = np.random.default_rng(0); y = .4 * e.SPY[m] + g.normal(.0002, .008, m.sum()); A, B = e.alpha(y, e.SPY[m]), nwt(y.tolist(), e.SPY[m].tolist()); print('   alpha, t, beta engine', [round(float(v), 10) for v in A], 'textbook', [round(float(v), 10) for v in B])
Wb = np.full((T0, 1), np.nan); Wb[0] = 1; Pspy = e.panel(['SPY']); r = e.sim(Pspy, Wb, 1280); z = e.stats(r, m); x = r['net'][m]; rf = e.RF[m]; eq = [1.]
for v in x: eq.append(eq[-1] * (1 + v))
pk = dd = 0.; 
for v in eq: pk = max(pk, v); dd = min(dd, v / pk - 1)
ex = [float(a - b) for a, b in zip(x, rf)]; mu = sum(ex) / len(ex); sd = (sum((v - mu) ** 2 for v in ex) / len(ex)) ** .5
print('   Sharpe', round(z['sharpe'], 8), round(mu / sd * 252 ** .5, 8), '| max drawdown', round(z['dd'], 6), round(100 * dd, 6), '| CAGR', round(z['cagr'], 8), round(100 * (eq[-1] ** (252 / len(x)) - 1), 8))
q = dict(net=np.zeros(T0), gross=np.zeros(T0), turn=np.zeros(T0), trades=[], exp=np.zeros(T0)); i = np.nonzero(m)[0]; q['net'][i[0]] = -.10; q['net'][i[1:]] = 1e-4; print('   a 10% loss on the first day of a segment: engine max drawdown', round(e.stats(q, m)['dd'], 2), '% (should be -10%)')
q = dict(net=np.zeros(T0), gross=np.zeros(T0), turn=np.zeros(T0), trades=[], exp=np.zeros(T0)); z = e.stats(q, m); print(f"   a rule that never trades gets alpha {z['alpha']:.2f}%/yr with t {z['t']:.1f} (cash earns 0, T-bill rate is subtracted)")
