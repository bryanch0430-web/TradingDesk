"""Held stock without a price: one missing bar, a missing bar on an order day, a last bar (delisting), a missed entry with strategies.slots."""
from common import *
import ref, strategies as s
def flat(T, N, p=100.): return np.full((T, N), p), np.full((T, N), p), np.zeros((T, N))
free = dict(mult=0); C0 = ref.Cfg(mult=0.)
def show(lab, a, b): print(f"{lab:72s} engine {1280*(np.prod(1+a['net'])-1):+9.2f} USD   reference {b['eq'][-1]-1280:+9.2f} USD")

print('1. One missing bar while held (no order that day). Price 100 -> hole on day 5 -> 80 from day 6 on')
O, C, DV = flat(12, 1); O[6:] = C[6:] = 80.; O[5] = C[5] = np.nan; W = np.full((12, 1), np.nan); W[0] = 1
P = panel(O, C, DV); a = esim(P, W, 1280, **free); b = ref.run(O, C, DV, W, C0); show('   fall of 20% across the hole', a, b)
print('   on[6]', P['on'][6, 0], ' r[6]', P['r'][6, 0], ' TR last / first', P['TR'][-1, 0] / P['TR'][0, 0], '(true 0.80)')
O, C, DV = flat(12, 1); O[6:] = C[6:] = 130.; O[5] = C[5] = np.nan; show('   rise of 30% across the hole', esim(panel(O, C, DV), W, 1280, **free), ref.run(O, C, DV, W, C0))
O, C, DV = flat(12, 1); O[5] = C[5] = np.nan; DV[6] = 2.; show('   dividend of 2% on the first day after the hole', esim(panel(O, C, DV), W, 1280, **free), ref.run(O, C, DV, W, C0))

print('2. Hole on a day with an order. Two stocks held at 1/2; the target row says "keep both"')
O, C, DV = flat(12, 2); O[5, 0] = C[5, 0] = np.nan; O[6:, 0] = C[6:, 0] = 60.; W = np.full((12, 2), np.nan); W[0] = .5; W[4] = .5
a = esim(panel(O, C, DV), W, 2560, **free); b = ref.run(O, C, DV, W, ref.Cfg(cap=2560., mult=0.))
print(f"   stock 0 has no bar on day 5 and reopens at 60. engine trades {[(x[0], x[1], 'S%d' % x[2], round(x[3], 4)) for x in a['trades']]}  exposure after {a['exp'][-1]:.2f}  P&L {2560*(np.prod(1+a['net'])-1):+.2f} USD")
print(f"   reference trades {b['trades']}  exposure after {b['exp'][-1]:.2f}  P&L {b['eq'][-1]-2560:+.2f} USD   -> the engine sold at 100 on a day without a price")

print('3. Last bar on day 5 (delisting) and no more prices. The rule sells on day 9')
O, C, DV = flat(12, 1); O[6:] = C[6:] = np.nan; W = np.full((12, 1), np.nan); W[0] = 1; W[8] = 0
a = esim(panel(O, C, DV), W, 1280, **free)
for r in (1., .7, 0.): show(f'   reference receives {100*r:.0f}% of the last price', a, ref.run(O, C, DV, W, ref.Cfg(mult=0., recover=r, delist_after=2)))
print('   engine trade record', [tuple(round(float(v), 4) for v in x) for x in a['trades']], 'exit day 9 has no price')
W[8] = np.nan; a = esim(panel(O, C, DV), W, 1280, **free); print('   same, but the rule never sells: engine exposure on the last day', a['exp'][-1], 'trades recorded', len(a['trades']))

print('4. Entry day without a bar, with strategies.slots: signal on day 2, hole on day 3, unrelated signal in another stock on day 8')
T = 40; O, C, DV = flat(T, 2); O[3, 0] = C[3, 0] = np.nan; P = panel(O, C, DV); en = np.zeros((T, 2), bool); en[2, 0] = True; en[8, 1] = True
old = s.T; s.T = T; W = s.slots(dict(C=C), en, np.zeros((T, 2)), np.zeros((T, 2), bool), 5, 20); s.T = old
a = esim(P, W, 6400, **free); print('   planned: buy S0 on day 3, sell on day 23. engine trades (entry, exit, stock):', [tuple(int(v) for v in x[:3]) for x in a['trades']])
