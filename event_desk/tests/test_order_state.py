"""Offline tests for event_desk/order_state.py (pure order state machine, Phase 2)."""

from __future__ import annotations

import itertools
import logging
import random

import pytest

from event_desk import order_state as os_
from event_desk import store
from event_desk.order_state import BrokerEvent, apply_broker_event, check_transition, map_ib_status

ABBR = {
    "PS": "PENDING_SEND",
    "PR": "PRE_SUBMITTED",
    "SU": "SUBMITTED",
    "PF": "PARTIALLY_FILLED",
    "RC": "PENDING_RECONCILE",
    "CR": "CANCEL_REQUESTED",
    "FI": "FILLED",
    "CA": "CANCELLED",
    "RJ": "REJECTED",
    "NF": "RECONCILE_NOT_FOUND",
    "BL": "BLOCKED",
    "EX": "EXPIRED",
}
ACTIVE_COLS = ("PS", "PR", "SU", "PF", "RC", "CR")
TERMINALS = ("FILLED", "CANCELLED", "REJECTED", "RECONCILE_NOT_FOUND", "BLOCKED", "EXPIRED")

IB_ALL = (
    "PendingSubmit",
    "ApiPending",
    "PreSubmitted",
    "Submitted",
    "ApiUpdate",
    "ValidationError",
    "PartiallyFilled",
    "PendingCancel",
    "Cancelled",
    "ApiCancelled",
    "Filled",
    "Inactive",
    "Rejected",
)
EVENTS: dict[str, BrokerEvent] = {f"ib:{s}": BrokerEvent(os_.EV_BROKER_STATUS, broker_status=s) for s in IB_ALL}
EVENTS.update(
    {
        "cancel": BrokerEvent(os_.EV_CANCEL_REQUEST),
        "fill": BrokerEvent(os_.EV_FILL),
        "gone_full": BrokerEvent(os_.EV_NOT_LISTED, full_coverage=True),
        "gone_partial": BrokerEvent(os_.EV_NOT_LISTED, full_coverage=False),
        "block": BrokerEvent(os_.EV_DESK_BLOCK),
        "reject": BrokerEvent(os_.EV_DESK_REJECT),
        "expire": BrokerEvent(os_.EV_DESK_EXPIRE),
        "uncertain": BrokerEvent(os_.EV_DESK_MARK_UNCERTAIN),
    }
)

# Independent expected matrix: qty case -> event -> new status for PS PR SU PF RC CR.
# "!" = refused (status unchanged, illegal). Quantities: zero 0/10, partial 4/10, complete 10/10.
_WAIT_Z = "PR PR PR PR PR CR"
_WORK_Z = "SU SU SU SU SU CR"
_HOLD = "PS PR SU PF RC CR"
_CANCEL = "! CR CR CR ! CR"
_DESK = {"block": "BL ! ! ! ! !", "reject": "RJ ! ! ! ! !", "expire": "EX ! ! ! ! !", "uncertain": "RC RC RC RC RC !"}
_ALL_CR = "CR CR CR CR CR CR"
_ALL_CA = "CA CA CA CA CA CA"
_ALL_FI = "FI FI FI FI FI FI"

EXPECTED = {
    "zero": {
        **{f"ib:{s}": _WAIT_Z for s in ("PendingSubmit", "ApiPending", "PreSubmitted")},
        **{f"ib:{s}": _WORK_Z for s in ("Submitted", "ApiUpdate", "ValidationError", "PartiallyFilled")},
        "ib:PendingCancel": _ALL_CR,
        "ib:Cancelled": _ALL_CA,
        "ib:ApiCancelled": _ALL_CA,
        "ib:Filled": _HOLD,
        "ib:Inactive": _HOLD,
        "ib:Rejected": _HOLD,
        "cancel": _CANCEL,
        "fill": _HOLD,
        "gone_full": "PS CA CA CA NF CA",
        "gone_partial": _HOLD,
        **_DESK,
    },
    "partial": {
        **{
            f"ib:{s}": "PF PF PF PF PF CR"
            for s in ("PendingSubmit", "ApiPending", "PreSubmitted", "Submitted", "ApiUpdate", "ValidationError", "PartiallyFilled")
        },
        "ib:PendingCancel": _ALL_CR,
        "ib:Cancelled": _ALL_CA,
        "ib:ApiCancelled": _ALL_CA,
        "ib:Filled": "PS PF PF PF RC CR",
        "ib:Inactive": "PS PF PF PF RC CR",
        "ib:Rejected": "PS PF PF PF RC CR",
        "cancel": _CANCEL,
        "fill": "PF PF PF PF RC CR",
        "gone_full": "PS CA CA CA CA CA",
        "gone_partial": _HOLD,
        **_DESK,
    },
    "complete": {
        **{f"ib:{s}": _ALL_FI for s in IB_ALL},
        "cancel": _CANCEL,
        "fill": _ALL_FI,
        "gone_full": "PS FI FI FI FI FI",
        "gone_partial": _HOLD,
        **_DESK,
    },
}
QTY = {"zero": (0, 10), "partial": (4, 10), "complete": (10, 10)}
# events that a terminal row refuses; every other event is a legal no-op on a terminal row
TERMINAL_REFUSES = {"cancel", "block", "reject", "expire", "uncertain"}


def _matrix_cases():
    for case, rows in EXPECTED.items():
        for ev, row in rows.items():
            for col, cell in zip(ACTIVE_COLS, row.split(), strict=True):
                yield case, ev, ABBR[col], cell
        for ev in EVENTS:
            for t in TERMINALS:
                yield case, ev, t, ("!" if ev in TERMINAL_REFUSES else "=")


def test_expected_matrix_is_complete():
    for case in QTY:
        assert set(EXPECTED[case]) == set(EVENTS), case
    cases = list(_matrix_cases())
    assert len(cases) == len(QTY) * len(EVENTS) * len(os_.ALL_STATUSES)


@pytest.mark.parametrize(("case", "ev", "status", "cell"), list(_matrix_cases()))
def test_status_event_matrix(case, ev, status, cell):
    filled, total = QTY[case]
    r = apply_broker_event(status, filled, total, EVENTS[ev])
    assert r.previous_status == status
    if cell == "!":
        assert not r.legal and r.new_status == status and not r.release_reservation
        return
    expected = status if cell == "=" else ABBR[cell]
    assert r.legal, r
    assert r.new_status == expected, r
    assert r.release_reservation == (status in os_.ACTIVE_STATUSES and expected in os_.TERMINAL_STATUSES)


# --- constants -------------------------------------------------------------------------------


def test_status_sets_match_store():
    assert set(store.ACTIVE_ORDER_STATUSES) | os_.PHASE2_NEW_ACTIVE_STATUSES == os_.ACTIVE_STATUSES
    assert set(store.TERMINAL_ORDER_STATUSES) == os_.TERMINAL_STATUSES
    assert not os_.ACTIVE_STATUSES & os_.TERMINAL_STATUSES
    assert set(TERMINALS) == os_.TERMINAL_STATUSES
    assert set(ABBR.values()) == os_.ALL_STATUSES


def test_ib_status_constants_match_installed_ib_async():
    order_mod = pytest.importorskip("ib_async.order")
    consts = {v for k, v in vars(order_mod.OrderStatus).items() if not k.startswith("_") and isinstance(v, str) and v}
    assert consts == os_.IB_ORDER_STATUSES
    assert os_.KNOWN_IB_STATUSES == set(IB_ALL)


def test_transition_table_shape():
    assert set(os_.TRANSITIONS) == os_.ALL_STATUSES
    for t in os_.TERMINAL_STATUSES:
        assert os_.TRANSITIONS[t] == {t}
    for s in os_.ALL_STATUSES:
        assert check_transition(s, s)
        assert os_.TRANSITIONS[s] <= os_.ALL_STATUSES
    assert os_.TRANSITIONS["CANCEL_REQUESTED"] == {"CANCEL_REQUESTED", "FILLED", "CANCELLED"}
    assert not check_transition("FILLED", "PARTIALLY_FILLED")
    assert not check_transition("CANCELLED", "SUBMITTED")
    assert not check_transition("SUBMITTED", "RECONCILE_NOT_FOUND")
    assert not check_transition("SUBMITTED", "BLOCKED")
    assert not check_transition("NOPE", "FILLED")
    assert not check_transition("SUBMITTED", "NOPE")


def test_predicates():
    for s in os_.ACTIVE_STATUSES:
        assert os_.is_active(s) and os_.holds_reservation(s) and not os_.is_terminal(s)
    for s in os_.TERMINAL_STATUSES:
        assert os_.is_terminal(s) and not os_.is_active(s) and not os_.holds_reservation(s)
    assert os_.holds_reservation("CANCEL_REQUESTED")
    assert not os_.is_active("PendingCancel") and not os_.is_terminal("")


# --- specific behaviours ------------------------------------------------------------------------


def test_cancel_request_sends_once_and_never_releases():
    r = apply_broker_event("SUBMITTED", 3, 10, EVENTS["cancel"])
    assert r.new_status == "CANCEL_REQUESTED" and r.send_cancel and not r.release_reservation
    again = apply_broker_event("CANCEL_REQUESTED", 3, 10, EVENTS["cancel"])
    assert again.legal and not again.send_cancel and not again.release_reservation


def test_working_status_does_not_undo_cancel_request():
    for s in ("Submitted", "PreSubmitted", "PendingSubmit", "ApiUpdate"):
        r = apply_broker_event("CANCEL_REQUESTED", 2, 10, EVENTS[f"ib:{s}"])
        assert r.new_status == "CANCEL_REQUESTED" and not r.release_reservation


def test_pending_cancel_maps_to_cancel_requested_not_submitted():
    assert map_ib_status("PendingCancel", "SUBMITTED", 0, 10) == "CANCEL_REQUESTED"


def test_fill_while_cancel_requested_is_recorded_and_keeps_reservation():
    r = apply_broker_event("CANCEL_REQUESTED", 5, 10, EVENTS["fill"])
    assert r.record_fill and r.new_status == "CANCEL_REQUESTED" and not r.release_reservation
    full = apply_broker_event("CANCEL_REQUESTED", 10, 10, EVENTS["fill"])
    assert full.record_fill and full.new_status == "FILLED" and full.release_reservation


@pytest.mark.parametrize("status", TERMINALS)
def test_late_fill_on_terminal_is_recorded_flagged_never_reopens(status):
    for filled in (0, 3, 10):
        r = apply_broker_event(status, filled, 10, EVENTS["fill"])
        assert r.legal and r.record_fill and r.needs_reconciliation
        assert r.new_status == status and not r.release_reservation


def test_broker_filled_without_recorded_fills_holds_and_flags():
    r = apply_broker_event("SUBMITTED", 0, 10, EVENTS["ib:Filled"])
    assert r.new_status == "SUBMITTED" and not r.release_reservation and r.needs_reconciliation
    assert map_ib_status("Filled", "SUBMITTED", 10, 10) == "FILLED"


def test_inactive_is_held_and_flagged_not_rejected():
    r = apply_broker_event("SUBMITTED", 0, 10, EVENTS["ib:Inactive"])
    assert r.new_status == "SUBMITTED" and r.legal and not r.release_reservation and r.needs_reconciliation


def test_not_listed_without_coverage_stays_and_flags():
    for s in ("PENDING_RECONCILE", "SUBMITTED", "PARTIALLY_FILLED", "CANCEL_REQUESTED"):
        for filled in (0, 4):
            r = apply_broker_event(s, filled, 10, EVENTS["gone_partial"])
            assert r.new_status == s and r.needs_reconciliation and not r.release_reservation


def test_not_listed_full_coverage_ends_pending_reconcile_with_fills():
    r = apply_broker_event("PENDING_RECONCILE", 4, 10, EVENTS["gone_full"])
    assert r.new_status == "CANCELLED" and r.release_reservation and not r.needs_reconciliation
    r0 = apply_broker_event("PENDING_RECONCILE", 0, 10, EVENTS["gone_full"])
    assert r0.new_status == "RECONCILE_NOT_FOUND" and r0.release_reservation


def test_not_listed_pending_send_is_no_evidence():
    r = apply_broker_event("PENDING_SEND", 0, 10, EVENTS["gone_full"])
    assert r.new_status == "PENDING_SEND" and not r.release_reservation


def test_terminal_broker_status_is_ignored_never_reopens():
    for t in TERMINALS:
        for s in IB_ALL:
            r = apply_broker_event(t, 4, 10, EVENTS[f"ib:{s}"])
            assert r.new_status == t and not r.release_reservation


@pytest.mark.parametrize(
    ("filled", "total"),
    [(11, 10), (-1, 10), (0, 0), (1.0, 10), (True, 10), (1, "10"), ("1", 10), (None, 10)],
)
def test_invalid_quantities_refused(filled, total):
    r = apply_broker_event("SUBMITTED", filled, total, EVENTS["fill"])
    assert not r.legal and r.new_status == "SUBMITTED" and not r.release_reservation and not r.record_fill
    assert map_ib_status("Submitted", "SUBMITTED", filled, total) is None


def test_unknown_inputs_refused_and_logged(caplog):
    with caplog.at_level(logging.WARNING, logger="event_desk.order_state"):
        bad = [
            apply_broker_event("SUBMITTED", 0, 10, BrokerEvent(os_.EV_BROKER_STATUS, broker_status="submitted")),
            apply_broker_event("SUBMITTED", 0, 10, BrokerEvent(os_.EV_BROKER_STATUS, broker_status=None)),
            apply_broker_event("SUBMITTED", 0, 10, BrokerEvent("TELEPORT")),
            apply_broker_event("SUBMITTED", 0, 10, "FILL"),  # type: ignore[arg-type]
            apply_broker_event("WEIRD", 0, 10, EVENTS["fill"]),
        ]
    for r in bad:
        assert not r.legal and not r.release_reservation and r.new_status == r.previous_status
    assert len([rec for rec in caplog.records if "refused" in rec.getMessage()]) == len(bad)
    assert map_ib_status("Bogus", "SUBMITTED", 0, 10) is None
    assert map_ib_status("Submitted", "WEIRD", 0, 10) is None


def test_desk_mark_uncertain_refused_on_cancel_requested_and_terminal():
    assert not apply_broker_event("CANCEL_REQUESTED", 0, 10, EVENTS["uncertain"]).legal
    assert not apply_broker_event("FILLED", 10, 10, EVENTS["uncertain"]).legal
    r = apply_broker_event("SUBMITTED", 0, 10, EVENTS["uncertain"])
    assert r.new_status == "PENDING_RECONCILE" and not r.release_reservation


# --- properties (exhaustive) ------------------------------------------------------------------


def _grid():
    for total in (1, 2, 3):
        for filled in range(total + 1):
            yield filled, total


def test_properties_exhaustive():
    for status, ev_name, (filled, total) in itertools.product(sorted(os_.ALL_STATUSES), sorted(EVENTS), list(_grid())):
        ev = EVENTS[ev_name]
        r = apply_broker_event(status, filled, total, ev)
        assert r.new_status in os_.ALL_STATUSES
        # terminal never becomes active (and never changes)
        if status in os_.TERMINAL_STATUSES:
            assert r.new_status == status and not r.release_reservation
        # refusal changes nothing
        if not r.legal:
            assert r.new_status == status and not r.release_reservation and not r.send_cancel
        else:
            assert check_transition(status, r.new_status)
        # release only on a legal active -> terminal move
        assert r.release_reservation == (r.legal and status in os_.ACTIVE_STATUSES and r.new_status in os_.TERMINAL_STATUSES)
        # the reservation is never released while the order can still fill
        if r.release_reservation:
            assert not os_.holds_reservation(r.new_status)
        # a cancel request never releases the reservation
        if ev.kind == os_.EV_CANCEL_REQUEST:
            assert not r.release_reservation
            assert r.new_status in (status, "CANCEL_REQUESTED")
        # a broker status that is not a confirmed terminal never releases, unless all shares are recorded
        if ev.kind == os_.EV_BROKER_STATUS and ev.broker_status not in ("Cancelled", "ApiCancelled") and filled < total:
            assert not r.release_reservation


def test_map_ib_status_never_reopens_terminal():
    for t, s, (filled, total) in itertools.product(TERMINALS, IB_ALL, list(_grid())):
        assert map_ib_status(s, t, filled, total) == t


def test_random_sequences_terminal_is_absorbing_and_release_once():
    rng = random.Random(20261217)
    names = sorted(EVENTS)
    for _ in range(2000):
        total = rng.randint(1, 5)
        filled = 0
        status = rng.choice(["PENDING_SEND", "PRE_SUBMITTED", "SUBMITTED", "PENDING_RECONCILE"])
        releases = 0
        ended = None
        for _step in range(12):
            ev = EVENTS[rng.choice(names)]
            if ev.kind == os_.EV_FILL:
                filled = min(total, filled + rng.randint(0, total))
            r = apply_broker_event(status, filled, total, ev)
            releases += r.release_reservation
            if ev.kind == os_.EV_CANCEL_REQUEST:
                assert not r.release_reservation
            if ended is not None:
                assert r.new_status == ended
            status = r.new_status
            if os_.is_terminal(status) and ended is None:
                ended = status
        # started active: the reservation is released exactly once iff the row ended
        assert releases == (1 if ended is not None else 0)
