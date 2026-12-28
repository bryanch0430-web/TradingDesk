"""Hand-worked checks of the reference simulator's realistic switches (the engine-assumption mode is checked against the engine in a1_match.py)."""
import math, numpy as np, ref
N = np.nan
def arr(*x): return np.array(x, float).reshape(-1, 1)
def W(T, **k):
    w = np.full((T, 1), N)
    for a, v in k.items(): w[int(a[1:])] = v
    return w
def go(O, C, w, D=None, **k): return ref.run(arr(*O), arr(*C), arr(*(D or [0] * len(O))), w, ref.Cfg(**{'mult': 0., **k}))
def near(a, b): assert abs(a - b) < 1e-9, (a, b)
def test_gap(): near(go([100, 100, N, 80], [100, 100, N, 80], W(4, d0=1))['eq'][-1], 1024)
def test_sale_waits():   # sale decided at close 1, no bar on day 2, filled at 80 on day 3
    r = go([100, 100, N, 80, 90], [100, 100, N, 85, 90], W(5, d0=1, d1=0)); near(r['eq'][-1], 1024); assert r['trades'][0][:2] == (1, 3)
def test_delist(): near(go([100, 100, N, N, N, N], [100, 100, N, N, N, N], W(6, d0=1), recover=.3, delist_after=2)['eq'][-1], 384)
def test_whole_and_fixed_fee():   # 1280/300 = 4 shares = 1200; fee 1.00; half spread 4 bp of 1200
    near(go([300, 300, 330], [300, 300, 330], W(3, d0=1), whole=True, mult=1., comm=ref.comm_fixed)['eq'][-1], 1280 - 1 - .48 + 4 * 30)
def test_too_expensive(): near(go([1300, 1300, 1400], [1300, 1300, 1400], W(3, d0=1), whole=True)['eq'][-1], 1280)
def test_per_share_fee():   # 640 shares at 2.00: 3.20
    near(go([2, 2], [2, 2], W(2, d0=1), mult=1., half=0., comm=ref.comm_fixed)['eq'][-1], 1276.8)
def test_tiered(): near(ref.comm_tiered(0, 0)(200, 6.4, 1280, 'B'), .70); near(ref.comm_tiered(0, 0)(12.8, 100, 1280, 'B'), .35); near(ref.comm_fixed(200, .2, 40, 'B'), .40)
def test_sale_fees():   # buy 12.8 shares at 100, sell at 100: 1280 x 20.6e-6 + 12.8 x 0.000195
    near(go([100] * 4, [100] * 4, W(4, d0=1, d1=0), mult=1., half=0., comm=lambda *a: 0., sec=20.6e-6, taf=.000195)['eq'][-1], 1280 - .026368 - .002496)
def test_cash_floor():
    r = go([100] * 3, [100] * 3, W(3, d0=1), mult=1., nofund=True, cost_scale='actual'); assert r['cash'].min() > -1e-9
def test_dividend_cash(): near(go([100, 100, 95], [100, 100, 95], W(3, d0=1), [0, 0, 5], div='cash')['eq'][-1], 12.8 * 95 + 12.8 * 3.5)
def test_fixed_size():   # second round buys 1280 again although equity is 2560
    r = go([100, 100, 200, 100, 200], [100, 200, 200, 100, 200], W(5, d0=1, d1=0, d2=1), size='fixed'); near(r['eq'][-1], 1280 + 1280 + 1280)
def test_margin(): r = go([100, 100, 100], [100, 100, 100], W(3, d0=1.5), margin=.0252); near(r['eq'][-1], 1280 - 640 * .0252 / 252)
