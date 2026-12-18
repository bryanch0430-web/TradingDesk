"""Phase 4 (P4) item 3: cash_check.cash_cap against broker cash tags (ruling R5; offline)."""

from __future__ import annotations

import copy
import random
from decimal import Decimal

import pytest

from event_desk import buy_caps, cash_check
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
    sec = {
        "binding_tags": ["TotalCashValue"],
        "safety_buffer_pct": 0,
        "commission_per_share": 0.005,
        "commission_min_per_order": 1.0,
    }
    sec.update(over)
    return {"cash_check": sec}


def _cc(**over):
    c = cash_check.load_config(_cfg(**over))
    assert isinstance(c, cash_check.CashConfig), c
    return c


def _cap(cash="1000", px="99", reserved="0", config=None, values=None):
    vals = values if values is not None else {"TotalCashValue": D(cash)}
    return cash_check.cash_cap(config=config or _cc(), cash_values=vals, reserved_buy_total=D(reserved), sizing_price=D(px))


def test_exact_fit_and_one_cent_short():
    c = _cap(cash="991.00")  # 10 x 99 = 990 + max(0.05, 1.00) = 991.00 exactly
    assert c.constraint is BC.CASH and c.refusal is None and c.max_qty == 10
    assert c.detail["cost_at_cap_usd"] == "991.00"
    assert _cap(cash="990.99").max_qty == 9
    assert _cap(cash="991.01").max_qty == 10


def test_commission_minimum_binds_on_one_share_order():
    assert _cap(cash="101.00", px="100").max_qty == 1
    c = _cap(cash="100.99", px="100")  # the share alone fits, the 1.00 minimum does not
    assert c.max_qty == 0 and c.refusal.startswith("CASH_INSUFFICIENT: ")


def test_per_share_commission_binds_on_large_order():
    cfg = _cc(commission_per_share=0.01, commission_min_per_order=1.0)
    # 1000 shares at 1.00 = 1000 + 10.00 commission
    assert _cap(cash="1010", px="1", config=cfg).max_qty == 1000
    assert _cap(cash="1009.99", px="1", config=cfg).max_qty == 999


def test_negative_cash_margin_in_use_is_insufficient():
    c = _cap(cash="-5000")
    assert c.max_qty == 0 and c.refusal.startswith("CASH_INSUFFICIENT: ")


def test_reserved_buy_cash_is_subtracted():
    assert _cap(cash="2000", reserved="1009").max_qty == 10
    assert _cap(cash="2000", reserved="1010").refusal is None
    c = _cap(cash="2000", reserved="1950")
    assert c.refusal.startswith("CASH_INSUFFICIENT: ")


def test_buffer_is_applied_to_cash():
    cfg = _cc(safety_buffer_pct=1)
    c = _cap(cash="1001", config=cfg)  # 1001 * 0.99 = 990.99 < 991.00 needed for 10 shares
    assert c.max_qty == 9
    assert c.detail["cash_after_buffer_usd"] == "990.99"
    assert _cap(cash="1001.02", config=cfg).max_qty == 10  # 1001.02 * 0.99 = 991.0098 >= 991


def test_missing_configured_tag_and_invalid_values():
    cfg = _cc(binding_tags=["TotalCashValue", "SettledCash"])
    c = _cap(config=cfg, values={"TotalCashValue": D("5000")})
    assert c.max_qty == 0 and c.refusal.startswith("CASH_INPUT_MISSING: ") and "SettledCash" in c.refusal
    for bad in (None, D("NaN"), D("Infinity"), 5000.0, "5000", True):
        c = _cap(values={"TotalCashValue": bad})
        assert c.refusal.startswith("CASH_INPUT_MISSING: "), bad
    c = cash_check.cash_cap(config=_cc(), cash_values=None, reserved_buy_total=D("0"), sizing_price=D("10"))
    assert c.refusal.startswith("CASH_INPUT_MISSING: ")


def test_minimum_of_binding_tags_binds():
    cfg = _cc(binding_tags=["TotalCashValue", "SettledCash"])
    c = _cap(config=cfg, values={"TotalCashValue": D("5000"), "SettledCash": D("991")})
    assert c.max_qty == 10 and c.detail["binding_tag"] == "SettledCash"


def test_bad_price_or_reserved_is_refusal():
    for px in ("0", "-1", "NaN"):
        assert _cap(px=px).refusal.startswith("CASH_INPUT_MISSING: ")
    assert _cap(reserved="-1").refusal.startswith("CASH_INPUT_MISSING: ")


@pytest.mark.parametrize(
    "mutate",
    [
        lambda c: c.pop("cash_check"),
        lambda c: c["cash_check"].pop("binding_tags"),
        lambda c: c["cash_check"].pop("safety_buffer_pct"),
        lambda c: c["cash_check"].pop("commission_per_share"),
        lambda c: c["cash_check"].pop("commission_min_per_order"),
        lambda c: c["cash_check"].update(binding_tags=[]),
        lambda c: c["cash_check"].update(binding_tags="TotalCashValue"),
        lambda c: c["cash_check"].update(binding_tags=["BuyingPower"]),
        lambda c: c["cash_check"].update(binding_tags=["TotalCashValue", "TotalCashValue"]),
        lambda c: c["cash_check"].update(safety_buffer_pct=-0.5),
        lambda c: c["cash_check"].update(safety_buffer_pct=60),
        lambda c: c["cash_check"].update(safety_buffer_pct=float("nan")),
        lambda c: c["cash_check"].update(commission_per_share=-0.01),
        lambda c: c["cash_check"].update(commission_min_per_order=float("inf")),
        lambda c: c["cash_check"].update(commission_min_per_order=True),
        lambda c: c["cash_check"].update(enabled=False),
    ],
)
def test_missing_or_invalid_config(mutate):
    cfg = copy.deepcopy(_cfg())
    mutate(cfg)
    res = cash_check.load_config(cfg)
    assert isinstance(res, buy_caps.ConfigInvalid) and res.code == "CASH_CONFIG_INVALID"
    c = cash_check.cash_cap(config=res, cash_values={"TotalCashValue": D("1e6")}, reserved_buy_total=D("0"), sizing_price=D("10"))
    assert c.max_qty == 0 and c.refusal.startswith("CASH_CONFIG_INVALID: ")


def test_load_config_never_raises():
    for junk in (None, 3, "x", {"cash_check": 7}):
        assert isinstance(cash_check.load_config(junk), buy_caps.ConfigInvalid)


def test_estimated_commission():
    cfg = _cc()
    assert cash_check.estimated_commission(0, cfg) == D("0")
    assert cash_check.estimated_commission(1, cfg) == D("1.0")
    assert cash_check.estimated_commission(1000, cfg) == D("5.000")


def test_factory_uses_in_transaction_reserved_and_price():
    fn = cash_check.make_cash_cap(_cc(), {"TotalCashValue": D("2000")})
    base = {BC.REQUESTED_SIZE_PCT: 500, BC.AVAILABLE_FUNDS: 500, BC.SYMBOL_CAP: 500}
    v = TxView("SOXL", D("99"), D("100000"), D("0"), D("1009"), {"SOXL": D("1009")}, base)
    r = resolve(v, fn(v))
    assert r.qty == 10 and r.binding is BC.CASH


def test_brute_force_matches_random():
    rng = random.Random(5)
    for _ in range(1500):
        ps = D(rng.randint(0, 20)) / 1000
        mn = D(rng.randint(0, 300)) / 100
        buf = D(rng.randint(0, 200)) / 100
        cfg = _cc(commission_per_share=float(ps), commission_min_per_order=float(mn), safety_buffer_pct=float(buf))
        cash = D(rng.randint(-1000, 300000)) / 100
        px = D(rng.randint(1, 50000)) / 100
        res = D(rng.randint(0, 50000)) / 100
        c = _cap(cash=str(cash), px=str(px), reserved=str(res), config=cfg)
        room = cash * (100 - buf) / 100 - res

        def cost(q, ps=ps, mn=mn, px=px):
            return q * px + (max(q * ps, mn) if q else D(0))

        q = c.max_qty
        if q >= 1:
            assert cost(q) <= room
        assert cost(q + 1) > room


# ---------------------------------------------------------------- exactness (fix round 1)

from fractions import Fraction  # noqa: E402


def test_repro_28_digit_rounding_never_rounds_up():
    cfg = _cc(safety_buffer_pct=0.5, commission_per_share=0, commission_min_per_order=1)
    c = _cap(cash="31991.67839195979899497487437", px="0.01", reserved="31825.55", config=cfg)
    assert c.max_qty == 516


def _ref_q(cash, px, res, buf, ps, mn):
    room = Fraction(cash) * (100 - Fraction(buf)) / 100 - Fraction(res)
    if room <= 0:
        return 0
    a = room // (Fraction(px) + Fraction(ps))
    b = (room - Fraction(mn)) // Fraction(px)
    return max(0, min(a, b))


def test_random_28_digit_inputs_match_fraction_reference():
    rng = random.Random(1219)
    for _ in range(5000):
        buf = D(rng.randint(0, 4999)) / 100
        ps = D(rng.randint(0, 100)) / 10000
        mn = D(rng.randint(0, 500)) / 100
        cfg = cash_check.CashConfig(("TotalCashValue",), buf, ps, mn)
        cash = D(rng.randint(-(10**27), 10**28 - 1)).scaleb(-rng.randint(18, 27))
        px = D(rng.randint(1, 10**6)) / 100
        res = D(rng.randint(0, 10**7)) / 100
        c = _cap(cash=str(cash), px=str(px), reserved=str(res), config=cfg)
        ref = _ref_q(cash, px, res, buf, ps, mn)
        assert c.max_qty == ref, (cash, px, res, buf, ps, mn)
        assert (c.refusal is None) == (ref >= 1)


def test_room_and_cost_details_are_exact_strings():
    c = _cap(cash="991.00")
    assert c.detail["room_usd"] == "991.00" or c.detail["room_usd"] == "991"
    assert c.detail["cost_at_cap_usd"] == "991.00"
