"""Risk-budget position sizing for a BUY (Phase 4 item 2, ruling R3). Pure arithmetic, Decimal only.

The whole position is budgeted, not just the new order, because the exit monitor applies the newest BUY's stop
to the whole position (critique 2.3):

    largest whole q >= 0 with  (held_qty + q) * sizing_price * eff_stop_pct / 100  <=  nlv * risk_budget_pct / 100
    eff_stop_pct = max(stop_pct, min_stop_pct)       (a tiny stop can only lower q, never raise it)

q is rounded DOWN; exactly at the budget passes (<=). q < 1 is the refusal `RISK_BUDGET_EXCEEDED` (never rounded
up to one share). Bad config is `RISK_SIZING_CONFIG_INVALID`, bad inputs `RISK_SIZING_INPUT_INVALID`; an
unexpected error inside the factory callable is `RISK_SIZING_ERROR`. Nothing here raises into `resolve`.

Config (no defaults, no on/off switch; ruling R6). Section `[risk_sizing]`, both keys required, no other keys:
    risk_budget_pct   number, 0 < x <= 5    max planned loss to the stop for the whole position, % of NLV
    min_stop_pct      number, 0 < x <= 50   floor on the stop distance used for sizing, % of price

Exactness: the fit test and the floor are computed with `fractions.Fraction` built from the Decimal inputs, so
the result is the exact largest q (no 28-digit rounding). Runtime inputs must be Decimal (a float stop_pct is
refused like any runtime float).

Recorded values. The candidate's detail at ITS OWN cap ends in `_at_cap`. It also carries `risk_per_share_usd`
and `held_qty` as exact decimal strings; `buy_caps.resolve` uses them to record `risk.initial_risk_usd_order` and
`risk.position_risk_usd` at the FINAL qty, so the hook needs nothing after `resolve`. `risk_usd_at_qty` is a
helper only. USD figures are rounded UP to the cent (the budget itself DOWN).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction

from event_desk.buy_caps import (
    RISK_DETAIL_HELD,
    RISK_DETAIL_PER_SHARE,
    BindingConstraint,
    BuyCapsFn,
    CapCandidate,
    ConfigInvalid,
    TxView,
    as_decimal,
    cent_down,
    cent_up,
    config_number,
    exact_str,
    unknown_keys,
)

SECTION = "risk_sizing"
CONFIG_INVALID = "RISK_SIZING_CONFIG_INVALID"
INPUT_INVALID = "RISK_SIZING_INPUT_INVALID"
EXCEEDED = "RISK_BUDGET_EXCEEDED"
ERROR = "RISK_SIZING_ERROR"
_KEYS = frozenset({"risk_budget_pct", "min_stop_pct"})
_C = BindingConstraint.RISK_BUDGET
_HUNDRED = Decimal(100)


@dataclass(frozen=True)
class RiskSizingConfig:
    risk_budget_pct: Decimal
    min_stop_pct: Decimal


def load_config(cfg: dict) -> RiskSizingConfig | ConfigInvalid:
    """Read `[risk_sizing]` from an already-parsed TOML dict. Never raises."""
    try:
        sec = cfg.get(SECTION) if isinstance(cfg, Mapping) else None
        if not isinstance(sec, Mapping):
            return ConfigInvalid(CONFIG_INVALID, f"missing section [{SECTION}]")
        bad = unknown_keys(sec, _KEYS)
        if bad:
            return ConfigInvalid(CONFIG_INVALID, bad)
        budget = config_number(sec, "risk_budget_pct", lo=Decimal(0), hi=Decimal(5))
        floor = config_number(sec, "min_stop_pct", lo=Decimal(0), hi=Decimal(50))
        for v in (budget, floor):
            if isinstance(v, str):
                return ConfigInvalid(CONFIG_INVALID, v)
        return RiskSizingConfig(risk_budget_pct=budget, min_stop_pct=floor)  # type: ignore[arg-type]
    except Exception as exc:
        return ConfigInvalid(CONFIG_INVALID, f"unreadable ({type(exc).__name__})")


def effective_stop_pct(stop_pct: Decimal, min_stop_pct: Decimal) -> Decimal:
    return max(stop_pct, min_stop_pct)


def _inputs(nlv: object, sizing_price: object, held_qty: object, stop_pct: object) -> tuple | str:
    n = as_decimal(nlv)
    if n is None or n <= 0:
        return "nlv must be a finite Decimal > 0"
    px = as_decimal(sizing_price)
    if px is None or px <= 0:
        return "sizing_price must be a finite Decimal > 0"
    held = as_decimal(held_qty)
    if held is None or held < 0:
        return "held_qty must be a finite Decimal >= 0"
    stop = as_decimal(stop_pct)
    if stop is None or stop <= 0 or stop > _HUNDRED:
        return "stop_pct must be a finite Decimal in (0, 100]"
    return n, px, held, stop


def qty_by_risk(
    *, config: RiskSizingConfig | ConfigInvalid, nlv: Decimal, sizing_price: Decimal, held_qty: Decimal, stop_pct: Decimal
) -> CapCandidate:
    """The RISK_BUDGET candidate: max additional whole shares within the whole-position risk budget (exact)."""
    if isinstance(config, ConfigInvalid):
        return CapCandidate.refuse(_C, CONFIG_INVALID, config.text)
    if not isinstance(config, RiskSizingConfig):
        return CapCandidate.refuse(_C, CONFIG_INVALID, "no [risk_sizing] config was provided")
    got = _inputs(nlv, sizing_price, held_qty, stop_pct)
    if isinstance(got, str):
        return CapCandidate.refuse(_C, INPUT_INVALID, got)
    n, px, held, stop = got
    eff = effective_stop_pct(stop, config.min_stop_pct)
    budget = Fraction(n) * Fraction(config.risk_budget_pct) / 100  # USD, exact
    per_share = Fraction(px) * Fraction(eff) / 100  # USD at risk per share, exact
    held_risk = Fraction(held) * per_share
    room = budget - held_risk
    qi = int(room // per_share) if room >= 0 else 0  # exact floor: (held + q) * per_share <= budget
    detail = {
        "stop_pct_input": str(stop),
        "effective_stop_pct": str(eff),
        "min_stop_pct": str(config.min_stop_pct),
        "risk_budget_pct": str(config.risk_budget_pct),
        "risk_budget_usd": cent_down(budget),
        RISK_DETAIL_HELD: exact_str(Fraction(held)),
        RISK_DETAIL_PER_SHARE: exact_str(per_share),
        "held_risk_usd": cent_up(held_risk),
        "max_qty": str(qi),
        "initial_risk_usd_order_at_cap": cent_up(qi * per_share),
        "position_risk_usd_at_cap": cent_up((Fraction(held) + qi) * per_share),
    }
    if qi < 1:
        return CapCandidate.refuse(
            _C,
            EXCEEDED,
            f"no whole share fits the risk budget (budget USD {detail['risk_budget_usd']}, "
            f"held risk USD {detail['held_risk_usd']}, risk per share USD {detail[RISK_DETAIL_PER_SHARE]})",
            detail,
        )
    return CapCandidate.limit(_C, qi, detail)


def risk_usd_at_qty(
    *, config: RiskSizingConfig, qty: int, held_qty: Decimal, sizing_price: Decimal, stop_pct: Decimal
) -> dict[str, str]:
    """Planned loss to the stop at any qty (helper; `resolve` already records the final-qty values).

    Raises ValueError on invalid input; the hook does not need it.
    """
    if not isinstance(config, RiskSizingConfig):
        raise ValueError("config must be a RiskSizingConfig")
    if type(qty) is not int or qty < 0:
        raise ValueError("qty must be an int >= 0")
    got = _inputs(Decimal(1), sizing_price, held_qty, stop_pct)
    if isinstance(got, str):
        raise ValueError(got)
    _, px, held, stop = got
    eff = effective_stop_pct(stop, config.min_stop_pct)
    per_share = Fraction(px) * Fraction(eff) / 100
    return {
        "effective_stop_pct": str(eff),
        "initial_risk_usd_order": cent_up(qty * per_share),
        "position_risk_usd": cent_up((Fraction(held) + qty) * per_share),
    }


def make_risk_budget_cap(config: RiskSizingConfig | ConfigInvalid, stop_pct: Decimal) -> BuyCapsFn:
    """Factory: `stop_pct` comes from the BUY decision (pre-transaction); nlv, price, held come from the view."""

    def _caps(view: TxView) -> tuple[CapCandidate, ...]:
        try:
            return (
                qty_by_risk(
                    config=config,
                    nlv=view.nlv,
                    sizing_price=view.sizing_price,
                    held_qty=view.held_qty,
                    stop_pct=stop_pct,
                ),
            )
        except Exception as exc:
            return (CapCandidate.refuse(_C, ERROR, type(exc).__name__),)

    return _caps
