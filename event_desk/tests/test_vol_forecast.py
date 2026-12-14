"""vol_forecast: OHLC variance proxy and the fixed-weight three-smoother forecast, strictly point-in-time."""

from __future__ import annotations

import datetime as dt
import math
import random
from decimal import Decimal

import pytest

from event_desk import vol_forecast as vf
from event_desk.data import Bar


def _bars(n: int, seed: int, start=dt.date(2025, 1, 2), vol: float = 0.02) -> list[Bar]:
    rnd = random.Random(seed)
    out, d, p = [], start, 50.0
    while len(out) < n:
        if d.weekday() < 5:
            o = p * math.exp(rnd.gauss(0, vol / 3))
            c = o * math.exp(rnd.gauss(0, vol))
            h, lo = max(o, c) * (1 + abs(rnd.gauss(0, vol / 2))), min(o, c) * (1 - abs(rnd.gauss(0, vol / 2)))
            out.append(Bar(d, *(Decimal(str(round(x, 4))) for x in (o, h, lo, c)), Decimal("1000000")))
            p = c
        d += dt.timedelta(days=1)
    return out


def test_proxy_skips_bad_bars():
    b = _bars(40, 1)
    dates, v, r2 = vf.daily_variances(b)
    assert len(dates) == 39 and (v >= vf.VAR_FLOOR).all() and len(r2) == 39
    bad = list(b)
    bad[10] = Bar(b[10].d, b[10].o, b[10].lo, b[10].h, b[10].c, b[10].v)  # high < low
    bad[20] = Bar(b[20].d, *([b[19].c * 4] * 4), b[20].v)  # x4 overnight and zero range: bad data
    bad[30] = Bar(b[30].d, *([b[30].c] * 4), b[30].v)  # zero-range bar
    kept = vf.daily_variances(bad)[0]
    assert b[10].d not in kept and b[20].d not in kept and b[30].d not in kept


def test_forecast_formula_and_scale():
    b = _bars(290, 2, vol=0.02)
    _, v, r2 = vf.daily_variances(b)
    w = vf.WEIGHTS[1]
    lam5, lam22 = 1 - 2 / 6, 1 - 2 / 23
    k5 = [lam5 ** (len(v) - 1 - i) for i in range(len(v))]
    k22 = [lam22 ** (len(v) - 1 - i) for i in range(len(v))]
    want = (
        w[0] * sum(a * x for a, x in zip(k5, v, strict=True)) / sum(k5)
        + w[1] * float(v.mean())
        + w[2] * sum(a * x for a, x in zip(k22, r2, strict=True)) / sum(k22)
    )
    assert vf.forecast_variance(b, 1) == pytest.approx(want, rel=1e-12)
    assert 1.0 < math.sqrt(vf.forecast_variance(b, 1)) * 100 < 4.0  # simulated daily vol is about 2%
    for h in (1, 5):
        assert sum(vf.WEIGHTS[h]) == pytest.approx(1.0, abs=0.05) and min(vf.WEIGHTS[h]) > 0
    with pytest.raises(ValueError):
        vf.forecast_variance(b, 3)


def test_point_in_time_and_recent_vol_raises_forecast():
    b = _bars(300, 3)
    as_of = b[249].d
    f = vf.forecast_universe({"UPRO": b}, as_of)
    wild = b[:250] + _bars(50, 9, start=b[250].d, vol=0.2)
    assert vf.forecast_universe({"UPRO": wild}, as_of) == f  # bars after as_of never matter
    assert f["UPRO"]["asof_bar"] == as_of.isoformat() and f["UPRO"]["short_history"] is False
    calm = vf.forecast_universe({"UPRO": b}, b[-1].d)["UPRO"]["vol_1d_pct"]
    hot = vf.forecast_universe({"UPRO": wild}, wild[-1].d)["UPRO"]["vol_1d_pct"]
    assert hot > 3 * calm


def test_short_history_and_release_rule():
    short = _bars(15, 4)
    row = vf.forecast_universe({"UPRO": short}, short[-1].d)["UPRO"]
    assert row["vol_1d_pct"] is None and row["short_history"] is True
    mid = _bars(60, 5)
    row = vf.forecast_universe({"UPRO": mid}, mid[-1].d)["UPRO"]
    assert row["vol_1d_pct"] is not None and row["short_history"] is True
    both = {"QQQ": _bars(260, 6), "UPRO": _bars(260, 7)}
    assert set(vf.forecast_universe(both, both["UPRO"][-1].d)) == {"UPRO"}
