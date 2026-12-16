"""Pure rules for the downtime exit backfill (paper/testing mode only). Nothing here trades or calls the AI."""

from __future__ import annotations

import datetime as dt

from event_desk.ibkr import PAPER_PORT


def backfill_enabled(cfg: dict) -> bool:
    """True only when the flag is on AND the desk is in paper_submit mode on the IB Gateway paper port."""
    if not bool((cfg.get("downtime_backfill") or {}).get("enabled", False)):
        return False
    ex = cfg.get("execution") or {}
    if ex.get("mode") != "paper_submit":
        return False
    try:
        return int(ex.get("port")) == PAPER_PORT
    except (TypeError, ValueError):
        return False


def outage_id_for(gap_start: dt.datetime) -> str:
    return "out_" + gap_start.strftime("%Y%m%dT%H%M%SZ")

