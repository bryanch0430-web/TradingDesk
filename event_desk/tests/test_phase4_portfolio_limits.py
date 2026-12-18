"""Phase 4 (P4) item 1: portfolio_limits, pure arithmetic over frozen pre-built inputs (offline)."""

from __future__ import annotations

import copy
import datetime as dt
import random
from decimal import Decimal

import pytest

from event_desk import buy_caps, portfolio_limits
from event_desk.buy_caps import BindingConstraint as BC
from event_desk.buy_caps import TxView
from event_desk.portfolio_limits import CorrelationTable, HeldLine, PortfolioInputs

D = Decimal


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


UNIVERSE = [
    ("UPRO", 3, "LONG"),
    ("SPXU", 3, "SHORT"),
    ("SOXL", 3, "LONG"),
    ("SOXS", 3, "SHORT"),
    ("TECL", 3, "LONG"),
    ("GLD", 1, "LONG"),
    ("UGL", 2, "LONG"),
    ("GLL", 2, "SHORT"),
    ("IBIT", 1, "LONG"),
]
THEME = {"UPRO": "S&P 500", "SPXU": "S&P 500", "SOXL": "Semis", "SOXS": "Semis", "TECL": "Tech", "GLD": "Gold", "UGL": "Gold",
         "GLL": "Gold", "IBIT": "Bitcoin"}  # fmt: skip


def _cfg(**over):
    sec = {
        "max_gross_x": 1.5,
        "max_group_gross_x": 1.0,
        "corr_threshold": 0.8,
        "corr_lookback_returns": 60,
        "corr_min_returns": 20,
        "unknown_leverage": 3,
        "groups": {},
        "opposite_pairs": {"semis": ["SOXL", "SOXS"], "spx": ["UPRO", "SPXU"], "gold": ["UGL", "GLL"]},
    }
    sec.update(over)
    return {"etf": [{"symbol": s, "leverage": lev, "side": side, "theme": THEME[s]} for s, lev, side in UNIVERSE], "portfolio_limits": sec}


def _pcfg(**over):
    c = portfolio_limits.load_config(_cfg(**over))
    assert isinstance(c, portfolio_limits.PortfolioConfig), c
    return c


_ZERO = D("0")


def _separated_table(cfg, symbols=None, rho=_ZERO):
    """Every pair known and uncorrelated (so only static groups / explicit pairs group)."""
    syms = list(symbols or [s for s, _, _ in UNIVERSE])
    pairs = {frozenset((a, b)): rho for i, a in enumerate(syms) for b in syms[i + 1 :]}
    return CorrelationTable(symbols=frozenset(syms), rho=pairs)


def _inputs(cfg, held=(), table=None):
    groups = portfolio_limits.build_groups(cfg, table if table is not None else _separated_table(cfg))
    return PortfolioInputs(held=tuple(held), groups=groups)


def _view(symbol="SOXL", px="100", nlv="100000", reserved=None, base=10**6, held_qty="0"):
    reserved = {k: D(v) for k, v in (reserved or {}).items()}
    return TxView(
        symbol=symbol,
        sizing_price=D(px),
        nlv=D(nlv),
        held_qty=D(held_qty),
        reserved_buy_total=sum(reserved.values(), D("0")),
        reserved_buy_by_symbol=reserved,
        base_candidates={BC.REQUESTED_SIZE_PCT: base, BC.AVAILABLE_FUNDS: base, BC.SYMBOL_CAP: base},
    )


def _by(cands):
    return {c.constraint: c for c in cands}


# ---------------------------------------------------------------- gross


def test_full_nlv_in_3x_fund_is_capped_by_1_5x_gross_though_base_caps_allow_it():
    cfg = _pcfg(max_group_gross_x=10)
    v = _view(base=1000)  # base caps would allow 100% NLV = 1000 shares at 100 (300% leveraged)
    r = resolve(v, portfolio_limits.portfolio_caps(cfg, _inputs(cfg), v))
    assert r.qty == 500  # 1.5 x 100000 / (100 x 3)
    assert r.binding is BC.PORTFOLIO_GROSS


def test_full_nlv_in_3x_fund_refused_outright_when_book_already_at_limit():
    cfg = _pcfg(max_group_gross_x=10)
    held = [HeldLine("UPRO", D("500"), D("100"), D("90"))]  # 500*100*3 = 150000 = 1.5 x NLV
    v = _view(base=1000)
    cands = portfolio_limits.portfolio_caps(cfg, _inputs(cfg, held), v)
    gross = _by(cands)[BC.PORTFOLIO_GROSS]
    assert gross.max_qty == 0 and gross.refusal.startswith("PORTFOLIO_GROSS_LIMIT: ")
    assert resolve(v, cands).qty == 0


def test_inverse_fund_adds_to_gross_not_nets():
    cfg = _pcfg(max_group_gross_x=10)
    long_only = [HeldLine("UPRO", D("100"), D("100"), D("100"))]
    both = long_only + [HeldLine("SPXU", D("100"), D("100"), D("100"))]
    v = _view(symbol="TECL")
    a = _by(portfolio_limits.portfolio_caps(cfg, _inputs(cfg, long_only), v))[BC.PORTFOLIO_GROSS]
    b = _by(portfolio_limits.portfolio_caps(cfg, _inputs(cfg, both), v))[BC.PORTFOLIO_GROSS]
    assert a.detail["gross_now_usd"] == "30000"
    assert b.detail["gross_now_usd"] == "60000"
    assert b.max_qty < a.max_qty


def test_exactly_at_limit_passes_one_share_over_is_capped():
    cfg = _pcfg(max_group_gross_x=10)
    # limit 150000; held GLD 1 x 10000 = 10000 -> room 140000 = exactly 466.66.. shares at 100*3; use px to hit it exactly
    held = [HeldLine("GLD", D("10000"), D("1"), D("1"))]
    v = _view(px="140")  # 140 * 3 = 420 per share; 140000 / 420 = 333.33 -> 333
    g = _by(portfolio_limits.portfolio_caps(cfg, _inputs(cfg, held), v))[BC.PORTFOLIO_GROSS]
    assert g.max_qty == 333
    held = [HeldLine("GLD", D("10140"), D("1"), D("1"))]  # room 139860 = 333 * 420 exactly
    g = _by(portfolio_limits.portfolio_caps(cfg, _inputs(cfg, held), v))[BC.PORTFOLIO_GROSS]
    assert g.max_qty == 333  # exactly at the limit passes (<=)
    held = [HeldLine("GLD", D("10140.01"), D("1"), D("1"))]  # one cent over for the 333rd share
    g = _by(portfolio_limits.portfolio_caps(cfg, _inputs(cfg, held), v))[BC.PORTFOLIO_GROSS]
    assert g.max_qty == 332
    held = [HeldLine("GLD", D("10139.99"), D("1"), D("1"))]  # one cent under
    g = _by(portfolio_limits.portfolio_caps(cfg, _inputs(cfg, held), v))[BC.PORTFOLIO_GROSS]
    assert g.max_qty == 333


def test_active_reservations_count_toward_gross_at_their_leverage():
    cfg = _pcfg(max_group_gross_x=10)
    v0 = _view()
    v1 = _view(reserved={"UPRO": "10000"})
    a = _by(portfolio_limits.portfolio_caps(cfg, _inputs(cfg), v0))[BC.PORTFOLIO_GROSS]
    b = _by(portfolio_limits.portfolio_caps(cfg, _inputs(cfg), v1))[BC.PORTFOLIO_GROSS]
    assert a.max_qty == 500 and b.max_qty == 400  # 10000 reserved x 3 = 30000 = 100 shares x 300


def test_held_symbol_without_close_uses_avg_cost_and_is_flagged_not_dropped():
    cfg = _pcfg(max_group_gross_x=10)
    held = [HeldLine("GLD", D("100"), None, D("200"))]  # GLD is 1x; avg-cost fallback uses max(1, unknown_leverage=3)
    g = _by(portfolio_limits.portfolio_caps(cfg, _inputs(cfg, held), _view()))[BC.PORTFOLIO_GROSS]
    assert g.detail["gross_now_usd"] == "60000"
    assert g.detail["priced_from_avg_cost"] == "GLD"
    assert "PRICED_FROM_AVG_COST" in g.detail["flags"]
    held = [HeldLine("GLD", D("100"), D("NaN"), D("200"))]  # unusable close -> same fallback
    g = _by(portfolio_limits.portfolio_caps(cfg, _inputs(cfg, held), _view()))[BC.PORTFOLIO_GROSS]
    assert g.detail["gross_now_usd"] == "60000"


def test_held_symbol_outside_universe_uses_unknown_leverage():
    cfg = _pcfg(max_group_gross_x=10, unknown_leverage=4)
    held = [HeldLine("TQQQ", D("10"), D("100"), D("90"))]
    g = _by(portfolio_limits.portfolio_caps(cfg, _inputs(cfg, held), _view()))[BC.PORTFOLIO_GROSS]
    assert g.detail["gross_now_usd"] == "4000"
    assert g.detail["unknown_leverage"] == "TQQQ"


@pytest.mark.parametrize("bad", [None, D("0"), D("-5"), D("NaN"), D("Infinity"), 7.5])
def test_held_line_with_no_usable_price_uses_book_max_price_never_refuses(bad):
    # Ruling R4: never a refuse-everything condition. Priced at the largest usable price in the book.
    cfg = _pcfg(max_group_gross_x=10)
    held = [HeldLine("GLD", D("10"), bad, bad), HeldLine("UPRO", D("1"), D("250"), D("90"))]
    c = _by(portfolio_limits.portfolio_caps(cfg, _inputs(cfg, held), _view()))
    g = c[BC.PORTFOLIO_GROSS]
    assert g.refusal is None
    assert g.detail["gross_now_usd"] == "8250"  # GLD 10 x 250 x max(1, 3) + UPRO 1 x 250 x 3
    assert g.detail["priced_from_fallback"] == "GLD"
    assert "PRICED_FROM_FALLBACK" in g.detail["flags"]


def test_fallback_price_includes_candidate_sizing_price():
    cfg = _pcfg(max_group_gross_x=10)
    held = [HeldLine("GLD", D("10"), None, None)]
    g = _by(portfolio_limits.portfolio_caps(cfg, _inputs(cfg, held), _view(px="400")))[BC.PORTFOLIO_GROSS]
    assert g.detail["gross_now_usd"] == "12000"  # 10 x 400 x 3


def test_avg_cost_fallback_takes_max_with_stale_close():
    cfg = _pcfg(max_group_gross_x=10)
    held = [HeldLine("GLD", D("100"), None, D("200"), stale_close=D("260"))]
    g = _by(portfolio_limits.portfolio_caps(cfg, _inputs(cfg, held), _view()))[BC.PORTFOLIO_GROSS]
    assert g.detail["gross_now_usd"] == "78000"  # 100 x max(200, 260) x 3
    held = [HeldLine("GLD", D("100"), None, D("200"), stale_close=D("150"))]
    g = _by(portfolio_limits.portfolio_caps(cfg, _inputs(cfg, held), _view()))[BC.PORTFOLIO_GROSS]
    assert g.detail["gross_now_usd"] == "60000"


# ---------------------------------------------------------------- group


def test_group_cap_from_static_group():
    cfg = _pcfg(groups={"semis_tech": ["SOXL", "TECL"]})
    held = [HeldLine("TECL", D("200"), D("100"), D("100"))]  # 60000 in group; group limit 100000
    c = _by(portfolio_limits.portfolio_caps(cfg, _inputs(cfg, held), _view()))
    assert c[BC.PORTFOLIO_GROUP].max_qty == 133  # 40000 / 300
    assert c[BC.PORTFOLIO_GROSS].max_qty == 300  # 90000 / 300
    assert "TECL" in c[BC.PORTFOLIO_GROUP].detail["group_members"]


def test_group_cap_from_correlation_exactly_at_threshold_counts_as_grouped():
    cfg = _pcfg()
    held = [HeldLine("TECL", D("200"), D("100"), D("100"))]
    t = _separated_table(cfg)
    rho = dict(t.rho)
    rho[frozenset(("SOXL", "TECL"))] = D("-0.8")  # |rho| == threshold
    c = _by(portfolio_limits.portfolio_caps(cfg, _inputs(cfg, held, CorrelationTable(t.symbols, rho)), _view()))
    assert c[BC.PORTFOLIO_GROUP].max_qty == 133
    rho[frozenset(("SOXL", "TECL"))] = D("0.7999")
    c = _by(portfolio_limits.portfolio_caps(cfg, _inputs(cfg, held, CorrelationTable(t.symbols, rho)), _view()))
    assert c[BC.PORTFOLIO_GROUP].max_qty == 333  # TECL no longer grouped


def test_unknown_or_too_short_pair_counts_as_grouped():
    cfg = _pcfg()
    held = [HeldLine("TECL", D("200"), D("100"), D("100"))]
    t = _separated_table(cfg)
    rho = dict(t.rho)
    rho[frozenset(("SOXL", "TECL"))] = None
    c = _by(portfolio_limits.portfolio_caps(cfg, _inputs(cfg, held, CorrelationTable(t.symbols, rho)), _view()))
    assert c[BC.PORTFOLIO_GROUP].max_qty == 133
    # a symbol absent from the table entirely is grouped too
    held = [HeldLine("ZZZZ", D("200"), D("100"), D("100"))]
    c = _by(portfolio_limits.portfolio_caps(cfg, _inputs(cfg, held), _view()))
    assert c[BC.PORTFOLIO_GROUP].max_qty == 133


def test_correlations_prestep_short_series_is_none_and_spearman_matches_portfolio_risk():
    from event_desk import portfolio_risk  # test-only parity reference

    cfg = _pcfg()
    rng = random.Random(3)
    d0 = dt.date(2026, 9, 1)
    a = {d0 + dt.timedelta(days=i): rng.gauss(0, 0.02) for i in range(60)}
    b = {k: v * 0.7 + rng.gauss(0, 0.01) for k, v in a.items()}
    short = dict(list(a.items())[:10])
    t = portfolio_limits.correlations(cfg, {"SOXL": a, "TECL": b, "GLD": short, "GLL": {d0: float("nan")}})
    ref = portfolio_risk.spearman(a, b)
    assert abs(float(t.rho[frozenset(("SOXL", "TECL"))]) - ref) < 1e-9
    assert isinstance(t.rho[frozenset(("SOXL", "TECL"))], Decimal)
    assert t.rho[frozenset(("SOXL", "GLD"))] is None  # 10 < corr_min_returns
    assert "GLL" not in t.symbols  # a non-finite series is unusable -> unknown -> grouped


# ---------------------------------------------------------------- opposite direction


@pytest.mark.parametrize("held_sym, cand", [("SOXL", "SOXS"), ("SOXS", "SOXL"), ("GLL", "UGL")])
def test_opposite_direction_conflict_when_held(held_sym, cand):
    cfg = _pcfg()
    held = [HeldLine(held_sym, D("5"), D("100"), D("100"))]
    v = _view(symbol=cand)
    cands = portfolio_limits.portfolio_caps(cfg, _inputs(cfg, held), v)
    r = resolve(v, cands)
    assert r.qty == 0 and r.binding is BC.OPPOSITE_DIRECTION_CONFLICT
    assert r.refusals[0].startswith("OPPOSITE_DIRECTION_CONFLICT: ")


def test_reservation_alone_triggers_conflict():
    cfg = _pcfg()
    v = _view(symbol="SOXS", reserved={"SOXL": "1000"})
    r = resolve(v, portfolio_limits.portfolio_caps(cfg, _inputs(cfg), v))
    assert r.qty == 0 and r.binding is BC.OPPOSITE_DIRECTION_CONFLICT


def test_conflict_holds_while_held_qty_nonzero_regardless_of_pending_sale():
    # A sale in flight does not reduce held qty in the snapshot; held qty is what counts.
    cfg = _pcfg()
    held = [HeldLine("SOXL", D("1"), D("100"), D("100"))]
    v = _view(symbol="SOXS")
    assert resolve(v, portfolio_limits.portfolio_caps(cfg, _inputs(cfg, held), v)).qty == 0
    held = [HeldLine("SOXL", D("0"), D("100"), D("100"))]  # flat: no conflict
    assert resolve(v, portfolio_limits.portfolio_caps(cfg, _inputs(cfg, held), v)).qty > 0


def test_same_direction_or_unpaired_is_not_a_conflict():
    cfg = _pcfg()
    held = [HeldLine("SPXU", D("5"), D("100"), D("100"))]
    v = _view(symbol="SOXS")  # SPXU is not paired with SOXS
    r = resolve(v, portfolio_limits.portfolio_caps(cfg, _inputs(cfg, held), v))
    assert r.qty > 0 and not r.refusals


# ---------------------------------------------------------------- config (no defaults)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda c: c.pop("portfolio_limits"),
        lambda c: c["portfolio_limits"].pop("max_gross_x"),
        lambda c: c["portfolio_limits"].pop("groups"),
        lambda c: c["portfolio_limits"].pop("opposite_pairs"),
        lambda c: c["portfolio_limits"].update(max_gross_x=0),
        lambda c: c["portfolio_limits"].update(max_gross_x=-1.5),
        lambda c: c["portfolio_limits"].update(max_gross_x=float("nan")),
        lambda c: c["portfolio_limits"].update(max_gross_x=float("inf")),
        lambda c: c["portfolio_limits"].update(max_gross_x=True),
        lambda c: c["portfolio_limits"].update(max_gross_x="1.5"),
        lambda c: c["portfolio_limits"].update(max_group_gross_x=50),
        lambda c: c["portfolio_limits"].update(corr_threshold=1.5),
        lambda c: c["portfolio_limits"].update(corr_lookback_returns=60.0),
        lambda c: c["portfolio_limits"].update(corr_min_returns=5),
        lambda c: c["portfolio_limits"].update(unknown_leverage=0),
        lambda c: c["portfolio_limits"].update(typo_key=1),
        lambda c: c["portfolio_limits"].update(groups={"g": ["SOXL", "NOPE"]}),
        lambda c: c["portfolio_limits"].update(opposite_pairs={"p": ["SOXL"]}),
        lambda c: c["portfolio_limits"].update(opposite_pairs={"p": ["SOXL", "SOXL"]}),
        lambda c: c.pop("etf"),
        lambda c: c["etf"].append({"symbol": "SOXL", "leverage": 3, "side": "LONG"}),
        lambda c: c["etf"].append({"symbol": "XYZ", "leverage": 3.0, "side": "LONG"}),
        lambda c: c["etf"].append({"symbol": "XYZ", "leverage": 3, "side": "SIDEWAYS"}),
    ],
)
def test_missing_or_invalid_config_is_named_refusal(mutate):
    cfg = copy.deepcopy(_cfg())
    mutate(cfg)
    res = portfolio_limits.load_config(cfg)
    assert isinstance(res, buy_caps.ConfigInvalid)
    assert res.code == "PORTFOLIO_CONFIG_INVALID"
    cands = portfolio_limits.make_portfolio_caps(res, PortfolioInputs(held=(), groups=None))(_view())
    r = resolve(_view(), cands)
    assert r.qty == 0 and r.refusals[0].startswith("PORTFOLIO_CONFIG_INVALID: ")


def test_load_config_does_not_raise_on_garbage():
    for junk in (None, 5, "x", [], {"portfolio_limits": None}, {"portfolio_limits": {"groups": 3}}):
        assert isinstance(portfolio_limits.load_config(junk), buy_caps.ConfigInvalid)


def test_config_values_are_decimal():
    cfg = _pcfg()
    assert cfg.max_gross_x == D("1.5") and isinstance(cfg.corr_threshold, Decimal)


def test_factory_reads_reservations_from_the_view_at_call_time():
    cfg = _pcfg(max_group_gross_x=10)
    fn = portfolio_limits.make_portfolio_caps(cfg, _inputs(cfg))
    assert _by(fn(_view()))[BC.PORTFOLIO_GROSS].max_qty == 500
    assert _by(fn(_view(reserved={"UPRO": "10000"})))[BC.PORTFOLIO_GROSS].max_qty == 400


def test_factory_never_raises_on_bad_inputs():
    cfg = _pcfg()
    for inputs in (None, PortfolioInputs(held=("x",), groups=None), PortfolioInputs(held=(HeldLine("GLD", 1.5, None, None),), groups=3)):
        cands = portfolio_limits.make_portfolio_caps(cfg, inputs)(_view())
        assert resolve(_view(), cands).qty == 0


# ---------------------------------------------------------------- whole chain, brute force, real config


def test_deploy_day_missing_section_whole_chain_is_named_refusal():
    cfg = _cfg()
    cfg.pop("portfolio_limits")
    pc = portfolio_limits.load_config(cfg)
    table = portfolio_limits.correlations(pc, {"SOXL": {dt.date(2026, 9, 1): 0.01}})
    groups = portfolio_limits.build_groups(pc, table)
    fn = portfolio_limits.make_portfolio_caps(pc, PortfolioInputs(held=(), groups=groups))
    r = resolve(_view(), fn(_view()))
    assert r.qty == 0 and len(r.refusals) == 2 and r.refusals[0].startswith("PORTFOLIO_CONFIG_INVALID: ")
    assert r.refusals[1] == "BUY_CAPS_ZERO_QTY: PORTFOLIO_GROSS"
    assert portfolio_limits.build_groups(_pcfg(), None).grouped("SOXL", "GLD")
    assert portfolio_limits.correlations(_pcfg(), None).symbols == frozenset()


def test_brute_force_random_books():
    rng = random.Random(42)
    syms = [s for s, _, _ in UNIVERSE] + ["TQQQ"]
    lev = {s: lv for s, lv, _ in UNIVERSE}
    for _ in range(600):
        cfg = _pcfg(
            max_gross_x=rng.choice([0.5, 1.0, 1.5, 3.0]),
            max_group_gross_x=rng.choice([0.25, 0.5, 1.0]),
            groups={"g": ["SOXL", "TECL"]},
            opposite_pairs={},
        )
        rho = {frozenset((a, b)): D(str(round(rng.uniform(-1, 1), 3))) for i, a in enumerate(syms) for b in syms[i + 1 :]}
        table = CorrelationTable(frozenset(syms), rho)
        held = []
        for s in rng.sample(syms, rng.randint(0, 5)):
            close = rng.choice([None, D(rng.randint(100, 20000)) / 100])
            held.append(HeldLine(s, D(rng.randint(0, 300)), close, D(rng.randint(100, 20000)) / 100))
        reserved = {s: str(D(rng.randint(0, 2000000)) / 100) for s in rng.sample(syms, rng.randint(0, 3))}
        cand = rng.choice([s for s, _, _ in UNIVERSE])
        hq = str(sum((h.qty for h in held if h.symbol == cand), D(0)))
        v = _view(symbol=cand, px=str(D(rng.randint(100, 30000)) / 100), nlv=str(rng.randint(10000, 500000)), reserved=reserved, held_qty=hq)
        c = _by(portfolio_limits.portfolio_caps(cfg, _inputs(cfg, held, table), v))
        if BC.OPPOSITE_DIRECTION_CONFLICT in c:  # derived same-theme pairs can conflict; covered elsewhere
            continue
        # independent recomputation
        exp = {}
        for h in held:
            if h.qty == 0:
                continue
            lv = lev.get(h.symbol, 3)
            px = h.close if h.close is not None else h.avg_cost
            if h.close is None:
                lv = max(lv, 3)
            exp[h.symbol] = exp.get(h.symbol, D(0)) + h.qty * px * lv
        for s, a in v.reserved_buy_by_symbol.items():
            exp[s] = exp.get(s, D(0)) + a * lev.get(s, 3)
        per = v.sizing_price * lev[cand]
        static = {"SOXL", "TECL"}

        def grouped(s, cand=cand, rho=rho, static=static):
            return s == cand or ({s, cand} <= static) or abs(rho[frozenset((s, cand))]) >= D("0.8")

        for con, now, lim in (
            (BC.PORTFOLIO_GROSS, sum(exp.values(), D(0)), v.nlv * cfg.max_gross_x),
            (BC.PORTFOLIO_GROUP, sum((a for s, a in exp.items() if grouped(s)), D(0)), v.nlv * cfg.max_group_gross_x),
        ):
            q = c[con].max_qty
            assert now + (q + 1) * per > lim
            if q >= 1:
                assert now + q * per <= lim and c[con].refusal is None
            else:
                assert c[con].refusal is not None


from fractions import Fraction  # noqa: E402


def test_random_28_digit_nlv_matches_fraction_reference():
    rng = random.Random(1220)
    lev = {s: lv for s, lv, _ in UNIVERSE}
    for _ in range(5000):
        cfg = _pcfg(max_gross_x=rng.choice([0.5, 1.5, 2.25]), max_group_gross_x=10, opposite_pairs={})
        nlv = D(rng.randint(10**22, 10**28 - 1)).scaleb(-rng.randint(18, 23))
        held = [HeldLine(s, D(rng.randint(1, 3000)) / 7 if False else D(rng.randint(1, 3000)), D(rng.randint(1, 10**6)) / 100, None)
                for s in rng.sample([s for s, _, _ in UNIVERSE], rng.randint(0, 4))]
        cand = rng.choice([s for s, _, _ in UNIVERSE])
        px = D(rng.randint(1, 10**6)) / 100
        hq = str(sum((h.qty for h in held if h.symbol == cand), D(0)))
        v = _view(symbol=cand, px=str(px), nlv=str(nlv), held_qty=hq)
        c = _by(portfolio_limits.portfolio_caps(cfg, _inputs(cfg, held), v))
        if BC.OPPOSITE_DIRECTION_CONFLICT in c:
            continue
        g = c[BC.PORTFOLIO_GROSS]
        now = sum((Fraction(h.qty) * Fraction(h.close) * lev[h.symbol] for h in held), Fraction(0))
        room = Fraction(nlv) * Fraction(cfg.max_gross_x) - now
        per = Fraction(px) * lev[cand]
        ref = max(0, room // per) if room >= 0 else 0
        assert g.max_qty == ref



# ---------------------------------------------------------------- hardening round


def test_held_book_must_match_view_held_qty():
    cfg = _pcfg()
    r = resolve(_view(held_qty="5"), portfolio_limits.portfolio_caps(cfg, _inputs(cfg, ()), _view(held_qty="5")))
    assert r.qty == 0 and r.refusals[0].startswith("PORTFOLIO_INPUT_INVALID: ")
    held = [HeldLine("SOXL", D("5"), D("100"), D("100"))]
    v = _view(held_qty="5")
    c = _by(portfolio_limits.portfolio_caps(cfg, _inputs(cfg, held), v))
    assert c[BC.PORTFOLIO_GROSS].refusal is None
    v = _view(held_qty="4")
    r = resolve(v, portfolio_limits.portfolio_caps(cfg, _inputs(cfg, held), v))
    assert r.qty == 0 and r.refusals[0].startswith("PORTFOLIO_INPUT_INVALID: ")


def _real_cfg(opposite_pairs=None):
    import tomllib
    from pathlib import Path

    cfg = tomllib.loads((Path(portfolio_limits.__file__).parent / "config" / "desk.toml").read_text(encoding="utf-8"))
    cfg["portfolio_limits"] = {
        "max_gross_x": 1.5, "max_group_gross_x": 1.0, "corr_threshold": 0.8, "corr_lookback_returns": 60,
        "corr_min_returns": 20, "unknown_leverage": 3, "groups": {}, "opposite_pairs": opposite_pairs or {},
    }  # fmt: skip
    pc = portfolio_limits.load_config(cfg)
    assert isinstance(pc, portfolio_limits.PortfolioConfig), pc
    return pc


REAL_DERIVED = {
    ("SPXU", "UPRO"), ("SOXL", "SOXS"), ("TECL", "TECS"), ("FAS", "FAZ"), ("LABD", "LABU"), ("TNA", "TZA"), ("ERX", "ERY"),
    ("GLD", "GLL"), ("GLL", "UGL"), ("AGQ", "ZSL"), ("SLV", "ZSL"), ("TMF", "TMV"),
}  # fmt: skip  (22-fund desk.toml after main 087aec4 removed IBIT/BITU/SBIT/ETHA)


def test_opposite_pairs_derived_from_real_universe():
    pc = _real_cfg()
    assert {tuple(sorted(p)) for p in pc.opposite_pairs} == REAL_DERIVED


@pytest.mark.parametrize("held_sym, cand", [("SOXS", "SOXL"), ("SOXL", "SOXS"), ("GLL", "UGL"), ("ZSL", "AGQ")])
def test_real_universe_conflict_with_empty_configured_pairs(held_sym, cand):
    pc = _real_cfg()
    held = [HeldLine(held_sym, D("5"), D("30"), D("30"))]
    v = _view(symbol=cand, px="30")
    r = resolve(v, portfolio_limits.portfolio_caps(pc, _inputs(pc, held, CorrelationTable(frozenset(), {})), v))
    assert r.qty == 0 and r.binding is BC.OPPOSITE_DIRECTION_CONFLICT


def test_real_universe_other_theme_long_is_not_a_conflict():
    pc = _real_cfg()
    held = [HeldLine("SOXS", D("5"), D("30"), D("30"))]
    v = _view(symbol="GLD", px="30")
    c = _by(portfolio_limits.portfolio_caps(pc, _inputs(pc, held, CorrelationTable(frozenset(), {})), v))
    assert BC.OPPOSITE_DIRECTION_CONFLICT not in c


def test_configured_pairs_only_add():
    pc = _real_cfg({"extra": ["SOXL", "TECS"]})
    pairs = {tuple(sorted(p)) for p in pc.opposite_pairs}
    assert REAL_DERIVED <= pairs and ("SOXL", "TECS") in pairs


def test_missing_theme_is_config_invalid():
    cfg = _cfg()
    del cfg["etf"][0]["theme"]
    assert isinstance(portfolio_limits.load_config(cfg), buy_caps.ConfigInvalid)
