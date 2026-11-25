"""Decimal arithmetic for patterns (PATTERNS_SPEC.md v0.4 section 3.3).

* Precision 28, ROUND_HALF_EVEN, in a module context; the global decimal context is never changed.
* Inputs keep their original text (``"1.2e+07"`` stays ``Decimal("1.2E+7")``); floats are refused.
* Only final results are quantized: prices to 0.0001, ratios to 0.000001. Comparisons that decide
  anything are made on quantized values.
"""

from __future__ import annotations

import functools
from collections.abc import Callable
from decimal import ROUND_HALF_EVEN, Context, Decimal, localcontext
from typing import ParamSpec, TypeVar

CTX = Context(prec=28, rounding=ROUND_HALF_EVEN)
PRICE_QUANTUM = Decimal("0.0001")
RATIO_QUANTUM = Decimal("0.000001")

P = ParamSpec("P")
R = TypeVar("R")


def in_context(func: Callable[P, R]) -> Callable[P, R]:
    """Run ``func`` inside the patterns decimal context, whatever the caller's context is."""

    @functools.wraps(func)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        with localcontext(CTX):
            return func(*args, **kwargs)

    return wrapper


def to_decimal(value: Decimal | int | str) -> Decimal:
    """Convert without losing the original digits. Floats and booleans are refused."""
    if isinstance(value, Decimal):
        return value
    if isinstance(value, bool) or isinstance(value, float):
        raise TypeError(f"refusing {type(value).__name__}; pass str, int or Decimal")
    if isinstance(value, (int, str)):
        return Decimal(value) if isinstance(value, int) else Decimal(value.strip())
    raise TypeError(f"cannot convert {type(value).__name__} to Decimal")


def q_price(value: Decimal | None) -> Decimal | None:
    return None if value is None else value.quantize(PRICE_QUANTUM, context=CTX)


def q_ratio(value: Decimal | None) -> Decimal | None:
    return None if value is None else value.quantize(RATIO_QUANTUM, context=CTX)
