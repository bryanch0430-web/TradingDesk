"""The 5%-of-equity band: how much free borrowing does it allow? Synthetic, cost 0 effect removed by comparing exposure and cash only."""
from common import *
import ref, strategies as s
def rule(T, N, k, hold, seed, rate):
    """Random entries (no information), k slots, fixed holding time, through the real strategies.slots."""
    g = np.random.default_rng(seed); en = g.random((T, N)) < rate; old = s.T; s.T = T
    try: return s.slots(dict(C=np.ones((T, N))), en, g.random((T, N)), np.zeros((T, N), bool), k, hold)
    finally: s.T = old
print('drift = yearly price drift of every stock. Exposure = value of shares / equity. 1,280 USD per slot, Fixed.')
print('  k hold drift | mean exp  p95 exp  max exp  min cash/eq | CAGR engine  CAGR if buys stop at zero cash  CAGR with 6.3% margin interest  (difference in %/yr)')
for k, hold in ((5, 40), (10, 60), (20, 60), (30, 60), (50, 60)):
    for dr in (0., .15, .30):
        T, N = 1500, 120; R = []
        for seed in range(2):
            O, C, DV = synth(T, N, seed=seed, vol=.022, gap=.01, drift=dr / 252 - .0003); W_ = rule(T, N, k, hold, seed, .02); P = panel(O, C, DV); st = 60
            a = esim(P, W_, 1280 * k); q = lambda x: 100 * (np.prod(1 + x[st:]) ** (252 / (T - st)) - 1)
            nf = ref.run(O, C, DV, W_, ref.Cfg(cap=1280. * k, nofund=True)); mi = ref.run(O, C, DV, W_, ref.Cfg(cap=1280. * k, margin=.063))
            x = a['exp'][st:]; R.append((x.mean(), np.quantile(x, .95), x.max(), 1 - x.max(), q(a['net']), q(nf['net']), q(mi['net'])))
        m = np.mean(R, 0); print(f"{k:3d} {hold:4d} {dr:5.2f} | {m[0]:8.3f} {m[1]:8.3f} {m[2]:8.3f} {m[3]:12.3f} | {m[4]:11.2f} {m[5]:20.2f} {m[6]:28.2f}      ({m[4]-m[5]:+.2f} / {m[4]-m[6]:+.2f})")
