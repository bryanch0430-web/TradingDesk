"""Point-in-time US macroeconomic and earnings calendar for leveraged ETFs.

Tracks upcoming market-moving scheduled releases (FOMC, CPI, NFP, PCE, weekly EIA Crude Oil Inventories)
plus optional Finnhub earnings dates when FINNHUB_API_KEY is configured and replay mode is off.
"""

from __future__ import annotations

import datetime as dt
import json
import threading
import time
import urllib.request

from event_desk import settings

FINNHUB_EARNINGS_URL = "https://finnhub.io/api/v1/calendar/earnings"
_EARNINGS_LOCK = threading.RLock()
_EARNINGS_CACHE: dict[tuple, tuple[float, list[dict]]] = {}
_EARNINGS_TTL_SECONDS = 1800

# Official US economic release timestamps (UTC) for 2026-12 through 2027.
SCHEDULED_MACRO_EVENTS: list[dict] = [
    {"event": "FOMC Rate Decision", "time_utc": "2026-12-09T19:00:00+00:00", "impact": "HIGH", "affects": ["SPY", "TLT", "GLD", "SLV", "IWM"]},
    {"event": "US CPI", "time_utc": "2026-12-10T13:30:00+00:00", "impact": "HIGH", "affects": ["SPY", "TLT", "GLD", "SLV", "XLF"]},
    {"event": "US Core PCE", "time_utc": "2026-12-23T15:00:00+00:00", "impact": "HIGH", "affects": ["SPY", "TLT", "GLD"]},
    {"event": "US Nonfarm Payrolls", "time_utc": "2027-01-08T13:30:00+00:00", "impact": "HIGH", "affects": ["SPY", "IWM", "GLD", "SLV"]},
    {"event": "US CPI", "time_utc": "2027-01-13T13:30:00+00:00", "impact": "HIGH", "affects": ["SPY", "TLT", "GLD", "SLV"]},
    {"event": "FOMC Rate Decision", "time_utc": "2027-01-27T19:00:00+00:00", "impact": "HIGH", "affects": ["SPY", "TLT", "GLD", "SLV", "IWM"]},
    {"event": "US Nonfarm Payrolls", "time_utc": "2027-02-05T13:30:00+00:00", "impact": "HIGH", "affects": ["SPY", "IWM", "TLT", "GLD"]},
    {"event": "US CPI", "time_utc": "2027-02-10T13:30:00+00:00", "impact": "HIGH", "affects": ["SPY", "TLT", "GLD", "SLV"]},
    {"event": "US Nonfarm Payrolls", "time_utc": "2027-03-05T13:30:00+00:00", "impact": "HIGH", "affects": ["SPY", "IWM", "TLT", "GLD"]},
    {"event": "US CPI", "time_utc": "2027-03-10T12:30:00+00:00", "impact": "HIGH", "affects": ["SPY", "TLT", "GLD", "SLV"]},
    {"event": "FOMC Rate Decision", "time_utc": "2027-03-17T18:00:00+00:00", "impact": "HIGH", "affects": ["SPY", "TLT", "GLD", "SLV", "IWM"]},
    {"event": "US Nonfarm Payrolls", "time_utc": "2027-04-02T12:30:00+00:00", "impact": "HIGH", "affects": ["SPY", "IWM", "TLT", "GLD"]},
    {"event": "US CPI", "time_utc": "2027-04-13T12:30:00+00:00", "impact": "HIGH", "affects": ["SPY", "TLT", "GLD", "SLV"]},
    {"event": "FOMC Rate Decision", "time_utc": "2027-04-28T18:00:00+00:00", "impact": "HIGH", "affects": ["SPY", "TLT", "GLD", "SLV", "IWM"]},
    {"event": "FOMC Rate Decision", "time_utc": "2027-06-16T18:00:00+00:00", "impact": "HIGH", "affects": ["SPY", "TLT", "GLD", "SLV", "IWM"]},
    {"event": "FOMC Rate Decision", "time_utc": "2027-07-28T18:00:00+00:00", "impact": "HIGH", "affects": ["SPY", "TLT", "GLD", "SLV", "IWM"]},
    {"event": "FOMC Rate Decision", "time_utc": "2027-09-22T18:00:00+00:00", "impact": "HIGH", "affects": ["SPY", "TLT", "GLD", "SLV", "IWM"]},
    {"event": "FOMC Rate Decision", "time_utc": "2027-11-03T18:00:00+00:00", "impact": "HIGH", "affects": ["SPY", "TLT", "GLD", "SLV", "IWM"]},
    {"event": "FOMC Rate Decision", "time_utc": "2027-12-15T19:00:00+00:00", "impact": "HIGH", "affects": ["SPY", "TLT", "GLD", "SLV", "IWM"]},
]


def _weekly_eia_events(start_utc: dt.datetime, end_utc: dt.datetime) -> list[dict]:
    """Generate weekly EIA Petroleum Status Report (Wednesday 10:30 AM ET) inside window."""
    out: list[dict] = []
    cur_d = start_utc.astimezone(settings.NY).date() - dt.timedelta(days=1)
    end_d = end_utc.astimezone(settings.NY).date() + dt.timedelta(days=1)
    while cur_d <= end_d:
        if cur_d.weekday() == 2:  # Wednesday
            ny_dt = dt.datetime.combine(cur_d, dt.time(10, 30), tzinfo=settings.NY)
            utc_dt = ny_dt.astimezone(dt.timezone.utc)
            if start_utc <= utc_dt <= end_utc:
                out.append(
                    {
                        "event": "EIA Crude Oil Inventories",
                        "time_utc": utc_dt.isoformat(timespec="seconds"),
                        "impact": "MEDIUM",
                        "affects": ["XLE", "ERX", "ERY", "CL=F"],
                        "source": "weekly_schedule",
                    }
                )
        cur_d += dt.timedelta(days=1)
    return out


def fetch_finnhub_earnings(
    as_of_utc: dt.datetime,
    horizon_days: int = 3,
    symbols: list[str] | None = None,
    *,
    api_key: str | None = None,
    opener=urllib.request.urlopen,
) -> list[dict]:
    """Fetch upcoming major earnings dates from Finnhub when FINNHUB_API_KEY is set."""
    key = (api_key if api_key is not None else settings.finnhub_key()).strip()
    if not key:
        return []
    ny_from = as_of_utc.astimezone(settings.NY).date()
    ny_to = ny_from + dt.timedelta(days=max(1, int(horizon_days)))
    watch = {s.upper() for s in (symbols or ["NVDA", "AMD", "AVGO", "AAPL", "MSFT", "AMZN", "META", "GOOGL", "TSLA", "JPM", "XOM"])}
    use_cache = opener is urllib.request.urlopen
    cache_key = (ny_from.isoformat(), ny_to.isoformat(), tuple(sorted(watch)))
    now_mono = time.monotonic()
    if use_cache:
        with _EARNINGS_LOCK:
            if cache_key in _EARNINGS_CACHE:
                cached_at, cached_rows = _EARNINGS_CACHE[cache_key]
                if (now_mono - cached_at) < _EARNINGS_TTL_SECONDS:
                    return [dict(ev) for ev in cached_rows if settings.parse_utc(ev["time_utc"]) >= as_of_utc]

    url = f"{FINNHUB_EARNINGS_URL}?from={ny_from.isoformat()}&to={ny_to.isoformat()}"
    try:
        req = urllib.request.Request(url, headers={"X-Finnhub-Token": key, "User-Agent": "DeskCalendar/1.0"})
        with opener(req, timeout=10) as r:
            body = json.loads(r.read(500_000).decode("utf-8"))
    except Exception:
        return []
    all_rows: list[dict] = []
    for row in body.get("earningsCalendar") or []:
        sym = str(row.get("symbol") or "").upper()
        if sym not in watch:
            continue
        d_str = str(row.get("date") or "")
        if not d_str:
            continue
        hr = str(row.get("hour") or "").lower()
        t_et = dt.time(8, 0) if hr == "bmo" else dt.time(16, 15)
        try:
            ev_utc = dt.datetime.combine(dt.date.fromisoformat(d_str), t_et, tzinfo=settings.NY).astimezone(dt.timezone.utc)
        except ValueError:
            continue
        all_rows.append(
            {
                "event": f"Earnings: {sym} ({hr.upper() or 'TBD'})",
                "time_utc": ev_utc.isoformat(timespec="seconds"),
                "impact": "MEDIUM",
                "affects": [sym],
                "source": "finnhub_earnings",
            }
        )
    if use_cache:
        with _EARNINGS_LOCK:
            _EARNINGS_CACHE[cache_key] = (now_mono, all_rows)
            while len(_EARNINGS_CACHE) > 16:
                _EARNINGS_CACHE.pop(next(iter(_EARNINGS_CACHE)), None)
    return [dict(ev) for ev in all_rows if settings.parse_utc(ev["time_utc"]) >= as_of_utc]


def upcoming_events(
    as_of_utc: dt.datetime,
    *,
    horizon_hours: int | None = None,
    high_impact_warning_hours: int | None = None,
    cfg: dict | None = None,
    extra_events: list[dict] | None = None,
) -> dict:
    """Return scheduled macro/earnings events inside [as_of_utc, as_of_utc + horizon_hours]."""
    ccfg = (cfg or {}).get("calendar", {})
    if not ccfg.get("enabled", True):
        return {
            "as_of_utc": as_of_utc.isoformat(timespec="seconds"),
            "horizon_hours": 0,
            "high_impact_imminent": False,
            "gap_risk_scope": "NONE",
            "warning_zh": "總經日曆已停用。",
            "events": [],
        }
    hor_h = int(horizon_hours if horizon_hours is not None else ccfg.get("horizon_hours", 72))
    warn_h = int(high_impact_warning_hours if high_impact_warning_hours is not None else ccfg.get("high_impact_warning_hours", 24))
    end_utc = as_of_utc + dt.timedelta(hours=max(1, hor_h))

    candidates = [
        {**e, "source": "macro_schedule"} for e in SCHEDULED_MACRO_EVENTS
    ] + _weekly_eia_events(as_of_utc, end_utc)
    if extra_events:
        candidates.extend(extra_events)

    matched: list[dict] = []
    for ev in candidates:
        ev_utc = settings.parse_utc(ev["time_utc"])
        if not (as_of_utc <= ev_utc <= end_utc):
            continue
        hrs = round((ev_utc - as_of_utc).total_seconds() / 3600.0, 1)
        matched.append(
            {
                "event": ev["event"],
                "time_utc": ev_utc.isoformat(timespec="seconds"),
                "time_taipei": settings.taipei(ev_utc),
                "hours_until": hrs,
                "impact": ev.get("impact", "MEDIUM"),
                "affects": ev.get("affects", []),
                "source": ev.get("source", "macro_schedule"),
            }
        )
    matched.sort(key=lambda x: x["hours_until"])

    imminent_high = [e for e in matched if e["impact"] == "HIGH" and e["hours_until"] <= warn_h]
    gap_risk_scope = "NONE"
    if imminent_high:
        first = imminent_high[0]
        as_of_ny = as_of_utc.astimezone(settings.NY)
        first_ny = settings.parse_utc(first["time_utc"]).astimezone(settings.NY)
        in_rth_now = as_of_ny.weekday() < 5 and dt.time(9, 30) <= as_of_ny.time() < dt.time(16, 0)
        after_today_rth = first_ny.date() > as_of_ny.date() or first_ny.time() >= dt.time(16, 0)
        if in_rth_now and after_today_rth and float(first["hours_until"]) > 4.0:
            gap_risk_scope = "OVERNIGHT_HOLD_ONLY"
            warning_zh = (
                f"未來 {first['hours_until']} 小時內有高衝擊事件「{first['event']}」（台北 {first['time_taipei']}，盤後/隔日），"
                "隔夜留倉慎防 3x ETF 跳空風險（當日盤中短線順勢交易不受隔夜跳空影響）。"
            )
        else:
            gap_risk_scope = "IMMEDIATE_INTRADAY"
            warning_zh = (
                f"未來 {first['hours_until']} 小時內有高衝擊事件「{first['event']}」"
                f"（台北 {first['time_taipei']}），慎防 3x ETF 跳空風險。"
            )
    elif matched:
        first = matched[0]
        warning_zh = f"未來 {hor_h} 小時最近事件：{first['event']}（{first['hours_until']} 小時後）。"
    else:
        warning_zh = f"未來 {hor_h} 小時無高衝擊排程總經事件。"

    return {
        "as_of_utc": as_of_utc.astimezone(dt.timezone.utc).isoformat(timespec="seconds"),
        "horizon_hours": hor_h,
        "high_impact_imminent": bool(imminent_high),
        "gap_risk_scope": gap_risk_scope,
        "warning_zh": warning_zh,
        "events": matched,
    }
