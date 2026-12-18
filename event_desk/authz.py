"""Single trade-authorisation object for the event desk (Phase 1, P0 hardening).

Rules this module enforces (only-add safety; nothing here relaxes an existing check):

* The executor must only ever receive an ``AuthorizedTradeIntent``. Intents can only be
  built by :func:`issue`, which validates every field and fails closed.
* Only ``source_mode == "live"`` can be authorised. ``replay``, ``backfill``, ``manual`` and
  ``log_only`` records (and any unknown mode) can NEVER become an order authorisation.
* A BUY market-on-open (MKT/OPG) is never authorised; allowed shapes are listed in
  ``ALLOWED_ORDER_SHAPES``.
* :func:`verify_for_submit` re-checks the intent immediately before the broker call:
  kill switch, drawdown halt (unknown state is a refusal), the full field validation that
  :func:`issue` performs, expiry, config drift and an exact match against the persisted
  order row (including its ``source_mode`` and ``auth_id`` binding).
* Prices are ``Decimal`` (never float). All times are timezone-aware UTC.
* Phase 3 (section C): ``position_epoch`` carries the symbol's epoch token at issue ("ep:{SYM}:{n}" while held,
  "flat:{SYM}:{n}" while flat) for BUY and SELL. When the submit gate passes ``current_position_epoch``,
  :func:`verify_for_submit` compares it with ``positions.compare_tokens``: a BUY whose known token differs from the
  current token (or whose current token cannot be read) is refused (``POSITION_EPOCH_CHANGED``); a SELL is never
  refused by this check (a difference is only logged); a legacy label (an order_ref or "epoch:..." from before v3)
  or a missing token is unknown and refuses nothing by itself.

Construction guard, stated honestly: direct construction raises (private sentinel), copies
via ``dataclasses.replace`` are refused (seal), and ``verify_for_submit`` only accepts objects
recorded in a private registry populated inside :func:`issue`. This stops accidental or
indirect construction and post-issue field tampering via normal APIs. It does NOT defend
against hostile code running in the same process, which can reach any private name.

Pure module: stdlib only at import time, no I/O. The one event_desk import (``positions``, for the epoch token
comparison) is done lazily inside :func:`verify_for_submit`, only when a current token is passed.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import uuid
import weakref
from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

SOURCE_LIVE = "live"
NON_AUTHORIZING_SOURCES = frozenset({"replay", "backfill", "manual", "log_only"})

ALLOWED_ORDER_SHAPES = frozenset(
    {
        ("BUY", "LMT", "DAY"),
        ("SELL", "LMT", "DAY"),
        ("SELL", "MKT", "OPG"),
    }
)

ORDER_REF_PREFIX = "desk:"
CLOCK_TOLERANCE = dt.timedelta(seconds=5)
DEFAULT_CONFIG_SECTIONS = ("execution", "intraday", "llm.risk_review", "profitability", "downtime_backfill")

_ISSUE_TOKEN = object()  # only issue() passes this
_SEALED = object()  # marks an instance that passed __post_init__ via issue()
# Identity-keyed (not hash/eq-keyed: the dataclass hash changes if fields are tampered with).
_ISSUED: weakref.WeakValueDictionary = weakref.WeakValueDictionary()  # populated only inside issue()
_EPOCH_NOT_CHECKED = object()  # verify_for_submit default: the caller did not pass a current epoch token
logger = logging.getLogger(__name__)


class AuthorizationError(Exception):
    """Refusal to authorise or submit. ``code`` is a stable upper-snake string."""

    def __init__(self, code: str, message: str = "") -> None:
        self.code = code
        self.message = message or code
        super().__init__(f"{code}: {self.message}")


@dataclass(frozen=True, slots=True, weakref_slot=True)
class AuthorizedTradeIntent:
    auth_id: str
    order_ref: str
    intent_key: str
    symbol: str
    action: str
    quantity: int
    order_type: str
    tif: str
    limit_price: Decimal | None
    source_mode: str
    config_hash: str
    position_epoch: str | None
    snapshot_id: str
    quote_id: str | None
    risk_check_id: str
    issued_utc: dt.datetime
    expires_utc: dt.datetime
    _token: object = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self._token is not _ISSUE_TOKEN:
            raise AuthorizationError("NOT_ISSUED", "AuthorizedTradeIntent can only be created by authz.issue()")
        # Seal: copies via dataclasses.replace() carry _SEALED (not the issue token) and are refused.
        object.__setattr__(self, "_token", _SEALED)

    def to_record(self) -> dict[str, Any]:
        """JSON-safe dict for persistence/audit. There is deliberately no inverse constructor."""
        return {
            "auth_id": self.auth_id,
            "order_ref": self.order_ref,
            "intent_key": self.intent_key,
            "symbol": self.symbol,
            "action": self.action,
            "quantity": self.quantity,
            "order_type": self.order_type,
            "tif": self.tif,
            "limit_price": str(self.limit_price) if self.limit_price is not None else None,
            "source_mode": self.source_mode,
            "config_hash": self.config_hash,
            "position_epoch": self.position_epoch,
            "snapshot_id": self.snapshot_id,
            "quote_id": self.quote_id,
            "risk_check_id": self.risk_check_id,
            "issued_utc": self.issued_utc.isoformat(),
            "expires_utc": self.expires_utc.isoformat(),
        }


# ---------------------------------------------------------------- helpers


def _require_aware(name: str, value: Any) -> dt.datetime:
    if not isinstance(value, dt.datetime):
        raise AuthorizationError("INVALID_DATETIME", f"{name} must be a datetime")
    if value.tzinfo is None or value.utcoffset() is None:
        raise AuthorizationError("NAIVE_DATETIME", f"{name} must be timezone-aware UTC")
    return value.astimezone(dt.timezone.utc)


def _require_str(name: str, value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise AuthorizationError("MISSING_FIELD", f"{name} must be a non-empty string")
    return value


def _to_decimal(value: Any) -> Decimal | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise AuthorizationError("INVALID_LIMIT_PRICE", "limit_price must not be bool")
    try:
        return value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise AuthorizationError("INVALID_LIMIT_PRICE", f"limit_price not numeric: {value!r}") from exc


def _check_shape(action: str, order_type: str, tif: str) -> None:
    if (action, order_type, tif) == ("BUY", "MKT", "OPG"):
        raise AuthorizationError("BUY_MARKET_ON_OPEN_FORBIDDEN", "BUY MKT/OPG (uncapped market-on-open) is never authorised")
    if (action, order_type, tif) not in ALLOWED_ORDER_SHAPES:
        raise AuthorizationError("ORDER_SHAPE_NOT_ALLOWED", f"order shape {(action, order_type, tif)} not allowed")


def _validate_fields(
    *,
    order_ref: Any,
    intent_key: Any,
    symbol: Any,
    action: Any,
    quantity: Any,
    order_type: Any,
    tif: Any,
    limit_price: Any,
    source_mode: Any,
    config_hash: Any,
    position_epoch: Any,
    snapshot_id: Any,
    quote_id: Any,
    risk_check_id: Any,
) -> Decimal | None:
    """The one field validation shared by issue() and verify_for_submit(). Returns the Decimal price."""
    if source_mode != SOURCE_LIVE:
        raise AuthorizationError("SOURCE_NOT_AUTHORIZING", f"source_mode {source_mode!r} can never authorise an order")

    _require_str("order_ref", order_ref)
    if not order_ref.startswith(ORDER_REF_PREFIX):
        raise AuthorizationError("INVALID_ORDER_REF", f"order_ref must start with {ORDER_REF_PREFIX!r}")
    for name, value in (
        ("intent_key", intent_key),
        ("symbol", symbol),
        ("action", action),
        ("order_type", order_type),
        ("tif", tif),
        ("config_hash", config_hash),
        ("snapshot_id", snapshot_id),
        ("risk_check_id", risk_check_id),
    ):
        _require_str(name, value)

    _check_shape(action, order_type, tif)

    if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity < 1:
        raise AuthorizationError("INVALID_QUANTITY", f"quantity must be int >= 1, got {quantity!r}")

    price = _to_decimal(limit_price)
    if order_type == "LMT":
        if price is None or not price.is_finite() or price <= 0:
            raise AuthorizationError("INVALID_LIMIT_PRICE", f"LMT needs finite limit_price > 0, got {limit_price!r}")
        if not isinstance(quote_id, str) or not quote_id.strip():
            raise AuthorizationError("QUOTE_REQUIRED", "LMT intent requires a quote_id")
    else:  # MKT
        if price is not None:
            raise AuthorizationError("INVALID_LIMIT_PRICE", "MKT order must not carry a limit_price")
        if quote_id is not None and (not isinstance(quote_id, str) or not quote_id.strip()):
            raise AuthorizationError("MISSING_FIELD", "quote_id, if given, must be a non-empty string")

    if action == "SELL":
        if not isinstance(position_epoch, str) or not position_epoch.strip():
            raise AuthorizationError("POSITION_EPOCH_REQUIRED", "SELL intent requires a position_epoch")
    elif position_epoch is not None and (not isinstance(position_epoch, str) or not position_epoch.strip()):
        raise AuthorizationError("MISSING_FIELD", "position_epoch, if given, must be a non-empty string")
    return price


def _validate_intent(intent: AuthorizedTradeIntent) -> None:
    """Re-run issue()'s validation on an existing intent (catches post-issue tampering)."""
    _require_str("auth_id", intent.auth_id)
    if intent.limit_price is not None and not isinstance(intent.limit_price, Decimal):
        raise AuthorizationError("INVALID_LIMIT_PRICE", "stored limit_price must be Decimal")
    _validate_fields(
        order_ref=intent.order_ref,
        intent_key=intent.intent_key,
        symbol=intent.symbol,
        action=intent.action,
        quantity=intent.quantity,
        order_type=intent.order_type,
        tif=intent.tif,
        limit_price=intent.limit_price,
        source_mode=intent.source_mode,
        config_hash=intent.config_hash,
        position_epoch=intent.position_epoch,
        snapshot_id=intent.snapshot_id,
        quote_id=intent.quote_id,
        risk_check_id=intent.risk_check_id,
    )
    issued = _require_aware("issued_utc", intent.issued_utc)
    expires = _require_aware("expires_utc", intent.expires_utc)
    if not expires > issued:
        raise AuthorizationError("INTENT_INVALID", "expires_utc must be after issued_utc")


# ---------------------------------------------------------------- public API


def compute_config_hash(cfg: Mapping, sections: tuple[str, ...] = DEFAULT_CONFIG_SECTIONS) -> str:
    """sha256 of canonical JSON of the risk-relevant config sections (missing section -> null)."""
    picked: dict[str, Any] = {}
    for sec in sections:
        node: Any = cfg
        for part in sec.split("."):
            if isinstance(node, Mapping) and part in node:
                node = node[part]
            else:
                node = None
                break
        picked[sec] = node
    blob = json.dumps(picked, sort_keys=True, separators=(",", ":"), ensure_ascii=True, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def issue(
    *,
    order_ref: str,
    intent_key: str,
    symbol: str,
    action: str,
    quantity: int,
    order_type: str,
    tif: str,
    limit_price: Decimal | None,
    source_mode: str,
    config_hash: str,
    position_epoch: str | None,
    snapshot_id: str,
    quote_id: str | None,
    risk_check_id: str,
    now_utc: dt.datetime,
    ttl_seconds: float,
) -> AuthorizedTradeIntent:
    """Validate everything and build an intent. Any doubt -> AuthorizationError (fail closed)."""
    price = _validate_fields(
        order_ref=order_ref,
        intent_key=intent_key,
        symbol=symbol,
        action=action,
        quantity=quantity,
        order_type=order_type,
        tif=tif,
        limit_price=limit_price,
        source_mode=source_mode,
        config_hash=config_hash,
        position_epoch=position_epoch,
        snapshot_id=snapshot_id,
        quote_id=quote_id,
        risk_check_id=risk_check_id,
    )
    issued = _require_aware("now_utc", now_utc)
    if isinstance(ttl_seconds, bool) or not isinstance(ttl_seconds, (int, float)) or not (ttl_seconds > 0) or ttl_seconds == float("inf"):
        raise AuthorizationError("INVALID_TTL", f"ttl_seconds must be finite > 0, got {ttl_seconds!r}")
    expires = issued + dt.timedelta(seconds=ttl_seconds)

    intent = AuthorizedTradeIntent(
        auth_id=f"auth_{uuid.uuid4().hex}",
        order_ref=order_ref,
        intent_key=intent_key,
        symbol=symbol,
        action=action,
        quantity=quantity,
        order_type=order_type,
        tif=tif,
        limit_price=price,
        source_mode=source_mode,
        config_hash=config_hash,
        position_epoch=position_epoch,
        snapshot_id=snapshot_id,
        quote_id=quote_id,
        risk_check_id=risk_check_id,
        issued_utc=issued,
        expires_utc=expires,
        _token=_ISSUE_TOKEN,
    )
    _ISSUED[id(intent)] = intent
    return intent


def _row_mismatch(field_name: str, want: Any, got: Any) -> AuthorizationError:
    return AuthorizationError("ORDER_ROW_MISMATCH", f"order_row.{field_name}={got!r} does not match intent {want!r}")


def verify_for_submit(
    intent: AuthorizedTradeIntent,
    *,
    now_utc: dt.datetime,
    kill_switch_active: bool | None,
    drawdown_halted: bool | None,
    current_config_hash: str,
    order_row: Mapping | None,
    require_row_binding: bool = True,
    current_position_epoch: Any = _EPOCH_NOT_CHECKED,
) -> None:
    """Last check right before the broker call. Returns None or raises AuthorizationError.

    ``require_row_binding`` (default True): the order row must carry ``source_mode == "live"``
    and ``auth_id == intent.auth_id``. When False, those keys are still checked if present.

    ``current_position_epoch`` (Phase 3): the symbol's epoch token now (None when it cannot be read). When passed,
    the intent's token is compared with ``positions.compare_tokens``: BUY refused on a change (POSITION_EPOCH_CHANGED),
    SELL only logged. ibkr.PaperExecutor always passes it.
    """
    # Kill switch first; anything other than exactly False is a refusal.
    if kill_switch_active is True:
        raise AuthorizationError("KILL_SWITCH", "kill switch active")
    if kill_switch_active is not False:
        raise AuthorizationError("STATE_UNKNOWN", f"kill switch state unknown ({kill_switch_active!r})")
    if drawdown_halted is True:
        raise AuthorizationError("DRAWDOWN_HALT", "drawdown halt active")
    if drawdown_halted is not False:
        raise AuthorizationError("STATE_UNKNOWN", f"drawdown halt state unknown ({drawdown_halted!r})")

    if not isinstance(intent, AuthorizedTradeIntent) or getattr(intent, "_token", None) is not _SEALED:
        raise AuthorizationError("NOT_ISSUED", "not an issued AuthorizedTradeIntent")
    if _ISSUED.get(id(intent)) is not intent:
        raise AuthorizationError("NOT_ISSUED", "intent was not produced by authz.issue()")

    # Full re-validation (defence against post-issue tampering).
    _validate_intent(intent)

    now = _require_aware("now_utc", now_utc)
    if not now < intent.expires_utc:
        raise AuthorizationError("EXPIRED", f"intent expired at {intent.expires_utc.isoformat()}")
    if now < intent.issued_utc - CLOCK_TOLERANCE:
        raise AuthorizationError("CLOCK_SKEW", f"now {now.isoformat()} is before issue time {intent.issued_utc.isoformat()}")

    if not isinstance(current_config_hash, str) or current_config_hash != intent.config_hash:
        raise AuthorizationError("CONFIG_CHANGED", "risk-relevant config changed since authorisation")

    if not isinstance(order_row, Mapping):
        raise AuthorizationError("ORDER_ROW_MISMATCH", "order_row missing or not a mapping")
    if order_row.get("status") != "PENDING_SEND":
        raise AuthorizationError("ORDER_NOT_PENDING_SEND", f"order status is {order_row.get('status')!r}")
    if order_row.get("is_replay"):
        raise AuthorizationError("REPLAY_ORDER", "replay order rows never submit")

    if require_row_binding:
        for key in ("source_mode", "auth_id"):
            if key not in order_row:
                raise AuthorizationError("ORDER_ROW_MISMATCH", f"order_row lacks binding column {key!r}")
    if "source_mode" in order_row and order_row.get("source_mode") != SOURCE_LIVE:
        raise AuthorizationError("SOURCE_NOT_AUTHORIZING", f"order_row.source_mode={order_row.get('source_mode')!r}")
    if "auth_id" in order_row and order_row.get("auth_id") != intent.auth_id:
        raise _row_mismatch("auth_id", intent.auth_id, order_row.get("auth_id"))

    for name in ("order_ref", "intent_key", "symbol", "action", "order_type", "tif"):
        if order_row.get(name) != getattr(intent, name):
            raise _row_mismatch(name, getattr(intent, name), order_row.get(name))

    row_qty = order_row.get("quantity")
    try:
        qty_ok = not isinstance(row_qty, bool) and row_qty is not None and Decimal(str(row_qty)) == Decimal(intent.quantity)
    except (InvalidOperation, ValueError, TypeError):
        qty_ok = False
    if not qty_ok:
        raise _row_mismatch("quantity", intent.quantity, row_qty)

    row_px = order_row.get("limit_price")
    if intent.limit_price is None:
        if row_px is not None:
            raise _row_mismatch("limit_price", None, row_px)
    else:
        try:
            px_ok = row_px is not None and not isinstance(row_px, bool) and Decimal(str(row_px)) == intent.limit_price
        except (InvalidOperation, ValueError, TypeError):
            px_ok = False
        if not px_ok:
            raise _row_mismatch("limit_price", str(intent.limit_price), row_px)

    if current_position_epoch is not _EPOCH_NOT_CHECKED:
        from event_desk import positions  # lazy: keeps this module stdlib-only at import time

        refuse, note = positions.compare_tokens(intent.position_epoch, current_position_epoch, intent.action)
        if refuse:
            raise AuthorizationError("POSITION_EPOCH_CHANGED", note)
        if intent.position_epoch != current_position_epoch:
            logger.warning("order %s: %s", intent.order_ref, note)
