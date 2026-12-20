"""Position exit incidents (Phase 3, section A), as pure functions.

One incident per (symbol, position epoch) collects every exit reason that fired (STOP_LOSS, TRAILING_STOP,
TAKE_PROFIT, TIME_STOP, EOD_EXIT) and tracks what happened to it.  Nothing here touches the database, the broker,
the clock or the network: the caller passes ``now_utc`` and a plain ``facts`` dict, and stores the incident dict
that :func:`apply_event` returns.

* :func:`apply_event` is the only way an incident's state changes.  Illegal transitions are refused (state and
  counters unchanged) and logged, in the style of event_desk/order_state.py.
* :func:`drive_decision` decides, on each monitor poll, whether the monitor enqueues a POSITION_EXIT event.

Driving rules (ground rule: an exit is never later, smaller or refused compared with cee5a6b):

1. A reason that is true now and is not yet recorded for the current NY date -> ENQUEUE_NEW_REASON at once, before
   every other check (kill switch, lease, snapshot, active sell, pending event, daily cap, interval, escalation and
   missing or garbage facts never suppress it).  This is exactly when cee5a6b enqueues (once per symbol / reason /
   NY date).  A RESOLVED incident is "no open incident" but its per-date reasons still dedupe.
2. Otherwise a re-drive (retry, an addition over cee5a6b) only when every bound holds; see :func:`drive_decision`.
3. Rule 1 is subject only to its own once-per-reason-per-NY-date cap.

Invariants (asserted by event_desk/tests/test_exit_incident.py): RESOLVED is absorbing; ESCALATED only goes to
RESOLVED or stays; a disconnected or stale snapshot never resolves; re-drives never exceed the daily cap and never
happen while a desk SELL is active, the broker lists an open SELL or an exit event is pending.

No LLM tool and no API write path may call these functions with anything but the LLM's normal SELL / HOLD outcome.
"""

from __future__ import annotations

import copy
import datetime as dt
import logging
import math
from dataclasses import dataclass, field

log = logging.getLogger(__name__)

# --- states ---------------------------------------------------------------------------------

TRIGGERED = "TRIGGERED"
UNDER_REVIEW = "UNDER_REVIEW"
ORDER_WORKING = "ORDER_WORKING"
PARTIALLY_FILLED = "PARTIALLY_FILLED"
HOLD_REASSESS = "HOLD_REASSESS"
ESCALATED = "ESCALATED"
RESOLVED = "RESOLVED"

OPEN_STATES = frozenset({TRIGGERED, UNDER_REVIEW, ORDER_WORKING, PARTIALLY_FILLED, HOLD_REASSESS, ESCALATED})
ALL_STATES = OPEN_STATES | {RESOLVED}
# States in which an incident may be re-driven (when its timers allow) or resolved as CONDITION_CLEARED.
DUE_CAPABLE_STATES = frozenset({TRIGGERED, HOLD_REASSESS, ESCALATED})

POSITION_CLOSED = "POSITION_CLOSED"
CONDITION_CLEARED = "CONDITION_CLEARED"
RESOLUTIONS = frozenset({POSITION_CLOSED, CONDITION_CLEARED})

# --- exit reasons ------------------------------------------------------------------------------

STOP_LOSS = "STOP_LOSS"
TRAILING_STOP = "TRAILING_STOP"
TAKE_PROFIT = "TAKE_PROFIT"
TIME_STOP = "TIME_STOP"
EOD_EXIT = "EOD_EXIT"
PRICE_REASONS = frozenset({STOP_LOSS, TRAILING_STOP, TAKE_PROFIT})
TIME_REASONS = frozenset({TIME_STOP, EOD_EXIT})
KNOWN_REASONS = PRICE_REASONS | TIME_REASONS

# --- events ---------------------------------------------------------------------------------------

EV_DRIVE_RECORDED = "DRIVE_RECORDED"  # the monitor enqueued a POSITION_EXIT event for this incident
EV_CLAIMED = "CLAIMED"  # the worker claimed the POSITION_EXIT event
EV_SELL_ORDER_CREATED = "SELL_ORDER_CREATED"  # research produced a SELL order row
EV_PARTIAL_FILL = "PARTIAL_FILL"  # a desk SELL filled partly; shares_held is what is still held
EV_RESEARCH_HOLD = "RESEARCH_HOLD"  # the LLM decided HOLD
EV_ATTEMPT_FAILED = "ATTEMPT_FAILED"  # research not OK, or risk rejected the SELL (cause says which)
EV_ORDER_ENDED = "ORDER_ENDED"  # the desk SELL ended (order_status) with shares_held still held
EV_ORPHAN_RECOVERED = "ORPHAN_RECOVERED"  # restart recovery failed a POSITION_EXIT event orphaned in PROCESSING
EV_POSITION_CLOSED = "POSITION_CLOSED"  # a holdings snapshot shows broker STK quantity <= 0
EV_CONDITION_CLEARED = "CONDITION_CLEARED"  # due for a re-drive, but no reason is true and nothing is in flight
EV_ESCALATE_CHECK = "ESCALATE_CHECK"  # age / attempts / holds check

EVENT_KINDS = frozenset(
    {
        EV_DRIVE_RECORDED,
        EV_CLAIMED,
        EV_SELL_ORDER_CREATED,
        EV_PARTIAL_FILL,
        EV_RESEARCH_HOLD,
        EV_ATTEMPT_FAILED,
        EV_ORDER_ENDED,
        EV_ORPHAN_RECOVERED,
        EV_POSITION_CLOSED,
        EV_CONDITION_CLEARED,
        EV_ESCALATE_CHECK,
    }
)

# Causes of a failed attempt that are NOT the exit's fault and therefore do not count as an attempt.
CAUSE_KILL_SWITCH = "KILL_SWITCH"
CAUSE_DRAWDOWN_HALT = "DRAWDOWN_HALT"
CAUSE_DISCONNECTED = "DISCONNECTED"
CAUSE_NO_LEASE = "NO_LEASE"
NON_COUNTING_CAUSES = frozenset({CAUSE_KILL_SWITCH, CAUSE_DRAWDOWN_HALT, CAUSE_DISCONNECTED, CAUSE_NO_LEASE})
CAUSE_RESEARCH_FAILED = "RESEARCH_FAILED"
CAUSE_RISK_REJECTED = "RISK_REJECTED"
CAUSE_ORDER_ENDED = "ORDER_ENDED"

# Desk order statuses an EV_ORDER_ENDED may carry.
ORDER_FAILED_STATUSES = frozenset({"BLOCKED", "REJECTED", "CANCELLED", "EXPIRED"})
ORDER_FILLED_STATUS = "FILLED"

# --- SELL re-review marker ------------------------------------------------------------------------------
# An AI SELL for the incident's symbol that was not executed for a RETRYABLE execution reason leaves this marker on the
# incident. Its ONLY authority: keep the incident eligible for one fresh AI review (a re-drive under every existing gate)
# when no exit reason is true any more, in the same NY session, in RTH, before that session's close. It never authorizes
# an order, never bypasses risk.py and never extends a proposal. Set only by EV_ATTEMPT_FAILED / EV_ORDER_ENDED that carry
# a `sell_review` built by the worker from an allowlisted failure; cleared by an LLM HOLD, a SELL order row, any
# resolution, a non-retryable SELL failure, and ignored once its session is over (see sell_review_status).
SELL_REVIEW_KEY = "sell_review_pending"
SR_SPREAD_TOO_WIDE = "RISK_SPREAD_TOO_WIDE"
SR_QUOTE_STALE = "RISK_QUOTE_STALE"
SR_QUOTE_UNAVAILABLE = "RISK_QUOTE_UNAVAILABLE"
SR_PROPOSAL_EXPIRED = "RISK_PROPOSAL_EXPIRED"
SR_ORDER_EXPIRED_UNFILLED = "ORDER_EXPIRED_UNFILLED"  # desk TTL cancel, CANCELLED/EXPIRED with nothing filled
SELL_REVIEW_RISK_FAILURES = frozenset({SR_SPREAD_TOO_WIDE, SR_QUOTE_STALE, SR_QUOTE_UNAVAILABLE, SR_PROPOSAL_EXPIRED})
SELL_REVIEW_FAILURES = SELL_REVIEW_RISK_FAILURES | {SR_ORDER_EXPIRED_UNFILLED}
SELL_REVIEW_ORDER_STATUSES = frozenset({"CANCELLED", "EXPIRED"})

# --- explicit transition table ---------------------------------------------------------------------
# (from-state, event) -> to-state.  A missing pair is illegal.  ESCALATED takes every outcome event as a legal
# no-op that still updates the counters (it only leaves to RESOLVED).  Events whose target depends on the payload
# (shares still held or not) are resolved in apply_event; the table lists the target when the payload allows a move.

_OUTCOME_FROM_ANY_OPEN = {
    EV_SELL_ORDER_CREATED: {s: ORDER_WORKING for s in OPEN_STATES - {ESCALATED}},
    EV_PARTIAL_FILL: {s: PARTIALLY_FILLED for s in OPEN_STATES - {ESCALATED}},
    EV_ORDER_ENDED: {s: TRIGGERED for s in OPEN_STATES - {ESCALATED}},
}

TRANSITIONS: dict[tuple[str, str], str] = {
    # monitor enqueued (rule 1 from any open state; a re-drive only from a due-capable state, see apply_event)
    (TRIGGERED, EV_DRIVE_RECORDED): TRIGGERED,
    (HOLD_REASSESS, EV_DRIVE_RECORDED): TRIGGERED,
    (UNDER_REVIEW, EV_DRIVE_RECORDED): UNDER_REVIEW,
    (ORDER_WORKING, EV_DRIVE_RECORDED): ORDER_WORKING,
    (PARTIALLY_FILLED, EV_DRIVE_RECORDED): PARTIALLY_FILLED,
    # worker claimed the event; a working order keeps governing the state
    (TRIGGERED, EV_CLAIMED): UNDER_REVIEW,
    (HOLD_REASSESS, EV_CLAIMED): UNDER_REVIEW,
    (UNDER_REVIEW, EV_CLAIMED): UNDER_REVIEW,
    (ORDER_WORKING, EV_CLAIMED): ORDER_WORKING,
    (PARTIALLY_FILLED, EV_CLAIMED): PARTIALLY_FILLED,
    **{(s, ev): t for ev, m in _OUTCOME_FROM_ANY_OPEN.items() for s, t in m.items()},
    # LLM HOLD: re-assess later; a SELL that is still working keeps governing the state
    (TRIGGERED, EV_RESEARCH_HOLD): HOLD_REASSESS,
    (UNDER_REVIEW, EV_RESEARCH_HOLD): HOLD_REASSESS,
    (HOLD_REASSESS, EV_RESEARCH_HOLD): HOLD_REASSESS,
    (ORDER_WORKING, EV_RESEARCH_HOLD): ORDER_WORKING,
    (PARTIALLY_FILLED, EV_RESEARCH_HOLD): PARTIALLY_FILLED,
    # research not OK / risk rejection: back to TRIGGERED (a working SELL keeps governing)
    (TRIGGERED, EV_ATTEMPT_FAILED): TRIGGERED,
    (UNDER_REVIEW, EV_ATTEMPT_FAILED): TRIGGERED,
    (HOLD_REASSESS, EV_ATTEMPT_FAILED): TRIGGERED,
    (ORDER_WORKING, EV_ATTEMPT_FAILED): ORDER_WORKING,
    (PARTIALLY_FILLED, EV_ATTEMPT_FAILED): PARTIALLY_FILLED,
    # orphaned POSITION_EXIT event failed by restart recovery
    (TRIGGERED, EV_ORPHAN_RECOVERED): TRIGGERED,
    (UNDER_REVIEW, EV_ORPHAN_RECOVERED): TRIGGERED,
    (HOLD_REASSESS, EV_ORPHAN_RECOVERED): TRIGGERED,
    (ORDER_WORKING, EV_ORPHAN_RECOVERED): ORDER_WORKING,
    (PARTIALLY_FILLED, EV_ORPHAN_RECOVERED): PARTIALLY_FILLED,
    # ESCALATED: every outcome event is a legal no-op on the state
    **{
        (ESCALATED, ev): ESCALATED
        for ev in (
            EV_DRIVE_RECORDED,
            EV_CLAIMED,
            EV_SELL_ORDER_CREATED,
            EV_PARTIAL_FILL,
            EV_RESEARCH_HOLD,
            EV_ATTEMPT_FAILED,
            EV_ORDER_ENDED,
            EV_ORPHAN_RECOVERED,
            EV_ESCALATE_CHECK,
        )
    },
    # resolution: POSITION_CLOSED from any open state; CONDITION_CLEARED only when due-capable
    **{(s, EV_POSITION_CLOSED): RESOLVED for s in OPEN_STATES},
    **{(s, EV_CONDITION_CLEARED): RESOLVED for s in DUE_CAPABLE_STATES},
    # escalation check: ESCALATED when should_escalate, else the state is kept
    **{(s, EV_ESCALATE_CHECK): ESCALATED for s in OPEN_STATES},
}

# --- configuration ------------------------------------------------------------------------------------

CONFIG_SECTION = "exit_incidents"  # the [exit_incidents] table of desk.toml (settings.load, exits.incident_config)
DEFAULTS: dict[str, int] = {
    "hold_review_seconds": 1800,
    "max_attempts": 3,
    "max_holds": 3,
    "max_age_seconds": 3 * 86400,
    "retry_interval_seconds": 600,
    "escalated_retry_seconds": 3600,
    "max_research_runs_per_day": 6,
    "snapshot_max_age_seconds": 120,
}


@dataclass(frozen=True)
class IncidentConfig:
    hold_review_seconds: int = DEFAULTS["hold_review_seconds"]
    max_attempts: int = DEFAULTS["max_attempts"]
    max_holds: int = DEFAULTS["max_holds"]
    max_age_seconds: int = DEFAULTS["max_age_seconds"]
    retry_interval_seconds: int = DEFAULTS["retry_interval_seconds"]
    escalated_retry_seconds: int = DEFAULTS["escalated_retry_seconds"]
    max_research_runs_per_day: int = DEFAULTS["max_research_runs_per_day"]
    snapshot_max_age_seconds: int = DEFAULTS["snapshot_max_age_seconds"]


def _positive_int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, float) and math.isfinite(value) and value.is_integer() and value > 0:
        return int(value)
    return None


def load_config(cfg: object, *, strict: bool = False) -> IncidentConfig:
    """IncidentConfig from ``cfg[CONFIG_SECTION]`` (or a flat dict / an IncidentConfig).

    Missing keys take DEFAULTS.  A present value that is not a positive integer is a configuration error: with
    ``strict`` it raises ValueError (for the config loader); otherwise it is logged and the default is used."""
    if isinstance(cfg, IncidentConfig):
        return cfg
    section: object = {}
    if isinstance(cfg, dict):
        section = cfg.get(CONFIG_SECTION, cfg)
        if not isinstance(section, dict):
            if strict:
                raise ValueError(f"[{CONFIG_SECTION}] must be a table")
            log.error("[%s] is not a table; defaults used", CONFIG_SECTION)
            section = {}
    elif cfg is not None:
        if strict:
            raise ValueError(f"[{CONFIG_SECTION}] config must be a dict")
        log.error("[%s] config is not a dict; defaults used", CONFIG_SECTION)
    values: dict[str, int] = {}
    for key, default in DEFAULTS.items():
        if not isinstance(section, dict) or key not in section:
            values[key] = default
            continue
        parsed = _positive_int(section[key])
        if parsed is None:
            if strict:
                raise ValueError(f"[{CONFIG_SECTION}] {key} must be a positive integer, got {section[key]!r}")
            log.error("[%s] %s=%r is not a positive integer; default %s used", CONFIG_SECTION, key, section[key], default)
            parsed = default
        values[key] = parsed
    return IncidentConfig(**values)


# --- time helpers (no zoneinfo: pure, no tzdata needed) --------------------------------------------------


def _to_utc(value: object) -> dt.datetime | None:
    """Aware UTC datetime from a datetime or ISO string; naive means UTC. None for anything unusable."""
    if isinstance(value, dt.datetime):
        d = value
    elif isinstance(value, str) and value.strip():
        try:
            d = dt.datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=dt.timezone.utc)
    return d.astimezone(dt.timezone.utc)


def _iso(d: dt.datetime) -> str:
    return d.astimezone(dt.timezone.utc).isoformat()


def _nth_sunday(year: int, month: int, n: int) -> dt.date:
    first = dt.date(year, month, 1)
    first_sunday = first + dt.timedelta(days=(6 - first.weekday()) % 7)
    return first_sunday + dt.timedelta(weeks=n - 1)


def ny_date_from_utc(now_utc: dt.datetime) -> str:
    """NY calendar date (ISO) of a UTC instant under the US DST rule since 2007 (second Sunday of March 02:00 EST
    to first Sunday of November 02:00 EDT).  Used only when the caller's facts carry no usable ``ny_date``."""
    u = _to_utc(now_utc)
    if u is None:
        raise ValueError("now_utc must be a datetime")
    start = dt.datetime.combine(_nth_sunday(u.year, 3, 2), dt.time(7, 0), dt.timezone.utc)
    end = dt.datetime.combine(_nth_sunday(u.year, 11, 1), dt.time(6, 0), dt.timezone.utc)
    offset = -4 if start <= u < end else -5
    return (u + dt.timedelta(hours=offset)).date().isoformat()


def _ny_date(facts: dict, now_utc: dt.datetime) -> str:
    raw = facts.get("ny_date") if isinstance(facts, dict) else None
    if isinstance(raw, dt.datetime):
        raw = raw.date()
    if isinstance(raw, dt.date):
        return raw.isoformat()
    if isinstance(raw, str):
        try:
            return dt.date.fromisoformat(raw.strip()).isoformat()
        except ValueError:
            pass
    try:
        return ny_date_from_utc(now_utc)
    except ValueError:
        return "unknown"  # never raise before rule 1; the caller should always pass ny_date


def _reasons_now(facts: object) -> tuple[str, ...]:
    """Reasons true now, de-duplicated in order.  Any non-empty string counts (never suppress a reason)."""
    raw = facts.get("reasons_true_now") if isinstance(facts, dict) else None
    if isinstance(raw, str):
        raw = [raw]
    try:
        items = list(raw or [])
    except TypeError:
        return ()
    out: list[str] = []
    for r in items:
        s = str(r).strip() if r is not None else ""
        if s and s not in out:
            out.append(s)
    return tuple(out)


def _number(value: object) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        f = float(value)  # Decimal, int, float, numeric str
    except (TypeError, ValueError, ArithmeticError):
        return None
    return f if math.isfinite(f) else None


def snapshot_fresh(connected: object, age_seconds: object, cfg: IncidentConfig) -> bool:
    """True only for a CONNECTED snapshot (exactly True) whose age is a finite number in [0, max age]."""
    age = _number(age_seconds)
    return connected is True and age is not None and 0 <= age <= cfg.snapshot_max_age_seconds


# --- incident dict ---------------------------------------------------------------------------------------


def new_incident(
    *,
    incident_id: str,
    symbol: str,
    epoch_id: str | None,
    now_utc: dt.datetime,
    inherit_reasons_by_date: dict | None = None,
) -> dict:
    """A fresh TRIGGERED incident with no reasons yet; record the opening reasons with EV_DRIVE_RECORDED.

    ``inherit_reasons_by_date`` carries the per-NY-date reasons of a RESOLVED predecessor in the same epoch so that
    the once-per-reason-per-NY-date dedupe of rule 1 is kept across it."""
    u = _to_utc(now_utc)
    if u is None:
        raise ValueError("now_utc must be a datetime")
    rbd = {str(k): list(v) for k, v in (inherit_reasons_by_date or {}).items() if isinstance(v, list | tuple)}
    return {
        "incident_id": str(incident_id),
        "symbol": str(symbol),
        "epoch_id": epoch_id,
        "state": TRIGGERED,
        "reasons": [],
        "reasons_by_date": rbd,
        "attempts": 0,
        "holds": 0,
        "drives_by_date": {},
        "redrives_by_date": {},
        "drive_seq": 0,
        "last_drive_utc": None,
        "last_redrive_session": None,
        "next_review_utc": None,
        "opened_utc": _iso(u),
        "escalated_utc": None,
        "resolved_utc": None,
        "resolution": None,
        "last_reason": "",
    }


def exit_event_key(symbol: str, incident_id: str, n: int) -> str:
    """Event key of the n-th drive of an incident (unique per incident drive)."""
    return f"exit:{str(symbol).upper()}:{incident_id}:{int(n)}"


# --- events / results ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class IncidentEvent:
    kind: str
    reasons: tuple[str, ...] = ()  # EV_DRIVE_RECORDED: reasons this drive enqueued; EV_CONDITION_CLEARED: true now
    ny_date: str | None = None  # EV_DRIVE_RECORDED
    redrive: bool = False  # EV_DRIVE_RECORDED: a rule-2 re-drive (else a rule-1 new reason)
    rth: bool | None = None  # EV_DRIVE_RECORDED
    session_id: str | None = None  # EV_DRIVE_RECORDED
    cause: str | None = None  # EV_ATTEMPT_FAILED / EV_ORDER_ENDED
    order_status: str | None = None  # EV_ORDER_ENDED: the desk status the SELL ended in
    shares_held: object = None  # EV_PARTIAL_FILL / EV_ORDER_ENDED: shares still held after it
    snapshot_connected: object = None  # EV_POSITION_CLOSED / EV_CONDITION_CLEARED
    snapshot_age_seconds: object = None  # EV_POSITION_CLOSED / EV_CONDITION_CLEARED
    broker_qty: object = None  # EV_POSITION_CLOSED
    sell_active: object = None  # EV_CONDITION_CLEARED: a desk SELL or broker open SELL exists
    reasons_evaluated: object = None  # EV_CONDITION_CLEARED: the monitor could evaluate every reason (had a mark)
    # EV_RESEARCH_HOLD: the HOLD carried an accepted holding-period update (event_desk/plan_update.py), so the time reason
    # it answered is no longer true; such a HOLD is not counted in `holds` (it must not escalate the incident). Only True
    # skips the count.
    plan_updated: bool = False
    # EV_ATTEMPT_FAILED (cause RISK_REJECTED) / EV_ORDER_ENDED (CANCELLED / EXPIRED by desk TTL, nothing filled): the
    # facts of an AI SELL that was not executed for an allowlisted reason (previous_exit_reason, execution_failure,
    # execution_detail, previous_research_id, previous_decision_utc); sets the SELL re-review marker (see
    # SELL_REVIEW_KEY). EV_ATTEMPT_FAILED with clear_sell_review True (an AI SELL that failed for any other reason)
    # drops it; otherwise an EV_ATTEMPT_FAILED keeps whatever marker is there.
    sell_review: object = None
    clear_sell_review: bool = False


@dataclass(frozen=True)
class IncidentResult:
    previous_state: str
    new_state: str
    legal: bool
    incident: dict  # the updated incident (a copy; the input is never mutated)
    attempts: int = 0
    holds: int = 0
    reasons: tuple[str, ...] = ()
    next_review_utc: str | None = None
    resolution: str | None = None
    attempt_counted: bool = False
    escalated: bool = False
    reason: str = ""


def _int0(v: object) -> int:
    return v if isinstance(v, int) and not isinstance(v, bool) and v > 0 else 0


def _result(prev: str, inc: dict, legal: bool, reason: str, **kw) -> IncidentResult:
    return IncidentResult(
        previous_state=prev,
        new_state=inc.get("state", prev),
        legal=legal,
        incident=inc,
        attempts=_int0(inc.get("attempts")),
        holds=_int0(inc.get("holds")),
        reasons=tuple(inc.get("reasons") or ()),
        next_review_utc=inc.get("next_review_utc"),
        resolution=inc.get("resolution"),
        reason=reason,
        **kw,
    )


def _refuse(incident: object, prev: str, reason: str) -> IncidentResult:
    sym = incident.get("symbol") if isinstance(incident, dict) else None
    log.warning("exit_incident: refused (%s) for %s from state %r", reason, sym, prev)
    inc = copy.deepcopy(incident) if isinstance(incident, dict) else {}
    return _result(prev, inc, False, reason)


def should_escalate(incident: dict, now_utc: dt.datetime, cfg: object = None) -> bool:
    """attempts >= max_attempts, holds >= max_holds, or age >= max_age.  False for RESOLVED or a non-incident."""
    if not isinstance(incident, dict) or incident.get("state") not in OPEN_STATES:
        return False
    c = load_config(cfg)
    if _int0(incident.get("attempts")) >= c.max_attempts or _int0(incident.get("holds")) >= c.max_holds:
        return True
    opened = _to_utc(incident.get("opened_utc"))
    now = _to_utc(now_utc)
    if opened is None or now is None:
        return False
    return (now - opened).total_seconds() >= c.max_age_seconds


def _shares(v: object) -> float | None:
    return _number(v)


def _make_sell_review(inc: dict, facts: object, now: dt.datetime) -> dict | None:
    """The marker stored on the incident from an event's ``sell_review`` facts; None (no marker) unless the previous
    exit reason is a known reason, the failure is allowlisted and its time ``failed_utc`` is usable and not after
    ``now``. Bound to the incident's epoch and to the NY date of ``failed_utc`` (its session): an outcome delivered on a
    later day carries a session that is already over."""
    if not isinstance(facts, dict):
        return None
    reason = str(facts.get("previous_exit_reason") or "").strip().upper()
    failure = str(facts.get("execution_failure") or "").strip().upper()
    failed = _to_utc(facts.get("failed_utc"))
    if reason not in KNOWN_REASONS or failure not in SELL_REVIEW_FAILURES or failed is None or failed > now:
        return None
    detail = str(facts.get("execution_detail") or "").strip()[:160]
    decided = _to_utc(facts.get("previous_decision_utc"))
    rid = facts.get("previous_research_id")
    return {
        "sell_review_session": ny_date_from_utc(failed),
        "sell_review_requested_utc": _iso(failed),
        "previous_exit_reason": reason,
        "execution_failure": failure,
        "execution_detail": detail,
        "previous_research_id": str(rid) if rid else None,
        "previous_decision_utc": _iso(decided) if decided is not None else None,
        "epoch_id": inc.get("epoch_id"),
    }


def sell_review_status(incident: object, facts: object, now_utc: dt.datetime) -> tuple[dict | None, str]:
    """(marker, "") when the incident carries a SELL re-review marker that may still drive a review now, else
    (None, why). Valid only when: it is a well-formed marker of an allowlisted failure, bound to this incident's epoch,
    its session is today's NY date (facts ny_date) and ``now`` is before today's regular close (facts
    session_close_utc, from the exchange calendar, early closes included). RTH itself is checked by drive_decision."""
    m = incident.get(SELL_REVIEW_KEY) if isinstance(incident, dict) else None
    if m is None:
        return None, "no SELL re-review pending"
    if not isinstance(m, dict):
        return None, "SELL re-review marker unreadable"
    if m.get("previous_exit_reason") not in KNOWN_REASONS or m.get("execution_failure") not in SELL_REVIEW_FAILURES:
        return None, "SELL re-review marker not of an allowlisted failure"
    if m.get("epoch_id") != incident.get("epoch_id"):
        return None, f"SELL re-review marker of epoch {m.get('epoch_id')!r}, incident epoch {incident.get('epoch_id')!r}"
    facts = facts if isinstance(facts, dict) else {}
    day = _ny_date(facts, now_utc)
    if m.get("sell_review_session") != day:
        return None, f"SELL re-review marker of session {m.get('sell_review_session')}, today is {day}"
    now = _to_utc(now_utc)
    close = _to_utc(facts.get("session_close_utc"))
    if now is None or close is None:
        return None, "today's session close unknown"
    if now >= close:
        return None, f"session closed at {_iso(close)}"
    return copy.deepcopy(m), ""


def sell_review_detail(marker: dict) -> str:
    """Neutral event detail of a marker-driven re-review (reaches the model in the trigger snapshot). No prices."""
    m = marker if isinstance(marker, dict) else {}
    failure = m.get("execution_failure")
    result = "order expired unfilled" if failure == SR_ORDER_EXPIRED_UNFILLED else f"no order: risk rejected: {m.get('execution_detail') or failure}"
    when = m.get("previous_decision_utc") or m.get("sell_review_requested_utc")
    return (
        f"EXIT RE-REVIEW — previous SELL not executed. Original trigger: {m.get('previous_exit_reason')}. "
        f"Previous AI decision: SELL at {when}. Execution result: {result}. "
        "The original trigger has cleared; the position is still open. The previous SELL is historical context, "
        "not an order authorization; decide SELL or HOLD on current information."
    )


def apply_event(incident: dict, event: IncidentEvent, now_utc: dt.datetime, cfg: object = None) -> IncidentResult:
    """Apply one event to an incident; the only way its state changes.  Never mutates ``incident``."""
    prev = incident.get("state") if isinstance(incident, dict) else None
    prev_s = str(prev)
    if prev not in ALL_STATES:
        return _refuse(incident, prev_s, "unknown incident state")
    if not isinstance(event, IncidentEvent) or event.kind not in EVENT_KINDS:
        return _refuse(incident, prev_s, "unknown event")
    now = _to_utc(now_utc)
    if now is None:
        return _refuse(incident, prev_s, "now_utc unusable")
    if prev == RESOLVED:
        return _refuse(incident, prev_s, f"{event.kind} after RESOLVED (terminal)")
    target = TRANSITIONS.get((prev, event.kind))
    if target is None:
        return _refuse(incident, prev_s, f"illegal transition {prev} on {event.kind}")
    c = load_config(cfg)
    inc = copy.deepcopy(incident)
    kind = event.kind
    counted = False
    note = kind

    if kind in (EV_POSITION_CLOSED, EV_CONDITION_CLEARED):
        if not snapshot_fresh(event.snapshot_connected, event.snapshot_age_seconds, c):
            return _refuse(incident, prev_s, f"{kind} needs a CONNECTED snapshot no older than {c.snapshot_max_age_seconds}s")
        if kind == EV_POSITION_CLOSED:
            qty = _number(event.broker_qty)
            if qty is None or qty > 0:
                return _refuse(incident, prev_s, f"POSITION_CLOSED needs broker quantity <= 0, got {event.broker_qty!r}")
            resolution = POSITION_CLOSED
        else:
            if tuple(r for r in event.reasons if r):
                return _refuse(incident, prev_s, f"CONDITION_CLEARED while reasons are true: {list(event.reasons)}")
            if event.sell_active is not False:
                return _refuse(incident, prev_s, "CONDITION_CLEARED while a SELL may be active")
            if event.reasons_evaluated is not True:
                return _refuse(incident, prev_s, "CONDITION_CLEARED without evidence that the reasons were evaluated")
            resolution = CONDITION_CLEARED
        inc["state"] = RESOLVED
        inc["resolution"] = resolution
        inc["resolved_utc"] = _iso(now)
        inc["next_review_utc"] = None
        inc.pop(SELL_REVIEW_KEY, None)
        inc["last_reason"] = f"resolved: {resolution}"
        return _result(prev_s, inc, True, inc["last_reason"])

    if kind == EV_ESCALATE_CHECK:
        if prev == ESCALATED:
            return _result(prev_s, inc, True, "already escalated")
        if not should_escalate(inc, now, c):
            return _result(prev_s, inc, True, "escalation not due")
        # falls through to the common escalation step below

    elif kind == EV_DRIVE_RECORDED:
        if event.redrive and prev not in DUE_CAPABLE_STATES:
            return _refuse(incident, prev_s, f"re-drive not allowed from {prev}")
        day = event.ny_date if isinstance(event.ny_date, str) and event.ny_date else ny_date_from_utc(now)
        new = [r for r in dict.fromkeys(str(x) for x in event.reasons if x) if r]
        rbd = inc.setdefault("reasons_by_date", {})
        today = rbd.setdefault(day, [])
        for r in new:
            if r not in today:
                today.append(r)
            if r not in inc.setdefault("reasons", []):
                inc["reasons"].append(r)
        if not event.redrive and not new:
            return _refuse(incident, prev_s, "rule-1 drive without a reason")
        dbd = inc.setdefault("drives_by_date", {})
        dbd[day] = _int0(dbd.get(day)) + 1
        if event.redrive:
            rdb = inc.setdefault("redrives_by_date", {})
            rdb[day] = _int0(rdb.get(day)) + 1
            if event.rth is not True:
                inc["last_redrive_session"] = event.session_id
        inc["drive_seq"] = _int0(inc.get("drive_seq")) + 1
        inc["last_drive_utc"] = _iso(now)
        inc["state"] = target
        if target == TRIGGERED:
            inc["next_review_utc"] = None
        note = f"{'re-drive' if event.redrive else 'new reason ' + ','.join(new)} #{inc['drive_seq']}"

    elif kind == EV_RESEARCH_HOLD:
        if event.plan_updated is True:
            note_hold = "LLM HOLD with an accepted plan update (not counted)"
        else:
            inc["holds"] = _int0(inc.get("holds")) + 1
            note_hold = f"LLM HOLD #{inc['holds']}"
        inc["next_review_utc"] = _iso(now + dt.timedelta(seconds=c.hold_review_seconds))
        inc["state"] = target
        inc.pop(SELL_REVIEW_KEY, None)
        note = f"{note_hold}; review after {inc['next_review_utc']}"

    elif kind == EV_ATTEMPT_FAILED:
        cause = str(event.cause or "").strip() or "UNSPECIFIED"
        counted = cause not in NON_COUNTING_CAUSES
        if counted:
            inc["attempts"] = _int0(inc.get("attempts")) + 1
        inc["state"] = target
        if target == TRIGGERED:
            inc["next_review_utc"] = None
        note = f"attempt failed ({cause}){'' if counted else ', not counted'}"
        marker = _make_sell_review(inc, event.sell_review, now) if cause == CAUSE_RISK_REJECTED and target in DUE_CAPABLE_STATES else None
        if marker is not None and marker["execution_failure"] in SELL_REVIEW_RISK_FAILURES:
            inc[SELL_REVIEW_KEY] = marker
            note = f"{note}; SELL re-review pending ({marker['execution_failure']})"
        elif event.sell_review is not None or event.clear_sell_review is True:
            if inc.pop(SELL_REVIEW_KEY, None) is not None:
                note = f"{note}; SELL re-review dropped"

    elif kind == EV_ORDER_ENDED:
        status = str(event.order_status or "").strip().upper()
        held = _shares(event.shares_held)
        if status not in ORDER_FAILED_STATUSES and status != ORDER_FILLED_STATUS:
            return _refuse(incident, prev_s, f"ORDER_ENDED with unknown order status {event.order_status!r}")
        if held is None:
            return _refuse(incident, prev_s, f"ORDER_ENDED with unusable shares_held {event.shares_held!r}")
        if held <= 0:
            # sold out by the desk: only a fresh CONNECTED snapshot resolves the incident (POSITION_CLOSED)
            return _result(prev_s, inc, True, f"order {status}; nothing held by desk count, awaiting a fresh snapshot")
        if status == ORDER_FILLED_STATUS:
            note = "SELL filled with shares still held; back to TRIGGERED (not an attempt)"
        else:
            cause = str(event.cause or "").strip() or CAUSE_ORDER_ENDED
            counted = cause not in NON_COUNTING_CAUSES
            if counted:
                inc["attempts"] = _int0(inc.get("attempts")) + 1
            note = f"SELL ended {status} with {held:g} held ({cause}){'' if counted else ', not counted'}"
        inc["state"] = target
        if target == TRIGGERED:
            inc["next_review_utc"] = None
        # a SELL row cleared any marker when it was created; only a desk-TTL zero-fill end (facts from the worker) of a
        # counted cause sets one again, anything else leaves none
        marker = None
        if status in SELL_REVIEW_ORDER_STATUSES and str(event.cause or "").strip() == CAUSE_ORDER_ENDED and target in DUE_CAPABLE_STATES:
            marker = _make_sell_review(inc, event.sell_review, now)
        if marker is not None and marker["execution_failure"] == SR_ORDER_EXPIRED_UNFILLED:
            inc[SELL_REVIEW_KEY] = marker
            note = f"{note}; SELL re-review pending ({marker['execution_failure']})"
        else:
            inc.pop(SELL_REVIEW_KEY, None)

    elif kind == EV_PARTIAL_FILL:
        held = _shares(event.shares_held)
        if held is None:
            return _refuse(incident, prev_s, f"PARTIAL_FILL with unusable shares_held {event.shares_held!r}")
        if held <= 0:
            return _result(prev_s, inc, True, "fill left nothing held by desk count, awaiting a fresh snapshot")
        inc["state"] = target
        note = f"SELL partly filled; {held:g} still held"

    else:  # EV_CLAIMED, EV_SELL_ORDER_CREATED, EV_ORPHAN_RECOVERED
        inc["state"] = target
        if target != ESCALATED:
            inc["next_review_utc"] = None
        if kind == EV_SELL_ORDER_CREATED:
            inc.pop(SELL_REVIEW_KEY, None)

    escalated = False
    if inc["state"] != ESCALATED and should_escalate(inc, now, c):
        inc["state"] = ESCALATED
        inc["escalated_utc"] = _iso(now)
        escalated = True
        note = f"{note}; escalated (attempts {_int0(inc.get('attempts'))}, holds {_int0(inc.get('holds'))})"
    inc["last_reason"] = note
    return _result(prev_s, inc, True, note, attempt_counted=counted, escalated=escalated)


# --- driving ------------------------------------------------------------------------------------------------

ENQUEUE_NEW_REASON = "ENQUEUE_NEW_REASON"
REDRIVE = "REDRIVE"
RESOLVE_POSITION_CLOSED = "RESOLVE_POSITION_CLOSED"
RESOLVE_CONDITION_CLEARED = "RESOLVE_CONDITION_CLEARED"
WAIT = "WAIT"
ACTIONS = frozenset({ENQUEUE_NEW_REASON, REDRIVE, RESOLVE_POSITION_CLOSED, RESOLVE_CONDITION_CLEARED, WAIT})


@dataclass(frozen=True)
class DriveDecision:
    action: str
    reason: str
    ny_date: str
    new_reasons: tuple[str, ...] = ()  # ENQUEUE_NEW_REASON: the reasons to enqueue
    open_new_incident: bool = False  # ENQUEUE_NEW_REASON with no open incident (none, or RESOLVED)
    inherit_reasons_by_date: dict = field(default_factory=dict)  # for new_incident() after a RESOLVED one
    sell_review: dict | None = None  # REDRIVE driven by a valid SELL re-review marker while no reason is true (a copy)


def _recorded_today(incident: dict | None, day: str) -> set[str]:
    if not isinstance(incident, dict):
        return set()
    rbd = incident.get("reasons_by_date")
    got = rbd.get(day) if isinstance(rbd, dict) else None
    return {str(r) for r in got} if isinstance(got, list | tuple) else set()


def _flag_true(facts: dict, key: str) -> bool:
    return facts.get(key) is True


def _flag_false(facts: dict, key: str) -> bool:
    """True only when the fact is explicitly False (missing or garbage fails closed for a re-drive)."""
    return facts.get(key) is False


def drive_decision(incident: dict | None, facts: dict, now_utc: dt.datetime, cfg: object = None) -> DriveDecision:
    """What the monitor does for one held, monitored symbol on this poll.

    ``facts`` (filled by the caller): reasons_true_now, ny_date, broker_qty, snapshot_connected,
    snapshot_age_seconds, active_desk_sell, broker_open_sell, pending_exit_event, kill_switch, drawdown_halt,
    lease_held, rth, session_id (unique per session instance, date-qualified), reasons_evaluated (True only when every
    reason could be evaluated, e.g. a mark price existed), and optionally drives_today and last_drive_utc (the incident's own counters are
    used when absent; the larger count / later time wins). session_close_utc (today's regular close, early closes
    included) is read only for a SELL re-review marker (sell_review_status): with no reason true and a valid marker the
    incident is not resolved; in RTH it is re-driven under every gate below (DriveDecision.sell_review), else WAIT."""
    facts = facts if isinstance(facts, dict) else {}
    day = _ny_date(facts, now_utc)

    # Rule 1: first, before every gate.
    now_reasons = _reasons_now(facts)
    recorded = _recorded_today(incident, day)
    new = tuple(r for r in now_reasons if r not in recorded)
    open_incident = isinstance(incident, dict) and incident.get("state") in OPEN_STATES
    if new:
        inherit = {}
        if isinstance(incident, dict) and not open_incident and isinstance(incident.get("reasons_by_date"), dict):
            inherit = copy.deepcopy(incident["reasons_by_date"])
        return DriveDecision(
            ENQUEUE_NEW_REASON,
            f"new reason(s) for NY date {day}: {', '.join(new)}",
            day,
            new_reasons=new,
            open_new_incident=not open_incident,
            inherit_reasons_by_date=inherit,
        )
    if not open_incident:
        return DriveDecision(WAIT, "no open incident and no new reason", day)

    c = load_config(cfg)
    now = _to_utc(now_utc)
    if now is None:
        return DriveDecision(WAIT, "now_utc unusable", day)
    state = incident["state"]

    # Nothing below runs on a disconnected or stale snapshot.
    if not snapshot_fresh(facts.get("snapshot_connected"), facts.get("snapshot_age_seconds"), c):
        return DriveDecision(WAIT, "holdings snapshot disconnected, stale or of unknown age", day)
    qty = _number(facts.get("broker_qty"))
    if qty is not None and qty <= 0:
        return DriveDecision(RESOLVE_POSITION_CLOSED, f"fresh CONNECTED snapshot shows broker quantity {qty:g}", day)
    if qty is None:
        return DriveDecision(WAIT, f"broker quantity unusable: {facts.get('broker_qty')!r}", day)

    # Due?
    last = [t for t in (_to_utc(incident.get("last_drive_utc")), _to_utc(facts.get("last_drive_utc"))) if t is not None]
    last_drive = max(last) if last else None
    since = (now - last_drive).total_seconds() if last_drive is not None else math.inf
    if state == HOLD_REASSESS:
        review = _to_utc(incident.get("next_review_utc"))
        if review is not None and now < review:
            return DriveDecision(WAIT, f"LLM HOLD; next review at {_iso(review)}", day)
    elif state == ESCALATED:
        if since < c.escalated_retry_seconds:
            return DriveDecision(WAIT, f"escalated; slow cadence {c.escalated_retry_seconds}s not elapsed", day)
    elif state != TRIGGERED:
        return DriveDecision(WAIT, f"incident {state}; waiting for its outcome", day)

    # Nothing in flight.
    if not _flag_false(facts, "active_desk_sell"):
        return DriveDecision(WAIT, "a desk SELL is active (or unknown)", day)
    if not _flag_false(facts, "broker_open_sell"):
        return DriveDecision(WAIT, "the broker lists an open SELL (or unknown)", day)
    if not _flag_false(facts, "pending_exit_event"):
        return DriveDecision(WAIT, "a POSITION_EXIT event is pending or processing (or unknown)", day)

    sell_review: dict | None = None
    if not now_reasons:
        if facts.get("reasons_evaluated") is not True:
            # no reason true may just mean no mark price (common off-hours): never clear on that
            return DriveDecision(WAIT, "no exit reason true now, but the reasons were not evaluated (e.g. no mark)", day)
        # a valid SELL re-review marker overrides ONLY this branch: no resolve, then every gate below as for a re-drive
        sell_review, why = sell_review_status(incident, facts, now)
        if sell_review is None:
            note = "" if incident.get(SELL_REVIEW_KEY) is None else f" (SELL re-review marker dropped: {why})"
            return DriveDecision(RESOLVE_CONDITION_CLEARED, f"due for a re-drive but no exit reason is true now{note}", day)
        if facts.get("rth") is not True:
            return DriveDecision(WAIT, "SELL re-review pending; it is driven in RTH only", day)

    # Rule 2 bounds.
    if not _flag_false(facts, "kill_switch"):
        return DriveDecision(WAIT, "kill switch on (or unknown)", day)
    if not _flag_false(facts, "drawdown_halt"):
        return DriveDecision(WAIT, "drawdown halt (or unknown)", day)
    if not _flag_true(facts, "lease_held"):
        return DriveDecision(WAIT, "this worker does not hold the lease (or unknown)", day)
    drives = _int0(facts.get("drives_today"))
    dbd = incident.get("drives_by_date")
    drives = max(drives, _int0(dbd.get(day)) if isinstance(dbd, dict) else 0)
    if drives >= c.max_research_runs_per_day:
        return DriveDecision(WAIT, f"daily cap reached: {drives} drives on {day}", day)
    rth = facts.get("rth")
    if rth is True:
        if state != ESCALATED and since < c.retry_interval_seconds:
            return DriveDecision(WAIT, f"retry interval {c.retry_interval_seconds}s not elapsed", day)
    elif rth is False:
        session = facts.get("session_id")
        if not isinstance(session, str) or not session:
            return DriveDecision(WAIT, "outside RTH without a session id", day)
        if incident.get("last_redrive_session") == session:
            return DriveDecision(WAIT, f"already re-driven once in session {session}", day)
    else:
        return DriveDecision(WAIT, "RTH unknown", day)
    if sell_review is not None:
        return DriveDecision(
            REDRIVE,
            f"SELL re-review of {state} incident; previous {sell_review['previous_exit_reason']} SELL not executed "
            f"({sell_review['execution_failure']}); no reason true now",
            day,
            sell_review=sell_review,
        )
    return DriveDecision(REDRIVE, f"re-drive of {state} incident; reasons true now: {', '.join(now_reasons)}", day)
