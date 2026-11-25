import datetime as dt

import numpy as np
import pandas as pd
import pytest

from s3 import outer_calibration as oc
from s3 import stops

P = stops.StopParams(
    day_selection="TRIGGER_LIKE",
    entry_source="MINUTE_0930_OPEN",
    first_bar_policy="UNKNOWN_IF_TOUCHED",
    slip_denominator="P_ENTRY",
)


def _bars(day, rows):
    """rows: list of (HH:MM, o, h, l, c, vw)"""
    ts = pd.DatetimeIndex([f"{day} {r[0]}" for r in rows]).tz_localize("America/New_York")
    return pd.DataFrame(
        {
            "ts_et": ts,
            "o": [r[1] for r in rows],
            "h": [r[2] for r in rows],
            "l": [r[3] for r in rows],
            "c": [r[4] for r in rows],
            "vw": [r[5] for r in rows],
        }
    )


def test_cancel_times():
    assert stops.cancel_stop_time(15) == dt.time(15, 44, 0)
    assert stops.cancel_stop_time(10) == dt.time(15, 49, 0)
    assert stops.cancel_stop_time(5) == dt.time(15, 49, 0)


def test_long_stop_hit_slippage_versions():
    b = _bars(
        "2025-03-04",
        [
            ("09:24", 100, 100, 100, 100, 100),
            ("09:30", 100, 100.2, 99.8, 100, 100),
            ("10:15", 99.5, 99.6, 98.7, 98.9, 98.9),
        ],
    )
    r = stops.simulate_day(dt.date(2025, 3, 4), 1, 100.0, 0.01, b, P)
    assert r.status == "STOP_HIT" and r.K == pytest.approx(99.0)
    assert r.slip_vwap == pytest.approx((99.0 - 98.9) / 100)
    assert r.slip_extreme == pytest.approx((99.0 - 98.7) / 100)


def test_short_stop_and_premarket_ignored():
    b = _bars(
        "2025-03-04", [("09:00", 105, 106, 104, 105, 105), ("11:00", 100.5, 101.3, 100.4, 101.2, 101.1)]
    )
    r = stops.simulate_day(dt.date(2025, 3, 4), -1, 100.0, 0.01, b, P)
    assert r.status == "STOP_HIT" and r.slip_vwap == pytest.approx(-1 * (101.0 - 101.1) / 100)


def test_first_bar_policy_and_window_end():
    b = _bars("2025-03-04", [("09:30", 100, 100, 98.5, 99, 99)])
    assert stops.simulate_day(dt.date(2025, 3, 4), 1, 100.0, 0.01, b, P).status == "UNKNOWN"
    p2 = stops.StopParams(
        day_selection="TRIGGER_LIKE",
        entry_source="MINUTE_0930_OPEN",
        first_bar_policy="INCLUDE",
        slip_denominator="K",
    )
    assert stops.simulate_day(dt.date(2025, 3, 4), 1, 100.0, 0.01, b, p2).status == "STOP_HIT"
    late = _bars("2025-03-04", [("09:31", 100, 100, 99.5, 100, 100), ("15:44", 99, 99, 98, 98, 98)])
    assert stops.simulate_day(dt.date(2025, 3, 4), 1, 100.0, 0.01, late, P).status == "NO_STOP"
    p10 = stops.StopParams(
        day_selection="TRIGGER_LIKE",
        entry_source="MINUTE_0930_OPEN",
        first_bar_policy="UNKNOWN_IF_TOUCHED",
        ib_offset_min=10,
        slip_denominator="K",
    )
    assert stops.simulate_day(dt.date(2025, 3, 4), 1, 100.0, 0.01, late, p10).status == "STOP_HIT"


def test_missing_minutes_not_zero():
    empty = _bars("2025-03-04", [])
    r = stops.simulate_day(dt.date(2025, 3, 4), 1, 100.0, 0.01, empty, P)
    assert r.status == "NO_MINUTE_DATA"
    cal = stops.calibrate([r])
    assert cal["stop_slippage"] is None and cal["n_valid"] == 0


def test_calibrate_floor_and_select_days():
    rs = [stops.DayResult(dt.date(2025, 1, 2), 1, 100, 99, "STOP_HIT", slip_vwap=0.0001, slip_extreme=0.001)]
    assert stops.calibrate(rs)["stop_slippage"] == pytest.approx(5e-4)
    idx = pd.to_datetime(["2025-01-02", "2025-01-03", "2025-01-06"])
    d = pd.DataFrame(
        {
            "g": [0.02, -0.001, 0.03],
            "sigma_g": 0.01,
            "sigma_oc": 0.01,
            "exclude_data_error": [False, False, False],
        },
        index=idx,
    )
    sel = stops.select_days(d, frozenset({dt.date(2025, 1, 6)}), P)
    assert list(sel.index) == [pd.Timestamp("2025-01-02")] and sel["direction"].tolist() == [1]


def test_outer_framework_small_run_and_wilson():
    lo, hi = oc.wilson(0, 100)
    assert lo == pytest.approx(0.0, abs=1e-12) and 0.03 < hi < 0.04
    gen = oc.timing_only_poisson_normal(0.9, 0.012)
    rep = oc.run_outer(gen, "T", n_outer=5, B=199)
    assert sum(rep.counts[k] for k in ("PASS", "BELOW", "INCONCLUSIVE", "UNAVAILABLE")) == 5
    rep2 = oc.run_outer(gen, "T", n_outer=5, B=199)
    assert rep.counts == rep2.counts  # deterministic given seeds
    with pytest.raises(ValueError):
        oc.run_outer(gen, "T", n_outer=1, inner_seed_mode="X")
    assert np.isfinite(rep.rates["pass_false_rate"])
