"""Flat price store: one sorted key (security, session) and binary search. No date-by-security matrix."""
from dataclasses import dataclass

import numpy as np

from .config import WINDOW

STEP = 8192                # more than the number of sessions


@dataclass(frozen=True)
class Bars:
    key: np.ndarray        # sid * STEP + session, strictly increasing
    open: np.ndarray       # unadjusted, nan if there was no valid opening price
    close: np.ndarray
    adj: np.ndarray        # shares today per share at the start
    dv: np.ndarray
    next_open: np.ndarray  # row of the first valid opening price from here on, same security, else -1
    next_close: np.ndarray
    prev_close: np.ndarray

    @staticmethod
    def build(sid: np.ndarray, t: np.ndarray, o: np.ndarray, c: np.ndarray, adj: np.ndarray,
              dv: np.ndarray) -> 'Bars':
        key = np.asarray(sid, np.int64) * STEP + np.asarray(t, np.int64)
        if np.any(key[1:] <= key[:-1]):
            order = np.argsort(key, kind='stable')
            key, o, c, adj, dv = key[order], o[order], c[order], adj[order], dv[order]
            if np.any(key[1:] == key[:-1]):
                raise ValueError('two bars for one security and day')
        if not np.all(adj > 0):
            raise ValueError('missing or non-positive split factor')
        o, c = (np.where(x > 0, x, np.nan) for x in (o, c))
        who = key // STEP
        return Bars(key, o, c, adj, np.nan_to_num(dv), _next(np.isfinite(o), who), _next(np.isfinite(c), who),
                    _prev(np.isfinite(c), who))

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
        return np.where(ok, (self.next_close if at_close else self.next_open)[np.where(ok, i, 0)], -1)

    def last_to(self, sid: np.ndarray, t: np.ndarray) -> np.ndarray:
        """Row of the last valid closing price on or before a session, or -1."""
        i = self._find(sid, t, 'right') - 1
        ok = self._same(i, sid)
        return np.where(ok, self.prev_close[np.where(ok, i, 0)], -1)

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
            cnt[a:a + chunk] = hi - lo
        return med, cnt


def _next(ok: np.ndarray, who: np.ndarray) -> np.ndarray:
    n = len(ok)
    r = np.minimum.accumulate(np.where(ok, np.arange(n), n)[::-1])[::-1]
    inside = r < n
    return np.where(inside & (who[np.where(inside, r, 0)] == who), r, -1).astype(np.int32)


def _prev(ok: np.ndarray, who: np.ndarray) -> np.ndarray:
    r = np.maximum.accumulate(np.where(ok, np.arange(len(ok)), -1))
    inside = r >= 0
    return np.where(inside & (who[np.where(inside, r, 0)] == who), r, -1).astype(np.int32)
