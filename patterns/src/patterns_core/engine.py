"""Daily processing (PATTERNS_SPEC.md v0.5 sections 6.5 and 10), entirely in memory.

For each trading day t: state is rebuilt from the events of earlier days only; then, symbol by symbol:
  1. bars adjusted as of t;   2. SPLIT_RESCALE for every unterminated item (incl. awaiting entry);
  3. outcome tracking;        4. Flat Base daily update;   5. Flat Base creation;   6. Pocket Pivot.
Events are ordered by symbol, then by that order. ``run`` adds only events whose event_id is new, so
re-running a day adds nothing. ``replay`` stops at BREAKOUT / SIGNAL and never tracks outcomes.
Writing the event log to disk is step 6.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal

from patterns_core import flat_base, pocket_pivot, sessions, tracking
from patterns_core.actions import Action
from patterns_core.bars import Bar, Split, adjust_as_of
from patterns_core.components import Components, compute
from patterns_core.definitions import Definitions
from patterns_core.events import (
    RAW_FEATURE_KEYS,
    Event,
    EventType,
    Pattern,
    Stage,
    TerminalReason,
    flat_base_candidate_id,
    is_late,
    make_event_id,
    pocket_pivot_candidate_id,
)
from patterns_core.numeric import in_context, q_price, q_ratio
from patterns_core.state import Candidate, apply, rebuild
from patterns_core.universe import UniversePreset, membership

ALL_PATTERNS = frozenset({Pattern.FLAT_BASE, Pattern.POCKET_PIVOT})


@dataclass(frozen=True)
class SymbolData:
    """One identity's unadjusted bars and splits (the data layer, step 5, builds these)."""

    symbol_key: str
    symbol: str
    bars: tuple[Bar, ...]
    splits: tuple[Split, ...] = ()


@dataclass(frozen=True)
class Context:
    definitions: Definitions
    universe: UniversePreset
    start: dt.date  # go-live day for run; first day for replay
    exclusion: frozenset[str]
    enabled_patterns: frozenset[Pattern] = ALL_PATTERNS
    ops_version: str = "unset"
    code_version: str = "unset"
    clock: Callable[[], dt.datetime] = field(default=lambda: dt.datetime.now(dt.UTC))
    raw_sha256: Mapping[dt.date, str] = field(default_factory=dict)
    retired: Mapping[str, dt.date] = field(default_factory=dict)  # symbol_key -> identity change effective


def _missing_streak(bar_dates: Sequence[dt.date], t: dt.date) -> int:
    """Consecutive trading days without a bar, ending at t (0 when t has a bar)."""
    before = [d for d in bar_dates if d <= t]
    if not before:
        return sessions.index(t) + 1
    return sessions.index(t) - sessions.index(before[-1])


class _Day:
    """Everything one symbol needs on day t."""

    def __init__(self, sd: SymbolData, t: dt.date, ctx: Context):
        self.sd, self.t, self.ctx = sd, t, ctx
        self.dates = [b.date for b in sd.bars]
        self.date_set = frozenset(self.dates)
        self.adjusted = adjust_as_of(sd.bars, sd.splits, t)
        self.bar = self.adjusted[-1] if self.adjusted and self.adjusted[-1].date == t else None
        self.comps: Components | None = compute(self.adjusted, [], t) if self.bar else None
        raw = [b for b in sd.bars if b.date <= t]
        self.member = membership(sd.symbol, raw, self.date_set, t, ctx.universe, ctx.exclusion)
        self.missing = _missing_streak(self.dates, t)
        self.early_close = sessions.is_early_close(t)


@in_context
def _features(day: _Day, c: Candidate | None, extra: Mapping | None = None) -> dict:
    f = dict.fromkeys(RAW_FEATURE_KEYS)
    comps = day.comps
    f["early_close"] = day.early_close
    f["adv50_usd"] = day.member.adv50_usd if day.bar else None
    if comps is not None:
        f.update(
            vol_ratio=comps.vol_ratio,
            vol_confirmed=None
            if comps.vol_ratio is None
            else comps.vol_ratio >= day.ctx.definitions.breakout_vol_mult,
            vol_dryup=comps.vol_dryup,
            tt=comps.tt,
            nr7=comps.nr7,
            squeeze_on=comps.squeeze_on,
            squeeze_bars=comps.squeeze_bars,
            atr14=comps.atr14,
            atr_pct=comps.atr_pct,
        )
    if c is not None and c.pattern == Pattern.FLAT_BASE:
        f["base_bars"] = sessions.index(day.t) - sessions.index(c.window_start) + 1
        if c.base_high is not None and c.base_low is not None:
            f["base_depth_pct"] = flat_base.depth(c.base_high, c.base_low)
            f["tight_range"] = flat_base.tight_range(f["base_depth_pct"], f["atr_pct"])
        f["pivot_age_bars"] = flat_base.pivot_age(c, day.t)
        pivot = c.pivot_price
        if day.bar is not None and pivot is not None:
            f["distance_to_pivot_pct"] = q_ratio((pivot - q_price(day.bar.close)) / pivot)
    if extra:
        f.update(extra)
    return f


@in_context
def _planned(pivot: Decimal | None, stop: Decimal | None) -> dict:
    """Section 7 before the breakout: risk and targets measured from the pivot."""
    if pivot is None or stop is None:
        return {"risk_pct_planned": None, "tp1": None, "tp2": None}
    r = pivot - stop
    return {
        "risk_pct_planned": q_ratio(r / pivot),
        "tp1": q_price(pivot + 2 * r),
        "tp2": q_price(pivot + 3 * r),
    }


class _Emitter:
    def __init__(self, ctx: Context, t: dt.date, written_at: dt.datetime, state: dict[str, Candidate]):
        self.ctx, self.t, self.written_at, self.state = ctx, t, written_at, state
        self.late = is_late(written_at, t)
        self.events: list[Event] = []

    def emit(self, *, candidate_id, sd, pattern, preexisting, action: Action, prices: dict, features: dict):
        values = {**prices, **action.fields}
        detail = action.detail
        if action.event_type == EventType.TERMINAL and not detail and action.terminal_reason is not None:
            detail = str(action.terminal_reason)  # section 8 (v0.6): TERMINAL detail = terminal reason
        e = Event(
            event_id=make_event_id(candidate_id, action.event_type, self.t, detail),
            candidate_id=candidate_id,
            symbol_key=sd.symbol_key,
            symbol=sd.symbol,
            pattern=pattern,
            event_type=action.event_type,
            detail=detail,
            stage=action.stage,
            terminal_reason=action.terminal_reason,
            preexisting=preexisting,
            bar_date=self.t,
            written_at=self.written_at,
            late=self.late,
            raw_features=features,
            definition_version=self.ctx.definitions.version,
            universe_version=self.ctx.universe.name,
            ops_version=self.ctx.ops_version,
            code_version=self.ctx.code_version,
            raw_file_sha256=self.ctx.raw_sha256.get(self.t),
            **values,
        )
        apply(self.state, e)
        self.events.append(e)
        return e


def _snapshot_prices(c: Candidate, day: _Day) -> dict:
    """Price fields carried on every event of a candidate (its current levels)."""
    out = {
        "window_start": c.window_start,
        "pivot_price": c.pivot_price,
        "base_high": c.base_high,
        "base_low": c.base_low,
        "stop_loss": c.stop_loss,
        "r1": c.r1,
        "entry_ref": c.entry_ref,
        "tp1": c.tp1,
        "tp2": c.tp2,
        "ema10": day.comps.ema10 if day.comps else None,
        "ema21": day.comps.ema21 if day.comps else None,
    }
    if c.entry_ref is None and c.pattern == Pattern.FLAT_BASE:
        out.update(_planned(c.pivot_price, c.stop_loss))
    return out


@in_context
def _rescale(value: Decimal | None, split: Split) -> Decimal | None:
    return None if value is None else q_price(value * split.split_from / split.split_to)


def _after(c: Candidate, action: Action, t: dt.date) -> Candidate:
    """The candidate as a PIVOT_UPDATED leaves it, so that event's features (base_depth_pct,
    distance_to_pivot_pct, pivot_age_bars = 1, tight_range) describe the new pivot like its price fields."""
    if action.event_type != EventType.PIVOT_UPDATED:
        return c
    return dataclasses.replace(
        c, base_high=action.fields["base_high"], pivot_price=action.fields["pivot_price"], pivot_date=t
    )


def _process_symbol(day: _Day, em: _Emitter, tracking_on: bool) -> None:
    ctx, t, sd, defs = day.ctx, day.t, day.sd, day.ctx.definitions
    state = em.state

    def mine():
        items = [c for c in state.values() if c.symbol_key == sd.symbol_key and not c.terminal]
        if not tracking_on:
            items = [c for c in items if not c.triggered]
        return sorted(items, key=lambda c: c.candidate_id)

    def emit(c: Candidate, action: Action, extra_features: Mapping | None = None):
        prices = _snapshot_prices(c, day)
        if c.forming and day.bar is not None:
            # section 7: before the breakout the displayed stop is today's look-back low
            prices["stop_loss"] = flat_base.display_stop(day.adjusted, defs)
        prices.update(action.fields)
        if c.pattern == Pattern.FLAT_BASE and prices.get("entry_ref") is None and c.entry_ref is None:
            prices.update(_planned(prices["pivot_price"], prices["stop_loss"]))
        em.emit(
            candidate_id=c.candidate_id,
            sd=sd,
            pattern=c.pattern,
            preexisting=c.preexisting,
            action=Action(action.event_type, action.stage, action.detail, action.terminal_reason, {}),
            prices=prices,
            features=_features(day, _after(c, action, t), extra_features),
        )

    # identity change (section 3.6): end every live item of the retired key
    retired_on = ctx.retired.get(sd.symbol_key)
    if retired_on is not None and t >= retired_on:
        for c in mine():
            emit(
                c,
                Action(EventType.TERMINAL, Stage.DATA_ENDED, terminal_reason=TerminalReason.IDENTITY_CHANGED),
            )
        return

    # 2. split rescale. INTERPRETATION: "since the last processed day" = since the previous trading day,
    # because run and replay process every trading day in order.
    prev = sessions.previous_session(t)
    for split in sorted(
        (s for s in sd.splits if prev < s.execution_date <= t), key=lambda s: s.execution_date
    ):
        for c in mine():
            fields = {
                name: _rescale(getattr(c, name), split)
                for name in (
                    "base_high",
                    "base_low",
                    "pivot_price",
                    "stop_loss",
                    "r1",
                    "entry_ref",
                    "tp1",
                    "tp2",
                )
            }
            fields.update(split_from=split.split_from, split_to=split.split_to)
            emit(
                c,
                Action(
                    EventType.SPLIT_RESCALE, c.stage, detail=split.execution_date.isoformat(), fields=fields
                ),
            )

    # 3. outcome tracking
    if tracking_on:
        for c in [c for c in mine() if c.triggered]:
            for action in tracking.step(c, day.bar, t, defs, day.missing):
                emit(c, action)

    # 4. Flat Base daily update (days after the creation day)
    for c in [c for c in mine() if c.forming]:
        if day.bar is None:
            if day.missing >= tracking.MISSING_TOLERANCE:
                emit(
                    c,
                    Action(EventType.TERMINAL, Stage.DATA_ENDED, terminal_reason=TerminalReason.MISSING_BARS),
                )
            continue
        if c.created == t:
            continue
        for action in flat_base.update(c, day.adjusted, t, defs):
            emit(c, action)

    # 5 and 6 need a bar on t, universe membership and tt (sections 6.1 and 6.2 item 1)
    if day.bar is None or not day.member.member or day.comps is None or day.comps.tt is not True:
        return

    # 5. Flat Base creation
    if Pattern.FLAT_BASE in ctx.enabled_patterns and not any(c.forming for c in mine()):
        previous = max(
            (c for c in state.values() if c.symbol_key == sd.symbol_key and c.pattern == Pattern.FLAT_BASE),
            key=lambda c: (c.created, c.candidate_id),
            default=None,
        )
        limit = flat_base.creation_limits(previous)
        if limit.create_after is None or t > limit.create_after:
            base = flat_base.find_base(day.adjusted, defs, limit)
            if base is not None:
                cid = flat_base_candidate_id(sd.symbol_key, base.start, t)
                stop = flat_base.display_stop(day.adjusted, defs)
                stage = flat_base.stage_for(day.bar.close, base.base_high, defs)
                provisional = Candidate(
                    candidate_id=cid,
                    symbol_key=sd.symbol_key,
                    symbol=sd.symbol,
                    pattern=Pattern.FLAT_BASE,
                    created=t,
                    window_start=base.start,
                    preexisting=t == ctx.start,
                    stage=stage,
                    base_high=base.base_high,
                    base_low=base.base_low,
                    pivot_price=base.base_high,
                    stop_loss=stop,
                    pivot_date=base.start,
                )
                emit(provisional, Action(EventType.CREATED, stage))

    # 6. Pocket Pivot
    _pocket_pivot(day, em, state, any(c.forming for c in mine()))


def _pocket_pivot(day: _Day, em: _Emitter, state: dict[str, Candidate], forming_now: bool) -> None:
    ctx, t, sd = day.ctx, day.t, day.sd
    if Pattern.POCKET_PIVOT not in ctx.enabled_patterns:
        return
    if pocket_pivot.is_signal(day.adjusted) is not True:
        return
    previous = [
        c.trigger_date
        for c in state.values()
        if c.symbol_key == sd.symbol_key and c.pattern == Pattern.POCKET_PIVOT and c.trigger_date != t
    ]
    extra = {
        "recent_signal": pocket_pivot.recent_signal(
            previous, t, ctx.start, ctx.definitions.outcome_horizon_bars
        ),
        "in_flat_base": forming_now if Pattern.FLAT_BASE in ctx.enabled_patterns else None,
    }
    cid = pocket_pivot_candidate_id(sd.symbol_key, t)
    em.emit(
        candidate_id=cid,
        sd=sd,
        pattern=Pattern.POCKET_PIVOT,
        preexisting=t == ctx.start,
        action=Action(EventType.SIGNAL, Stage.SIGNAL),
        prices={
            "stop_loss": q_price(day.bar.low),
            "ema10": day.comps.ema10,
            "ema21": day.comps.ema21,
        },
        features=_features(day, None, extra),
    )


def process_day(
    t: dt.date,
    market: Sequence[SymbolData],
    prior_events: Sequence[Event],
    ctx: Context,
    *,
    tracking_on: bool,
) -> list[Event]:
    """Events for trading day t, given every event already recorded (only those before t are used)."""
    if not sessions.is_session(t):
        raise ValueError(f"{t} is not an XNYS trading day")
    state = rebuild(e for e in prior_events if e.bar_date < t)
    em = _Emitter(ctx, t, ctx.clock(), state)
    for sd in sorted(market, key=lambda s: (s.symbol, s.symbol_key)):
        _process_symbol(_Day(sd, t, ctx), em, tracking_on)
    return em.events


@dataclass(frozen=True)
class View:
    """Display values of one live candidate on day t (section 10 watchlist); never written to the log."""

    bar_on_day: bool
    prices: dict
    features: dict


def view(sd: SymbolData, t: dt.date, ctx: Context, c: Candidate) -> View:
    """Same rules as the event fields: before the breakout the stop is the look-back low as of t
    (section 7) and the planned risk and targets are measured from the pivot."""
    day = _Day(sd, t, ctx)
    prices = _snapshot_prices(c, day)
    if c.forming and day.bar is not None:
        prices["stop_loss"] = flat_base.display_stop(day.adjusted, ctx.definitions)
    if c.pattern == Pattern.FLAT_BASE and c.entry_ref is None:
        prices.update(_planned(prices["pivot_price"], prices["stop_loss"]))
    return View(day.bar is not None, prices, _features(day, c))


def run_day(t: dt.date, market: Sequence[SymbolData], events: Sequence[Event], ctx: Context) -> list[Event]:
    """Forward processing of one day (go-live or later). Returns only events not yet recorded."""
    if t < ctx.start:
        raise ValueError(f"{t} is before go-live {ctx.start}; earlier days can only be replayed")
    known = {e.event_id for e in events}
    return [e for e in process_day(t, market, events, ctx, tracking_on=True) if e.event_id not in known]


def run(market: Sequence[SymbolData], events: Sequence[Event], ctx: Context, through: dt.date) -> list[Event]:
    """Process every trading day from go-live to ``through`` in order; returns the full event list."""
    out = list(events)
    for t in sessions.between(ctx.start, through):
        out.extend(run_day(t, market, out, ctx))
    return out


def replay(market: Sequence[SymbolData], ctx: Context, first: dt.date, last: dt.date) -> list[Event]:
    """Detection only, from an empty state on ``first`` (ctx.start should equal ``first``)."""
    out: list[Event] = []
    for t in sessions.between(first, last):
        out.extend(process_day(t, market, out, ctx, tracking_on=False))
    return out
