"""Commission, regulatory fees and whole shares: engine.py line 59 against the published schedule, by share price, for one USD 1,280 order."""
from common import *
import ref, math
SEC = 20.60e-6; TAF = .000195      # FINRA information notice 2026-03-17 and FINRA 2026 fee schedule
fx = ref.comm_fixed; ti = ref.comm_tiered(); U = 1280.
print('share px | Fixed: engine  schedule  gap USD/order | Tiered: engine  schedule(0.35 min + 0.0032/share venue and clearing)  gap | SEC+TAF per sale | round-trip gap Fixed USD (%)  Tiered USD (%) incl. SEC+TAF')
for p in (1, 2, 3, 5, 6.4, 8, 10, 12.8, 20, 35, 50, 100, 300, 1000):
    n = U / p; a, b = min(1., .01 * U), fx(n, p, U, 'B'); c, d = min(.45, .01 * U), ti(n, p, U, 'B'); r = SEC * U + min(9.79, TAF * n)
    print(f"{p:8.2f} | {a:6.2f} {b:9.2f} {b-a:+8.2f}       | {c:6.2f} {d:9.2f} {d-c:+8.2f}   | {r:.3f}   | {2*(b-a)+r:+.2f} ({100*(2*(b-a)+r)/U:+.3f}%)   {2*(d-c)+r:+.2f} ({100*(2*(d-c)+r)/U:+.3f}%)")
print('engine and schedule agree on the 1% cap for small orders:', all(abs(min(1., .01 * u) - fx(u / 50, 50, u, 'B')) < 1e-12 for u in (10, 50, 99, 100, 500, 1280)))
print('\nWhole shares, USD 1,280 per position: money left idle (average over share prices uniform in the band)')
for lo, hi in ((5, 20), (20, 50), (50, 100), (100, 200), (200, 400), (400, 800), (800, 1280), (1281, 4000)):
    x = np.linspace(lo, hi, 4001); inv = np.floor(U / x) * x; print(f"  price {lo:5d}-{hi:<5d} invested {100*inv.mean()/U:5.1f}% of 1,280, worst {100*inv.min()/U:5.1f}%")
print('\nOne basis point more spread per side costs USD', U * 1e-4, 'per order,', 2 * U * 1e-4, 'per round trip; engine uses 4 bp =', U * 4e-4)
print('\nFull simulation: random entries, 20 slots of 1,280, 60-session hold, 120 stocks, 1,500 days, 3 seeds. Change in %/yr of capital versus the engine')
import strategies as s
def rule(T, N, k, hold, seed, rate=.02):
    g = np.random.default_rng(seed); en = g.random((T, N)) < rate; old = s.T; s.T = T
    try: return s.slots(dict(C=np.ones((T, N))), en, g.random((T, N)), np.zeros((T, N), bool), k, hold)
    finally: s.T = old
def sim(p0, seed, **kw):
    O, C, DV = synth(1200, 120, seed=seed, vol=.022, gap=.01, drift=.0003, div=.015, px0=p0); W_ = rule(1200, 120, 20, 60, seed)
    return ref.run(O, C, DV, W_, ref.Cfg(cap=25600., **kw))
q = lambda r: 252 * r['net'][60:].mean() * 100
for lab, p0, kw in (('per-share commission, start price 50', 50., dict(comm=fx)), ('per-share commission, start price 4', 4., dict(comm=fx)), ('Tiered schedule vs 0.45, price 50', 50., dict(comm=ti)), ('Tiered schedule vs 0.45, price 10', 10., dict(comm=ti)),
                    ('SEC and TAF on sales, price 50', 50., dict(sec=SEC, taf=TAF)), ('whole shares, price 50', 50., dict(whole=True)), ('whole shares, price 200', 200., dict(whole=True)), ('whole shares, price 700', 700., dict(whole=True)),
                    ('shares fixed from the previous close', 50., dict(share_px='prev_close')), ('dividends stay in cash', 50., dict(div='cash')), ('commission on actual equity', 50., dict(cost_scale='actual')), ('buys stop at zero cash', 50., dict(nofund=True)), ('band 0', 50., dict(band=0.)), ('band 25% of the position', 50., dict(band=.25, band_of='position'))):
    base = dict(comm=ref.comm_engine(.45)) if 'Tiered' in lab else {}
    R = []
    for sd in range(3):
        a = sim(p0, sd, **base); b = sim(p0, sd, **kw); R.append((q(b) - q(a), 100 * 252 * ((b['cost'][60:] / b['eq'][60:]).mean() - (a['cost'][60:] / a['eq'][60:]).mean()), a['exp'][60:].mean(), b['exp'][60:].mean()))
    m = np.mean(R, 0); print(f"  {lab:42s} return {m[0]:+.2f} %/yr (seeds {min(x[0] for x in R):+.2f} to {max(x[0] for x in R):+.2f}); of which cost {-m[1]:+.3f}; mean exposure {m[2]:.3f} -> {m[3]:.3f}")
