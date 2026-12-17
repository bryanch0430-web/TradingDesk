"""Offline tests for event_desk.authz (pure module; no network, no broker, no DB)."""

from __future__ import annotations

import copy
import dataclasses
import datetime as dt
import json
from decimal import Decimal

import pytest

from event_desk import authz
from event_desk.authz import AuthorizationError, AuthorizedTradeIntent

NOW = dt.datetime(2026, 12, 17, 15, 0, tzinfo=dt.timezone.utc)
CFG = {
    "execution": {"paper_account": "DU000", "fail_closed": True, "max_symbol_pct": 10},
    "intraday": {"cancel_after_s": 90},
    "llm": {"risk_review": {"enabled": True}, "model": "x"},
    "profitability": {"min_edge_bps": 5},
    "downtime_backfill": {"enabled": False},
}
CFG_HASH = authz.compute_config_hash(CFG)


def _kwargs(**over):
    base = dict(
        order_ref="desk:r1:SOXL:BUY",
        intent_key="evt1:SOXL:BUY",
        symbol="SOXL",
        action="BUY",
        quantity=10,
        order_type="LMT",
        tif="DAY",
        limit_price=Decimal("25.10"),
        source_mode="live",
        config_hash=CFG_HASH,
        position_epoch=None,
        snapshot_id="snap1",
        quote_id="q1",
        risk_check_id="risk1",
        now_utc=NOW,
        ttl_seconds=60,
    )
    base.update(over)
    return base


SELL_LMT = dict(order_ref="desk:r1:SOXL:SELL", intent_key="evt1:SOXL:SELL", action="SELL", position_epoch="ep1")
SELL_MOO = dict(SELL_LMT, order_type="MKT", tif="OPG", limit_price=None, quote_id=None)


def _row(intent: AuthorizedTradeIntent, **over):
    row = {
        "order_ref": intent.order_ref,
        "intent_key": intent.intent_key,
        "symbol": intent.symbol,
        "action": intent.action,
        "quantity": intent.quantity,
        "order_type": intent.order_type,
        "tif": intent.tif,
        "limit_price": str(intent.limit_price) if intent.limit_price is not None else None,
        "status": "PENDING_SEND",
        "is_replay": 0,
        "source_mode": "live",
        "auth_id": intent.auth_id,
    }
    row.update(over)
    return row


def _verify(intent, **over):
    kw = dict(
        now_utc=NOW + dt.timedelta(seconds=1),
        kill_switch_active=False,
        drawdown_halted=False,
        current_config_hash=CFG_HASH,
    )
    kw.update(over)
    if "order_row" not in kw:
        kw["order_row"] = _row(intent)
    authz.verify_for_submit(intent, **kw)


def _code(fn, *a, **kw):
    with pytest.raises(AuthorizationError) as ei:
        fn(*a, **kw)
    return ei.value.code


# ---------------------------------------------------------------- positive


@pytest.mark.parametrize("over", [{}, SELL_LMT, SELL_MOO], ids=["buy_lmt_day", "sell_lmt_day", "sell_mkt_opg"])
def test_allowed_shapes_issue_and_verify(over):
    intent = authz.issue(**_kwargs(**over))
    assert isinstance(intent, AuthorizedTradeIntent)
    assert intent.auth_id.startswith("auth_")
    assert intent.expires_utc == NOW + dt.timedelta(seconds=60)
    _verify(intent)


def test_limit_price_coerced_to_decimal_and_text_row_matches():
    intent = authz.issue(**_kwargs(limit_price="25.1"))
    assert intent.limit_price == Decimal("25.1") and isinstance(intent.limit_price, Decimal)
    _verify(intent, order_row=_row(intent, limit_price="25.100", quantity="10"))


def test_to_record_json_safe():
    intent = authz.issue(**_kwargs())
    rec = intent.to_record()
    json.dumps(rec)
    assert rec["limit_price"] == "25.10"
    assert rec["issued_utc"] == NOW.isoformat()
    assert "_token" not in rec
    assert not hasattr(authz, "rehydrate")


def test_non_utc_aware_time_normalised_to_utc():
    tz8 = dt.timezone(dt.timedelta(hours=8))
    intent = authz.issue(**_kwargs(now_utc=NOW.astimezone(tz8)))
    assert intent.issued_utc.utcoffset() == dt.timedelta(0)
    assert intent.issued_utc == NOW


# ---------------------------------------------------------------- issue refusals


def test_buy_mkt_opg_forbidden():
    assert _code(authz.issue, **_kwargs(order_type="MKT", tif="OPG", limit_price=None, quote_id=None)) == "BUY_MARKET_ON_OPEN_FORBIDDEN"


@pytest.mark.parametrize(
    "shape",
    [("BUY", "MKT", "DAY"), ("SELL", "MKT", "DAY"), ("BUY", "LMT", "OPG"), ("BUY", "LMT", "GTC"), ("SSHORT", "LMT", "DAY"), ("buy", "LMT", "DAY")],
)
def test_other_shapes_refused(shape):
    a, t, tif = shape
    kw = _kwargs(action=a, order_type=t, tif=tif, position_epoch="ep1")
    if t == "MKT":
        kw.update(limit_price=None)
    assert _code(authz.issue, **kw) == "ORDER_SHAPE_NOT_ALLOWED"


@pytest.mark.parametrize("mode", sorted(authz.NON_AUTHORIZING_SOURCES) + ["LIVE", "", None, "paper"])
def test_non_live_sources_never_authorise(mode):
    assert _code(authz.issue, **_kwargs(source_mode=mode)) == "SOURCE_NOT_AUTHORIZING"


def test_direct_construction_refused():
    good = authz.issue(**_kwargs())
    fields = {f.name: getattr(good, f.name) for f in dataclasses.fields(good) if f.name != "_token"}
    assert _code(AuthorizedTradeIntent, **fields) == "NOT_ISSUED"
    assert _code(AuthorizedTradeIntent, **fields, _token=object()) == "NOT_ISSUED"


def test_dataclasses_replace_refused():
    good = authz.issue(**_kwargs())
    assert _code(dataclasses.replace, good, quantity=1000) == "NOT_ISSUED"


def test_forged_instance_refused_by_verify():
    good = authz.issue(**_kwargs())
    forged = object.__new__(AuthorizedTradeIntent)
    for f in dataclasses.fields(good):
        object.__setattr__(forged, f.name, getattr(good, f.name) if f.name != "_token" else object())
    assert _code(_verify, forged, order_row=_row(good)) == "NOT_ISSUED"
    assert _code(_verify, good.to_record(), order_row=_row(good)) == "NOT_ISSUED"
    # copies are not in the issue registry: refused even though they carry the seal
    assert _code(_verify, copy.copy(good), order_row=_row(good)) == "NOT_ISSUED"
    assert _code(_verify, copy.deepcopy(good), order_row=_row(good)) == "NOT_ISSUED"
    _verify(good)


def test_registry_rejects_sealed_object_never_issued():
    good = authz.issue(**_kwargs())
    clone = object.__new__(AuthorizedTradeIntent)
    for f in dataclasses.fields(good):
        object.__setattr__(clone, f.name, getattr(good, f.name))  # carries _SEALED too
    assert _code(_verify, clone, order_row=_row(good)) == "NOT_ISSUED"


# ---------------------------------------------------------------- post-issue tampering


@pytest.mark.parametrize(
    "over,field_name,value,code",
    [
        ({}, "quantity", 0, "INVALID_QUANTITY"),
        ({}, "quantity", True, "INVALID_QUANTITY"),
        ({}, "quantity", 10.0, "INVALID_QUANTITY"),
        ({}, "limit_price", 25.1, "INVALID_LIMIT_PRICE"),
        ({}, "limit_price", Decimal("-1"), "INVALID_LIMIT_PRICE"),
        ({}, "limit_price", Decimal("NaN"), "INVALID_LIMIT_PRICE"),
        ({}, "limit_price", None, "INVALID_LIMIT_PRICE"),
        ({}, "quote_id", None, "QUOTE_REQUIRED"),
        ({}, "source_mode", "replay", "SOURCE_NOT_AUTHORIZING"),
        ({}, "source_mode", "backfill", "SOURCE_NOT_AUTHORIZING"),
        ({}, "order_ref", "other:r1", "INVALID_ORDER_REF"),
        ({}, "auth_id", "", "MISSING_FIELD"),
        ({}, "snapshot_id", "", "MISSING_FIELD"),
        ({}, "risk_check_id", None, "MISSING_FIELD"),
        ({}, "order_type", "MKT", "ORDER_SHAPE_NOT_ALLOWED"),
        ({}, "tif", "OPG", "ORDER_SHAPE_NOT_ALLOWED"),
        ({}, "issued_utc", NOW.replace(tzinfo=None), "NAIVE_DATETIME"),
        ({}, "expires_utc", NOW, "INTENT_INVALID"),
        ({}, "expires_utc", NOW - dt.timedelta(seconds=1), "INTENT_INVALID"),
        (SELL_LMT, "position_epoch", None, "POSITION_EPOCH_REQUIRED"),
        (SELL_MOO, "action", "BUY", "BUY_MARKET_ON_OPEN_FORBIDDEN"),
        (SELL_MOO, "limit_price", Decimal("1"), "INVALID_LIMIT_PRICE"),
    ],
)
def test_tampered_intent_refused(over, field_name, value, code):
    intent = authz.issue(**_kwargs(**over))
    row = _row(intent)
    object.__setattr__(intent, field_name, value)  # bypass frozen to simulate tampering
    assert _code(_verify, intent, order_row=row) == code


# ---------------------------------------------------------------- order-row binding


def test_row_binding_required_by_default():
    intent = authz.issue(**_kwargs())
    for key in ("source_mode", "auth_id"):
        row = _row(intent)
        del row[key]
        assert _code(_verify, intent, order_row=row) == "ORDER_ROW_MISMATCH"


@pytest.mark.parametrize("mode", ["replay", "backfill", "manual", "log_only", None, "LIVE"])
def test_row_source_mode_must_be_live(mode):
    intent = authz.issue(**_kwargs())
    assert _code(_verify, intent, order_row=_row(intent, source_mode=mode)) == "SOURCE_NOT_AUTHORIZING"
    assert _code(_verify, intent, order_row=_row(intent, source_mode=mode), require_row_binding=False) == "SOURCE_NOT_AUTHORIZING"


@pytest.mark.parametrize("aid", ["auth_other", "", None])
def test_row_auth_id_must_match(aid):
    intent = authz.issue(**_kwargs())
    assert _code(_verify, intent, order_row=_row(intent, auth_id=aid)) == "ORDER_ROW_MISMATCH"
    assert _code(_verify, intent, order_row=_row(intent, auth_id=aid), require_row_binding=False) == "ORDER_ROW_MISMATCH"


def test_row_binding_optional_when_disabled():
    intent = authz.issue(**_kwargs())
    row = _row(intent)
    del row["source_mode"], row["auth_id"]
    _verify(intent, order_row=row, require_row_binding=False)


@pytest.mark.parametrize("ref", ["r1:SOXL:BUY", "DESK:r1", " desk:r1", ""])
def test_order_ref_prefix(ref):
    assert _code(authz.issue, **_kwargs(order_ref=ref)) in {"INVALID_ORDER_REF", "MISSING_FIELD"}


@pytest.mark.parametrize("qty", [0, -1, True, False, 1.0, "10", None])
def test_invalid_quantity(qty):
    assert _code(authz.issue, **_kwargs(quantity=qty)) == "INVALID_QUANTITY"


@pytest.mark.parametrize("px", [None, 0, -1, Decimal("0"), float("nan"), float("inf"), Decimal("NaN"), Decimal("sNaN"), "abc", True])
def test_invalid_lmt_price(px):
    assert _code(authz.issue, **_kwargs(limit_price=px)) == "INVALID_LIMIT_PRICE"


def test_mkt_with_limit_price_refused():
    assert _code(authz.issue, **_kwargs(**dict(SELL_MOO, limit_price=Decimal("1")))) == "INVALID_LIMIT_PRICE"


def test_lmt_requires_quote_id():
    assert _code(authz.issue, **_kwargs(quote_id=None)) == "QUOTE_REQUIRED"
    assert _code(authz.issue, **_kwargs(quote_id="")) == "QUOTE_REQUIRED"


@pytest.mark.parametrize("ep", [None, "", "  "])
def test_sell_requires_position_epoch(ep):
    assert _code(authz.issue, **_kwargs(**dict(SELL_LMT, position_epoch=ep))) == "POSITION_EPOCH_REQUIRED"


def test_naive_datetime_refused():
    assert _code(authz.issue, **_kwargs(now_utc=NOW.replace(tzinfo=None))) == "NAIVE_DATETIME"
    intent = authz.issue(**_kwargs())
    assert _code(_verify, intent, now_utc=NOW.replace(tzinfo=None)) == "NAIVE_DATETIME"


@pytest.mark.parametrize("ttl", [0, -5, True, float("nan"), float("inf"), "60", None])
def test_invalid_ttl(ttl):
    assert _code(authz.issue, **_kwargs(ttl_seconds=ttl)) == "INVALID_TTL"


@pytest.mark.parametrize("name", ["intent_key", "symbol", "config_hash", "snapshot_id", "risk_check_id"])
@pytest.mark.parametrize("val", [None, "", "   "])
def test_required_ids(name, val):
    assert _code(authz.issue, **_kwargs(**{name: val})) == "MISSING_FIELD"


# ---------------------------------------------------------------- verify refusals


def test_kill_switch_checked_first():
    intent = authz.issue(**_kwargs())
    # even with everything else wrong, kill switch wins
    assert (
        _code(authz.verify_for_submit, "junk", now_utc=None, kill_switch_active=True, drawdown_halted=None, current_config_hash=None, order_row=None)
        == "KILL_SWITCH"
    )
    assert _code(_verify, intent, kill_switch_active=True) == "KILL_SWITCH"


def test_drawdown_halt():
    intent = authz.issue(**_kwargs())
    assert _code(_verify, intent, drawdown_halted=True) == "DRAWDOWN_HALT"


@pytest.mark.parametrize("flag", ["kill_switch_active", "drawdown_halted"])
@pytest.mark.parametrize("val", [None, 0, 1, "false", "True"])
def test_unknown_flags_refused(flag, val):
    intent = authz.issue(**_kwargs())
    code = _code(_verify, intent, **{flag: val})
    assert code == "STATE_UNKNOWN"


def test_expired():
    intent = authz.issue(**_kwargs())
    assert _code(_verify, intent, now_utc=intent.expires_utc) == "EXPIRED"
    assert _code(_verify, intent, now_utc=intent.expires_utc + dt.timedelta(hours=1)) == "EXPIRED"
    _verify(intent, now_utc=intent.expires_utc - dt.timedelta(microseconds=1))


def test_clock_skew_tolerance():
    intent = authz.issue(**_kwargs())
    _verify(intent, now_utc=NOW - dt.timedelta(seconds=5))
    assert _code(_verify, intent, now_utc=NOW - dt.timedelta(seconds=6)) == "CLOCK_SKEW"


def test_config_drift():
    intent = authz.issue(**_kwargs())
    drifted = copy.deepcopy(CFG)
    drifted["execution"]["max_symbol_pct"] = 20
    assert _code(_verify, intent, current_config_hash=authz.compute_config_hash(drifted)) == "CONFIG_CHANGED"
    assert _code(_verify, intent, current_config_hash=None) == "CONFIG_CHANGED"


@pytest.mark.parametrize("status", ["SUBMITTED", "FILLED", "CANCELLED", "BLOCKED", "REJECTED", "PENDING", "pending_send", None])
def test_non_pending_send_status(status):
    intent = authz.issue(**_kwargs())
    assert _code(_verify, intent, order_row=_row(intent, status=status)) == "ORDER_NOT_PENDING_SEND"


@pytest.mark.parametrize("flag", [1, True, "1"])
def test_replay_row_refused(flag):
    intent = authz.issue(**_kwargs())
    assert _code(_verify, intent, order_row=_row(intent, is_replay=flag)) == "REPLAY_ORDER"


@pytest.mark.parametrize(
    "field_name,bad",
    [
        ("order_ref", "desk:other"),
        ("intent_key", "evt2:SOXL:BUY"),
        ("symbol", "SOXS"),
        ("action", "SELL"),
        ("quantity", 11),
        ("quantity", "11"),
        ("quantity", None),
        ("quantity", True),
        ("order_type", "MKT"),
        ("tif", "OPG"),
        ("limit_price", "25.11"),
        ("limit_price", None),
        ("limit_price", "abc"),
    ],
)
def test_order_row_mismatch_per_field(field_name, bad):
    intent = authz.issue(**_kwargs())
    assert _code(_verify, intent, order_row=_row(intent, **{field_name: bad})) == "ORDER_ROW_MISMATCH"


def test_mkt_intent_row_with_price_mismatch():
    intent = authz.issue(**_kwargs(**SELL_MOO))
    assert _code(_verify, intent, order_row=_row(intent, limit_price="1.00")) == "ORDER_ROW_MISMATCH"


@pytest.mark.parametrize("row", [None, [], "row"])
def test_order_row_not_mapping(row):
    intent = authz.issue(**_kwargs())
    assert _code(_verify, intent, order_row=row) == "ORDER_ROW_MISMATCH"


# ---------------------------------------------------------------- immutability & hash


def test_immutable():
    intent = authz.issue(**_kwargs())
    with pytest.raises(dataclasses.FrozenInstanceError):
        intent.quantity = 1000  # type: ignore[misc]
    with pytest.raises((AttributeError, TypeError)):
        intent.extra = 1  # type: ignore[attr-defined]


def test_config_hash_stable_and_order_independent():
    reordered = {k: CFG[k] for k in reversed(list(CFG))}
    assert authz.compute_config_hash(reordered) == CFG_HASH
    assert authz.compute_config_hash(copy.deepcopy(CFG)) == CFG_HASH
    assert len(CFG_HASH) == 64


def test_config_hash_sensitivity():
    for path in (("execution", "fail_closed"), ("intraday", "cancel_after_s"), ("profitability", "min_edge_bps"), ("downtime_backfill", "enabled")):
        c = copy.deepcopy(CFG)
        c[path[0]][path[1]] = "changed"
        assert authz.compute_config_hash(c) != CFG_HASH, path
    c = copy.deepcopy(CFG)
    c["llm"]["risk_review"]["enabled"] = False
    assert authz.compute_config_hash(c) != CFG_HASH
    # non-risk sections and non-listed llm keys don't matter
    c = copy.deepcopy(CFG)
    c["llm"]["model"] = "other"
    c["ui"] = {"theme": "dark"}
    assert authz.compute_config_hash(c) == CFG_HASH
    # missing section -> null, differs from present
    c = copy.deepcopy(CFG)
    del c["downtime_backfill"]
    assert authz.compute_config_hash(c) != CFG_HASH
