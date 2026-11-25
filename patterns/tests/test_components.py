"""PATTERNS_SPEC.md v0.4 sections 2, 3.3 and 5: bars, as-of-t split adjustment and base components.

Expected values are worked out by hand in the comments; all data is synthetic.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal as D

import pytest

from patterns_core import components as C
from patterns_core.bars import Bar, Split, adjust_as_of, window
from synthetic import day, flat_bars, make_bar

# --- bars and splits ---------------------------------------------------------------------------------


def _split_series():
    # 2-for-1 split executed on day 2: raw prices halve, volume doubles from that day on.
    return [
        make_bar(0, 100, 101, 99, 100, 10),
        make_bar(1, 100, 101, 99, 100, 10),
        make_bar(2, 50, 50.5, 49.5, 50, 20),
        make_bar(3, 50, 50.5, 49.5, 50, 20),
    ], [Split(day(2), D(1), D(2))]


def test_split_after_t_is_not_used_and_later_bars_are_dropped():
    bars, splits = _split_series()
    out = adjust_as_of(bars, splits, day(1))
    assert [b.date for b in out] == [day(0), day(1)]
    assert [b.close for b in out] == [D(100), D(100)] and [b.volume for b in out] == [D(10), D(10)]


def test_split_on_or_before_t_adjusts_only_earlier_bars():
    bars, splits = _split_series()
    out = adjust_as_of(bars, splits, day(3))
    assert [b.close for b in out] == [D(50)] * 4
    assert [b.high for b in out] == [D("50.5")] * 4
    assert [b.volume for b in out] == [D(20)] * 4
    assert out[2] is bars[2]  # the execution-date bar is already post-split


def test_reverse_split_multiplies_earlier_prices():
    bars = [make_bar(0, 2, 2.1, 1.9, 2, 1000), make_bar(1, 20, 21, 19, 20, 100)]
    out = adjust_as_of(bars, [Split(day(1), D(10), D(1))], day(1))
    assert out[0].close == D(20) and out[0].volume == D(100)


def test_unsorted_bars_are_rejected():
    bars, _ = _split_series()
    with pytest.raises(ValueError):
        adjust_as_of([bars[1], bars[0]], [], day(1))


def test_window_takes_last_n_bars_up_to_t():
    bars = flat_bars(range(1, 11))
    assert [b.close for b in window(bars, day(7), 3)] == [D(6), D(7), D(8)]
    assert len(window(bars, day(2), 252)) == 3


def test_compute_is_none_without_a_bar_on_t():
    bars = flat_bars([10] * 5)
    gap = [b for b in bars if b.date != day(3)]
    assert C.compute(gap, [], day(3)) is None
    assert C.compute(gap, [], day(4)) is not None


# --- SMA, EMA, ATR -----------------------------------------------------------------------------------


def test_sma():
    assert C.sma([D(1), D(2), D(3), D(4), D(5)], 3) == D(4)
    assert C.sma([D(1), D(2)], 3) is None


def test_ema_seed_and_recursion():
    # seed = mean(1, 2, 3) = 2; alpha = 2/4; 2 + .5*(4-2) = 3; 3 + .5*(5-3) = 4
    assert C.ema_series([D(1), D(2), D(3), D(4), D(5)], 3) == [None, None, D(2), D(3), D(4)]
    assert C.ema([D(1), D(2)], 3) is None


def test_true_range_and_atr():
    bars = [
        make_bar(0, 9, 10, 8, 9),
        make_bar(1, 10, 11, 9, 10),
        make_bar(2, 11, 13, 10, 12),
        make_bar(3, 11, 12, 9, 10),
    ]
    # TR: 2 (first bar H-L); max(2, |11-9|, |9-9|) = 2; max(3, |13-10|, 0) = 3; max(3, 0, |9-12|) = 3
    assert C.true_ranges(bars) == [D(2), D(2), D(3), D(3)]
    # seed mean(2, 2) = 2; (2*1 + 3)/2 = 2.5; (2.5*1 + 3)/2 = 2.75
    assert C.atr_series(bars, 2) == [None, D(2), D("2.5"), D("2.75")]


def test_true_range_uses_gap_from_previous_close():
    bars = [make_bar(0, 9, 10, 8, 9), make_bar(1, 19.5, 20, 19, 19.5)]
    assert C.true_ranges(bars)[1] == D(11)  # max(1, |20-9|, |19-9|)


# --- 252-bar components on a rising and a falling series ----------------------------------------------


def test_rising_series_full_window():
    bars = flat_bars([100 + i for i in range(252)])  # closes 100..351, high = close + 1
    c = C.compute(bars, [], day(251))
    assert c.bars_in_window == 252 and c.close == D(351)
    assert (c.sma50, c.sma150, c.sma200) == (D("326.5"), D("276.5"), D("251.5"))
    # a linear series keeps the EMA at close - (n-1)/2 when seeded with the mean of its first n closes
    assert (c.ema10, c.ema20, c.ema21) == (D("346.5"), D("341.5"), D(341))
    assert c.atr14 == D(2) and c.atr20 == D(2)  # every TR is 2
    assert c.hi_52w == D(352)
    assert c.tt is True  # 351 > 326.5 > 276.5 > 251.5 and 351 >= 0.75 * 352
    assert c.vol_ratio == D(1) and c.vol_dryup == D(1)
    assert c.nr7 is False  # equal ranges are not strictly smaller
    assert c.squeeze_on is False and c.squeeze_bars == 0  # BB ±11.5 is wider than Keltner ±3


def test_falling_series_fails_trend_template():
    c = C.compute(flat_bars([400 - i for i in range(252)]), [], day(251))
    assert c.tt is False


def test_insufficient_bars_give_none():
    c = C.compute(flat_bars([100 + i for i in range(251)]), [], day(250))
    assert c.sma200 is not None
    assert c.hi_52w is None and c.tt is None
    short = C.compute(flat_bars([10] * 5), [], day(4))
    assert short.sma50 is None and short.ema10 is None and short.atr14 is None
    assert short.vol_ratio is None and short.vol_dryup is None and short.nr7 is None
    assert short.squeeze_on is None and short.squeeze_bars is None


# --- volume --------------------------------------------------------------------------------------------


def test_vol_ratio():
    assert C.vol_ratio(flat_bars([10] * 51, volumes=[100] * 50 + [200])) == D(2)
    assert C.vol_ratio(flat_bars([10] * 50, volumes=[100] * 49 + [200])) is None
    assert C.vol_ratio(flat_bars([10] * 51, volumes=[0] * 51)) is None  # zero average: cannot compute


def test_vol_dryup():
    # mean(last 10) = 50; mean(last 50) = (40*100 + 10*50)/50 = 90; 50/90 = 0.5555... -> 0.555556
    assert C.vol_dryup(flat_bars([10] * 50, volumes=[100] * 40 + [50] * 10)) == D("0.555556")
    assert C.vol_dryup(flat_bars([10] * 49)) is None


def test_volume_with_fractions_and_exponents():
    bars = flat_bars([10] * 51, volumes=["1.2e+07"] * 50 + ["2.4E+7"])
    assert C.vol_ratio(bars) == D(2)


# --- NR7 -----------------------------------------------------------------------------------------------


def _ranges(ranges):
    return [make_bar(i, 10, D(10) + D(r), 10, 10) for i, r in enumerate(ranges)]


@pytest.mark.parametrize(
    ("ranges", "expected"),
    [
        ([3, 3, 3, 3, 3, 3, 2], True),
        ([3, 3, 3, 3, 3, 3, 3], False),  # equal is not strictly smaller
        ([3, 3, 3, 3, 3, 3, 0], True),  # zero range today
        ([3, 0, 3, 3, 3, 3, 0], False),  # zero range today and on an earlier bar
        ([9, 3, 3, 3, 3, 3, 3, 2], True),  # only the previous six count
    ],
)
def test_nr7(ranges, expected):
    assert C.nr7(_ranges(ranges)) is expected


def test_nr7_needs_seven_bars():
    assert C.nr7(_ranges([3, 3, 3, 3, 3, 2])) is None


# --- Squeeze -------------------------------------------------------------------------------------------


def test_squeeze_on_constant_series_and_bar_count():
    # closes 100, high 101, low 99: BB = 100 ± 0; EMA20 = 100; ATR20 = 2 -> Keltner 100 ± 3
    series = C.squeeze_series(flat_bars([100] * 25))
    assert series[:19] == [None] * 19 and series[19:] == [True] * 6
    c = C.compute(flat_bars([100] * 25), [], day(24))
    assert c.squeeze_on is True and c.squeeze_bars == 6


def test_squeeze_turns_off_after_a_jump():
    bars = flat_bars([100] * 24 + [120])
    c = C.compute(bars, [], day(24))
    assert c.squeeze_on is False and c.squeeze_bars == 0


def test_squeeze_needs_twenty_bars():
    c = C.compute(flat_bars([100] * 19), [], day(18))
    assert c.squeeze_on is None and c.squeeze_bars is None


@pytest.mark.parametrize(
    ("bands", "expected"),
    [
        (("101.9999", "98.0001", "102", "98"), True),
        (("102", "98.0001", "102", "98"), False),  # upper bands equal
        (("101.9999", "98", "102", "98"), False),  # lower bands equal
        (("102.00004", "98.0001", "102.00001", "98"), False),  # equal after quantizing to 0.0001
    ],
)
def test_squeeze_condition_is_strict_on_quantized_bands(bands, expected):
    assert C.squeeze_condition(*(D(b) for b in bands)) is expected


# --- swing points ----------------------------------------------------------------------------------------


def _highs(highs):
    return [make_bar(i, h, h, D(str(h)) - D("0.5"), h) for i, h in enumerate(highs)]


def test_swing_high_is_confirmed_k_bars_later_and_never_repainted():
    bars = _highs([1, 2, 5, 2, 1, 1, 9, 1, 1])
    assert C.swing_points(bars[:4], 2)[0] == []  # bar 2 still needs two bars on its right
    first = C.swing_points(bars[:5], 2)[0]
    assert [(s.date, s.confirmed_on, s.price) for s in first] == [(day(2), day(4), D(5))]
    later = C.swing_points(bars, 2)[0]
    assert later[0] == first[0]  # unchanged after more bars arrive
    assert [s.date for s in later] == [day(2), day(6)]


def test_swing_requires_strict_extremes():
    assert C.swing_points(_highs([1, 5, 5, 1, 1]), 1)[0] == []
    lows = [make_bar(i, 10, 10, low, 10) for i, low in enumerate([5, 4, 1, 4, 5])]
    assert [s.date for s in C.swing_points(lows, 2)[1]] == [day(2)]


def test_swing_k_must_be_positive():
    with pytest.raises(ValueError):
        C.swing_points(_highs([1, 2, 1]), 0)


def test_bar_is_immutable():
    b = make_bar(0, 1, 1, 1, 1)
    with pytest.raises(AttributeError):
        b.close = D(2)  # type: ignore[misc]
    assert isinstance(b, Bar) and isinstance(b.date, dt.date)
