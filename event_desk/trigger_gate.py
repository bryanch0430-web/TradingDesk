"""Trigger policy v5: which queued events start AI research at once and which wait for the next hourly review.

From the archived run (2026-12-07 to 12-22): NEWS started 1,376 of 1,856 runs and led to 2 BUY decisions, KLINE_ALERT 174
runs and 1 BUY; KLINE_WATCH 44 runs and 9 BUYs. But 8 of those 9 watches had been set during a NEWS run, so the news runs
worked as a market scan. The policy therefore moves the weak triggers into one SCHEDULED_REVIEW an hour, which reads them
together and may set watches; it does not just drop them.

At once: POSITION_EXIT, KLINE_WATCH, REVALIDATE_RTH, trend MTF setups, official news, pushed news, and anything that names
a held fund. Pure functions only: the worker owns the clock, the store and the holdings. The gate never touches an order.
"""

from __future__ import annotations

import datetime as dt
import logging
from collections import Counter
from collections.abc import Collection, Iterable, Mapping

from event_desk import calendar, release_guard, settings

logger = logging.getLogger(__name__)

ERROR_PREFIX = "gate:"  # events.error of a gated event; its status is EXPIRED_BACKLOG
GATED_TYPES = ("NEWS", "KLINE_ALERT", "MTF_SETUP")
EVENT_TYPE = "SCHEDULED_REVIEW"
TREND_SETUPS = frozenset({"MTF_PULLBACK_LONG", "MTF_VWAP_CONFLUENCE", "ORB_30M_BREAKOUT", "MTF_VOL_SQUEEZE_BREAKOUT"})
MIN_MINUTES_BEFORE_CUTOFF = 10  # a review this close to the end of BUYs could not act on what it finds
TEXT_CHARS = 160
MAX_SIGNAL_AGE = dt.timedelta(days=5)  # a candle alert or setup outlives a long weekend


def policy(cfg: Mapping) -> dict | None:
    """The [trigger_policy] section, or None when it is missing, off or has no usable review time. Without a review the
    gate is off too: events must never be held back for a review that will not come."""
    raw = cfg.get("trigger_policy")
    if not isinstance(raw, Mapping) or raw.get("enabled") is not True:
        return None
    try:
        times = sorted({dt.time.fromisoformat(str(t)) for t in raw["review_times_et"]})
        out = {
            "times": times,
            "late": dt.timedelta(minutes=float(raw.get("review_max_late_minutes", 20))),
            "digest_age": dt.timedelta(hours=float(raw.get("digest_max_age_hours", 18))),
            "digest_items": int(raw.get("digest_max_items", 30)),
        }
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        logger.error("[trigger_policy] is unusable, the trigger gate and the hourly review are off: %r", exc)
        return None
    if not times or any(t.tzinfo for t in times) or out["late"] <= dt.timedelta(0) or out["digest_age"] <= dt.timedelta(0) or out["digest_items"] < 1:
        logger.error("[trigger_policy] is unusable, the trigger gate and the hourly review are off")
        return None
    return out


def _symbols(event: Mapping) -> set[str]:
    return {str(s).upper() for s in event.get("symbols") or []}


def gate_reason(event: Mapping, held: Collection[str], official_sources: Collection[str]) -> str | None:
    """Why this event waits for the hourly review, or None = the AI reads it at once."""
    payload = event.get("payload") or {}
    if event.get("replay_mode") or payload.get("redo_of_event_id") or _symbols(event) & set(held):
        return None
    kind = event.get("event_type")
    if kind == "KLINE_ALERT":
        return "candle_alert"
    if kind == "MTF_SETUP":
        return None if payload.get("setup_code") in TREND_SETUPS else "counter_trend_setup"
    if kind == "NEWS":
        pushed = payload.get("transport") == "push"
        official = str(event.get("source") or "").strip().lower() in official_sources
        return None if pushed or official else "media_news"
    return None


def due_slot(pol: Mapping, now_utc: dt.datetime, cutoff_minutes: float) -> str | None:
    """'YYYY-MM-DD HH:MM' of the latest review time that is due now, or None. A time missed by more than
    review_max_late_minutes is skipped, not caught up; so is one too close to the end of new BUYs."""
    now_ny = now_utc.astimezone(settings.NY)
    day = now_ny.date()
    if not calendar.is_trading_day(day):
        return None
    opened, closes = calendar.session_bounds_utc(day)
    last = closes - dt.timedelta(minutes=cutoff_minutes + MIN_MINUTES_BEFORE_CUTOFF)
    if not opened <= now_utc <= last:
        return None
    due = [t for t in pol["times"] if dt.timedelta(0) <= now_ny - dt.datetime.combine(day, t, settings.NY) <= pol["late"]]
    return f"{day.isoformat()} {max(due):%H:%M}" if due else None


def digest(gated: Iterable[Mapping], now_utc: dt.datetime, max_items: int, news_max_age: dt.timedelta | None = None) -> dict:
    """The gated events in a short form: candle alerts and setups first, then headlines, each newest first. `gated` is newest
    first. Headlines received more than news_max_age ago are left out."""
    items, seen, counts = [], set(), Counter()
    for ev in sorted(gated, key=lambda e: e.get("event_type") == "NEWS"):
        if news_max_age is not None and ev.get("event_type") == "NEWS" and now_utc - settings.parse_utc(ev["received_utc"]) > news_max_age:
            continue
        payload = ev.get("payload") or {}
        text = str(payload.get("title") or ev.get("headline") or "")[:TEXT_CHARS]
        key = (ev.get("event_type"), text.casefold())
        symbols = release_guard.filter_allowed(ev.get("symbols") or [])
        if key in seen or not symbols:  # the same story from two feeds is one item
            continue
        seen.add(key)
        counts.update(symbols)
        if len(items) < max_items:
            stamp = settings.parse_utc(ev.get("published_utc") or ev["received_utc"])
            items.append(
                {
                    "type": ev.get("event_type"),
                    "id": payload.get("news_id") or payload.get("setup_code") or ev.get("event_id"),
                    "symbols": symbols,
                    "age_minutes": max(0, int((now_utc - stamp).total_seconds() // 60)),
                    "text": text,
                }
            )
    return {"items": items, "not_shown": len(seen) - len(items), "mentions": dict(counts.most_common())}


def review_symbols(held: Iterable[str], mentions: Mapping[str, int], universe: Iterable[str]) -> list[str]:
    """Held funds first, then the funds named most often, then the rest, so the review can look at every fund. Only the
    first [llm] preload_max_symbols get preloaded charts; the AI can ask for the others."""
    allowed = release_guard.filter_allowed(universe)
    ranked = sorted((s for s in allowed if mentions.get(s)), key=lambda s: -mentions[s])
    return [s for s in dict.fromkeys([*(h for h in held if h in allowed), *ranked, *allowed])]
