"""SPY and the equal-weight basket: returns of the whole day, of the day part and of the overnight part."""
from dataclasses import dataclass

import numpy as np

from .config import MIN_CLOSE, MIN_DOLLAR_VOLUME, MIN_TRADED
from .market import Market


@dataclass(frozen=True)
class Bench:
    cc: np.ndarray         # close to close
    oc: np.ndarray         # open to close
    co: np.ndarray         # close to open

    @staticmethod
    def of(value_open: np.ndarray, value_close: np.ndarray, before: np.ndarray) -> 'Bench':
        return Bench(value_close / before - 1, value_close / value_open - 1, value_open / before - 1)


def spy(m: Market, dividends: np.ndarray | None = None) -> Bench:
    """`dividends` = USD per share on the ex-date, already after tax; it belongs to the overnight part."""
    t = np.arange(m.end + 1)
    row = m.bars.at(np.full(len(t), m.spy), t)
    ok = row >= 0
    c, o, a = (np.where(ok, x[row], np.nan) for x in (m.bars.close, m.bars.open, m.bars.adj))
    r = Bench.of(o * a, c * a, np.r_[np.nan, (c * a)[:-1]])
    if dividends is None:
        return r
    d = dividends[:len(t)] / np.r_[np.nan, c[:-1]]
    return Bench(r.cc + d, r.oc, r.co + d)


@dataclass(frozen=True)
class Universe:
    ends: np.ndarray             # last session of each month
    members: list[np.ndarray]    # codes that pass the price and volume rule at that close
    dv: list[np.ndarray]


def universe(m: Market, first: int, last: int) -> Universe:
    ends = m.sess.month_ends(first, min(last, m.end))
    codes = np.flatnonzero(m.common)
    members, volumes = [], []
    for t in ends:
        row = m.bars.at(codes, np.full(len(codes), t))
        price = np.where(row >= 0, m.bars.close[row], np.nan)
        s = codes[(m.last_day[codes] >= t) & (price >= MIN_CLOSE)]
        med, n = m.bars.liquidity(s, np.full(len(s), t))
        ok = (n >= MIN_TRADED) & (med >= MIN_DOLLAR_VOLUME)
        members.append(s[ok])
        volumes.append(med[ok])
    return Universe(ends, members, volumes)


def basket_values(m: Market, s: np.ndarray, t0: int, t1: int) -> tuple[np.ndarray, np.ndarray]:
    """One dollar in each stock at the close of t0. Value at the open and at the close of t0+1 .. t1."""
    b, n, k = m.bars, len(s), t1 - t0
    sid, t = np.repeat(s, k), np.tile(np.arange(t0 + 1, t1 + 1), n)
    p0 = b.at(s, np.full(n, t0))
    base = np.repeat(b.close[p0] * b.adj[p0], k)
    gone = m.last_day[sid]
    alive = t <= gone
    left = np.where(alive, 1.0, 1 - m.haircut[sid])       # a delisted stock turns into cash the next morning
    row = b.last_to(sid, np.minimum(t, gone))
    close = b.close[row] * b.adj[row] / base * left
    at = b.at(sid, t)
    o = np.where((at >= 0) & alive, b.open[at], np.nan) * b.adj[at] / base
    prev = b.last_to(sid, np.minimum(t - 1, gone))
    o = np.where(np.isfinite(o), o, b.close[prev] * b.adj[prev] / base * left)
    return o.reshape(n, k), close.reshape(n, k)


def equal_weight(m: Market, u: Universe, last: int, group: np.ndarray | None = None) -> Bench:
    """Equal dollars at each month end, no trading until the next one. With `group` (a small whole number per
    code) the result has one line per group; a group without members in a month has nan."""
    g = 1 if group is None else int(group.max()) + 1
    vo, vc, before = (np.full((g, m.end + 1), np.nan) for _ in range(3))
    for i, t0 in enumerate(u.ends):
        t1 = min(int(u.ends[i + 1]) if i + 1 < len(u.ends) else last, last)
        s = u.members[i]
        if t1 <= t0 or not len(s):
            continue
        o, c = basket_values(m, s, int(t0), t1)
        label = np.zeros(len(s), np.int64) if group is None else group[s]
        size = np.bincount(label, minlength=g).astype(float)
        size[size == 0] = np.nan
        for j in range(t1 - t0):
            vo[:, t0 + 1 + j] = np.bincount(label, o[:, j], g) / size
            vc[:, t0 + 1 + j] = np.bincount(label, c[:, j], g) / size
        before[:, t0 + 1] = np.where(np.isfinite(size), 1.0, np.nan)
        before[:, t0 + 2:t1 + 1] = vc[:, t0 + 1:t1]
    r = Bench.of(vo, vc, before)
    return Bench(r.cc[0], r.oc[0], r.co[0]) if group is None else r
