"""Portfolio hard limits for a BUY (Phase 4 item 1, ruling R4). Pure arithmetic, Decimal inputs, exact math.

Three explicit steps; only the last one runs inside the reservation transaction:
1. `correlations(config, returns_by_symbol)` -> `CorrelationTable`   (pre-step: Spearman over daily returns)
2. `build_groups(config, table)` -> `GroupIndex`                     (pre-step: who is NOT grouped with whom)
3. `make_portfolio_caps(config, PortfolioInputs(held, groups))` -> callable(TxView) -> candidates
   (arithmetic only: no file, network, clock or logging; reservations, NLV and price are read from the view)

Exposure (leverage-adjusted gross; an inverse fund ADDS to gross, it never nets). All sums, limits and floors are
exact `fractions.Fraction` arithmetic built from the Decimal inputs (no 28-digit rounding):
    held line   |qty| * close * |leverage|
                no usable close  -> price max(avg_cost, stale_close), leverage max(|leverage|, unknown_leverage),
                                    flagged PRICED_FROM_AVG_COST
                no usable close and no usable avg_cost -> price = the largest usable price in the book (held
                                    closes, avg costs, stale closes and the candidate's sizing price), leverage as
                                    above, flagged PRICED_FROM_FALLBACK. Never dropped, never a refusal (R4).
    reserved    reserved BUY notional (from the view) * |leverage|
    a symbol not in `[[etf]]` uses `unknown_leverage` (flagged UNKNOWN_LEVERAGE)
Caps on the candidate (each additional share adds sizing_price * |leverage of candidate|):
    PORTFOLIO_GROSS   gross_now + q * px * lev  <=  nlv * max_gross_x
    PORTFOLIO_GROUP   group_now + q * px * lev  <=  nlv * max_group_gross_x
                      group = symbols grouped with the candidate (incl. itself)
Exactly at a limit passes. q < 1 is a refusal (`PORTFOLIO_GROSS_LIMIT` / `PORTFOLIO_GROUP_LIMIT`).
Grouping: a symbol is grouped with the candidate unless the pair is known, the two share no static group, and
the pair's Spearman |rho| is strictly below `corr_threshold`. So |rho| at the threshold, an unknown pair, a series
that is too short, and a symbol absent from the table all count as GROUPED (conservative).
Opposite direction: `OPPOSITE_DIRECTION_CONFLICT` when the candidate is in an opposite pair with a symbol that has
a non-zero held qty OR an active BUY reservation. Held qty is what counts, so a pending sale does not clear it.
Opposite pairs are DERIVED from `[[etf]]`: every LONG x SHORT combination within one `theme`.
`[portfolio_limits.opposite_pairs]` can only ADD pairs (an empty table never disables the derived ones).
Consistency: the held book's quantity of the candidate (0 if absent) must equal `view.held_qty` exactly, else
`PORTFOLIO_INPUT_INVALID` (the reserved by-symbol map is checked against the total by `buy_caps.resolve`).
Other refusals: `PORTFOLIO_CONFIG_INVALID`, `PORTFOLIO_INPUT_INVALID` (malformed inputs, e.g. a held quantity
that is not a finite Decimal), `PORTFOLIO_LIMITS_ERROR` (unexpected error in the factory callable).

Config (no defaults, no on/off switch; ruling R6). Section `[portfolio_limits]`, all keys required, no others:
    max_gross_x             number, 0 < x <= 10      leverage-adjusted gross / NLV
    max_group_gross_x       number, 0 < x <= 10      leverage-adjusted gross of one group / NLV
    corr_threshold          number, 0 < x <= 1       applied to |rho|
    corr_lookback_returns   integer, 20..252         last N returns of each series (60 = the 60-day window)
    corr_min_returns        integer, 10..lookback    fewer overlapping returns -> pair unknown -> grouped
    unknown_leverage        integer, 1..5
    [portfolio_limits.groups]          name = ["SYM", ...]   static groups (may be an empty table)
    [portfolio_limits.opposite_pairs]  name = ["A", "B"]     exactly two distinct symbols (may be empty)
Group and pair symbols must be in the `[[etf]]` universe (symbol, integer leverage 1..5, side LONG / SHORT,
non-empty theme).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal, localcontext
from fractions import Fraction
from types import MappingProxyType

from event_desk.buy_caps import (
    BindingConstraint,
    BuyCapsFn,
    CapCandidate,
    ConfigInvalid,
    TxView,
    as_decimal,
    config_number,
    exact_str,
    unknown_keys,
)

SECTION = "portfolio_limits"
CONFIG_INVALID = "PORTFOLIO_CONFIG_INVALID"
INPUT_INVALID = "PORTFOLIO_INPUT_INVALID"
GROSS_LIMIT = "PORTFOLIO_GROSS_LIMIT"
GROUP_LIMIT = "PORTFOLIO_GROUP_LIMIT"
OPPOSITE = "OPPOSITE_DIRECTION_CONFLICT"
ERROR = "PORTFOLIO_LIMITS_ERROR"
FLAG_AVG_COST = "PRICED_FROM_AVG_COST"
FLAG_UNKNOWN_LEVERAGE = "UNKNOWN_LEVERAGE"
FLAG_FALLBACK = "PRICED_FROM_FALLBACK"

_GROSS = BindingConstraint.PORTFOLIO_GROSS
_GROUP = BindingConstraint.PORTFOLIO_GROUP
_OPP = BindingConstraint.OPPOSITE_DIRECTION_CONFLICT
_SCALARS = frozenset({"max_gross_x", "max_group_gross_x", "corr_threshold", "corr_lookback_returns", "corr_min_returns", "unknown_leverage"})
_KEYS = _SCALARS | {"groups", "opposite_pairs"}
_SIDES = {"long": "LONG", "bull": "LONG", "short": "SHORT", "bear": "SHORT", "inverse": "SHORT"}


@dataclass(frozen=True)
class Fund:
    symbol: str
    leverage: int
    side: str  # "LONG" or "SHORT"
    theme: str


@dataclass(frozen=True)
class PortfolioConfig:
    max_gross_x: Decimal
    max_group_gross_x: Decimal
    corr_threshold: Decimal
    corr_lookback_returns: int
    corr_min_returns: int
    unknown_leverage: int
    funds: Mapping[str, Fund]
    groups: Mapping[str, frozenset[str]]
    opposite_pairs: tuple[frozenset[str], ...]


# ---------------------------------------------------------------- config


def _universe(cfg: Mapping) -> dict[str, Fund] | str:
    etfs = cfg.get("etf")
    if not isinstance(etfs, list) or not etfs:
        return "missing [[etf]] universe"
    funds: dict[str, Fund] = {}
    for e in etfs:
        if not isinstance(e, Mapping):
            return "an [[etf]] entry is not a table"
        sym, lev, side = e.get("symbol"), e.get("leverage"), e.get("side")
        if not isinstance(sym, str) or not sym.strip():
            return "an [[etf]] entry has no symbol"
        if sym in funds:
            return f"duplicate [[etf]] symbol {sym}"
        if type(lev) is not int or not 1 <= lev <= 5:
            return f"[[etf]] {sym} leverage must be an integer 1..5"
        norm = _SIDES.get(side.strip().lower()) if isinstance(side, str) else None
        if norm is None:
            return f"[[etf]] {sym} side must be LONG or SHORT"
        theme = e.get("theme")
        if not isinstance(theme, str) or not theme.strip():
            return f"[[etf]] {sym} theme must be a non-empty string"
        funds[sym] = Fund(sym, lev, norm, theme.strip())
    return funds


def derived_opposite_pairs(funds: Mapping[str, Fund]) -> set[frozenset[str]]:
    """Every LONG x SHORT combination within one theme of the [[etf]] universe."""
    by_theme: dict[str, dict[str, list[str]]] = {}
    for f in funds.values():
        by_theme.setdefault(f.theme, {"LONG": [], "SHORT": []})[f.side].append(f.symbol)
    return {frozenset((a, b)) for sides in by_theme.values() for a in sides["LONG"] for b in sides["SHORT"]}


def _symbol_lists(table: object, name: str, funds: Mapping[str, Fund], *, pair: bool) -> dict[str, frozenset[str]] | str:
    if not isinstance(table, Mapping):
        return f"[{SECTION}.{name}] must be a table"
    out: dict[str, frozenset[str]] = {}
    for key, syms in table.items():
        if not isinstance(syms, list) or not syms or not all(isinstance(s, str) for s in syms):
            return f"[{SECTION}.{name}] {key} must be a non-empty list of symbols"
        if len(set(syms)) != len(syms):
            return f"[{SECTION}.{name}] {key} repeats a symbol"
        if pair and len(syms) != 2:
            return f"[{SECTION}.{name}] {key} must name exactly two symbols"
        missing = sorted(s for s in syms if s not in funds)
        if missing:
            return f"[{SECTION}.{name}] {key} names symbols outside [[etf]]: {', '.join(missing)}"
        out[str(key)] = frozenset(syms)
    return out


def load_config(cfg: dict) -> PortfolioConfig | ConfigInvalid:
    """Read `[portfolio_limits]` (and the `[[etf]]` universe) from an already-parsed TOML dict. Never raises."""
    try:
        if not isinstance(cfg, Mapping):
            return ConfigInvalid(CONFIG_INVALID, "config is not a table")
        sec = cfg.get(SECTION)
        if not isinstance(sec, Mapping):
            return ConfigInvalid(CONFIG_INVALID, f"missing section [{SECTION}]")
        bad = unknown_keys(sec, _KEYS)
        if bad:
            return ConfigInvalid(CONFIG_INVALID, bad)
        funds = _universe(cfg)
        if isinstance(funds, str):
            return ConfigInvalid(CONFIG_INVALID, funds)
        ten = Decimal(10)
        vals = {
            "max_gross_x": config_number(sec, "max_gross_x", lo=Decimal(0), hi=ten),
            "max_group_gross_x": config_number(sec, "max_group_gross_x", lo=Decimal(0), hi=ten),
            "corr_threshold": config_number(sec, "corr_threshold", lo=Decimal(0), hi=Decimal(1)),
            "corr_lookback_returns": config_number(sec, "corr_lookback_returns", lo=Decimal(20), hi=Decimal(252), lo_inclusive=True, integer=True),
            "unknown_leverage": config_number(sec, "unknown_leverage", lo=Decimal(1), hi=Decimal(5), lo_inclusive=True, integer=True),
        }
        for v in vals.values():
            if isinstance(v, str):
                return ConfigInvalid(CONFIG_INVALID, v)
        mr = config_number(sec, "corr_min_returns", lo=Decimal(10), hi=Decimal(vals["corr_lookback_returns"]), lo_inclusive=True, integer=True)
        if isinstance(mr, str):
            return ConfigInvalid(CONFIG_INVALID, mr)
        for name in ("groups", "opposite_pairs"):
            if name not in sec:
                return ConfigInvalid(CONFIG_INVALID, f"missing table [{SECTION}.{name}] (it may be empty)")
        groups = _symbol_lists(sec["groups"], "groups", funds, pair=False)
        if isinstance(groups, str):
            return ConfigInvalid(CONFIG_INVALID, groups)
        pairs = _symbol_lists(sec["opposite_pairs"], "opposite_pairs", funds, pair=True)
        if isinstance(pairs, str):
            return ConfigInvalid(CONFIG_INVALID, pairs)
        return PortfolioConfig(
            max_gross_x=vals["max_gross_x"],
            max_group_gross_x=vals["max_group_gross_x"],
            corr_threshold=vals["corr_threshold"],
            corr_lookback_returns=vals["corr_lookback_returns"],
            corr_min_returns=mr,
            unknown_leverage=vals["unknown_leverage"],
            funds=MappingProxyType(funds),
            groups=MappingProxyType(groups),
            opposite_pairs=tuple(sorted(derived_opposite_pairs(funds) | set(pairs.values()), key=lambda p: tuple(sorted(p)))),
        )  # type: ignore[arg-type]
    except Exception as exc:
        return ConfigInvalid(CONFIG_INVALID, f"unreadable ({type(exc).__name__})")


# ---------------------------------------------------------------- pre-step 1: correlations


@dataclass(frozen=True)
class CorrelationTable:
    symbols: frozenset[str]  # symbols with a usable return series
    rho: Mapping[frozenset[str], Decimal | None]  # None = too little overlap / degenerate

    def __post_init__(self) -> None:
        if isinstance(self.rho, Mapping):
            object.__setattr__(self, "rho", MappingProxyType(dict(self.rho)))


def _ranks(xs: list[Decimal]) -> list[Decimal]:
    order = sorted(range(len(xs)), key=lambda i: xs[i])
    ranks = [Decimal(0)] * len(xs)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and xs[order[j + 1]] == xs[order[i]]:
            j += 1
        avg = Decimal(i + j) / 2 + 1
        for k in range(i, j + 1):
            ranks[order[k]] = avg
        i = j + 1
    return ranks


def spearman(x: Mapping, y: Mapping, min_obs: int) -> Decimal | None:
    """Spearman rank correlation (Decimal) over the dates both series share; None if fewer than `min_obs`."""
    dates = sorted(set(x) & set(y))
    if len(dates) < min_obs:
        return None
    rx = _ranks([x[d] for d in dates])
    ry = _ranks([y[d] for d in dates])
    with localcontext() as ctx:
        ctx.prec = 40
        n = Decimal(len(dates))
        mx, my = sum(rx) / n, sum(ry) / n
        sxx = sum((a - mx) ** 2 for a in rx)
        syy = sum((b - my) ** 2 for b in ry)
        if sxx <= 0 or syy <= 0:
            return None
        rho = sum((a - mx) * (b - my) for a, b in zip(rx, ry, strict=True)) / (sxx * syy).sqrt()
    rho = +rho  # back to the default context precision
    return max(Decimal(-1), min(Decimal(1), rho))


def correlations(config: PortfolioConfig, returns_by_symbol: Mapping[str, Mapping]) -> CorrelationTable:
    """Pre-step. Each series: date -> daily return (Decimal, or float converted with Decimal(str(x))).

    A series with any non-finite value is unusable (its symbol is left out, so it counts as grouped). Only the last
    `corr_lookback_returns` dates of each series are used.
    """
    if not isinstance(config, PortfolioConfig) or not isinstance(returns_by_symbol, Mapping):
        return CorrelationTable(symbols=frozenset(), rho={})  # nothing known -> everything grouped
    series: dict[str, dict] = {}
    for sym, ser in returns_by_symbol.items():
        if not isinstance(sym, str) or not isinstance(ser, Mapping):
            continue
        try:
            vals = {}
            for d, r in ser.items():
                v = as_decimal(r, allow_float=True)
                if v is None:
                    raise ValueError(sym)
                vals[d] = v
            keep = sorted(vals)[-config.corr_lookback_returns :]
        except Exception:
            continue
        series[sym] = {d: vals[d] for d in keep}
    syms = sorted(series)
    rho: dict[frozenset[str], Decimal | None] = {}
    for i, a in enumerate(syms):
        for b in syms[i + 1 :]:
            try:
                rho[frozenset((a, b))] = spearman(series[a], series[b], config.corr_min_returns)
            except Exception:
                rho[frozenset((a, b))] = None
    return CorrelationTable(symbols=frozenset(syms), rho=rho)


# ---------------------------------------------------------------- pre-step 2: groups


@dataclass(frozen=True)
class GroupIndex:
    """For each symbol, the symbols proven NOT to be grouped with it. Anything else is grouped (conservative)."""

    separated: Mapping[str, frozenset[str]]

    def __post_init__(self) -> None:
        if isinstance(self.separated, Mapping):
            object.__setattr__(self, "separated", MappingProxyType(dict(self.separated)))

    def grouped(self, candidate: str, other: str) -> bool:
        return other == candidate or other not in self.separated.get(candidate, frozenset())


def build_groups(config: PortfolioConfig, table: CorrelationTable) -> GroupIndex:
    """Pre-step. Static groups UNION |rho| >= corr_threshold UNION unknown pairs. Never raises on bad input."""
    if not isinstance(config, PortfolioConfig) or not isinstance(table, CorrelationTable) or not isinstance(table.rho, Mapping):
        return GroupIndex(separated={})  # nothing separated -> everything grouped
    mates: dict[str, set[str]] = {}
    for members in config.groups.values():
        for s in members:
            mates.setdefault(s, set()).update(members)
    thr = config.corr_threshold
    separated: dict[str, frozenset[str]] = {}
    for a in table.symbols:
        sep = set()
        for b in table.symbols:
            if b == a or b in mates.get(a, ()):
                continue
            r = table.rho.get(frozenset((a, b)))
            if isinstance(r, Decimal) and r.is_finite() and abs(r) < thr:
                sep.add(b)
        separated[a] = frozenset(sep)
    return GroupIndex(separated=separated)


# ---------------------------------------------------------------- the cap


@dataclass(frozen=True)
class HeldLine:
    symbol: str
    qty: Decimal
    close: Decimal | None  # last daily close; None or unusable -> avg_cost fallback
    avg_cost: Decimal | None  # broker average cost from the holdings snapshot
    stale_close: Decimal | None = None  # last known close even if stale; raises the avg-cost fallback price


@dataclass(frozen=True)
class PortfolioInputs:
    held: tuple[HeldLine, ...]
    groups: GroupIndex

    def __post_init__(self) -> None:
        if isinstance(self.held, list):
            object.__setattr__(self, "held", tuple(self.held))


def _max_add(now: Fraction, limit: Fraction, per_share: Fraction) -> int:
    """Largest whole q >= 0 with now + q * per_share <= limit. Exact Fraction floor; at the limit passes."""
    room = limit - now
    return int(room // per_share) if room >= 0 else 0


def _usable(x: object) -> Decimal | None:
    d = as_decimal(x)
    return d if d is not None and d > 0 else None


def portfolio_caps(config: PortfolioConfig | ConfigInvalid, inputs: PortfolioInputs, view: TxView) -> tuple[CapCandidate, ...]:
    """Candidates PORTFOLIO_GROSS and PORTFOLIO_GROUP, or one refusal. Pure; reads reservations from the view."""
    if isinstance(config, ConfigInvalid):
        return (CapCandidate.refuse(_GROSS, CONFIG_INVALID, config.text),)
    if not isinstance(config, PortfolioConfig):
        return (CapCandidate.refuse(_GROSS, CONFIG_INVALID, f"no [{SECTION}] config was provided"),)

    def bad(text: str) -> tuple[CapCandidate, ...]:
        return (CapCandidate.refuse(_GROSS, INPUT_INVALID, text),)

    if not isinstance(inputs, PortfolioInputs) or not isinstance(inputs.held, tuple):
        return bad("portfolio inputs missing")
    if not isinstance(inputs.groups, GroupIndex):
        return bad("correlation groups were not built")
    if not isinstance(view, TxView) or not isinstance(view.symbol, str) or not view.symbol:
        return bad("transaction view missing")
    sym = view.symbol
    view_held = as_decimal(view.held_qty)
    if view_held is None:
        return bad("view held_qty must be a finite Decimal")
    px = as_decimal(view.sizing_price)
    nlv = as_decimal(view.nlv)
    if px is None or px <= 0 or nlv is None or nlv <= 0:
        return bad("sizing price and NLV must be finite and > 0")
    reserved: dict[str, Decimal] = {}
    rb = view.reserved_buy_by_symbol
    if not isinstance(rb, Mapping):
        return bad("reserved BUYs by symbol missing")
    for s, amt in rb.items():
        a = as_decimal(amt)
        if type(s) is not str or a is None or a < 0:
            return bad("a reserved BUY amount is invalid")
        reserved[s] = reserved.get(s, Decimal(0)) + a

    def lev_of(s: str) -> tuple[int, bool]:
        f = config.funds.get(s)
        return (abs(f.leverage), False) if f is not None else (config.unknown_leverage, True)

    lines: list[tuple[str, Decimal, Decimal | None, Decimal | None, Decimal | None]] = []
    book_max = px  # the candidate's own sizing price is always a usable price
    cand_held = Decimal(0)
    for h in inputs.held:
        if not isinstance(h, HeldLine) or type(h.symbol) is not str or not h.symbol:
            return bad("a held line is malformed")
        q = as_decimal(h.qty)
        if q is None:
            return bad(f"held {h.symbol} quantity is not a finite Decimal")
        if h.symbol == sym:
            cand_held += q
        close, avg, stale = _usable(h.close), _usable(h.avg_cost), _usable(h.stale_close)
        for x in (close, avg, stale):
            if x is not None and x > book_max:
                book_max = x
        if q != 0:
            lines.append((h.symbol, abs(q), close, avg, stale))  # abs: any non-zero line adds to gross

    if cand_held != view_held:
        return bad(f"held book has {cand_held} {sym} but the transaction view has {view_held}")

    exposure: dict[str, Fraction] = {}
    held_qty: dict[str, Decimal] = {}
    avg_flag: set[str] = set()
    fb_flag: set[str] = set()
    unk_flag: set[str] = set()
    for hsym, q, close, avg, stale in lines:
        held_qty[hsym] = held_qty.get(hsym, Decimal(0)) + q
        lev, unknown = lev_of(hsym)
        if unknown:
            unk_flag.add(hsym)
        if close is not None:
            price = close
        elif avg is not None:
            price = max(avg, stale) if stale is not None else avg
            lev = max(lev, config.unknown_leverage)
            avg_flag.add(hsym)
        else:
            price = book_max  # R4: never dropped, never a refusal on its own
            lev = max(lev, config.unknown_leverage)
            fb_flag.add(hsym)
        exposure[hsym] = exposure.get(hsym, Fraction(0)) + Fraction(q) * Fraction(price) * lev

    for pair in config.opposite_pairs:
        if sym not in pair:
            continue
        for other in sorted(pair - {sym}):
            if held_qty.get(other, Decimal(0)) != 0:
                return (CapCandidate.refuse(_OPP, OPPOSITE, f"{sym} is the opposite of {other}, which is held"),)
            if reserved.get(other, Decimal(0)) > 0:
                return (CapCandidate.refuse(_OPP, OPPOSITE, f"{sym} is the opposite of {other}, which has an active BUY"),)

    for s, amt in reserved.items():
        if amt == 0:
            continue
        lev, unknown = lev_of(s)
        if unknown:
            unk_flag.add(s)
        exposure[s] = exposure.get(s, Fraction(0)) + Fraction(amt) * lev

    lev_c, unknown_c = lev_of(sym)
    if unknown_c:
        unk_flag.add(sym)
    per_share = Fraction(px) * lev_c
    gross_now = sum(exposure.values(), Fraction(0))
    gross_limit = Fraction(nlv) * Fraction(config.max_gross_x)
    members = sorted({sym} | {s for s in exposure if inputs.groups.grouped(sym, s)})
    group_now = sum((exposure[s] for s in members if s in exposure), Fraction(0))
    group_limit = Fraction(nlv) * Fraction(config.max_group_gross_x)

    flags = [f for f, on in ((FLAG_AVG_COST, avg_flag), (FLAG_FALLBACK, fb_flag), (FLAG_UNKNOWN_LEVERAGE, unk_flag)) if on]
    common = {
        "leverage_candidate": str(lev_c),
        "per_share_exposure_usd": exact_str(per_share),
        "flags": ",".join(flags),
        "priced_from_avg_cost": ",".join(sorted(avg_flag)),
        "priced_from_fallback": ",".join(sorted(fb_flag)),
        "unknown_leverage": ",".join(sorted(unk_flag)),
    }
    q_gross = _max_add(gross_now, gross_limit, per_share)
    q_group = _max_add(group_now, group_limit, per_share)
    d_gross = {**common, "gross_now_usd": exact_str(gross_now), "gross_limit_usd": exact_str(gross_limit), "max_qty": str(q_gross)}
    d_group = {
        **common,
        "group_members": ",".join(members),
        "group_now_usd": exact_str(group_now),
        "group_limit_usd": exact_str(group_limit),
        "max_qty": str(q_group),
    }
    out = []
    if q_gross < 1:
        out.append(CapCandidate.refuse(_GROSS, GROSS_LIMIT, f"gross {exact_str(gross_now)} leaves no room under {exact_str(gross_limit)}", d_gross))
    else:
        out.append(CapCandidate.limit(_GROSS, q_gross, d_gross))
    if q_group < 1:
        text = f"group gross {exact_str(group_now)} leaves no room under {exact_str(group_limit)}"
        out.append(CapCandidate.refuse(_GROUP, GROUP_LIMIT, text, d_group))
    else:
        out.append(CapCandidate.limit(_GROUP, q_group, d_group))
    return tuple(out)


def make_portfolio_caps(config: PortfolioConfig | ConfigInvalid, inputs: PortfolioInputs) -> BuyCapsFn:
    """Factory over frozen pre-built inputs. The returned callable is arithmetic only."""

    def _caps(view: TxView) -> tuple[CapCandidate, ...]:
        try:
            return portfolio_caps(config, inputs, view)
        except Exception as exc:
            return (CapCandidate.refuse(_GROSS, ERROR, type(exc).__name__),)

    return _caps
