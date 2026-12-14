"""market_pulse ("大市"): broad-market block in the AI preload. Label rules, staleness, change basis, sector ranking,
the release rule (no QQQ / Nasdaq-100 input) and its place in the preload and prompt."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from event_desk import agent, market_pulse, settings
from event_desk import store as store_mod
from event_desk.data import Bar
from event_desk.market_data import MarketDataService

UTC = dt.timezone.utc
RTH = dt.datetime(2026, 12, 11, 17, 45, tzinfo=UTC)  # 12:45 New York


def _snap(taken: dt.datetime = RTH, **chg) -> dict:
    base = {
        "SPY": "0.81",
        "IWM": "0.54",
        "^VIX": "-10.26",
        "HYG": "0.27",
        "SMH": "3.31",
        "XLF": "-0.07",
        "XLE": "-4.38",
        "XBI": "0.86",
        "TLT": "0.55",
        "GLD": "0.66",
    }
    base.update(chg)
    return {
        "taken_utc": taken.isoformat(),
        "regime": "ELEVATED",
        "vix": "23.54",
        "benchmarks": {s: {"close": "1", "chg_1d_pct": v} for s, v in base.items() if v is not None},
    }


def _mtf(h1: str = "BULL", close5: str = "112.33", vwap: str = "112.10", delayed: bool = True) -> dict:
    return {
        "alignment": "ALIGNED_BULL",
        "delayed": delayed,
        "timeframes": {
            "1d": {"bias": "BULL"},
            "1h": {"bias": h1},
            "5m": {"bias": "BULL", "close": close5, "vwap": vwap, "asof": "2026-12-11T17:05:00+00:00"},
        },
    }


def test_risk_on_off_mixed_unknown():
    on = market_pulse.build(_snap(), _mtf(), as_of_utc=RTH, session="RTH")
    assert on["risk_label"] == "RISK_ON" and on["risk_score"] == 4
    assert on["risk_inputs"] == ["SPY +0.81% (+1)", "VIX -10.26% (+1)", "HYG +0.27% (+1)", "S&P 1H BULL (+1)"]
    off = market_pulse.build(_snap(SPY="-1.20", **{"^VIX": "8.0"}, HYG="-0.40"), _mtf("BEAR"), as_of_utc=RTH, session="RTH")
    assert off["risk_label"] == "RISK_OFF" and off["risk_score"] == -4
    mixed = market_pulse.build(_snap(SPY="0.10", **{"^VIX": "1.0"}, HYG="-0.20"), _mtf("BULL"), as_of_utc=RTH, session="RTH")
    assert mixed["risk_label"] == "MIXED" and mixed["risk_score"] == 0
    # thresholds are inclusive: exactly +0.30 / -3.0 / +0.15 count
    edge = market_pulse.build(_snap(SPY="0.30", **{"^VIX": "-3.0"}, HYG="0.15"), None, as_of_utc=RTH, session="RTH")
    assert edge["risk_score"] == 3 and edge["risk_label"] == "RISK_ON"
    one = market_pulse.build(None, _mtf(), as_of_utc=RTH, session="RTH")
    assert one["risk_label"] == "UNKNOWN" and one["available"] is False  # one input is not enough
    assert market_pulse.build(None, None, as_of_utc=RTH, session="RTH")["risk_label"] == "UNKNOWN"


def test_stale_snapshot_in_rth_is_not_used_for_the_label():
    old = RTH - dt.timedelta(minutes=market_pulse.SNAPSHOT_MAX_AGE_MIN + 1)
    p = market_pulse.build(_snap(taken=old), _mtf(), as_of_utc=RTH, session="RTH")
    assert p["stale"] is True and p["risk_label"] == "UNKNOWN" and p["risk_inputs"] == ["S&P 1H BULL (+1)"]
    assert p["index_chg_pct"]["SPY"] == "0.81"  # still shown, just not scored
    after = market_pulse.build(_snap(taken=old), None, as_of_utc=RTH, session="AFTER_HOURS")
    assert after["stale"] is False  # outside RTH an older snapshot is normal


def test_change_basis_today_vs_last_session():
    assert market_pulse.build(_snap(), None, as_of_utc=RTH, session="RTH")["chg_basis"] == "today_vs_prior_close"
    pre = dt.datetime(2026, 12, 14, 13, 0, tzinfo=UTC)  # 08:00 New York, before the open
    assert market_pulse.build(_snap(taken=pre), None, as_of_utc=pre, session="PRE_MARKET")["chg_basis"] == "last_session"


def test_sectors_ranked_with_leaders_and_laggards():
    p = market_pulse.build(_snap(), None, as_of_utc=RTH, session="RTH")
    assert list(p["sectors_chg_pct"]) == ["SMH", "XBI", "GLD", "TLT", "HYG", "XLF", "XLE"]
    assert p["leaders"] == ["SMH +3.31%", "XBI +0.86%"] and p["laggards"] == ["XLE -4.38%", "XLF -0.07%"]
    assert p["index_chg_pct"] == {"SPY": "0.81", "IWM": "0.54"} and p["vix"] == "23.54" and p["vix_chg_pct"] == "-10.26"


def test_sp500_trend_from_the_proxy():
    t = market_pulse.build(None, _mtf(close5="112.00", vwap="112.10"), as_of_utc=RTH, session="RTH")["sp500_trend"]
    assert t["proxy"] == "UPRO" and t["1h"] == "BULL" and t["above_5m_vwap"] is False and t["bars_delayed"] is True
    assert market_pulse.build(None, _mtf(vwap=None), as_of_utc=RTH, session="RTH")["sp500_trend"]["above_5m_vwap"] is None
    # the feed says not delayed, but the last 5m bar (17:05-17:10) ended 35 min before 17:45: still marked delayed
    lagging = market_pulse.build(None, _mtf(delayed=False), as_of_utc=RTH, session="RTH")["sp500_trend"]
    assert lagging["bar_lag_min"] == 35.0 and lagging["bars_delayed"] is True
    fresh = market_pulse.build(None, _mtf(delayed=False), as_of_utc=dt.datetime(2026, 12, 11, 17, 15, tzinfo=UTC), session="RTH")
    assert fresh["sp500_trend"]["bar_lag_min"] == 5.0 and fresh["sp500_trend"]["bars_delayed"] is False


def test_release_rule_no_nasdaq_100_inputs():
    snap = _snap(QQQ="2.0", TQQQ="6.0", SQQQ="-6.0")
    p = market_pulse.build(snap, _mtf(), as_of_utc=RTH, session="RTH")
    text = str(p)
    assert "QQQ" not in text and "TQQQ" not in text and "SQQQ" not in text
    assert not set(market_pulse.INDEXES + market_pulse.SECTORS + (market_pulse.TREND_PROXY,)) & {"QQQ", "TQQQ", "SQQQ"}


def _bars(n: int = 80) -> list[Bar]:
    out: list[Bar] = []
    d = dt.date(2026, 8, 3)
    while len(out) < n:
        if d.weekday() < 5:
            out.append(Bar(d, Decimal("50"), Decimal("51"), Decimal("49"), Decimal("50"), Decimal("100000")))
        d += dt.timedelta(days=1)
    return out


def _preload(tmp_path, *, save_snapshot: bool = True) -> dict:
    cfg = settings.load()
    with store_mod.DeskStore(tmp_path / "p.db") as st:
        if save_snapshot:
            st.save_macro_snapshot({**_snap(), "source": "test"})
        md = MarketDataService(store=st, daily_bars_override={e.symbol: _bars() for e in cfg["etfs"]})
        return agent._build_preloaded_context(
            event={"event_id": "ev_m", "event_type": "NEWS", "symbols": ["SOXL"], "received_utc": RTH.isoformat(), "payload": {}},
            as_of_utc=RTH,
            holdings_for_model={"source": "ibkr_paper", "values": {"NetLiquidation": "100000"}, "positions": []},
            market_data=md,
            store=st,
            cfg=cfg,
            is_replay=True,
        )


def test_preload_puts_market_pulse_first(tmp_path):
    pre = _preload(tmp_path)
    assert next(iter(pre)) == "market_pulse"
    mp = pre["market_pulse"]
    assert mp["available"] is True and mp["index_chg_pct"]["SPY"] == "0.81" and "sp500_trend" in mp
    assert mp["risk_label"] in ("RISK_ON", "RISK_OFF", "MIXED", "UNKNOWN")
    assert "QQQ" not in str(mp)


def test_preload_survives_a_pulse_failure(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("bad snapshot")

    monkeypatch.setattr(market_pulse, "build", boom)
    pre = _preload(tmp_path)
    assert pre["market_pulse"] == {"available": False, "risk_label": "UNKNOWN"} and "holdings" in pre
    assert _preload(tmp_path / "none", save_snapshot=False)["market_pulse"]["risk_label"] == "UNKNOWN"


def test_prompt_v33_reads_the_market_first():
    assert agent.PROMPT_VERSION >= "desk-agent-v3.3"
    p = agent.event_system_prompt(max_pct=10, max_steps=6, execution="PAPER_SUBMIT", timeout_s=300)
    assert "MARKET FIRST: read Preloaded market_pulse before any single fund" in p
    assert "must name why it goes against the market" in p
    assert p.index("MARKET FIRST") < p.index("HELD POSITIONS")
