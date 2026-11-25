"""Identity table (PATTERNS_SPEC.md v0.5 section 3.6): data structures and pure rules only.

Reading real ticker snapshots and the delisted list is step 5; writing the table file and logging its
hash is step 6. ``symbol_key`` = "TICKER|seq", seq from 1, fixed once assigned; it changes only when
  (a) the ticker has a composite_figi in two consecutive snapshots and the values differ
      -> effective from the first trading day after the earlier snapshot; or
  (b) the delisted list dates the ticker's delisting inside the local bar history, and the ticker
      has bars again afterwards -> effective from the first bar after the delisting date.
A snapshot without FIGI, or FIGI going from missing to present, is never a change. During backfill
there are no historical snapshots, so only (b) can apply.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field

from patterns_core import sessions

FIRST_SEEN = "FIRST_SEEN"
FIGI_CHANGED = "FIGI_CHANGED"
REUSED_AFTER_DELISTING = "REUSED_AFTER_DELISTING"


@dataclass(frozen=True)
class IdentityRecord:
    symbol_key: str
    ticker: str
    seq: int
    effective_from: dt.date
    reason: str


@dataclass(frozen=True)
class FigiObservation:
    ticker: str
    snapshot_date: dt.date
    composite_figi: str | None


@dataclass
class IdentityTable:
    """Append-only lists; nothing is ever edited or removed."""

    records: list[IdentityRecord] = field(default_factory=list)
    observations: list[FigiObservation] = field(default_factory=list)

    def current(self, ticker: str) -> IdentityRecord | None:
        recs = [r for r in self.records if r.ticker == ticker]
        return recs[-1] if recs else None

    def key_on(self, ticker: str, day: dt.date) -> str | None:
        """The symbol_key a bar of ``ticker`` dated ``day`` belongs to."""
        recs = [r for r in self.records if r.ticker == ticker and r.effective_from <= day]
        return recs[-1].symbol_key if recs else None

    def _new(self, ticker: str, effective_from: dt.date, reason: str) -> IdentityRecord:
        prev = self.current(ticker)
        seq = 1 if prev is None else prev.seq + 1
        rec = IdentityRecord(f"{ticker}|{seq}", ticker, seq, effective_from, reason)
        self.records.append(rec)
        return rec

    def assign_first(self, ticker: str, first_bar: dt.date) -> IdentityRecord:
        """First appearance in the local data; an existing assignment is returned unchanged."""
        return self.current(ticker) or self._new(ticker, first_bar, FIRST_SEEN)

    def observe_snapshot(
        self, snapshot_date: dt.date, figis: Mapping[str, str | None]
    ) -> list[IdentityRecord]:
        """Record one snapshot's composite_figi values and apply rule (a). Returns new records."""
        new: list[IdentityRecord] = []
        for ticker, figi in sorted(figis.items()):
            earlier = [o for o in self.observations if o.ticker == ticker and o.snapshot_date < snapshot_date]
            self.observations.append(FigiObservation(ticker, snapshot_date, figi))
            if not earlier or self.current(ticker) is None:
                continue
            last = max(earlier, key=lambda o: o.snapshot_date)
            if last.composite_figi and figi and last.composite_figi != figi:
                new.append(self._new(ticker, sessions.next_session(last.snapshot_date), FIGI_CHANGED))
        return new

    def apply_delistings(
        self, delisted: Mapping[str, dt.date], bar_dates: Mapping[str, Sequence[dt.date]]
    ) -> list[IdentityRecord]:
        """Rule (b). ``bar_dates``: the ticker's local bar dates (sorted). Returns new records."""
        new: list[IdentityRecord] = []
        for ticker, gone in sorted(delisted.items()):
            dates = sorted(bar_dates.get(ticker, ()))
            cur = self.current(ticker)
            if not dates or cur is None or not (dates[0] <= gone <= dates[-1]):
                continue
            after = [d for d in dates if d > gone]
            if not after or cur.effective_from >= after[0]:
                continue  # never active again, or this reuse is already recorded
            new.append(self._new(ticker, after[0], REUSED_AFTER_DELISTING))
        return new


def retirements(records: Iterable[IdentityRecord]) -> dict[str, dt.date]:
    """symbol_key -> the day it stops being used (the next record's effective_from), for the engine."""
    by_ticker: dict[str, list[IdentityRecord]] = {}
    for r in records:
        by_ticker.setdefault(r.ticker, []).append(r)
    out: dict[str, dt.date] = {}
    for recs in by_ticker.values():
        for older, newer in zip(recs, recs[1:], strict=False):
            out[older.symbol_key] = newer.effective_from
    return out
