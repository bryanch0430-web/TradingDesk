"""Neighbours, the eleven tests of section 9, the small accounts and the report, on made-up data only."""

import json
import math
import sys
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import statsmodels.api as sm

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pead_fake as fake  # noqa: E402
from pead import accounts, adapter, controls, exposures, slices, stats  # noqa: E402
from pead.accounts import small_account  # noqa: E402
from pead.checks import all_checks  # noqa: E402
from pead.controls import (  # noqa: E402
    MIN_MATCHES,
    _value_controls,
    control_pools,
    fake_dates,
    find_jumps,
    jumps_without_filing,
    matching,
    other_earnings,
    random_control,
)
from pead.exposures import (  # noqa: E402
    equal_per_position,
    factor_exposure,
    industry_dollars,
    industry_exposure,
    spy_with_dividends,
)
from pead.ledger import benchmark_dollars  # noqa: E402
from pead.market import DataError  # noqa: E402
from pead.report import write_report  # noqa: E402
from pead.run import main  # noqa: E402
from pead.sessions import calendar_of  # noqa: E402
from pead.settings import DISCOVERY, SEED, Settings, neighbours  # noqa: E402
from pead.signals import SIGNAL, make_signals  # noqa: E402
from pead.slices import (  # noqa: E402
    PRICE_GROUPS,
    VOLUME_GROUPS,
    _label,
    best_companies,
    break_even_cost,
    break_even_size,
    by_group,
    by_year,
    cost_lines,
    gain_by_size,
    late_entry,
    without_best_trades,
)
from pead.spans import Spans  # noqa: E402
from pead.study import NO_LIMIT, brief, describe, part_of, run, without_slots  # noqa: E402

FREE = Settings(cost_mult=0.0)
DAYS = calendar_of(DISCOVERY).days


# ---------------------------------------------------------------- worlds


def busy_world(seed: int) -> fake.World:
    """Splits, holes, prices around 5, volumes around 10 million, delistings, unreadable earnings, and
    companies that file too often."""
    base = fake.make_world(fake.Plan(seed=seed, splits=60, eps_up=0.6, stocks=330, drift=0.02))
    rng, bars = np.random.default_rng(seed), base.bars
    stock = (bars["sid"] != fake.SPY_SID).to_numpy()
    first = bars[bars["sid"].isin(np.arange(40) + fake.FIRST_SID)].groupby("sid")["close"].first()
    cheap = bars["sid"].map(5.5 / first).fillna(1.0)
    bars = bars.assign(open=(bars["open"] * cheap).round(4), close=(bars["close"] * cheap).round(4))
    middle = bars[bars["sid"].isin(np.arange(40, 80) + fake.FIRST_SID)].groupby("sid")["dv"].median()
    bars = bars.assign(dv=bars["dv"] * bars["sid"].map(10e6 / middle).fillna(1.0))
    bars = bars.assign(
        open=bars["open"].where(~stock | (rng.random(len(bars)) > 0.01)),
        close=bars["close"].where(~stock | (rng.random(len(bars)) > 0.01)),
    )
    keep = ~stock | (rng.random(len(bars)) > 0.01)
    days, rows = np.sort(bars["d"].unique()), []
    for i, sid in enumerate(rng.permutation(330)[:40] + fake.FIRST_SID):
        last = days[rng.integers(260, len(days) - 5)]
        keep &= ~((bars["sid"] == sid) & (bars["d"] > last)).to_numpy()
        rows.append(
            (sid, ("takeover", "bankruptcy", "cause", "unknown")[i % 4], ("NYSE", "NASDAQ")[i // 4 % 2])
        )
    bars = bars[keep]
    seen = bars.groupby("sid")["d"].max()
    events = base.events
    # forty more filings, 10 to 58 sessions after another one of the same company
    some = events[events["filed"].between("2005-02-01", "2006-08-01")].sample(40, random_state=seed)
    at = np.searchsorted(DAYS, some["filed"].to_numpy().astype("M8[D]")) + rng.integers(10, 59, 40)
    day = pd.to_datetime(DAYS[at])
    more = some.assign(
        accession=[f"M-{i:03d}" for i in range(40)],
        event_id=np.arange(40) + 10**6,
        filed=day.astype("datetime64[s]"),
        report=day.astype("datetime64[s]"),
        accepted=[fake.utc(d, ("07:00", "17:00")[i % 2]) for i, d in enumerate(day)],
        form=["8-k" if i % 3 else "8-k/a" for i in range(40)],
    )
    more["accepted"] = more["accepted"].astype("datetime64[ns]").where(np.arange(40) % 5 != 0)
    eps = pd.concat([base.eps, base.eps.head(40).assign(accession=more["accession"].to_numpy())])
    eps = eps.assign(method=np.where(rng.random(len(eps)) < 0.2, "sentence:loose", eps["method"]))
    return base.but(
        bars=bars,
        events=pd.concat([events, more], ignore_index=True),
        eps=eps.reset_index(drop=True),
        delist=fake.delist_table([(s, seen[s], w, x) for s, w, x in rows]),
    )


@pytest.fixture(scope="module")
def busy():
    return busy_world(51)


@pytest.fixture(scope="module")
def data(busy):
    return busy.inputs()


@pytest.fixture(scope="module")
def result(data):
    out = run(data, Settings())
    assert len(out.trades) > 90
    assert set(out.trades["exit_kind"]) >= {"planned", "late"}
    return out


@pytest.fixture(scope="module")
def quiet():
    """Almost no noise: a planted gain of 4% after good earnings, and reactions of 6%."""
    world = fake.make_world(fake.Plan(seed=52, drift=0.04, own_day=0.0002, market_day=0.004, eps_up=0.5))
    return world, world.inputs()


def prices(world: fake.World, field: str) -> pd.DataFrame:
    """Split-free prices by session number and sid, straight from the made-up table."""
    bars = world.bars.assign(p=world.bars[field] * world.bars["adj"])
    table = bars.pivot(index="d", columns="sid", values="p")
    return table.reset_index(drop=True)  # every session of the world has a row, because SPY has


def test_numbers_of_the_plan():
    """Sections 3, 5 and 9 name these figures."""
    assert (controls.DRAWS, accounts.DRAWS, SEED) == (1000, 1000, 20261228)
    assert (controls.QUIET_BEFORE, controls.REACH, controls.SHIFT) == (20, 10, 30)
    assert (accounts.SMALL, exposures.KEPT_OF_DIVIDENDS) == ((10, 2), 0.70)
    assert (slices.BEST_PART, slices.BEST_COMPANIES) == (0.01, 10)
    # not in the plan, fixed before any result
    assert (exposures.MIN_PEERS, controls.MIN_MATCHES, controls.SIZE_GROUPS) == (5, 20, 5)


# ---------------------------------------------------------------- one program for all settings


ALL_SETTINGS = {
    **neighbours(Settings()),
    "late": Settings(delay=1),
    "x2": Settings(cost_mult=2.0),
    "tiered": Settings(plan="tiered"),
    "second": Settings(spread="second"),
    "size": Settings(position_usd=5000),
    "not_up": Settings(earnings="not_up"),
    "fake": Settings(shift=30, earnings="any"),
    "fake_hold": Settings(shift=30, earnings="any", hold=10),
    "unknown": Settings(unknown_loss=False),
    "volume": Settings(min_dollar_volume=50e6, window=40, min_traded=35, min_pool=50),
}


def same(one, two):
    pd.testing.assert_frame_equal(one.trades, two.trades)
    pd.testing.assert_frame_equal(one.daily, two.daily)
    pd.testing.assert_frame_equal(one.signals, two.signals)


@pytest.mark.parametrize("name", ALL_SETTINGS)
def test_reusing_an_earlier_run_changes_nothing(data, result, name):
    rule = ALL_SETTINGS[name]
    fresh = run(data, rule)
    same(run(data, rule, result), fresh)
    if name != "fake":
        same(run(data, rule, run(data, ALL_SETTINGS["fake"])), fresh)
    assert len(fresh.trades) > 0


def test_checks_leave_the_main_run_alone(busy, data, result):
    trades, daily, found = result.trades.copy(), result.daily.copy(), result.found.copy()
    out = all_checks(data, result, fake.extras(busy), draws=20)
    assert [k for k in out if k.startswith("test_")] == sorted(k for k in out if k.startswith("test_"))
    assert len([k for k in out if k.startswith("test_")]) == 11
    pd.testing.assert_frame_equal(result.trades, trades)
    pd.testing.assert_frame_equal(result.daily, daily)
    pd.testing.assert_frame_equal(result.found, found)


def test_spans_against_a_slow_second_version():
    rng = np.random.default_rng(1)
    cik, start = rng.integers(0, 9, 60), rng.integers(-5, 90, 60)
    stop = start + rng.integers(1, 12, 60)
    ask, low = rng.integers(-1, 11, 500), rng.integers(-40, 95, 500)
    high = low + rng.integers(1, 15, 500)
    slow = [
        any(c == a and max(s, lo) < min(t, hi) for c, s, t in zip(cik, start, stop, strict=True))
        for a, lo, hi in zip(ask, low, high, strict=True)
    ]
    fast = Spans.of(cik, start, stop).touched(ask, low, high)
    assert fast.tolist() == slow and 50 < sum(slow) < 450
    assert not Spans.of([], [], []).touched(np.array([3]), 0, 5).any()
    with pytest.raises(ValueError, match="after its start"):
        Spans.of([1], [5], [5])


def test_part_of_a_run_and_books_without_slots(data, result):
    keep = np.arange(len(result.trades)) % 3 == 0
    part = part_of(data, result, keep)
    assert part.trades["accession"].tolist() == result.trades["accession"][keep].tolist()
    assert part.trades["bench_ew"].to_numpy() == pytest.approx(result.trades["bench_ew"][keep].to_numpy())
    assert part.daily["pnl"].sum() == pytest.approx(result.trades["net"][keep].sum())
    same(part_of(data, result, np.ones(len(keep), bool)), result)

    wide = run(data, Settings(slots=NO_LIMIT), result)
    fitted = without_slots(wide)
    assert fitted.rule.slots == wide.daily["positions"].max() < 100
    again = run(data, Settings(slots=fitted.rule.slots), result)  # these slots are just enough
    pd.testing.assert_frame_equal(again.trades, fitted.trades)
    pd.testing.assert_frame_equal(again.daily, fitted.daily)
    one, two = brief(fitted)["alpha"]["ew"], brief(result)["alpha"]["ew"]
    assert one["t_lag21"] == pytest.approx(two["t_lag21"])  # the capital changes no t value


# ---------------------------------------------------------------- test 1, 2


def test_late_entry_earns_what_is_left(quiet):
    """The planted gain ends at the old exit: a session later 19 of its 20 parts are left."""
    world, inputs = quiet
    base = run(inputs, FREE)
    late = late_entry(inputs, base)
    assert late["trades"] == pytest.approx(len(base.trades), abs=3)
    assert late["over_benchmark"]["spy"]["mean"] == pytest.approx(1.04 ** (19 / 20) - 1, abs=0.0015)
    assert brief(base)["over_benchmark"]["spy"]["mean"] == pytest.approx(0.04, abs=0.0015)


def test_cost_lines_and_break_even_cost(data, result):
    books = cost_lines(data, result)
    assert books["x1"] == brief(result)
    cost = books["x1"]["cost"]
    for name, k in (("no_costs", 0.0), ("x1.5", 1.5), ("x2", 2.0)):
        assert books[name]["cost"] == pytest.approx(k * cost)
        assert books[name]["net_gain"]["mean"] == pytest.approx(books["x1"]["gross_gain"] - k * cost)
        assert books[name]["trades"] == len(result.trades)
    assert 0 < books["tiered"]["cost"] < cost
    assert books["second_spread"] == books["x1"]  # 2005 and 2006 have one table only

    even = break_even_cost(data, result)
    at = run(data, Settings(cost_mult=even["multiplier_net_profit"]), result)
    assert at.trades["net"].sum() == pytest.approx(0, abs=1e-6)
    for name in ("spy", "ew"):
        at = run(data, Settings(cost_mult=even[f"multiplier_alpha_{name}"]), result)
        assert brief(at)["alpha"][name]["alpha_per_session"] == pytest.approx(0, abs=1e-12)


def test_no_break_even_for_a_rule_that_loses_before_costs(quiet):
    world, _ = quiet
    falling = fake.make_world(fake.Plan(seed=53, drift=-0.10, own_day=0.001, market_day=0.002))
    inputs = falling.inputs()
    lost = run(inputs, Settings())
    even, size = break_even_cost(inputs, lost), break_even_size(inputs, lost)
    assert lost.trades["gross"].sum() < 0
    assert even["multiplier_net_profit"] is even["multiplier_alpha_ew"] is None
    assert size["break_even_usd_net"] is size["break_even_usd_over_ew"] is None


def test_break_even_position_size():
    """A gain just above the spread: small positions lose by the minimum commission, large ones win."""
    world = fake.make_world(fake.Plan(seed=54, drift=0.0035, own_day=0.0002, market_day=0.0004))
    inputs = world.inputs()
    base = run(inputs, Settings())
    out = break_even_size(inputs, base)
    size = out["break_even_usd_net"]
    assert 200 < size < 100_000
    around = gain_by_size(inputs, base, np.array([size, 100, 1280]))
    assert around["net"][0] > 0 > around["net"][1]
    assert around["net"][2] == pytest.approx(base.trades["net_on_position"].mean())
    assert around["over_ew"][2] == pytest.approx(brief(base)["over_benchmark"]["ew"]["mean"])
    # another size against a whole run of its own, trade by trade
    big = run(inputs, Settings(position_usd=7000), base)
    assert big.trades["accession"].tolist() == base.trades["accession"].tolist()
    other = gain_by_size(inputs, base, np.array([7000]))
    assert other["net"][0] == pytest.approx(big.trades["net_on_position"].mean())
    assert other["over_ew"][0] == pytest.approx(brief(big)["over_benchmark"]["ew"]["mean"])
    assert [row["position_usd"] for row in out["table"]][3] == 1280


# ---------------------------------------------------------------- test 3, 10


def test_years_and_groups_split_the_trades_without_rest(data, result):
    whole, count = result.trades["net"].sum(), len(result.trades)
    groups = by_group(data, result)
    for books in (by_year(data, result), *groups.values()):
        assert sum(b["trades"] for b in books.values()) == count
        assert sum(b.get("net_profit_usd", 0.0) for b in books.values()) == pytest.approx(whole)
    entered = result.trades["entry_day"].dt.year.value_counts()
    assert {year: b["trades"] for year, b in by_year(data, result).items()} == {
        "2005": entered[2005],
        "2006": entered[2006],
    }
    assert (result.trades["exit_day"].dt.year != result.trades["entry_day"].dt.year).any()
    assert len(groups["both"]) == 12
    trades = result.trades
    cheap = trades[(trades["entry_price"] >= 10) & (trades["entry_price"] < 25)]
    assert groups["price"]["10-25"]["net_profit_usd"] == pytest.approx(cheap["net"].sum())
    thin = trades[trades["dollar_volume"] < 25e6]
    assert groups["volume"]["10-25 m"]["net_gain"]["mean"] == pytest.approx(thin["net"].mean() / 1280)


def test_group_borders():
    assert _label(np.array([9.9999, 10.0, 24.9999, 25.0, 50.0, 900.0]), PRICE_GROUPS).tolist() == [
        "under 10", "10-25", "10-25", "25-50", "50 and over", "50 and over",
    ]  # fmt: skip
    assert _label(np.array([10e6, 25e6, 99.9e6, 100e6]), VOLUME_GROUPS).tolist() == [
        "10-25 m", "25-100 m", "25-100 m", "over 100 m",
    ]  # fmt: skip


def test_without_the_best_trades_and_companies(data, result):
    net = np.sort(result.trades["net"].to_numpy())[::-1]
    top = math.ceil(len(net) / 100)
    out = without_best_trades(data, result)
    assert (out["removed"], out["trades"]) == (top, len(net) - top)
    assert out["their_profit_usd"] == pytest.approx(net[:top].sum())
    assert out["net_profit_usd"] == pytest.approx(net[top:].sum())
    profit: dict[int, float] = {}
    for trade in result.trades.itertuples():
        profit[trade.cik] = profit.get(trade.cik, 0.0) + trade.net
    best = sorted(profit.values(), reverse=True)[:10]
    out = best_companies(data, result)
    assert out["companies"] == len(profit)
    assert out["profit_of_the_ten_usd"] == pytest.approx(sum(best))
    assert out["share_of_net_profit"] == pytest.approx(sum(best) / sum(profit.values()))
    assert out["without_them"]["net_profit_usd"] == pytest.approx(sum(profit.values()) - sum(best))


# ---------------------------------------------------------------- test 4


def filing_table(world: fake.World) -> list[tuple[int, int, bool]]:
    """Company, reaction session and "public before its open" of every filing, by clock and calendar."""
    out = []
    for row in world.events.itertuples():
        if pd.isna(row.accepted):
            out.append((row.cik, int(np.searchsorted(DAYS, np.datetime64(row.filed, "D"), "right")), True))
            continue
        local = row.accepted.tz_localize("UTC").tz_convert("America/New_York")
        t = int(np.searchsorted(DAYS, np.datetime64(local.date())))
        if DAYS[t] == np.datetime64(local.date()) and local.hour >= 16:
            t += 1
        early = DAYS[t] != np.datetime64(local.date()) or (local.hour, local.minute) < (9, 30)
        out.append((row.cik, t, early))
    return out


def test_random_stocks_keep_every_rule(busy, data, result):
    pools, owner = control_pools(data, result)
    filings: dict[int, list[tuple[int, bool]]] = {}
    for cik, t, early in filing_table(busy):
        filings.setdefault(cik, []).append((t, early))
    opened, bars = prices(busy, "open"), busy.bars[busy.bars["sid"] != fake.SPY_SID]
    volume = bars.assign(d=np.searchsorted(DAYS, bars["d"].to_numpy().astype("M8[D]")))
    volume = volume.pivot(index="d", columns="sid", values="dv").reindex(range(data.panel.length)).fillna(0.0)
    real = bars.assign(d=np.searchsorted(DAYS, bars["d"].to_numpy().astype("M8[D]")))
    real = real.pivot(index="d", columns="sid", values="close").reindex(range(data.panel.length))
    month = pd.to_datetime(DAYS[: data.panel.length]).to_period("M")
    entry = result.trades["e"].to_numpy()
    at_month_end = np.flatnonzero(month[entry] != month[entry + 1])  # still the basket of the month before
    assert len(at_month_end) > 0
    for k in {*range(0, len(entry), 9), *at_month_end}:
        trade = result.trades.iloc[k]
        e, pool = trade["e"], pools[owner[k]]
        assert pool[0] == e
        start = max(t for t in range(e) if month[t] != month[t + 1])  # last month end before the entry
        window = volume.iloc[start - 59 : start + 1]
        median = window.median()
        member = (median >= 10e6) & ((window > 0).sum() >= 55) & (real.iloc[start] >= 5)
        low, high = np.quantile(median[member], [1 / 3, 2 / 3])

        def third(value, low=low, high=high):
            return int(value >= low) + int(value >= high)

        expected = set()
        for sid in median[member].index:
            cik = sid - fake.FIRST_SID + fake.FIRST_CIK
            near = any(e - 20 <= t <= e - 1 or (t == e and early) for t, early in filings.get(cik, []))
            has_price = not np.isnan(opened.loc[e, sid])
            if third(median[sid]) == third(trade["dollar_volume"]) and not near and has_price:
                expected.add(sid)
        assert set(data.panel.sids[pool[1]]) == expected
        assert len(expected) > 10 and trade["sid"] not in expected


def test_random_stocks_are_traded_like_signals(busy, data, result):
    pools, _ = control_pools(data, result)
    flows = _value_controls(data, result, pools[5:40])
    opened = prices(busy, "open")
    sid = data.panel.sids[flows["sec"]]
    planned = (flows["exit_kind"] == "planned").to_numpy()
    e = flows["e"].to_numpy()
    assert planned.mean() > 0.9 and (~planned).any()
    gain = (
        opened.to_numpy()[e + 20, opened.columns.get_indexer(sid)]
        / opened.to_numpy()[e, opened.columns.get_indexer(sid)]
    )
    paid = flows["paid"].to_numpy()
    assert np.allclose(flows["gross"][planned], (paid * (gain - 1))[planned], atol=0.02)
    assert np.allclose(flows["net"], flows["gross"] - flows["cost"])
    assert (flows["cost"] > 2.0).all() and (paid <= 1280).all() and (paid > 700).all()


def test_random_control_by_hand(data, result):
    out = random_control(data, result, 400)
    pools, owner = control_pools(data, result)
    middle = [_value_controls(data, result, [pools[g]])["net"].mean() / 1280 for g in owner]
    assert out["net"]["control"] == pytest.approx(np.mean(middle), abs=0.002)
    assert out["net"]["main"] == pytest.approx(result.trades["net_on_position"].mean())
    assert out["trades_with_a_control"] == out["trades"] == len(result.trades)
    assert out["net"]["control_low95"] < out["net"]["control"] < out["net"]["control_high95"]
    assert random_control(data, result, 400) == out  # the seed is fixed
    assert out["gross"]["control"] > out["net"]["control"]


def test_random_control_finds_a_planted_gain(quiet):
    _, inputs = quiet
    out = random_control(inputs, run(inputs, FREE), 200)
    # other stocks may hold a part of their own gain when the control takes them
    assert out["net"]["main_minus_control"] == pytest.approx(0.04, abs=0.01)
    assert out["net"]["p_one_sided"] == pytest.approx(1 / 201)


# ---------------------------------------------------------------- test 5


def test_earnings_settings_split_the_large_reactions(data, result):
    sets = {}
    for word in ("up", "not_up", "unreadable", "any"):
        found = make_signals(data, Settings(earnings=word))
        sets[word] = set(found.loc[found["status"] == SIGNAL, "accession"])
        assert found["in_pool"].equals(result.found["in_pool"])
        assert found["threshold"].equals(result.found["threshold"])
    assert sets["up"] | sets["not_up"] | sets["unreadable"] == sets["any"]
    assert len(sets["up"]) + len(sets["not_up"]) + len(sets["unreadable"]) == len(sets["any"])
    assert min(len(s) for s in sets.values()) > 20
    status = result.found.set_index("accession")["status"]
    assert (status[list(sets["not_up"])] == "earnings_not_up").all()
    assert (status[list(sets["unreadable"])] == "earnings_unreadable").all()


def test_gain_after_good_earnings_only(quiet):
    _, inputs = quiet
    out = other_earnings(inputs, run(inputs, FREE))
    assert out["not_up"]["trades"] > 50
    assert out["not_up"]["over_benchmark"]["spy"]["mean"] == pytest.approx(0.0, abs=0.001)
    assert out["unreadable"] == {"trades": 0}


# ---------------------------------------------------------------- test 6


def slow_jumps(world: fake.World, found: pd.DataFrame, rule: Settings) -> set[tuple[int, int, int]]:
    """Every (sid, b, R) by loops over plain tables."""
    close, bars = prices(world, "close"), world.bars
    number = np.searchsorted(DAYS, bars["d"].to_numpy().astype("M8[D]"))
    bars = bars.assign(d=number)
    volume = bars.pivot(index="d", columns="sid", values="dv").fillna(0.0)
    real = bars.pivot(index="d", columns="sid", values="close")
    quarter = pd.PeriodIndex(pd.to_datetime(DAYS[: len(close)]), freq="Q")
    pool = found[found["in_pool"]]
    level = {}
    for q, group in pool.groupby(quarter[pool["R"]]):
        if len(group) >= rule.min_pool:
            level[q + 1] = max(np.quantile(group["ear"], rule.percentile), 0.0)
    filed: dict[int, list[int]] = {}
    for cik, t, _ in filing_table(world):
        filed.setdefault(cik, []).append(t)
    lengths = {
        int(r - b) for r, b, s in zip(found["R"], found["b"], found["status"], strict=True) if s == SIGNAL
    }
    begin = int(np.searchsorted(DAYS, np.datetime64("2005-01-03")))
    out = set()
    for sid in close.columns.drop(fake.SPY_SID):
        near = filed.get(sid - fake.FIRST_SID + fake.FIRST_CIK, [])
        for w in lengths:
            own, spy = close[sid] / close[sid].shift(w), close[fake.SPY_SID] / close[fake.SPY_SID].shift(w)
            for r in np.flatnonzero((own - spy) > 0):
                b = int(r) - w
                if b < begin or not own[r] - spy[r] > level.get(quarter[r], math.inf):
                    continue
                if any(b - 10 <= t <= r + 10 for t in near) or real.loc[b, sid] < 5:
                    continue
                window = volume.loc[max(b - 59, 0) : b, sid]
                if window.median() >= 10e6 and (window > 0).sum() >= 55:
                    out.add((sid, b, int(r)))
    return out


def test_jumps_against_a_slow_second_version(busy, data, result):
    jumps, counts = find_jumps(data, result)
    fast = set(zip(jumps["sid"], jumps["b"], jumps["R"], strict=True))
    slow = slow_jumps(busy, result.found, result.rule)
    assert fast == slow and len(fast) > 300
    assert {r - b for _, b, r in fast} >= {1, 2}
    assert counts["volume_rule_passed"] == len(jumps) < counts["large_moves"]
    assert (jumps["e"] == jumps["R"] + 1).all()


@pytest.mark.parametrize(("gap", "found"), [(-11, True), (-10, False), (0, False), (10, False), (11, True)])
def test_ten_sessions_without_a_filing(quiet, gap, found):
    """A filing whose reaction session is 10 sessions away blocks the jump, one 11 sessions away does not."""
    world, _ = quiet
    lonely = 100  # a stock whose own filings are taken away
    r = 330
    events = world.events[world.events["sid"] != lonely]
    session = r - 1 + gap if gap < 0 else r + gap  # b is one session before R
    one = world.events.head(1).assign(
        sid=pd.array([lonely], "Int64"), cik=fake.FIRST_CIK, accession="ONE", event_id=10**7,
        accepted=fake.utc(DAYS[session], "08:00"), filed=pd.Timestamp(DAYS[session]),
        report=pd.Timestamp(DAYS[session]),
    )  # fmt: skip
    one["accepted"] = one["accepted"].astype("datetime64[ns]")
    bars = world.bars.copy()
    here = (bars["sid"] == lonely) & (bars["d"] >= pd.Timestamp(DAYS[r]))
    bars.loc[here, ["open", "close"]] *= 1.30
    eps = pd.concat([world.eps, world.eps.head(1).assign(accession="ONE")])
    inputs = world.but(events=pd.concat([events, one], ignore_index=True), bars=bars, eps=eps).inputs()
    jumps, _ = find_jumps(inputs, run(inputs, FREE))
    mine = jumps[(jumps["sid"] == lonely) & (jumps["R"] == r) & (jumps["b"] == r - 1)]
    assert (len(mine) == 1) == found


def test_jumps_tell_earnings_from_momentum(quiet):
    """Only good earnings are followed by a gain, equally large other moves are not."""
    world, _ = quiet
    rng = np.random.default_rng(4)
    bars = world.bars.sort_values(["sid", "d"], kind="stable").reset_index(drop=True)
    length = int((bars["sid"] == fake.SPY_SID).sum())
    filed: dict[int, list[int]] = {}
    for cik, t, _ in filing_table(world):
        filed.setdefault(cik, []).append(t)
    factor = {name: np.ones((250, length)) for name in ("open", "close")}
    moves = 0
    for stock in range(250):
        for r in range(290, length - 25, 45):
            r = int(r + rng.integers(0, 10))
            if any(-25 <= t - r <= 13 for t in filed[stock + fake.FIRST_CIK]):  # not in a true trade
                continue
            moves += 1
            up = 1 + rng.uniform(0.06, 0.18)
            for name in factor:
                factor[name][stock, r:] *= up
    jumped = bars.copy()
    stock_rows = (bars["sid"] != fake.SPY_SID).to_numpy()
    for name, table in factor.items():
        jumped.loc[stock_rows, name] = (bars.loc[stock_rows, name] * table.ravel()).round(4)
    assert moves > 300
    inputs = world.but(bars=jumped).inputs()
    out = jumps_without_filing(inputs, run(inputs, FREE))
    assert out["over_benchmark"]["spy"]["mean"] == pytest.approx(0.0, abs=0.012)
    same_kind = out["matched"]["gains"]["over_spy"]
    assert out["matched"]["part_of_main_trades"] > 0.5
    assert same_kind["main"] == pytest.approx(0.04, abs=0.012)
    assert same_kind["difference"]["mean"] == pytest.approx(0.04, abs=0.015)
    assert same_kind["difference"]["t"] > 3


def test_matching_weights():
    main_trades = pd.DataFrame(
        {"b": 0, "R": [1] * 10 + [2] * 5, "ear": np.r_[np.arange(10), np.arange(5) * 2.0]}
    )
    many = 3 * MIN_MATCHES
    other = pd.DataFrame(
        {
            "b": 0,
            "R": np.r_[np.ones(2 * many, int), np.full(MIN_MATCHES - 1, 2)],
            "ear": np.r_[np.full(many, 0.0), np.full(many, 9.0), np.full(MIN_MATCHES - 1, 8.0)],
        }
    )
    edges = np.quantile(main_trades["ear"], [0.2, 0.4, 0.6, 0.8])
    weights, covered = matching(main_trades, other)
    low = (main_trades["R"] == 1) & (main_trades["ear"] < edges[0])
    top = (main_trades["R"] == 1) & (main_trades["ear"] >= edges[3])
    assert covered.tolist() == (low | top).tolist()  # too few counterparts of length 2
    assert weights[:many] == pytest.approx(low.sum() / many)
    assert weights[many : 2 * many] == pytest.approx(top.sum() / many)
    assert (weights[2 * many :] == 0).all()
    assert weights.sum() == pytest.approx(covered.sum())


# ---------------------------------------------------------------- test 7


@pytest.fixture(scope="module")
def moved(data, result):
    return without_slots(run(data, Settings(shift=30, earnings="any", slots=NO_LIMIT), result))


def test_moved_dates_and_figures_by_hand(busy, result, moved):
    """b and R lie exactly 30 sessions earlier, and EAR and threshold come from the moved windows."""
    true, fakes = result.found.set_index("accession"), moved.found.set_index("accession")
    assert (true["b"] - fakes["b"] == 30).all() and (true["R"] - fakes["R"] == 30).all()
    assert (fakes["e"] == fakes["R"] + 1).all()
    close = prices(busy, "close")
    pool = fakes[fakes["in_pool"]]
    assert len(pool) > 1000
    own = [
        close.loc[r, s] / close.loc[b, s] for s, b, r in zip(pool["sid"], pool["b"], pool["R"], strict=True)
    ]
    spy = close[fake.SPY_SID]
    by_hand = np.array(own) - spy[pool["R"]].to_numpy() / spy[pool["b"]].to_numpy()
    assert np.allclose(pool["ear"], by_hand, atol=1e-9)
    quarter = pd.PeriodIndex(pd.to_datetime(DAYS[pool["R"]]), freq="Q")
    for q in quarter.unique():
        before = by_hand[quarter == q - 1]
        limit = np.quantile(before, 0.9) if len(before) >= 200 else np.nan
        assert np.allclose(pool["threshold"][quarter == q], limit, equal_nan=True)
    chosen = fakes[fakes["status"] == SIGNAL]
    assert (chosen["ear"] > chosen["threshold"]).all() and len(chosen) > 100
    assert moved.trades["x"].max() < len(close)
    # nobody picked them by what came later: few of the true signals are among them
    true_signals = set(true.index[true["status"] == SIGNAL])
    assert len(true_signals & set(chosen.index)) < 0.35 * len(true_signals)


def test_moved_events_keep_clear_of_every_true_one(busy, moved):
    """By clock and calendar: b to exit of a used fake event shares no session with b to exit of a filing."""
    true: dict[int, list[tuple[int, int]]] = {}
    for cik, t, _ in filing_table(busy):
        true.setdefault(cik, []).append((t - 1, t + 21))
    used = moved.found[moved.found["in_pool"]]
    for cik, b, r in zip(used["cik"], used["b"], used["R"], strict=True):
        assert all(r + 21 <= start or b >= stop for start, stop in true[cik])
    thrown = moved.found[moved.found["status"] == "touches_a_true_event"]
    assert len(thrown) > 10
    for cik, b, r in zip(thrown["cik"], thrown["b"], thrown["R"], strict=True):
        assert any(r + 21 > start - 9 and b < stop for start, stop in true[cik])
    trades = moved.trades
    own = trades["R"] + 30  # the true reaction session of the event itself
    assert (trades["planned_exit_day"].to_numpy() == DAYS[own - 9]).all()


def test_true_reactions_cannot_reach_the_fake_run():
    """The same world with other reactions and another gain after them: the fake run stays as it was."""
    plan = fake.Plan(seed=55, stocks=240, eps_up=0.5)
    calm = fake.make_world(replace(plan, jump=0.0))
    wild = fake.make_world(replace(plan, jump=0.15, drift=0.08))
    rule = Settings(shift=30, earnings="any", cost_mult=0.0, slots=NO_LIMIT)
    one, two = run(calm.inputs(), rule), run(wild.inputs(), rule)
    real = [run(w.inputs(), FREE) for w in (calm, wild)]
    assert real[1].trades["gross"].mean() > real[0].trades["gross"].mean() + 60  # dollars
    a, b = (r.found.set_index("accession") for r in (one, two))
    both = a["in_pool"] & b["in_pool"]
    assert both.sum() > 1500
    assert np.allclose(a["ear"][both], b["ear"][both], atol=2e-4)
    gains = [
        r.trades.set_index("accession")["gross"] / r.trades.set_index("accession")["paid"] for r in (one, two)
    ]
    common = gains[0].index.intersection(gains[1].index)
    assert len(common) > 0.95 * len(gains[0])
    assert np.allclose(gains[0][common], gains[1][common], atol=1e-3)


def test_fake_dates_show_no_gain_where_only_earnings_pay(quiet):
    _, inputs = quiet
    main_run = run(inputs, FREE)
    out = fake_dates(inputs, main_run)
    assert out["trades"] > 100
    assert out["over_benchmark"]["spy"]["mean"] == pytest.approx(0.0, abs=0.0005)
    assert out["median_threshold"] < 0.002
    # the yardstick in the report: all large true reactions, of which half have good earnings
    assert other_earnings(inputs, main_run)["any"]["over_benchmark"]["spy"]["mean"] > 0.012


def test_fake_dates_need_no_press_release(quiet):
    """Releases were fetched by the true reaction: a selection by them would know it 30 sessions early."""
    world, inputs = quiet
    empty = world.but(eps=world.eps.head(0)).inputs()
    rule = Settings(shift=30, earnings="any")
    one, two = run(empty, rule), run(inputs, rule)
    assert one.trades["accession"].tolist() == two.trades["accession"].tolist()
    pd.testing.assert_frame_equal(one.daily, two.daily)
    for word in ("up", "not_up", "unreadable"):
        with pytest.raises(ValueError, match="moved events"):
            Settings(shift=30, earnings=word)


def test_fake_dates_do_find_a_fault():
    """If every stock beats SPY every day, the fake dates must show it: the control has power."""
    world = fake.make_world(fake.Plan(seed=56, own_day=0.001, market_day=0.002))
    bars = world.bars.copy()
    t = np.searchsorted(DAYS, bars["d"].to_numpy().astype("M8[D]"))
    lift = np.where(bars["sid"] == fake.SPY_SID, 1.0, 1.001**t)
    inputs = world.but(bars=bars.assign(open=bars["open"] * lift, close=bars["close"] * lift)).inputs()
    out = fake_dates(inputs, run(inputs, FREE))
    assert out["over_benchmark"]["spy"]["mean"] == pytest.approx(0.02, abs=0.002)
    assert out["alpha"]["spy"]["t_lag21"] > 5


# ---------------------------------------------------------------- test 8, 9, 11


def test_regression_on_factors(busy, result):
    tables = fake.extras(busy)
    daily = result.daily
    f = tables.factors.reindex(pd.DatetimeIndex(daily["d"])).to_numpy() * daily["E"].to_numpy()[:, None]
    y = (daily["y"] - daily["E"] * daily["rf"]).to_numpy()
    slow = sm.OLS(y, sm.add_constant(f)).fit(
        cov_type="HAC", cov_kwds={"maxlags": 21, "use_correction": False}
    )
    out = factor_exposure(result, tables.factors)
    assert out["alpha_per_session"] == pytest.approx(slow.params[0])
    assert out["t_lag21"] == pytest.approx(slow.tvalues[0])
    for i, name in enumerate(("market", "size", "momentum"), 1):
        assert out["loadings"][name]["beta"] == pytest.approx(slow.params[i])
        assert out["loadings"][name]["t"] == pytest.approx(slow.tvalues[i])
    assert out["loadings"]["market"]["beta"] == pytest.approx(1.0, abs=0.25)
    with pytest.raises(DataError, match="factors are missing"):
        factor_exposure(result, tables.factors.drop(pd.DatetimeIndex(daily["d"])[[5]]))


def test_industry_against_a_slow_second_version(busy, data, result):
    industry = fake.extras(busy).industry
    dollars, part = industry_dollars(data, result, industry)
    assert 0.6 < part < 0.95
    opened, close = prices(busy, "open"), prices(busy, "close").ffill()
    raw = prices(busy, "close")
    lost = {r.sid: (r.last_day, r.reason, r.exchange) for r in busy.delist.itertuples()}
    rows, trades, members = result.rows, result.trades, result.market.members
    whole = benchmark_dollars(rows, result.market.benches["ew"])
    starts = np.array(sorted(members))
    checked = replaced = 0
    for i in range(0, len(rows), 37):
        row = rows.iloc[i]
        trade, t = trades.iloc[int(row["trade"])], int(row["t"])
        code = industry[trade["cik"]]
        start = int(starts[starts < t].max())
        peers = [
            s
            for s in data.panel.sids[members[start][0]]
            if s != trade["sid"] and industry[s - fake.FIRST_SID + fake.FIRST_CIK] == code
        ]
        if code == 0 or len(peers) < 5:
            assert dollars[i] == pytest.approx(whole[i])
            replaced += 1
            continue
        before = at_open = after = 0.0
        for s in peers:
            unit = 1 / raw.loc[start, s]
            last_day, why, home = lost.get(s, (pd.Timestamp("2099-01-01"), "", ""))
            left = 1.0 if why in ("", "takeover") else 0.7 if home == "NYSE" else 0.45
            gone = int(np.searchsorted(DAYS, np.datetime64(last_day, "D"))) + 1
            before += unit * close.loc[t - 1, s] * (left if t - 1 >= gone else 1.0)
            after += unit * close.loc[t, s] * (left if t >= gone else 1.0)
            o = opened.loc[t, s]
            at_open += unit * (close.loc[t - 1, s] if np.isnan(o) else o) * (left if t >= gone else 1.0)
        rate = after / before - 1
        if row["sold_at_open"]:
            rate = at_open / before - 1
        elif row["bought_at_open"]:
            rate = after / at_open - 1
        assert dollars[i] == pytest.approx(row["before"] * rate, abs=1e-6)
        checked += 1
    assert checked > 30 and replaced > 3
    out = industry_exposure(data, result, industry)
    gain = (trades["net"].sum() - dollars.sum()) / len(trades) / 1280
    assert out["over_benchmark"]["mean"] == pytest.approx(gain)


def test_spy_dividends_go_to_whoever_held_it_overnight(busy, data, result):
    paid = fake.extras(busy).dividends
    out = spy_with_dividends(data, result, paid)
    close = prices(busy, "close")[fake.SPY_SID]
    extra = 0.0
    for ex, amount in paid.items():
        t = int(np.searchsorted(DAYS, np.datetime64(ex, "D")))
        rows = result.rows[(result.rows["t"] == t) & ~result.rows["bought_at_open"]]  # the exits of t are in
        extra += rows["before"].sum() * 0.7 * amount / close[t - 1] * 1.0
    plain = brief(result)["over_benchmark"]["spy"]["mean"]
    per_trade = (plain - out["over_benchmark"]["mean"]) * 1280 * len(result.trades)
    assert per_trade == pytest.approx(extra, rel=0.02) and extra > 0  # night and day multiply
    assert out["alpha"]["alpha_per_session"] < brief(result)["alpha"]["spy"]["alpha_per_session"]
    assert out["ex_days_in_the_period"] == 8
    with pytest.raises(DataError, match="ex on sessions"):
        spy_with_dividends(data, result, pd.Series([0.5], index=[pd.Timestamp("2005-07-04")]))


def test_equal_weight_per_position_against_a_slow_second_version(data, result):
    out = equal_per_position(data, result)
    ew, sums = result.market.benches["ew"], {}
    for row in result.rows.itertuples():
        t = row.t
        rate = (1 + ew.night[t]) * (1 + ew.day[t]) - 1
        rate = ew.night[t] if row.sold_at_open else ew.day[t] if row.bought_at_open else rate
        bill = 0.0 if row.bought_at_open else data.rf[t]
        sums.setdefault(t, []).append(((row.night + row.day - row.cost) / row.before - bill, rate - bill))
    whole = range(result.trades["e"].min(), result.trades["x"].max() + 1)
    y, x = np.array([np.mean(sums.get(t, [(0.0, 0.0)]), axis=0) for t in whole]).T
    fit = stats.newey_west(y, x, 21)
    assert out["ew"]["t_lag21"] == pytest.approx(fit.t_alpha)
    assert out["ew"]["alpha_per_session"] == pytest.approx(fit.alpha)


def test_weighted_mean_by_month():
    rng = np.random.default_rng(6)
    values, days = rng.normal(0, 1, 50), np.sort(np.datetime64("2005-01-03") + rng.integers(0, 200, 50))
    weights = rng.integers(0, 4, 50)
    whole = stats.mean_by_month(np.repeat(values, weights), np.repeat(days, weights))
    assert stats.mean_by_month(values, days, weights.astype(float)) == pytest.approx(whole)
    assert stats.mean_by_month(values, days, np.ones(50)) == stats.mean_by_month(values, days)


# ---------------------------------------------------------------- small accounts


def test_small_account_by_its_own_rule_is_a_run_with_few_slots(data, result):
    for slots in (10, 2):
        out = small_account(data, result, slots, draws=5)
        own = describe(run(data, Settings(slots=slots), result), draws=0)
        assert out["highest_ear_first"]["trades"] == own["trades"] < len(result.trades)
        assert out["highest_ear_first"]["net_profit_usd"] == pytest.approx(own["net_profit_usd"])
        assert out["highest_ear_first"]["drawdown"] == pytest.approx(own["drawdown"])
        assert out["capital_usd"] == slots * 1280
    huge = small_account(data, result, 500, draws=5)
    luck = huge["random_fillings"]["net_profit_usd"]
    assert luck["low5"] == pytest.approx(luck["high95"])  # nothing to choose with enough slots
    assert luck["median"] == pytest.approx(run(data, Settings(slots=500), result).trades["net"].sum())


def test_random_fillings_against_a_slow_second_version(data, result, monkeypatch):
    """Every filling respects the slots; the choice is random only among signals of the same open."""
    seen = []
    real = accounts.fill_slots

    def spying(e, x, cik, slots):
        verdict = real(e, x, cik, slots)
        seen.append((e.copy(), x.copy(), cik.copy(), verdict == "traded"))
        return verdict

    monkeypatch.setattr(accounts, "fill_slots", spying)
    out = small_account(data, result, 2, draws=200)
    assert len(seen) == 201
    orders = set()
    for e, x, cik, got in seen:
        assert (np.diff(e) >= 0).all()
        orders.add(tuple(cik.tolist()))
        taken = np.flatnonzero(got)
        for i in range(len(e)):
            open_now = [j for j in taken if j < i and x[j] > e[i]]
            free = len(open_now) < 2 and cik[i] not in cik[open_now]
            assert got[i] == free
        if len(orders) > 40:
            break
    assert len(orders) > 40
    luck = out["random_fillings"]
    assert luck["net_profit_usd"]["low5"] < luck["net_profit_usd"]["high95"] - 1  # dollars
    assert out == small_account(data, result, 2, draws=200)


# ---------------------------------------------------------------- no edge, no finding


def test_forty_worlds_without_an_edge(capsys):
    """No gain anywhere, no costs: no test may find one on average."""
    gains: dict[str, list[float]] = {}
    ts: dict[str, list[float]] = {}
    for seed in range(40):
        world = fake.make_world(fake.Plan(seed=7000 + seed, stocks=230, limit="2006-09-29", eps_up=0.5))
        inputs = world.inputs()
        base, tables = run(inputs, FREE), fake.extras(world)
        books = other_earnings(inputs, base) | {"fake dates": fake_dates(inputs, base)}
        books["jumps"] = jumps_without_filing(inputs, base)
        for name, figures in books.items():
            if figures["trades"] > 40:
                gains.setdefault(name, []).append(figures["over_benchmark"]["spy"]["mean"])
                ts.setdefault(name, []).append(figures["alpha"]["spy"]["t_lag21"])
        luck = random_control(inputs, base, 200)["gross"]
        gains.setdefault("random stocks", []).append(luck["main_minus_control"])
        ts.setdefault("own industry", []).append(
            industry_exposure(inputs, base, tables.industry)["alpha"]["t_lag21"]
        )
        ts.setdefault("equal weight", []).append(equal_per_position(inputs, base)["spy"]["t_lag21"])
    with capsys.disabled():
        print()
        for name, values in gains.items():
            z = np.mean(values) / np.std(values, ddof=1) * math.sqrt(len(values))
            print(f"  gain, {name}: mean {np.mean(values):+.3%}, z {z:+.2f}, {len(values)} worlds")
            assert abs(z) < 3.2, name
        for name, values in ts.items():
            print(f"  t, {name}: mean {np.mean(values):+.2f}, sd {np.std(values, ddof=1):.2f}")
            assert abs(np.mean(values)) < 0.55 and 0.65 < np.std(values, ddof=1) < 1.45, name


# ---------------------------------------------------------------- command line and report


@pytest.fixture(scope="module")
def folder(tmp_path_factory):
    """A made-up frozen folder for the whole of Discovery and all parts of the report."""
    root = tmp_path_factory.mktemp("checks")
    world = fake.make_world(fake.Plan(seed=57, limit="2014-12-31", drift=0.03, splits=30, eps_up=0.7))
    fake.write_frozen(world, root / "data")
    return root, ["--data", str(root / "data"), "--out", str(root / "out")], world


@pytest.fixture(scope="module")
def out(folder):
    """All three commands, the report after each of them."""
    root, base, _ = folder
    assert main(["neighbours", "--period", "discovery", *base]) == 0
    first = (root / "out" / "report.md").read_text(encoding="utf-8")
    assert "Not run yet: summary.json, checks.json." in first and "N4_close_to_close" in first
    assert main(["checks", "--period", "discovery", *base, "--draws", "100"]) == 0
    assert main(["discovery", *base]) == 0
    return root / "out"


def test_commands_write_all_parts_and_one_report(folder, out):
    _, _, world = folder
    content = {
        n: json.loads((out / f"{n}.json").read_text(encoding="utf-8"))
        for n in ("summary", "neighbours", "checks")
    }
    figures = content["checks"]["checks"]
    assert figures["main"]["net_profit_usd"] == pytest.approx(content["summary"]["main"]["net_profit_usd"])
    assert set(content["neighbours"]["neighbours"]) == set(neighbours(Settings()))
    # files and memory give the same figures
    inputs = world.inputs()
    again = all_checks(inputs, run(inputs, Settings()), fake.extras(world), draws=100)
    for name in ("test_04_random_control", "test_09_spy_with_dividends", "small_accounts"):
        assert json.loads(json.dumps(again[name])) == figures[name]
    assert figures["test_08_exposure"]["factors"]["t_lag21"] == pytest.approx(
        again["test_08_exposure"]["factors"]["t_lag21"]
    )
    text = (out / "report.md").read_text(encoding="utf-8")
    for number in range(1, 12):
        assert f"Test {number}" in text or f"Tests 8, 9 and {number}" in text, number
    for words in (
        "Small accounts",
        "It cannot show",
        "HKD",
        "rules out",
        "Break-even",
        "10 slots",
        "2 slots",
    ):
        assert words in text
    assert "WARNING" not in text and "Not run yet" not in text and "nan" not in text and "None" not in text
    widths = [
        {line.count("|") for line in block.splitlines() if line.startswith("|")}
        for block in text.split("\n\n")
    ]
    assert all(len(w) <= 1 for w in widths)  # every table has as many cells in each row
    assert text.isascii()


def test_report_command_and_mixed_parts(out, tmp_path, capsys):
    for name in ("summary", "checks"):
        content = json.loads((out / f"{name}.json").read_text(encoding="utf-8"))
        if name == "checks":
            content["program"]["study.py"] = "0" * 64
        (tmp_path / f"{name}.json").write_text(json.dumps(content), encoding="utf-8")
    assert main(["report", "--out", str(tmp_path)]) == 0
    assert "report.md" in capsys.readouterr().out
    text = (tmp_path / "report.md").read_text(encoding="utf-8")
    assert "WARNING" in text and "Not run yet: neighbours.json" in text
    with pytest.raises(FileNotFoundError):
        write_report(tmp_path / "nothing")


def test_new_commands_are_locked_like_the_old_ones(folder, tmp_path, capsys):
    root, base, _ = folder
    base = [*base[:-1], str(tmp_path / "x")]
    for command in ("neighbours", "checks"):
        for period in ("validation", "holdout"):
            assert main([command, "--period", period, *base]) == 2
        with pytest.raises(SystemExit):
            main([command, *base])  # no period
    assert "REFUSED" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        main(["discovery", "--period", "discovery", *base])
    assert not (tmp_path / "x").exists()
    capsys.readouterr()


def test_report_without_a_trade(tmp_path, capsys):
    world = fake.make_world(fake.Plan(seed=42, limit="2014-12-31", stocks=20))  # never 200 events
    fake.write_frozen(world, tmp_path / "data")
    base = ["--data", str(tmp_path / "data"), "--out", str(tmp_path / "out")]
    assert main(["discovery", "--neighbours", *base]) == 0
    assert main(["checks", "--period", "discovery", *base]) == 0
    text = (tmp_path / "out" / "report.md").read_text(encoding="utf-8")
    assert "Not one trade" in text and "FAIL" in text
    capsys.readouterr()


def test_factor_and_dividend_files_are_cut_at_the_limit(folder, tmp_path):
    from pead.loaders import load_dividends, load_factors, load_sic

    _, _, world = folder
    tables = fake.extras(world)
    late = pd.DatetimeIndex(["2015-01-02"])
    longer = replace(
        tables,
        factors=pd.concat(
            [tables.factors, pd.DataFrame({"market": 9.0, "size": 9.0, "momentum": 9.0}, late)]
        ),
        dividends=pd.concat([tables.dividends, pd.Series([9.0], late)]),
    )
    fake.write_extras(longer, tmp_path)
    paths = [tmp_path / n for n in (adapter.FACTORS_FILE, adapter.COMPANIES_FILE, adapter.SPY_FILE)]
    period = replace(DISCOVERY)
    assert load_factors(paths[0], period).index.max() == pd.Timestamp("2014-12-31")
    paid = load_dividends(paths[2], period)
    assert paid.index.max() < pd.Timestamp("2015-01-01") and paid.max() == 0.6
    assert paid.index.equals(tables.dividends.index)
    assert load_sic(paths[1]).equals(tables.industry.astype("int64"))
