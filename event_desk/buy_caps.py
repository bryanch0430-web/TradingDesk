"""BUY-side quantity caps: one enum, one frozen view, one resolution step (Phase 4, critique section 6).

Pure arithmetic. No I/O, no clock, no logging, no network, no database. Every money and ratio input is a
`Decimal`; runtime floats are rejected, parsed TOML floats are converted with `Decimal(str(x))`. Every fit
comparison and every floor division in the cap modules is done EXACTLY with `fractions.Fraction` built from those
Decimals, so a 28-digit context can never round a quantity up. Recorded USD amounts are exact decimal strings or
are rounded to the cent in the stated direction (risk UP, budget DOWN).

The hook (wave 2, not built here) needs exactly one call, which never raises:

    r = evaluate(view_kwargs, caps_fn)      # view_kwargs: the TxView fields read inside the transaction
    qty = min(qty, r.qty); reject_reasons.extend(r.refusals); caps_record.update(r.record)

`caps_fn` = `combine(portfolio, risk, cash factories)`. Nothing that can raise is needed after `evaluate`: the
final-quantity risk numbers are already in `r.record` (`risk.initial_risk_usd_order`, `risk.position_risk_usd`).

Rules of `resolve(view, extra, *, required=DEFAULT_REQUIRED)` (all tested):
- `qty` = min over the base candidates in `view.base_candidates` and every extra candidate with a limit.
  It can never exceed any base candidate. A candidate with `max_qty=None` imposes no limit.
- `required` may only ADD to `DEFAULT_REQUIRED`: it must be a plain set / frozenset (no subclass) that is a
  superset of the defaults, else `BUY_CAPS_INPUT_INVALID`. Every required constraint must have a candidate in
  `extra` (else `BUY_CAPS_INPUT_INVALID: missing <names>`), and a required candidate must state a number or
  refuse (`max_qty=None` there is `BUY_CAPS_CANDIDATE_INVALID`). So no list can pass on the base caps alone.
  Exception: CORPORATE_ACTION_PENDING is refusal-only; `max_qty=None` is its valid "nothing pending" answer and
  a numeric limit is `BUY_CAPS_CANDIDATE_INVALID`. Build it with `make_corporate_action_cap`.
- `view.reserved_buy_by_symbol` must sum EXACTLY to `view.reserved_buy_total`, else `BUY_CAPS_INPUT_INVALID`.
- Whenever the final qty is < 1 the refusals end with `BUY_CAPS_ZERO_QTY: <binding name or NONE>`, so the
  refusal list is never empty at qty 0.
- Any refusal makes `qty` 0. Refusals are listed as `"CODE: text"` (UPPER_SNAKE code).
- Never raises. Malformed input of any kind becomes a named refusal: `BUY_CAPS_INPUT_INVALID` (the view, `extra`,
  `required`), `BUY_CAPS_CANDIDATE_INVALID` (one candidate), `BUY_CAPS_ERROR: <ExceptionTypeName>`.
- The binding constraint is chosen AFTER the minimum: among the constraints whose value equals the minimum
  (or, when there are refusals, among the refusing constraints), the first one in `TIE_ORDER` wins.
  `binding` is None only when no valid constraint can be named.
- With a RISK_BUDGET candidate, the record carries the planned loss at the FINAL qty, from that candidate's
  detail (`risk_per_share_usd`, `held_qty`), rounded UP to the cent. Unusable detail, or more than one RISK_BUDGET
  candidate: "INVALID" and the BUY is refused (`RISK_SIZING_INPUT_INVALID`).
- `record` is a flat dict whose keys are str and whose values are str or int (JSON-safe).

TIE_ORDER rationale: hard refusals first, then account-wide funding, then book-wide exposure, then the
per-symbol cap, then the per-trade risk budget, and the model's own request last, so that whenever a cap equals
the requested size the cap is the one recorded.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, fields
from decimal import Decimal
from enum import Enum
from fractions import Fraction
from types import MappingProxyType

RECORD_VERSION = 2
MAX_ABS = Decimal(10) ** 15  # any money / quantity input above this magnitude is treated as invalid
_CODE_RE = re.compile(r"^[A-Z][A-Z0-9_]*$")
_REFUSAL_RE = re.compile(r"^[A-Z][A-Z0-9_]*: \S")
_DEC_RE = re.compile(r"-?[0-9]+(\.[0-9]+)?", re.ASCII)
MAX_DEC_STR_LEN = 200  # real values: 28-digit Decimals no larger than 1e15, well under 100 characters


class BindingConstraint(str, Enum):
    # existing caps (store.reserve_and_create_order)
    REQUESTED_SIZE_PCT = "REQUESTED_SIZE_PCT"
    PROPOSED_QTY = "PROPOSED_QTY"
    AVAILABLE_FUNDS = "AVAILABLE_FUNDS"
    SYMBOL_CAP = "SYMBOL_CAP"
    # item 1
    PORTFOLIO_GROSS = "PORTFOLIO_GROSS"
    PORTFOLIO_GROUP = "PORTFOLIO_GROUP"
    OPPOSITE_DIRECTION_CONFLICT = "OPPOSITE_DIRECTION_CONFLICT"
    # item 2
    RISK_BUDGET = "RISK_BUDGET"
    # item 3
    CASH = "CASH"
    # item 8 (refusal only)
    CORPORATE_ACTION_PENDING = "CORPORATE_ACTION_PENDING"


BC = BindingConstraint

TIE_ORDER: tuple[BindingConstraint, ...] = (
    BC.CORPORATE_ACTION_PENDING,
    BC.OPPOSITE_DIRECTION_CONFLICT,
    BC.CASH,
    BC.AVAILABLE_FUNDS,
    BC.PORTFOLIO_GROSS,
    BC.PORTFOLIO_GROUP,
    BC.SYMBOL_CAP,
    BC.RISK_BUDGET,
    BC.PROPOSED_QTY,
    BC.REQUESTED_SIZE_PCT,
)
_RANK = {c: i for i, c in enumerate(TIE_ORDER)}

BASE_CONSTRAINTS = frozenset({BC.REQUESTED_SIZE_PCT, BC.PROPOSED_QTY, BC.AVAILABLE_FUNDS, BC.SYMBOL_CAP})
REQUIRED_BASE = frozenset({BC.REQUESTED_SIZE_PCT, BC.AVAILABLE_FUNDS, BC.SYMBOL_CAP})
DEFAULT_REQUIRED = frozenset({BC.PORTFOLIO_GROSS, BC.PORTFOLIO_GROUP, BC.RISK_BUDGET, BC.CASH, BC.CORPORATE_ACTION_PENDING})
# refusal-only constraints: the valid "nothing to report" answer is max_qty=None; a numeric limit is invalid
REFUSAL_ONLY = frozenset({BC.CORPORATE_ACTION_PENDING})
# A VALID explicit refusal under the key answers for these required caps too, so they are not also reported as missing
# (the portfolio module returns a single refusal: OPPOSITE_DIRECTION_CONFLICT, or PORTFOLIO_GROSS for config / input /
# error; qty is 0 because the refusal stands). A no-limit or invalid candidate under the key covers nothing.
REFUSAL_COVERS = MappingProxyType(
    {
        BC.OPPOSITE_DIRECTION_CONFLICT: frozenset({BC.PORTFOLIO_GROSS, BC.PORTFOLIO_GROUP}),
        BC.PORTFOLIO_GROSS: frozenset({BC.PORTFOLIO_GROUP}),
    }
)

INPUT_INVALID = "BUY_CAPS_INPUT_INVALID"
CANDIDATE_INVALID = "BUY_CAPS_CANDIDATE_INVALID"
ERROR = "BUY_CAPS_ERROR"
ZERO_QTY = "BUY_CAPS_ZERO_QTY"
CORPORATE_ACTION = "CORPORATE_ACTION_PENDING"
RISK_INPUT_INVALID = "RISK_SIZING_INPUT_INVALID"
# detail keys a RISK_BUDGET candidate must carry so the final-qty risk can be recorded by `resolve`
RISK_DETAIL_PER_SHARE = "risk_per_share_usd"
RISK_DETAIL_HELD = "held_qty"


# ---------------------------------------------------------------- boundary and exact helpers (shared)


def as_decimal(value: object, *, allow_float: bool = False) -> Decimal | None:
    """A finite Decimal with |x| <= MAX_ABS, or None. bool is never a number; str is never accepted.

    `allow_float=True` converts a float with `Decimal(str(x))` (for parsed TOML numbers only).
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        d = value
    elif isinstance(value, int):
        if abs(value) > 10**15:
            return None
        d = Decimal(value)
    elif isinstance(value, float) and allow_float:
        d = Decimal(str(value))
    else:
        return None
    if not d.is_finite() or abs(d) > MAX_ABS:
        return None
    return d


def dec_str(value: object) -> str:
    """str() of a finite Decimal, otherwise "INVALID" (never raises)."""
    d = as_decimal(value)
    return str(d) if d is not None else "INVALID"


def _digits_str(n: int, places: int) -> str:
    """n * 10**-places as an exact plain decimal string: digits only, never exponent form."""
    digits = str(abs(n))
    if places > 0:
        digits = digits.rjust(places + 1, "0")
        digits = f"{digits[:-places]}.{digits[-places:]}"
    return f"-{digits}" if n < 0 else digits


def exact_str(f: Fraction) -> str:
    """Exact decimal string of a Fraction whose denominator is 2^a * 5^b (always true for Decimal arithmetic
    with x, +, - and division by powers of ten). Otherwise a 12-place value rounded toward zero, prefixed "~"."""
    d, a, b = f.denominator, 0, 0
    while d % 2 == 0:
        d //= 2
        a += 1
    while d % 5 == 0:
        d //= 5
        b += 1
    if d != 1:
        n = abs(f.numerator) * 10**12 // f.denominator
        return "~" + _digits_str(-n if f < 0 else n, 12)
    k = max(a, b)
    return _digits_str(f.numerator * 10**k // f.denominator, k)


def cent_up(f: Fraction) -> str:
    return _digits_str(math.ceil(f * 100), 2)


def cent_down(f: Fraction) -> str:
    return _digits_str(math.floor(f * 100), 2)


def parse_dec_str(s: object) -> Decimal | None:
    """Strict parse of a plain decimal string ("-12.5"); None for anything else (NaN, exponents, spaces).
    Accepts every string `exact_str` / `cent_up` / `cent_down` produce for real inputs (exact: Decimal(str)).
    Longer than MAX_DEC_STR_LEN is refused before any parsing, so a hostile detail string costs nothing."""
    if type(s) is not str or len(s) > MAX_DEC_STR_LEN or not _DEC_RE.fullmatch(s):
        return None
    return Decimal(s)


@dataclass(frozen=True)
class ConfigInvalid:
    """A config section that cannot be used. A factory given this returns a refusal candidate."""

    code: str
    text: str

    @property
    def reason(self) -> str:
        return f"{self.code}: {self.text}"


def config_number(section: Mapping, key: str, *, lo: Decimal, hi: Decimal, lo_inclusive: bool = False, integer: bool = False) -> Decimal | int | str:
    """Read one required number from a parsed TOML table. Returns the value, or a problem string."""
    if key not in section:
        return f"missing key {key!r}"
    raw = section[key]
    if integer:
        if type(raw) is not int:
            return f"{key!r} must be an integer"
        val = Decimal(raw)
    else:
        val = as_decimal(raw, allow_float=True)
        if val is None:
            return f"{key!r} must be a finite number"
    ok_lo = val >= lo if lo_inclusive else val > lo
    if not ok_lo or val > hi:
        bound = "[" if lo_inclusive else "("
        return f"{key!r}={val} outside {bound}{lo}, {hi}]"
    return int(val) if integer else val


def unknown_keys(section: Mapping, allowed: frozenset[str]) -> str | None:
    extra = sorted(str(k) for k in section if k not in allowed)
    return f"unknown key(s) {', '.join(extra)}" if extra else None


def _tname(x: object) -> str:
    try:
        n = type(x).__name__
        return n if type(n) is str else "object"
    except Exception:
        return "object"


# ---------------------------------------------------------------- the interface


def _freeze(m: object) -> object:
    return MappingProxyType(dict(m)) if isinstance(m, Mapping) else m


@dataclass(frozen=True)
class TxView:
    """Immutable view built by the store from rows read inside the reservation transaction."""

    symbol: str
    sizing_price: Decimal
    nlv: Decimal
    held_qty: Decimal
    reserved_buy_total: Decimal
    reserved_buy_by_symbol: Mapping[str, Decimal]
    base_candidates: Mapping[BindingConstraint, int]  # the existing caps as whole shares

    def __post_init__(self) -> None:
        object.__setattr__(self, "reserved_buy_by_symbol", _freeze(self.reserved_buy_by_symbol))
        object.__setattr__(self, "base_candidates", _freeze(self.base_candidates))


_VIEW_FIELDS = tuple(f.name for f in fields(TxView))


@dataclass(frozen=True)
class CapCandidate:
    """One limit from one source. `max_qty=None` = no limit; `refusal` ("CODE: text") => qty 0.

    `constraint=None` is allowed only on a refusal that cannot be attributed (made by `combine` for a failing
    source); it refuses but never names the binding constraint.
    """

    constraint: BindingConstraint | None
    max_qty: int | None
    refusal: str | None = None
    detail: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "detail", _freeze(self.detail))

    @classmethod
    def limit(cls, constraint: BindingConstraint, max_qty: int, detail: Mapping[str, str] | None = None) -> CapCandidate:
        return cls(constraint, max_qty, None, detail or {})

    @classmethod
    def refuse(cls, constraint: BindingConstraint, code: str, text: str, detail: Mapping[str, str] | None = None) -> CapCandidate:
        if not isinstance(code, str) or not _CODE_RE.match(code):
            raise ValueError(f"refusal code must be UPPER_SNAKE, got {code!r}")
        return cls(constraint, 0, f"{code}: {text}", detail or {})


BuyCapsFn = Callable[[TxView], Sequence[CapCandidate]]


@dataclass(frozen=True)
class Resolution:
    qty: int
    binding: BindingConstraint | None
    refusals: tuple[str, ...]
    record_items: tuple[tuple[str, str | int], ...]

    @property
    def record(self) -> dict[str, str | int]:
        """A fresh flat dict (str keys; str or int values) on every access."""
        return dict(self.record_items)

    @property
    def binding_name(self) -> str:
        return self.binding.value if self.binding is not None else "NONE"


def _unattributed(text: str) -> CapCandidate:
    return CapCandidate(None, 0, text, {})


def combine(*fns: BuyCapsFn) -> BuyCapsFn:
    """One callable returning every source's candidates, in order. It never raises for a failing source:
    an exception becomes `BUY_CAPS_ERROR: <ExceptionTypeName>` (no message text); a return value that is not a
    list or tuple, or an item that is not a CapCandidate, becomes `BUY_CAPS_CANDIDATE_INVALID`."""

    def _all(view: TxView) -> tuple[CapCandidate, ...]:
        out: list[CapCandidate] = []
        for i, fn in enumerate(fns):
            try:
                got = fn(view)
                if not isinstance(got, (list, tuple)):
                    out.append(_unattributed(f"{CANDIDATE_INVALID}: source #{i} returned {_tname(got)}, not a list"))
                    continue
                for c in tuple(got):
                    if isinstance(c, CapCandidate):
                        out.append(c)
                    else:
                        out.append(_unattributed(f"{CANDIDATE_INVALID}: source #{i} returned a {_tname(c)}"))
            except Exception as exc:
                out.append(_unattributed(f"{ERROR}: {_tname(exc)}"))
        return tuple(out)

    return _all


# ---------------------------------------------------------------- resolve


def _view_problems(view: TxView) -> list[str]:
    p: list[str] = []
    if type(view.symbol) is not str or not view.symbol.strip():
        p.append("symbol")
    for name, positive in (("sizing_price", True), ("nlv", True), ("held_qty", False), ("reserved_buy_total", False)):
        d = as_decimal(getattr(view, name)) if isinstance(getattr(view, name), Decimal) else None
        if d is None or (d <= 0 if positive else d < 0):
            p.append(name)
    rb = view.reserved_buy_by_symbol
    if not isinstance(rb, Mapping):
        p.append("reserved_buy_by_symbol")
    else:
        total = Fraction(0)
        for k, v in rb.items():
            d = as_decimal(v) if isinstance(v, Decimal) else None
            if type(k) is not str or d is None or d < 0:
                p.append("reserved_buy_by_symbol")
                break
            total += Fraction(d)
        else:
            rt = view.reserved_buy_total
            if isinstance(rt, Decimal) and as_decimal(rt) is not None and total != Fraction(rt):
                p.append("reserved_buy_by_symbol does not sum exactly to reserved_buy_total")
    return p


def _base_problems(base: object) -> tuple[list[str], dict[BindingConstraint, int]]:
    if not isinstance(base, Mapping) or not base:
        return ["base_candidates missing"], {}
    good: dict[BindingConstraint, int] = {}
    p: list[str] = []
    for k, v in base.items():
        if not isinstance(k, BindingConstraint) or k not in BASE_CONSTRAINTS:
            p.append("base_candidates has a non-base key")
        elif type(v) is not int or v < 0:
            p.append(f"base_candidates[{k.value}] is not a whole share count >= 0")
        else:
            good[k] = v
    missing = sorted(c.value for c in REQUIRED_BASE if c not in good)
    if missing and not p:
        p.append(f"base_candidates missing {', '.join(missing)}")
    return p, good


def _required_problem(required: object) -> str | None:
    """`required` may only ADD to DEFAULT_REQUIRED: an exact set / frozenset (no subclass) that is a superset."""
    if type(required) not in (frozenset, set):
        return f"required must be a plain set or frozenset, got {_tname(required)}"
    for c in required:  # type: ignore[union-attr]
        if not isinstance(c, BindingConstraint) or c in BASE_CONSTRAINTS:
            return "required may only name non-base BindingConstraint members"
    if not DEFAULT_REQUIRED <= required:  # type: ignore[operator]
        missing = sorted(c.value for c in DEFAULT_REQUIRED - required)  # type: ignore[operator]
        return f"required may only add to the defaults; it drops {', '.join(missing)}"
    return None


def _detail_ok(detail: object) -> bool:
    return isinstance(detail, Mapping) and all(type(k) is str and type(v) is str for k, v in detail.items())


def _error(text: str) -> Resolution:
    zero = f"{ZERO_QTY}: NONE"
    items: tuple[tuple[str, str | int], ...] = (
        ("v", RECORD_VERSION),
        ("qty", 0),
        ("binding", "NONE"),
        ("refusal_count", 2),
        ("refusal.0", text),
        ("refusal.1", zero),
    )
    return Resolution(0, None, (text, zero), items)


def resolve(view: TxView, extra: Sequence[CapCandidate], *, required: frozenset[BindingConstraint] = DEFAULT_REQUIRED) -> Resolution:
    """qty = min(all candidates); binding named after the min by TIE_ORDER; never raises (see module doc)."""
    try:
        return _resolve(view, extra, required)
    except Exception as exc:  # belt and braces: resolve must be total
        return _error(f"{ERROR}: {_tname(exc)}")


def evaluate(view_kwargs: Mapping, caps_fn: BuyCapsFn, *, required: frozenset[BindingConstraint] = DEFAULT_REQUIRED) -> Resolution:
    """The hook's single entry point. Builds the TxView, runs `caps_fn` through `combine`, resolves.

    Never raises for any Python objects passed (except BaseException such as KeyboardInterrupt), and never
    returns qty > 0 unless every required cap produced a valid, non-refusing candidate.
    """
    try:
        try:
            if not isinstance(view_kwargs, Mapping):
                return _error(f"{INPUT_INVALID}: view fields must be a mapping, got {_tname(view_kwargs)}")
            kw = {}
            for name in _VIEW_FIELDS:
                if name not in view_kwargs:
                    return _error(f"{INPUT_INVALID}: view field {name} missing")
                kw[name] = view_kwargs[name]
            view = TxView(**kw)
        except Exception as exc:
            return _error(f"{INPUT_INVALID}: view could not be built ({_tname(exc)})")
        if not callable(caps_fn):
            return _error(f"{INPUT_INVALID}: caps_fn is not callable ({_tname(caps_fn)})")
        return resolve(view, combine(caps_fn)(view), required=required)
    except Exception as exc:
        return _error(f"{ERROR}: {_tname(exc)}")


def _risk_numbers(risk: list[CapCandidate]) -> tuple[Fraction, Fraction] | None:
    """(risk per share, held qty) from the single RISK_BUDGET candidate's detail, or None if unusable."""
    if len(risk) != 1 or not _detail_ok(risk[0].detail):
        return None
    per = parse_dec_str(risk[0].detail.get(RISK_DETAIL_PER_SHARE))
    held = parse_dec_str(risk[0].detail.get(RISK_DETAIL_HELD))
    if per is None or held is None or per <= 0 or held < 0:
        return None
    return Fraction(per), Fraction(held)


def _resolve(view: TxView, extra: Sequence[CapCandidate], required: object) -> Resolution:
    rec: dict[str, str | int] = {"v": RECORD_VERSION}
    refusals: list[str] = []
    refusing: list[BindingConstraint] = []
    limits: list[tuple[BindingConstraint, int]] = []

    if not isinstance(view, TxView):
        return _error(f"{INPUT_INVALID}: view is not a TxView ({_tname(view)})")
    rec["symbol"] = view.symbol if type(view.symbol) is str else "INVALID"
    for name in ("sizing_price", "nlv", "held_qty", "reserved_buy_total"):
        rec[name] = dec_str(getattr(view, name))

    problems = _view_problems(view)
    base_p, base = _base_problems(view.base_candidates)
    problems += base_p
    req_p = _required_problem(required)
    if req_p:
        problems.append(req_p)
    for p in problems:
        refusals.append(f"{INPUT_INVALID}: {p}")
    for c, v in base.items():
        limits.append((c, v))
        rec[f"cand.{c.value}"] = v

    cands: tuple = ()
    if isinstance(extra, (list, tuple)):
        cands = tuple(extra)
    else:
        refusals.append(f"{INPUT_INVALID}: extra must be a list or tuple, got {_tname(extra)}")

    req_set: frozenset = frozenset(required) if req_p is None else DEFAULT_REQUIRED  # type: ignore[arg-type]
    present: set[BindingConstraint] = set()
    covered: set[BindingConstraint] = set()  # required caps answered by a valid explicit refusal (REFUSAL_COVERS)
    risk: list[CapCandidate] = []
    seen: dict[BindingConstraint, int] = {}
    for i, c in enumerate(cands):
        if not isinstance(c, CapCandidate):
            refusals.append(f"{CANDIDATE_INVALID}: #{i} is not a CapCandidate ({_tname(c)})")
            continue
        con = c.constraint
        if con is None and type(c.refusal) is str and _REFUSAL_RE.match(c.refusal):
            refusals.append(c.refusal)  # unattributed refusal from `combine`
            continue
        if not isinstance(con, BindingConstraint):
            refusals.append(f"{CANDIDATE_INVALID}: #{i} constraint is not a BindingConstraint")
            continue
        if con in BASE_CONSTRAINTS:
            refusals.append(f"{CANDIDATE_INVALID}: #{i} uses base constraint {con.value}")
            continue
        present.add(con)
        if con is BC.RISK_BUDGET:
            risk.append(c)
        seen[con] = seen.get(con, 0) + 1
        tag = con.value if seen[con] == 1 else f"{con.value}#{seen[con]}"
        if not _detail_ok(c.detail):
            refusals.append(f"{CANDIDATE_INVALID}: #{i} ({con.value}) detail must map str to str")
            refusing.append(con)
            rec[f"cand.{tag}"] = "INVALID"
            continue
        for k, v in c.detail.items():
            rec[f"detail.{tag}.{k}"] = v
        if c.refusal is not None:
            if type(c.refusal) is str and _REFUSAL_RE.match(c.refusal):
                refusals.append(c.refusal)
                rec[f"cand.{tag}"] = "REFUSED"
                covered |= REFUSAL_COVERS.get(con, frozenset())
            else:
                refusals.append(f"{CANDIDATE_INVALID}: #{i} ({con.value}) refusal is not 'CODE: text'")
                rec[f"cand.{tag}"] = "INVALID"
            refusing.append(con)
            continue
        mq = c.max_qty
        if con in REFUSAL_ONLY and mq is not None:
            refusals.append(f"{CANDIDATE_INVALID}: #{i} ({con.value}) is refusal-only and must not state a limit")
            refusing.append(con)
            rec[f"cand.{tag}"] = "INVALID"
            continue
        if mq is None and con in req_set and con not in REFUSAL_ONLY:
            refusals.append(f"{CANDIDATE_INVALID}: #{i} ({con.value}) is a required cap and must state a number or refuse")
            refusing.append(con)
            rec[f"cand.{tag}"] = "INVALID"
            continue
        if mq is None:
            rec.setdefault(f"cand.{con.value}", "NO_LIMIT")
            if tag != con.value:
                rec[f"cand.{tag}"] = "NO_LIMIT"
            continue
        if type(mq) is not int or mq < 0:
            refusals.append(f"{CANDIDATE_INVALID}: #{i} ({con.value}) max_qty must be an int >= 0 or None")
            refusing.append(con)
            rec[f"cand.{tag}"] = "INVALID"
            continue
        limits.append((con, mq))
        prev = rec.get(f"cand.{con.value}")
        if type(prev) is int:
            rec[f"cand.{con.value}"] = min(prev, mq)
        elif prev is None or prev == "NO_LIMIT":
            rec[f"cand.{con.value}"] = mq
        if tag != con.value:
            rec[f"cand.{tag}"] = mq

    if req_p is None:
        missing = sorted(c.value for c in req_set if c not in present and c not in covered)
        if missing:
            refusals.append(f"{INPUT_INVALID}: missing {', '.join(missing)}")

    binding: BindingConstraint | None
    if refusals:
        qty = 0
        binding = min(refusing, key=_RANK.__getitem__) if refusing else None
    else:
        qty = min(v for _, v in limits)  # REQUIRED_BASE guarantees at least three limits
        binding = min((c for c, v in limits if v == qty), key=_RANK.__getitem__)

    if risk:
        nums = _risk_numbers(risk)
        if nums is None:
            rec["risk.initial_risk_usd_order"] = "INVALID"
            rec["risk.position_risk_usd"] = "INVALID"
            if not refusals:
                refusals.append(f"{RISK_INPUT_INVALID}: risk detail unusable, final risk cannot be recorded")
                qty, binding = 0, BC.RISK_BUDGET
        else:
            per, held = nums
            rec["risk.initial_risk_usd_order"] = cent_up(per * qty)
            rec["risk.position_risk_usd"] = cent_up(per * (held + qty))

    if qty < 1:  # a hook that only reads refusals can never create a 0-share order
        refusals.append(f"{ZERO_QTY}: {binding.value if binding is not None else 'NONE'}")
    rec["qty"] = qty
    rec["binding"] = binding.value if binding is not None else "NONE"
    rec["refusal_count"] = len(refusals)
    for i, r in enumerate(refusals):
        rec[f"refusal.{i}"] = r
    return Resolution(qty, binding, tuple(refusals), tuple(rec.items()))


def make_corporate_action_cap(pending_keys_for_symbol: Sequence[str] | None) -> BuyCapsFn:
    """CORPORATE_ACTION_PENDING source. Never raises. The hook computes the keys (no corporate_actions import here).

    - empty list / tuple      -> valid no-limit candidate (nothing pending)
    - non-empty list / tuple  -> refusal `CORPORATE_ACTION_PENDING: <keys>`
    - None or anything malformed (not a list / tuple, a non-str or empty key) -> refusal `BUY_CAPS_INPUT_INVALID`
      (unknown status = refuse)
    """
    con = BC.CORPORATE_ACTION_PENDING
    try:
        if pending_keys_for_symbol is None:
            out = CapCandidate.refuse(con, INPUT_INVALID, "corporate action status unknown")
        elif type(pending_keys_for_symbol) not in (list, tuple):
            out = CapCandidate.refuse(con, INPUT_INVALID, f"corporate action keys malformed ({_tname(pending_keys_for_symbol)})")
        else:
            keys = tuple(pending_keys_for_symbol)
            if any(type(k) is not str or not k.strip() for k in keys):
                out = CapCandidate.refuse(con, INPUT_INVALID, "corporate action keys malformed")
            elif keys:
                out = CapCandidate.refuse(con, CORPORATE_ACTION, ", ".join(keys)[:300])
            else:
                out = CapCandidate(con, None, None, {})
    except Exception as exc:
        out = CapCandidate.refuse(con, ERROR, _tname(exc))
    frozen = (out,)

    def _caps(view: TxView) -> tuple[CapCandidate, ...]:
        return frozen

    return _caps
