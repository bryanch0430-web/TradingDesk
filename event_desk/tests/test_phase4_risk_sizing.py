"""Phase 4 (P4) item 2: risk_sizing.qty_by_risk, whole-position risk budget (ruling R3; offline)."""

from __future__ import annotations

import copy
import random
from decimal import Decimal

import pytest

from event_desk import buy_caps, risk_sizing
from event_desk.buy_caps import BindingConstraint as BC
from event_desk.buy_caps import TxView

D = Decimal


def resolve(view, extra):
    """Unit tests of one cap: pad every missing REQUIRED cap with a huge explicit limit (required may only grow)."""
    if isinstance(extra, (list, tuple)) and not isinstance(extra, str):
        have = {c.constraint for c in extra if isinstance(c, buy_caps.CapCandidate)}
        pad = [
            buy_caps.CapCandidate(
                con,
                None if con.value == "CORPORATE_ACTION_PENDING" else 10**9,
                None,
                {"risk_per_share_usd": "1", "held_qty": "0"} if con.value == "RISK_BUDGET" else {},
            )
            for con in sorted(buy_caps.DEFAULT_REQUIRED - have, key=lambda c: c.value)
        ]
        extra = [*extra, *pad]
    return buy_caps.resolve(view, extra)


def _cfg(**over):
    sec = {"risk_budget_pct": 0.5, "min_stop_pct": 1.0}
    sec.update(over)
    return {"risk_sizing": sec}


def _rc(**over):
    c = risk_sizing.load_config(_cfg(**over))
    assert isinstance(c, risk_sizing.RiskSizingConfig), c
    return c


def _q(**kw):
    args = dict(config=_rc(), nlv=D("100000"), sizing_price=D("50"), held_qty=D("0"), stop_pct=D("5"))
    args.update(kw)
    return risk_sizing.qty_by_risk(**args)


def test_golden_and_exactly_at_budget():
    c = _q()  # budget 500; per share 50 * 5% = 2.5 -> 200 shares exactly
    assert c.constraint is BC.RISK_BUDGET and c.refusal is None and c.max_qty == 200
    assert c.detail["position_risk_usd_at_cap"] == "500.00"
    assert c.detail["risk_budget_usd"] == "500.00"
    c = _q(stop_pct=D("6"))  # 500 / 3 = 166.67 -> 166 (down, never 167)
    assert c.max_qty == 166


def test_one_cent_over_budget_loses_a_share():
    assert _q(nlv=D("100000")).max_qty == 200
    assert _q(nlv=D("99999.99")).max_qty == 199  # budget 499.99999.. < 200 * 2.5
    assert _q(nlv=D("100000.01")).max_qty == 200


def test_zero_held_vs_add_on_budgets_whole_position():
    assert _q(held_qty=D("0")).max_qty == 200
    c = _q(held_qty=D("150"))  # (150 + q) * 2.5 <= 500 -> q <= 50
    assert c.max_qty == 50
    assert c.detail["held_risk_usd"] == "375.00"
    assert c.detail["position_risk_usd_at_cap"] == "500.00"
    assert c.detail["initial_risk_usd_order_at_cap"] == "125.00"


def test_held_position_already_over_budget_refuses():
    c = _q(held_qty=D("201"))
    assert c.max_qty == 0 and c.refusal.startswith("RISK_BUDGET_EXCEEDED: ")


def test_stop_below_floor_uses_floor():
    c = _q(stop_pct=D("0.1"))  # floor 1% -> per share 0.5 -> 1000 shares (not 10000)
    assert c.max_qty == 1000
    assert c.detail["effective_stop_pct"] == "1.0"
    assert c.detail["stop_pct_input"] == "0.1"


def test_budget_too_small_is_refusal_never_rounded_up_to_one():
    c = _q(nlv=D("1000"), sizing_price=D("500"), stop_pct=D("5"))  # budget 5; one share risks 25
    assert c.max_qty == 0
    assert c.refusal.startswith("RISK_BUDGET_EXCEEDED: ")
    v = TxView("SOXL", D("500"), D("1000"), D("0"), D("0"), {}, {BC.REQUESTED_SIZE_PCT: 2, BC.AVAILABLE_FUNDS: 2, BC.SYMBOL_CAP: 2})
    assert resolve(v, [c]).qty == 0


def test_float_stop_is_refused_like_every_runtime_float():
    c = _q(stop_pct=5.0)
    assert c.max_qty == 0 and c.refusal.startswith("RISK_SIZING_INPUT_INVALID: ")


@pytest.mark.parametrize(
    "kw",
    [
        {"nlv": D("0")},
        {"nlv": D("NaN")},
        {"nlv": 100000.0},
        {"sizing_price": D("-1")},
        {"sizing_price": D("Infinity")},
        {"held_qty": D("-1")},
        {"stop_pct": D("0")},
        {"stop_pct": D("-5")},
        {"stop_pct": D("101")},
        {"stop_pct": float("nan")},
        {"stop_pct": None},
        {"stop_pct": True},
        {"stop_pct": "5"},
    ],
)
def test_invalid_inputs_are_named_refusals_not_exceptions(kw):
    c = _q(**kw)
    assert c.max_qty == 0 and c.refusal.startswith("RISK_SIZING_INPUT_INVALID: ")


@pytest.mark.parametrize(
    "mutate",
    [
        lambda c: c.pop("risk_sizing"),
        lambda c: c["risk_sizing"].pop("risk_budget_pct"),
        lambda c: c["risk_sizing"].pop("min_stop_pct"),
        lambda c: c["risk_sizing"].update(risk_budget_pct=0),
        lambda c: c["risk_sizing"].update(risk_budget_pct=-0.5),
        lambda c: c["risk_sizing"].update(risk_budget_pct=50),
        lambda c: c["risk_sizing"].update(risk_budget_pct=float("nan")),
        lambda c: c["risk_sizing"].update(risk_budget_pct=True),
        lambda c: c["risk_sizing"].update(min_stop_pct=float("inf")),
        lambda c: c["risk_sizing"].update(min_stop_pct=0),
        lambda c: c["risk_sizing"].update(enabled=False),  # no kill switch exists (R6)
    ],
)
def test_missing_or_invalid_config(mutate):
    cfg = copy.deepcopy(_cfg())
    mutate(cfg)
    res = risk_sizing.load_config(cfg)
    assert isinstance(res, buy_caps.ConfigInvalid) and res.code == "RISK_SIZING_CONFIG_INVALID"
    c = _q(config=res)
    assert c.max_qty == 0 and c.refusal.startswith("RISK_SIZING_CONFIG_INVALID: ")
    c = _q(config=None)
    assert c.refusal.startswith("RISK_SIZING_CONFIG_INVALID: ")


def test_load_config_never_raises():
    for junk in (None, 3, "x", {"risk_sizing": []}):
        assert isinstance(risk_sizing.load_config(junk), buy_caps.ConfigInvalid)


def test_factory_reads_view_and_final_qty_risk_helper():
    fn = risk_sizing.make_risk_budget_cap(_rc(), D("5"))
    v = TxView("SOXL", D("50"), D("100000"), D("150"), D("0"), {}, {BC.REQUESTED_SIZE_PCT: 30, BC.AVAILABLE_FUNDS: 99, BC.SYMBOL_CAP: 99})
    r = resolve(v, fn(v))
    assert r.qty == 30 and r.binding is BC.REQUESTED_SIZE_PCT
    # Recorded risk must reflect the FINAL qty, not the cap (critique 2.2)
    rec = risk_sizing.risk_usd_at_qty(config=_rc(), qty=r.qty, held_qty=D("150"), sizing_price=D("50"), stop_pct=D("5"))
    assert rec == {"effective_stop_pct": "5", "initial_risk_usd_order": "75.00", "position_risk_usd": "450.00"}
    with pytest.raises(ValueError):
        risk_sizing.risk_usd_at_qty(config=_rc(), qty=-1, held_qty=D("0"), sizing_price=D("50"), stop_pct=D("5"))


def test_qty_never_exceeds_budget_random():
    import random

    rng = random.Random(11)
    for _ in range(2000):
        nlv = D(rng.randint(1000, 10**7)) / 100
        px = D(rng.randint(1, 100000)) / 100
        stop = D(rng.randint(1, 3000)) / 100
        held = D(rng.randint(0, 500))
        c = _q(nlv=nlv, sizing_price=px, stop_pct=stop, held_qty=held)
        eff = max(stop, D("1.0"))
        budget = nlv * D("0.5") / 100
        q = c.max_qty
        assert (held + q) * px * eff / 100 <= budget or q == 0
        assert (held + q + 1) * px * eff / 100 > budget


# ---------------------------------------------------------------- exactness (fix round 1)

from fractions import Fraction  # noqa: E402


def test_repro_28_digit_rounding_never_rounds_up():
    cfg = _rc(risk_budget_pct=2.37, min_stop_pct=7.3)
    c = _q(config=cfg, nlv=D("10049206.41540421940928270042"), sizing_price=D("2041.88"), held_qty=D("286.817"), stop_pct=D("7.3"))
    assert c.max_qty == 1310


def _ref_q(nlv, px, held, stop, pct, floor):
    eff = Fraction(max(stop, floor))
    per = Fraction(px) * eff
    room = Fraction(nlv) * Fraction(pct) - Fraction(held) * per
    return max(0, room // per) if room >= 0 else 0


def test_random_28_digit_inputs_match_fraction_reference():
    rng = random.Random(1218)
    for _ in range(5000):
        pct = D(rng.randint(1, 500)) / 100
        floor = D(rng.randint(1, 500)) / 100
        cfg = risk_sizing.RiskSizingConfig(pct, floor)
        nlv = D(rng.randint(10**20, 10**28 - 1)).scaleb(-rng.randint(15, 27))
        px = D(rng.randint(1, 10**7)) / 100
        held = D(rng.randint(0, 10**6)) / 1000
        stop = D(rng.randint(1, 1000)) / 100
        c = _q(config=cfg, nlv=nlv, sizing_price=px, held_qty=held, stop_pct=stop)
        ref = _ref_q(nlv, px, held, stop, pct, floor)
        assert c.max_qty == ref, (nlv, px, held, stop, pct, floor)
        assert (c.refusal is None) == (ref >= 1)
