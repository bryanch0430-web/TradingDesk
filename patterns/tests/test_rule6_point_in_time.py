"""CLAUDE.md section 6 rule 6: at bar t a detector may use only data up to t and never repaint.

Static bans here (PATTERNS_SPEC.md section 11 item 6). Look-ahead through positional indexing such as
``iloc[t + 1]`` cannot be caught statically; the prefix-invariance tests (steps 3 and 4) cover it.
"""

from __future__ import annotations

import ast
import datetime as dt
from decimal import Decimal as D

import pytest

from helpers import REPO, SRC, lookahead_violations, parse, python_files
from patterns_core import engine, sessions
from patterns_core.bars import Bar, Split
from patterns_core.components import compute
from patterns_core.definitions import DEFAULTS
from patterns_core.events import EventType, detection_events
from patterns_core.universe import PRESETS
from synthetic import Tape, lcg_bars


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


# --- step 4: detectors and events ------------------------------------------------------------------


def _market():
    """Three hand-made identities: a Flat Base that breaks out, the same tape with a 2-for-1 split inside
    the base, and a noisy uptrend that produces Pocket Pivot signals on some days."""
    a = Tape()
    a.uptrend()
    first = a.next_day
    a.pivot_base()  # v0.9 shape: created on the last of these bars
    a.flat(4)  # highs 101 = pivot: no update
    a.add(99, 103, 98, 102)
    a.flat(20, o=103, h=104, low=100, c=103)
    split_day = a.bars[-23].date  # two days after creation: the candidate already exists
    raw = [
        Bar(b.date, b.open * 2, b.high * 2, b.low * 2, b.close * 2, b.volume / 2) if b.date < split_day else b
        for b in a.bars
    ]
    noisy = Tape()
    for k in range(len(a.bars)):
        c = D("40") * D("1.006") ** k * (1 + D(k % 5 - 2) / 100)
        noisy.add(c, c * D("1.01"), c * D("0.99"), c, 1_500_000 + 250_000 * (k % 4))
    market = [
        engine.SymbolData("AAA|1", "AAA", tuple(a.bars)),
        engine.SymbolData("BBB|1", "BBB", tuple(raw), (Split(split_day, D(1), D(2)),)),
        engine.SymbolData("CCC|1", "CCC", tuple(noisy.bars)),
    ]
    return market, sessions.at(sessions.index(first) - 2), a.last_day


def _upto(market, t):
    return [
        engine.SymbolData(s.symbol_key, s.symbol, tuple(b for b in s.bars if b.date <= t), s.splits)
        for s in market
    ]


def _ctx(start):
    return engine.Context(
        DEFAULTS,
        PRESETS["universe_v1_pilot"],
        start=start,
        exclusion=frozenset(),
        clock=lambda: dt.datetime(2030, 1, 1, tzinfo=dt.UTC),
    )


def test_prefix_invariance_of_detectors():
    market, start, end = _market()
    full = engine.replay(market, _ctx(start), start, end)
    assert {e.event_type for e in full} >= {EventType.CREATED, EventType.BREAKOUT, EventType.SIGNAL}
    assert any(e.event_type == EventType.SPLIT_RESCALE for e in full)
    days = sessions.between(start, end)
    for t in days[3::7] + [end]:
        cut = engine.replay(_upto(market, t), _ctx(start), start, t)
        assert cut == [e for e in full if e.bar_date <= t], t


def test_run_and_replay_produce_same_detection_events():
    market, start, end = _market()
    ran = engine.run(market, [], _ctx(start), end)  # day by day, state rebuilt from events each day
    assert any(e.event_type == EventType.ENTRY_REF_RECORDED for e in ran)  # tracking really happened
    replayed = engine.replay(market, _ctx(start), start, end)
    assert detection_events(ran) == replayed
