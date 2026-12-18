"""Plan update of a held position from an AI HOLD on a time exit (user decision 2026-12-18), as pure functions.

When a POSITION_EXIT research run triggered by EOD_EXIT or TIME_STOP ends in HOLD for the event's own symbol, that HOLD
may request a new plan through two EXPLICIT optional decision fields, "new_holding_days" and "new_stop_pct" (prompt v3.8).
The HOLD's ordinary "holding_days" / "stop_pct" are never read as a plan (the prompt's JSON template shows
"holding_days": 1 and a model copies it). llm.validate carries the two fields through raw, so the strict per-field rules
below decide. This module only decides whether the requested values are acceptable; the worker (event_desk/worker.py)
decides whether a plan update is allowed at all (trigger, symbol, price reasons, lease, snapshot, replay / redo /
--no-submit), computes the last planned days (event_desk/exits.py) and the store records it.

Nothing here touches the database, the broker, the clock or the network. Standard library and Decimal only.

Rules (revised contract R1 / R3):
* Absent or null (None) = not requested. Any other value is a request, and a bad value refuses THAT FIELD ONLY (the other
  field can still apply; the HOLD itself always stands): a bool, a string, a container, NaN, infinity, zero or a
  negative value, and for new_holding_days a fraction.
* new_holding_days: an integer 1 <= n <= max_plan_extension_days, counted from the review's New York date (day 1). It is
  accepted only when, after it, the time reason the review answered is no longer due (W2): the resulting effective last
  planned day (any earlier cap, e.g. the inverse cap from the entry, kept) is strictly LATER than the current effective
  one AND on or after the review's anchor day (strictly after it on an EOD_EXIT review, where the anchor day itself is
  the day the pre-close exit is due). 1 on an EOD_EXIT review is therefore "no update"; on a TIME_STOP review 1 moves an
  already-passed last day to today and is an update; moving one past day to another past day (an inverse fund already
  beyond its cap) is refused. When a day cannot be computed the field is refused.
* new_stop_pct: a finite number 0 < new < the position's current effective stop_pct (strictly tighter). Equal or wider is
  refused (the current stop is kept); a valid holding update still applies.
* At most max_plan_updates accepted updates per entry; further ones are refused as a whole. max_plan_updates = 0 is the
  OFF SWITCH: every plan update is refused (the HOLD stands and is counted; rows accepted earlier keep applying).
"""

from __future__ import annotations

import datetime as dt
import math
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

CONFIG_SECTION = "profitability"  # the two keys live in [profitability] of desk.toml
KEY_MAX_EXTENSION_DAYS = "max_plan_extension_days"
KEY_MAX_UPDATES = "max_plan_updates"
DEFAULT_MAX_EXTENSION_DAYS = 3
DEFAULT_MAX_UPDATES = 3

# the two explicit decision fields of a HOLD that request a plan update (R1); nothing else is ever read as a plan
FIELD_HOLDING_DAYS = "new_holding_days"
FIELD_STOP_PCT = "new_stop_pct"
PLAN_FIELDS = (FIELD_HOLDING_DAYS, FIELD_STOP_PCT)

EOD_EXIT = "EOD_EXIT"
TIME_STOP = "TIME_STOP"
TIME_REASONS = frozenset({EOD_EXIT, TIME_STOP})
# a price exit reason (exit_incident.PRICE_REASONS): while one is true / recorded today, no plan update applies (R4)
PRICE_REASONS = frozenset({"STOP_LOSS", "TRAILING_STOP", "TAKE_PROFIT"})

_SHOW_CHARS = 40  # a hostile raw value is shown cut to this many characters in a refusal / log line


@dataclass(frozen=True)
class PlanLimits:
    max_extension_days: int = DEFAULT_MAX_EXTENSION_DAYS
    max_updates: int = DEFAULT_MAX_UPDATES


@dataclass(frozen=True)
class PlanDecision:
    """holding_days / stop_pct: the accepted new values (None = that field is not updated). refusals: why a requested
    field (or the whole update) was not accepted. requested: the HOLD asked for any change at all."""

    holding_days: int | None = None
    stop_pct: Decimal | None = None
    refusals: tuple[str, ...] = ()
    requested: bool = False

    @property
    def accepted(self) -> bool:
        return self.holding_days is not None or self.stop_pct is not None


def _positive_int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, float) and math.isfinite(value) and value.is_integer() and value > 0:
        return int(value)
    return None


def _non_negative_int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int) and value == 0:
        return 0
    if isinstance(value, float) and value == 0:
        return 0
    return _positive_int(value)


def load_limits(section: object) -> tuple[PlanLimits, list[str]]:
    """PlanLimits from the [profitability] table (or None). Missing keys take the defaults; a present value that is not
    valid takes the default and is named in the returned error list (settings.load logs it; never raises).
    max_plan_extension_days must be a positive integer; max_plan_updates a non-negative integer, 0 = the off switch
    (no plan update is ever accepted)."""
    errors: list[str] = []
    sec = section if isinstance(section, dict) else {}
    values: dict[str, int] = {}
    for key, attr, default, parse, kind in (
        (KEY_MAX_EXTENSION_DAYS, "max_extension_days", DEFAULT_MAX_EXTENSION_DAYS, _positive_int, "a positive integer"),
        (KEY_MAX_UPDATES, "max_updates", DEFAULT_MAX_UPDATES, _non_negative_int, "an integer >= 0 (0 = off)"),
    ):
        if key not in sec:
            values[attr] = default
            continue
        parsed = parse(sec[key])
        if parsed is None:
            errors.append(f"[{CONFIG_SECTION}] {key} must be {kind}, got {sec[key]!r}; default {default} used")
            parsed = default
        values[attr] = parsed
    return PlanLimits(**values), errors


def show(value: object) -> str:
    """repr of a raw model value, cut to a short length (a refusal or log line never carries a huge string)."""
    try:
        text = repr(value)
    except Exception:  # noqa: BLE001 - a hostile object must never break the refusal path
        text = f"<{type(value).__name__}>"
    return text if len(text) <= _SHOW_CHARS else text[:_SHOW_CHARS] + "..."


def is_requested(raw_holding_days: object, raw_stop_pct: object) -> bool:
    """False only when both fields are absent / null: a plain HOLD that changes nothing (exactly as before this feature).
    0, False, "" and every other value are a request (refused by the field rules)."""
    return raw_holding_days is not None or raw_stop_pct is not None


def requested_in(decision: object) -> bool:
    """A decision dict requests a plan update (either explicit field present and not null)."""
    if not isinstance(decision, dict):
        return False
    return is_requested(decision.get(FIELD_HOLDING_DAYS), decision.get(FIELD_STOP_PCT))


def _to_decimal(value: object) -> Decimal | None:
    """A finite Decimal from an int / float / Decimal; None for a bool, anything else, NaN or infinity."""
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        return None
    try:
        d = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return d if d.is_finite() else None


def _holding(
    raw: object,
    limits: PlanLimits,
    current_last_day: dt.date | None,
    last_day_for: Callable[[int], dt.date | None] | None,
    anchor_day: dt.date | None,
    reason_code: str,
) -> tuple[int | None, str | None]:
    if raw is None:
        return None, None
    d = _to_decimal(raw)
    if d is None:
        return None, f"{FIELD_HOLDING_DAYS} {show(raw)} is not a finite number; ignored"
    if d != d.to_integral_value():
        return None, f"{FIELD_HOLDING_DAYS} {show(raw)} is not a whole number of trading days; ignored"
    n = int(d)
    if not (1 <= n <= limits.max_extension_days):
        return None, f"{FIELD_HOLDING_DAYS} {n} is outside 1-{limits.max_extension_days}; ignored"
    try:
        new_last = last_day_for(n) if last_day_for is not None else None
    except Exception:  # noqa: BLE001 - a calendar error refuses the field, never the HOLD
        new_last = None
    if not isinstance(current_last_day, dt.date) or not isinstance(new_last, dt.date):
        return (
            None,
            f"{FIELD_HOLDING_DAYS} {n}: the current or the new last planned day cannot be computed; no holding update",
        )
    if new_last <= current_last_day:
        return None, (
            f"{FIELD_HOLDING_DAYS} {n} gives last planned day {new_last.isoformat()}, not later than the current "
            f"{current_last_day.isoformat()}; no holding update"
        )
    # W2: after the update the time reason must no longer be due. TIME_STOP is not due while the last planned day is on
    # or after the anchor day; EOD_EXIT is due ON the last planned day, so it must be after the anchor day.
    if not isinstance(anchor_day, dt.date):
        return None, f"{FIELD_HOLDING_DAYS} {n}: the review's anchor day is unknown; no holding update"
    if new_last < anchor_day or (reason_code == EOD_EXIT and new_last <= anchor_day):
        return None, (
            f"{FIELD_HOLDING_DAYS} {n} gives last planned day {new_last.isoformat()}, so the {reason_code} of "
            f"{anchor_day.isoformat()} would still be due (a cap applies); no holding update"
        )
    return n, None


def _stop(raw: object, current_stop_pct: object) -> tuple[Decimal | None, str | None]:
    if raw is None:
        return None, None
    new = _to_decimal(raw)
    if new is None:
        return None, f"{FIELD_STOP_PCT} {show(raw)} is not a finite number; the current stop is kept"
    if new <= 0:
        return None, f"{FIELD_STOP_PCT} {new} must be > 0; the current stop is kept"
    cur = _to_decimal(current_stop_pct)
    if cur is None or cur <= 0:
        return (
            None,
            f"{FIELD_STOP_PCT} {new} cannot be checked against the current stop {show(current_stop_pct)}; the current stop is kept",
        )
    if new > cur:
        return None, f"{FIELD_STOP_PCT} {new} is wider than the current stop {cur}; the current stop is kept"
    if new == cur:
        return None, f"{FIELD_STOP_PCT} {new} equals the current stop; no stop update"
    return new, None


def evaluate(
    *,
    reason_code: str,
    raw_holding_days: object,
    raw_stop_pct: object,
    current_stop_pct: object,
    accepted_so_far: int,
    limits: PlanLimits | None = None,
    current_last_day: dt.date | None = None,
    last_day_for: Callable[[int], dt.date | None] | None = None,
    anchor_day: dt.date | None = None,
) -> PlanDecision:
    """Accept or refuse the two explicit plan fields of one HOLD (see the module docstring). Never raises.

    current_last_day: the position's current effective last planned day; last_day_for(n): the effective last planned day
    a new_holding_days of n would give (counted from the review's New York date, any cap that applied before kept);
    anchor_day: the review's New York trading day (day 1). A holding update without an anchor_day is refused."""
    lim = limits if isinstance(limits, PlanLimits) else PlanLimits()
    if not is_requested(raw_holding_days, raw_stop_pct):
        return PlanDecision()
    if reason_code not in TIME_REASONS:
        return PlanDecision(
            refusals=(
                f"a plan update is only read on an EOD_EXIT or TIME_STOP review, not {show(reason_code)}",
            ),
            requested=True,
        )
    if isinstance(accepted_so_far, bool) or not isinstance(accepted_so_far, int) or accepted_so_far < 0:
        return PlanDecision(
            refusals=(f"accepted update count unusable: {show(accepted_so_far)}",), requested=True
        )
    if accepted_so_far >= lim.max_updates:
        return PlanDecision(
            refusals=(
                f"this entry already has {accepted_so_far} plan update(s), the maximum is {lim.max_updates}",
            ),
            requested=True,
        )
    days, why_days = _holding(raw_holding_days, lim, current_last_day, last_day_for, anchor_day, reason_code)
    stop, why_stop = _stop(raw_stop_pct, current_stop_pct)
    refusals = tuple(r for r in (why_days, why_stop) if r)
    return PlanDecision(holding_days=days, stop_pct=stop, refusals=refusals, requested=True)
