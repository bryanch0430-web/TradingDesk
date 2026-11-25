"""Pocket Pivot single-step signal (PATTERNS_SPEC.md v0.5 section 6.2), on bars adjusted as of t."""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable, Sequence

from patterns_core import sessions
from patterns_core.bars import Bar
from patterns_core.numeric import in_context, q_price

LOOKBACK_BARS = 10  # section 9.2: Pocket Pivot look-back


@in_context
def is_signal(bars: Sequence[Bar]) -> bool | None:
    """Items 2 and 3 (item 1, universe and tt, is checked by the engine).
    INTERPRETATION: the first of the 10 look-back bars needs its own previous close to decide whether it
    is a down day, so 12 bars are required; with fewer the answer is None (no signal)."""
    if len(bars) < LOOKBACK_BARS + 2:
        return None
    closes = [q_price(b.close) for b in bars]
    if not closes[-1] > closes[-2]:
        return False
    volume_t = bars[-1].volume
    n = len(bars)
    for j in range(n - 1 - LOOKBACK_BARS, n - 1):
        if closes[j] < closes[j - 1] and not volume_t > bars[j].volume:
            return False
    return True


def recent_signal(
    previous_signal_dates: Iterable[dt.date], t: dt.date, start: dt.date, horizon: int
) -> bool | None:
    """Another signal in the previous ``horizon`` trading days; None during the first ``horizon``
    trading days after ``start`` (go-live, or the replay's first day), when the record is incomplete."""
    ti = sessions.index(t)
    if ti - sessions.index(start) < horizon:
        return None
    return any(ti - horizon <= sessions.index(d) < ti for d in previous_signal_dates)
