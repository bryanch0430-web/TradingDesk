"""PATTERNS_SPEC.md v0.11: atr_pct = ATR14 / Close(t); tight_range = depth < 0.05 or atr_pct < 0.01."""

from __future__ import annotations

from decimal import Decimal as D

import pytest

from patterns_core import components, flat_base, report
from patterns_core.bars import window
from patterns_core.engine import SymbolData
from patterns_core.events import EventType, Pattern
from patterns_core.numeric import q_ratio
from step4_helpers import ctx, flat_base_tape, of_type, run_tape
from synthetic import Tape, lcg_bars


def test_atr_pct_is_the_unquantized_atr14_over_the_close():
    bars = lcg_bars(300)
    t = bars[-1].date
    comps = components.compute(bars, [], t)
    w = window(bars, t)
    assert comps.atr_pct == q_ratio(components.atr(w, 14) / w[-1].close)
    assert comps.atr_pct.as_tuple().exponent == -6


def test_atr_pct_is_empty_with_fewer_than_14_bars():
    bars = lcg_bars(13)
    assert components.compute(bars, [], bars[-1].date).atr_pct is None


@pytest.mark.parametrize(
    ("depth", "atr_pct", "expected"),
    [
        (D("0.049999"), None, True),
        (D("0.060000"), D("0.009999"), True),
        (D("0.060000"), D("0.010000"), False),
        (D("0.050000"), D("0.010000"), False),
        (D("0.060000"), None, None),
        (None, D("0.005000"), True),
        (None, D("0.020000"), None),
        (None, None, None),
    ],
)
def test_tight_range_is_either_condition_with_unknowns_kept_unknown(depth, atr_pct, expected):
    assert flat_base.tight_range(depth, atr_pct) is expected


def _quiet_base():
    """Pivot bar high 101 low 94, then 24 very narrow bars: depth (101 - 94) / 101 = 0.069307 >= 0.05,
    but ATR14 over the close is below 1%."""
    t = Tape()
    t.uptrend()
    t.add(99, 101, 94, 99)
    t.flat(24, o="99.5", h="99.6", low="99.4", c="99.5")
    return t, t.bars[-3].date


def test_a_base_that_barely_moves_is_tight_through_atr_pct():
    t, first = _quiet_base()
    (created,) = of_type(run_tape(t, first), EventType.CREATED)
    f = created.raw_features
    assert f["base_depth_pct"] == D("0.069307") and f["atr_pct"] < D("0.01")
    assert f["tight_range"] is True
    market = [SymbolData("TEST|1", "TEST", tuple(t.bars))]
    (row,) = report.build(t.last_day, [created], market, ctx(first), D("0.08")).rows
    assert row["group"] == report.TIGHT_GROUP


def test_a_normal_base_is_not_tight_and_records_atr_pct():
    t, first = flat_base_tape()
    (created,) = of_type(run_tape(t, first), EventType.CREATED)
    assert created.raw_features["atr_pct"] >= D("0.01") and created.raw_features["tight_range"] is False


def test_atr_pct_is_a_feature_of_pocket_pivot_events_and_tight_range_stays_empty_there():
    t = Tape()
    t.uptrend()
    ev = run_tape(t, t.bars[-5].date, patterns=frozenset({Pattern.POCKET_PIVOT}))
    signals = of_type(ev, EventType.SIGNAL)
    assert signals
    for e in signals:
        assert e.raw_features["atr_pct"] is not None and e.raw_features["tight_range"] is None
