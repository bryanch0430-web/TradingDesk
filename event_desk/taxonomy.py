"""News-to-ETF association taxonomy.

Maps news items (tickers, headlines, summaries) to leveraged ETF pairs from the universe
WITHOUT presetting direction (both LONG and SHORT funds for a matched theme are returned).
"""

from __future__ import annotations

import re

from event_desk import release_guard

# Single-letter tickers (e.g., C, V) are excluded from headline text matching to avoid false positives;
# they are only matched when explicitly present in the structured `tickers` list.
_AMBIGUOUS_SHORT = {"A", "C", "F", "G", "I", "K", "M", "O", "T", "V", "X", "Y"}


def match_news(item: dict, cfg: dict) -> tuple[list[str], list[str]]:
    """Return (matched_etfs_in_universe_order, match_reasons) for a news item."""
    etfs = cfg.get("etfs") or []
    by_theme: dict[str, list[str]] = {}
    universe_order: list[str] = []
    for e in etfs:
        if release_guard.is_excluded(e.symbol):
            continue
        by_theme.setdefault(e.theme, []).append(e.symbol)
        universe_order.append(e.symbol)

    title = str(item.get("title") or "")
    summary = str(item.get("summary") or "")
    text = f"{title} {summary}"
    text_low = text.lower()
    raw_tickers = {str(t).strip().upper() for t in (item.get("tickers") or []) if str(t).strip()}

    matched_set: set[str] = set()
    reasons: list[str] = []

    # Direct ETF ticker mentions
    for sym in universe_order:
        if sym in raw_tickers or re.search(rf"\b{re.escape(sym)}\b", text):
            matched_set.add(sym)
            reasons.append(f"direct:{sym}")

    # Theme associations
    for rule in cfg.get("taxonomy") or []:
        theme = str(rule.get("theme") or "")
        theme_etfs = by_theme.get(theme, [])
        if not theme_etfs:
            continue
        rule_reasons: list[str] = []
        for tk in rule.get("tickers") or []:
            tku = str(tk).strip().upper()
            if not tku:
                continue
            if tku in raw_tickers:
                rule_reasons.append(f"ticker:{tku}")
            elif len(tku) >= 2 and tku not in _AMBIGUOUS_SHORT:
                if re.search(rf"\b{re.escape(tku)}\b", text):
                    rule_reasons.append(f"mention:{tku}")
        for kw in rule.get("keywords") or []:
            kw_low = str(kw).strip().lower()
            if kw_low and re.search(rf"(?<![a-z0-9]){re.escape(kw_low)}(?![a-z0-9])", text_low):
                rule_reasons.append(f"kw:{kw_low}")
        if rule_reasons:
            for sym in theme_etfs:
                matched_set.add(sym)
            reasons.append(f"{theme}({','.join(rule_reasons[:3])})")

    ordered = [s for s in universe_order if s in matched_set and not release_guard.is_excluded(s)]
    return ordered, reasons
