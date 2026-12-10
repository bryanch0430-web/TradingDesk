"""Offline tests for event_desk.implied_move and the `term` output of market_intel.fetch_options_sentiment."""

from __future__ import annotations

import datetime as dt
import math

from event_desk import implied_move as im
from event_desk import market_intel, settings

TERM = [
    {"expiration": "a", "dte_days": 10, "atm_iv_pct": 40.0},
    {"expiration": "b", "dte_days": 30, "atm_iv_pct": 30.0},
]


def test_total_variance_interpolation():
    r = im.implied_move(100.0, TERM, 20, 3, "bull", hv20_pct=25.0)
    iv = math.sqrt((0.16 * 10 + (0.09 * 30 - 0.16 * 10) * 0.5) / 20)
    assert r["available"] is True
    assert r["iv_horizon_pct"] == round(iv * 100, 2)
    sigma = iv * math.sqrt(20 / 365) * 100
    assert r["underlying_1sigma_pct"] == round(sigma, 2)
    assert r["etf_1sigma_abs_pct"] == round(3 * sigma, 2)
    assert r["term_slope_pct"] == 10.0
    hv_sigma = 0.25 * math.sqrt(20 / 365) * 100
    assert r["implied_vs_hv"] == round(sigma / hv_sigma, 2)
    assert "bigger" in r["implied_vs_hv_note"]
    assert "flags" not in r
    assert len(im.summarize(r)) <= 200


def test_exact_expiry_and_front_flag():
    r = im.implied_move(100.0, TERM, 10, 1, "bull")
    assert r["iv_horizon_pct"] == 40.0 and "flags" not in r
    short = im.implied_move(100.0, TERM, 2, 1, "bull")
    assert short["iv_horizon_pct"] == 40.0
    assert "horizon_shorter_than_front_expiry" in short["flags"][0]
    far = im.implied_move(100.0, TERM, 60, 1, "bull")
    assert far["iv_horizon_pct"] == 30.0 and "extrapolation" in far["flags"][0]


def test_single_expiry():
    r = im.implied_move(50.0, TERM[:1], 5, 2, "bull")
    assert r["available"] is True
    assert "single_expiry" in r["flags"]
    assert "term_slope_pct" not in r
    assert r["underlying_1sigma_usd"] == round(50.0 * 0.40 * math.sqrt(5 / 365), 2)


def test_missing_iv_unavailable():
    assert im.implied_move(100.0, [], 5, 3, "bull")["available"] is False
    assert im.implied_move(100.0, [{"dte_days": 5, "atm_iv_pct": None}], 5, 3, "bull")["available"] is False
    assert im.implied_move(100.0, TERM, 0, 3, "bull")["available"] is False
    assert im.implied_move(100.0, TERM, 5, 3, "sideways")["available"] is False
    assert "unavailable" in im.summarize(im.implied_move(100.0, None, 5, 3, "bull"))


def test_bear_sign():
    bull = im.implied_move(100.0, TERM, 10, 3, "bull")
    bear = im.implied_move(100.0, TERM, 10, 3, "bear")
    assert bear["etf_pct_if_underlying_up_1sigma"] == -bull["etf_pct_if_underlying_up_1sigma"] < 0
    assert bear["etf_pct_if_underlying_down_1sigma"] > 0
    assert bear["etf_1sigma_abs_pct"] == bull["etf_1sigma_abs_pct"]


def test_horizon_under_one_day():
    r = im.implied_move(100.0, TERM, 0.25, 3, "bull")
    assert r["available"] is True and r["horizon_days"] == 0.25
    assert r["underlying_1sigma_pct"] == round(0.40 * math.sqrt(0.25 / 365) * 100, 2)
    assert "horizon_shorter_than_front_expiry" in r["flags"][0]


def test_next_event_horizon_days():
    now = dt.datetime(2026, 12, 8, 12, 0, tzinfo=dt.timezone.utc)
    cal = {
        "events": [
            {"event": "EIA", "time_utc": "2026-12-08T18:00:00+00:00", "hours_until": 6.0, "impact": "MEDIUM"},
            {"event": "CPI", "time_utc": "2026-12-09T13:30:00+00:00", "hours_until": 25.5, "impact": "HIGH"},
        ]
    }
    assert im.next_event_horizon_days(cal, now) == round(25.5 / 24, 3)
    assert im.next_event_horizon_days({"events": []}, now) is None
    assert im.next_event_horizon_days(None) is None


def test_fetch_options_sentiment_returns_term_and_old_keys():
    cfg = settings.load()
    as_of = dt.datetime(2026, 12, 8, 12, 0, 0, tzinfo=dt.timezone.utc)

    def rows(iv):
        return {
            "calls": [{"strike": 250.0, "volume": 10, "openInterest": 5, "impliedVolatility": iv}],
            "puts": [{"strike": 250.0, "volume": 20, "openInterest": 5, "impliedVolatility": iv + 0.02}],
        }

    chain = {
        "spot": 250.0,
        "hv20_pct": 25.0,
        "expirations": ["2026-12-09", "2026-12-11", "2026-12-18"],
        "chains": {"2026-12-09": rows(0.40), "2026-12-11": rows(0.35), "2026-12-18": rows(0.30)},
    }
    res = market_intel.fetch_options_sentiment("SOXL", cfg=cfg, as_of_utc=as_of, chain_fetcher=lambda u: chain)
    assert res["term"] == [
        {"expiration": "2026-12-09", "dte_days": 1, "atm_iv_pct": 41.0},
        {"expiration": "2026-12-11", "dte_days": 3, "atm_iv_pct": 36.0},
        {"expiration": "2026-12-18", "dte_days": 10, "atm_iv_pct": 31.0},
    ]
    for key in ("atm_iv_pct", "atm_iv_expiration", "expirations_used", "iv_hv_ratio", "put_call_vol_ratio", "hv20_pct", "spot"):
        assert key in res
    assert res["atm_iv_expiration"] == "2026-12-11" and res["atm_iv_pct"] == 36.0
    assert im.implied_move(res["spot"], res["term"], 2, 3, "bull", res["hv20_pct"])["available"] is True
