"""Offline unit tests for advanced daily K-line & multi-timeframe setups (VWAP, ORB 30m, Squeeze, Inside/Spring, RSI Div)."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from zoneinfo import ZoneInfo

from event_desk import api, kline, mtf, settings, worker
from event_desk import store as store_mod
from event_desk.data import Bar
from event_desk.market_data import IntradayBarsResult, MarketDataService

D = Decimal
NY = ZoneInfo("America/New_York")
UTC = dt.timezone.utc


def _weekdays(start: dt.date, count: int) -> list[dt.date]:
    days: list[dt.date] = []
    cur = start
    while len(days) < count:
        if cur.weekday() < 5:
            days.append(cur)
        cur += dt.timedelta(days=1)
    return days


def _intraday_bars_from_closes(
    start_ny: dt.datetime,
    step_minutes: int,
    closes: list[float],
    *,
    volumes: list[float] | None = None,
    highs: list[float] | None = None,
    lows: list[float] | None = None,
    opens: list[float] | None = None,
) -> list[dict]:
    out: list[dict] = []
    for i, c in enumerate(closes):
        t_utc = (start_ny + dt.timedelta(minutes=step_minutes * i)).astimezone(UTC).isoformat(timespec="seconds")
        o = opens[i] if opens else (closes[i - 1] if i > 0 else c - 0.05)
        h = highs[i] if highs else max(o, c) + 0.15
        lo = lows[i] if lows else min(o, c) - 0.15
        v = volumes[i] if volumes else 10000.0
        out.append(
            {
                "bar_utc": t_utc,
                "open": f"{o:.2f}",
                "high": f"{h:.2f}",
                "low": f"{lo:.2f}",
                "close": f"{c:.2f}",
                "volume": str(int(v)),
            }
        )
    return out


def test_kline_vol_squeeze_breakout():
    dates = _weekdays(dt.date(2026, 7, 1), 65)
    bars: list[Bar] = []
    # First 40 bars with wide volatility (~2.0 ATR), then 23 tightly coiled bars (stdev tiny vs prior ATR) -> squeeze on!
    for i, d in enumerate(dates[:-2]):
        if i < 40:
            c = D("100.00") + (D("1.50") if i % 2 == 0 else D("-1.50"))
            bars.append(Bar(d, c - D("0.50"), c + D("1.50"), c - D("1.50"), c, D("100000")))
        else:
            c = D("100.00") + (D("0.10") if i % 2 == 0 else D("-0.10"))
            bars.append(Bar(d, D("100.00"), D("102.00"), D("98.00"), c, D("100000")))
    # Prior bar still tight inside squeeze; final bar breaks upper BB strongly on >=1.5x volume.
    bars.append(Bar(dates[-2], D("100.00"), D("101.80"), D("98.20"), D("100.10"), D("100000")))
    pre = kline.analyze(bars)
    assert pre is not None and pre["features"]["squeeze_on"] is True

    bars.append(Bar(dates[-1], D("100.20"), D("105.00"), D("100.10"), D("104.50"), D("250000")))
    res = kline.analyze(bars)
    assert res is not None
    codes = {a["code"] for a in res["alerts"]}
    assert "VOL_SQUEEZE_BREAKOUT" in codes
    # PIT invariant check
    assert kline.analyze(bars[:-1]) == pre


def test_kline_inside_bar_breakout_and_spring_reclaim():
    dates = _weekdays(dt.date(2026, 7, 1), 65)
    # 1. Inside bar breakout
    bars_ib = [
        Bar(d, D("50.00"), D("51.00"), D("49.00"), D("50.00"), D("100000"))
        for d in dates[:-3]
    ]
    bars_ib.append(Bar(dates[-3], D("49.50"), D("52.00"), D("49.00"), D("51.50"), D("100000")))  # mother bar
    bars_ib.append(Bar(dates[-2], D("50.80"), D("51.50"), D("50.00"), D("50.90"), D("100000")))  # inside bar
    bars_ib.append(Bar(dates[-1], D("51.00"), D("53.00"), D("50.90"), D("52.60"), D("160000")))  # breakout
    res_ib = kline.analyze(bars_ib)
    assert res_ib is not None
    assert "INSIDE_BAR_BREAKOUT" in {a["code"] for a in res_ib["alerts"]}

    # 2. Spring reclaim below 20D low (49.00) closing strong near high
    bars_sp = list(bars_ib[:-3])
    bars_sp.append(Bar(dates[-3], D("50.00"), D("51.00"), D("49.20"), D("50.00"), D("100000")))
    bars_sp.append(Bar(dates[-2], D("50.00"), D("50.50"), D("49.10"), D("49.50"), D("100000")))
    bars_sp.append(Bar(dates[-1], D("49.20"), D("50.60"), D("48.20"), D("50.40"), D("130000")))
    res_sp = kline.analyze(bars_sp)
    assert res_sp is not None
    assert "SPRING_RECLAIM" in {a["code"] for a in res_sp["alerts"]}


def test_kline_rsi_bull_and_bear_divergence():
    dates = _weekdays(dt.date(2026, 7, 1), 65)
    # Build sharp drop into bar -10 (swing low with low RSI), bounce, then soft retest holding higher RSI + green candle.
    bars: list[Bar] = []
    px = D("100.00")
    for i, d in enumerate(dates):
        if i < 45:
            p = px
            bars.append(Bar(d, p, p + D("0.80"), p - D("0.80"), p, D("100000")))
        elif i < 55:
            # Drop down hard to create low RSI <= 38 around i=54 (index -11)
            px -= D("2.50")
            bars.append(Bar(d, px + D("1.00"), px + D("1.20"), px - D("0.50"), px, D("120000")))
        elif i < 61:
            # Relief bounce to raise RSI
            px += D("1.60")
            bars.append(Bar(d, px - D("0.50"), px + D("0.50"), px - D("0.80"), px, D("100000")))
        elif i < 64:
            # Controlled drift back toward prior low without extreme momentum loss
            px -= D("2.80")
            bars.append(Bar(d, px + D("0.20"), px + D("0.40"), px - D("0.20"), px, D("90000")))
        else:
            # Reclaim near swing low (piv_lo_px) with higher RSI than swing low
            piv_low = min(b.lo for b in bars[-20:-4])
            bars.append(Bar(d, piv_low + D("0.20"), piv_low + D("2.20"), piv_low - D("0.10"), piv_low + D("1.80"), D("130000")))

    res_bull = kline.analyze(bars)
    assert res_bull is not None
    assert "RSI_BULL_DIVERGENCE" in {a["code"] for a in res_bull["alerts"]}

    # Bearish divergence: sharp rally into swing high (RSI >= 62), small pullback, gentle retest + red close
    bars_bear: list[Bar] = []
    px = D("100.00")
    for i, d in enumerate(dates):
        if i < 45:
            bars_bear.append(Bar(d, px, px + D("0.80"), px - D("0.80"), px, D("100000")))
        elif i < 55:
            px += D("2.80")
            bars_bear.append(Bar(d, px - D("1.00"), px + D("0.50"), px - D("1.20"), px, D("120000")))
        elif i < 61:
            px -= D("1.70")
            bars_bear.append(Bar(d, px + D("0.50"), px + D("0.80"), px - D("0.50"), px, D("100000")))
        elif i < 64:
            px += D("2.80")
            bars_bear.append(Bar(d, px - D("0.20"), px + D("0.20"), px - D("0.40"), px, D("90000")))
        else:
            piv_hi = max(b.h for b in bars_bear[-20:-4])
            bars_bear.append(Bar(d, piv_hi - D("0.20"), piv_hi + D("0.10"), piv_hi - D("2.00"), piv_hi - D("1.60"), D("130000")))

    res_bear = kline.analyze(bars_bear)
    assert res_bear is not None
    assert "RSI_BEAR_DIVERGENCE" in {a["code"] for a in res_bear["alerts"]}


def test_mtf_vwap_confluence_and_chart_vwap_overlay(tmp_path):
    cfg = settings.load()
    as_of = dt.datetime(2026, 12, 8, 16, 0, tzinfo=UTC)  # 11:00 ET
    d_dates = _weekdays(dt.date(2026, 8, 1), 70)
    daily_up = [
        Bar(d, D("30") + D(i) * D("0.2"), D("31") + D(i) * D("0.2"), D("29.5") + D(i) * D("0.2"), D("30.3") + D(i) * D("0.2"), D("100000"))
        for i, d in enumerate(d_dates)
    ]
    h1_up = _intraday_bars_from_closes(
        dt.datetime(2026, 12, 3, 9, 30, tzinfo=NY),
        60,
        [40.0 + i * 0.25 for i in range(30)],
    )

    # Today 09:30 ET resets VWAP (~51.45) well above SMA20 (~50.90); last bar tests VWAP (low=51.30) without hitting SMA20*1.0045 (51.13).
    closes_5m = [50.20 + i * 0.03 for i in range(15)] + [51.35, 51.45, 51.55, 51.65, 51.55, 51.45, 51.42, 51.40, 51.38, 51.58]
    vols_5m = [10000.0] * 15 + [20000.0] * 9 + [22000.0]
    opens_5m = [closes_5m[i - 1] if i > 0 else 50.20 for i in range(24)] + [51.35]
    lows_5m = [c - 0.05 for c in closes_5m[:-1]] + [51.30]
    highs_5m = [c + 0.10 for c in closes_5m[:-1]] + [51.68]
    m5_bars = _intraday_bars_from_closes(
        dt.datetime(2026, 12, 8, 9, 30, tzinfo=NY) - dt.timedelta(minutes=5 * 15),
        5,
        closes_5m,
        volumes=vols_5m,
        opens=opens_5m,
        lows=lows_5m,
        highs=highs_5m,
    )
    res = mtf.analyze_mtf("SOXL", daily_up, h1_up, m5_bars, cfg=cfg, as_of_utc=as_of)
    assert res["setup_code"] == "MTF_VWAP_CONFLUENCE"
    assert res["alignment"] == "VWAP_CONFLUENCE"
    assert "MTF_VWAP_CONFLUENCE" in res["active_setups"]
    assert res["timeframes"]["5m"]["vwap"] is not None

    # Chart API returns vwap series on 5m bars
    store = store_mod.DeskStore(tmp_path / "chart.db")
    md = MarketDataService(
        store=store,
        daily_bars_override={"SOXL": daily_up},
        timeframe_fetcher=lambda sym, tf: IntradayBarsResult(
            sym,
            tf,
            True,
            False,
            "ibkr_paper",
            "America/New_York",
            as_of.isoformat(timespec="seconds"),
            "",
            h1_up if tf == "1h" else m5_bars,
        ),
    )
    code, payload = api.handle_request(
        method="GET",
        path="/api/desk/chart",
        query={"symbol": ["SOXL"], "timeframe": ["5m"], "limit": ["20"]},
        body=None,
        store=store,
        cfg=cfg,
        market_data=md,
        clock=lambda: as_of,
    )
    assert code == 200
    assert payload["bars"][-1]["vwap"] is not None
    assert payload["mtf"]["setup_code"] == "MTF_VWAP_CONFLUENCE"
    store.close()


def test_mtf_orb_30m_breakout_and_worker_scanner(tmp_path):
    cfg = settings.load()
    # 2026-12-08 10:15 ET = 15:15 UTC (RTH)
    now_utc = dt.datetime(2026, 12, 8, 15, 15, tzinfo=UTC)
    d_dates = _weekdays(dt.date(2026, 8, 1), 70)
    daily_up = [
        Bar(d, D("30") + D(i) * D("0.2"), D("31") + D(i) * D("0.2"), D("29.5") + D(i) * D("0.2"), D("30.3") + D(i) * D("0.2"), D("100000"))
        for i, d in enumerate(d_dates)
    ]
    h1_up = _intraday_bars_from_closes(
        dt.datetime(2026, 12, 3, 9, 30, tzinfo=NY),
        60,
        [40.0 + i * 0.25 for i in range(30)],
    )

    # 09:30 opens near 49.85 anchoring VWAP ~50.17, rallies into ORH=50.60, then 10:15 breaks out cleanly (above VWAP*1.0045=50.40).
    start_ny = dt.datetime(2026, 12, 8, 8, 40, tzinfo=NY)
    closes = [49.80] * 10 + [49.85, 49.90, 49.95, 50.05, 50.25, 50.50, 50.52, 50.55, 50.58, 50.75]
    highs = [49.95] * 10 + [50.00, 50.05, 50.15, 50.25, 50.45, 50.60, 50.58, 50.58, 50.59, 50.88]
    lows = [49.65] * 10 + [49.70, 49.80, 49.85, 49.95, 50.15, 50.40, 50.45, 50.48, 50.50, 50.55]
    opens = [49.78] * 19 + [50.56]
    vols = [10000.0] * 10 + [80000.0, 10000.0, 10000.0, 10000.0, 10000.0, 10000.0, 10000.0, 10000.0, 10000.0, 30000.0]
    m5_orb = _intraday_bars_from_closes(start_ny, 5, closes, volumes=vols, highs=highs, lows=lows, opens=opens)

    res = mtf.analyze_mtf("UPRO", daily_up, h1_up, m5_orb, cfg=cfg, as_of_utc=now_utc)
    assert res["setup_code"] == "ORB_30M_BREAKOUT"
    assert res["alignment"] == "ORB_BREAKOUT"
    assert res["timeframes"]["5m"]["orb_30m"]["breakout"] is True
    assert res["timeframes"]["5m"]["orb_30m"]["orh"] == "50.60"

    store = store_mod.DeskStore(tmp_path / "orb.db")
    md = MarketDataService(
        store=store,
        daily_bars_override={"UPRO": daily_up},
        timeframe_fetcher=lambda sym, tf: IntradayBarsResult(
            sym,
            tf,
            True,
            False,
            "ibkr_paper",
            "America/New_York",
            now_utc.isoformat(timespec="seconds"),
            "",
            h1_up if tf == "1h" else m5_orb,
        ),
    )
    w = worker.DeskWorker(
        cfg=cfg,
        store=store,
        market_data=md,
        executor=None,
        llm_caller=lambda _s, _u: {"text": "{}"},
        clock=lambda: now_utc,
    )
    scan = w.scan_mtf_setups_once(symbols=["UPRO"], only_rth=True)
    assert len(scan["events_created"]) == 1
    ev = store.get_event(scan["events_created"][0])
    assert ev is not None and ev["payload"]["setup_code"] == "ORB_30M_BREAKOUT"

    # The next open, before today's first 5m bar has arrived: the same bars are yesterday's and trigger nothing.
    w.clock = lambda: now_utc + dt.timedelta(hours=23, minutes=20)  # 2026-12-09 09:35 ET
    res = w.scan_mtf_setups_once(symbols=["UPRO"], only_rth=True)
    assert (res["events_created"], res["no_bar_today"]) == ([], 1)
    store.close()


def test_mtf_squeeze_breakout_and_intraday_rsi_divergence():
    cfg = settings.load()
    as_of = dt.datetime(2026, 12, 8, 16, 0, tzinfo=UTC)
    d_dates = _weekdays(dt.date(2026, 8, 1), 70)
    daily_up = [
        Bar(d, D("30") + D(i) * D("0.2"), D("31") + D(i) * D("0.2"), D("29.5") + D(i) * D("0.2"), D("30.3") + D(i) * D("0.2"), D("100000"))
        for i, d in enumerate(d_dates)
    ]

    # 1. 1H squeeze breakout + neutral/choppy 5m (not pullback/orb/vwap) -> MTF_VOL_SQUEEZE_BREAKOUT
    h1_sq_closes = [40.0 + (0.6 if i % 2 == 0 else -0.6) for i in range(15)] + [40.0] * 14 + [41.2]
    h1_sq_highs = [c + (0.8 if i < 29 else 0.2) for i, c in enumerate(h1_sq_closes)]
    h1_sq_lows = [c - (0.8 if i < 29 else 0.1) for i, c in enumerate(h1_sq_closes)]
    h1_sq_opens = [40.0] * 29 + [40.1]
    h1_sq_vols = [10000.0] * 29 + [22000.0]
    h1_sq = _intraday_bars_from_closes(
        dt.datetime(2026, 12, 3, 9, 30, tzinfo=NY),
        60,
        h1_sq_closes,
        volumes=h1_sq_vols,
        highs=h1_sq_highs,
        lows=h1_sq_lows,
        opens=h1_sq_opens,
    )
    m5_steady = _intraday_bars_from_closes(
        dt.datetime(2026, 12, 8, 10, 0, tzinfo=NY),
        5,
        [40.50 + 0.03 * i for i in range(25)],
        lows=[40.48 + 0.03 * i for i in range(25)],
        highs=[40.55 + 0.03 * i for i in range(25)],
    )
    res_sq = mtf.analyze_mtf("SOXL", daily_up, h1_sq, m5_steady, cfg=cfg, as_of_utc=as_of)
    assert res_sq["setup_code"] == "MTF_VOL_SQUEEZE_BREAKOUT"
    assert res_sq["alignment"] == "SQUEEZE_BREAKOUT"

    # 2. 1H RSI bullish divergence + 5m green reclaim candle -> MTF_RSI_BULL_DIV
    h1_div_closes = [50.0] * 10 + [50.0 - 1.5 * i for i in range(1, 9)] + [38.0 + 1.1 * i for i in range(1, 6)] + [41.0, 39.2, 37.8]
    # Force pivot low in swing window and retest near it at higher RSI
    h1_div_highs = [c + 0.4 for c in h1_div_closes]
    h1_div_lows = [c - 0.3 for c in h1_div_closes]
    h1_div = _intraday_bars_from_closes(
        dt.datetime(2026, 12, 3, 9, 30, tzinfo=NY),
        60,
        h1_div_closes,
        highs=h1_div_highs,
        lows=h1_div_lows,
    )
    m5_reclaim = _intraday_bars_from_closes(
        dt.datetime(2026, 12, 8, 10, 0, tzinfo=NY),
        5,
        [37.8 - 0.02 * i for i in range(24)] + [38.10],
        opens=[37.8 - 0.02 * i for i in range(24)] + [37.45],
        lows=[37.7 - 0.02 * i for i in range(24)] + [37.30],
    )
    res_div = mtf.analyze_mtf("SOXL", daily_up, h1_div, m5_reclaim, cfg=cfg, as_of_utc=as_of)
    assert res_div["timeframes"]["1h"]["rsi_divergence"] == "BULL_DIV"
    assert res_div["setup_code"] == "MTF_RSI_BULL_DIV"
    assert res_div["alignment"] == "RSI_DIVERGENCE"
