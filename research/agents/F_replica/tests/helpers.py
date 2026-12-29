"""Small made-up markets, and a second simulator in plain loops that shares no code with replica.trades."""

import math

import numpy as np
import pandas as pd

from replica.bars import Bars
from replica.config import Period
from replica.costs import SpreadTable
from replica.market import NEVER, Market
from replica.sessions import nyse

SESS = nyse()
Prices = dict[str, dict[int, tuple[float | None, float | None]]]


def flat_spread(bps: float, at_open: float = 0.0, at_auction: float = 0.0) -> SpreadTable:
    """The same base and surcharges for every volume and year. The half-cent floor still applies: with bps = 0
    one side costs half a cent a share."""
    row = np.log([[1e7], [bps or 1e-300], [at_open or 1e-300], [at_auction or 1e-300]])
    return SpreadTable({(m, y): row for m in ('main', 'second') for y in range(2003, 2021)})


def market(
    prices: Prices,
    end: int,
    adj: dict[str, dict[int, float]] | None = None,
    dv: dict[str, float] | None = None,
    gone: dict[str, tuple[int, float]] | None = None,
    bps: float = 0.0,
    rf: float = 0.0,
    surcharge: tuple[float, float] = (0.0, 0.0),
) -> Market:
    """prices[name][session] = (open, close); the first name must be SPY. adj[name][session] = new factor."""
    names = list(prices)
    assert names[0] == 'SPY'
    rows = []
    for i, n in enumerate(names):
        steps = sorted((adj or {}).get(n, {}).items())
        for t, (o, c) in sorted(prices[n].items()):
            f = 1.0
            for since, value in steps:
                f = value if t >= since else f
            rows.append(
                (i, t, np.nan if o is None else o, np.nan if c is None else c, f, (dv or {}).get(n, 5e7))
            )
    a = np.array(rows, float)
    b = Bars.build(a[:, 0].astype(int), a[:, 1].astype(int), a[:, 2], a[:, 3], a[:, 4], a[:, 5])
    last, cut = np.full(len(names), NEVER), np.zeros(len(names))
    for n, (t, h) in (gone or {}).items():
        last[names.index(n)], cut[names.index(n)] = t, h
    k = len(names)
    return Market(
        SESS,
        b,
        end,
        np.array(names, object),
        0,
        np.arange(k) > 0,
        np.arange(k) + 100,
        last,
        cut,
        np.full(k, 28),
        flat_spread(bps, *surcharge),
        np.full(len(SESS), rf),
    )


def event(
    m: Market, name: str, r: int, ear: float = 0.10, cik: int | None = None, acc: str | None = None
) -> dict:
    """An eligible event with a chosen EAR."""
    i = list(m.sids).index(name)
    return {
        'accession': acc or f'{name}-{r}',
        'cik': m.cik[i] if cik is None else cik,
        'sid': i,
        'b': r - 1,
        'R': r,
        'ear': ear,
        'dv60': 5e7,
        'close_b': 50.0,
        'kind': 'eps',
        'up': True,
        'quarter': SESS.quarter[r],
        'known': True,
        'acc_ns': SESS.close_ns[r - 1] + 1,
        'filing_day': SESS.day[r - 1].astype('datetime64[s]'),
        'real': True,
    }


def frame(events: list[dict]) -> pd.DataFrame:
    return pd.DataFrame(events)


def cuts(level: float = 0.05) -> dict[int, float]:
    return {int(q): level for q in np.unique(SESS.quarter)}


def period(a: int, z: int) -> Period:
    return Period('discovery', SESS.day[a], SESS.day[z], 2.0)


class Naive:
    """The rules of section 3-5 again, one position and one day at a time."""

    def __init__(self, m: Market, capital: float, slots: int, hold: int, at_close: bool, bps: float,
                 surcharge: tuple[float, float]) -> None:
        self.m, self.capital, self.slots, self.hold, self.at_close = m, capital, slots, hold, at_close
        self.bps, self.surcharge = bps, {'open': surcharge[0], 'close': surcharge[1]}
        self.price = {}
        for k, o, c, a in zip(m.bars.key, m.bars.open, m.bars.close, m.bars.adj, strict=True):
            self.price[int(k) // 8192, int(k) % 8192] = (float(o), float(c), float(a))

    def cost(self, n: float, p: float, sale: bool, when: str) -> float:
        fee = min(max(0.005 * n, 1.0), 0.01 * n * p) + 3 * n / 1e6
        half = max(self.bps / 1e4 * n * p, n / 200) + self.surcharge[when] / 1e4 * n * p
        return fee + half + (n * p * 20.60 / 1e6 + min(0.000195 * n, 9.79) if sale else 0.0)

    def run(self, sig: list[dict], a: int, last: int) -> tuple[dict, dict]:
        """Returns accession -> (exit session, net), and session -> [pnl, E, spy part, ew part inputs]."""
        side = 1 if self.at_close else 0
        book, done, day = {}, {}, {t: {'pnl': 0.0, 'E': 0.0, 'parts': []} for t in range(a, last + 1)}
        for t in range(a, last + 1):
            for when in ('open', 'close'):
                for k in list(book):
                    p = book[k]
                    px = self.price.get((p['sid'], t))
                    if when == 'open' and t > p['t']:
                        p['before'], p['left'] = p['value'], False
                        day[t]['E'] += p['before'] / self.capital
                        gone = self.m.last_day[p['sid']]
                        if t > gone:
                            out = p['value'] * (1 - self.m.haircut[p['sid']])
                            self.leave(p, out, p['n'] * p['last_adj'] / p['adj'], t, day, done, 'co')
                            del book[k]
                            continue
                    sells = t >= p['t'] + self.hold and px is not None and px[side] == px[side]
                    if when == ('close' if self.at_close else 'open') and t > p['t'] and sells:
                        n = p['n'] * px[2] / p['adj']
                        self.leave(p, n * px[side], n, t, day, done, 'cc' if self.at_close else 'co')
                        del book[k]
                if when == ('close' if self.at_close else 'open'):
                    for s in sorted(
                        (s for s in sig if s['R'] + 1 == t), key=lambda s: (-s['ear'], s['accession'])
                    ):
                        self.enter(s, t, last, side, book, day)
                if when == 'close':
                    for p in book.values():
                        px = self.price.get((p['sid'], t))
                        if px is not None and px[1] == px[1]:
                            p['value'], p['last_adj'] = p['n'] * px[2] / p['adj'] * px[1], px[2]
                        first = p['t'] == t
                        day[t]['pnl'] += p['value'] - p['before']
                        if not (first and self.at_close):
                            day[t]['parts'].append(('oc' if first else 'cc', p['before']))
            if t == last:
                for p in book.values():
                    c = self.cost(
                        p['n'] * p['last_adj'] / p['adj'],
                        p['value'] / (p['n'] * p['last_adj'] / p['adj']),
                        True,
                        'close',
                    )
                    day[t]['pnl'] -= c
                    done[p['acc']] = (t, p['value'] - p['paid'] - p['cost'] - c)
        return done, day

    def leave(self, p: dict, value: float, n: float, t: int, day: dict, done: dict, part: str) -> None:
        c = self.cost(n, value / n, True, 'close' if part == 'cc' else 'open')
        day[t]['pnl'] += value - p['before'] - c
        day[t]['parts'].append((part, p['before']))
        done[p['acc']] = (t, value - p['paid'] - p['cost'] - c)

    def enter(self, s: dict, t: int, last: int, side: int, book: dict, day: dict) -> None:
        px = self.price.get((s['sid'], t))
        if px is None or px[side] != px[side] or t + self.hold > last or self.m.last_day[s['sid']] < t:
            return
        n = math.floor(1280 / px[side])
        if n < 1 or len(book) >= self.slots or s['cik'] in book:
            return
        paid = n * px[side]
        c = self.cost(n, px[side], False, 'close' if side else 'open')
        day[t]['pnl'] -= c
        book[s['cik']] = {
            'sid': s['sid'],
            't': t,
            'n': n,
            'adj': px[2],
            'last_adj': px[2],
            'paid': paid,
            'cost': c,
            'value': paid,
            'before': paid,
            'acc': s['accession'],
        }
