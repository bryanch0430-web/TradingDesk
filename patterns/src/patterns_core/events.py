"""Event record, identifiers and the forward (late) test (PATTERNS_SPEC.md v0.5 section 8).

Step 4 keeps events in memory only. Writing the log file, the hash chain (``prev_hash``) and the
manifests is step 6, so ``prev_hash`` stays ``None`` here.
"""

from __future__ import annotations

import datetime as dt
import hashlib
from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum

from patterns_core import sessions


class Pattern(StrEnum):
    FLAT_BASE = "FLAT_BASE"
    POCKET_PIVOT = "POCKET_PIVOT"


class EventType(StrEnum):
    CREATED = "CREATED"
    STAGE_CHANGE = "STAGE_CHANGE"
    PIVOT_UPDATED = "PIVOT_UPDATED"
    BREAKOUT = "BREAKOUT"
    SIGNAL = "SIGNAL"
    ENTRY_REF_RECORDED = "ENTRY_REF_RECORDED"
    TP_REACHED = "TP_REACHED"
    SPLIT_RESCALE = "SPLIT_RESCALE"
    TERMINAL = "TERMINAL"


class Stage(StrEnum):
    FORMING = "FORMING"
    NEAR_PIVOT = "NEAR_PIVOT"
    BREAKOUT = "BREAKOUT"
    SIGNAL = "SIGNAL"
    TRACKING = "TRACKING"
    INVALIDATED = "INVALIDATED"
    EXPIRED = "EXPIRED"
    NO_ENTRY = "NO_ENTRY"
    FAILED = "FAILED"
    HORIZON_END = "HORIZON_END"
    DATA_ENDED = "DATA_ENDED"


TERMINAL_STAGES = frozenset(
    {Stage.INVALIDATED, Stage.EXPIRED, Stage.NO_ENTRY, Stage.FAILED, Stage.HORIZON_END, Stage.DATA_ENDED}
)


class TerminalReason(StrEnum):
    BASE_LOW_BROKEN = "BASE_LOW_BROKEN"
    DEPTH_EXCEEDED = "DEPTH_EXCEEDED"
    MAX_AGE = "MAX_AGE"
    GAP_BELOW_STOP = "GAP_BELOW_STOP"
    STOP_GAP = "STOP_GAP"
    STOP_HIT = "STOP_HIT"
    HORIZON = "HORIZON"
    NO_ENTRY_BAR = "NO_ENTRY_BAR"
    MISSING_BARS = "MISSING_BARS"
    IDENTITY_CHANGED = "IDENTITY_CHANGED"


RAW_FEATURE_KEYS = (
    "base_bars",
    "base_depth_pct",
    "distance_to_pivot_pct",
    "vol_ratio",
    "vol_confirmed",
    "vol_dryup",
    "tt",
    "nr7",
    "squeeze_on",
    "squeeze_bars",
    "atr14",
    "adv50_usd",
    "early_close",
    "in_flat_base",
    "recent_signal",
    "pivot_age_bars",
    "atr_pct",
    "tight_range",
)


def flat_base_candidate_id(symbol_key: str, window_start: dt.date, created: dt.date) -> str:
    return f"{symbol_key}|{Pattern.FLAT_BASE}|{window_start.isoformat()}|{created.isoformat()}"


def pocket_pivot_candidate_id(symbol_key: str, signal_date: dt.date) -> str:
    return f"{symbol_key}|{Pattern.POCKET_PIVOT}|{signal_date.isoformat()}"


def make_event_id(candidate_id: str, event_type: EventType, bar_date: dt.date, detail: str) -> str:
    text = f"{candidate_id}|{event_type}|{bar_date.isoformat()}|{detail}"
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def forward_cutoff_utc(bar_date: dt.date) -> dt.datetime:
    """09:30 New York time on the trading day after bar_date, in UTC."""
    nxt = sessions.next_session(bar_date)
    return dt.datetime.combine(nxt, dt.time(9, 30), tzinfo=sessions.NY).astimezone(dt.UTC)


def is_late(written_at: dt.datetime, bar_date: dt.date) -> bool:
    """Forward only if written strictly before the cutoff (section 8: 「早於 … 09:30 才算前瞻」)."""
    if written_at.tzinfo is None:
        raise ValueError("written_at must be timezone-aware (UTC)")
    return written_at.astimezone(dt.UTC) >= forward_cutoff_utc(bar_date)


@dataclass(frozen=True, kw_only=True)
class Event:
    # identity
    event_id: str
    candidate_id: str
    symbol_key: str
    symbol: str
    pattern: Pattern
    event_type: EventType
    detail: str
    stage: Stage
    terminal_reason: TerminalReason | None = None
    preexisting: bool
    # time
    bar_date: dt.date
    written_at: dt.datetime
    late: bool
    # prices
    window_start: dt.date | None = None  # Flat Base window start (section 8, v0.6)
    pivot_price: Decimal | None = None
    base_high: Decimal | None = None
    base_low: Decimal | None = None
    stop_loss: Decimal | None = None
    r1: Decimal | None = None  # R1 of section 6.3, from ENTRY_REF_RECORDED, rescaled on splits (v0.6)
    risk_pct_planned: Decimal | None = None
    entry_ref: Decimal | None = None
    risk_pct_actual: Decimal | None = None
    tp1: Decimal | None = None
    tp2: Decimal | None = None
    ema10: Decimal | None = None
    ema21: Decimal | None = None
    # results
    tp_level: int | None = None
    tp1_reached: bool | None = None
    tp2_reached: bool | None = None
    bars_to_tp1: int | None = None
    bars_to_tp2: int | None = None
    exit_price: Decimal | None = None
    realized_r: Decimal | None = None
    sessions_held: int | None = None
    same_bar_ambiguous: bool | None = None
    # split
    split_from: Decimal | None = None
    split_to: Decimal | None = None
    # features (keys: RAW_FEATURE_KEYS)
    raw_features: dict = field(default_factory=dict)
    # versions
    definition_version: str
    universe_version: str
    ops_version: str
    code_version: str
    raw_file_sha256: str | None = None
    prev_hash: str | None = None  # step 6 fills this when the log file is written


DETECTION_TYPES = frozenset(
    {EventType.CREATED, EventType.STAGE_CHANGE, EventType.PIVOT_UPDATED, EventType.BREAKOUT, EventType.SIGNAL}
)


def detection_events(events: list[Event]) -> list[Event]:
    """Events up to and including BREAKOUT / SIGNAL (section 11 item 6): everything a candidate emits
    before its trigger, plus the trigger itself. Tracking events are dropped."""
    triggered: set[str] = set()
    out: list[Event] = []
    for e in events:
        if e.candidate_id in triggered:
            continue
        out.append(e)
        if e.event_type in (EventType.BREAKOUT, EventType.SIGNAL):
            triggered.add(e.candidate_id)
    return out
