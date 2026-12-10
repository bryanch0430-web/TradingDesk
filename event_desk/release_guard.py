"""Release-day exclusion guard for QQQ-linked and Nasdaq-100 symbols.

Enforces CLAUDE.md section 6, rule 4 across the entire event_desk/ subsystem by excluding
all QQQ-linked / Nasdaq-100 ETFs and index benchmarks in alignment with
patterns/config/exclusion_list.yaml (strict superset).
Must remain standalone with zero imports from s3 or patterns.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

EXCLUDED_SYMBOLS: frozenset[str] = frozenset(
    {
        "QQQ",
        "QQQM",
        "TQQQ",
        "SQQQ",
        "QLD",
        "QID",
        "PSQ",
        "^NDX",
        "NDX",
        "NQ=F",
    }
)

_SYMBOL_FIELDS = ("symbol", "ticker", "underlying", "underlying_symbol")


def _norm(sym: object) -> str:
    return str(sym or "").strip().upper()


def is_excluded(sym: object) -> bool:
    """Return True if symbol matches any excluded QQQ/Nasdaq-100 instrument (case-insensitive)."""
    norm = _norm(sym)
    return bool(norm) and norm in EXCLUDED_SYMBOLS


def assert_allowed(sym: object, *, context: str = "") -> str:
    """Raise ValueError if symbol is excluded under the release-day rule; return normalized symbol."""
    norm = _norm(sym)
    if norm in EXCLUDED_SYMBOLS:
        where = f" ({context})" if context else ""
        raise ValueError(f"symbol {norm!r} is excluded under release-day rule{where}")
    return norm


def filter_allowed(symbols: Iterable[str]) -> list[str]:
    """Return symbols with all excluded tickers removed, preserving order."""
    return [s for s in symbols if not is_excluded(s)]


def scrub(payload: Any) -> Any:
    """Recursively strip excluded symbol keys and list items from cached/stored JSON payloads."""
    if isinstance(payload, dict):
        out: dict[Any, Any] = {}
        for k, v in payload.items():
            if isinstance(k, str) and is_excluded(k):
                continue
            out[k] = scrub(v)
        return out
    if isinstance(payload, list):
        cleaned: list[Any] = []
        for item in payload:
            if isinstance(item, str) and is_excluded(item):
                continue
            if isinstance(item, dict) and any(is_excluded(item.get(f)) for f in _SYMBOL_FIELDS):
                continue
            cleaned.append(scrub(item))
        return cleaned
    if isinstance(payload, tuple):
        return tuple(scrub(list(payload)))
    return payload
