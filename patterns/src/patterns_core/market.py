"""Saved raw days -> per-identity bar histories for the engine (PATTERNS_SPEC.md v0.7 sections 3.3, 3.6).

Only original files are read (never revisions). Bars of a ticker are split between its symbol_keys by
each identity record's ``effective_from``. Splits belong to the key whose period contains the split's
execution date.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Collection, Iterator, Sequence
from decimal import Decimal

from patterns_core import grouped, splits_store
from patterns_core.bars import Bar
from patterns_core.engine import SymbolData
from patterns_core.identity import IdentityTable, retirements

PRICE_FIELDS = ("o", "h", "l", "c", "v")


def iter_days() -> Iterator[tuple[dt.date, list[dict]]]:
    """Original saved days, oldest first."""
    for day, entry in sorted(grouped.originals().items()):
        yield day, grouped.load_day(entry)["results"]


def ticker_dates() -> dict[str, list[dt.date]]:
    """ticker -> sorted bar dates, without keeping any prices in memory."""
    out: dict[str, list[dt.date]] = {}
    for day, rows in iter_days():
        for row in rows:
            out.setdefault(row["T"], []).append(day)
    return out


def key_index(table: IdentityTable) -> dict[str, list[tuple[dt.date, str]]]:
    """ticker -> [(effective_from, symbol_key)] sorted; same answers as ``IdentityTable.key_on`` but fast."""
    out: dict[str, list[tuple[dt.date, str]]] = {}
    for r in table.records:
        out.setdefault(r.ticker, []).append((r.effective_from, r.symbol_key))
    for recs in out.values():
        recs.sort()
    return out


def key_for(index: dict[str, list[tuple[dt.date, str]]], ticker: str, day: dt.date) -> str | None:
    found = None
    for effective_from, key in index.get(ticker, ()):
        if effective_from <= day:
            found = key
        else:
            break
    return found


def _bar(day: dt.date, row: dict) -> Bar | None:
    """INTERPRETATION: a row missing any of open/high/low/close/volume is not a bar (treated as missing)."""
    if any(row.get(f) is None for f in PRICE_FIELDS):
        return None
    d = {f: Decimal(str(row[f])) for f in PRICE_FIELDS}
    return Bar(day, d["o"], d["h"], d["l"], d["c"], d["v"])


def build_market(
    table: IdentityTable, split_rows: Sequence[dict], tickers: Collection[str] | None = None
) -> list[SymbolData]:
    wanted = None if tickers is None else set(tickers)
    index = key_index(table)
    bars: dict[str, list[Bar]] = {}
    symbol_of: dict[str, str] = {}
    for day, rows in iter_days():
        for row in rows:
            ticker = row["T"]
            if wanted is not None and ticker not in wanted:
                continue
            key = key_for(index, ticker, day)
            bar = _bar(day, row)
            if key is None or bar is None:
                continue
            bars.setdefault(key, []).append(bar)
            symbol_of[key] = ticker
    ends = retirements(table.records)
    starts = {r.symbol_key: r.effective_from for r in table.records}
    splits_by_ticker: dict[str, list] = {}
    for row in split_rows:
        s = splits_store.to_split(row)
        if s is not None:
            splits_by_ticker.setdefault(row["ticker"], []).append(s)
    out: list[SymbolData] = []
    for key in sorted(bars):
        ticker = symbol_of[key]
        first, last = starts.get(key), ends.get(key)
        mine = tuple(
            sorted(
                (
                    s
                    for s in splits_by_ticker.get(ticker, [])
                    if (first is None or s.execution_date >= first)
                    and (last is None or s.execution_date < last)
                ),
                key=lambda s: s.execution_date,
            )
        )
        out.append(SymbolData(key, ticker, tuple(bars[key]), mine))
    return out


def row_bar(day: dt.date, row: dict) -> Bar | None:
    """Public form of the row -> Bar rule used by ``build_market`` (step 7 pre-filter)."""
    return _bar(day, row)
