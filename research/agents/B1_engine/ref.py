"""Independent reference simulator. State = USD cash + share counts, one explicit Python loop, no vectors, no return decomposition.

Written from the plan's text (signal at close t, fill at the open of t+1, dividend x 70%, commission + half spread per order, cash earns 0),
not from engine.py. Every assumption is a switch, so each one can be sized separately.
"""
import math
from dataclasses import dataclass, field

import numpy as np


def comm_engine(fee):
    """engine.py's commission: flat fee, capped at 1% of the order. No per-share part."""
    return lambda sh, px, usd, side: min(fee, .01 * usd)


def comm_fixed(sh, px, usd, side):
    """IBKR Pro Fixed, US stocks: USD 0.005 per share, minimum 1.00, maximum 1% of trade value."""
    return min(max(1.0, .005 * sh), .01 * usd)


def comm_tiered(venue=.0030, clearing=.0002):
    """IBKR Pro Tiered, first volume tier: 0.0035 per share, minimum 0.35, maximum 1%, plus venue and clearing per share."""
    return lambda sh, px, usd, side: min(max(.35, .0035 * sh), .01 * usd) + (venue + clearing) * sh


@dataclass
class Cfg:
    cap: float = 1280.
    comm: object = field(default_factory=lambda: comm_engine(1.0))
    half: object = 4e-4           # half spread + slippage per side; one number, or one per symbol
    wht: float = .30
    mult: float = 1.
    delay: int = 0
    band: float = .05             # as in engine.py: fraction of TOTAL equity
    band_of: str = 'equity'       # 'equity' (engine) or 'position' (fraction of the target position)
    div: str = 'drip_open'        # 'drip_open' (engine) or 'cash'
    cost_scale: str = 'cap'       # 'cap' (engine: commission worked out as if equity == cap) or 'actual'
    size: str = 'equity'          # 'equity' (compounding) or 'fixed' (weight x cap whatever the equity is)
    whole: bool = False           # whole shares, rounded down
    share_px: str = 'open'        # price used to work out the share count: 'open' (engine) or 'prev_close' (what an order sent before the open can use)
    sec: float = 0.               # SEC fee, fraction of sale proceeds
    taf: float = 0.               # FINRA TAF, USD per share sold
    margin: float = 0.            # yearly interest on negative cash
    nofund: bool = False          # True: buys are cut so that cash does not go below zero
    recover: float = 1.           # fraction of the last price received after the final bar
    delist_after: int = 5         # sessions without a bar after the final bar before the recovery is booked


def run(O, C, DV, W, c: Cfg):
    """O, C, DV, W: arrays (T, N). Missing bar = NaN in O and C. Returns daily net returns, equity, cash, exposure, trades and a USD ledger."""
    T, N = O.shape
    last_bar = [max((t for t in range(T) if O[t, j] == O[t, j]), default=-1) for j in range(N)]
    n = [0.] * N; mark = [math.nan] * N; cash = c.cap
    eq = np.zeros(T); eq[0] = cash; cashs = np.zeros(T); cashs[0] = cash; expo = np.zeros(T); cost = np.zeros(T); turn = np.zeros(T)
    lot = [None] * N; trades = []; late = {}
    for j in range(N):
        if O[0, j] == O[0, j]: mark[j] = C[0, j]
    for t in range(1, T):
        if cash < 0 and c.margin: cash += cash * c.margin / 252
        have = [O[t, j] == O[t, j] for j in range(N)]
        for j in range(N):
            if n[j] and not have[j] and t == last_bar[j] + c.delist_after and last_bar[j] < T - 1:
                got = n[j] * mark[j] * c.recover; cash += got; L = lot[j]; L['in'] += got
                trades.append((L['t0'], t, j, (L['in'] - L['out']) / L['buys'], L['in'] - L['out'])); n[j] = 0.; lot[j] = None
        # 1. overnight: dividend belongs to whoever held at the previous close
        for j in range(N):
            if n[j] and have[j] and DV[t, j] > 0:
                a = (1 - c.wht) * DV[t, j] * n[j]
                if c.div == 'drip_open': n[j] += a / O[t, j]
                else: cash += a; lot[j]['in'] += a
        px = [O[t, j] if have[j] else mark[j] for j in range(N)]
        # 2. orders at the open, decided at the close of t-1-delay
        k = t - 1 - c.delay
        if k >= 0 and not all(x != x for x in W[k]):
            E = cash + sum(n[j] * px[j] for j in range(N) if n[j]); base = E if c.size == 'equity' else c.cap
            orders = []
            for j in range(N):
                w = 0. if W[k, j] != W[k, j] else float(W[k, j]); cur = n[j] * px[j] if n[j] else 0.; tg = w * base
                if not have[j]:
                    if n[j] and tg == 0: late[j] = 0.        # a sale waits for a price; a buy is dropped
                    continue
                late.pop(j, None)
                lim = c.band * (base if c.band_of == 'equity' else tg)
                if tg > 0 and cur > 0 and abs(tg - cur) < lim: continue
                if c.whole:
                    p0 = px[j] if c.share_px == 'open' else (mark[j] if mark[j] == mark[j] else px[j])
                    ds = math.floor(tg / p0 + 1e-9) - n[j] if tg > 0 else -n[j]
                    if tg > 0 and n[j]: ds = math.trunc((tg - cur) / p0)
                elif c.share_px == 'prev_close' and tg > 0 and mark[j] == mark[j]: ds = tg / mark[j] - n[j]
                else: ds = (tg - cur) / px[j] if tg > 0 else -n[j]
                if abs(ds * px[j]) > 1e-9 * base: orders.append((ds, j))
        else: orders = []; E = None
        for j in list(late):
            if have[j]:
                if n[j]: orders.append((-n[j], j))
                late.pop(j)
        if orders:
            if E is None: E = cash + sum(n[j] * px[j] for j in range(N) if n[j])
            orders.sort(key=lambda x: x[0] > 0)              # sales first
            for ds, j in orders:
                usd = abs(ds) * px[j]; z = c.cap / E if c.cost_scale == 'cap' else 1.
                f = c.comm(abs(ds) * z, px[j], usd * z, 'B' if ds > 0 else 'S') / z + (c.half if isinstance(c.half, float) else c.half[j]) * usd
                if ds < 0: f += c.sec * usd + c.taf * abs(ds)
                f *= c.mult
                if c.nofund and ds > 0 and usd + f > cash:
                    r = max(0., cash - f) / usd; ds = math.floor(ds * r) if c.whole else ds * r; usd = ds * px[j]
                    if usd <= 1e-9 * base: continue
                if ds > 0:
                    if lot[j] is None: lot[j] = {'t0': t, 'out': 0., 'in': 0., 'buys': 0.}
                    lot[j]['out'] += usd + f; lot[j]['buys'] += usd
                else: lot[j]['in'] += usd; lot[j]['out'] += f
                cash -= ds * px[j] + f; n[j] += ds; cost[t] += f; turn[t] += usd / E
                if ds < 0 and abs(n[j]) < 1e-12:
                    n[j] = 0.; L = lot[j]; trades.append((L['t0'], t, j, (L['in'] - L['out']) / L['buys'], L['in'] - L['out'])); lot[j] = None
        # 3. close
        for j in range(N):
            if have[j]: mark[j] = C[t, j]
        hv = sum(n[j] * mark[j] for j in range(N) if n[j]); eq[t] = cash + hv; cashs[t] = cash; expo[t] = hv / eq[t]
    net = np.zeros(T); net[1:] = eq[1:] / eq[:-1] - 1
    return dict(net=net, eq=eq, cash=cashs, exp=expo, trades=trades, cost=cost, turn=turn, open=[j for j in range(N) if n[j]])
