"""Tests 4 to 7 of section 9: random stocks, other earnings, jumps without a filing, fake dates."""

import math
from dataclasses import replace

import numpy as np
import pandas as pd

from pead import stats
from pead.book import cash_flows, find_exits
from pead.loaders import Inputs
from pead.market import TICKS, Floats, Ints, volume_rule
from pead.sessions import NEW_YORK
from pead.settings import SEED
from pead.signals import SIGNAL, quarter_levels, quarter_number
from pead.spans import Spans
from pead.study import NO_LIMIT, Result, book, brief, over_benchmark, run, without_slots

DRAWS = 1000
QUIET_BEFORE = 20  # sessions before the entry without a filing of the random stock
REACH = 10  # sessions on both sides of a jump without a filing
SHIFT = 30  # sessions by which the fake dates come before the real ones
SIZE_GROUPS = 5
MIN_MATCHES = 20  # jumps in a cell of length and size
BATCH = 200_000  # position candidates valued at once
SECURITIES_AT_ONCE = 400


# ---------------------------------------------------------------- test 5 and test 7


def other_earnings(data: Inputs, main: Result) -> dict[str, dict[str, object]]:
    """Test 5: the same EAR rule, but earnings not up, or unreadable; and all large reactions together, as a
    yardstick for tests 6 and 7, which have no earnings condition either. As many slots as needed.
    """
    rule = replace(main.rule, slots=NO_LIMIT)
    names = ("not_up", "unreadable", "any")
    return {name: brief(without_slots(run(data, replace(rule, earnings=name), main))) for name in names}


def fake_dates(data: Inputs, main: Result) -> dict[str, object]:
    """Test 7: every filing moved 30 sessions into the past, by b and R alike.

    The whole selection is made again from the moved dates: price and volume rule at the moved b, EAR over the
    moved window, threshold from the moved EARs of the quarter before. No figure of a true event is used. A
    moved event is thrown out before the thresholds are made if anything between its b and its exit shares
    time with b to exit of any true filing of the company (signals.touches_truth).

    There is no earnings condition. Press releases were fetched only for filings with a large true reaction,
    so good earnings here would mean: chosen by the true reaction 30 sessions later. Settings refuses it.
    """
    result = without_slots(run(data, replace(main.rule, shift=SHIFT, earnings="any", slots=NO_LIMIT), main))
    pool, status = result.signals["in_pool"], result.signals["status"]
    return brief(result) | {
        "moved_events_in_pool": int(pool.sum()),
        "thrown_out_near_a_true_event": int((status == "touches_a_true_event").sum()),
        "median_threshold": float(result.signals.loc[pool, "threshold"].median()),
        "median_ear": float(result.trades["ear"].median()) if len(result.trades) else math.nan,
    }


# ---------------------------------------------------------------- test 6


def company_of(data: Inputs) -> Ints:
    """Company number of every security of the panel, -1 if the list of securities has none."""
    table = data.securities[["sid", "cik"]].dropna()
    at = data.panel.locate(table["sid"])
    out = np.full(len(data.panel.sids), -1, np.int64)
    out[at[at >= 0]] = table["cik"].to_numpy(np.int64)[at >= 0]
    return out


def find_jumps(data: Inputs, main: Result) -> tuple[pd.DataFrame, dict[str, int]]:
    """Every day on which a stock did what a signal does, but without an Item 2.02 filing near by.

    A jump ends at the close of a session R and starts at the close of b, as many sessions before as in some
    signal of the main run. It must beat the same threshold as an earnings reaction with this R, and pass the
    same price and volume rule at b. A company with a filing whose reaction session lies between b - 10 and
    R + 10 is out. The ten sessions after R are not known at the entry: this is a comparison, not a rule that
    could be traded.
    """
    panel, ses, rule, found = data.panel, data.sessions, main.rule, main.found
    company = company_of(data)
    table = data.securities
    listed = np.unique(panel.locate(table[table["is_common"] & table["exchange"].notna()]["sid"]))
    listed = listed[listed >= 0]
    known = listed[company[listed] >= 0]
    signals = found[found["status"] == SIGNAL]
    lengths = np.unique((signals["R"] - signals["b"]).to_numpy(np.int64))

    arrays = (found["quarter"].to_numpy(), found["ear"].to_numpy(), found["in_pool"].to_numpy(bool))
    level = quarter_levels(*arrays, rule)
    every = np.arange(panel.length)
    need = np.array([level.get(int(q), math.nan) for q in quarter_number(ses.days, every)])
    need = np.maximum(need, 0.0)  # stays NaN where there is no threshold
    begin = int(np.searchsorted(ses.days, data.period.first_base))
    market = panel.comparable("close", np.full(panel.length, panel.spy), every)

    parts = []
    for some in np.array_split(known, max(1, math.ceil(len(known) / SECURITIES_AT_ONCE))):
        close = panel.comparable("close", some[:, None], every)
        for w in lengths:
            gain = (close[:, w:] / close[:, :-w] - 1) - (market[w:] / market[:-w] - 1)
            who, b = np.nonzero(gain[:, begin:] > need[w + begin :])
            b = b + begin
            parts.append((some[who], b, b + w, gain[who, b]))
    sec, b, reaction, ear = (np.concatenate(column) for column in zip(*parts, strict=True))
    counts = {
        "securities_searched": len(known),
        "securities_without_a_company_number": len(listed) - len(known),
        "large_moves": len(sec),
    }

    def keep(good: np.ndarray, name: str) -> None:
        nonlocal sec, b, reaction, ear
        sec, b, reaction, ear = sec[good], b[good], reaction[good], ear[good]
        counts[name] = len(sec)

    r = found["R"].to_numpy(np.int64)
    filed = Spans.of(found["cik"], r - 1, r)
    keep(~filed.touched(company[sec], b - REACH - 1, reaction + REACH), "without_a_filing_near_by")
    keep(panel.ticks("close", sec, b) >= round(rule.min_price * TICKS), "price_of_at_least_5")
    median, traded = volume_rule(panel, sec, b, rule.window)
    good = (median >= rule.min_dollar_volume) & (traded >= rule.min_traded)
    keep(good, "volume_rule_passed")
    sid = panel.sids[sec]
    names = [f"J{s}-{t}-{t - u}" for s, t, u in zip(sid, reaction, b, strict=True)]
    jumps = pd.DataFrame(
        {
            "cik": company[sec],
            "accession": names,
            "sid": sid,
            "sec": sec,
            "b": b,
            "R": reaction,
            "e": reaction + 1 + rule.delay,
            "ear": ear,
            "dollar_volume": median[good],
            "status": SIGNAL,
        }
    )
    return jumps.sort_values("accession", kind="stable").reset_index(drop=True), counts


def jumps_without_filing(data: Inputs, main: Result) -> dict[str, object]:
    """Test 6: the same trade after equally large moves that no earnings filing explains.

    One position per company at a time, as many slots as needed. `matched` compares like with like: jumps get
    weights that make window length and size as frequent as in the main run (see `matching`).
    """
    jumps, counts = find_jumps(data, main)
    result = without_slots(book(data, jumps, main.market, replace(main.rule, slots=NO_LIMIT)))
    out: dict[str, object] = {"search": counts} | brief(result)
    if result.trades.empty:
        return out
    weights, covered = matching(main.trades, result.trades)
    ours, theirs = _gains(main, covered.astype(float)), _gains(result, weights)
    return out | {
        "median_ear": float(result.trades["ear"].median()),
        "median_ear_of_main": float(main.trades["ear"].median()),
        "matched": {
            "main_trades": int(covered.sum()),
            "part_of_main_trades": float(covered.mean()),
            "jumps": int((weights > 0).sum()),
            "gains": {
                name: {
                    "main": ours[name]["mean"],
                    "jumps": theirs[name]["mean"],
                    "difference": _difference(ours[name], theirs[name]),
                }
                for name in ours
            },
        },
    }


def _gains(result: Result, weights: Floats) -> dict[str, dict[str, float]]:
    trades = result.trades
    net = trades["net_on_position"].to_numpy()
    return {
        "net": stats.mean_by_month(net, trades["entry_day"].to_numpy(), weights),
        **{f"over_{name}": gain for name, gain in over_benchmark(result, weights).items()},
    }


def _difference(one: dict[str, float], two: dict[str, float]) -> dict[str, float]:
    """Difference of two means, their errors taken as unrelated."""
    gap, se = one["mean"] - two["mean"], math.hypot(one["se"], two["se"])
    return {"mean": gap, "se": se, "t": gap / se if se > 0 else math.nan}


def matching(main: pd.DataFrame, other: pd.DataFrame) -> tuple[Floats, np.ndarray]:
    """Weights of `other` that repeat the mix of `main`, and which main trades have a counterpart.

    A cell is one window length and one fifth of the main EARs. Cells with fewer than MIN_MATCHES other trades
    are left out on both sides, so that no handful of trades stands for many.
    """
    edges = np.quantile(main["ear"], np.arange(1, SIZE_GROUPS) / SIZE_GROUPS)

    def cell(trades: pd.DataFrame) -> pd.Series:
        length = (trades["R"] - trades["b"]).to_numpy(np.int64)
        return pd.Series(
            length * SIZE_GROUPS + np.searchsorted(edges, trades["ear"].to_numpy(), side="right")
        )

    ours, theirs = cell(main), cell(other)
    count = theirs.value_counts()
    count = count[count >= MIN_MATCHES]
    weights = theirs.map(ours.value_counts()).fillna(0.0) / theirs.map(count)
    return weights.fillna(0.0).to_numpy(float), ours.isin(count.index).to_numpy(bool)


# ---------------------------------------------------------------- test 4


def random_control(data: Inputs, main: Result, draws: int = DRAWS) -> dict[str, object]:
    """Test 4: for every trade another stock on the same dates (section 5).

    It comes from the EW basket in force at the entry and from the same third of that basket by dollar volume,
    has a price at the entry, and its company had no Item 2.02 filing whose reaction session is one of the 20
    before the entry or which came out between the last close and the entry. Costs, exits and delistings as in
    the main run. Each draw takes one such stock per trade; draws may take the same stock twice.
    """
    trades, rule = main.trades, main.rule
    if trades.empty:
        return {"draws": draws, "trades": 0}
    pools, owner = control_pools(data, main)
    size = np.array([len(sec) for _, sec, _ in pools])
    offset = np.r_[0, np.cumsum(size)]
    gain = {"net": np.empty(offset[-1]), "gross": np.empty(offset[-1])}
    for first, last in _batches(size):
        flows = _value_controls(data, main, pools[first:last])
        for name in gain:
            gain[name][offset[first] : offset[last]] = flows[name] / rule.position_usd
    rng = np.random.default_rng(SEED)
    used = size[owner] > 0
    total = {name: np.zeros(draws) for name in gain}
    for pool in owner[used]:
        pick = offset[pool] + rng.integers(0, size[pool], draws)
        for name, values in gain.items():
            total[name] += values[pick]
    count = int(used.sum())
    out: dict[str, object] = {
        "draws": draws,
        "trades": len(trades),
        "trades_with_a_control": count,
        "stocks_to_choose_from_median": float(np.median(size[owner])),
        "stocks_to_choose_from_least": int(size[owner].min()),
    }
    if count == 0:
        return out
    for name in gain:
        own = float((trades[name].to_numpy()[used] / rule.position_usd).mean())
        means = total[name] / count
        low, high = np.quantile(means, [0.025, 0.975])
        out[name] = {
            "main": own,
            "control": float(means.mean()),
            "control_low95": float(low),
            "control_high95": float(high),
            "main_minus_control": own - float(means.mean()),
            "p_one_sided": float((1 + (means >= own).sum()) / (draws + 1)),
        }
    return out


def control_pools(data: Inputs, main: Result) -> tuple[list[tuple[int, Ints, Floats]], Ints]:
    """The stocks to choose from, one pool per entry session and volume third, and the pool of every trade."""
    panel, trades, found, members = data.panel, main.trades, main.found, main.market.members
    company = company_of(data)
    r = found["R"].to_numpy(np.int64)
    filed = Spans.of(found["cik"], r - 1, r)
    early = _out_before_the_open(data, found)
    overnight = Spans.of(found["cik"][early], r[early] - 1, r[early])
    starts = np.array(list(members))
    e, volume = trades["e"].to_numpy(np.int64), trades["dollar_volume"].to_numpy()
    owner = np.empty(len(trades), np.int64)
    pools: list[tuple[int, Ints, Floats]] = []
    for session in np.unique(e):
        sec, dollar = members[int(starts[np.searchsorted(starts, session) - 1])]
        price = panel.ticks(main.rule.fill, sec, np.full(len(sec), session))
        who = company[sec]
        when = np.full(len(sec), session)
        good = (who >= 0) & (price > 0) & (price <= main.rule.position_usd * TICKS)
        good &= ~filed.touched(who, when - QUIET_BEFORE - 1, when - 1)
        good &= ~overnight.touched(who, when - 1, when)
        cuts = np.quantile(dollar, [1 / 3, 2 / 3])
        third = np.searchsorted(cuts, dollar, side="right")
        ours = np.flatnonzero(e == session)
        for which in np.unique(np.searchsorted(cuts, volume[ours], side="right")):
            mine = ours[np.searchsorted(cuts, volume[ours], side="right") == which]
            some = good & (third == which) & ~np.isin(who, trades["cik"].to_numpy()[mine])
            owner[mine] = len(pools)
            pools.append((int(session), sec[some], dollar[some]))
    return pools, owner


def _out_before_the_open(data: Inputs, found: pd.DataFrame) -> np.ndarray:
    """Filings that were public before the open of their reaction session. Unknown time: they were."""
    days = data.sessions.days
    day = pd.DatetimeIndex(days[np.minimum(found["R"].to_numpy(np.int64), len(days) - 1)].astype("M8[s]"))
    opens = (
        (day + pd.Timedelta(hours=9, minutes=30)).tz_localize(NEW_YORK).tz_convert("UTC").tz_localize(None)
    )
    return (found["accepted"].isna() | (found["accepted"] < opens.to_numpy())).to_numpy(bool)


def _batches(size: Ints) -> list[tuple[int, int]]:
    """Runs of pools with about BATCH stocks together."""
    group = np.cumsum(size) // BATCH
    cut = np.flatnonzero(np.diff(group)) + 1
    ends = [0, *cut.tolist(), len(size)]
    return list(zip(ends[:-1], ends[1:], strict=True))


def _value_controls(data: Inputs, main: Result, pools: list[tuple[int, Ints, Floats]]) -> pd.DataFrame:
    """Net and gross profit of every stock of these pools, traded like a signal."""
    rule, end = main.rule, main.market.end
    sec = np.concatenate([p[1] for p in pools]).astype(np.int64)
    e = np.repeat([p[0] for p in pools], [len(p[1]) for p in pools])
    volume = np.concatenate([p[2] for p in pools])
    if len(sec) == 0:
        return pd.DataFrame({"net": [], "gross": []}, dtype=float)
    price = data.panel.ticks(rule.fill, sec, e)
    x, kind = find_exits(data.panel, end, sec, e + rule.hold, rule.fill)
    table = pd.DataFrame({"sec": sec, "e": e, "dollar_volume": volume, "entry_ticks": price})
    table = table.assign(shares=rule.position_usd * TICKS // price, x=x, exit_kind=kind)
    return cash_flows(data, table, end, rule)
