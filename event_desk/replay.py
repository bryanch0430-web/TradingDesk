"""Point-in-time historical replay engine.

Guarantees:
1. Never leaks future daily bars, future intraday bars, future news, or future decisions to the AI agent.
2. Never constructs or invokes PaperExecutor or any external broker connection.
3. Marks every event, research run, and risk check with is_replay=True.
"""

from __future__ import annotations

import datetime as dt

from event_desk import agent, calendar, data, kline, risk, settings, taxonomy
from event_desk import store as store_mod
from event_desk.market_data import MarketDataService


class _ReplayClock:
    def __init__(self, t: dt.datetime):
        self.now = t

    def __call__(self) -> dt.datetime:
        return self.now


def run_replay(
    *,
    store: store_mod.DeskStore,
    cfg: dict,
    start_date: dt.date,
    end_date: dt.date,
    news_fixtures: list[dict] | None = None,
    daily_bars_by_symbol: dict[str, list[data.Bar]] | None = None,
    llm_caller=None,
    holdings_fixture: dict | None = None,
) -> dict:
    """Replay news & daily K-line events chronologically with strict point-in-time isolation."""
    if llm_caller is None:
        raise ValueError("llm_caller is required for replay")

    clock = _ReplayClock(dt.datetime.combine(start_date, dt.time(0, 0), tzinfo=dt.timezone.utc))
    market_data = MarketDataService(
        store=store,
        quote_fetcher=None,
        intraday_fetcher=None,
        daily_bars_override=daily_bars_by_symbol,
    )
    snap = holdings_fixture or {
        "source": "replay",
        "account": "REPLAY",
        "port": 0,
        "readonly_only": True,
        "connection_status": "REPLAY",
        "values": {"NetLiquidation": "100000", "TotalCashValue": "100000", "AvailableFunds": "100000"},
        "positions": [],
        "open_orders": [],
    }

    # Build chronological event timeline within [start_date, end_date]
    timeline: list[tuple[dt.datetime, str, dict]] = []
    for raw in news_fixtures or []:
        ts_raw = raw.get("received_utc") or raw.get("published_utc")
        if not ts_raw:
            continue
        ts = settings.parse_utc(ts_raw)
        if start_date <= ts.astimezone(settings.NY).date() <= end_date:
            timeline.append((ts, "NEWS", dict(raw)))

    # Post-close K-line alerts per trading day in range
    cur_d = start_date
    while cur_d <= end_date:
        if calendar.is_trading_day(cur_d):
            _, close_utc = calendar.session_bounds_utc(cur_d)
            for e in cfg.get("etfs") or []:
                bars = market_data.get_daily_bars(e.symbol, as_of_date=cur_d)
                if not bars or bars[-1].d != cur_d:
                    continue
                a = kline.analyze(bars)
                if a and a["alerts"]:
                    timeline.append(
                        (
                            close_utc + dt.timedelta(minutes=5),
                            "KLINE_ALERT",
                            {"symbol": e.symbol, "bar_date": cur_d.isoformat(), "analysis": a},
                        )
                    )
        cur_d += dt.timedelta(days=1)

    timeline.sort(key=lambda x: x[0])

    replayed_ids: list[str] = []
    for ts, kind, payload in timeline:
        clock.now = ts
        sess = calendar.session_info(ts)["session"]
        ev_id: str | None = None
        if kind == "NEWS":
            item = dict(payload)
            item["received_utc"] = ts.isoformat(timespec="seconds")
            item["transport"] = item.get("transport") or "replay"
            if not item.get("id"):
                item["id"] = f"rep_{len(replayed_ids)}"
            mapped, reasons = taxonomy.match_news(item, cfg)
            _, ev_id = store.ingest_news_item(
                item=item,
                mapped_etfs=mapped,
                match_reasons=reasons,
                now_utc=ts,
                market_session=sess,
                replay_mode=True,
            )
        elif kind == "KLINE_ALERT":
            _, ev_id = store.ingest_kline_alert_event(
                symbol=payload["symbol"],
                bar_date=payload["bar_date"],
                alerts=payload["analysis"]["alerts"],
                features=payload["analysis"]["features"],
                now_utc=ts,
                market_session=sess,
                replay_mode=True,
            )

        if not ev_id:
            continue
        ev = store.get_event(ev_id)
        if ev is None or ev["status"] != "PENDING":
            continue
        store.mark_event_status(ev_id, "PROCESSING", ts)
        research = agent.run_research(
            event=ev,
            store=store,
            market_data=market_data,
            holdings_snapshot={**snap, "taken_utc": ts.isoformat(timespec="seconds")},
            cfg=cfg,
            caller=llm_caller,
            clock=clock,
            is_replay=True,
        )
        risk.evaluate_and_reserve(
            research_run=research,
            event=ev,
            proposals=research.get("decisions") or [],
            holdings_snapshot=snap,
            market_data=market_data,
            store=store,
            cfg=cfg,
            now_utc=ts,
            is_replay=True,
        )
        store.mark_event_status(ev_id, "DONE" if research["status"] == "OK" else "FAILED", ts)
        replayed_ids.append(research["research_id"])

    return {
        "replayed_count": len(replayed_ids),
        "research_ids": replayed_ids,
        "orders_sent_externally": 0,
    }
