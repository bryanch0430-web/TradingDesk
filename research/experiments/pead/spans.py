"""Stretches of sessions per company, and the question whether one of them is touched."""

from dataclasses import dataclass

import numpy as np
from numpy.typing import ArrayLike, NDArray

Ints = NDArray[np.int64]
WIDE, SHIFT = 1_000_000, 10_000  # one company takes WIDE numbers; sessions may be negative down to -SHIFT


@dataclass(frozen=True, eq=False)
class Spans:
    """Stretches (start, stop]: from the close of `start` to some moment of session `stop`."""

    ciks: Ints
    starts: Ints
    stops: Ints

    @classmethod
    def of(cls, cik: ArrayLike, start: ArrayLike, stop: ArrayLike) -> "Spans":
        start, stop = np.asarray(start, np.int64), np.asarray(stop, np.int64)
        if not (start < stop).all():
            raise ValueError("a stretch must end after its start")
        ciks, code = np.unique(np.asarray(cik, np.int64), return_inverse=True)
        return cls(ciks, np.sort(code * WIDE + SHIFT + start), np.sort(code * WIDE + SHIFT + stop))

    def touched(self, cik: ArrayLike, start: ArrayLike, stop: ArrayLike) -> NDArray[np.bool_]:
        """True where (start, stop] shares time with a stretch of the same company."""
        cik = np.asarray(cik, np.int64)
        if len(self.ciks) == 0:
            return np.zeros(cik.shape, bool)
        code = np.minimum(np.searchsorted(self.ciks, cik), len(self.ciks) - 1)
        zero = code * WIDE + SHIFT
        begun = np.searchsorted(self.starts, zero + stop, side="left")  # stretches with start < our stop
        over = np.searchsorted(
            self.stops, zero + start, side="right"
        )  # of these, those with stop <= our start
        return (self.ciks[code] == cik) & (begun > over)
