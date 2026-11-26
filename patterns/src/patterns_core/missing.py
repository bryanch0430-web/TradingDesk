"""Missing bars (PATTERNS_SPEC.md v0.7 section 3.6), counted per symbol_key on XNYS trading days.

A missing bar is a trading day between an identity's first and last local bar on which it has no bar.
``write_log`` regenerates logs/patterns/missing_bars.jsonl deterministically (symbol, key, date).
``window_stats`` gives the counts the user asked for after the backfill: among identities that cover
the whole latest 252-trading-day window, how many missed at least one day, exactly one, two or more.
Counts only.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping, Sequence

from patterns_core import jsonio, paths, sessions
from patterns_core.identity import IdentityTable
from patterns_core.market import key_for, key_index

WINDOW = 252


def key_dates(
    ticker_dates: Mapping[str, Sequence[dt.date]], table: IdentityTable
) -> dict[tuple[str, str], list[dt.date]]:
    """(symbol_key, ticker) -> sorted bar dates of that identity."""
    index = key_index(table)
    out: dict[tuple[str, str], list[dt.date]] = {}
    for ticker, dates in ticker_dates.items():
        for d in sorted(dates):
            key = key_for(index, ticker, d)
            if key is not None:
                out.setdefault((key, ticker), []).append(d)
    return out


def missing_days(dates: Sequence[dt.date]) -> list[dt.date]:
    if not dates:
        return []
    have = set(dates)
    return [d for d in sessions.between(dates[0], dates[-1]) if d not in have]


def write_log(by_key: Mapping[tuple[str, str], Sequence[dt.date]]) -> int:
    lines: list[str] = []
    for (key, ticker), dates in sorted(by_key.items()):
        for d in missing_days(dates):
            lines.append(jsonio.dumps({"symbol": ticker, "symbol_key": key, "date": d.isoformat()}))
    paths.save_text(paths.logs_path("missing_bars.jsonl"), "".join(line + "\n" for line in lines))
    return len(lines)


def window_stats(by_key: Mapping[tuple[str, str], Sequence[dt.date]], end: dt.date) -> dict:
    window = sessions.last_n(end, WINDOW)
    start = window[0]
    counts = {
        "window_first": start.isoformat(),
        "window_last": end.isoformat(),
        "window_sessions": len(window),
        "identities_total": len(by_key),
        "covering_window": 0,
        "missing_none": 0,
        "missing_at_least_one": 0,
        "missing_exactly_one": 0,
        "missing_two_or_more": 0,
        "missing_two_to_five": 0,
        "missing_more_than_five": 0,
        "too_young_for_window": 0,
        "not_trading_at_window_end": 0,
    }
    for dates in by_key.values():
        if not dates or dates[-1] != end:
            counts["not_trading_at_window_end"] += 1
            continue
        if dates[0] > start:
            counts["too_young_for_window"] += 1
            continue
        have = set(dates)
        miss = sum(1 for d in window if d not in have)
        counts["covering_window"] += 1
        if miss == 0:
            counts["missing_none"] += 1
            continue
        counts["missing_at_least_one"] += 1
        if miss == 1:
            counts["missing_exactly_one"] += 1
        else:
            counts["missing_two_or_more"] += 1
            counts["missing_two_to_five" if miss <= 5 else "missing_more_than_five"] += 1
    return counts
