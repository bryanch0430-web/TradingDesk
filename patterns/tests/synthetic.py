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
