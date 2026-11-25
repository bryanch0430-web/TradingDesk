"""CLAUDE.md section 6 rule 6: at bar t a detector may use only data up to t and never repaint.

Static bans here (PATTERNS_SPEC.md section 11 item 6). Look-ahead through positional indexing such as
``iloc[t + 1]`` cannot be caught statically; the prefix-invariance tests (steps 3 and 4) cover it.
"""

from __future__ import annotations

import ast
from decimal import Decimal as D

import pytest

from helpers import REPO, SRC, lookahead_violations, parse, python_files
from patterns_core.bars import Bar, Split
from patterns_core.components import compute
from synthetic import lcg_bars


@pytest.mark.parametrize("path", python_files(SRC), ids=lambda p: p.relative_to(REPO).as_posix())
def test_no_lookahead_constructs(path):
    assert lookahead_violations(parse(path)) == []


@pytest.mark.parametrize(
    "snippet",
    [
        "s.shift(-1)",
        "s.shift(periods=-2)",
        "s.rolling(5, center=True).mean()",
        "s.bfill()",
        "s.fillna(method='bfill')",
        "s.interpolate()",
    ],
)
def test_checker_catches_lookahead(snippet):
    assert lookahead_violations(ast.parse(snippet))


def test_checker_allows_backward_shift():
    assert lookahead_violations(ast.parse("s.shift(1)")) == []


SERIES = lcg_bars(280)
SPLIT_INDEX = 200
SPLIT = Split(SERIES[SPLIT_INDEX].date, D(1), D(3))  # 3-for-1


def _raw_with_split(continuous):
    """Unadjusted data as a vendor would send it: before the split, prices x3 and volume / 3."""
    out = []
    for i, b in enumerate(continuous):
        if i < SPLIT_INDEX:
            b = Bar(b.date, b.open * 3, b.high * 3, b.low * 3, b.close * 3, b.volume / 3)
        out.append(b)
    return out


def test_components_prefix_invariance_without_splits():
    for i, bar in enumerate(SERIES):
        assert compute(SERIES[: i + 1], [], bar.date) == compute(SERIES, [], bar.date), bar.date


PRICE_FIELDS = ("close", "sma50", "sma150", "sma200", "ema10", "ema20", "ema21", "atr14", "atr20", "hi_52w")
OTHER_FIELDS = ("bars_in_window", "tt", "vol_ratio", "vol_dryup", "nr7", "squeeze_on", "squeeze_bars")


def test_components_with_split_match_each_base_date():
    raw = _raw_with_split(SERIES)
    quantum = D("0.0001")
    for i, bar in enumerate(SERIES):
        got = compute(raw[: i + 1], [SPLIT], bar.date)
        assert got == compute(raw, [SPLIT], bar.date)  # prefix invariance with a split in the data
        ref = compute(SERIES, [], bar.date)  # continuous series in the post-split frame
        if i >= SPLIT_INDEX:
            assert got == ref, bar.date  # split known at t: identical
            continue
        for name in OTHER_FIELDS:  # split not yet known at t: ratios and flags identical
            assert getattr(got, name) == getattr(ref, name), (bar.date, name)
        for name in PRICE_FIELDS:  # prices are 3x; after rescaling within one quantum
            a, b = getattr(got, name), getattr(ref, name)
            assert (a is None) == (b is None), (bar.date, name)
            if a is not None:
                assert abs(a / 3 - b) <= quantum, (bar.date, name, a, b)


@pytest.mark.skip(reason="step 4: prefix invariance of the detectors (Flat Base, Pocket Pivot) on bars[:t]")
def test_prefix_invariance_of_detectors():
    raise NotImplementedError


@pytest.mark.skip(reason="step 4: day-by-day run and one replay produce the same detection events")
def test_run_and_replay_produce_same_detection_events():
    raise NotImplementedError
