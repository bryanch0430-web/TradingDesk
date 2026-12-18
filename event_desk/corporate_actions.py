"""Phase 4 item 8 pure core: corporate actions (splits). No I/O, no clock, exact Decimal; nothing imports this yet.

Config (read from an already-parsed TOML dict by `load_actions`, so no settings.py edit) is an array of tables:

    [[corporate_actions]]
    symbol         = "SOXS"          # required, str
    effective_date = 2026-07-15      # required, first trading day at the NEW basis; TOML date or "YYYY-MM-DD"
    new_shares     = 1               # required, int > 0   (1-for-10 reverse split: new 1, old 10)
    old_shares     = 10              # required, int > 0
    kind           = "REVERSE_SPLIT" # required, REVERSE_SPLIT (old > new) or FORWARD_SPLIT (new > old)

Unknown keys, a non-list section, ratio 1:1, a kind that disagrees with the ratio, and duplicate (symbol, date) rows are
errors. Every bad row is collected into ONE `CorporateActionConfigError` (`.errors` is the list). A missing section is [].

Conventions. The price multiplier for bars BEFORE the effective date is old/new; the volume multiplier is new/old.
Bars: any object exposing d, o, h, lo, c, v (the `event_desk.data.Bar` dataclass) or a mapping with those keys. Values must
be Decimal or int (float is rejected). Output keeps the input kind: dataclass -> dataclasses.replace, NamedTuple -> _replace,
mapping -> a shallow dict copy. Other object types raise TypeError. Adjusted volume is NOT rounded (it can be fractional
shares) so that close x volume is preserved exactly whenever the ratio terminates, and to ~1e-50 otherwise.

Safety rule (adjust_bars). Only a RAW classification is ever adjusted. PROVIDER_ADJUSTED is skipped; AMBIGUOUS leaves the bars
untouched and lists the key in `BarAdjustment.ambiguous`. Every selected action lands in exactly ONE bucket: applied,
skipped_provider_adjusted, ambiguous, or not_yet_effective (effective date after `as_of`). `as_of` is required: a stale cache
whose last bar is before the effective date is AMBIGUOUS (no bar on or after the date), never "no action". Forcing is only
possible by naming exact action keys in `force_keys` (applied without classification; forcing twice double-adjusts, which is the
caller's explicit choice). Repeating a call is a fixed point: after a RAW adjustment the step is continuous (skipped).

Classification rule (classify_continuity). step = close on/after the date / close before it; e = old/new is the raw step. A one-day
step of a 3x fund is assumed to lie in [0.4, 2.5] (MAX_PLAUSIBLE_DAY_DOWN / _UP). "Fits adjusted" = step in that range; "fits raw"
= step/e in that range. If the two ranges overlap (max(e, 1/e) <= 6.25) no step can tell them apart, so the action is ALWAYS
AMBIGUOUS. That covers 2:1, 3:1, 3:2, 4:1, 5:1, 1:2, 1:4, 1:5 and every near-1 ratio: they are never auto-classified and need
`force_keys` (a human has checked the bars). Only ratios with factor > 6.25 (1:10, 1:20, 10:1 ...) auto-classify.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import enum
from collections.abc import Iterable, Mapping, Sequence
from decimal import Decimal, localcontext
from typing import Any, NamedTuple

SECTION = "corporate_actions"
KINDS = ("REVERSE_SPLIT", "FORWARD_SPLIT")
_KEYS = {"symbol", "effective_date", "new_shares", "old_shares", "kind"}
_PREC = 60
MAX_PLAUSIBLE_DAY_DOWN = Decimal("0.4")
MAX_PLAUSIBLE_DAY_UP = Decimal("2.5")
DEFAULT_MAX_GAP_DAYS = 5


class CorporateActionConfigError(ValueError):
    """Raised by load_actions; `.errors` lists every bad row."""

    def __init__(self, errors: Sequence[str]):
        self.errors = list(errors)
        super().__init__("invalid [[corporate_actions]] config: " + "; ".join(self.errors))


def _is_int(x: object) -> bool:
    return isinstance(x, int) and not isinstance(x, bool)


@dataclasses.dataclass(frozen=True)
class CorporateAction:
    symbol: str
    effective_date: dt.date
    new_shares: int
    old_shares: int
    kind: str

    def __post_init__(self) -> None:
        problems = _validate_fields(self.symbol, self.effective_date, self.new_shares, self.old_shares, self.kind)
        if problems:
            raise ValueError("; ".join(problems))

    @property
    def key(self) -> str:
        """Stable identity, used for the `applied` set: SYMBOL:YYYY-MM-DD."""
        return f"{self.symbol}:{self.effective_date.isoformat()}"


def _validate_fields(symbol: Any, eff: Any, new: Any, old: Any, kind: Any) -> list[str]:
    p: list[str] = []
    if not isinstance(symbol, str) or not symbol.strip():
        p.append("symbol must be a non-empty string")
    elif symbol != symbol.strip().upper():
        p.append("symbol must be upper-case without surrounding spaces")
    if not isinstance(eff, dt.date) or isinstance(eff, dt.datetime):
        p.append("effective_date must be a date")
    if not _is_int(new) or new <= 0:
        p.append("new_shares must be a positive int")
    if not _is_int(old) or old <= 0:
        p.append("old_shares must be a positive int")
    if kind not in KINDS:
        p.append(f"kind must be one of {KINDS}")
    elif _is_int(new) and _is_int(old) and new > 0 and old > 0:
        if new == old:
            p.append("ratio 1:1 is not a split")
        elif kind == "REVERSE_SPLIT" and old < new:
            p.append("REVERSE_SPLIT needs old_shares > new_shares")
        elif kind == "FORWARD_SPLIT" and new < old:
            p.append("FORWARD_SPLIT needs new_shares > old_shares")
    return p


def load_actions(cfg: Mapping[str, Any]) -> list[CorporateAction]:
    """Build actions from a parsed TOML dict. Sorted by (effective_date, symbol). Raises CorporateActionConfigError."""
    rows = cfg.get(SECTION) if isinstance(cfg, Mapping) else None
    if rows is None:
        return []
    if not isinstance(rows, list):
        raise CorporateActionConfigError([f"{SECTION} must be an array of tables"])
    errors: list[str] = []
    out: list[CorporateAction] = []
    seen: set[tuple[str, dt.date]] = set()
    for i, row in enumerate(rows):
        tag = f"{SECTION}[{i}]"
        if not isinstance(row, Mapping):
            errors.append(f"{tag}: row must be a table")
            continue
        probs = [f"unknown key {k!r}" for k in row if k not in _KEYS]
        probs += [f"missing key {k!r}" for k in sorted(_KEYS) if k not in row]
        eff = row.get("effective_date")
        if isinstance(eff, str):
            try:
                eff = dt.date.fromisoformat(eff.strip())
            except ValueError:
                probs.append("effective_date is not an ISO date YYYY-MM-DD")
                eff = None
        sym = row.get("symbol")
        sym = sym.strip().upper() if isinstance(sym, str) else sym
        if not probs:
            probs += _validate_fields(sym, eff, row.get("new_shares"), row.get("old_shares"), row.get("kind"))
        if not probs and (sym, eff) in seen:
            probs.append(f"duplicate (symbol, effective_date) = ({sym}, {eff})")
        if probs:
            errors.append(f"{tag}: " + "; ".join(probs))
            continue
        seen.add((sym, eff))
        out.append(CorporateAction(sym, eff, row["new_shares"], row["old_shares"], row["kind"]))
    if errors:
        raise CorporateActionConfigError(errors)
    out.sort(key=lambda a: (a.effective_date, a.symbol))
    return out


# ------------------------------------------------------------------ bar plumbing

_FIELDS = ("o", "h", "lo", "c")


def _get(bar: Any, name: str) -> Any:
    try:
        if isinstance(bar, Mapping):
            return bar[name]
        return getattr(bar, name)
    except (KeyError, AttributeError):
        raise TypeError(f"unsupported bar {type(bar).__name__}: missing field {name!r} (need d, o, h, lo, c, v)") from None


def _num(x: Any, what: str) -> Decimal:
    if isinstance(x, Decimal):
        return x
    if _is_int(x):
        return Decimal(x)
    raise TypeError(f"bar field {what} must be Decimal or int, got {type(x).__name__}")


def _rebuild(bar: Any, changes: dict[str, Decimal]) -> Any:
    if isinstance(bar, Mapping):
        new = dict(bar)
        new.update(changes)
        return new
    if dataclasses.is_dataclass(bar) and not isinstance(bar, type):
        return dataclasses.replace(bar, **changes)
    if hasattr(bar, "_replace"):
        return bar._replace(**changes)
    raise TypeError(f"cannot rebuild bar of type {type(bar).__name__}; use a dataclass, NamedTuple or mapping")


def _date(bar: Any) -> dt.date:
    d = _get(bar, "d")
    if not isinstance(d, dt.date) or isinstance(d, dt.datetime):
        raise TypeError("bar.d must be a datetime.date")
    return d


def _select(actions: Iterable[CorporateAction], symbol: str) -> list[CorporateAction]:
    if not isinstance(symbol, str) or not symbol.strip():
        raise TypeError("symbol= is required and must be a non-empty str")
    s = symbol.strip().upper()
    return sorted((a for a in actions if a.symbol == s), key=lambda a: a.effective_date)


class Continuity(str, enum.Enum):
    PROVIDER_ADJUSTED = "PROVIDER_ADJUSTED"
    RAW = "RAW"
    AMBIGUOUS = "AMBIGUOUS"


def _check_range(plausible_range: Any) -> tuple[Decimal, Decimal]:
    try:
        lo, hi = plausible_range
    except (TypeError, ValueError):
        raise ValueError("plausible_range must be a (low, high) pair") from None
    if not (isinstance(lo, Decimal) and isinstance(hi, Decimal) and lo.is_finite() and hi.is_finite() and 0 < lo < hi):
        raise ValueError("plausible_range must be Decimals with 0 < low < high")
    return lo, hi


def classify_continuity(
    bars: Sequence[Any],
    action: CorporateAction,
    max_gap_days: int = DEFAULT_MAX_GAP_DAYS,
    plausible_range: tuple[Decimal, Decimal] = (MAX_PLAUSIBLE_DAY_DOWN, MAX_PLAUSIBLE_DAY_UP),
) -> Continuity:
    """Classify the close-to-close step across the effective date. Classification only; bars are never dropped.

    step = first close on/after the date / last close before it; e = old/new (the raw step factor). With plausible_range
    (lo, hi) = (0.4, 2.5) by default: fits adjusted iff lo <= step <= hi; fits raw iff lo <= step/e <= hi.
    If the two ranges overlap, i.e. max(e, 1/e) <= hi/lo (6.25 by default), auto-classification is REFUSED: always AMBIGUOUS,
    whatever the step (ratios 2:1, 3:1, 3:2, 4:1, 5:1, 1:2, 1:4, 1:5 ... need `force_keys`; a split-day move of a leveraged fund
    is indistinguishable from the split itself). Otherwise exactly one fit gives that class and neither gives AMBIGUOUS.
    AMBIGUOUS also covers a missing bar before or after the date, a bar more than `max_gap_days` calendar days away and a
    non-positive close.
    """
    lo, hi = _check_range(plausible_range)
    raw_expected = Decimal(action.old_shares) / Decimal(action.new_shares)
    with localcontext() as ctx:
        ctx.prec = _PREC
        if max(raw_expected, 1 / raw_expected) <= hi / lo:
            return Continuity.AMBIGUOUS
        eff = action.effective_date
        before = [b for b in bars if _date(b) < eff]
        after = [b for b in bars if _date(b) >= eff]
        if not before or not after:
            return Continuity.AMBIGUOUS
        prev = max(before, key=_date)
        on = min(after, key=_date)
        if (eff - _date(prev)).days > max_gap_days or (_date(on) - eff).days > max_gap_days:
            return Continuity.AMBIGUOUS
        c0, c1 = _num(_get(prev, "c"), "c"), _num(_get(on, "c"), "c")
        if c0 <= 0 or c1 <= 0:
            return Continuity.AMBIGUOUS
        step = c1 / c0
        fits_adj = lo <= step <= hi
        fits_raw = lo <= step / raw_expected <= hi
    if fits_adj and not fits_raw:
        return Continuity.PROVIDER_ADJUSTED
    if fits_raw and not fits_adj:
        return Continuity.RAW
    return Continuity.AMBIGUOUS


@dataclasses.dataclass(frozen=True)
class BarAdjustment:
    """Result of adjust_bars. Keys are `SYMBOL:YYYY-MM-DD` (CorporateAction.key), in effective-date order.

    Every selected action is in exactly one of the four tuples.
    """

    bars: list[Any]
    applied: tuple[str, ...]
    skipped_provider_adjusted: tuple[str, ...]
    ambiguous: tuple[str, ...]
    not_yet_effective: tuple[str, ...]


def adjust_bars(
    bars: Sequence[Any],
    actions: Iterable[CorporateAction],
    *,
    symbol: str,
    as_of: dt.date,
    plausible_range: tuple[Decimal, Decimal] = (MAX_PLAUSIBLE_DAY_DOWN, MAX_PLAUSIBLE_DAY_UP),
    force_keys: Iterable[str] = (),
) -> BarAdjustment:
    """Return a BarAdjustment whose `.bars` is a NEW list on the post-action basis. Inputs are never mutated.

    `symbol` and `as_of` are required keywords. Per selected action, in date order: effective after `as_of` ->
    not_yet_effective; in `force_keys` -> applied without classification; else classify against the CURRENT series:
    RAW -> applied (bars before the date get prices x old/new, volume x new/old; later bars are unchanged copies),
    PROVIDER_ADJUSTED -> skipped, AMBIGUOUS -> untouched. `force_keys` (iterable of action keys, not a bare str, case-
    insensitive) raises ValueError for an entry that is not a str, matches no selected action, or names a not-yet-effective one.
    """
    if not isinstance(as_of, dt.date) or isinstance(as_of, dt.datetime):
        raise TypeError("as_of must be a datetime.date")
    acts = _select(actions, symbol)
    if isinstance(force_keys, (str, bytes)):
        raise TypeError("force_keys must be an iterable of action keys, not a str")
    forced: set[str] = set()
    bad: list[str] = []
    by_key = {a.key.upper(): a for a in acts}
    for k in force_keys:
        if not isinstance(k, str):
            bad.append(f"{k!r} (not a str)")
        elif k.strip().upper() not in by_key:
            bad.append(f"{k!r} (matches no {symbol.strip().upper()} action)")
        elif by_key[k.strip().upper()].effective_date > as_of:
            bad.append(f"{k!r} (not yet effective at {as_of})")
        else:
            forced.add(k.strip().upper())
    if bad:
        raise ValueError("invalid force_keys: " + "; ".join(bad))
    items = list(bars)
    for b in items:  # validate shape up front so a bad bar cannot half-adjust
        _date(b)
        for f in (*_FIELDS, "v"):
            _num(_get(b, f), f)
    current = items
    applied: list[str] = []
    skipped: list[str] = []
    ambiguous: list[str] = []
    future: list[str] = []
    for a in acts:
        if a.effective_date > as_of:
            future.append(a.key)
            continue
        cls = Continuity.RAW if a.key.upper() in forced else classify_continuity(current, a, plausible_range=plausible_range)
        if cls is Continuity.RAW:
            current = _apply_one(current, a)
            applied.append(a.key)
        elif cls is Continuity.PROVIDER_ADJUSTED:
            skipped.append(a.key)
        else:
            ambiguous.append(a.key)
    out = [_rebuild(b, {}) for b in items] if current is items else current
    return BarAdjustment(out, tuple(applied), tuple(skipped), tuple(ambiguous), tuple(future))


def _apply_one(bars: list[Any], a: CorporateAction) -> list[Any]:
    out: list[Any] = []
    with localcontext() as ctx:
        ctx.prec = _PREC
        for b in bars:
            if _date(b) >= a.effective_date:
                out.append(_rebuild(b, {}))
                continue
            ch = {f: _num(_get(b, f), f) * a.old_shares / a.new_shares for f in _FIELDS}
            ch["v"] = _num(_get(b, "v"), "v") * a.new_shares / a.old_shares
            out.append(_rebuild(b, ch))
    return out


# ------------------------------------------------------------------ positions, levels, pending


class PositionAdjustment(NamedTuple):
    new_qty: int
    fractional_remainder: Decimal  # post-split shares left over, to be paid as cash in lieu; never turned into shares


def adjust_position(qty: Any, action: CorporateAction) -> PositionAdjustment:
    """Whole-share quantity after the action, by FLOOR, plus the exact fractional remainder (0 <= r < 1). qty must be a whole,
    non-negative int or Decimal (shorts and fractional input are refused rather than guessed)."""
    if _is_int(qty):
        q = int(qty)
    elif isinstance(qty, Decimal) and qty.is_finite() and qty == qty.to_integral_value():
        q = int(qty)
    else:
        raise TypeError("qty must be a whole int or Decimal")
    if q < 0:
        raise ValueError("qty must be >= 0")
    num = q * action.new_shares
    whole, rem = divmod(num, action.old_shares)
    with localcontext() as ctx:
        ctx.prec = _PREC
        frac = Decimal(rem) / Decimal(action.old_shares)
    return PositionAdjustment(whole, frac)


def adjust_price_level(price: Decimal, action: CorporateAction) -> Decimal:
    """An entry price or level on the new basis: price x old/new. Exact for terminating ratios; no rounding."""
    p = _num(price, "price")
    if not p.is_finite() or p <= 0:
        raise ValueError("price must be finite and > 0")
    with localcontext() as ctx:
        ctx.prec = _PREC
        return p * action.old_shares / action.new_shares


def pending_actions(
    actions: Iterable[CorporateAction],
    held_symbols: Iterable[str],
    today: dt.date,
    applied: Iterable[Any],
) -> list[CorporateAction]:
    """Actions effective on or before `today` for a held symbol and not yet applied; sorted by date then symbol.

    `applied` holds action keys (`CorporateAction.key`, compared case-insensitively) or the actions themselves. A future-dated
    action is never pending. Bad input raises TypeError: a bare str for held_symbols or applied, None or non-str symbols,
    unhashable or non-key `applied` items, and a `today` that is not a plain date (a datetime is refused).
    """
    if not isinstance(today, dt.date) or isinstance(today, dt.datetime):
        raise TypeError("today must be a datetime.date, not a datetime")
    if isinstance(held_symbols, (str, bytes)) or isinstance(applied, (str, bytes)):
        raise TypeError("held_symbols and applied must be collections, not a bare str")
    held: set[str] = set()
    for s in held_symbols:
        if not isinstance(s, str) or not s.strip():
            raise TypeError(f"held_symbols entries must be non-empty str, got {s!r}")
        held.add(s.strip().upper())
    done_keys: set[str] = set()
    for x in applied:
        if isinstance(x, CorporateAction):
            done_keys.add(x.key.upper())
        elif isinstance(x, str):
            done_keys.add(x.strip().upper())
        else:
            raise TypeError(f"applied entries must be action keys (str) or CorporateAction, got {type(x).__name__}")
    out = [a for a in actions if a.symbol in held and a.effective_date <= today and a.key.upper() not in done_keys]
    out.sort(key=lambda a: (a.effective_date, a.symbol))
    return out
