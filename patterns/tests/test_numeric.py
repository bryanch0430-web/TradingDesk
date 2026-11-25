"""PATTERNS_SPEC.md v0.4 section 3.3: Decimal context, conversion and quantization."""

from __future__ import annotations

from decimal import ROUND_DOWN, Decimal, getcontext, localcontext

import pytest

from patterns_core import components, numeric


def test_to_decimal_keeps_original_text():
    assert str(numeric.to_decimal("1.50")) == "1.50"
    assert numeric.to_decimal("1.2e+07") == Decimal("12000000")
    assert str(numeric.to_decimal("1.2e+07")) == "1.2E+7"
    assert numeric.to_decimal(7) == Decimal(7)
    d = Decimal("3.14")
    assert numeric.to_decimal(d) is d


@pytest.mark.parametrize("bad", [1.5, True, None, [1]])
def test_to_decimal_refuses_float_and_others(bad):
    with pytest.raises(TypeError):
        numeric.to_decimal(bad)


@pytest.mark.parametrize(
    ("value", "expected"),
    [("1.00005", "1.0000"), ("1.00015", "1.0002"), ("-1.00005", "-1.0000"), ("2", "2.0000")],
)
def test_q_price_half_even(value, expected):
    assert str(numeric.q_price(Decimal(value))) == expected


@pytest.mark.parametrize(("value", "expected"), [("0.5555555", "0.555556"), ("0.5555565", "0.555556")])
def test_q_ratio_half_even(value, expected):
    assert str(numeric.q_ratio(Decimal(value))) == expected


def test_quantizers_pass_none_through():
    assert numeric.q_price(None) is None and numeric.q_ratio(None) is None


def test_module_context_is_used_and_global_context_untouched():
    with localcontext() as caller:
        caller.prec = 3
        caller.rounding = ROUND_DOWN
        # 4/3 needs more than 3 digits; the patterns context has 28.
        assert numeric.q_price(components.sma([Decimal(1), Decimal(1), Decimal(2)], 3)) == Decimal("1.3333")
        assert numeric.q_price(Decimal("1.00015")) == Decimal(
            "1.0002"
        )  # half-even, not the caller's ROUND_DOWN
        assert getcontext().prec == 3 and getcontext().rounding == ROUND_DOWN


def test_in_context_sets_patterns_context():
    @numeric.in_context
    def probe():
        return getcontext().prec, getcontext().rounding

    assert probe() == (28, numeric.CTX.rounding)
