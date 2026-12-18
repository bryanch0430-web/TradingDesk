"""Phase 4 item 5 pure core: data freshness tag (offline, no I/O)."""

from __future__ import annotations

import random

import pytest

from event_desk.data_freshness import Freshness, combine, from_ib_market_data_type, is_live_for_buy


def test_enum_members():
    assert [f.name for f in Freshness] == ["LIVE", "FROZEN", "DELAYED", "HISTORICAL", "UNKNOWN"]


@pytest.mark.parametrize(
    "value,expected",
    [(1, Freshness.LIVE), (2, Freshness.FROZEN), (3, Freshness.DELAYED), (4, Freshness.DELAYED)],
)
def test_ib_mapping_known(value, expected):
    assert from_ib_market_data_type(value) is expected


@pytest.mark.parametrize(
    "value",
    [None, float("nan"), float("inf"), True, False, "1", "3", "", 0, 5, -1, 99, 1.0, 3.0, b"1", [1], {1: 1}, object(), (3,)],
)
def test_ib_mapping_odd_inputs_are_unknown(value):
    assert from_ib_market_data_type(value) is Freshness.UNKNOWN


def test_ib_mapping_total_with_hostile_objects():
    class Boom:
        def __eq__(self, other):
            raise RuntimeError("eq")

        def __hash__(self):
            raise RuntimeError("hash")

        def __int__(self):
            raise RuntimeError("int")

        def __bool__(self):
            raise RuntimeError("bool")

    class IntSub(int):
        def __eq__(self, other):
            raise RuntimeError("eq")

        __hash__ = int.__hash__

    assert from_ib_market_data_type(Boom()) is Freshness.UNKNOWN
    assert from_ib_market_data_type(IntSub(1)) is Freshness.UNKNOWN


def test_ib_mapping_fuzz_never_raises():
    rng = random.Random(7)
    pool = [None, True, False, 0, 1, 2, 3, 4, 5, 2**80, -(2**80), 1.5, float("nan"), "x", b"", [], {}, set(), object(), 1j]
    for _ in range(500):
        v = rng.choice(pool)
        assert isinstance(from_ib_market_data_type(v), Freshness)


def test_is_live_for_buy_only_live():
    assert is_live_for_buy(Freshness.LIVE) is True
    for f in Freshness:
        if f is not Freshness.LIVE:
            assert is_live_for_buy(f) is False
    for odd in (None, "LIVE", 1, object()):
        assert is_live_for_buy(odd) is False


def test_combine_empty_is_unknown():
    assert combine() is Freshness.UNKNOWN


def test_combine_total_order_worst_wins():
    order = [Freshness.LIVE, Freshness.FROZEN, Freshness.DELAYED, Freshness.HISTORICAL, Freshness.UNKNOWN]
    for i, a in enumerate(order):
        assert combine(a) is a
        for b in order[i:]:
            assert combine(a, b) is b
            assert combine(b, a) is b
    assert combine(*order) is Freshness.UNKNOWN
    assert combine(Freshness.LIVE, Freshness.LIVE) is Freshness.LIVE
    assert combine(Freshness.LIVE, Freshness.DELAYED, Freshness.FROZEN) is Freshness.DELAYED


def test_combine_non_member_is_unknown():
    assert combine(Freshness.LIVE, None) is Freshness.UNKNOWN  # type: ignore[arg-type]
    assert combine("LIVE") is Freshness.UNKNOWN  # type: ignore[arg-type]
