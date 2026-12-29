"""SPY and the equal-weight basket: returns of the whole day, of the day part and of the overnight part."""
from dataclasses import dataclass, field

import numpy as np

from .config import MIN_CLOSE, MIN_DOLLAR_VOLUME, MIN_TRADED
from .market import Market


@dataclass(frozen=True)
class Bench:
    cc: np.ndarray         # close to close
    oc: np.ndarray         # open to close
    co: np.ndarray         # close to open
    groups: object | None = field(default=None, repr=False, compare=False)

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


class GroupBaskets:
    """Equal-weight group baskets, keeping the sums so that one stock can be left out of its group."""

    def __init__(self, m: Market, u: Universe, last: int, label: np.ndarray) -> None:
        self.m, self.u, self.last, self.label = m, u, last, label
        self.g = int(label.max()) + 1
        self._peers: dict[tuple[int, int], Bench] = {}
        n = m.end + 1
        self.count = np.zeros((self.g, n), np.int64)
        self.sum_o = np.full((self.g, n), np.nan)
        self.sum_c = np.full((self.g, n), np.nan)
        self.before_sum = np.full((self.g, n), np.nan)
        self.member_sets: list[list[set[int]]] = [[set() for _ in u.ends] for _ in range(self.g)]
        for i, t0 in enumerate(u.ends):
            t1 = min(int(u.ends[i + 1]) if i + 1 < len(u.ends) else last, last)
            s = u.members[i]
            if t1 <= int(t0) or not len(s):
                continue
            o, c = basket_values(m, s, int(t0), t1)
            lab = label[s]
            size = np.bincount(lab, minlength=self.g).astype(float)
            present = size > 0
            rows = np.flatnonzero(present)
            if not len(rows):
                continue
            k = t1 - int(t0)
            so = np.column_stack([np.bincount(lab, o[:, j], self.g)[present] for j in range(k)])
            sc = np.column_stack([np.bincount(lab, c[:, j], self.g)[present] for j in range(k)])
            cols = np.arange(int(t0) + 1, t1 + 1)
            self.sum_o[np.ix_(rows, cols)] = so
            self.sum_c[np.ix_(rows, cols)] = sc
            self.before_sum[np.ix_(rows, cols[:1])] = size[present, None]
            if k > 1:
                self.before_sum[np.ix_(rows, cols[1:])] = sc[:, :-1]
            self.count[np.ix_(rows, cols)] = np.repeat(size[present, None].astype(np.int64), k, axis=1)
            for gid in rows:
                self.member_sets[int(gid)][i] = set(s[lab == gid].tolist())

    def inclusive(self) -> Bench:
        q = self.count.astype(float)
        den = np.where(q > 0, q, np.nan)
        with np.errstate(invalid='ignore', divide='ignore'):
            vo, vc, before = self.sum_o / den, self.sum_c / den, self.before_sum / den
            return Bench(vc / before - 1, vc / vo - 1, vo / before - 1, self)

    def peer(self, code: int, min_peers: int = 5) -> Bench:
        """The same basket of the code's group without that code, nan where fewer than `min_peers` remain."""
        key = (int(code), int(min_peers))
        if key in self._peers:
            return self._peers[key]
        g = int(self.label[code])
        q = self.count[g].astype(float).copy()
        so, sc, sb = self.sum_o[g].copy(), self.sum_c[g].copy(), self.before_sum[g].copy()
        for i, t0 in enumerate(self.u.ends):
            if code not in self.member_sets[g][i]:
                continue
            t1 = min(int(self.u.ends[i + 1]) if i + 1 < len(self.u.ends) else self.last, self.last)
            if t1 <= int(t0):
                continue
            o, c = basket_values(self.m, np.array([code]), int(t0), t1)
            sl = slice(int(t0) + 1, t1 + 1)
            so[sl] -= o[0]
            sc[sl] -= c[0]
            sb[sl] -= np.r_[1.0, c[0, :-1]]
            q[sl] -= 1.0
        ok = q >= min_peers
        den = np.where(ok, q, np.nan)
        with np.errstate(invalid='ignore', divide='ignore'):
            vo, vc, before = so / den, sc / den, sb / den
            out = Bench(vc / before - 1, vc / vo - 1, vo / before - 1)
        self._peers[key] = out
        return out


def equal_weight(m: Market, u: Universe, last: int, group: np.ndarray | None = None) -> Bench:
    """Equal dollars at each month end, no trading until the next one. With `group` (a small whole number per
    code) the result has one line per group; a group without members in a month has nan."""
    if group is not None:
        gb = GroupBaskets(m, u, last, group)
        b = gb.inclusive()
        return Bench(b.cc, b.oc, b.co, gb)
    g = 1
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
