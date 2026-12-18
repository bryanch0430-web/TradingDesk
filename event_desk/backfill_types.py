"""Shared value types for the downtime exit backfill (paper/testing mode only)."""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal


@dataclass(frozen=True)
class PositionState:
    symbol: str
    qty: Decimal
    avg_cost: Decimal
    side: str
    entry_order_ref: str
    entry_research_id: str
    entry_utc: dt.datetime
    stop_pct: float
    holding_days: int
    peak: Decimal | None  # None means "derive from bars"
    # accepted plan update (exits.effective_plan as of the gap start): TIME_STOP / EOD_EXIT count from this New York
    # date (day 1) instead of the entry date. None: the entry plan, exactly as before plan updates existed.
    time_anchor: dt.date | None = None
    plan_update: dict | None = field(default=None, compare=False)  # exits.plan_update_summary, for the exit plan view


@dataclass(frozen=True)
class OutageState:
    outage_id: str
    gap_start: dt.datetime
    gap_end: dt.datetime
    basis: str
    snapshot: dict
    positions: tuple[PositionState, ...]
    # (symbol, reason, ny_date) -> live event received_utc
    spent: dict[tuple[str, str, str], dt.datetime] = field(default_factory=dict)
    # symbol -> time of the first real fill inside the gap (simulate only before it)
    stop_at: dict[str, dt.datetime] = field(default_factory=dict)
    # symbol -> status for a symbol not simulated at all (REAL_SELL_WORKING, REAL_POSITION_CHANGED)
    skipped: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Bar:
    start: dt.datetime
    o: Decimal
    h: Decimal
    l: Decimal  # noqa: E741
    c: Decimal
    source: str  # 5m unless stated


@dataclass(frozen=True)
class Trigger:
    symbol: str
    reason: str
    ny_date: str
    trigger_utc: dt.datetime
    mark_price: Decimal
    peak: Decimal | None
    detail: str


@dataclass(frozen=True)
class SimFill:
    fill_utc: dt.datetime
    price: Decimal
    basis: str  # next_5m_open | last_bar_close | next_session_open


# Source of the quote a backfill research run's get_quote tool returns (last closed bar's close, not delayed).
BACKFILL_QUOTE_SOURCE = "backfill_bar"


@dataclass(frozen=True)
class BackfillContext:
    """What a replay research run needs to ask the question the live desk would have asked at an exit trigger.

    exit_plans: symbol -> the exits.position_plan-shaped dict as of the trigger (merged into the preload like live).
    quote_fn: symbol -> a market_data.Quote with source BACKFILL_QUOTE_SOURCE, not delayed, built from the last 5m bar
    of the trigger's session that had closed by the trigger: bid = ask = last = its close, quote_utc = the bar END
    (start + 5 min) <= the trigger; None when no bar of that session had closed (backfill.bar_quote).
    Anything else (None, another type or source, a later time, an exception) gives the plain replay "unavailable" quote.
    """

    exit_plans: dict[str, dict]
    quote_fn: Callable[[str], object | None]
