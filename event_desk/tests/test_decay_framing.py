"""Decay is shown to the LLM per day and over the 3-day inverse time stop, not only as a weekly figure.

Offline: synthetic bars, temp DB, replay mode; no network.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from event_desk import agent, analytics, settings
from event_desk import store as store_mod
from event_desk.data import Bar
from event_desk.market_data import MarketDataService

UTC = dt.timezone.utc


def _alternating_bars(n: int = 40, amp: str = "0.04") -> list[Bar]:
    out: list[Bar] = []
    d = dt.date(2026, 8, 3)
    p = Decimal("50.00")
    a = Decimal(amp)
    i = 0
    while len(out) < n:
        if d.weekday() < 5:
            p = (p * (1 + a if i % 2 == 0 else 1 - a)).quantize(Decimal("0.0001"))
            out.append(Bar(d, p, p + Decimal("0.5"), p - Decimal("0.5"), p, Decimal("100000")))
            i += 1
        d += dt.timedelta(days=1)
    return out


def test_vol_profile_reports_daily_and_three_day_decay_consistent_with_weekly():
    bars = _alternating_bars()
    long_p = analytics.symbol_vol_profile(bars, 3, "LONG")
    short_p = analytics.symbol_vol_profile(bars, 3, "SHORT")
    for p in (long_p, short_p):
        assert p["est_daily_decay_pct"] is not None and p["est_daily_decay_pct"] > 0
        assert abs(p["est_daily_decay_pct"] * 5 - p["est_weekly_decay_pct"]) <= 0.03
        assert abs(p["est_3d_decay_pct"] - p["est_daily_decay_pct"] * 3) <= 0.03
    # 3x inverse drag factor (L+1)/2L = 2/3 vs long (L-1)/2L = 1/3
    assert abs(short_p["est_daily_decay_pct"] - 2 * long_p["est_daily_decay_pct"]) <= 0.02


def test_vol_profile_short_history_has_none_decay_fields():
    p = analytics.symbol_vol_profile(_alternating_bars(10), 3, "SHORT")
    assert p["est_daily_decay_pct"] is None
    assert p["est_3d_decay_pct"] is None


def test_preloaded_target_stats_show_daily_and_3d_decay_not_weekly(tmp_path):
    cfg = settings.load()
    now = dt.datetime(2026, 12, 8, 15, 0, tzinfo=UTC)
    store = store_mod.DeskStore(tmp_path / "decay.db")
    md = MarketDataService(store=store, daily_bars_override={e.symbol: _alternating_bars(80) for e in cfg["etfs"]})
    ev = {
        "event_id": "ev_decay",
        "event_type": "NEWS",
        "symbols": ["SOXL", "SOXS"],
        "received_utc": now.isoformat(timespec="seconds"),
        "payload": {},
    }
    pre = agent._build_preloaded_context(
        event=ev,
        as_of_utc=now,
        holdings_for_model={"source": "ibkr_paper", "values": {"NetLiquidation": "100000"}, "positions": []},
        market_data=md,
        store=store,
        cfg=cfg,
        is_replay=True,
    )
    rows = pre["target_stats"]["etfs"]
    assert {r["symbol"] for r in rows} == {"SOXL", "SOXS"}
    for r in rows:
        assert r["est_daily_decay_pct"] is not None
        assert r["est_3d_decay_pct"] is not None
        assert "est_weekly_decay_pct" not in r
    store.close()


def test_system_prompt_frames_decay_over_holding_days():
    prompt = agent.event_system_prompt(max_pct=10, max_steps=6, execution="PAPER_SUBMIT", timeout_s=300)
    assert "est_daily_decay_pct" in prompt
    assert "holding_days" in prompt
