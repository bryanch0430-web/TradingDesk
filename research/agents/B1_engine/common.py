"""Loads the ORIGINAL engine and strategies read-only, and builds synthetic panels."""
import os, pathlib, sys
sys.dont_write_bytecode = True
HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[2]
os.environ.setdefault('RESEARCH_RAW', str(ROOT / 'data/research/macro/raw'))
sys.path.insert(0, str(ROOT / 'research/experiments')); sys.path.insert(0, str(HERE))
import numpy as np
import engine as e
assert e.DAYS[-1] < '2021-01-01', 'development data only'
T0 = e.T


def synth(T=1500, N=6, seed=0, vol=.02, gap=.008, div=0., drift=.0003, px0=50.):
    """Geometric random walk with separate overnight and intraday moves. div = yearly yield, paid every 63 sessions."""
    g = np.random.default_rng(seed); O = np.zeros((T, N)); C = np.zeros((T, N)); DV = np.zeros((T, N)); c = np.full(N, float(px0))
    for t in range(T):
        if div and t % 63 == 40: DV[t] = c * div / 4
        O[t] = (c - DV[t]) * np.exp(g.normal(0, gap, N)); C[t] = O[t] * np.exp(g.normal(drift, vol, N)); c = C[t]
    return O, C, DV


def panel(O, C, DV, syms=None):
    """Same formulas as engine.panel lines 33-37, applied to arrays instead of files."""
    N = O.shape[1]; P = dict(O=O, H=np.fmax(O, C), L=np.fmin(O, C), C=C, V=np.full(O.shape, 1e6), DV=np.nan_to_num(DV), syms=syms or [f'S{j}' for j in range(N)])
    pc = np.vstack([np.full((1, N), np.nan), C[:-1]])
    P['on'] = (O + (1 - e.WHT) * P['DV']) / pc - 1; P['id'] = C / O - 1
    P['r'] = (C + (1 - e.WHT) * P['DV']) / pc - 1
    tr = np.cumprod(1 + np.where(np.isnan(P['r']), 0, P['r']), 0); tr[np.isnan(C)] = np.nan; P['TR'] = tr
    return P


def esim(P, W, cap, **k):
    """Original engine.sim on a synthetic panel (sim reads the module-level T)."""
    old = e.T; e.T = len(W)
    try: return e.sim(P, W, cap, **k)
    finally: e.T = old


def randW(T, N, seed=0, every=.1, k=3):
    """Random target rows: k random names at 1/k, on about 10% of the days; NaN rows = no change."""
    g = np.random.default_rng(seed); W = np.full((T, N), np.nan)
    for t in range(T - 1):
        if g.random() < every:
            W[t] = 0; m = g.integers(0, k + 1); W[t, g.choice(N, m, replace=False)] = 1 / k
    return W
