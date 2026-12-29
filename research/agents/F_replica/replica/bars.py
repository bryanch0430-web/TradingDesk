"""Flat price store: one sorted key (security, session) and binary search. No date-by-security matrix."""
from dataclasses import dataclass

import numpy as np

from .config import WINDOW

STEP = 8192                # more than the number of sessions


@dataclass(frozen=True)
class Gaps:
    """The rows without a valid price, and for each the nearest valid row of the same security (or -1)."""
    row: np.ndarray
    to: np.ndarray

    def follow(self, i: np.ndarray) -> np.ndarray:
        if not len(self.row):
            return i
        k = np.minimum(np.searchsorted(self.row, i), len(self.row) - 1)
        return np.where(self.row[k] == i, self.to[k], i)


@dataclass(frozen=True)
class Bars:
    key: np.ndarray        # sid * STEP + session, strictly increasing
    open: np.ndarray       # unadjusted, nan if there was no valid opening price
    close: np.ndarray
    adj: np.ndarray        # split factor; price x factor runs on over a split
    dv: np.ndarray
    next_open: Gaps
    next_close: Gaps
    prev_close: Gaps

    @staticmethod
    def build(sid: np.ndarray, t: np.ndarray, o: np.ndarray, c: np.ndarray, adj: np.ndarray,
              dv: np.ndarray) -> 'Bars':
        key = np.asarray(sid, np.int64) * STEP + np.asarray(t, np.int64)
        order = np.argsort(key, kind='stable')
        return Bars.of_sorted(key[order], *(np.array(x, float)[order] for x in (o, c, adj, dv)))

    @staticmethod
    def of_sorted(key: np.ndarray, o: np.ndarray, c: np.ndarray, adj: np.ndarray, dv: np.ndarray) -> 'Bars':
        """Takes the arrays over (prices that are not positive become nan in place)."""
        if np.any(key[1:] <= key[:-1]):
            raise ValueError('two bars for one security and day')
        if not np.all(adj > 0):
            raise ValueError('missing or non-positive split factor')
        for x in (o, c):
            x[~(x > 0)] = np.nan
        dv[~np.isfinite(dv)] = 0.0
        return Bars(key, o, c, adj, dv, _gaps(o, key, 1), _gaps(c, key, 1), _gaps(c, key, -1))

    def _find(self, sid: np.ndarray, t: np.ndarray, side: str) -> np.ndarray:
        return np.searchsorted(self.key, np.asarray(sid, np.int64) * STEP + np.asarray(t, np.int64), side)

    def _same(self, i: np.ndarray, sid: np.ndarray) -> np.ndarray:
        ok = (i >= 0) & (i < len(self.key))
        return ok & (self.key[np.where(ok, i, 0)] // STEP == sid)

    def at(self, sid: np.ndarray, t: np.ndarray) -> np.ndarray:
        """Row of that very day, or -1."""
        i = self._find(sid, t, 'left')
        ok = i < len(self.key)
        return np.where(ok & (self.key[np.where(ok, i, 0)] == np.asarray(sid, np.int64) * STEP + t), i, -1)

    def first_from(self, sid: np.ndarray, t: np.ndarray, at_close: bool = False) -> np.ndarray:
        """Row of the first valid price on or after a session, or -1."""
        i = self._find(sid, t, 'left')
        ok = self._same(i, sid)
        return np.where(ok, (self.next_close if at_close else self.next_open).follow(np.where(ok, i, 0)), -1)

    def last_to(self, sid: np.ndarray, t: np.ndarray) -> np.ndarray:
        """Row of the last valid closing price on or before a session, or -1."""
        i = self._find(sid, t, 'right') - 1
        ok = self._same(i, sid)
        return np.where(ok, self.prev_close.follow(np.where(ok, i, 0)), -1)

    def session(self, row: np.ndarray) -> np.ndarray:
        return self.key[row] % STEP

    def liquidity(self, sid: np.ndarray, t: np.ndarray,
                  chunk: int = 100_000) -> tuple[np.ndarray, np.ndarray]:
        """Median dollar volume of the last 60 sessions (a day without a trade is 0) and days traded."""
        med, cnt = np.zeros(len(sid)), np.zeros(len(sid), np.int64)
        for a in range(0, len(sid), chunk):
            s, u = sid[a:a + chunk], t[a:a + chunk]
            lo, hi = self._find(s, np.maximum(u - WINDOW + 1, 0), 'left'), self._find(s, u, 'right')
            rows = lo[:, None] + np.arange(WINDOW)
            inside = rows < hi[:, None]
            v = np.sort(np.where(inside, self.dv[np.where(inside, rows, 0)], 0.0), axis=1)
            med[a:a + chunk] = (v[:, WINDOW // 2 - 1] + v[:, WINDOW // 2]) / 2
            cnt[a:a + chunk] = np.count_nonzero(v > 0, axis=1)
        return med, cnt


def _gaps(price: np.ndarray, key: np.ndarray, way: int) -> Gaps:
    """way = 1: the next valid row, -1: the one before."""
    bad = np.flatnonzero(np.isnan(price))
    if not len(bad):
        return Gaps(bad, bad)
    run = np.flatnonzero(np.r_[True, np.diff(bad) != 1])           # first of each run of rows without a price
    last = np.r_[run[1:], len(bad)] - 1
    edge = bad[last] + 1 if way == 1 else bad[run] - 1
    to = np.repeat(edge, last - run + 1)
    inside = (to >= 0) & (to < len(key))
    same = inside & (key[np.where(inside, to, 0)] // STEP == key[bad] // STEP)
    return Gaps(bad, np.where(same, to, -1))
