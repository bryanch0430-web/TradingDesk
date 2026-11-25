"""Daily bars, splits and the as-of-t view (PATTERNS_SPEC.md v0.4 sections 2 and 3.3).

A "根" (bar) is a trading day on which the stock has a bar; days without a bar simply do not appear.
``adjust_as_of(bars, splits, t)`` returns the bars dated <= t, adjusted only for splits whose execution
date is <= t. Bars dated before a split's execution date have prices divided by
``split_to / split_from`` and volume multiplied by it. Nothing is quantized here.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

from patterns_core.numeric import in_context

WINDOW_BARS = 252  # PATTERNS_SPEC.md section 9.2: calculation window and warm-up


@dataclass(frozen=True)
class Bar:
    date: dt.date
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal


@dataclass(frozen=True)
class Split:
    execution_date: dt.date
    split_from: Decimal
    split_to: Decimal

    @property
    def ratio(self) -> Decimal:
        return self.split_to / self.split_from


def _check_sorted(bars: Sequence[Bar]) -> None:
    for a, b in zip(bars, bars[1:], strict=False):
        if not a.date < b.date:
            raise ValueError(f"bars must be strictly increasing by date ({a.date} then {b.date})")


@in_context
def adjust_as_of(bars: Sequence[Bar], splits: Sequence[Split], t: dt.date) -> list[Bar]:
    _check_sorted(bars)
    known = [s for s in splits if s.execution_date <= t]
    out: list[Bar] = []
    for bar in bars:
        if bar.date > t:
            break
        factor = Decimal(1)
        for s in known:
            if bar.date < s.execution_date:
                factor *= s.ratio
        if factor == 1:
            out.append(bar)
        else:
            out.append(
                Bar(
                    date=bar.date,
                    open=bar.open / factor,
                    high=bar.high / factor,
                    low=bar.low / factor,
                    close=bar.close / factor,
                    volume=bar.volume * factor,
                )
            )
    return out


def window(bars: Sequence[Bar], t: dt.date, n: int = WINDOW_BARS) -> list[Bar]:
    """The last ``n`` bars dated <= t (fewer if the history is shorter)."""
    upto = [b for b in bars if b.date <= t]
    return upto[-n:]
