"""Order state machine for the paper desk (Phase 2), as pure functions.

Every status change of an ``orders`` row is meant to go through :func:`check_transition`
(directly, for desk-side writes) or :func:`apply_broker_event` (for anything learned from
the broker or a desk cancel request).  Nothing here touches the database or the broker.

Invariants (asserted by event_desk/tests/test_order_state.py):

* Terminal statuses are absorbing: a terminal row never becomes active again.
* An active status holds its reservation (cash for a BUY, shares for a SELL).  The
  reservation for the unfilled remainder is released only by a legal move from an active
  status to a terminal one.
* ``CANCEL_REQUESTED`` is active: asking the broker to cancel never releases anything.
  Only a broker-confirmed terminal state (or "no longer listed" with full execution
  coverage) ends the row.
* A fill that arrives after a terminal state is recorded but never reopens the order; it
  is flagged for reconciliation.
* An illegal transition or unknown input is refused (status unchanged, nothing released)
  and logged.

``filled_qty`` passed to these functions is always the cumulative filled quantity of the
order computed from the latest execution revisions, *including* the event being applied.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass

log = logging.getLogger(__name__)

# --- statuses --------------------------------------------------------------------------

PENDING_SEND = "PENDING_SEND"
PRE_SUBMITTED = "PRE_SUBMITTED"
SUBMITTED = "SUBMITTED"
PARTIALLY_FILLED = "PARTIALLY_FILLED"
PENDING_RECONCILE = "PENDING_RECONCILE"
CANCEL_REQUESTED = "CANCEL_REQUESTED"

FILLED = "FILLED"
CANCELLED = "CANCELLED"
REJECTED = "REJECTED"
RECONCILE_NOT_FOUND = "RECONCILE_NOT_FOUND"
BLOCKED = "BLOCKED"
EXPIRED = "EXPIRED"

# Copied from store.py (ACTIVE_ORDER_STATUSES / TERMINAL_ORDER_STATUSES) plus the Phase 2
# status CANCEL_REQUESTED, which store.py must add to its active set.
PHASE2_NEW_ACTIVE_STATUSES = frozenset({CANCEL_REQUESTED})
ACTIVE_STATUSES = frozenset({PENDING_SEND, PRE_SUBMITTED, SUBMITTED, PARTIALLY_FILLED, PENDING_RECONCILE, CANCEL_REQUESTED})
TERMINAL_STATUSES = frozenset({FILLED, CANCELLED, REJECTED, RECONCILE_NOT_FOUND, BLOCKED, EXPIRED})
ALL_STATUSES = ACTIVE_STATUSES | TERMINAL_STATUSES

# Active statuses in which the order has (or may have) reached the broker.
SENT_ACTIVE_STATUSES = frozenset({PRE_SUBMITTED, SUBMITTED, PARTIALLY_FILLED, PENDING_RECONCILE, CANCEL_REQUESTED})
# Statuses from which the desk may ask the broker to cancel.
CANCELLABLE_STATUSES = frozenset({PRE_SUBMITTED, SUBMITTED, PARTIALLY_FILLED})
# BUY rows whose fills (or expected fills) define a position's entry for the exit monitor and the downtime backfill
# (exits._latest_entry_for_symbol, backfill_state.entry_as_of): the four statuses those used before Phase 2, plus
# CANCEL_REQUESTED (a working BUY whose cancel is in flight still owns the shares it bought). Nothing else is added.
ENTRY_SOURCE_STATUSES = frozenset({FILLED, PARTIALLY_FILLED, SUBMITTED, PRE_SUBMITTED, CANCEL_REQUESTED})

# --- explicit transition table -----------------------------------------------------------
# from-status -> allowed to-statuses.  A same-status write is always listed (legal no-op).

_WORKING = frozenset({PRE_SUBMITTED, SUBMITTED, PARTIALLY_FILLED})

TRANSITIONS: dict[str, frozenset[str]] = {
    PENDING_SEND: frozenset(
        {
            PENDING_SEND,
            *_WORKING,
            CANCEL_REQUESTED,
            PENDING_RECONCILE,
            FILLED,
            CANCELLED,
            REJECTED,
            BLOCKED,
            EXPIRED,
        }
    ),
    PRE_SUBMITTED: frozenset({*_WORKING, CANCEL_REQUESTED, PENDING_RECONCILE, FILLED, CANCELLED}),
    SUBMITTED: frozenset({*_WORKING, CANCEL_REQUESTED, PENDING_RECONCILE, FILLED, CANCELLED}),
    PARTIALLY_FILLED: frozenset({*_WORKING, CANCEL_REQUESTED, PENDING_RECONCILE, FILLED, CANCELLED}),
    # A cancel in flight never goes back to working and never becomes "uncertain": it ends
    # only when the broker reports a terminal state (or with full coverage, not listed).
    CANCEL_REQUESTED: frozenset({CANCEL_REQUESTED, FILLED, CANCELLED}),
    PENDING_RECONCILE: frozenset({PENDING_RECONCILE, *_WORKING, CANCEL_REQUESTED, FILLED, CANCELLED, RECONCILE_NOT_FOUND}),
    **{t: frozenset({t}) for t in TERMINAL_STATUSES},
}

# --- ib_async order statuses ----------------------------------------------------------------
# ib_async 2.1.0 OrderStatus constants (order.py:256-266) plus legacy strings that the
# existing ibkr._normalize_broker_status accepted ("PartiallyFilled", "Rejected").

IB_PENDING_SUBMIT = "PendingSubmit"
IB_PENDING_CANCEL = "PendingCancel"
IB_PRE_SUBMITTED = "PreSubmitted"
IB_SUBMITTED = "Submitted"
IB_API_PENDING = "ApiPending"
IB_API_CANCELLED = "ApiCancelled"
IB_API_UPDATE = "ApiUpdate"
IB_CANCELLED = "Cancelled"
IB_FILLED = "Filled"
IB_INACTIVE = "Inactive"
IB_VALIDATION_ERROR = "ValidationError"
IB_LEGACY_PARTIALLY_FILLED = "PartiallyFilled"
IB_LEGACY_REJECTED = "Rejected"

IB_ORDER_STATUSES = frozenset(
    {
        IB_PENDING_SUBMIT,
        IB_PENDING_CANCEL,
        IB_PRE_SUBMITTED,
        IB_SUBMITTED,
        IB_API_PENDING,
        IB_API_CANCELLED,
        IB_API_UPDATE,
        IB_CANCELLED,
        IB_FILLED,
        IB_INACTIVE,
        IB_VALIDATION_ERROR,
    }
)
IB_LEGACY_STATUSES = frozenset({IB_LEGACY_PARTIALLY_FILLED, IB_LEGACY_REJECTED})
KNOWN_IB_STATUSES = IB_ORDER_STATUSES | IB_LEGACY_STATUSES

_IB_WAITING = frozenset({IB_PENDING_SUBMIT, IB_API_PENDING, IB_PRE_SUBMITTED})
# ApiUpdate / ValidationError are ib_async WorkingStates: the order is still live.
_IB_WORKING = frozenset({IB_SUBMITTED, IB_API_UPDATE, IB_VALIDATION_ERROR, IB_LEGACY_PARTIALLY_FILLED})
_IB_CANCELLED = frozenset({IB_CANCELLED, IB_API_CANCELLED})
# Inactive may be revived by a later orderStatus (UNVERIFIED broker behaviour; ib_async does
# not prevent it), so it is held: the reservation stays until the row ends another way.
_IB_HELD = frozenset({IB_INACTIVE, IB_LEGACY_REJECTED})
# Broker statuses of a completed-order record (ib.reqCompletedOrders) that end a row. Inactive is not one of them
# (it may revive; held as above). Anything else on a completed record is not evidence.
IB_COMPLETED_TERMINAL = frozenset({IB_FILLED, IB_CANCELLED, IB_API_CANCELLED})
# Broker statuses of a LISTED order under which a desk cancel that is still in flight is re-sent (the order is still
# working at the broker). PendingCancel means the broker has the cancel: never re-sent.
IB_CANCEL_RESEND_WORKING = frozenset({IB_PRE_SUBMITTED, IB_SUBMITTED, IB_API_UPDATE, IB_LEGACY_PARTIALLY_FILLED})

# --- events -------------------------------------------------------------------------------

EV_BROKER_STATUS = "BROKER_STATUS"  # broker reported an ib_async order status
EV_CANCEL_REQUEST = "CANCEL_REQUEST"  # the desk is about to ask the broker to cancel
EV_FILL = "FILL"  # an execution was recorded; filled_qty is the new cumulative
EV_NOT_LISTED = "NOT_LISTED"  # the broker no longer lists the order
EV_DESK_BLOCK = "DESK_BLOCK"  # desk refused before sending
EV_DESK_REJECT = "DESK_REJECT"  # desk could not prepare the order (e.g. contract) before sending
EV_DESK_EXPIRE = "DESK_EXPIRE"  # proposal expired before sending
EV_DESK_MARK_UNCERTAIN = "DESK_MARK_UNCERTAIN"  # send outcome / order state unknown
EV_BROKER_COMPLETED = "BROKER_COMPLETED"  # a broker completed-order record for this order (status + filled quantity)
EV_CANCEL_RESEND = "CANCEL_RESEND"  # the desk's cancel is still in flight and the broker still works the order

EVENT_KINDS = frozenset(
    {
        EV_BROKER_STATUS,
        EV_CANCEL_REQUEST,
        EV_FILL,
        EV_NOT_LISTED,
        EV_DESK_BLOCK,
        EV_DESK_REJECT,
        EV_DESK_EXPIRE,
        EV_DESK_MARK_UNCERTAIN,
        EV_BROKER_COMPLETED,
        EV_CANCEL_RESEND,
    }
)

_DESK_PRESEND_TARGET = {EV_DESK_BLOCK: BLOCKED, EV_DESK_REJECT: REJECTED, EV_DESK_EXPIRE: EXPIRED}


@dataclass(frozen=True)
class BrokerEvent:
    kind: str
    broker_status: str | None = None  # EV_BROKER_STATUS / EV_BROKER_COMPLETED
    full_coverage: bool = False  # EV_NOT_LISTED only: executions read completely back to before the send
    broker_filled_qty: int | None = None  # EV_BROKER_COMPLETED only: the filled quantity the broker reports


@dataclass(frozen=True)
class TransitionResult:
    previous_status: str
    new_status: str
    legal: bool
    release_reservation: bool  # unfilled remainder's reservation is released by this step
    needs_reconciliation: bool = False
    record_fill: bool = False  # EV_FILL: the execution must be recorded
    send_cancel: bool = False  # EV_CANCEL_REQUEST: the caller should send the cancel now
    reason: str = ""


# --- predicates ---------------------------------------------------------------------------


def is_active(status: str) -> bool:
    return status in ACTIVE_STATUSES


def is_terminal(status: str) -> bool:
    return status in TERMINAL_STATUSES


def holds_reservation(status: str) -> bool:
    """An active row (including CANCEL_REQUESTED and PENDING_RECONCILE) keeps its reservation."""
    return status in ACTIVE_STATUSES


def check_transition(from_status: str, to_status: str) -> bool:
    """The single gate for any status write. Unknown statuses are never legal."""
    allowed = TRANSITIONS.get(from_status)
    return allowed is not None and to_status in allowed


# --- mapping --------------------------------------------------------------------------------


def _valid_qty(filled_qty: object, total_qty: object) -> bool:
    ints = isinstance(filled_qty, int) and isinstance(total_qty, int)
    if not ints or isinstance(filled_qty, bool) or isinstance(total_qty, bool):
        return False
    return total_qty > 0 and 0 <= filled_qty <= total_qty


def map_ib_status(ib_status: str, current_status: str, filled_qty: int, total_qty: int) -> str | None:
    """Map an ib_async order status to the desk status, given the current desk status.

    Returns None for unknown input (unknown ib status, unknown desk status, bad quantities).
    Terminal desk statuses are returned unchanged (they never reopen).  The result may still
    be refused by :func:`check_transition`.
    """
    if current_status not in ALL_STATUSES or ib_status not in KNOWN_IB_STATUSES or not _valid_qty(filled_qty, total_qty):
        return None
    if current_status in TERMINAL_STATUSES:
        return current_status
    complete = filled_qty == total_qty
    if ib_status in _IB_CANCELLED:
        return FILLED if complete else CANCELLED
    if complete:
        # all shares recorded: done, whatever working/cancel state the broker still shows
        return FILLED
    if ib_status == IB_FILLED or ib_status in _IB_HELD:
        # Filled without the fills recorded yet, or Inactive (may revive): hold the row.
        if current_status in _WORKING and filled_qty > 0:
            return PARTIALLY_FILLED
        return current_status
    if ib_status == IB_PENDING_CANCEL:
        return CANCEL_REQUESTED
    if current_status == CANCEL_REQUESTED:
        # a working status while our cancel is in flight does not undo the cancel request
        return CANCEL_REQUESTED
    if filled_qty > 0:
        return PARTIALLY_FILLED
    if ib_status in _IB_WAITING:
        return PRE_SUBMITTED
    return SUBMITTED  # _IB_WORKING


# --- event application ------------------------------------------------------------------------


def _refuse(current: str, reason: str, *, reconcile: bool = False) -> TransitionResult:
    log.warning("order_state: refused (%s) from status %r", reason, current)
    return TransitionResult(current, current, False, False, needs_reconciliation=reconcile, reason=reason)


def _move(current: str, target: str, reason: str, **flags: bool) -> TransitionResult:
    if not check_transition(current, target):
        return _refuse(current, f"illegal transition {current}->{target} ({reason})", reconcile=flags.get("needs_reconciliation", False))
    release = current in ACTIVE_STATUSES and target in TERMINAL_STATUSES
    return TransitionResult(current, target, True, release, reason=reason, **flags)


def apply_broker_event(current_status: str, filled_qty: int, total_qty: int, broker_event: BrokerEvent) -> TransitionResult:
    """Apply one broker (or desk) event to an order row and return the outcome.

    ``filled_qty`` is the cumulative filled quantity (latest execution revisions) including
    this event; ``total_qty`` is the order quantity.
    """
    if current_status not in ALL_STATUSES:
        return _refuse(str(current_status), "unknown current status", reconcile=True)
    if not isinstance(broker_event, BrokerEvent) or broker_event.kind not in EVENT_KINDS:
        return _refuse(current_status, "unknown event")
    if not _valid_qty(filled_qty, total_qty):
        return _refuse(current_status, "invalid quantities", reconcile=True)
    kind = broker_event.kind
    terminal = current_status in TERMINAL_STATUSES
    complete = filled_qty == total_qty

    if kind == EV_FILL:
        if terminal:
            # late fill / correction after the row ended: record it, never reopen
            return TransitionResult(
                current_status, current_status, True, False, needs_reconciliation=True, record_fill=True, reason="late fill on terminal order"
            )
        if complete:
            return _move(current_status, FILLED, "fully filled", record_fill=True)
        if filled_qty == 0:
            # e.g. a correction that took the cumulative back to zero
            return TransitionResult(
                current_status, current_status, True, False, needs_reconciliation=True, record_fill=True, reason="fill left cumulative at zero"
            )
        if current_status in (CANCEL_REQUESTED, PENDING_RECONCILE):
            return _move(current_status, current_status, "partial fill", record_fill=True)
        return _move(current_status, PARTIALLY_FILLED, "partial fill", record_fill=True)

    if kind == EV_BROKER_STATUS:
        target = map_ib_status(broker_event.broker_status or "", current_status, filled_qty, total_qty)
        if target is None:
            return _refuse(current_status, f"unknown broker status {broker_event.broker_status!r}")
        if terminal:
            return TransitionResult(current_status, current_status, True, False, reason="terminal; broker status ignored")
        held = broker_event.broker_status in _IB_HELD or (broker_event.broker_status == IB_FILLED and not complete)
        return _move(current_status, target, f"broker {broker_event.broker_status}", needs_reconciliation=held)

    if kind == EV_CANCEL_REQUEST:
        if current_status == CANCEL_REQUESTED:
            return TransitionResult(current_status, current_status, True, False, reason="cancel already requested")
        if current_status not in CANCELLABLE_STATUSES:
            return _refuse(current_status, "cancel request not allowed")
        return _move(current_status, CANCEL_REQUESTED, "cancel requested by desk", send_cancel=True)

    if kind == EV_NOT_LISTED:
        if terminal:
            return TransitionResult(current_status, current_status, True, False, reason="terminal; not listed is expected")
        if current_status == PENDING_SEND:
            # the send may still be in flight; only the uncertain-order recovery moves this row
            return TransitionResult(current_status, current_status, True, False, reason="pending send; not listed is not evidence")
        if not broker_event.full_coverage:
            return TransitionResult(
                current_status, current_status, True, False, needs_reconciliation=True, reason="not listed without full execution coverage"
            )
        if complete:
            return _move(current_status, FILLED, "not listed; fully filled (full coverage)")
        if filled_qty == 0 and current_status == PENDING_RECONCILE:
            return _move(current_status, RECONCILE_NOT_FOUND, "not listed; never filled (full coverage); not resent")
        return _move(current_status, CANCELLED, "not listed; remainder released (full coverage)")

    if kind == EV_BROKER_COMPLETED:
        return _apply_completed(current_status, filled_qty, total_qty, broker_event)

    if kind == EV_CANCEL_RESEND:
        if current_status != CANCEL_REQUESTED:
            return _refuse(current_status, "cancel re-send only while CANCEL_REQUESTED")
        return TransitionResult(current_status, current_status, True, False, send_cancel=True, reason="cancel re-sent by desk")

    if kind in _DESK_PRESEND_TARGET:
        target = _DESK_PRESEND_TARGET[kind]
        if current_status != PENDING_SEND:
            return _refuse(current_status, f"{kind} only applies before sending")
        return _move(current_status, target, kind)

    # EV_DESK_MARK_UNCERTAIN
    if current_status == PENDING_RECONCILE:
        return TransitionResult(current_status, current_status, True, False, reason="already pending reconcile")
    return _move(current_status, PENDING_RECONCILE, "marked uncertain by desk")


def _hold(current: str, reason: str) -> TransitionResult:
    """Legal no-op that keeps the row (and its reservation) and asks for reconciliation."""
    return TransitionResult(current, current, True, False, needs_reconciliation=True, reason=reason)


def _apply_completed(current_status: str, filled_qty: int, total_qty: int, ev: BrokerEvent) -> TransitionResult:
    """A broker completed-order record for THIS order (matched by the caller). It ends an active row only when its
    status is a broker terminal status and its filled quantity equals the quantity the desk has recorded; anything
    else keeps the row (fail closed): more filled at the broker means a fill is missing."""
    if current_status in TERMINAL_STATUSES:
        return TransitionResult(current_status, current_status, True, False, reason="terminal; completed record ignored")
    if current_status == PENDING_SEND:
        return TransitionResult(current_status, current_status, True, False, reason="pending send; only the uncertain-order recovery moves it")
    status = str(ev.broker_status or "").strip()
    if status not in IB_COMPLETED_TERMINAL:
        return _hold(current_status, f"completed record status {status!r} is not a broker terminal status")
    bq = ev.broker_filled_qty
    if not isinstance(bq, int) or isinstance(bq, bool) or bq < 0 or bq > total_qty:
        return _hold(current_status, f"completed record filled quantity {bq!r} unusable")
    if bq > filled_qty:
        return _hold(current_status, f"broker reports {bq} filled, desk recorded {filled_qty}: a fill is missing")
    if bq < filled_qty:
        return _hold(current_status, f"broker reports {bq} filled, desk recorded {filled_qty}")
    complete = filled_qty == total_qty
    if status == IB_FILLED:
        if not complete:
            return _hold(current_status, f"broker Filled with {bq} of {total_qty}")
        return _move(current_status, FILLED, "broker completed record: Filled")
    if complete:
        return _move(current_status, FILLED, f"broker completed record: {status}, fully filled")
    return _move(current_status, CANCELLED, f"broker completed record: {status}; recorded fills kept, remainder released")


# --- IB execution ids ---------------------------------------------------------------------------
# UNVERIFIED broker format: IB execution ids are believed to look like "0000e0d5.6578a2b1.01.01" where a correction
# reuses the id with a higher last segment. Only that exact shape is split; any other id is its own base, revision 0.
# Shared by ibkr.py (reconcile) and store.py (schema v2 repair of fills stored before v2).
_EXEC_ID_RE = re.compile(r"^([0-9A-Fa-f]{8}\.[0-9A-Fa-f]{8}\.\d{2})\.(\d{2})$")


def parse_exec_id(exec_id) -> tuple[str, int] | None:
    """(base, revision) when the id has the known shape, else None."""
    m = _EXEC_ID_RE.match(str(exec_id or "").strip())
    return (m.group(1), int(m.group(2))) if m is not None else None


def split_exec_id(exec_id) -> tuple[str, int]:
    """(broker_exec_id base, exec_revision) of an IB execution id; any other shape is its own base, revision 0."""
    parsed = parse_exec_id(exec_id)
    return parsed if parsed is not None else (str(exec_id or "").strip(), 0)
