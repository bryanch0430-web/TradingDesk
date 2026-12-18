"""Phase 4 item 8 pure core: corporate actions (offline, exact Decimal, no I/O, nothing reads the clock)."""

from __future__ import annotations

import ast
import datetime as dt
import random
from decimal import Decimal
from pathlib import Path

import pytest

from event_desk.corporate_actions import (
    BarAdjustment,
    Continuity,
    CorporateAction,
    CorporateActionConfigError,
    adjust_bars,
    adjust_position,
    adjust_price_level,
    classify_continuity,
    load_actions,
    pending_actions,
)
from event_desk.data import Bar

D = dt.date
EFF = D(2026, 7, 15)


ASOF = D(2026, 8, 31)


def _buckets_ok(r, actions, symbol):
    sel = sorted(a.key for a in actions if a.symbol == symbol)
    got = sorted(r.applied + r.skipped_provider_adjusted + r.ambiguous + r.not_yet_effective)
    assert got == sel, (got, sel)  # every selected action lands in exactly one bucket


def adjl(bars, actions, force=False, **kw):
    """Test helper: the new API returns a BarAdjustment; most tests only want the bars."""
    actions = list(actions)
    kw.setdefault("symbol", actions[0].symbol)
    kw.setdefault("as_of", ASOF)
    if force:
        kw["force_keys"] = [a.key for a in actions if a.effective_date <= kw["as_of"] and a.symbol == kw["symbol"].upper()]
    r = adjust_bars(bars, actions, **kw)
    _buckets_ok(r, actions, kw["symbol"].upper())
    return r.bars


def act(sym="SOXS", eff=EFF, new=1, old=10, kind="REVERSE_SPLIT"):
    return CorporateAction(sym, eff, new, old, kind)


def bar(d, c, v=100, o=None, h=None, lo=None):
    c = Decimal(str(c))
    return Bar(
        d,
        Decimal(str(o)) if o is not None else c,
        Decimal(str(h)) if h is not None else c,
        Decimal(str(lo)) if lo is not None else c,
        c,
        Decimal(str(v)),
    )


# ---------------------------------------------------------------- load_actions


def _row(**kw):
    r = {"symbol": "SOXS", "effective_date": "2026-07-15", "new_shares": 1, "old_shares": 10, "kind": "REVERSE_SPLIT"}
    r.update(kw)
    return r


def test_load_actions_ok_sorted_and_date_types():
    cfg = {
        "corporate_actions": [
            _row(symbol="TZA", effective_date=D(2026, 7, 15)),  # TOML bare date -> datetime.date
            _row(symbol="SOXS"),
            _row(symbol="SOXS", effective_date="2025-01-02", new_shares=2, old_shares=1, kind="FORWARD_SPLIT"),
        ]
    }
    out = load_actions(cfg)
    assert [(a.symbol, a.effective_date) for a in out] == [("SOXS", D(2025, 1, 2)), ("SOXS", EFF), ("TZA", EFF)]
    assert out[1] == act()
    assert out[0].kind == "FORWARD_SPLIT"


def test_load_actions_missing_section_is_empty():
    assert load_actions({}) == []
    assert load_actions({"corporate_actions": []}) == []


def test_load_actions_lists_every_bad_row():
    cfg = {
        "corporate_actions": [
            _row(symbol=""),
            _row(effective_date="15/07/2026"),
            _row(new_shares=0),
            _row(old_shares=-3),
            _row(new_shares=True),
            _row(new_shares=1.0),
            _row(kind="MERGER"),
            _row(new_shares=3, old_shares=3),
            _row(new_shares=1, old_shares=10, kind="FORWARD_SPLIT"),
            _row(new_shares=10, old_shares=1, kind="REVERSE_SPLIT"),
            {"symbol": "X"},
            _row(bogus=1),
            "not a table",
            _row(effective_date=dt.datetime(2026, 7, 15, 9, 30)),
        ]
    }
    with pytest.raises(CorporateActionConfigError) as ei:
        load_actions(cfg)
    assert len(ei.value.errors) >= 14
    text = str(ei.value)
    for i in range(14):
        assert f"corporate_actions[{i}]" in text


def test_load_actions_duplicate_symbol_date_is_error():
    with pytest.raises(CorporateActionConfigError) as ei:
        load_actions({"corporate_actions": [_row(), _row(new_shares=1, old_shares=5)]})
    assert any("duplicate" in e for e in ei.value.errors)


def test_load_actions_section_not_a_list():
    with pytest.raises(CorporateActionConfigError):
        load_actions({"corporate_actions": {"symbol": "SOXS"}})


def test_error_is_named_exception_type():
    assert issubclass(CorporateActionConfigError, ValueError)


def test_action_validates_on_construction():
    for bad in (dict(new=0), dict(old=0), dict(new=1, old=1), dict(new=True), dict(kind="X")):
        with pytest.raises(ValueError):
            act(**bad)


# ---------------------------------------------------------------- adjust_bars


def test_reverse_split_adjusts_before_only():
    bars = [
        bar(D(2026, 7, 13), "5.00", 1000, o="4.90", h="5.10", lo="4.80"),
        bar(D(2026, 7, 14), "6.00", 2000),
        bar(EFF, "60.00", 200),
        bar(D(2026, 7, 16), "61.00", 210),
    ]
    out = adjl(bars, [act()])
    assert out is not bars and len(out) == 4
    assert (out[0].o, out[0].h, out[0].lo, out[0].c, out[0].v) == (
        Decimal("49.00"),
        Decimal("51.00"),
        Decimal("48.00"),
        Decimal("50.00"),
        Decimal("100"),
    )
    assert out[1].c == Decimal("60.00") and out[1].v == Decimal("200")
    assert out[2] == bars[2] and out[3] == bars[3]
    assert [b.d for b in out] == [b.d for b in bars]


def test_inputs_never_mutated():
    bars = [bar(D(2026, 7, 14), "6.00", 2000), bar(EFF, "60.00", 200)]
    snap = list(bars)
    actions = [act()]
    out = adjl(bars, actions)
    assert bars == snap and actions == [act()]
    assert out[0] is not bars[0]
    # bars at or after the date: new list, but equal values
    assert out[1] == bars[1]


def test_dollar_volume_preserved_to_the_cent():
    rng = random.Random(3)
    bars = [bar(D(2026, 7, 1) + dt.timedelta(days=i), Decimal(rng.randint(100, 99999)) / 100, rng.randint(1, 10**7)) for i in range(10)]
    bars.append(bar(EFF, "55.55", 10))
    for a in (act(), act(new=2, old=1, kind="FORWARD_SPLIT"), act(new=3, old=1, kind="FORWARD_SPLIT"), act(new=2, old=7, kind="REVERSE_SPLIT")):
        out = adjl(bars, [a], force=True)
        for b0, b1 in zip(bars, out, strict=True):
            assert abs(b0.c * b0.v - b1.c * b1.v) < Decimal("0.005")
        if a.new_shares == 1:
            for b0, b1 in zip(bars[:10], out[:10], strict=True):
                assert b0.c * b0.v == b1.c * b1.v  # exact when the ratio terminates


def test_forward_two_for_one_same_code():
    a = act(new=2, old=1, kind="FORWARD_SPLIT")
    bars = [bar(D(2026, 7, 14), "100.00", 1000), bar(EFF, "50.00", 2000)]
    assert adjl(bars, [a]) == bars  # factor 2 <= 6.25: never auto-classified
    out = adjl(bars, [a], force=True)
    assert out[0].c == Decimal("50.00") and out[0].v == Decimal("2000")
    assert out[1] == bars[1]


def test_compose_several_actions_same_symbol():
    a1 = act(eff=D(2026, 3, 2), new=2, old=1, kind="FORWARD_SPLIT")
    a2 = act(eff=D(2026, 7, 15))
    bars = [
        bar(D(2026, 2, 27), "10.00", 1000),
        bar(D(2026, 3, 2), "5.00", 2000),
        bar(D(2026, 7, 14), "5.50", 2000),
        bar(D(2026, 7, 15), "55.00", 200),
    ]
    out = adjl(bars, [a2, a1], force=True)
    # before 03-02: x(1/2) then x10 = x5 ; between: x10 ; after: unchanged
    assert [b.c for b in out] == [Decimal("50.00"), Decimal("50.00"), Decimal("55.00"), Decimal("55.00")]
    assert [b.v for b in out] == [Decimal("200"), Decimal("200"), Decimal("200"), Decimal("200")]


def test_other_symbols_need_explicit_symbol():
    bars = [bar(D(2026, 7, 14), "6.00"), bar(EFF, "60.00")]
    with pytest.raises(TypeError):
        adjust_bars(bars, [act("SOXS"), act("TECS")])  # symbol= is keyword-only and required
    out = adjl(bars, [act("SOXS"), act("TECS")], symbol="tecs")
    assert out[0].c == Decimal("60.00")
    assert adjl(bars, [act("SOXS")], symbol="TZA")[0].c == Decimal("6.00")


def test_accepts_mappings_and_objects():
    class Obj:
        def __init__(self, d, c, v):
            self.d, self.o, self.h, self.lo, self.c, self.v = d, c, c, c, c, v

    m = [
        {"d": D(2026, 7, 14), "o": Decimal("6"), "h": Decimal("6"), "lo": Decimal("6"), "c": Decimal("6"), "v": Decimal("20"), "extra": "x"},
        {"d": EFF, "o": Decimal("60"), "h": Decimal("60"), "lo": Decimal("60"), "c": Decimal("60"), "v": Decimal("2")},
    ]
    out = adjl(m, [act()])
    assert out[0]["c"] == Decimal("60") and out[0]["v"] == Decimal("2") and out[0]["extra"] == "x"
    assert m[0]["c"] == Decimal("6")
    with pytest.raises(TypeError):
        adjl([Obj(D(2026, 7, 14), Decimal("6"), Decimal("20")), Obj(EFF, Decimal("60"), Decimal("2"))], [act()])


def test_float_values_rejected():
    bars = [Bar(D(2026, 7, 14), 6.0, 6.0, 6.0, 6.0, 20.0), bar(EFF, "60")]  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        adjl(bars, [act()], force=True)


def test_future_action_changes_nothing():
    bars = [bar(D(2026, 7, 13), "6.00"), bar(D(2026, 7, 14), "6.10")]
    out = adjl(bars, [act()], as_of=D(2026, 7, 14))  # effective 07-15 is after as_of
    assert out == bars
    # explicit as_of before the date also changes nothing even if later bars exist
    later = bars + [bar(EFF, "61.00")]
    assert adjl(later, [act()], as_of=D(2026, 7, 14)) == later


def test_adjust_twice_is_idempotent_by_design():
    bars = [bar(D(2026, 7, 13) + dt.timedelta(days=i), "6.00" if i < 2 else "60.00", 100) for i in range(4)]
    once = adjl(bars, [act()])
    twice = adjl(once, [act()])
    assert once[0].c == Decimal("60.00") and twice == once


def test_adjust_skips_provider_adjusted_series():
    bars = [bar(D(2026, 7, 14), "60.00", 100), bar(EFF, "61.00", 100)]
    assert adjl(bars, [act()]) == bars


def test_force_keys_forces_adjustment():
    bars = [bar(D(2026, 7, 14), "60.00", 100), bar(EFF, "61.00", 100)]
    assert adjl(bars, [act()], force=True)[0].c == Decimal("600.00")


# ---------------------------------------------------------------- classify_continuity


def test_classify_raw_adjusted_ambiguous():
    raw = [bar(D(2026, 7, 14), "6.00"), bar(EFF, "60.00")]
    adj = [bar(D(2026, 7, 14), "60.00"), bar(EFF, "61.00")]
    odd = [bar(D(2026, 7, 14), "6.00"), bar(EFF, "6.00")]
    assert classify_continuity(raw, act()) is Continuity.RAW
    assert classify_continuity(adj, act()) is Continuity.PROVIDER_ADJUSTED
    assert classify_continuity([bar(D(2026, 7, 14), "6.00"), bar(EFF, "6.20")], act()) is Continuity.PROVIDER_ADJUSTED
    assert classify_continuity([bar(D(2026, 7, 14), "6.00"), bar(EFF, "25.00")], act()) is Continuity.RAW  # 4.17/10 = 0.42
    assert classify_continuity([bar(D(2026, 7, 14), "6.00"), bar(EFF, "18.00")], act()) is Continuity.AMBIGUOUS
    assert odd and classify_continuity(odd, act()) is Continuity.PROVIDER_ADJUSTED


def test_classify_three_x_fund_big_day_still_adjusted():
    # a real +/-15% day on the split day must not read as RAW for a 1:10 reverse split
    adj = [bar(D(2026, 7, 14), "60.00"), bar(EFF, "69.00")]
    assert classify_continuity(adj, act()) is Continuity.PROVIDER_ADJUSTED


def test_classify_missing_bars_ambiguous():
    assert classify_continuity([], act()) is Continuity.AMBIGUOUS
    assert classify_continuity([bar(D(2026, 7, 14), "6.00")], act()) is Continuity.AMBIGUOUS
    assert classify_continuity([bar(EFF, "60.00")], act()) is Continuity.AMBIGUOUS
    far = [bar(D(2026, 6, 1), "6.00"), bar(D(2026, 8, 1), "60.00")]
    assert classify_continuity(far, act()) is Continuity.AMBIGUOUS
    assert classify_continuity([bar(D(2026, 7, 14), "0"), bar(EFF, "60.00")], act()) is Continuity.AMBIGUOUS


def test_classify_small_ratios_never_auto_classified():
    pre = D(2026, 7, 14)
    for a in (act(new=2, old=1, kind="FORWARD_SPLIT"), act(new=3, old=2, kind="FORWARD_SPLIT"), act(new=1, old=2), act(new=1, old=4)):
        for c in (30, 50, 51, 75, 100, 200):
            assert classify_continuity([bar(pre, 100), bar(EFF, c)], a) is Continuity.AMBIGUOUS
    two = act(new=2, old=1, kind="FORWARD_SPLIT")
    assert classify_continuity([bar(pre, 100), bar(EFF, 60)], two) is Continuity.AMBIGUOUS  # adjusted series, -40% day
    assert classify_continuity([bar(pre, 50), bar(EFF, 35)], two) is Continuity.AMBIGUOUS


def test_classify_plausible_range_parameter_and_never_drops_bars():
    bars = [bar(D(2026, 7, 14), "6.00"), bar(EFF, "9.00")]
    snap = list(bars)
    assert classify_continuity(bars, act()) is Continuity.PROVIDER_ADJUSTED
    assert classify_continuity(bars, act(), plausible_range=(Decimal("0.9"), Decimal("1.2"))) is Continuity.AMBIGUOUS
    assert bars == snap
    for bad in ((Decimal("0"), Decimal("2")), (Decimal("2"), Decimal("1")), (Decimal("0.4"),)):
        with pytest.raises(ValueError):
            classify_continuity(bars, act(), plausible_range=bad)  # type: ignore[arg-type]
    assert not hasattr(classify_continuity, "tolerance")


def test_classify_unsorted_input_ok():
    bars = [bar(EFF, "60.00"), bar(D(2026, 7, 14), "6.00"), bar(D(2026, 7, 13), "6.10")]
    assert classify_continuity(bars, act()) is Continuity.RAW


# ---------------------------------------------------------------- positions and levels


def test_adjust_position_floor_and_remainder():
    r = adjust_position(1234, act())
    assert r.new_qty == 123 and r.fractional_remainder == Decimal("0.4")
    assert isinstance(r.new_qty, int) and isinstance(r.fractional_remainder, Decimal)
    r = adjust_position(Decimal("105"), act())
    assert (r.new_qty, r.fractional_remainder) == (10, Decimal("0.5"))
    r = adjust_position(9, act())
    assert (r.new_qty, r.fractional_remainder) == (0, Decimal("0.9"))  # never rounds up
    r = adjust_position(1230, act())
    assert (r.new_qty, r.fractional_remainder) == (123, Decimal("0"))


def test_adjust_position_never_invents_shares():
    rng = random.Random(11)
    for _ in range(300):
        q = rng.randint(0, 10**6)
        for a in (act(), act(new=2, old=7), act(new=3, old=1, kind="FORWARD_SPLIT")):
            r = adjust_position(q, a)
            exact = Decimal(q) * a.new_shares / a.old_shares
            assert r.new_qty <= exact < r.new_qty + 1
            assert 0 <= r.fractional_remainder < 1
            assert abs(Decimal(r.new_qty) + r.fractional_remainder - exact) < Decimal("1e-40")


def test_adjust_position_forward_and_bad_input():
    r = adjust_position(7, act(new=2, old=1, kind="FORWARD_SPLIT"))
    assert (r.new_qty, r.fractional_remainder) == (14, Decimal("0"))
    for bad in (-1, Decimal("1.5"), 2.0, True, None, "5"):
        with pytest.raises((ValueError, TypeError)):
            adjust_position(bad, act())  # type: ignore[arg-type]


def test_adjust_price_level():
    assert adjust_price_level(Decimal("5.00"), act()) == Decimal("50.00")
    assert adjust_price_level(Decimal("100"), act(new=2, old=1, kind="FORWARD_SPLIT")) == Decimal("50")
    assert isinstance(adjust_price_level(Decimal("1"), act()), Decimal)
    with pytest.raises(TypeError):
        adjust_price_level(5.0, act())  # type: ignore[arg-type]


# ---------------------------------------------------------------- pending_actions


def test_pending_actions():
    a1 = act("SOXS")
    a2 = act("TECS")
    a3 = act("TZA")
    fut = act("SOXS", eff=D(2027, 1, 4))
    other = act("AAPL", eff=D(2020, 8, 31), new=4, old=1, kind="FORWARD_SPLIT")
    allx = [a1, a2, a3, fut, other]
    today = D(2026, 12, 18)
    assert pending_actions(allx, {"SOXS", "TECS"}, today, set()) == [a1, a2]
    assert pending_actions(allx, {"SOXS", "TECS"}, today, {a1.key}) == [a2]
    assert pending_actions(allx, {"soxs"}, today, {a1}) == []  # objects accepted, symbols case-insensitive
    assert pending_actions(allx, set(), today, set()) == []
    assert pending_actions(allx, {"SOXS"}, D(2026, 7, 14), set()) == []  # day before: not pending
    assert pending_actions(allx, {"SOXS"}, EFF, set()) == [a1]  # effective on `today`: pending
    assert pending_actions(allx, {"SOXS"}, D(2027, 1, 4), set()) == [a1, fut]
    assert pending_actions([fut], {"SOXS"}, today, set()) == []


# ---------------------------------------------------------------- SOXS / TECS / TZA fixture


def _weekdays(start, n):
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d += dt.timedelta(days=1)
    return out


def _fixture():
    """Continuous series P (current basis), inverse Q, plus the RAW series a lagging provider would hold."""
    rng = random.Random(42)
    days = _weekdays(D(2026, 4, 20), 85)
    p, q = Decimal("8.0000"), Decimal("40.0000")
    P, Q, V = [], [], []
    for _ in days:
        r = Decimal(rng.randint(-600, 600)) / Decimal(10000)
        noise = Decimal(rng.randint(-100, 100)) / Decimal(10000)
        p = (p * (1 + r)).quantize(Decimal("0.0001"))
        q = (q * (1 - r * Decimal("0.9") + noise)).quantize(Decimal("0.0001"))
        P.append(p), Q.append(q), V.append(Decimal(rng.randint(500_000, 3_000_000)))
    raw = []
    for d, c, v in zip(days, P, V, strict=True):
        if d < EFF:  # old basis: 10x the shares at 1/10 the price
            raw.append(Bar(d, c / 10, c / 10, c / 10, c / 10, v * 10))
        else:
            raw.append(Bar(d, c, c, c, c, v))
    return days, P, Q, V, raw


def _rets(closes):
    return [float(b / a - 1) for a, b in zip(closes, closes[1:], strict=False)]


def _spearman_fn():
    try:
        from event_desk.portfolio_risk import spearman  # pure; try the repo helper first

        return spearman
    except Exception:  # pragma: no cover - fallback local helper

        def ranks(x):
            order = sorted(range(len(x)), key=lambda i: x[i])
            r = [0.0] * len(x)
            for k, i in enumerate(order):
                r[i] = float(k)
            return r

        def sp(r1, r2):
            ds = sorted(set(r1) & set(r2))
            a, b = ranks([r1[d] for d in ds]), ranks([r2[d] for d in ds])
            ma, mb = sum(a) / len(a), sum(b) / len(b)
            num = sum((x - ma) * (y - mb) for x, y in zip(a, b, strict=True))
            den = (sum((x - ma) ** 2 for x in a) * sum((y - mb) ** 2 for y in b)) ** 0.5
            return num / den

        return sp


@pytest.mark.parametrize("sym", ["SOXS", "TECS", "TZA"])
def test_fixture_reverse_split_continuity(sym):
    days, P, Q, V, raw = _fixture()
    actions = [act("SOXS"), act("TECS"), act("TZA")]
    i = days.index(EFF)
    raw_step = raw[i].c / raw[i - 1].c - 1
    assert raw_step > Decimal("8")  # about +900% before adjustment
    assert classify_continuity(raw, act(sym)) is Continuity.RAW
    adj = adjl(raw, actions, symbol=sym)
    assert [b.c for b in adj] == P  # exact recovery of the continuous series
    assert [b.v for b in adj] == V
    rets = _rets([b.c for b in adj])
    assert max(abs(r) for r in rets) < 0.5
    assert classify_continuity(adj, act(sym)) is Continuity.PROVIDER_ADJUSTED
    # the raw series input was not changed
    assert raw[i - 1].c == P[i - 1] / 10


def test_fixture_spearman_unaffected_by_split():
    days, P, Q, V, raw = _fixture()
    sp = _spearman_fn()
    adj = adjl(raw, [act("SOXS")])
    window = days[-61:]
    qd = dict(zip(days, Q, strict=True))
    q_ret = {d: float(qd[d] / qd[a] - 1) for a, d in zip(window, window[1:], strict=False)}
    s_adj = {d: float(b.c / a.c - 1) for a, b, d in zip(adj[-61:-1], adj[-60:], window[1:], strict=True)}
    truth = {d: float(b / a - 1) for a, b, d in zip(P[-61:-1], P[-60:], window[1:], strict=True)}
    assert len(s_adj) == 60 and EFF in s_adj  # the window straddles the split date
    assert sp(s_adj, q_ret) == sp(truth, q_ret)
    assert sp(s_adj, q_ret) < -0.5
    raw_ret = {d: float(b.c / a.c - 1) for a, b, d in zip(raw[-61:-1], raw[-60:], window[1:], strict=True)}
    assert raw_ret[EFF] > 8  # the unadjusted window really is polluted


def test_fixture_dollar_volume_and_share_volume_continuous():
    days, P, Q, V, raw = _fixture()
    adj = adjl(raw, [act("SOXS")])
    i = days.index(EFF)

    def mean(xs):
        return sum(xs) / len(xs)

    for lo, hi in ((i - 20, i), (i - 10, i + 10)):
        assert mean([b.c * b.v for b in adj[lo:hi]]) == mean([b.c * b.v for b in raw[lo:hi]])
    pre, post = mean([b.v for b in adj[i - 20 : i]]), mean([b.v for b in adj[i : i + 20]])
    assert Decimal("0.4") < pre / post < Decimal("2.5")  # adjusted share volume has no 10x jump
    rpre, rpost = mean([b.v for b in raw[i - 20 : i]]), mean([b.v for b in raw[i : i + 20]])
    assert rpre / rpost > Decimal("4")  # whereas the raw series does


def test_position_fixture_matches_spec():
    r = adjust_position(1234, act("SOXS"))
    assert r.new_qty == 123 and r.fractional_remainder == Decimal("0.4")


# ---------------------------------------------------------------- fix round 1


def _res(bars, a, **kw):
    kw.setdefault("as_of", ASOF)
    r = adjust_bars(bars, [a], symbol=a.symbol, **kw)
    _buckets_ok(r, [a], a.symbol)
    return r


def _closes(bars):
    return [b.c for b in bars]


def test_blocker1_ambiguous_never_adjusts():
    d = [D(2026, 7, 10), D(2026, 7, 13), D(2026, 7, 14), EFF]
    cases = [
        [bar(d[1], 10), bar(d[2], 10), bar(EFF, 30)],  # step 3.0: fits neither
        [bar(d[1], 10), bar(d[2], 10), bar(EFF, "3.5")],  # step 0.35: fits neither
        [bar(d[1], 10), bar(d[2], 10), bar(EFF, 3)],  # fits neither
        [bar(D(2026, 7, 2), 10), bar(D(2026, 7, 30), 100)],  # gap
    ]
    for bars in cases:
        r = _res(bars, act())
        assert isinstance(r, BarAdjustment)
        assert _closes(r.bars) == _closes(bars)
        assert r.ambiguous == (act().key,) and r.applied == () and r.skipped_provider_adjusted == ()


def test_result_object_buckets():
    raw = [bar(D(2026, 7, 14), 6), bar(EFF, 60)]
    r = _res(raw, act())
    assert r.applied == (act().key,) and r.ambiguous == () and r.skipped_provider_adjusted == ()
    cont = [bar(D(2026, 7, 14), 60), bar(EFF, 61)]
    r = _res(cont, act())
    assert r.skipped_provider_adjusted == (act().key,) and r.applied == ()
    assert isinstance(r.applied, tuple)


def test_force_keys_overrides_ambiguity_and_validates():
    bars = [bar(D(2026, 7, 13), 10), bar(D(2026, 7, 14), 10), bar(EFF, 30)]  # step 3.0 fits neither
    a = act()
    assert _res(bars, a).ambiguous == (a.key,)
    r = _res(bars, a, force_keys=[a.key.lower()])
    assert _closes(r.bars) == [Decimal(100), Decimal(100), Decimal(30)] and r.applied == (a.key,)
    with pytest.raises(TypeError):
        _res(bars, a, force_keys=a.key)  # a bare str is refused
    with pytest.raises(ValueError, match="2026-07-16"):
        _res(bars, a, force_keys=["SOXS:2026-07-16"])  # matches no selected action
    with pytest.raises(ValueError):
        _res(bars, a, force_keys=[5])
    with pytest.raises(ValueError):
        _res(bars, act("TECS"), force_keys=[a.key])  # other symbol
    with pytest.raises(ValueError):
        _res(bars, a, force_keys=[a.key], as_of=D(2026, 7, 14))  # not yet effective


def test_blocker2_no_bar_on_or_after_is_untouched_and_fixed_point():
    bars = [bar(D(2026, 7, 13), 10), bar(D(2026, 7, 14), 10)]
    r = _res(bars, act(), as_of=D(2026, 7, 16))
    assert _closes(r.bars) == _closes(bars) and r.ambiguous == (act().key,)  # stale cache is not "no action"
    r = _res(bars, act(), as_of=D(2026, 7, 14))
    assert r.not_yet_effective == (act().key,) and r.ambiguous == ()
    r = _res(bars, act(), as_of=EFF)
    assert r.ambiguous == (act().key,)


def test_fixed_point_in_every_classification():
    scenarios = [
        [bar(D(2026, 7, 13), 6), bar(D(2026, 7, 14), 6), bar(EFF, 60)],  # RAW
        [bar(D(2026, 7, 14), 60), bar(EFF, 61)],  # PROVIDER_ADJUSTED
        [bar(D(2026, 7, 14), 10), bar(EFF, 16)],  # AMBIGUOUS step
        [bar(D(2026, 7, 13), 1), bar(D(2026, 7, 14), 1)],  # no bar on/after
        [bar(D(2026, 7, 2), 10), bar(D(2026, 7, 30), 100)],  # gap
        [bar(D(2026, 7, 14), 6), bar(EFF, 90)],  # RAW at the band edge (step 15)
    ]
    for bars in scenarios:
        for a, kw in ((act(), {}), (act(), {"as_of": D(2026, 7, 31)})):
            once = _res(bars, a, **kw).bars
            cur = once
            for _ in range(3):
                cur = _res(cur, a, **kw).bars
                assert cur == once


def test_major_a_sweep_no_wrong_auto_classification():
    pre = D(2026, 7, 14)
    ratios = [(1, 10), (1, 20), (10, 1), (1, 8), (2, 1), (3, 1), (3, 2), (1, 2), (1, 4)]
    for new, old in ratios:
        a = act(new=new, old=old, kind="FORWARD_SPLIT" if new > old else "REVERSE_SPLIT")
        e = Decimal(old) / Decimal(new)
        factor = max(e, 1 / e)
        for pct in range(-60, 151):
            step = Decimal(100 + pct) / 100
            adjusted = classify_continuity([bar(pre, 100), bar(EFF, 100 * step)], a)
            raw = classify_continuity([bar(pre, 100), bar(EFF, 100 * step * e)], a)
            assert adjusted is not Continuity.RAW, (new, old, pct)
            assert raw is not Continuity.PROVIDER_ADJUSTED, (new, old, pct)
            if factor <= Decimal("6.25"):
                assert adjusted is Continuity.AMBIGUOUS and raw is Continuity.AMBIGUOUS, (new, old, pct)
            else:
                assert adjusted is Continuity.PROVIDER_ADJUSTED and raw is Continuity.RAW, (new, old, pct)


def test_minor_bar_shape_errors_are_named():
    a = act()
    for bad in ([object(), object()], [1, 2], [{"d": D(2026, 7, 14)}, {"d": EFF}]):
        with pytest.raises(TypeError, match="bar"):
            _res(bad, a)
        with pytest.raises(TypeError, match="bar"):
            classify_continuity(bad, a)


def test_minor_price_level_validation():
    for bad in (Decimal("NaN"), Decimal("Infinity"), Decimal("-Infinity"), Decimal(0), Decimal("-1")):
        with pytest.raises(ValueError):
            adjust_price_level(bad, act())


def test_minor_pending_validation():
    a = act()
    today = D(2026, 12, 18)
    assert pending_actions([a], ["SOXS"], today, {"soxs:2026-07-15"}) == []  # keys case-insensitive
    with pytest.raises(TypeError):
        pending_actions([a], "SOXS", today, set())
    with pytest.raises(TypeError):
        pending_actions([a], ["SOXS", None], today, set())  # type: ignore[list-item]
    with pytest.raises(TypeError):
        pending_actions([a], ["SOXS"], today, [[1]])  # unhashable item
    with pytest.raises(TypeError):
        pending_actions([a], ["SOXS"], today, [None])
    with pytest.raises(TypeError):
        pending_actions([a], ["SOXS"], today, "SOXS:2026-07-15")
    with pytest.raises(TypeError):
        pending_actions([a], ["SOXS"], dt.datetime(2026, 12, 18, 9, 0), set())  # type: ignore[arg-type]


def test_minor_action_symbol_must_be_upper():
    with pytest.raises(ValueError):
        act("soxs")
    with pytest.raises(ValueError):
        act(" SOXS")


def test_minor_symbol_required_and_str():
    bars = [bar(D(2026, 7, 14), 6), bar(EFF, 60)]
    with pytest.raises(TypeError):
        adjust_bars(bars, [act()], as_of=ASOF)
    with pytest.raises(TypeError):
        adjust_bars(bars, [act()], symbol=None, as_of=ASOF)  # type: ignore[arg-type]


# ---------------------------------------------------------------- isolation


FORBIDDEN = {"store", "risk", "ibkr", "worker", "exits", "sqlite3", "requests", "urllib"}


@pytest.mark.parametrize("name", ["corporate_actions.py", "data_freshness.py"])
def test_new_modules_import_no_io_modules(name):
    src = (Path(__file__).resolve().parent.parent / name).read_text(encoding="utf-8")
    found = []
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.Import):
            mods = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            mods = [node.module or ""] + [a.name for a in node.names]
        else:
            continue
        for m in mods:
            if FORBIDDEN & set(m.split(".")):
                found.append(m)
    assert not found, found
    # textual belt and braces: no I/O or clock call in the source either
    for token in ("open(", "datetime.now", "date.today", "time.time", "placeOrder", "cancelOrder"):
        assert token not in src.replace("# ", ""), token
