"""Hand-made bars for tests. No real market data is used anywhere in the patterns tests."""

from __future__ import annotations

import datetime as dt
from collections.abc import Sequence
from decimal import Decimal as D

from patterns_core.bars import Bar

START = dt.date(2024, 1, 1)


def day(i: int) -> dt.date:
    return START + dt.timedelta(days=i)


def make_bar(i: int, o, h, low, c, v=1000) -> Bar:
    return Bar(day(i), D(str(o)), D(str(h)), D(str(low)), D(str(c)), D(str(v)))


def flat_bars(closes: Sequence, spread="1", volumes: Sequence | None = None) -> list[Bar]:
    """open = close, high = close + spread, low = close - spread."""
    s = D(spread)
    vols = volumes if volumes is not None else [1000] * len(closes)
    return [
        Bar(day(i), D(str(c)), D(str(c)) + s, D(str(c)) - s, D(str(c)), D(str(v)))
        for i, (c, v) in enumerate(zip(closes, vols, strict=True))
    ]


def lcg_bars(n: int, seed: int = 20261125) -> list[Bar]:
    """Deterministic walk with a slight upward drift; prices in cents, volumes divisible by 3."""
    x = seed
    close = D("50.00")
    out: list[Bar] = []
    for i in range(n):
        x = (1103515245 * x + 12345) % 2**31
        prev = close
        close = max(D("5.00"), prev + D(x % 41 - 18) / 100)
        o = max(D("5.00"), prev + D((x >> 8) % 11 - 5) / 100)
        high = max(o, close) + D((x >> 12) % 30) / 100
        low = min(o, close) - D((x >> 16) % 30) / 100
        volume = D(3 * (100000 + (x >> 4) % 50000))
        out.append(Bar(day(i), o, high, low, close, volume))
    return out


# --- step 4: bars on real XNYS trading days ----------------------------------------------------------

from patterns_core import sessions  # noqa: E402

CENT = D("0.01")
TAPE_START = dt.date(2025, 1, 2)


def _c(x) -> D:
    return D(str(x)).quantize(CENT)


class Tape:
    """Bars on consecutive XNYS trading days; ``skip`` leaves trading days without a bar."""

    def __init__(self, start: dt.date = TAPE_START):
        self.i = sessions.index(start)
        self.bars: list[Bar] = []

    @property
    def next_day(self) -> dt.date:
        return sessions.at(self.i)

    @property
    def last_day(self) -> dt.date:
        return sessions.at(self.i - 1)

    def add(self, o, h, low, c, v=2_000_000) -> dt.date:
        day_ = sessions.at(self.i)
        self.bars.append(Bar(day_, _c(o), _c(h), _c(low), _c(c), D(str(v))))
        self.i += 1
        return day_

    def skip(self, n: int = 1) -> list[dt.date]:
        days = [sessions.at(self.i + k) for k in range(n)]
        self.i += n
        return days

    def uptrend(self, n: int = 260, end_close="100", rate="1.007", v=2_000_000) -> dt.date:
        """Exponential rise ending at end_close; 25-bar windows are deeper than 15%, so no Flat Base."""
        end, r = D(end_close), D(rate)
        closes = [_c(end / r ** (n - 1 - k)) for k in range(n)]
        prev = closes[0]
        for c in closes:
            self.add(prev, _c(c * D("1.003")), _c(c * D("0.997")), c, v)
            prev = c
        return self.last_day

    def flat(self, n: int, o="99", h="101", low="95", c="99", v=2_000_000) -> list[dt.date]:
        return [self.add(o, h, low, c, v) for _ in range(n)]

    def pivot_base(
        self, after: int = 24, pivot_high="101", h="100.5", low="95", c="99", v=2_000_000
    ) -> dt.date:
        """v0.9/v0.10 Flat Base shape: one pivot bar (high ``pivot_high``) and ``after`` lower-high bars.
        With the default 24 the window [p, t] reaches base_min_bars = 25 on the last bar added."""
        self.add("99", pivot_high, "96", "99", v)
        self.flat(after, o="99", h=h, low=low, c=c, v=v)
        return self.last_day
