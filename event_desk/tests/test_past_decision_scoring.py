"""Past-decision scorecard (get_past_decisions): anchor and verdict-threshold rules.

Offline: daily bars are synthetic, no network, no live data/desk access.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal as D

from event_desk import analogs, settings
from event_desk.data import Bar


class _FakeMarketData:
    def __init__(self, bars: list[Bar]):
        self._bars = bars

    def get_daily_bars(self, symbol, as_of_date=None, limit=None):
        return [b for b in self._bars if as_of_date is None or b.d <= as_of_date]


def _weekday_bars(start: dt.date, closes: list[float]) -> list[Bar]:
    out, d = [], start
    for c in closes:
        while d.weekday() >= 5:
            d += dt.timedelta(days=1)
        px = D(f"{c:.2f}")
        out.append(Bar(d, px, px, px, px, D("1000")))
        d += dt.timedelta(days=1)
    return out


def _ny_iso(day: dt.date, hh: int, mm: int) -> str:
    return dt.datetime.combine(day, dt.time(hh, mm), tzinfo=settings.NY).astimezone(dt.timezone.utc).isoformat()


def _score(bars, started_utc, action="HOLD", as_of=None):
    run = {"research_id": "r1", "started_utc": started_utc, "decisions": [{"symbol": "SOXL", "action": action}]}
    res = analogs.score_past_decisions([run], _FakeMarketData(bars), as_of_date=as_of or bars[-1].d)
    return res["runs"][0]["decisions"][0], res["summary"]


# 25 flat days (zero vol) then: D-1 = 100, D = 110 (the jump), D+1..D+3 = 110
FLAT = [100.0] * 25
BARS = _weekday_bars(dt.date(2026, 10, 1), FLAT + [110.0, 110.0, 110.0, 110.0])
DAY_D = BARS[25].d


def test_in_session_decision_is_anchored_to_decision_day_close():
    # Decided at 14:00 NY on D: D's +10% was (mostly) already visible, so T+1 must not include it.
    dec, _ = _score(BARS, _ny_iso(DAY_D, 14, 0))
    assert dec["realized_1d_pct"] == 0.0
    assert dec["realized_3d_pct"] == 0.0
    assert dec["verdict"] == "NEUTRAL_HOLD"


def test_premarket_decision_is_anchored_to_prior_close():
    # Decided at 08:00 NY on D, before the open: D's move happened after the decision.
    dec, _ = _score(BARS, _ny_iso(DAY_D, 8, 0))
    assert dec["realized_1d_pct"] == 10.0


def test_in_session_decision_is_pending_until_decision_day_bar_exists():
    dec, _ = _score(BARS, _ny_iso(DAY_D, 14, 0), as_of=BARS[24].d)
    assert dec["realized_1d_pct"] is None
    assert dec["verdict"] == "PENDING_CLOSE"


def test_weekend_decision_uses_last_close_before_it():
    sat = DAY_D + dt.timedelta(days=(5 - DAY_D.weekday()) % 7 or 7)
    assert sat.weekday() == 5
    bars = _weekday_bars(dt.date(2026, 10, 1), FLAT + [100.0] * 8)
    fri_idx = max(i for i, b in enumerate(bars) if b.d < sat)
    dec, _ = _score(bars, _ny_iso(sat, 12, 0))
    assert fri_idx + 1 < len(bars)
    assert dec["realized_1d_pct"] == 0.0


def _alternating(n: int, base: float, amp_pct: float) -> list[float]:
    out, px = [], base
    for i in range(n):
        px = px * (1 + (amp_pct if i % 2 == 0 else -amp_pct) / 100.0)
        out.append(px)
    return out


def test_hold_verdict_thresholds_are_symmetric_and_vol_scaled():
    # ~4% daily vol (typical 3x ETF): a +2.5% or -1.5% T+3 move is noise, not a miss / good avoid.
    hist = _alternating(26, 100.0, 4.0)
    last = hist[-1]
    for fwd, expected in ((2.5, "NEUTRAL_HOLD"), (-1.5, "NEUTRAL_HOLD"), (12.0, "MISSED_OPPORTUNITY"), (-12.0, "GOOD_AVOID")):
        closes = hist + [last, last, last * (1 + fwd / 100.0)]
        bars = _weekday_bars(dt.date(2026, 9, 1), closes)
        decision_day = bars[len(hist) - 1].d  # after-close decision: base = this close, T+3 = last bar
        dec, _ = _score(bars, _ny_iso(decision_day, 17, 0))
        assert dec["realized_3d_pct"] == round(fwd, 2), (fwd, dec)
        assert dec["verdict"] == expected, (fwd, dec)
        assert dec["threshold_pct"] >= 2.0


def test_low_vol_floor_keeps_two_percent_threshold():
    bars = _weekday_bars(dt.date(2026, 10, 1), [100.0] * 26 + [100.0, 100.0, 102.5])
    dec, _ = _score(bars, _ny_iso(bars[25].d, 17, 0))
    assert dec["realized_3d_pct"] == 2.5
    assert dec["threshold_pct"] == 2.0
    assert dec["verdict"] == "MISSED_OPPORTUNITY"
