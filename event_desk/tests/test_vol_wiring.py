"""The volatility forecast in the desk's sizing profile: shown beside the 20-day figure, and it may only shrink a size."""

from __future__ import annotations

import datetime as dt
import math
import random
import tomllib
from decimal import Decimal

from event_desk import agent, analytics, settings
from event_desk.data import Bar

NEW_KEYS = ("vol_fcst_1d_pct", "vol_fcst_5d_pct", "size_vol_pct", "size_vol_source")


def _bars(spec: list[tuple[int, float, float]], seed: int = 1) -> list[Bar]:
    """spec = [(days, close-to-close vol, intraday range vol), ...] in order."""
    rnd = random.Random(seed)
    out, d, p = [], dt.date(2025, 1, 2), 50.0
    for n, cc, rng in spec:
        k = 0
        while k < n:
            if d.weekday() < 5:
                o = p
                c = o * math.exp(rnd.gauss(0, cc))
                h, lo = max(o, c) * (1 + abs(rnd.gauss(0, rng))), min(o, c) * (1 - abs(rnd.gauss(0, rng)))
                out.append(Bar(d, *(Decimal(str(round(x, 4))) for x in (o, h, lo, c)), Decimal("1000000")))
                p, k = c, k + 1
            d += dt.timedelta(days=1)
    return out


def _vp(bars, **kw):
    return analytics.symbol_vol_profile(bars, 3, "bull", max_position_pct=25, target_daily_risk_pct=0.75, **kw)


def test_default_is_the_old_behaviour():
    b = _bars([(270, 0.03, 0.03)])
    off, on = _vp(b), _vp(b, use_forecast=True)
    assert off["vol_fcst_1d_pct"] is None and off["size_vol_source"] == "20d_close"
    for k in ("daily_vol_pct", "ann_vol_pct", "est_daily_decay_pct", "est_3d_decay_pct", "est_weekly_decay_pct"):
        assert on[k] == off[k]  # the forecast never changes vol or decay figures


def test_forecast_above_recent_vol_cuts_the_size():
    b = _bars([(270, 0.01, 0.06)])  # closes barely move, intraday ranges are wide
    off, on = _vp(b), _vp(b, use_forecast=True)
    assert on["vol_fcst_1d_pct"] > off["daily_vol_pct"]
    assert on["size_vol_source"] == "forecast_1d" and on["size_vol_pct"] == on["vol_fcst_1d_pct"]
    assert on["suggested_max_pct"] < off["suggested_max_pct"]
    assert on["suggested_max_pct"] == max(2, min(25, math.floor(0.75 / on["vol_fcst_1d_pct"] * 100)))


def test_forecast_below_recent_vol_never_raises_the_size():
    b = _bars([(240, 0.01, 0.005), (24, 0.06, 0.02), (6, 0.002, 0.002)])
    off, on = _vp(b), _vp(b, use_forecast=True)
    assert on["vol_fcst_1d_pct"] < off["daily_vol_pct"]
    assert on["size_vol_source"] == "20d_close" and on["suggested_max_pct"] == off["suggested_max_pct"]


def test_size_never_larger_with_the_forecast():
    for seed in range(40):
        rnd = random.Random(seed)
        b = _bars([(rnd.randint(60, 150), rnd.uniform(0.003, 0.08), rnd.uniform(0.002, 0.08)) for _ in range(3)], seed)
        assert _vp(b, use_forecast=True)["suggested_max_pct"] <= _vp(b)["suggested_max_pct"]


def test_short_or_missing_history_gives_no_forecast():
    b = _bars([(120, 0.02, 0.02)])
    on = _vp(b, use_forecast=True)
    assert on["vol_fcst_1d_pct"] is None and on["size_vol_source"] == "20d_close"
    assert on["suggested_max_pct"] == _vp(b)["suggested_max_pct"]
    for empty in ([], b[:5]):
        row = _vp(empty, use_forecast=True)
        assert all(k in row for k in NEW_KEYS) and row["vol_fcst_1d_pct"] is None and row["suggested_max_pct"] == 10


def test_bad_forecast_falls_back(monkeypatch):
    b = _bars([(270, 0.01, 0.06)])
    off = _vp(b)

    def boom(*_a, **_k):
        raise RuntimeError("x")

    monkeypatch.setattr(analytics.vol_forecast, "forecast_variance", boom)
    assert _vp(b, use_forecast=True)["suggested_max_pct"] == off["suggested_max_pct"]
    monkeypatch.setattr(analytics.vol_forecast, "forecast_variance", lambda *_a, **_k: float("nan"))
    on = _vp(b, use_forecast=True)
    assert on["vol_fcst_1d_pct"] is None and on["suggested_max_pct"] == off["suggested_max_pct"]


def test_crypto_funds_keep_the_old_number():
    cfg = tomllib.loads(settings.CONFIG.read_text(encoding="utf-8"))
    allowed = {e["symbol"]: analytics.forecast_allowed(e["theme"]) for e in cfg["etf"]}
    off = {s for s, ok in allowed.items() if not ok}
    assert off == set()  # the crypto funds left the universe 2026-12-18
    assert not analytics.forecast_allowed("Bitcoin") and not analytics.forecast_allowed("Ethereum")  # the guard stays
    assert analytics.forecast_allowed(None) and analytics.forecast_allowed("Semiconductors")


def test_prompt_explains_the_forecast():
    text = agent.event_system_prompt(25, 8, "paper", 60)
    assert agent.PROMPT_VERSION >= "desk-agent-v3.4"
    assert "vol_fcst_1d_pct" in text and "never raises suggested_max_pct" in text and "nothing about direction" in text
