"""Flat Base state machine (PATTERNS_SPEC.md v0.5 section 6.1).

All inputs are bars adjusted as of t (the last bar is t) and every comparison uses quantized values.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

from patterns_core import sessions
from patterns_core.actions import Action
from patterns_core.bars import Bar
from patterns_core.definitions import Definitions
from patterns_core.events import EventType, Stage, TerminalReason
from patterns_core.numeric import in_context, q_price, q_ratio
from patterns_core.state import Candidate


@dataclass(frozen=True)
class BaseWindow:
    start: dt.date
    length: int
    base_high: Decimal
    base_low: Decimal
    depth: Decimal


@in_context
def depth(base_high: Decimal, base_low: Decimal) -> Decimal:
    return q_ratio((base_high - base_low) / base_high)


@in_context
def find_base(bars: Sequence[Bar], defs: Definitions, start_after: dt.date | None) -> BaseWindow | None:
    """Longest L from base_max_bars down to base_min_bars whose window [t-L+1, t] has depth <= max and,
    when ``start_after`` is given, starts strictly after it (the re-creation restrictions)."""
    for length in range(defs.base_max_bars, defs.base_min_bars - 1, -1):
        if length > len(bars):
            continue
        w = bars[-length:]
        if start_after is not None and w[0].date <= start_after:
            continue
        high = q_price(max(b.high for b in w))
        low = q_price(min(b.low for b in w))
        d = depth(high, low)
        if d <= defs.max_base_depth_pct:
            return BaseWindow(w[0].date, length, high, low, d)
    return None


def creation_limits(previous: Candidate | None) -> tuple[dt.date | None, dt.date | None]:
    """Section 6.1 creation item 2, for the stock's previous Flat Base candidate.
    Returns (window must start after, creation must be after)."""
    if previous is None:
        return None, None
    if previous.trigger_date is not None:  # broke out (whatever happened in tracking afterwards)
        return previous.trigger_date, None
    if previous.stage == Stage.INVALIDATED:
        return previous.terminal_date, None
    if previous.stage == Stage.EXPIRED:
        return None, previous.terminal_date
    # INTERPRETATION: the spec lists no restriction after DATA_ENDED; only "not on the same day".
    return None, previous.terminal_date


@in_context
def display_stop(bars: Sequence[Bar], defs: Definitions) -> Decimal:
    """Lowest low of the last stop_lookback_bars bars up to and including t (sections 6.3 and 7)."""
    return q_price(min(b.low for b in bars[-defs.stop_lookback_bars :]))


@in_context
def stage_for(close: Decimal, pivot: Decimal, defs: Definitions) -> Stage:
    near = q_price(pivot * (1 - defs.near_pivot_pct))
    return Stage.NEAR_PIVOT if q_price(close) >= near else Stage.FORMING


def expiry_due(c: Candidate, t: dt.date, defs: Definitions) -> bool:
    """Item 4 with 到期順延: base_max_bars trading days have passed since creation (calendar count), so
    the first bar day from created + base_max_bars + 1 onwards expires the candidate."""
    return sessions.index(t) >= sessions.index(c.created) + defs.base_max_bars + 1


@in_context
def update(c: Candidate, bars: Sequence[Bar], t: dt.date, defs: Definitions) -> list[Action]:
    """Daily update on a day after the creation day that has a bar (items 1-5, in order)."""
    bar = bars[-1]
    close, high, low = q_price(bar.close), q_price(bar.high), q_price(bar.low)
    pivot = c.base_high  # base_high as of t-1
    if close > pivot:  # item 1 wins even if the same bar also breaks base_low
        return [
            Action(
                EventType.BREAKOUT,
                Stage.BREAKOUT,
                fields={
                    "pivot_price": pivot,
                    "base_high": c.base_high,
                    "stop_loss": display_stop(bars, defs),
                },
            )
        ]
    if low < c.base_low:  # item 2
        return [Action(EventType.TERMINAL, Stage.INVALIDATED, terminal_reason=TerminalReason.BASE_LOW_BROKEN)]
    out: list[Action] = []
    base_high = c.base_high
    if high > base_high:  # item 3
        base_high = high
        out.append(
            Action(
                EventType.PIVOT_UPDATED, c.stage, fields={"base_high": base_high, "pivot_price": base_high}
            )
        )
        if depth(base_high, c.base_low) > defs.max_base_depth_pct:
            out.append(
                Action(EventType.TERMINAL, Stage.INVALIDATED, terminal_reason=TerminalReason.DEPTH_EXCEEDED)
            )
            return out
    if expiry_due(c, t, defs):  # item 4 (item 1 did not fire)
        out.append(Action(EventType.TERMINAL, Stage.EXPIRED, terminal_reason=TerminalReason.MAX_AGE))
        return out
    new_stage = stage_for(close, base_high, defs)  # item 5, with the updated base_high
    if new_stage != c.stage:
        out.append(Action(EventType.STAGE_CHANGE, new_stage, detail=str(new_stage)))
    return out
