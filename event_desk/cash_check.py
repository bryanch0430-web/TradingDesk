"""Cash cap for a BUY against broker cash tags (Phase 4 item 3, ruling R5). Pure arithmetic, Decimal only.

Inputs are explicit: a mapping of cash tags to Decimal values ALREADY in USD (the caller verifies the currency;
critique 3.3 `CASH_CURRENCY_UNVERIFIED` belongs to the input builder), the in-transaction reserved BUY cash and the
sizing price from the `TxView`, and the configured binding tags, buffer and commission parameters.

    cash        = min(cash_values[t] for t in binding_tags)          (strictest tag binds; a negative value = margin in use)
    room        = cash * (100 - safety_buffer_pct) / 100 - reserved_buy_total
    commission  = 0 if q == 0 else max(q * commission_per_share, commission_min_per_order)
    max_qty     = largest whole q with  q * sizing_price + commission(q)  <=  room      (exact fit passes)

The fit test and both floors are computed with `fractions.Fraction` built from the Decimal inputs, so max_qty is
the exact largest q (no 28-digit rounding, no correction loop). max_qty < 1 is `CASH_INSUFFICIENT`.

Reserved BUY cash is taken as given: it is the reserved notional of active BUYs (qty x limit price) and carries no
commission estimate. The safety buffer is meant to absorb those commissions and price slippage.
A configured tag that is absent, or present but not a finite Decimal, is `CASH_INPUT_MISSING` (also used for an
invalid sizing price or reserved total). Bad config is `CASH_CONFIG_INVALID`; an unexpected error inside the
factory callable is `CASH_CHECK_ERROR`. Nothing here raises into `resolve`.

Commission formula: the same shape as `commission.EstimateModel` (per-share with a per-order minimum). No per-order
maximum (1% of trade value) is applied, which can only overstate the cost (stricter).

Config (no defaults, no on/off switch; ruling R6). Section `[cash_check]`, all keys required, no other keys:
    binding_tags              non-empty list of distinct tags from {"TotalCashValue", "SettledCash"}
                              NOTE: `ibkr.SUMMARY_TAGS` does not fetch SettledCash today, so configuring it refuses
                              every BUY (`CASH_INPUT_MISSING`) until wave 2 adds a separate read of that tag.
    safety_buffer_pct         number, 0 <= x < 50     percent of cash never spent
    commission_per_share      number, 0 <= x <= 1     USD per share
    commission_min_per_order  number, 0 <= x <= 100   USD per order
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction

from event_desk.buy_caps import (
    BindingConstraint,
    BuyCapsFn,
    CapCandidate,
    ConfigInvalid,
    TxView,
    as_decimal,
    cent_up,
    config_number,
    exact_str,
    unknown_keys,
)

SECTION = "cash_check"
CONFIG_INVALID = "CASH_CONFIG_INVALID"
INPUT_MISSING = "CASH_INPUT_MISSING"
INSUFFICIENT = "CASH_INSUFFICIENT"
ERROR = "CASH_CHECK_ERROR"
ALLOWED_TAGS = ("TotalCashValue", "SettledCash")
_KEYS = frozenset({"binding_tags", "safety_buffer_pct", "commission_per_share", "commission_min_per_order"})
_C = BindingConstraint.CASH


@dataclass(frozen=True)
class CashConfig:
    binding_tags: tuple[str, ...]
    safety_buffer_pct: Decimal
    commission_per_share: Decimal
    commission_min_per_order: Decimal


def load_config(cfg: dict) -> CashConfig | ConfigInvalid:
    """Read `[cash_check]` from an already-parsed TOML dict. Never raises."""
    try:
        sec = cfg.get(SECTION) if isinstance(cfg, Mapping) else None
        if not isinstance(sec, Mapping):
            return ConfigInvalid(CONFIG_INVALID, f"missing section [{SECTION}]")
        bad = unknown_keys(sec, _KEYS)
        if bad:
            return ConfigInvalid(CONFIG_INVALID, bad)
        tags = sec.get("binding_tags")
        if not isinstance(tags, list) or not tags:
            return ConfigInvalid(CONFIG_INVALID, "'binding_tags' must be a non-empty list")
        if any(t not in ALLOWED_TAGS for t in tags) or len(set(tags)) != len(tags):
            return ConfigInvalid(CONFIG_INVALID, f"'binding_tags' must be distinct tags from {list(ALLOWED_TAGS)}")
        buf = config_number(sec, "safety_buffer_pct", lo=Decimal(0), hi=Decimal("49.999"), lo_inclusive=True)
        ps = config_number(sec, "commission_per_share", lo=Decimal(0), hi=Decimal(1), lo_inclusive=True)
        mn = config_number(sec, "commission_min_per_order", lo=Decimal(0), hi=Decimal(100), lo_inclusive=True)
        for v in (buf, ps, mn):
            if isinstance(v, str):
                return ConfigInvalid(CONFIG_INVALID, v)
        return CashConfig(tuple(tags), buf, ps, mn)  # type: ignore[arg-type]
    except Exception as exc:
        return ConfigInvalid(CONFIG_INVALID, f"unreadable ({type(exc).__name__})")


def estimated_commission(qty: int, config: CashConfig) -> Decimal:
    if qty <= 0:
        return Decimal(0)
    return max(qty * config.commission_per_share, config.commission_min_per_order)


def cash_cap(
    *,
    config: CashConfig | ConfigInvalid,
    cash_values: Mapping[str, Decimal],
    reserved_buy_total: Decimal,
    sizing_price: Decimal,
) -> CapCandidate:
    """The CASH candidate: max whole shares whose notional plus estimated commission fits the cash room."""
    if isinstance(config, ConfigInvalid):
        return CapCandidate.refuse(_C, CONFIG_INVALID, config.text)
    if not isinstance(config, CashConfig):
        return CapCandidate.refuse(_C, CONFIG_INVALID, "no [cash_check] config was provided")
    if not isinstance(cash_values, Mapping):
        return CapCandidate.refuse(_C, INPUT_MISSING, "no cash values were provided")
    px = as_decimal(sizing_price)
    if px is None or px <= 0:
        return CapCandidate.refuse(_C, INPUT_MISSING, "sizing price must be a finite Decimal > 0")
    reserved = as_decimal(reserved_buy_total)
    if reserved is None or reserved < 0:
        return CapCandidate.refuse(_C, INPUT_MISSING, "reserved BUY total must be a finite Decimal >= 0")

    used: dict[str, Decimal] = {}
    for tag in config.binding_tags:
        if tag not in cash_values:
            return CapCandidate.refuse(_C, INPUT_MISSING, f"configured cash tag {tag} is absent")
        v = as_decimal(cash_values[tag])
        if v is None:
            return CapCandidate.refuse(_C, INPUT_MISSING, f"cash tag {tag} is not a finite Decimal")
        used[tag] = v
    binding_tag = min(config.binding_tags, key=lambda t: used[t])  # first configured tag on a tie
    cash = used[binding_tag]

    fc, fpx, fps, fmn = Fraction(cash), Fraction(px), Fraction(config.commission_per_share), Fraction(
        config.commission_min_per_order
    )
    after_buffer = fc * (100 - Fraction(config.safety_buffer_pct)) / 100
    room = after_buffer - Fraction(reserved)
    # cost(q) <= room  <=>  q*(px+ps) <= room  AND  q*px + min <= room   (exact Fraction floors; no rounding)
    qi = 0
    if room > 0:
        qi = max(0, min(int(room // (fpx + fps)), int((room - fmn) // fpx)))
    commission = Fraction(0) if qi == 0 else max(qi * fps, fmn)
    detail = {
        "binding_tag": binding_tag,
        **{f"tag.{t}": str(v) for t, v in used.items()},
        "safety_buffer_pct": str(config.safety_buffer_pct),
        "cash_after_buffer_usd": exact_str(after_buffer),
        "reserved_buy_total_usd": str(reserved),
        "room_usd": exact_str(room),
        "sizing_price": str(px),
        "commission_per_share": str(config.commission_per_share),
        "commission_min_per_order": str(config.commission_min_per_order),
        "max_qty": str(qi),
        "commission_at_cap_usd": cent_up(commission),
        "cost_at_cap_usd": cent_up(qi * fpx + commission),
    }
    if qi < 1:
        return CapCandidate.refuse(
            _C,
            INSUFFICIENT,
            f"{binding_tag} after buffer and reserved BUYs leaves USD {detail['room_usd']}, less than one share at {px} plus commission",
            detail,
        )
    return CapCandidate.limit(_C, qi, detail)


def make_cash_cap(config: CashConfig | ConfigInvalid, cash_values: Mapping[str, Decimal]) -> BuyCapsFn:
    """Factory: cash tags are snapshotted before the transaction; reserved cash and price come from the view."""
    frozen = dict(cash_values) if isinstance(cash_values, Mapping) else cash_values

    def _caps(view: TxView) -> tuple[CapCandidate, ...]:
        try:
            return (
                cash_cap(
                    config=config,
                    cash_values=frozen,
                    reserved_buy_total=view.reserved_buy_total,
                    sizing_price=view.sizing_price,
                ),
            )
        except Exception as exc:
            return (CapCandidate.refuse(_C, ERROR, type(exc).__name__),)

    return _caps
