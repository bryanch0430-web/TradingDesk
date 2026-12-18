"""Phase 4 item 5 pure core: a freshness tag for market data (no I/O, no clock, nothing imports this yet).

Order, best to worst (`combine` returns the worst; UNKNOWN is worst so a missing tag can never look live):
    LIVE < FROZEN < DELAYED < HISTORICAL < UNKNOWN

IB `marketDataType` mapping: 1 LIVE, 2 FROZEN, 3 DELAYED, 4 DELAYED (delayed-frozen is still a delayed feed; it is
folded into DELAYED rather than getting its own state). Only an exact `int` is accepted: None, NaN, bool, float,
str and anything else is UNKNOWN.

Callers MUST pass the raw attribute with a default of None, i.e. `getattr(ticker, "marketDataType", None)`: ib_async's
class default for `Ticker.marketDataType` is 1, so reading it through a default of 1 would make a missing value look LIVE.

The mapper is total: it never raises, whatever object it is given.
"""

from __future__ import annotations

from enum import Enum


class Freshness(str, Enum):
    LIVE = "LIVE"
    FROZEN = "FROZEN"
    DELAYED = "DELAYED"
    HISTORICAL = "HISTORICAL"
    UNKNOWN = "UNKNOWN"


_SEVERITY: dict[Freshness, int] = {
    Freshness.LIVE: 0,
    Freshness.FROZEN: 1,
    Freshness.DELAYED: 2,
    Freshness.HISTORICAL: 3,
    Freshness.UNKNOWN: 4,
}

_IB_TYPES: dict[int, Freshness] = {
    1: Freshness.LIVE,
    2: Freshness.FROZEN,
    3: Freshness.DELAYED,
    4: Freshness.DELAYED,
}


def from_ib_market_data_type(value: object) -> Freshness:
    """Map an IB `Ticker.marketDataType` to a Freshness. Total: any odd value is UNKNOWN."""
    try:
        if type(value) is not int:  # excludes bool, float, str, int subclasses
            return Freshness.UNKNOWN
        return _IB_TYPES.get(value, Freshness.UNKNOWN)
    except Exception:  # defensive: must never raise inside a quote fetch
        return Freshness.UNKNOWN


def is_live_for_buy(f: object) -> bool:
    """True only for LIVE."""
    return f is Freshness.LIVE


def combine(*fs: Freshness) -> Freshness:
    """Worst of the arguments (UNKNOWN worst). No arguments or a non-Freshness argument gives UNKNOWN."""
    if not fs:
        return Freshness.UNKNOWN
    worst = Freshness.LIVE
    for f in fs:
        if not isinstance(f, Freshness):
            return Freshness.UNKNOWN
        if _SEVERITY[f] > _SEVERITY[worst]:
            worst = f
    return worst
