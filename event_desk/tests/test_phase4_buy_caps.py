"""Phase 4 (P4): buy_caps.resolve, the single resolution step for BUY-side caps (pure, offline)."""

from __future__ import annotations

import ast
import dataclasses
import datetime as dt
import inspect
import json
import random
import statistics
import time
from decimal import Decimal
from pathlib import Path

import pytest

from event_desk import buy_caps, cash_check, portfolio_limits, risk_sizing
from event_desk.buy_caps import BindingConstraint as BC
from event_desk.buy_caps import CapCandidate, TxView

D = Decimal
PKG = Path(buy_caps.__file__).resolve().parent
MODULES = ("buy_caps.py", "portfolio_limits.py", "risk_sizing.py", "cash_check.py")


def resolve(view, extra):
    """Unit tests of one cap: pad every missing REQUIRED cap with a huge explicit limit (required may only grow)."""
    if isinstance(extra, (list, tuple)) and not isinstance(extra, str):
        have = {c.constraint for c in extra if isinstance(c, buy_caps.CapCandidate)}
        pad = [
            buy_caps.CapCandidate(
                con,
                None if con.value == "CORPORATE_ACTION_PENDING" else 10**9,
                None,
                {"risk_per_share_usd": "1", "held_qty": "0"} if con.value == "RISK_BUDGET" else {},
            )
            for con in sorted(buy_caps.DEFAULT_REQUIRED - have, key=lambda c: c.value)
        ]
        extra = [*extra, *pad]
    return buy_caps.resolve(view, extra)


def _base(req=100, funds=100, sym=100, proposed=None):
    b = {BC.REQUESTED_SIZE_PCT: req, BC.AVAILABLE_FUNDS: funds, BC.SYMBOL_CAP: sym}
    if proposed is not None:
        b[BC.PROPOSED_QTY] = proposed
    return b


def _view(**kw):
    args = dict(
        symbol="SOXL",
        sizing_price=D("50"),
        nlv=D("100000"),
        held_qty=D("0"),
        reserved_buy_total=D("0"),
        reserved_buy_by_symbol={},
        base_candidates=_base(),
    )
    args.update(kw)
    return TxView(**args)


_RD = {"risk_per_share_usd": "1", "held_qty": "0"}  # minimal usable RISK_BUDGET detail


def _rk(n):
    return CapCandidate.limit(BC.RISK_BUDGET, n, _RD)


def _lim(con, n):
    return CapCandidate(con, n, None, _RD if con is BC.RISK_BUDGET else {})


def _leaves_ok(rec) -> bool:
    return all(isinstance(k, str) and type(v) in (str, int) for k, v in rec.items())


# ---------------------------------------------------------------- enum and tie order


def test_enum_is_exactly_the_section_6_set():
    assert {m.value for m in BC} == {
        "REQUESTED_SIZE_PCT",
        "PROPOSED_QTY",
        "AVAILABLE_FUNDS",
        "SYMBOL_CAP",
        "PORTFOLIO_GROSS",
        "PORTFOLIO_GROUP",
        "OPPOSITE_DIRECTION_CONFLICT",
        "RISK_BUDGET",
        "CASH",
        "CORPORATE_ACTION_PENDING",
    }


def test_tie_order_lists_every_member_once():
    assert len(buy_caps.TIE_ORDER) == len(BC)
    assert set(buy_caps.TIE_ORDER) == set(BC)
    # The LLM's own request is always named last, so an equal cap is the one recorded.
    assert buy_caps.TIE_ORDER[-1] is BC.REQUESTED_SIZE_PCT


# ---------------------------------------------------------------- min and binding


def test_qty_is_min_over_base_and_extra_and_binding_named_after_min():
    r = resolve(_view(base_candidates=_base(80, 120, 90)), [_rk(70)])
    assert r.qty == 70 and r.binding is BC.RISK_BUDGET and r.refusals == ()
    r = resolve(_view(base_candidates=_base(80, 120, 90)), [_rk(95)])
    assert r.qty == 80 and r.binding is BC.REQUESTED_SIZE_PCT


def test_extra_can_never_raise_qty_above_a_base_candidate():
    r = resolve(_view(base_candidates=_base(10, 10, 10)), [CapCandidate.limit(BC.CASH, 10**9)])
    assert r.qty == 10


@pytest.mark.parametrize(
    "extra, expected",
    [
        ([CapCandidate.limit(BC.CASH, 50), _rk(50)], BC.CASH),
        ([_rk(50), CapCandidate.limit(BC.PORTFOLIO_GROUP, 50)], BC.PORTFOLIO_GROUP),
        ([CapCandidate.limit(BC.PORTFOLIO_GROSS, 50), CapCandidate.limit(BC.PORTFOLIO_GROUP, 50)], BC.PORTFOLIO_GROSS),
        ([_rk(100)], BC.AVAILABLE_FUNDS),  # all equal at 100
    ],
)
def test_tie_order_breaks_equal_minimum(extra, expected):
    r = resolve(_view(base_candidates=_base(100, 100 if expected is BC.AVAILABLE_FUNDS else 200, 300)), extra)
    assert r.binding is expected


def test_none_max_qty_means_no_limit_from_that_source():
    nl = CapCandidate(BC.OPPOSITE_DIRECTION_CONFLICT, None, None, {})  # a non-required source may state no limit
    r = resolve(_view(base_candidates=_base(40, 50, 60)), [nl])
    assert r.qty == 40 and r.record["cand.OPPOSITE_DIRECTION_CONFLICT"] == "NO_LIMIT"


@pytest.mark.parametrize("con", sorted(buy_caps.DEFAULT_REQUIRED - {BC.CORPORATE_ACTION_PENDING}, key=lambda c: c.value))
def test_required_cap_with_no_limit_is_invalid(con):
    four = [CapCandidate(c, None, None, {"risk_per_share_usd": "1", "held_qty": "0"} if c is BC.RISK_BUDGET else {})
            if c is con else _lim(c, 90) for c in sorted(buy_caps.DEFAULT_REQUIRED - {BC.CORPORATE_ACTION_PENDING}, key=lambda c: c.value)]
    four.append(CapCandidate(BC.CORPORATE_ACTION_PENDING, None, None, {}))
    r = buy_caps.resolve(_view(), four)
    assert r.qty == 0 and any(x.startswith("BUY_CAPS_CANDIDATE_INVALID: ") for x in r.refusals)
    allnone = [CapCandidate(c, None, None, {}) for c in buy_caps.DEFAULT_REQUIRED]
    assert buy_caps.evaluate(_vk(), lambda v: allnone).qty == 0


def test_refusal_makes_qty_zero_and_is_listed_as_code_text():
    ref = CapCandidate.refuse(BC.OPPOSITE_DIRECTION_CONFLICT, "OPPOSITE_DIRECTION_CONFLICT", "SOXS held")
    r = resolve(_view(), [CapCandidate.limit(BC.CASH, 5), ref])
    assert r.qty == 0
    assert r.refusals == ("OPPOSITE_DIRECTION_CONFLICT: SOXS held", "BUY_CAPS_ZERO_QTY: OPPOSITE_DIRECTION_CONFLICT")
    assert r.binding is BC.OPPOSITE_DIRECTION_CONFLICT


def test_two_refusals_binding_follows_tie_order():
    a = CapCandidate.refuse(BC.RISK_BUDGET, "RISK_BUDGET_EXCEEDED", "x")
    b = CapCandidate.refuse(BC.CASH, "CASH_INSUFFICIENT", "y")
    r = resolve(_view(), [a, b])
    assert r.qty == 0 and r.binding is BC.CASH and len(r.refusals) == 3 and r.refusals[-1] == "BUY_CAPS_ZERO_QTY: CASH"


def test_refuse_helper_rejects_bad_code():
    with pytest.raises(ValueError):
        CapCandidate.refuse(BC.CASH, "lower_case", "x")


# ---------------------------------------------------------------- totality: malformed input never raises


class _Weird:
    def __str__(self):
        raise RuntimeError("boom")


@pytest.mark.parametrize(
    "cand",
    [
        CapCandidate(BC.CASH, -1, None, {}),
        CapCandidate(BC.CASH, True, None, {}),
        CapCandidate(BC.CASH, False, None, {}),
        CapCandidate(BC.CASH, 1.5, None, {}),
        CapCandidate(BC.CASH, D("3"), None, {}),
        CapCandidate(BC.CASH, "3", None, {}),
        CapCandidate(BC.CASH, D("NaN"), None, {}),
        CapCandidate("CASH", 3, None, {}),
        CapCandidate(None, 3, None, {}),
        CapCandidate(BC.CASH, 3, "not a code", {}),
        CapCandidate(BC.CASH, 3, "", {}),
        CapCandidate(BC.CASH, 3, 5, {}),
        CapCandidate(BC.CASH, 3, None, {"k": 1}),
        CapCandidate(BC.CASH, 3, None, {"k": _Weird()}),
        CapCandidate(BC.CASH, 3, None, {1: "v"}),
        CapCandidate(BC.CASH, 3, None, None),
        CapCandidate(BC.SYMBOL_CAP, 3, None, {}),  # base constraints may not appear as extras
        "not a candidate",
        None,
        _Weird(),
    ],
)
def test_malformed_candidate_becomes_refusal(cand):
    r = resolve(_view(), [_rk(50), cand])
    assert r.qty == 0
    assert any(x.startswith("BUY_CAPS_CANDIDATE_INVALID: ") for x in r.refusals)
    json.dumps(r.record)
    assert _leaves_ok(r.record)


@pytest.mark.parametrize(
    "extra",
    ["CASH", None, 5, CapCandidate.limit(BC.CASH, 3), {"a": 1}],
)
def test_extra_must_be_a_list_or_tuple(extra):
    r = resolve(_view(), extra)
    assert r.qty == 0 and r.refusals and r.refusals[0].startswith("BUY_CAPS_INPUT_INVALID: ")


def test_generator_extra_is_refused_not_consumed_silently():
    r = resolve(_view(), (c for c in [CapCandidate.limit(BC.CASH, 3)]))
    assert r.qty == 0


@pytest.mark.parametrize(
    "kw",
    [
        {"sizing_price": D("NaN")},
        {"sizing_price": D("0")},
        {"sizing_price": D("-1")},
        {"sizing_price": 50.0},
        {"sizing_price": D("Infinity")},
        {"nlv": D("0")},
        {"nlv": D("sNaN")},
        {"held_qty": D("-1")},
        {"reserved_buy_total": D("-0.01")},
        {"reserved_buy_by_symbol": {"SOXL": D("-1")}},
        {"reserved_buy_by_symbol": {"SOXL": 1.0}},
        {"reserved_buy_by_symbol": None},
        {"symbol": ""},
        {"symbol": None},
        {"base_candidates": {}},
        {"base_candidates": None},
        {"base_candidates": {BC.REQUESTED_SIZE_PCT: 5, BC.AVAILABLE_FUNDS: 5}},  # SYMBOL_CAP missing
        {"base_candidates": {**_base(), BC.CASH: 5}},  # non-base key
        {"base_candidates": {**_base(), BC.SYMBOL_CAP: True}},
        {"base_candidates": {**_base(), BC.SYMBOL_CAP: -2}},
        {"base_candidates": {**_base(), BC.SYMBOL_CAP: 2.0}},
        {"base_candidates": {"SYMBOL_CAP": 3, BC.REQUESTED_SIZE_PCT: 5, BC.AVAILABLE_FUNDS: 5}},
    ],
)
def test_invalid_view_is_a_named_refusal(kw):
    r = resolve(_view(**kw), [CapCandidate.limit(BC.CASH, 3)])
    assert r.qty == 0
    assert any(x.startswith("BUY_CAPS_INPUT_INVALID: ") for x in r.refusals)
    json.dumps(r.record)
    assert _leaves_ok(r.record)


def test_view_that_is_not_a_txview_is_refused():
    r = resolve("view", [])
    assert r.qty == 0 and r.binding is None and r.refusals


def test_record_is_flat_json_safe_and_complete():
    det = {"gross_now": "123.45", "flags": "PRICED_FROM_AVG_COST"}
    r = resolve(_view(base_candidates=_base(80, 120, 90, proposed=85)), [CapCandidate.limit(BC.PORTFOLIO_GROSS, 70, det)])
    rec = r.record
    json.dumps(rec)
    assert _leaves_ok(rec)
    assert rec["qty"] == 70 and rec["binding"] == "PORTFOLIO_GROSS"
    assert rec["cand.PROPOSED_QTY"] == 85 and rec["cand.PORTFOLIO_GROSS"] == 70
    assert rec["detail.PORTFOLIO_GROSS.gross_now"] == "123.45"
    assert rec["sizing_price"] == "50" and rec["symbol"] == "SOXL"
    assert rec["refusal_count"] == 0
    rec["qty"] = 9999  # the property returns a fresh dict; the Resolution is immutable
    assert r.record["qty"] == 70


def test_resolution_and_inputs_are_frozen():
    r = resolve(_view(), [])
    with pytest.raises(dataclasses.FrozenInstanceError):
        r.qty = 5
    v = _view(reserved_buy_by_symbol={"SOXL": D("1")})
    with pytest.raises(TypeError):
        v.reserved_buy_by_symbol["SOXL"] = D("2")
    with pytest.raises(TypeError):
        v.base_candidates[BC.SYMBOL_CAP] = 10**9
    c = CapCandidate.limit(BC.CASH, 3, {"a": "b"})
    with pytest.raises(TypeError):
        c.detail["a"] = "c"


def test_combine_concatenates_candidate_sources():
    fn = buy_caps.combine(lambda v: [CapCandidate.limit(BC.CASH, 7)], lambda v: (_rk(9),))
    r = resolve(_view(), fn(_view()))
    assert r.qty == 7 and r.binding is BC.CASH


# ---------------------------------------------------------------- property test (fixed seed)


def _random_extra(rng: random.Random):
    k = rng.random()
    con = rng.choice([BC.PORTFOLIO_GROSS, BC.PORTFOLIO_GROUP, BC.RISK_BUDGET, BC.CASH, BC.OPPOSITE_DIRECTION_CONFLICT])
    if k < 0.55:
        return _lim(con, rng.randint(0, 2000)), "ok"
    if k < 0.70:
        return _lim(con, None), ("bad" if con in buy_caps.DEFAULT_REQUIRED else "ok")
    if k < 0.80:
        return CapCandidate.refuse(con, "SOME_REFUSAL", "x"), "refuse"
    bad = rng.choice(
        [
            CapCandidate(con, -rng.randint(1, 5), None, {}),
            CapCandidate(con, True, None, {}),
            CapCandidate(con, float(rng.randint(0, 9)), None, {}),
            CapCandidate(con, D(rng.randint(0, 9)), None, {}),
            CapCandidate(con, 3, "bad", {}),
            CapCandidate(con, 3, None, {"x": 3}),
            CapCandidate(BC.AVAILABLE_FUNDS, 3, None, {}),
            object(),
        ]
    )
    return bad, "bad"


def test_property_qty_never_exceeds_any_base_candidate():
    rng = random.Random(20261218)
    for _ in range(2500):
        base = _base(rng.randint(0, 2000), rng.randint(0, 2000), rng.randint(0, 2000))
        if rng.random() < 0.5:
            base[BC.PROPOSED_QTY] = rng.randint(0, 2000)
        pairs = [_random_extra(rng) for _ in range(rng.randint(0, 6))]
        extra = [c for c, _ in pairs]
        r = resolve(_view(base_candidates=base), extra)
        assert type(r.qty) is int and r.qty >= 0
        assert r.qty <= min(base.values())
        for c, kind in pairs:
            if kind == "ok" and c.max_qty is not None:
                assert r.qty <= c.max_qty
        n_risk = sum(isinstance(c, CapCandidate) and c.constraint is BC.RISK_BUDGET for c in extra)
        if any(kind != "ok" for _, kind in pairs) or n_risk > 1:  # two RISK_BUDGET candidates = ambiguous record
            assert r.qty == 0 and r.refusals
        else:
            limits = list(base.values()) + [c.max_qty for c in extra if c.max_qty is not None]
            assert r.qty == min(limits)
            assert r.refusals == (() if r.qty > 0 else (f"BUY_CAPS_ZERO_QTY: {r.binding.value}",))
            assert r.record[f"cand.{r.binding.value}"] == r.qty
        json.dumps(r.record)
        assert _leaves_ok(r.record)


# ---------------------------------------------------------------- source guards


_FORBIDDEN_IMPORTS = {"store", "risk", "ibkr", "worker", "requests", "urllib", "sqlite3"}
_ALLOWED_TOP = {"__future__", "dataclasses", "decimal", "enum", "re", "types", "typing", "collections", "math", "fractions", "event_desk"}


def _imports(src: str) -> list[str]:
    out = []
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.Import):
            out += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            out.append(mod)
            out += [f"{mod}.{a.name}" for a in node.names]
    return out


@pytest.mark.parametrize("name", MODULES)
def test_no_forbidden_or_io_import(name):
    names = _imports((PKG / name).read_text(encoding="utf-8"))
    for full in names:
        parts = set(full.split("."))
        assert not (parts & _FORBIDDEN_IMPORTS), f"{name} imports {full}"
        assert full.split(".")[0] in _ALLOWED_TOP, f"{name} imports {full} (not on the allowlist)"
        if full.startswith("event_desk"):
            assert full in ("event_desk", "event_desk.buy_caps") or full.startswith("event_desk.buy_caps."), full


def test_import_guard_catches_a_forbidden_import():
    assert set("event_desk.store".split(".")) & _FORBIDDEN_IMPORTS
    assert "urllib" in {n.split(".")[0] for n in _imports("import urllib.request")}


@pytest.mark.parametrize("name", MODULES)
def test_buy_only_by_signature(name):
    src = (PKG / name).read_text(encoding="utf-8")
    assert "SELL" not in src
    mod = {"buy_caps.py": buy_caps, "portfolio_limits.py": portfolio_limits, "risk_sizing.py": risk_sizing}.get(name, cash_check)
    for _, obj in inspect.getmembers(mod):
        if getattr(obj, "__module__", None) != mod.__name__:
            continue
        if inspect.isfunction(obj):
            assert "action" not in inspect.signature(obj).parameters, obj
        if dataclasses.is_dataclass(obj):
            assert "action" not in {f.name for f in dataclasses.fields(obj)}, obj


# ---------------------------------------------------------------- speed (26-fund book, groups pre-built)

_UNIVERSE = [
    ("UPRO", 3, "LONG"), ("SPXU", 3, "SHORT"), ("SOXL", 3, "LONG"), ("SOXS", 3, "SHORT"), ("TECL", 3, "LONG"),
    ("TECS", 3, "SHORT"), ("FAS", 3, "LONG"), ("FAZ", 3, "SHORT"), ("LABU", 3, "LONG"), ("LABD", 3, "SHORT"),
    ("TNA", 3, "LONG"), ("TZA", 3, "SHORT"), ("ERX", 2, "LONG"), ("ERY", 2, "SHORT"), ("GLD", 1, "LONG"),
    ("UGL", 2, "LONG"), ("GLL", 2, "SHORT"), ("SLV", 1, "LONG"), ("AGQ", 2, "LONG"), ("ZSL", 2, "SHORT"),
    ("TMF", 3, "LONG"), ("TMV", 3, "SHORT"), ("IBIT", 1, "LONG"), ("BITU", 2, "LONG"), ("SBIT", 2, "SHORT"),
    ("ETHA", 1, "LONG"),
]  # fmt: skip


_THEME = {
    "UPRO": "S&P 500", "SPXU": "S&P 500", "SOXL": "Semiconductors", "SOXS": "Semiconductors", "TECL": "Technology",
    "TECS": "Technology", "FAS": "Financials", "FAZ": "Financials", "LABU": "Biotech", "LABD": "Biotech", "TNA": "Small caps",
    "TZA": "Small caps", "ERX": "Energy", "ERY": "Energy", "GLD": "Gold", "UGL": "Gold", "GLL": "Gold", "SLV": "Silver",
    "AGQ": "Silver", "ZSL": "Silver", "TMF": "Treasuries", "TMV": "Treasuries", "IBIT": "Bitcoin", "BITU": "Bitcoin",
    "SBIT": "Bitcoin", "ETHA": "Ethereum",
}  # fmt: skip


def _full_cfg():
    return {
        "etf": [{"symbol": s, "leverage": lev, "side": side, "theme": _THEME[s]} for s, lev, side in _UNIVERSE],
        "portfolio_limits": {
            "max_gross_x": 1.5,
            "max_group_gross_x": 1.0,
            "corr_threshold": 0.8,
            "corr_lookback_returns": 60,
            "corr_min_returns": 20,
            "unknown_leverage": 3,
            "groups": {"semis_tech": ["SOXL", "TECL"]},
            "opposite_pairs": {"semis": ["SOXL", "SOXS"], "spx": ["UPRO", "SPXU"]},
        },
        "risk_sizing": {"risk_budget_pct": 0.5, "min_stop_pct": 1.0},
        "cash_check": {
            "binding_tags": ["TotalCashValue"],
            "safety_buffer_pct": 0.5,
            "commission_per_share": 0.005,
            "commission_min_per_order": 1.0,
        },
    }


def test_speed_resolve_plus_three_factories_on_26_fund_book():
    cfg = _full_cfg()
    pcfg = portfolio_limits.load_config(cfg)
    rcfg = risk_sizing.load_config(cfg)
    ccfg = cash_check.load_config(cfg)
    assert isinstance(pcfg, portfolio_limits.PortfolioConfig)
    rng = random.Random(7)
    start = dt.date(2026, 9, 1)
    returns = {s: {start + dt.timedelta(days=i): D(str(round(rng.gauss(0, 0.02), 6))) for i in range(60)} for s, _, _ in _UNIVERSE}
    t0 = time.perf_counter()
    groups = portfolio_limits.build_groups(pcfg, portfolio_limits.correlations(pcfg, returns))  # explicit pre-step
    prestep_s = time.perf_counter() - t0
    held = tuple(portfolio_limits.HeldLine(s, D(10 + i), D("41.23"), D("40")) for i, (s, _, _) in enumerate(_UNIVERSE[4:14]))
    inputs = portfolio_limits.PortfolioInputs(held=held, groups=groups)
    fn = buy_caps.combine(
        portfolio_limits.make_portfolio_caps(pcfg, inputs),
        risk_sizing.make_risk_budget_cap(rcfg, D("6")),
        cash_check.make_cash_cap(ccfg, {"TotalCashValue": D("60000")}),
        buy_caps.make_corporate_action_cap(()),
    )
    view = _view(symbol="SOXL", reserved_buy_total=D("2000"), reserved_buy_by_symbol={"FAS": D("2000")}, base_candidates=_base(500, 500, 500))
    times = []
    for _ in range(300):
        t = time.perf_counter()
        r = resolve(view, fn(view))
        times.append(time.perf_counter() - t)
    assert r.refusals == () and r.qty > 0
    assert statistics.median(times) < 0.005, statistics.median(times)
    assert sorted(times)[int(len(times) * 0.95)] < 0.050  # p95; a single max is noisy on a busy machine
    assert prestep_s < 5.0


def test_real_desk_toml_universe_loads_and_missing_sections_are_named():
    import tomllib

    shipped = tomllib.loads((PKG / "config" / "desk.toml").read_text(encoding="utf-8"))
    cfg = {k: v for k, v in shipped.items() if k not in ("portfolio_limits", "risk_sizing", "cash_check")}
    for mod, code in ((portfolio_limits, "PORTFOLIO"), (risk_sizing, "RISK_SIZING"), (cash_check, "CASH")):
        assert mod.SECTION in shipped  # active in the shipped file since 2026-12-19
        res = mod.load_config(cfg)  # and a missing section is still named
        assert isinstance(res, buy_caps.ConfigInvalid) and res.code == f"{code}_CONFIG_INVALID"
    full = {**cfg, **{k: v for k, v in _full_cfg().items() if k != "etf"}}
    pc = portfolio_limits.load_config(full)
    assert isinstance(pc, portfolio_limits.PortfolioConfig) and len(pc.funds) == 22
    assert isinstance(risk_sizing.load_config(full), risk_sizing.RiskSizingConfig)
    assert isinstance(cash_check.load_config(full), cash_check.CashConfig)


# ---------------------------------------------------------------- fix round 1: required set, combine, evaluate, risk record

_ALL4 = [
    CapCandidate(BC.CORPORATE_ACTION_PENDING, None, None, {}),
    CapCandidate.limit(BC.PORTFOLIO_GROSS, 90),
    CapCandidate.limit(BC.PORTFOLIO_GROUP, 90),
    CapCandidate.limit(BC.RISK_BUDGET, 90, {"risk_per_share_usd": "2.5", "held_qty": "10"}),
    CapCandidate.limit(BC.CASH, 90),
]


def test_default_required_set_refuses_missing_caps():
    assert buy_caps.DEFAULT_REQUIRED == frozenset(
        {BC.PORTFOLIO_GROSS, BC.PORTFOLIO_GROUP, BC.RISK_BUDGET, BC.CASH, BC.CORPORATE_ACTION_PENDING}
    )
    r = buy_caps.resolve(_view(), [])
    assert r.qty == 0
    assert any(x.startswith("BUY_CAPS_INPUT_INVALID: missing ") for x in r.refusals)
    r = buy_caps.resolve(_view(), [c for c in _ALL4 if c.constraint is not BC.CASH])
    assert r.qty == 0 and "CASH" in " ".join(r.refusals)
    r = buy_caps.resolve(_view(), _ALL4)
    assert r.qty == 90 and r.refusals == ()


_NOT_PORTFOLIO = [c for c in _ALL4 if c.constraint not in (BC.PORTFOLIO_GROSS, BC.PORTFOLIO_GROUP)]
_MISSING_PORTFOLIO = "BUY_CAPS_INPUT_INVALID: missing PORTFOLIO_GROSS, PORTFOLIO_GROUP"


def test_portfolio_source_with_no_candidate_and_no_refusal_still_refuses():
    r = buy_caps.resolve(_view(), _NOT_PORTFOLIO)
    assert r.qty == 0 and _MISSING_PORTFOLIO in r.refusals
    srcs = [lambda v: (), lambda v: tuple(_NOT_PORTFOLIO)]  # the portfolio source answers nothing at all
    r = buy_caps.evaluate(_vk(), buy_caps.combine(*srcs))
    assert r.qty == 0 and _MISSING_PORTFOLIO in r.refusals
    # a no-limit OPPOSITE candidate is not an answer for the gross / group caps
    r = buy_caps.resolve(_view(), [CapCandidate(BC.OPPOSITE_DIRECTION_CONFLICT, None, None, {}), *_NOT_PORTFOLIO])
    assert r.qty == 0 and _MISSING_PORTFOLIO in r.refusals
    # nor is a malformed OPPOSITE refusal
    r = buy_caps.resolve(_view(), [CapCandidate(BC.OPPOSITE_DIRECTION_CONFLICT, 0, "not a code", {}), *_NOT_PORTFOLIO])
    assert r.qty == 0 and _MISSING_PORTFOLIO in r.refusals


def test_explicit_opposite_refusal_answers_for_gross_and_group_only():
    opp = CapCandidate.refuse(BC.OPPOSITE_DIRECTION_CONFLICT, "OPPOSITE_DIRECTION_CONFLICT", "SOXS held")
    r = buy_caps.resolve(_view(), [opp, *_NOT_PORTFOLIO])
    assert r.qty == 0 and r.binding is BC.OPPOSITE_DIRECTION_CONFLICT
    assert r.refusals == ("OPPOSITE_DIRECTION_CONFLICT: SOXS held", "BUY_CAPS_ZERO_QTY: OPPOSITE_DIRECTION_CONFLICT")
    # it does not answer for the other required caps
    r = buy_caps.resolve(_view(), [opp])
    assert r.qty == 0 and r.binding is BC.OPPOSITE_DIRECTION_CONFLICT
    assert "BUY_CAPS_INPUT_INVALID: missing CASH, CORPORATE_ACTION_PENDING, RISK_BUDGET" in r.refusals


def test_single_gross_refusal_from_the_portfolio_module_answers_for_the_group_cap():
    pc = portfolio_limits.load_config(_full_cfg())
    assert isinstance(pc, portfolio_limits.PortfolioConfig)

    for cands in (
        portfolio_limits.portfolio_caps(buy_caps.ConfigInvalid("PORTFOLIO_CONFIG_INVALID", "x"), None, _view()),  # config
        portfolio_limits.portfolio_caps(pc, None, _view()),  # PORTFOLIO_INPUT_INVALID: inputs missing
        portfolio_limits.make_portfolio_caps(pc, "not inputs")(_view()),  # input invalid through the factory
    ):
        assert len(cands) == 1 and cands[0].constraint is BC.PORTFOLIO_GROSS and cands[0].refusal
        r = buy_caps.resolve(_view(), [*cands, *_NOT_PORTFOLIO])
        assert r.qty == 0 and r.binding is BC.PORTFOLIO_GROSS
        assert not any(x.startswith("BUY_CAPS_INPUT_INVALID") for x in r.refusals), r.refusals
    # a GROSS limit (not a refusal) does not answer for the group cap
    r = buy_caps.resolve(_view(), [CapCandidate.limit(BC.PORTFOLIO_GROSS, 90), *_NOT_PORTFOLIO])
    assert r.qty == 0 and "BUY_CAPS_INPUT_INVALID: missing PORTFOLIO_GROUP" in r.refusals


class _EmptyIterFrozenset(frozenset):
    def __iter__(self):
        return iter(())


@pytest.mark.parametrize(
    "req",
    [
        None,
        {"CASH"},
        frozenset({BC.SYMBOL_CAP}),
        5,
        frozenset(),
        set(),
        frozenset({BC.CASH}),
        buy_caps.DEFAULT_REQUIRED - {BC.RISK_BUDGET},
        _EmptyIterFrozenset(buy_caps.DEFAULT_REQUIRED),
        list(buy_caps.DEFAULT_REQUIRED),
        buy_caps.DEFAULT_REQUIRED | {BC.SYMBOL_CAP},
    ],
)
def test_required_may_only_add_to_defaults(req):
    r = buy_caps.resolve(_view(), _ALL4, required=req)
    assert r.qty == 0 and any(x.startswith("BUY_CAPS_INPUT_INVALID: ") for x in r.refusals)
    assert buy_caps.evaluate(_vk(), lambda v: [], required=req).qty == 0
    assert buy_caps.evaluate(_vk(), lambda v: _ALL4, required=req).qty == 0


def test_required_superset_is_accepted():
    sup = set(buy_caps.DEFAULT_REQUIRED) | {BC.OPPOSITE_DIRECTION_CONFLICT}
    assert buy_caps.resolve(_view(), _ALL4, required=sup).qty == 0  # OPPOSITE now missing
    assert buy_caps.resolve(_view(), [*_ALL4, CapCandidate.limit(BC.OPPOSITE_DIRECTION_CONFLICT, 95)], required=sup).qty == 90
    assert buy_caps.resolve(_view(), _ALL4, required=frozenset(buy_caps.DEFAULT_REQUIRED)).qty == 90


def test_tiny_per_share_risk_round_trips_and_is_not_refused():
    rc = risk_sizing.RiskSizingConfig(D("0.5"), D("0.01"))
    fn = buy_caps.combine(
        risk_sizing.make_risk_budget_cap(rc, D("0.01")),
        lambda v: [CapCandidate.limit(c, 10**6) for c in (BC.PORTFOLIO_GROSS, BC.PORTFOLIO_GROUP, BC.CASH)],
        buy_caps.make_corporate_action_cap([]),
    )
    v = _view(sizing_price=D("0.0001"), base_candidates=_base(500, 500, 500))
    r = buy_caps.resolve(v, fn(v))
    assert r.refusals == () and r.qty == 500
    assert r.record["detail.RISK_BUDGET.risk_per_share_usd"] == "0.00000001"
    assert r.record["risk.initial_risk_usd_order"] == "0.01"


def test_exact_str_round_trip_property():
    from fractions import Fraction

    rng = random.Random(77)
    for _ in range(5000):
        if rng.random() < 0.5:
            d = D(rng.randint(-(10**28), 10**28)).scaleb(rng.randint(-48, -8))
            f = Fraction(d)
        else:
            f = Fraction(rng.randint(-(10**12), 10**12), 2 ** rng.randint(0, 70) * 5 ** rng.randint(0, 70))
            d = None
        s = buy_caps.exact_str(f)
        assert "E" not in s and "e" not in s
        back = buy_caps.parse_dec_str(s)
        assert back is not None and Fraction(back) == f, s
        if d is not None:
            assert back == d
    for s in (buy_caps.exact_str(Fraction(1, 10**40)), buy_caps.exact_str(Fraction(10**40 + 1, 7 * 0 + 1))):
        assert buy_caps.parse_dec_str(s) is not None and len(s) > 40


def test_resolution_carries_final_qty_risk_record():
    r = buy_caps.resolve(_view(base_candidates=_base(40, 100, 100)), _ALL4)
    assert r.qty == 40
    assert r.record["risk.initial_risk_usd_order"] == "100.00"  # 40 x 2.5
    assert r.record["risk.position_risk_usd"] == "125.00"  # (10 + 40) x 2.5
    r = buy_caps.resolve(_view(base_candidates=_base(0, 100, 100)), _ALL4)
    assert r.record["risk.initial_risk_usd_order"] == "0.00"


@pytest.mark.parametrize("det", [{}, {"risk_per_share_usd": "NaN", "held_qty": "1"}, {"risk_per_share_usd": "x", "held_qty": "1"},
                                 {"risk_per_share_usd": "-1", "held_qty": "1"}, {"risk_per_share_usd": "2.5"}])
def test_unusable_risk_detail_is_invalid_and_refuses(det):
    cands = [*(c for c in _ALL4 if c.constraint is not BC.RISK_BUDGET), CapCandidate.limit(BC.RISK_BUDGET, 90, det)]
    r = buy_caps.resolve(_view(), cands)
    assert r.qty == 0
    assert r.record["risk.initial_risk_usd_order"] == "INVALID"
    assert any(x.startswith("RISK_SIZING_INPUT_INVALID: ") for x in r.refusals)


def test_real_risk_factory_feeds_the_final_record():
    rc = risk_sizing.RiskSizingConfig(D("0.5"), D("1"))
    fn = buy_caps.combine(
        risk_sizing.make_risk_budget_cap(rc, D("5")),
        lambda v: [CapCandidate.limit(BC.PORTFOLIO_GROSS, 30), CapCandidate.limit(BC.PORTFOLIO_GROUP, 99),
                   CapCandidate.limit(BC.CASH, 99), CapCandidate(BC.CORPORATE_ACTION_PENDING, None, None, {})],
    )
    v = _view(held_qty=D("150"))
    r = buy_caps.resolve(v, fn(v))
    assert r.qty == 30 and r.binding is BC.PORTFOLIO_GROSS
    assert r.record["risk.initial_risk_usd_order"] == "75.00"
    assert r.record["risk.position_risk_usd"] == "450.00"


class _Boom(Exception):
    pass


def _raiser(v):
    raise _Boom("secret text must not appear")


@pytest.mark.parametrize(
    "fn, code",
    [
        (_raiser, "BUY_CAPS_ERROR: _Boom"),
        (lambda v: None, "BUY_CAPS_CANDIDATE_INVALID: "),
        (lambda v: 5, "BUY_CAPS_CANDIDATE_INVALID: "),
        (lambda v: "CASH", "BUY_CAPS_CANDIDATE_INVALID: "),
        (lambda v: [object()], "BUY_CAPS_CANDIDATE_INVALID: "),
        (lambda v: (x for x in [1 / 0]), "BUY_CAPS_ERROR: "),
    ],
)
def test_combine_turns_factory_failures_into_refusals(fn, code):
    out = buy_caps.combine(lambda v: _ALL4, fn)(_view())
    r = buy_caps.resolve(_view(), out)
    assert r.qty == 0
    assert any(x.startswith(code) for x in r.refusals), r.refusals
    assert not any("secret" in x for x in r.refusals)


def _vk(**kw):
    base = dict(symbol="SOXL", sizing_price=D("50"), nlv=D("100000"), held_qty=D("0"), reserved_buy_total=D("0"),
                reserved_buy_by_symbol={}, base_candidates=_base())
    base.update(kw)
    return base


def test_evaluate_happy_path_and_bad_view():
    r = buy_caps.evaluate(_vk(), lambda v: _ALL4)
    assert r.qty == 90
    r = buy_caps.evaluate({**_vk(), "symbol": None}, lambda v: _ALL4)
    assert r.qty == 0
    r = buy_caps.evaluate({"symbol": "SOXL"}, lambda v: _ALL4)
    assert r.qty == 0 and r.refusals[0].startswith("BUY_CAPS_INPUT_INVALID: ")


class _HostileMapping(dict):
    def __getitem__(self, k):
        raise RuntimeError("no")

    def keys(self):
        raise RuntimeError("no")


class _HostileEq:
    def __eq__(self, o):
        raise RuntimeError("eq")

    def __hash__(self):
        raise RuntimeError("hash")

    def __lt__(self, o):
        raise RuntimeError("lt")


class _HostileStr(str):
    def __str__(self):
        raise RuntimeError("str")


def _hostile(rng: random.Random, depth=0):
    pool = [
        None, 0, -1, 1.5, float("nan"), True, "x", b"x", D("NaN"), D("sNaN"), D("-1"), D("1e30"), D("50"),
        _HostileEq(), _HostileStr("SOXL"), _HostileMapping(a=1), object(), [], (), {}, set(), lambda *a: 1 / 0,
        BC.CASH, CapCandidate.limit(BC.CASH, 5), CapCandidate(BC.CASH, -1, None, {}), 10**40,
    ]
    if depth < 2 and rng.random() < 0.3:
        return {rng.choice(["symbol", "nlv", "x", BC.CASH]): _hostile(rng, depth + 1) for _ in range(rng.randint(0, 3))}
    if depth < 2 and rng.random() < 0.2:
        return [_hostile(rng, depth + 1) for _ in range(rng.randint(0, 3))]
    return rng.choice(pool)


def test_evaluate_never_raises_on_hostile_inputs():
    rng = random.Random(4242)
    good_fn = lambda v: _ALL4  # noqa: E731
    for _ in range(2500):
        k = rng.random()
        if k < 0.3:
            vk = _hostile(rng)
        else:
            vk = _vk()
            for _ in range(rng.randint(1, 3)):
                vk[rng.choice(list(vk))] = _hostile(rng)
        if rng.random() < 0.5:
            out = _hostile(rng)
            fn = rng.choice([good_fn, lambda v, out=out: out, _raiser, out])
        else:
            fn = good_fn
        req = rng.choice([buy_caps.DEFAULT_REQUIRED, buy_caps.DEFAULT_REQUIRED, _hostile(rng)])
        r = buy_caps.evaluate(vk, fn, required=req)
        assert isinstance(r, buy_caps.Resolution) and type(r.qty) is int and r.qty >= 0
        json.dumps(r.record)
        assert _leaves_ok(r.record)
        if r.qty > 0:
            for c in buy_caps.DEFAULT_REQUIRED if req is buy_caps.DEFAULT_REQUIRED else ():
                assert type(r.record.get(f"cand.{c.value}")) is int or r.record.get(f"cand.{c.value}") == "NO_LIMIT"
            assert r.refusals == ()


def test_evaluate_speed_on_26_fund_book():
    cfg = _full_cfg()
    pcfg, rcfg, ccfg = (m.load_config(cfg) for m in (portfolio_limits, risk_sizing, cash_check))
    rng = random.Random(9)
    start = dt.date(2026, 9, 1)
    rets = {s: {start + dt.timedelta(days=i): D(str(round(rng.gauss(0, 0.02), 6))) for i in range(60)} for s, _, _ in _UNIVERSE}
    groups = portfolio_limits.build_groups(pcfg, portfolio_limits.correlations(pcfg, rets))
    held = tuple(portfolio_limits.HeldLine(s, D(10 + i), D("41.23"), D("40")) for i, (s, _, _) in enumerate(_UNIVERSE[4:14]))
    fn = buy_caps.combine(
        portfolio_limits.make_portfolio_caps(pcfg, portfolio_limits.PortfolioInputs(held, groups)),
        risk_sizing.make_risk_budget_cap(rcfg, D("6")),
        cash_check.make_cash_cap(ccfg, {"TotalCashValue": D("60000")}),
        buy_caps.make_corporate_action_cap(()),
    )
    vk = _vk(reserved_buy_total=D("2000"), reserved_buy_by_symbol={"FAS": D("2000")}, base_candidates=_base(500, 500, 500))
    times = []
    for _ in range(1000):
        t = time.perf_counter()
        r = buy_caps.evaluate(vk, fn)
        times.append(time.perf_counter() - t)
    assert r.refusals == () and r.qty > 0 and "risk.position_risk_usd" in r.record
    assert statistics.median(times) < 0.005


def test_parse_dec_str_refuses_overlong_and_non_strict_strings_fast():
    import time

    hostile = ["9" * 1_000_000, "1" + "0" * 1_000_000 + ".5", "0." + "0" * 1_000_000 + "1", "9" * 201, "5\n", "\n5", "\uff15"]
    t0 = time.perf_counter()
    for s in hostile:
        assert buy_caps.parse_dec_str(s) is None
    assert time.perf_counter() - t0 < 0.5
    assert buy_caps.parse_dec_str("9" * 200) is not None
    assert buy_caps.parse_dec_str("-12.50") is not None



# ---------------------------------------------------------------- hardening round: zero qty, consistency, corporate actions


def test_zero_qty_always_carries_a_named_refusal():
    r = resolve(_view(base_candidates=_base(100, 100, 0)), [])
    assert r.qty == 0 and "BUY_CAPS_ZERO_QTY: SYMBOL_CAP" in r.refusals
    r = resolve(_view(), [CapCandidate.limit(BC.PORTFOLIO_GROUP, 0)])
    assert r.qty == 0 and "BUY_CAPS_ZERO_QTY: PORTFOLIO_GROUP" in r.refusals
    r = buy_caps.resolve("bad", [])
    assert r.qty == 0 and any(x.startswith("BUY_CAPS_ZERO_QTY: ") for x in r.refusals)
    r = resolve(_view(), [CapCandidate.refuse(BC.CASH, "CASH_INSUFFICIENT", "x")])
    assert r.refusals[0] == "CASH_INSUFFICIENT: x" and r.refusals[-1] == "BUY_CAPS_ZERO_QTY: CASH"


def test_reserved_map_must_sum_to_total():
    r = resolve(_view(reserved_buy_total=D("3000"), reserved_buy_by_symbol={"SOXL": D("1000")}), [])
    assert r.qty == 0 and any(x.startswith("BUY_CAPS_INPUT_INVALID: reserved_buy_by_symbol") for x in r.refusals)
    r = resolve(_view(reserved_buy_total=D("3000"), reserved_buy_by_symbol={"SOXL": D("1000"), "FAS": D("2000.00")}), [])
    assert r.qty == 100 and r.refusals == ()


@pytest.mark.parametrize(
    "pending, expect",
    [
        ((), None),
        ([], None),
        (["SOXS:2026-07-15:REVERSE_SPLIT"], "CORPORATE_ACTION_PENDING: SOXS:2026-07-15:REVERSE_SPLIT"),
        (None, "BUY_CAPS_INPUT_INVALID: "),
        ("SOXS", "BUY_CAPS_INPUT_INVALID: "),
        ([5], "BUY_CAPS_INPUT_INVALID: "),
        ([""], "BUY_CAPS_INPUT_INVALID: "),
        (object(), "BUY_CAPS_INPUT_INVALID: "),
    ],
)
def test_corporate_action_cap(pending, expect):
    cands = buy_caps.make_corporate_action_cap(pending)(_view())
    assert len(cands) == 1 and cands[0].constraint is BC.CORPORATE_ACTION_PENDING
    others = [c for c in _ALL4 if c.constraint is not BC.CORPORATE_ACTION_PENDING]
    r = buy_caps.resolve(_view(), [*others, *cands])
    if expect is None:
        assert cands[0].max_qty is None and cands[0].refusal is None and r.qty == 90
    else:
        assert r.qty == 0 and r.refusals[0].startswith(expect) and r.binding is BC.CORPORATE_ACTION_PENDING


def test_corporate_action_factory_never_raises_on_hostile_sequence():
    class Bad(list):
        def __iter__(self):
            raise RuntimeError("x")

    cands = buy_caps.make_corporate_action_cap(Bad(["a"]))(_view())
    assert cands[0].refusal.startswith("BUY_CAPS_")


def test_corporate_action_numeric_limit_is_invalid():
    others = [c for c in _ALL4 if c.constraint is not BC.CORPORATE_ACTION_PENDING]
    r = buy_caps.resolve(_view(), [*others, CapCandidate.limit(BC.CORPORATE_ACTION_PENDING, 5)])
    assert r.qty == 0 and any(x.startswith("BUY_CAPS_CANDIDATE_INVALID: ") for x in r.refusals)
