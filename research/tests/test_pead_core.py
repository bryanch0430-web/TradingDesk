"""Proofs of section 10 of the PEAD preregistration, on made-up data only (see pead_fake.py)."""

import importlib.util
import json
import re
import subprocess
import sys
from collections import defaultdict
from dataclasses import fields, replace
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import statsmodels.api as sm
from scipy.stats import t as student_t

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pead_fake as fake  # noqa: E402
from pead import adapter, stats  # noqa: E402
from pead.benchmarks import baskets, equal_weight, month_ends, spy  # noqa: E402
from pead.book import fill_slots  # noqa: E402
from pead.costs import (
    commission,  # noqa: E402
    spread_tables,  # noqa: E402
)
from pead.costs import order_cost as order_cost_from  # noqa: E402
from pead.guard import REPO, LockedError, open_period  # noqa: E402
from pead.loaders import assemble, load, load_events  # noqa: E402
from pead.market import DataError, endings  # noqa: E402
from pead.run import main  # noqa: E402
from pead.sessions import base_and_reaction, calendar_of  # noqa: E402
from pead.settings import DISCOVERY, VALIDATION, Period, Settings, neighbours  # noqa: E402
from pead.signals import first_news, make_signals  # noqa: E402
from pead.study import describe, gates, regressions, run, without_unknown_loss  # noqa: E402

FREE = Settings(cost_mult=0.0)
MAIN = fake.SPREADS["main"]
RULES = {"H1": Settings(), **neighbours(Settings()), "late_entry": Settings(delay=1)}


def order_cost(sale, shares, price, day, volume, fill, *how, table=MAIN):
    return order_cost_from(sale, shares, price, day, volume, fill, table, *how)


# ---------------------------------------------------------------- worlds


@pytest.fixture(scope="module")
def world():
    return fake.make_world(fake.Plan(seed=11, drift=0.03))


@pytest.fixture(scope="module")
def result(world):
    return run(world.inputs(), Settings())


@pytest.fixture(scope="module")
def busy():
    """Splits, missing days, days without an opening or closing price, and sixty delistings."""
    base = fake.make_world(fake.Plan(seed=12, splits=80, eps_up=1.0, stocks=280))
    rng, bars = np.random.default_rng(5), base.bars
    stock = (bars["sid"] != fake.SPY_SID).to_numpy()
    bars = bars.assign(
        open=bars["open"].where(~stock | (rng.random(len(bars)) > 0.01)),
        close=bars["close"].where(~stock | (rng.random(len(bars)) > 0.01)),
    )
    keep = ~stock | (rng.random(len(bars)) > 0.02)
    days, rows = np.sort(bars["d"].unique()), []
    reasons = ("takeover", "bankruptcy", "cause", "unknown")
    for i, sid in enumerate(rng.permutation(280)[:40] + fake.FIRST_SID):
        rows.append(
            (sid, days[rng.integers(260, len(days) - 5)], reasons[i % 4], ("NYSE", "NASDAQ")[i // 4 % 2])
        )
    # twenty more in the middle of a position
    held = run(base.inputs(), Settings()).trades
    held = held[~held["sid"].isin([r[0] for r in rows])].drop_duplicates("sid").iloc[::3].head(20)
    assert len(held) == 20
    for i, trade in enumerate(held.itertuples()):
        last = days[np.searchsorted(days, trade.entry_day) + int(rng.integers(1, 9))]
        rows.append((trade.sid, last, reasons[i % 4], ("NYSE", "NASDAQ")[i // 4 % 2]))
    for sid, last, _, _ in rows:
        keep &= ~((bars["sid"] == sid) & (bars["d"] > last)).to_numpy()
    bars = bars[keep]
    seen = bars.groupby("sid")["d"].max()
    return base.but(bars=bars, delist=fake.delist_table([(s, seen[s], w, x) for s, _, w, x in rows]))


def change_bars(world, sid, first, last, **new):
    """Set columns of one series between two days to a value or to a function of the old column."""
    bars = world.bars.copy()
    here = (bars["sid"] == sid) & bars["d"].between(pd.Timestamp(first), pd.Timestamp(last))
    assert here.any()
    for name, value in new.items():
        bars.loc[here, name] = value(bars.loc[here, name]) if callable(value) else value
    return world.but(bars=bars)


def drop_bars(world, sid, first, last="2099-01-01"):
    bars = world.bars
    return world.but(
        bars=bars[~((bars["sid"] == sid) & bars["d"].between(pd.Timestamp(first), pd.Timestamp(last)))]
    )


def session(world_result_day, step):
    """The session `step` sessions after a day."""
    days = calendar_of(DISCOVERY).days
    return days[np.searchsorted(days, np.datetime64(world_result_day, "D")) + step]


def price(world, sid, day, field):
    bars = world.bars
    return float(bars[(bars["sid"] == sid) & (bars["d"] == pd.Timestamp(day))][field].iloc[0])


def the_trade(result, accession):
    row = result.trades[result.trades["accession"] == accession]
    assert len(row) == 1
    return row.iloc[0]


def status_of(result, accession):
    return result.signals.set_index("accession").loc[accession, "status"]


@pytest.fixture(scope="module")
def picks(result):
    """Trades in the middle of the sample, one listed on the NYSE and one on Nasdaq."""
    t = result.trades[
        (result.trades["entry_day"] > "2005-06-01") & (result.trades["entry_day"] < "2006-06-01")
    ]
    even = t["sid"] % 2 == 0
    return {"NYSE": t[even].iloc[0], "NASDAQ": t[~even].iloc[0]}


# ---------------------------------------------------------------- b, R and e

CLOCK_CASES = {
    # name: (acceptance in New York or None, filing date, report date, b, R, distance)
    "before the open": ("2005-03-08 07:30", "2005-03-08", "2005-03-08", "2005-03-07", "2005-03-08", 0),
    "after the close": ("2005-03-08 16:30", "2005-03-08", "2005-03-08", "2005-03-08", "2005-03-09", 0),
    "in the session": ("2005-03-08 11:00", "2005-03-08", "2005-03-08", "2005-03-07", "2005-03-08", 0),
    "one second before the close": (
        "2005-03-08 15:59:59",
        "2005-03-08",
        "2005-03-08",
        "2005-03-07",
        "2005-03-08",
        0,
    ),
    "exact second of the close": (
        "2005-03-08 16:00:00",
        "2005-03-08",
        "2005-03-08",
        "2005-03-07",
        "2005-03-09",
        0,
    ),
    "one second after the close": (
        "2005-03-08 16:00:01",
        "2005-03-08",
        "2005-03-08",
        "2005-03-08",
        "2005-03-09",
        0,
    ),
    "half day, after 13:00": ("2005-11-25 13:30", "2005-11-25", "2005-11-25", "2005-11-25", "2005-11-28", 0),
    "half day, before 13:00": ("2005-11-25 12:30", "2005-11-25", "2005-11-25", "2005-11-23", "2005-11-25", 0),
    "holiday": ("2005-11-24 10:00", "2005-11-25", "2005-11-24", "2005-11-23", "2005-11-25", 0),
    "Saturday": ("2005-03-12 10:00", "2005-03-14", "2005-03-12", "2005-03-11", "2005-03-14", 0),
    "summer time, 20:30 UTC": ("2005-07-12 16:30", "2005-07-12", "2005-07-12", "2005-07-12", "2005-07-13", 0),
    "winter time, 20:30 UTC": ("2005-01-11 15:30", "2005-01-11", "2005-01-11", "2005-01-10", "2005-01-11", 0),
    "first day of summer time": (
        "2005-04-04 16:05",
        "2005-04-04",
        "2005-04-04",
        "2005-04-04",
        "2005-04-05",
        0,
    ),
    "reported the session before": (
        "2005-03-08 08:00",
        "2005-03-08",
        "2005-03-07",
        "2005-03-04",
        "2005-03-08",
        1,
    ),
    "same, filed after the close": (
        "2005-03-08 16:30",
        "2005-03-08",
        "2005-03-07",
        "2005-03-04",
        "2005-03-09",
        1,
    ),
    "Friday report, Monday filing": (
        "2005-03-07 08:00",
        "2005-03-07",
        "2005-03-04",
        "2005-03-03",
        "2005-03-07",
        1,
    ),
    "Friday report, Saturday filing": (
        "2005-03-05 10:00",
        "2005-03-07",
        "2005-03-04",
        "2005-03-04",
        "2005-03-07",
        0,
    ),
    "stale": ("2005-03-08 08:00", "2005-03-08", "2005-03-04", "2005-03-07", "2005-03-08", 2),
    "report date later than acceptance": (
        "2005-03-08 07:30",
        "2005-03-08",
        "2005-03-10",
        "2005-03-07",
        "2005-03-08",
        0,
    ),
    "unknown time": (None, "2005-03-08", "2005-03-08", "2005-03-08", "2005-03-09", 0),
    "unknown time, reported the day before": (
        None,
        "2005-03-08",
        "2005-03-07",
        "2005-03-04",
        "2005-03-09",
        1,
    ),
    "no report date": ("2005-03-08 07:30", "2005-03-08", None, "2005-03-07", "2005-03-08", -1),
}


@pytest.mark.parametrize("name", CLOCK_CASES)
def test_base_and_reaction_session(name):
    accepted, filed, report, base, reaction, distance = CLOCK_CASES[name]
    ses = calendar_of(DISCOVERY)
    when = fake.utc(*accepted.split()) if accepted else np.datetime64("NaT", "ns")
    b, r, gap = base_and_reaction(
        ses,
        np.array([when], "datetime64[ns]"),
        np.array([filed], "datetime64[D]"),
        np.array([report or "NaT"], "datetime64[D]"),
    )
    assert (str(ses.days[b[0]]), str(ses.days[r[0]]), int(gap[0])) == (base, reaction, distance)
    if accepted:  # b closes strictly before, R strictly after the acceptance
        assert ses.close_utc[r[0]] > np.datetime64(when) > ses.close_utc[b[0]]


def test_calendar_has_the_special_closings():
    ses = calendar_of(DISCOVERY)
    days = set(ses.days.astype(str))
    assert not days & {"2004-06-11", "2007-01-02", "2012-10-29", "2012-10-30", "2005-03-25"}
    assert {"2012-10-26", "2012-10-31", "2014-12-31"} <= days


@pytest.mark.parametrize("name", RULES)
def test_every_entry_comes_after_the_acceptance(busy, name):
    data = busy.inputs()
    got = run(data, RULES[name])
    ses, trades = data.sessions, got.trades
    opening = trades["entry_day"].dt.tz_localize("America/New_York") + pd.Timedelta("9h30min")
    opening = opening.dt.tz_convert("UTC").dt.tz_localize(None)
    assert len(trades) > 100
    assert (opening > trades["accepted"]).all()
    assert (ses.close_utc[trades["R"]] > trades["accepted"].to_numpy()).all()
    assert (trades["e"] == trades["R"] + 1 + RULES[name].delay).all()


# ---------------------------------------------------------------- which filings count


def test_forty_five_days_count_every_filing():
    rows = [
        # company 1: the second is 45 days later, the third 46 days after the second
        (1, "2005-02-01"), (1, "2005-03-18"), (1, "2005-05-03"),
        # company 2: an amendment and a filing that is itself dropped both count
        (2, "2005-02-01"), (2, "2005-03-01"), (2, "2005-04-10"), (2, "2005-06-01"),
        # company 3: two filings on one day, the earlier hour is the news
        (3, "2005-02-01"), (3, "2005-02-01"),
    ]  # fmt: skip
    clock = ["08:00"] * 7 + ["17:00", "08:00"]
    form = ["8-k"] * 4 + ["8-k/a"] + ["8-k"] * 4
    ev = fake.event_table(
        [
            {"cik": c, "sid": c, "filed": d, "report": d, "accepted": fake.utc(d, k), "form": f}
            for (c, d), k, f in zip(rows, clock, form, strict=True)
        ]
    )
    assert first_news(ev, 45).tolist() == [True, False, True, True, False, False, True, False, True]


def test_unknown_time_comes_last_on_its_day_and_new_york_days_count():
    ev = fake.event_table(
        [
            {"cik": 1, "sid": 1, "filed": "2005-02-01"},
            {"cik": 1, "sid": 1, "filed": "2005-02-01", "accepted": fake.utc("2005-02-01", "21:00")},
            # 21:00 in New York is the next day in UTC: from 2005-02-01 to 2005-03-19 are 46 days
            {"cik": 2, "sid": 2, "filed": "2005-02-02", "accepted": fake.utc("2005-02-01", "21:00")},
            {"cik": 2, "sid": 2, "filed": "2005-03-19", "accepted": fake.utc("2005-03-19", "08:00")},
        ]
    )
    assert first_news(ev, 45).tolist() == [False, True, True, True]


def test_second_filing_is_dropped_and_blocks_the_next(world, result, picks):
    """An amendment 20 days before a traded filing takes the trade away; so does a filing without a price."""
    trade = picks["NYSE"]
    early = pd.Timestamp(trade["filed"]) - pd.Timedelta("20D")
    for change in ({"form": "8-k/a"}, {"sid": pd.NA}, {"report": pd.NaT}):
        extra = world.events[world.events["accession"] == trade["accession"]].assign(
            accession="Z-1",
            event_id=10**6,
            filed=early,
            report=early,
            accepted=pd.Timestamp(early) + pd.Timedelta("13h"),
        )
        extra = extra.assign(**change).astype(world.events.dtypes)
        got = run(world.but(events=pd.concat([world.events, extra], ignore_index=True)).inputs(), Settings())
        assert status_of(got, trade["accession"]) == "filing_in_45_days_before"
        assert status_of(got, "Z-1") != "traded"


@pytest.mark.parametrize(
    ("column", "value", "reason"),
    [
        ("form", "8-k/a", "amendment_or_other_form"),
        ("report", pd.NaT, "no_report_date"),
        ("category", "adr", "not_common_stock"),
        ("exchange", None, "not_on_nyse_amex_nasdaq"),
        ("items", "5.02", "no_item_2_02"),
        ("items", None, "no_item_2_02"),
        ("sid", pd.NA, "no_security_found"),
        ("sid", 987654, "no_price_rows"),
    ],
)
def test_reasons_of_the_event_table(world, picks, column, value, reason):
    accession = picks["NYSE"]["accession"]
    events = world.events.copy()
    events[column] = events[column].astype(object) if column in ("exchange",) else events[column]
    events.loc[events["accession"] == accession, column] = value
    assert status_of(run(world.but(events=events).inputs(), Settings()), accession) == reason


def test_price_and_volume_rule_at_b(world, picks):
    trade, sid = picks["NYSE"], picks["NYSE"]["sid"]
    days = calendar_of(DISCOVERY).days
    b, start = days[trade["b"]], days[trade["b"] - 59]
    name = trade["accession"]

    def status(changed):
        return status_of(run(changed.inputs(), Settings()), name)

    window = {"first": start, "last": b}
    assert status(change_bars(world, sid, **window, dv=10e6)) == "traded"
    assert status(change_bars(world, sid, **window, dv=10e6 - 1)) == "dollar_volume_below_10m"
    # the session before the window and the reaction session do not count
    outside = change_bars(world, sid, days[trade["b"] - 60], days[trade["b"] - 60], dv=0.0)
    assert status(change_bars(outside, sid, days[trade["R"]], days[trade["R"]], dv=0.0)) == "traded"
    # 5 missing sessions leave 55, 6 leave 54
    assert status(drop_bars(world, sid, start, days[trade["b"] - 55])) == "traded"
    assert status(drop_bars(world, sid, start, days[trade["b"] - 54])) == "traded_on_too_few_sessions"
    # a loaded session with zero dollars traded is not a traded session (D1): 5 leave 55, 6 leave 54
    zero = change_bars(world, sid, start, days[trade["b"] - 55], dv=0.0)
    positive = change_bars(zero, sid, days[trade["b"] - 54], b, dv=20e6)
    assert status(positive) == "traded"
    assert status(
        change_bars(positive, sid, days[trade["b"] - 54], days[trade["b"] - 54], dv=0.0)
    ) == "traded_on_too_few_sessions"
    # tiny positive volume still counts as traded and sits near zero in the median: 31 of 60 at 20 million
    small = change_bars(world, sid, start, days[trade["b"] - 31], dv=1.0)
    assert status(change_bars(small, sid, days[trade["b"] - 30], b, dv=20e6)) == "traded"
    # 29 zero-volume sessions sit in the median as zero, and are not traded sessions
    half = change_bars(world, sid, start, days[trade["b"] - 31], dv=0.0)
    assert status(change_bars(half, sid, days[trade["b"] - 30], b, dv=20e6)) == "traded_on_too_few_sessions"
    # exactly 5.00 passes, one hundredth of a cent less does not (the split factor keeps the return)
    old = price(world, sid, b, "close")
    for target, reason in ((5.0, "traded"), (4.9999, "price_below_5")):
        shrink = target / old
        changed = change_bars(
            world,
            sid,
            "2004-01-01",
            "2006-12-29",
            open=lambda x, k=shrink: x * k,
            close=lambda x, k=shrink: x * k,
        )
        assert status(change_bars(changed, sid, b, b, close=target)) == reason
    assert status(change_bars(world, sid, b, b, close=np.nan)) == "no_close_on_b"
    assert (
        status(change_bars(world, sid, days[trade["R"]], days[trade["R"]], close=np.nan)) == "no_close_on_R"
    )


@pytest.mark.parametrize(
    ("row", "reason"),
    [
        ({"eps": 0.10, "eps_year_ago": 0.10}, "earnings_not_up"),
        ({"eps": -0.10, "eps_year_ago": 0.10}, "earnings_not_up"),
        ({"eps": -0.10, "eps_year_ago": -0.30}, "traded"),
        ({"method": "text:sentence"}, "earnings_unreadable"),
        ({"method": "net_income:table"}, "earnings_unreadable"),
        ({"method": None}, "earnings_unreadable"),
        ({"eps_year_ago": np.nan}, "earnings_unreadable"),
    ],
)
def test_earnings_surprise(world, picks, row, reason):
    accession, eps = picks["NYSE"]["accession"], world.eps.copy()
    for name, value in row.items():
        eps.loc[eps["accession"] == accession, name] = value
    assert status_of(run(world.but(eps=eps).inputs(), Settings()), accession) == reason


def test_release_that_was_never_read_stops_the_program(world, picks, result):
    """Reading 26: only a filing above the threshold needs a row in the earnings table."""
    accession = picks["NYSE"]["accession"]
    with pytest.raises(DataError, match=f"1 filings above the threshold were never read: {accession}"):
        run(world.but(eps=world.eps[world.eps["accession"] != accession]).inputs(), Settings())
    found = result.signals.set_index("accession")
    needed = found.index[found["in_pool"] & (found["ear"] > found["threshold"]) & (found["ear"] > 0)]
    few = world.but(eps=world.eps[world.eps["accession"].isin(needed)])
    assert len(few.eps) < 0.2 * len(world.eps)
    pd.testing.assert_frame_equal(run(few.inputs(), Settings()).trades, result.trades)
    nothing = world.but(eps=world.eps.head(0)).inputs()
    assert len(run(nothing, Settings(earnings="any")).trades) > len(result.trades)  # needs no release


@pytest.mark.parametrize("reason", ["no_sid", "other_share_class", "wrong_company"])
def test_marked_filings_are_no_events_but_still_count_for_45_days(world, picks, reason):
    trade = picks["NYSE"]
    one = world.events[world.events["accession"] == trade["accession"]]
    events = world.events.copy()
    events.loc[one.index, "dropped"] = reason
    got = run(world.but(events=events).inputs(), Settings())
    assert status_of(got, trade["accession"]) == reason
    assert not got.signals.set_index("accession").loc[trade["accession"], "in_pool"]
    earlier = one.assign(
        accession="EARLIER", event_id=10**6, dropped=reason, accepted=one["accepted"] - pd.Timedelta(days=30),
        filed=one["filed"] - pd.Timedelta(days=30), report=one["report"] - pd.Timedelta(days=30),
    )  # fmt: skip
    got = run(world.but(events=pd.concat([world.events, earlier])).inputs(), Settings())
    assert status_of(got, "EARLIER") == reason
    assert status_of(got, trade["accession"]) == "filing_in_45_days_before"


def test_item_12_filings_are_no_events_but_still_count_for_45_days():
    """Section 1 begins on 2004-08-23. The files also hold the older Item 12 (shared format)."""
    world = fake.make_world(fake.Plan(seed=8, stocks=5, limit="2005-06-30"))
    rows = [("OLD", "2004-08-20"), ("NEW", "2004-08-23"), ("NEXT", "2004-10-04"), ("FREE", "2004-10-05")]
    stock = {"OLD": 100, "NEXT": 100, "NEW": 101, "FREE": 102}
    events = [
        {"accession": name, "sid": stock[name], "cik": stock[name], "filed": day, "report": day,
         "accepted": fake.utc(day, "08:00"), "items": "12" if name.startswith("OLD") else "2.02"}
        for name, day in rows
    ]  # fmt: skip
    events.append(events[0] | {"accession": "OLD2", "sid": 102, "cik": 102})  # 46 days before FREE
    found = make_signals(world.but(events=fake.event_table(events)).inputs(), Settings())
    found = found.set_index("accession")["status"]
    assert found["OLD"] == found["OLD2"] == "before_item_2_02"
    assert found["NEXT"] == "filing_in_45_days_before"
    assert found["NEW"] == found["FREE"] == "base_before_the_period"


def test_loader_keeps_the_items_column(tmp_path):
    """D3: events.parquet has items, and load_events brings it into the program."""
    events = pd.DataFrame(
        [
            {
                "event_id": 0,
                "cik": 5000,
                "accession": "A-1",
                "form": "8-K",
                "symbol": "S0",
                "sid": 100,
                "category": "common",
                "exchange": "NYSE",
                "items": " Item 2.02, 9.01 ",
                "accepted": pd.Timestamp("2005-06-01 13:00"),
                "filed": pd.Timestamp("2005-06-01"),
                "report": pd.Timestamp("2005-06-01"),
                "dropped": "",
            }
        ]
    ).rename(columns=adapter.EVENTS)
    events.to_parquet(tmp_path / adapter.EVENTS_FILE, index=False)
    got = load_events(tmp_path, DISCOVERY)
    assert got.loc[0, "items"] == "item 2.02, 9.01"


def test_ear_and_threshold_by_hand(busy):
    """Announcement return from raw prices, threshold from the pool of the calendar quarter before."""
    signals = run(busy.inputs(), Settings()).signals
    bars = busy.bars.assign(p=busy.bars["close"] * busy.bars["adj"]).set_index(["sid", "d"])["p"]
    days = calendar_of(DISCOVERY).days
    pool = signals[signals["in_pool"]].assign(rday=lambda x: days[x["R"]], bday=lambda x: days[x["b"]])
    hand = []
    for row in pool.itertuples():
        b, r = pd.Timestamp(row.bday), pd.Timestamp(row.rday)
        hand.append(bars[row.sid, r] / bars[row.sid, b] - bars[fake.SPY_SID, r] / bars[fake.SPY_SID, b])
    assert np.allclose(pool["ear"], hand, atol=1e-6, rtol=0)
    quarter = pd.PeriodIndex(pool["rday"], freq="Q")
    checked = 0
    for q in quarter.unique():
        before = np.sort(pool["ear"].to_numpy()[quarter == q - 1])
        limit = pool["threshold"].to_numpy()[quarter == q]
        if len(before) < 200:
            assert np.isnan(limit).all()
            continue
        at = 0.9 * (len(before) - 1)  # linear interpolation
        low = int(at)
        assert np.allclose(
            limit, before[low] + (at - low) * (before[low + 1] - before[low]), atol=1e-12, rtol=0
        )
        checked += 1
    assert checked >= 6


def test_threshold_needs_the_minimum_pool(world, result):
    pool = result.signals[result.signals["in_pool"]].groupby("quarter").size()
    exact = Settings(min_pool=int(pool.iloc[1]))
    one_more = replace(exact, min_pool=exact.min_pool + 1)
    quarter = pool.index[2]
    data = world.inputs()
    for rule, missing in ((exact, False), (one_more, True)):
        got = make_signals(data, rule)
        assert got[got["quarter"] == quarter]["threshold"].isna().all() == missing


def test_ear_must_be_above_zero_as_well(world):
    """With a low percentile the threshold is negative: an EAR between it and zero is still no signal."""
    got = make_signals(world.inputs(), Settings(percentile=0.2))
    assert (got["threshold"].dropna() < 0).all()
    between = (got["ear"] > got["threshold"]) & (got["ear"] <= 0) & got["in_pool"] & got["threshold"].notna()
    assert between.sum() > 100
    assert set(got[between]["status"]) == {"ear_not_above_threshold"}
    assert (got[got["status"] == "signal"]["ear"] > 0).all()


# ---------------------------------------------------------------- the future


COMPARED = ["b", "R", "e", "ear", "dollar_volume", "threshold", "eps", "in_pool", "status"]


def scramble_after(world, day):
    """Another future: other prices, volumes, splits, earnings, filings and delistings after the day."""
    rng, cut = np.random.default_rng(99), pd.Timestamp(day)
    bars, events, eps = world.bars.copy(), world.events.copy(), world.eps.copy()
    later = (bars["d"] > cut).to_numpy()
    for name in ("open", "close", "dv"):
        bars.loc[later, name] = bars.loc[later, name] * rng.uniform(0.3, 3, later.sum())
    bars.loc[later & (bars["sid"] != fake.SPY_SID), "adj"] *= 2.0
    gone = later & (bars["sid"] % 7 == 0).to_numpy()
    lost = [(s, cut, "bankruptcy", "NYSE") for s in bars[gone]["sid"].unique()]
    known = world.delist[world.delist["last_day"] <= cut]
    lost = [row for row in lost if row[0] not in set(known["sid"])]
    new = events["filed"] > cut
    eps.loc[eps["accession"].isin(events[new]["accession"]), "eps"] = 9.0
    events = events[~new | (rng.random(len(events)) < 0.5)]
    return world.but(
        bars=bars[~gone],
        events=events,
        eps=eps,
        delist=pd.concat([known, fake.delist_table(lost)], ignore_index=True),
    )


@pytest.mark.parametrize("day", ["2005-07-01", "2005-11-25", "2006-03-15", "2006-06-30"])
def test_cut_the_future(busy, day):
    """Signals up to a day are the same whether later rows exist, are missing or are different."""
    whole = make_signals(busy.inputs(), Settings())
    known = whole[calendar_of(DISCOVERY).days[whole["R"]] <= np.datetime64(day)]
    known = known.set_index("accession")[COMPARED]
    assert (known["status"] == "signal").sum() > 20
    for other in (busy.until(day), scramble_after(busy, day)):
        again = make_signals(other.inputs(), Settings()).set_index("accession")
        pd.testing.assert_frame_equal(again.loc[known.index, COMPARED], known, check_exact=True)


def test_other_future_leaves_the_ledger_of_the_past(busy):
    day = np.datetime64("2006-03-15")
    one, two = run(busy.inputs(), Settings()), run(scramble_after(busy, day).inputs(), Settings())
    # `net_of_entries` is the final gain of the trades begun on a day, only the bootstrap uses it
    rows = [r.daily[r.daily["d"] <= pd.Timestamp(day)].drop(columns="net_of_entries") for r in (one, two)]
    assert len(rows[0]) > 250
    pd.testing.assert_frame_equal(*rows, check_exact=False, rtol=1e-12)
    done = [
        r.trades[r.trades["exit_day"] <= pd.Timestamp(day)].drop(columns="planned_exit_day")
        for r in (one, two)
    ]
    pd.testing.assert_frame_equal(*(d.reset_index(drop=True) for d in done), check_exact=False, rtol=1e-12)
    begun = [r.trades[r.trades["entry_day"] <= pd.Timestamp(day)]["accession"].tolist() for r in (one, two)]
    assert begun[0] == begun[1]


# ---------------------------------------------------------------- series, splits, halts, delistings


def test_symbol_change_and_reuse(world, result, picks):
    """Series are found by sid. The same letters on two sids, or new letters on one, change nothing."""
    a, b = picks["NYSE"]["sid"], picks["NASDAQ"]["sid"]
    bars = world.bars.assign(symbol=world.bars["symbol"].astype(str))
    half = bars["d"] >= picks["NYSE"]["entry_day"]
    bars.loc[(bars["sid"] == a) & half, "symbol"] = "NEW"
    bars.loc[(bars["sid"] == b) & half, "symbol"] = "S0"
    got = run(world.but(bars=bars).inputs(), Settings())
    pd.testing.assert_frame_equal(got.trades, result.trades)


def split_from(world, sid, day, ratio):
    """A split with this ex-date: more shares at a lower price, the same money."""
    return change_bars(
        world,
        sid,
        day,
        "2006-12-29",
        open=lambda x: x / ratio,
        close=lambda x: x / ratio,
        adj=lambda x: x * ratio,
    )


@pytest.mark.parametrize("ratio", [2.0, 1.5, 7.0, 0.1, 0.25])
@pytest.mark.parametrize("where", ["R", "e", "held", "exit"])
def test_splits_change_nothing_but_the_share_count(world, result, picks, ratio, where):
    trade = picks["NASDAQ"]
    days = calendar_of(DISCOVERY).days
    at = {"R": trade["R"], "e": trade["e"], "held": trade["e"] + 7, "exit": trade["x"]}[where]
    got = run(split_from(world, trade["sid"], days[at], ratio).inputs(), FREE)
    if where in ("R", "e") and ratio < 1 and trade["entry_price"] / ratio > 1280:
        assert status_of(got, trade["accession"]) == "no_whole_share"
        return
    new = the_trade(got, trade["accession"])
    assert new["ear"] == pytest.approx(trade["ear"], abs=1e-4)
    assert new["gross"] / new["paid"] == pytest.approx(trade["gross"] / trade["paid"], abs=2e-4)
    if where in ("held", "exit"):
        assert (new["shares"], new["exit_shares"]) == (
            trade["shares"],
            pytest.approx(trade["shares"] * ratio),
        )
    else:
        assert new["shares"] == new["exit_shares"] == 12_800_000 // round(new["entry_price"] * 10_000)
    worst = (got.daily.set_index("d")["pnl"].abs()).max()
    assert worst < 128_000 * 0.02  # no day shows the split as a profit or a loss


def ended(world, trade, sessions, reason, exchange):
    """The world in which the stock of a trade trades for the last time some sessions after the entry."""
    last = session(trade["entry_day"], sessions)
    out = drop_bars(world, trade["sid"], session(last, 1))
    return out.but(delist=fake.delist_table([(trade["sid"], last, reason, exchange)])), last


@pytest.mark.parametrize(
    ("home", "reason", "left"),
    [
        ("NYSE", "takeover", 1.0),
        ("NASDAQ", "takeover", 1.0),
        ("NYSE", "bankruptcy", 0.70),
        ("AMEX", "cause", 0.70),
        ("NASDAQ", "cause", 0.45),
        ("NYSE", "unknown", 0.70),
        ("NASDAQ", "unknown", 0.45),
        (None, "bankruptcy", 0.45),  # empty exchange in the delist table takes the larger loss (D2)
        ("", "cause", 0.45),
    ],
)
def test_delisting(world, picks, home, reason, left):
    trade = picks["NYSE"]
    changed, last = ended(world, trade, 6, reason, home)
    got = run(changed.inputs(), Settings())
    new = the_trade(got, trade["accession"])
    final = price(world, trade["sid"], last, "close")
    assert new["exit_kind"] == reason
    assert new["exit_day"] == pd.Timestamp(session(last, 1))
    assert new["exit_price"] == pytest.approx(final)  # reading 35: the last price before the loss
    assert new["delist_loss"] == pytest.approx(1.0 - left)
    assert new["exit_price"] * (1.0 - new["delist_loss"]) == pytest.approx(final * left)
    assert new["received"] == pytest.approx(new["exit_shares"] * final * left)
    fee = order_cost(True, new["shares"], final * left, new["exit_day"], new["dollar_volume"], "open")[
        "total"
    ]
    assert new["net"] == pytest.approx(
        new["shares"] * (final * left - new["entry_price"]) - new["entry_total"] - fee
    )
    rows = got.daily.set_index("d")
    # the benchmark gets the overnight part of the day on which the loss is booked
    benches = got.market.benches["spy"]
    data = changed.inputs()
    k = int(new["x"])
    held = data.panel.comparable("close", new["sec"], k - 1) * new["shares"]
    assert held == pytest.approx(new["shares"] * final)
    without = run(
        changed.but(events=changed.events[changed.events["accession"] != trade["accession"]]).inputs(),
        Settings(),
    )
    other = without.daily.set_index("d")["X_spy"]
    day = pd.Timestamp(session(last, 1))
    assert rows.loc[day, "X_spy"] - other.get(day, 0.0) == pytest.approx(
        held * benches.night[k] / 128_000, abs=1e-9
    )
    no_loss = run(changed.inputs(), replace(Settings(), unknown_loss=False))
    unpaid = the_trade(no_loss, trade["accession"])
    expected_loss = 0.0 if reason in ("takeover", "unknown") else 1.0 - left
    assert unpaid["exit_price"] == pytest.approx(final)
    assert unpaid["delist_loss"] == pytest.approx(expected_loss)
    assert unpaid["received"] == pytest.approx(unpaid["shares"] * final * (1.0 - expected_loss))


def test_end_of_the_data_is_no_delisting(world, picks):
    """Without a row in the table the position is kept at its last price and closed with the period."""
    trade = picks["NYSE"]
    changed, last = ended(world, trade, 6, "bankruptcy", "NYSE")
    got = run(changed.but(delist=fake.no_delistings()).inputs(), Settings())
    new = the_trade(got, trade["accession"])
    assert new["exit_kind"] == "period_end"
    assert new["exit_day"] == pd.Timestamp("2006-12-29")
    assert new["exit_price"] == pytest.approx(price(world, trade["sid"], last, "close"))
    assert new["exit_commission"] == pytest.approx(1.0)
    assert got.facts["series"]["stopped_without_a_row"] == 1
    # a last trade on the last session of the period: the delisting falls after it
    days = calendar_of(DISCOVERY).days
    data = world.but(delist=fake.delist_table([(trade["sid"], "2006-12-29", "bankruptcy", "NYSE")])).inputs()
    gone = endings(data.panel, data.sessions, data.delist, data.securities, True)
    assert days[gone.session[data.panel.locate([trade["sid"]])[0]]] == np.datetime64("2007-01-03")
    assert run(data, Settings()).trades["net"].sum() == pytest.approx(
        run(world.inputs(), Settings()).trades["net"].sum()
    )


def test_halt_at_the_exit(world, picks):
    trade = picks["NYSE"]
    exit_ = pd.Timestamp(trade["exit_day"])
    halted = drop_bars(world, trade["sid"], exit_, session(exit_, 2))
    # on the next session the stock trades but has no usable opening price
    halted = change_bars(halted, trade["sid"], session(exit_, 3), session(exit_, 3), open=np.nan)
    new = the_trade(run(halted.inputs(), Settings()), trade["accession"])
    assert (new["exit_kind"], new["exit_day"]) == ("late", pd.Timestamp(session(exit_, 4)))
    assert new["exit_price"] == pytest.approx(price(world, trade["sid"], session(exit_, 4), "open"))
    at_close = the_trade(run(halted.inputs(), RULES["N4_close_to_close"]), trade["accession"])
    assert at_close["exit_day"] == pd.Timestamp(session(exit_, 3))


def test_halt_during_the_position_keeps_the_last_price(world, result, picks):
    trade = picks["NYSE"]
    a, b = session(trade["entry_day"], 5), session(trade["entry_day"], 8)
    got = run(drop_bars(world, trade["sid"], a, b).inputs(), Settings())
    assert the_trade(got, trade["accession"])["net"] == pytest.approx(trade["net"])
    naive = naive_days(drop_bars(world, trade["sid"], a, b), got)
    assert np.allclose(naive["pnl"], got.daily["pnl"], atol=1e-6, rtol=0)


def test_no_opening_price_no_position(world, picks):
    trade = picks["NYSE"]
    day = trade["entry_day"]
    assert status_of(
        run(drop_bars(world, trade["sid"], day, day).inputs(), Settings()), trade["accession"]
    ) == ("no_price_at_entry")
    changed = change_bars(world, trade["sid"], day, day, open=np.nan)
    assert status_of(run(changed.inputs(), Settings()), trade["accession"]) == "no_price_at_entry"


# ---------------------------------------------------------------- shares and costs


def test_whole_shares_in_hundredths_of_a_cent(world, picks):
    trade = picks["NYSE"]
    for opening, shares in ((12.80, 100), (12.8001, 99), (0.07, 18285), (1280.0, 1), (1280.0001, None)):
        changed = change_bars(world, trade["sid"], trade["entry_day"], trade["entry_day"], open=opening)
        got = run(changed.inputs(), Settings())
        if shares is None:
            assert status_of(got, trade["accession"]) == "no_whole_share"
        else:
            assert the_trade(got, trade["accession"])["shares"] == shares


def test_commission_minimum_and_maximum():
    def paid(shares, price, plan="fixed"):
        return float(commission(np.array(float(shares)), np.array(shares * price), plan))

    assert paid(100, 12.80) == 1.00  # 0.50 is lifted to the minimum
    assert paid(256, 5.00) == pytest.approx(1.28)
    assert paid(20, 4.00) == pytest.approx(0.80)  # 1% of 80 wins over the minimum
    assert paid(12_800, 0.10) == pytest.approx(12.80)  # 1% of 1,280 instead of 64
    assert paid(100, 12.80, "tiered") == pytest.approx(0.35)
    assert paid(256, 5.00, "tiered") == pytest.approx(0.896)


def test_fees_by_hand_and_golden_rows_of_the_cost_table():
    buy = order_cost(False, 51, 25.0, "2006-07-03", 10e6, "open")
    sell = order_cost(True, 51, 25.0, "2006-07-03", 10e6, "open")
    assert float(buy["regulatory"]) == 0.0
    # reading 17: the rates of 2026 in every year
    for day in ("2004-07-01", "2006-07-03", "2014-12-31"):
        fee = order_cost(True, 51, 25.0, day, 10e6, "open")["regulatory"]
        assert float(fee) == pytest.approx(1275 * 20.60e-6 + 51 * 0.000195)
    assert float(order_cost(True, 90_000, 1.0, "2006-07-03", 10e6, "open")["regulatory"]) == pytest.approx(
        90_000 * 20.60e-6 + 9.79
    )
    both = {k: float(buy[k] + sell[k]) for k in buy}
    # round trip printed in P4's cost_table.csv: fixed, open, 2006; the regulatory part is not P4's
    assert both["spread"] == pytest.approx(5.128936, abs=2e-3)
    assert both["commission"] + both["exchange"] == pytest.approx(2.000306)


def test_half_spread_by_hand():
    """Reading 17: max(base, half a cent / price) + surcharge; straight lines in logs, flat outside."""
    rows = pd.DataFrame(
        {
            "model": "main",
            "year": [2006, 2006, 2007, 2007],
            "volume": [1e6, 1e8, 1e6, 1e8],
            "base": [16.0, 4.0, 1.0, 1.0],
            "open": [9.0, 9.0, 2.0, 2.0],
            "auction": [16.0, 4.0, 3.0, 3.0],
        }
    )
    table = spread_tables(rows)["main"]

    def bps(price, day, volume, fill):
        day = np.array([day], "datetime64[D]")
        return float(table.bps(np.array([price]), day, np.array([volume]), fill)[0])

    assert bps(100.0, "2006-05-01", 1e7, "open") == pytest.approx(8 + 9)  # half way in logs
    assert bps(100.0, "2006-05-01", 1e7, "auction") == pytest.approx(8 + 8)
    assert bps(100.0, "2006-05-01", 1e4, "open") == pytest.approx(16 + 9)
    assert bps(100.0, "2006-05-01", 1e11, "open") == pytest.approx(4 + 9)
    assert bps(5.0, "2006-05-01", 1e11, "open") == pytest.approx(10 + 9)  # half a cent on 5 dollars
    assert bps(100.0, "2007-01-03", 1e7, "open") == pytest.approx(1 + 2)  # the year of the fill
    with pytest.raises(ValueError, match="2008"):
        bps(100.0, "2008-01-03", 1e7, "open")
    for wrong in (rows.assign(base=0.0), pd.concat([rows, rows])):
        with pytest.raises(ValueError, match="spread table"):
            spread_tables(wrong)


def test_entry_and_exit_take_the_spread_of_their_own_year(world):
    turn = run(world.inputs(), Settings()).trades
    turn = turn[(turn["entry_day"] < "2006-01-01") & (turn["exit_day"] > "2006-01-01")]
    assert len(turn) > 0
    for trade in turn.itertuples():
        volume = trade.dollar_volume
        buy = order_cost(False, trade.shares, trade.entry_price, trade.entry_day, volume, "open")
        sell = order_cost(True, trade.exit_shares, trade.exit_price, trade.exit_day, volume, "open")
        wrong = order_cost(True, trade.exit_shares, trade.exit_price, trade.entry_day, volume, "open")
        assert trade.entry_spread == pytest.approx(float(buy["spread"]))
        assert trade.exit_spread == pytest.approx(float(sell["spread"]))
        assert float(wrong["spread"]) > 1.1 * trade.exit_spread  # 2005 is dearer than 2006


def test_second_spread_line_is_dearer_from_2018_only(world, result):
    """Reading 18."""
    for day, more in (
        ("2017-12-29", False),
        ("2018-01-02", True),
        ("2019-06-03", True),
        ("2020-06-01", True),
    ):
        one, two = (
            float(order_cost(False, 20, 60.0, day, 20e6, "open", table=fake.SPREADS[m])["spread"])
            for m in ("main", "second")
        )
        assert (two > 1.2 * one) == more and two >= one
    other = run(world.inputs(), Settings(spread="second"), result).trades
    assert np.allclose(other["net"], result.trades["net"])  # 2005 and 2006: no difference


def test_same_costs_as_agent_p4():
    """All but the fees on sales, which reading 17 fixes at the rates of 2026."""
    path = REPO / "research" / "agents" / "P4_costs" / "costs.py"
    if not path.exists():
        pytest.skip("costs.py of agent P4 is not here")
    spec = importlib.util.spec_from_file_location("p4_costs", path)
    p4 = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(p4)
    rng = np.random.default_rng(0)
    n = 4000
    price_ = np.exp(rng.uniform(np.log(0.5), np.log(900), n)).round(2)
    shares = np.maximum(1, 1280 // price_)
    day = np.datetime64("2004-01-02") + rng.integers(0, 6200, n)
    volume = np.exp(rng.uniform(np.log(1e6), np.log(3e9), n))
    for side in ("buy", "sell"):
        for plan in ("fixed", "tiered"):
            for fill in ("open", "auction"):
                for model, table in (("in_period", "main"), ("dearest", "second")):
                    theirs = p4.cost(side, shares, price_, day, volume, plan, 1.5, fill=fill, model=model)
                    how = (plan, 1.5)
                    sale, table = side == "sell", fake.SPREADS[table]
                    ours = order_cost(sale, shares, price_, day, volume, fill, *how, table=table)
                    for part in ("commission", "exchange"):
                        assert np.allclose(ours[part], theirs[part], rtol=1e-12, atol=1e-12), part
                    assert np.allclose(ours["spread"], theirs["spread"], rtol=0.005)  # a grid of volumes


def test_cost_on_both_sides_and_one_multiplier(world, result):
    one, trades = result, result.trades
    for side in ("entry", "exit"):
        parts = sum(trades[f"{side}_{p}"] for p in ("commission", "exchange", "regulatory", "spread"))
        assert np.allclose(parts, trades[f"{side}_total"])
        assert (trades[f"{side}_commission"] >= 0.99).all()
        assert (trades[f"{side}_spread"] > 0).all()
    assert (trades["entry_regulatory"] == 0).all()
    assert (trades["exit_regulatory"] > 0).all()
    assert np.allclose(trades["net"], trades["gross"] - trades["entry_total"] - trades["exit_total"])
    for k in (0.0, 1.5, 2.0):
        other = run(world.inputs(), Settings(cost_mult=k)).trades
        for part in ("commission", "exchange", "regulatory", "spread", "total"):
            for side in ("entry", "exit"):
                assert np.allclose(other[f"{side}_{part}"], k * one.trades[f"{side}_{part}"])
        assert np.allclose(other["gross"], trades["gross"])
    tiered = run(world.inputs(), Settings(plan="tiered")).trades
    assert (tiered["entry_commission"] < trades["entry_commission"]).all()
    assert np.allclose(tiered["entry_spread"], trades["entry_spread"])


# ---------------------------------------------------------------- slots and period


def test_slots_ties_and_exits_before_entries():
    traded, full, held = "traded", "no_free_slot", "company_already_held"
    # sessions, exit sessions, companies, already sorted by session, EAR, accession
    assert fill_slots(np.array([1, 1, 1]), np.array([21, 21, 21]), np.array([1, 2, 3]), 2).tolist() == [
        traded,
        traded,
        full,
    ]
    # the exit of session 21 frees the slot for an entry of session 21, not of session 20
    got = fill_slots(np.array([1, 20, 21]), np.array([21, 40, 41]), np.array([1, 2, 3]), 1)
    assert got.tolist() == [traded, full, traded]
    # a held company takes no slot; it may come back at the open at which it is sold
    got = fill_slots(np.array([1, 5, 5, 21]), np.array([21, 25, 25, 41]), np.array([1, 1, 2, 1]), 2)
    assert got.tolist() == [traded, held, traded, traded]


def test_short_of_slots_takes_the_highest_ear(busy):
    data = busy.inputs()
    free = run(data, Settings())
    tight = run(data, Settings(slots=3))
    assert free.signals["status"].value_counts().get("no_free_slot", 0) == 0
    lost = tight.signals[tight.signals["status"] == "no_free_slot"]
    assert len(lost) > 20
    taken = tight.trades
    for row in lost.itertuples():
        # all three slots are in use, and whoever came in on the same day had a higher EAR
        inside = taken[(taken["e"] <= row.e) & (taken["x"] > row.e)]
        assert len(inside) == 3
        assert (inside[inside["e"] == row.e]["ear"] >= row.ear).all()
    assert tight.daily["positions"].max() == 3
    assert tight.rule.capital == 3 * 1280


def test_equal_ear_goes_to_the_lower_accession(world, result):
    """Two stocks with the same prices and the same filing hour."""
    trades = result.trades
    first = trades[trades["entry_day"] > "2005-06-01"].iloc[0]
    twin_sid, twin_cik = 9999, 99999
    bars = world.bars
    copy = bars[bars["sid"] == first["sid"]].assign(sid=twin_sid)
    event = world.events[world.events["accession"] == first["accession"]]
    for name in ("A-", "Z-"):
        twin = event.assign(accession=name, sid=pd.array([twin_sid], "Int64"), cik=twin_cik, event_id=10**6)
        eps = world.eps[world.eps["accession"] == first["accession"]].assign(accession=name)
        changed = world.but(
            bars=pd.concat([bars, copy], ignore_index=True),
            events=pd.concat([world.events, twin], ignore_index=True),
            eps=pd.concat([world.eps, eps], ignore_index=True),
        )
        only = changed.events["accession"].isin([first["accession"], name])
        pool = world.events["filed"] < pd.Timestamp("2005-04-01")
        changed = changed.but(
            events=changed.events[only | pool.reindex(changed.events.index, fill_value=False)]
        )
        got = run(changed.inputs(), Settings(slots=1, percentile=0.5))
        same_day = got.signals[got.signals["accession"].isin([first["accession"], name])].set_index(
            "accession"
        )["status"]
        winner = min(first["accession"], name)
        if same_day.isna().any() or "no_threshold" in set(same_day):
            pytest.fail("the example must reach the slots")
        assert same_day[winner] == "traded"
        assert same_day.drop(winner).iloc[0] == "no_free_slot"


def test_signal_that_cannot_be_bought_takes_no_slot(world, picks, result):
    """One slot. The better signal of a day has no price at the open: the other one is bought."""
    day = result.trades.groupby("entry_day").filter(lambda g: len(g) >= 2)["entry_day"].iloc[0]
    pair = result.trades[result.trades["entry_day"] == day].sort_values("ear", ascending=False)
    best, second = pair.iloc[0], pair.iloc[1]
    keep = world.events["accession"].isin(pair["accession"]) | (
        world.events["filed"] < day - pd.Timedelta("45D")
    )
    few = world.but(events=world.events[keep])
    one = Settings(slots=1, min_pool=1)

    def verdicts(changed):
        s = run(changed.inputs(), one).signals.set_index("accession")["status"]
        return s[best["accession"]], s[second["accession"]]

    before = verdicts(few)
    if before[0] != "traded":
        pytest.skip("slot in use by an older trade in this world")
    assert before == ("traded", "no_free_slot")
    assert verdicts(change_bars(few, best["sid"], day, day, open=np.nan)) == ("no_price_at_entry", "traded")
    assert verdicts(change_bars(few, best["sid"], day, day, open=2000.0)) == ("no_whole_share", "traded")


def test_period_borders(world, result):
    days = calendar_of(DISCOVERY).days
    signals, last = result.signals, int(np.searchsorted(days, np.datetime64("2006-12-29")))
    early = signals["status"] == "base_before_the_period"
    assert early.any()
    assert (days[signals[early]["b"]] < np.datetime64("2005-01-03")).all()
    assert (days[result.trades["b"]] >= np.datetime64("2005-01-03")).all()
    assert signals[early]["in_pool"].sum() >= 200  # they still make the first threshold
    late = signals["status"] == "planned_exit_after_the_period"
    assert late.any()
    assert (signals[late]["e"] + 20 > last).all()
    assert (result.trades["e"] + 20 <= last).all()
    # an exit planned for the very last session is allowed: move the end of the period onto a planned exit
    trade = result.trades.iloc[-1]
    for shift, expected in ((0, "traded"), (-1, "planned_exit_after_the_period")):
        end = days[int(trade["x"]) + shift]
        shorter = world.until(str(end)).but(period=replace(world.period, limit=end))
        assert status_of(run(shorter.inputs(), Settings()), trade["accession"]) == expected


def test_first_base_day_is_inside(world):
    """b on 2005-01-03 counts, b on 2004-12-31 does not."""
    ev = world.events[world.events["filed"] < "2004-12-20"]
    new = fake.event_table(
        [
            {
                "cik": 9000 + i,
                "sid": 100 + i,
                "filed": d,
                "report": d,
                "accepted": fake.utc(d, "16:30"),
                "accession": f"N-{i}",
            }
            for i, d in enumerate(["2004-12-31", "2005-01-03"])
        ]
    )
    got = make_signals(
        world.but(events=pd.concat([ev, new.astype(ev.dtypes)], ignore_index=True)).inputs(), Settings()
    )
    status = got.set_index("accession")["status"]
    assert status["N-0"] == "base_before_the_period"
    assert status["N-1"] not in ("base_before_the_period", "no_threshold")


# ---------------------------------------------------------------- ledger


def naive_days(world, result):
    """The daily table again, trade by trade and day by day, with a share count and real prices."""
    raw = world.bars[world.bars["sid"].isin([*result.trades["sid"], fake.SPY_SID])]
    book = {
        (s, d): (o, c, a)
        for s, d, o, c, a in raw[["sid", "d", "open", "close", "adj"]].itertuples(index=False)
    }
    days = [pd.Timestamp(d) for d in calendar_of(DISCOVERY).days]
    ew, out = result.market.benches["ew"], defaultdict(lambda: np.zeros(4))
    at_close = result.rule.fill == "close"
    for tr in result.trades.itertuples():
        count, value, last = float(tr.shares), 0.0, tr.entry_price
        factor = book[tr.sid, days[tr.e]][2]
        for t in range(tr.e, tr.x + 1):
            spy_open, spy_close, _ = book[fake.SPY_SID, days[t]]
            spy_before = book[fake.SPY_SID, days[t - 1]][1]
            opening, closing, new_factor = book.get((tr.sid, days[t]), (np.nan, np.nan, factor))
            count, last, factor = count * new_factor / factor, last * factor / new_factor, new_factor
            row = out[days[t]]
            final = t == tr.x
            if t == tr.e:
                paid = tr.shares * tr.entry_price
                value = paid if at_close or np.isnan(closing) else count * closing
                last = value / count
                row += [value - paid - tr.entry_total, 0, 0, 0]
                if not at_close:
                    row += [0, 0, paid * (spy_close / spy_open - 1), paid * ew.day[t]]
                continue
            row += [0, value, 0, 0]
            whole = [value * (spy_close / spy_before - 1), value * ((1 + ew.night[t]) * (1 + ew.day[t]) - 1)]
            night = [value * (spy_open / spy_before - 1), value * ew.night[t]]
            if final and tr.exit_kind in ("planned", "late"):
                money = count * (closing if at_close else opening)
                row += [money - value - tr.exit_total, 0, *(whole if at_close else night)]
            elif final and tr.exit_kind == "period_end":
                money = count * (last if np.isnan(closing) else closing)
                row += [money - value - tr.exit_total, 0, *whole]
            elif final:
                left = 1.0 - tr.delist_loss
                assert left in (1.0, pytest.approx(0.70), pytest.approx(0.45))
                row += [count * last * left - value - tr.exit_total, 0, *night]
            else:
                last = last if np.isnan(closing) else closing
                row += [count * last - value, 0, *whole]
                value = count * last
    table = pd.DataFrame.from_dict(out, orient="index", columns=["pnl", "E", "X_spy", "X_ew"])
    table[["E", "X_spy", "X_ew"]] /= result.rule.capital
    return table.reindex(result.daily["d"]).fillna(0.0).reset_index(drop=True)


@pytest.mark.parametrize("name", RULES)
def test_daily_table_against_a_slow_second_version(busy, name):
    got = run(busy.inputs(), RULES[name])
    kinds = set(got.trades["exit_kind"])
    assert {"planned", "late", "takeover", "bankruptcy", "cause", "unknown"} <= kinds
    naive = naive_days(busy, got)
    assert np.allclose(naive["pnl"], got.daily["pnl"], atol=0.02, rtol=0)  # prices of splits are rounded
    for column in ("E", "X_spy", "X_ew"):
        assert np.allclose(naive[column], got.daily[column], atol=1e-6, rtol=0), column


@pytest.mark.parametrize("name", RULES)
def test_trades_and_days_agree_to_the_cent(busy, name):
    got = run(busy.inputs(), RULES[name])
    trades, daily = got.trades, got.daily
    assert abs(trades["net"].sum() - daily["pnl"].sum()) < 0.005
    assert np.allclose(daily["pnl"], daily["pnl_night"] + daily["pnl_day"] - daily["cost"])
    assert abs(trades["cost"].sum() - daily["cost"].sum()) < 0.005
    for bench in ("spy", "ew"):
        assert abs(trades[f"bench_{bench}"].sum() - got.rule.capital * daily[f"X_{bench}"].sum()) < 0.005
    assert np.allclose(daily["y"] * got.rule.capital, daily["pnl"])
    # every session from the first entry to the last exit is there, days without positions included
    days = calendar_of(DISCOVERY).days
    assert daily["d"].tolist() == [pd.Timestamp(d) for d in days[trades["e"].min() : trades["x"].max() + 1]]
    held = [
        ((trades["e"] <= t) & (trades["x"] > t)).sum()
        for t in range(trades["e"].min(), trades["x"].max() + 1)
    ]
    assert daily["positions"].tolist() == held
    assert max(held) <= got.rule.slots


def test_one_trade_by_hand():
    """Three days of one position in plain numbers, bought and sold at the open."""
    world = fake.make_world(fake.Plan(seed=3))
    result = run(world.inputs(), Settings(hold=2))
    tr = result.trades.iloc[0]
    d0, d1, d2 = (session(tr["entry_day"], k) for k in range(3))
    alone = world.but(
        events=world.events[
            (world.events["filed"] < "2005-01-01") | (world.events["accession"] == tr["accession"])
        ]
    )
    got = run(alone.inputs(), Settings(hold=2, cost_mult=2.0))
    assert len(got.trades) == 1 and len(got.daily) == 3
    n = tr["shares"]
    o0, c0, c1, o2 = (
        price(world, tr["sid"], *a) for a in ((d0, "open"), (d0, "close"), (d1, "close"), (d2, "open"))
    )
    s = {k: price(world, fake.SPY_SID, *a) for k, a in {
        "o0": (d0, "open"), "c0": (d0, "close"), "c1": (d1, "close"), "o2": (d2, "open"),
    }.items()}  # fmt: skip
    fees = got.trades.iloc[0]
    pnl = [n * (c0 - o0) - fees["entry_total"], n * (c1 - c0), n * (o2 - c1) - fees["exit_total"]]
    x = [n * o0 * (s["c0"] / s["o0"] - 1), n * c0 * (s["c1"] / s["c0"] - 1), n * c1 * (s["o2"] / s["c1"] - 1)]
    assert np.allclose(got.daily["pnl"], pnl)
    assert np.allclose(got.daily["X_spy"] * 128_000, x)
    assert np.allclose(got.daily["E"] * 128_000, [0, n * c0, n * c1])
    known = world.yields.to_numpy()
    at = np.searchsorted(world.yields.index.to_numpy(), pd.Timestamp(d0).to_numpy())
    assert got.daily["rf"].iloc[0] == pytest.approx(known[at - 1] / 100 / 252)  # the close before


# ---------------------------------------------------------------- the equal-weight basket


def test_basket_against_a_slow_second_version(busy):
    data, rule = busy.inputs(), Settings()
    end = endings(data.panel, data.sessions, data.delist, data.securities, True)
    members = baskets(data, rule)
    fast = equal_weight(data, end, members)
    days = [pd.Timestamp(d) for d in data.sessions.days]
    book = {
        k: v
        for k, *v in zip(
            zip(busy.bars["sid"], busy.bars["d"], strict=True),
            busy.bars["open"],
            busy.bars["close"],
            busy.bars["adj"],
            busy.bars["dv"],
            strict=True,
        )
    }
    left = {"takeover": 1.0}
    gone = {
        r.sid: (r.last_day, left.get(r.reason, 0.70 if r.exchange == "NYSE" else 0.45))
        for r in busy.delist.itertuples()
    }
    lost_inside = 0
    for start, stop in list(zip(month_ends(data), month_ends(data)[1:], strict=False))[11:20]:
        money = {}
        for sid in busy.securities.query("is_common")["sid"]:
            window = [book.get((sid, days[t])) for t in range(start - 59, start + 1)]
            today = window[-1]
            if today is None or np.isnan(today[1]) or today[1] < 5 or sum(w is not None for w in window) < 55:
                continue
            if np.median([w[3] if w else 0.0 for w in window]) >= 10e6:
                money[sid] = 1 / (today[1] * today[2])  # units that cost one dollar
        assert set(data.panel.sids[members[int(start)][0]]) == set(money)
        last = {sid: 1 / unit for sid, unit in money.items()}
        before = float(len(money))
        for t in range(start + 1, stop + 1):
            at_open = at_close = 0.0
            for sid, unit in money.items():
                if sid in gone and days[t] > gone[sid][0]:
                    lost_inside += 1
                    at_open += unit * last[sid] * gone[sid][1]
                    at_close += unit * last[sid] * gone[sid][1]
                    continue
                o, c, a, _ = book.get((sid, days[t]), (np.nan, np.nan, 1.0, 0.0))
                at_open += unit * (last[sid] if np.isnan(o) else o * a)
                last[sid] = last[sid] if np.isnan(c) else c * a
                at_close += unit * last[sid]
            assert fast.night[t] == pytest.approx(at_open / before - 1, abs=1e-6)
            assert fast.day[t] == pytest.approx(at_close / at_open - 1, abs=1e-6)
            before = at_close
    assert lost_inside > 0


def test_basket_has_all_common_stocks_not_only_those_with_filings(world):
    """Reading 13: a stock without a filing is in, a fund or an unlisted stock is out."""
    data = world.but(events=world.events[world.events["sid"] != 100]).inputs()

    def size(inputs):
        return {str(inputs.sessions.days[t]): len(sec) for t, (sec, _) in baskets(inputs, Settings()).items()}

    table = world.securities.copy()
    table.loc[table["sid"] == 100, "is_common"] = False
    table.loc[table["sid"] == 101, "exchange"] = None
    other = world.but(securities=table).inputs()
    day = "2005-06-30"
    prices = world.bars[(world.bars["d"] == day) & world.bars["sid"].isin([100, 101])]["close"]
    assert size(data)[day] - size(other)[day] == (prices >= 5).sum() > 0


def test_spy_must_be_complete(world):
    holes = drop_bars(world, fake.SPY_SID, "2005-05-02", "2005-05-02")
    with pytest.raises(DataError, match="SPY"):
        spy(holes.inputs())


# ---------------------------------------------------------------- statistics


def test_newey_west_equals_statsmodels():
    rng = np.random.default_rng(1)
    x = rng.normal(0, 0.01, 900)
    noise = np.convolve(rng.normal(0, 0.004, 930), np.ones(20) / 4, mode="valid")[:900]
    y = 0.0004 + 1.1 * x + noise * (1 + 20 * np.abs(x))
    for lag in (10, 21, 63):
        fit = sm.OLS(y, sm.add_constant(x)).fit(
            cov_type="HAC", cov_kwds={"maxlags": lag, "use_correction": False}
        )
        ours = stats.newey_west(y, x, lag)
        assert (ours.alpha, ours.beta) == pytest.approx(tuple(fit.params))
        assert (ours.se_alpha, ours.t_alpha) == pytest.approx((fit.bse[0], fit.tvalues[0]))


def test_regression_uses_excess_returns(result):
    d = result.daily
    y, x = d["y"] - d["E"] * d["rf"], d["X_ew"] - d["E"] * d["rf"]
    fit = sm.OLS(y, sm.add_constant(x)).fit(cov_type="HAC", cov_kwds={"maxlags": 21, "use_correction": False})
    got = regressions(d)["ew"]
    assert got["t_lag21"] == pytest.approx(fit.tvalues.iloc[0])
    assert got["alpha_per_session"] == pytest.approx(fit.params.iloc[0])
    assert describe(result, draws=0)["sharpe"] == pytest.approx(y.mean() / y.std() * 252**0.5)


def test_plain_statistics_by_hand():
    days = np.array(["2005-01-03", "2005-01-31", "2005-02-01", "2005-03-01"], "datetime64[D]")
    pnl = np.array([100.0, -40.0, -30.0, 30.0])
    assert stats.monthly_profit_factor(days, pnl) == pytest.approx((60 + 30) / 30)
    assert np.isnan(stats.monthly_profit_factor(days, np.abs(pnl)))
    assert stats.drawdown(np.array([-50.0, 100.0, -80.0]), 1000.0) == pytest.approx(80 / 1050)
    assert stats.drawdown(np.array([-100.0, 50.0]), 1000.0) == pytest.approx(0.1)  # the start is a peak
    values = np.array([0.01, 0.03, -0.02, 0.08])
    month = np.array(["2005-01-03", "2005-01-10", "2005-02-01", "2005-02-28"], "datetime64[D]")
    got = stats.mean_by_month(values, month)
    mean = 0.025
    e = values - mean
    group = np.array([e[0] + e[1], e[2] + e[3]])
    assert group.tolist() == pytest.approx([-0.01, 0.01])
    se = ((group**2).sum() * 2 / (2 - 1)) ** 0.5 / 4  # G/(G-1) with G = 2 (reading 38)
    assert got["mean"] == pytest.approx(mean)
    assert got["se"] == pytest.approx(se)
    assert got["se"] == pytest.approx(0.005)
    assert got["t"] == pytest.approx(mean / se)
    half = student_t.ppf(0.975, 1) * se  # Student t with G - 1 = 1 degree of freedom
    assert got["low95"] == pytest.approx(mean - half)
    assert got["high95"] == pytest.approx(mean + half)
    assert got["low95"] != pytest.approx(mean - 1.96 * se)
    one = stats.mean_by_month(np.array([0.01, 0.03]), np.array(["2005-01-03", "2005-01-10"], "datetime64[D]"))
    assert one["mean"] == pytest.approx(0.02)
    assert all(np.isnan(one[k]) for k in ("se", "t", "low95", "high95"))  # G < 2


def test_bootstrap_against_a_slow_second_version():
    rng = np.random.default_rng(2)
    n, draws = 200, 60  # 3 whole blocks and 11 rows
    x = rng.normal(0, 0.01, n)
    y = 0.0002 + x + rng.normal(0, 0.003, n)
    entries = rng.integers(0, 3, n).astype(float)
    gains = entries * rng.normal(0.01, 0.02, n)
    got = stats.bootstrap(y, {"m": x}, gains, entries, draws)
    starts = np.random.default_rng(stats.SEED).integers(0, n, size=(draws, 4))
    alphas, means = [], []
    for row in starts:
        at = np.concatenate([(s + np.arange(63)) % n for s in row])[:n]
        alphas.append(np.polyfit(x[at], y[at], 1)[1])
        means.append(gains[at].sum() / entries[at].sum())
    assert got["m"] == pytest.approx(np.quantile(alphas, [0.025, 0.975]).tolist())
    assert got["net_per_trade"] == pytest.approx(np.quantile(means, [0.025, 0.975]).tolist())


def test_gates():
    alpha = {
        "spy": {"t_lag21": 2.0, "alpha_per_session": 1.0},
        "ew": {"t_lag21": 2.0, "alpha_per_session": 1.0},
    }
    good = {"net_profit_usd": 1.0, "alpha": alpha, "sharpe": 0.6}
    assert gates("discovery", good, {})["verdict"] == "PASS"
    assert gates("discovery", good | {"net_profit_usd": 0.0}, {})["verdict"] == "FAIL"
    low = alpha | {"ew": {"t_lag21": 1.999, "alpha_per_session": 1.0}}
    assert gates("discovery", good | {"alpha": low}, {})["verdict"] == "FAIL"
    assert gates("discovery", {"net_profit_usd": 0.0, "alpha": {}, "sharpe": np.nan}, {})["verdict"] == "FAIL"
    bad = {"alpha": {"ew": {"alpha_per_session": -1.0}}}
    four = {str(i): good for i in range(4)}
    assert gates("validation", good, four | {"3": bad})["verdict"] == "PASS"
    assert gates("validation", good, four | {"3": bad, "2": bad})["verdict"] == "FAIL"
    assert gates("validation", good, {})["verdict"] == "FAIL"
    assert gates("validation", good | {"sharpe": 0.59}, four)["verdict"] == "FAIL"


# ---------------------------------------------------------------- settings


def test_neighbours_are_only_settings():
    main_rule, others = Settings(), neighbours(Settings())
    changed = {
        name: {f.name for f in fields(rule) if getattr(rule, f.name) != getattr(main_rule, f.name)}
        for name, rule in others.items()
    }
    assert changed == {
        "N1_hold10": {"hold"},
        "N2_hold40": {"hold", "slots"},
        "N3_top_fifth": {"percentile", "slots"},
        "N4_close_to_close": {"fill"},
    }
    assert [others[k].capital for k in others] == [128_000, 256_000, 256_000, 128_000]
    for wrong in ({"fill": "vwap"}, {"plan": "free"}, {"hold": 0}, {"percentile": 1.0}, {"cost_mult": -1.0}):
        with pytest.raises(ValueError, match="must|unknown"):
            replace(main_rule, **wrong)


def test_settings_reach_the_trades(world):
    data = world.inputs()
    base = run(data, Settings()).trades.set_index("accession")
    for name, rule in RULES.items():
        got = run(data, rule).trades.set_index("accession")
        plain_exit = got[got["exit_kind"] == "planned"]
        assert (plain_exit["x"] - plain_exit["e"] == rule.hold).all()
        both = got.index.intersection(base.index)
        assert len(both) > 100
        assert (got.loc[both, "e"] - base.loc[both, "e"] == rule.delay).all()
        field = "close" if rule.fill == "close" else "open"
        row = got.iloc[5]
        assert row["entry_price"] == pytest.approx(price(world, row["sid"], row["entry_day"], field))
        assert row["exit_price"] == pytest.approx(price(world, row["sid"], row["exit_day"], field))
        assert name == "N3_top_fifth" or len(got) <= len(base) + 5
    assert len(run(data, RULES["N3_top_fifth"]).trades) > 1.6 * len(base)


# ---------------------------------------------------------------- planted edge, zero edge


@pytest.mark.parametrize("name", ["H1", "N1_hold10", "N3_top_fifth", "N4_close_to_close"])
def test_planted_drift_is_measured_exactly(name):
    """Almost no noise: the gain over SPY is the planted 4%, to a twentieth of one day's part."""
    rule = replace(RULES[name], cost_mult=0.0)
    quiet = fake.make_world(fake.Plan(seed=21, drift=0.04, own_day=0.0002, market_day=0.004))
    got = run(quiet.inputs(), rule)
    chosen = got.signals.set_index("accession").loc[got.trades["accession"], "status"]
    planted = quiet.events["accession"][quiet.planted]
    assert (chosen == "traded").all()
    assert got.trades["accession"].isin(planted).all()
    gain = (got.trades["gross"] - got.trades["bench_spy"]) / got.trades["paid"]
    expected = {
        "H1": 0.04,
        "N1_hold10": 1.04**0.5 - 1,
        "N3_top_fifth": 0.04,
        "N4_close_to_close": 1.04 ** (39 / 40) - 1,
    }
    assert gain.mean() == pytest.approx(expected[name], abs=0.0005)


def test_planted_drift_passes_the_whole_chain_after_costs():
    noisy = fake.make_world(fake.Plan(seed=22, drift=0.05))
    result = run(noisy.inputs(), Settings())
    figures = describe(result, draws=2000)
    assert gates("discovery", figures, {})["verdict"] == "PASS"
    gain = figures["gain_over_benchmark_per_trade_on_1280"]["spy"]
    cost = result.trades["cost"].mean() / 1280
    assert abs(gain["mean"] + cost - 0.05) < 3 * gain["se"]
    low, high = figures["bootstrap_95"]["net_gain_per_trade_on_1280"]
    assert 0 < low < figures["net_gain_per_trade_on_1280"]["mean"] < high


def test_two_hundred_worlds_without_an_edge(capsys, record_property):
    """No drift, no costs: alpha is zero on average and rarely above t = 2."""
    t = {"spy": [], "ew": []}
    for seed in range(200):
        dull = fake.make_world(
            fake.Plan(seed=1000 + seed, stocks=215, limit="2006-03-31", eps_up=1.0, own_day=0.015)
        )
        table = regressions(run(dull.inputs(), FREE).daily)
        for name in t:
            t[name].append(table[name]["t_lag21"])
    for name, values in t.items():
        values = np.array(values)
        share, mean, spread = float((values > 2).mean()), float(values.mean()), float(values.std(ddof=1))
        record_property(f"share_t_above_2_{name}", share)
        with capsys.disabled():
            print(
                f"\n200 zero-drift worlds, {name}: t > 2 in {share:.1%}, t < -2 in {(values < -2).mean():.1%}"
            )
            print(f"  mean t {mean:+.2f}, sd {spread:.2f}")
        assert np.isfinite(values).all()
        assert share <= 0.10
        assert abs(mean) < 0.30
        assert 0.8 < spread < 1.4


def test_unknown_endings_line(busy):
    rule = Settings()
    main_run = run(busy.inputs(), rule)
    other = without_unknown_loss(busy.inputs(), main_run)
    unknown = main_run.trades[main_run.trades["exit_kind"] == "unknown"]
    assert len(unknown) > 0
    assert other["net_profit_usd"] > main_run.trades["net"].sum()
    assert set(other["alpha"]) == {"spy", "ew"}


# ---------------------------------------------------------------- locks, files, command line


@pytest.fixture(scope="module")
def frozen(tmp_path_factory):
    """A made-up frozen folder for 2004-2014 with traps: rows of 2015 and later, and a Nasdaq-100 fund."""
    folder = tmp_path_factory.mktemp("frozen")
    world = fake.make_world(fake.Plan(seed=31, limit="2014-12-31", drift=0.03, splits=30))
    late = world.bars[world.bars["d"] == "2014-12-31"].assign(
        d=pd.Timestamp("2015-01-02"), open=9999.0, close=9999.0
    )
    fund = world.bars[world.bars["sid"] == fake.SPY_SID].assign(sid=2, symbol="QQQQ")
    hidden = fund.assign(sid=3, symbol="QQQ")  # the list of securities calls it a common stock named XYZ
    bars = pd.concat(
        [world.bars.assign(symbol=world.bars["symbol"].astype(str)), late, fund, hidden], ignore_index=True
    )
    extra = world.events.tail(3).assign(
        accession=["L-1", "L-2", "L-3"], event_id=[10**6, 10**6 + 1, 10**6 + 2],
        filed=pd.Timestamp("2015-01-05"), accepted=pd.Timestamp("2015-01-05 13:00"),
        report=pd.Timestamp("2015-01-05"),
    )  # fmt: skip
    yields = pd.concat([world.yields, pd.Series([99.0], index=[pd.Timestamp("2015-01-02")])])
    fund_row = pd.DataFrame(
        [{"sid": 2, "cik": 1, "symbol": "QQQQ", "category": "fund", "exchange": "NASDAQ", "is_common": True}]
    )
    traps = world.but(
        bars=bars,
        events=pd.concat([world.events, extra], ignore_index=True),
        eps=pd.concat(
            [world.eps, world.eps.tail(3).assign(accession=["L-1", "L-2", "L-3"])], ignore_index=True
        ),
        delist=fake.delist_table([(105, "2015-01-02", "bankruptcy", "NYSE")]),
        securities=pd.concat(
            [world.securities, fund_row, fund_row.assign(sid=3, symbol="XYZ")], ignore_index=True
        ),
        yields=yields,
    )
    fake.write_frozen(traps, folder)
    # the rows of 2015-01-02 also sit in the file of 2014, and the file of 2015 cannot be read at all
    path = folder / adapter.BARS_FILE.format(year=2014)
    inside = late.assign(
        d=late["d"].dt.date, symbol=late["symbol"].astype(str), hi=1.0, lo=1.0, vol=1.0, n=1, flags=0
    )
    pd.concat([pd.read_parquet(path), inside.rename(columns=adapter.BARS)]).to_parquet(path, index=False)
    (folder / adapter.BARS_FILE.format(year=2015)).write_bytes(b"this file must never be opened")
    fake.write_sums(folder)
    return folder, world


def test_discovery_cannot_see_a_row_after_2014(frozen):
    folder, world = frozen
    data = load(folder, "discovery")
    panel = data.panel
    assert data.sessions.days[panel.length - 1] == np.datetime64("2014-12-31")
    assert data.sessions.days[panel.session.max()] == np.datetime64("2014-12-31")
    assert panel.close.max() < 9999 * 10_000
    assert data.events["filed"].max() <= pd.Timestamp("2014-12-31")
    assert len(data.events) == len(world.events)
    assert set(data.eps["accession"]) == set(world.events["accession"])
    assert data.delist.empty
    assert data.rf.max() < 0.05 / 252
    assert not {2, 3} & set(panel.sids)  # QQQQ and QQQ
    assert set(world.bars["sid"]) == set(panel.sids)


def test_files_and_memory_give_the_same_run(frozen):
    folder, world = frozen
    one, two = run(load(folder, "discovery"), Settings()), run(world.inputs(), Settings())
    same = ["accession", "sid", "e", "x", "shares", "ear", "threshold", "net", "bench_spy", "bench_ew"]
    pd.testing.assert_frame_equal(one.trades[same], two.trades[same], check_dtype=False)
    pd.testing.assert_frame_equal(one.daily, two.daily)
    assert len(one.trades) > 500


def test_command_line(frozen, tmp_path, capsys):
    folder, world = frozen
    out = tmp_path / "out"
    script = REPO / "research" / "experiments" / "pead" / "run.py"
    command = [
        sys.executable,
        str(script),
        "discovery",
        "--data",
        str(folder),
        "--out",
        str(out),
    ]
    done = subprocess.run(command, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    trades, daily = pd.read_parquet(out / "trades.parquet"), pd.read_parquet(out / "daily.parquet")
    filings = pd.read_parquet(out / "filings.parquet")
    assert (
        sum(summary["main"]["status_counts"].values())
        == summary["main"]["filings"]
        == len(world.events)
        == len(filings)
    )
    assert summary["main"]["status_counts"]["traded"] == summary["main"]["trades"] == len(trades)
    assert summary["main"]["events_in_pool"] == filings["in_pool"].sum() < len(filings)
    assert abs(trades["net"].sum() - daily["pnl"].sum()) < 0.005
    assert summary["main"]["net_profit_usd"] == pytest.approx(daily["pnl"].sum())
    rows = summary["gates"]["rows"]
    assert set(rows) == {"net_profit_usd", "alpha_t_spy", "alpha_t_ew"}
    assert summary["gates"]["verdict"] == ("PASS" if all(r["pass"] for r in rows.values()) else "FAIL")
    assert not any("2015" in name for name in summary["input"])
    assert trades["exit_day"].max() <= pd.Timestamp("2014-12-31")
    with pytest.raises(SystemExit):
        main(["discovery", "--out", str(out)])  # the data folder has no default
    capsys.readouterr()


def test_holdout_and_validation_are_shut(frozen, tmp_path, capsys):
    folder, _ = frozen
    base = ["--data", str(folder), "--out", str(tmp_path / "x")]
    assert main(["holdout", *base]) == 2
    assert main(["holdout", *base, "--unlock", str(tmp_path / "any")]) == 2
    assert main(["validation", *base]) == 2
    assert "REFUSED" in capsys.readouterr().err
    assert not (tmp_path / "x").exists()
    with pytest.raises(LockedError):
        load(folder, "holdout")
    with pytest.raises(LockedError):
        load(folder, "validation")


@pytest.fixture
def unlock(tmp_path):
    """The file the lead would write, with the present commit of this branch."""
    head = subprocess.run(
        ["git", "-C", str(REPO), "rev-parse", "HEAD"], capture_output=True, text=True, check=True
    )
    file = tmp_path / "unlock.json"
    content = {"discovery_verdict_commit": head.stdout.strip(), "discovery_verdict": "PASS"}
    file.write_text(json.dumps(content), encoding="utf-8")
    return file


def test_validation_run(unlock, tmp_path, capsys):
    """2014-2020 with an unlock file: the gates of Validation with the four neighbours."""
    world = fake.make_world(fake.Plan(seed=41, limit="2020-12-31", period=VALIDATION, drift=0.04))
    fake.write_frozen(world, tmp_path / "data")
    out = tmp_path / "out"
    command = ["validation", "--data", str(tmp_path / "data"), "--out", str(out)]
    assert main([*command, "--unlock", str(unlock)]) == 0
    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert summary["gates"]["verdict"] == "PASS"
    rows = summary["gates"]["rows"]
    assert rows["neighbours_with_positive_alpha_ew"]["value"] == 4 and set(rows) >= {"sharpe", "alpha_t_ew"}
    assert set(summary["neighbours"]) == set(neighbours(Settings()))
    trades = pd.read_parquet(out / "trades.parquet")
    assert trades["entry_day"].min() < pd.Timestamp("2015-04-01")  # the threshold of 2014Q4 serves 2015Q1
    days = calendar_of(VALIDATION).days
    assert (days[trades["b"]] >= np.datetime64("2015-01-02")).all()
    assert trades["exit_day"].max() <= pd.Timestamp("2020-12-31")
    capsys.readouterr()


def test_no_trade_at_all(world, tmp_path, capsys):
    """Nothing passes: the program still writes its files, and every gate fails."""
    figures = describe(run(world.but(eps=world.eps.assign(eps=-9.0)).inputs(), Settings()))
    assert figures["trades"] == 0 and gates("discovery", figures, {})["verdict"] == "FAIL"
    long = fake.make_world(fake.Plan(seed=42, limit="2014-12-31", stocks=20))  # never 200 events
    fake.write_frozen(long, tmp_path / "data")
    out = tmp_path / "out"
    assert main(["discovery", "--data", str(tmp_path / "data"), "--out", str(out)]) == 0
    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert summary["gates"]["verdict"] == "FAIL"
    assert summary["main"]["status_counts"].keys() <= {
        "no_threshold",
        "base_before_the_period",
        "price_below_5",
    }
    capsys.readouterr()


@pytest.mark.parametrize(
    ("table", "column", "value", "message"),
    [
        ("events", "category", "Stock, common", "category"),
        ("events", "exchange", "XNYS", "exchange"),
        ("events", "form", "8K", "form"),
        ("eps", "method", "tab", "earnings method"),
        ("events", "accession", "A-1", "accession"),
        ("events", "filed", pd.NaT, "filing date"),
        ("events", "dropped", "cheap", "unknown drop reason"),
        ("events", "dropped", "no_sid", "empty drop reason"),
        ("eps", "status", "unreadable", "readable"),
        ("eps", "status", "read", "readable"),
    ],
)
def test_unknown_words_stop_the_program(tmp_path, table, column, value, message):
    """A name that adapter.py does not know must not end as a quiet FAIL."""
    long = fake.make_world(fake.Plan(seed=43, limit="2014-12-31", stocks=5))
    old = getattr(long, table)
    changed = long.but(**{table: old.assign(**{column: pd.Series([value] * len(old))})})
    fake.write_frozen(changed, tmp_path)
    with pytest.raises(DataError, match=message):
        load(tmp_path, "discovery")


def test_only_common_stock_can_be_in_the_basket(tmp_path):
    """Reading 23: a partnership may call itself common stock in the list."""
    world = fake.make_world(fake.Plan(seed=43, limit="2014-12-31", stocks=5))
    words = ["fund", "common", "partnership", "canadian", "adr", "Common"]
    fake.write_frozen(world.but(securities=world.securities.assign(category=words, is_common=True)), tmp_path)
    data = load(tmp_path, "discovery")
    kept = data.securities.set_index("sid")["is_common"]
    assert kept[kept].index.tolist() == [100, 104]


def test_changed_or_unlisted_files_stop_the_program(tmp_path, capsys):
    """The run uses the frozen files or none."""
    world, data = fake.make_world(fake.Plan(seed=43, limit="2014-12-31", stocks=5)), tmp_path / "data"
    fake.write_frozen(world, data)
    command = ["discovery", "--data", str(data), "--out", str(tmp_path / "out")]
    sums = data / adapter.CHECKSUMS_FILE
    good = sums.read_text(encoding="utf-8")
    spread = data / adapter.SPREAD_FILE
    for text in ("", good.replace(adapter.EPS_FILE, "other.parquet"), good.replace("a", "b")):
        sums.write_text(text, encoding="utf-8")
        assert main(command) == 3
    assert "checksums.txt" in capsys.readouterr().err
    sums.unlink()
    assert main(command) == 3
    assert "is the data frozen?" in capsys.readouterr().err
    sums.write_text(good, encoding="utf-8")
    (data / adapter.IRX_FILE).rename(tmp_path / "away")
    assert main(command) == 3
    assert "files missing" in capsys.readouterr().err
    (tmp_path / "away").rename(data / adapter.IRX_FILE)
    spread.write_text(spread.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    assert main(command) == 3
    assert "spread.csv" in capsys.readouterr().err
    assert not (tmp_path / "out").exists()
    # "file, sum" in a table of marks is read as well
    lines = [line.split() for line in good.splitlines()]
    for text in ("| `{1}` | {0} |", "{1},{0}", "{0} *frozen/{1}"):
        sums.write_text("\n".join(text.format(*line) for line in lines), encoding="utf-8")
        assert main(command) == 3
        assert "listed there: spread.csv\n" in capsys.readouterr().err  # the one file that did change


def test_names_are_those_of_the_shared_format():
    """The made-up files are written with adapter.py, so only this test can see a wrong name in it."""
    text = (REPO / "research" / "datasets" / "FROZEN_FORMAT.md").read_text(encoding="utf-8")
    rows = [line.split("|") for line in text.splitlines() if line.startswith("| `")]
    told = {
        name: set(re.findall(r"`([^`]+)`", row[3]))
        for row in rows
        for name in re.findall(r"`([^`]+)`", row[1])
    }
    for file, names in (
        (adapter.BARS_FILE.replace("{year}", "YYYY"), adapter.BARS),
        (adapter.EVENTS_FILE, adapter.EVENTS),
        (adapter.SECURITIES_FILE, adapter.SECURITIES),
        (adapter.DELIST_FILE, adapter.DELIST),
        (adapter.EPS_FILE, adapter.EPS),
        (adapter.SPREAD_FILE, adapter.SPREAD),
        (adapter.COMPANIES_FILE, adapter.COMPANIES),
        (adapter.FACTORS_FILE, adapter.FACTORS),
    ):
        assert set(names.values()) <= told[file], file
    assert {adapter.IRX_FILE, adapter.SPY_FILE, adapter.CHECKSUMS_FILE} <= set(told)
    assert (adapter.BARS["open"], adapter.BARS["close"]) == ("open_ok", "close_ok")
    words = {
        line.split("`")[1]: {w.lower() for w in re.findall(r"`([^`]+)`", line.split(":", 1)[1])}
        for line in text.replace("\n  ", " ").splitlines()
        if line.startswith("- `")
    }
    assert set(adapter.EXCHANGES) >= {"nyse", "amex", "nasdaq"} == words["exchange"]
    assert adapter.COMMON <= words["category"] and adapter.COMMON == {"common"}
    assert words["drop_reason"] == adapter.DROPPED
    assert set(adapter.EPS_STATUS) == {"ok", "unreadable"} <= words["status"]


def test_missing_column_is_named(tmp_path):
    long = fake.make_world(fake.Plan(seed=43, limit="2014-12-31", stocks=5))
    fake.write_frozen(long, tmp_path)
    path = tmp_path / adapter.DELIST_FILE
    pd.read_parquet(path).rename(columns={"last_day": "other"}).to_parquet(path)
    with pytest.raises(DataError, match="last_day.*adapter"):
        load(tmp_path, "discovery")


def test_unlock_file(tmp_path):
    head = subprocess.run(
        ["git", "-C", str(REPO), "rev-parse", "HEAD"], capture_output=True, text=True, check=True
    )
    commit, file = head.stdout.strip(), tmp_path / "unlock.json"

    def write(**content):
        file.write_text(json.dumps(content), encoding="utf-8")
        return file

    assert (
        open_period("validation", write(discovery_verdict_commit=commit, discovery_verdict="PASS"))
        == VALIDATION
    )
    for wrong in (
        {"discovery_verdict_commit": commit, "discovery_verdict": "FAIL"},
        {"discovery_verdict_commit": commit[:10], "discovery_verdict": "PASS"},
        {"discovery_verdict_commit": "0" * 40, "discovery_verdict": "PASS"},
        {"discovery_verdict": "PASS"},
    ):
        with pytest.raises(LockedError):
            open_period("validation", write(**wrong))
    file.write_text("", encoding="utf-8")
    with pytest.raises(LockedError):
        open_period("validation", file)
    with pytest.raises(LockedError):
        open_period("validation", tmp_path / "missing.json")


def test_tables_with_late_rows_are_refused_in_memory_too(world):
    tables = (world.events, world.eps, world.securities, world.delist, world.yields, fake.SPREADS)
    for limit in ("2015-01-02", "2020-12-31", "2021-01-04"):
        with pytest.raises(LockedError):
            assemble(
                Period("x", DISCOVERY.load_from, DISCOVERY.first_base, np.datetime64(limit)),
                world.bars,
                *tables,
            )
    shorter = replace(world.period, limit=np.datetime64("2006-11-30"))
    with pytest.raises(LockedError):
        world.but(period=shorter).inputs()


def test_broken_tables_are_refused(world):
    twice = pd.concat([world.bars, world.bars.tail(1)], ignore_index=True)
    with pytest.raises(DataError, match="two rows"):
        world.but(bars=twice).inputs()
    with pytest.raises(DataError, match="session"):
        world.but(
            bars=world.bars.assign(
                d=world.bars["d"].replace(pd.Timestamp("2005-05-02"), pd.Timestamp("2005-05-01"))
            )
        ).inputs()
    with pytest.raises(DataError, match="above zero"):
        change_bars(world, 100, "2005-05-02", "2005-05-02", close=-1.0).inputs()
    with pytest.raises(DataError, match="adj"):
        change_bars(world, 100, "2005-05-02", "2005-05-02", adj=0.0).inputs()


def test_order_of_rows_does_not_matter(busy):
    mixed = busy.but(
        bars=busy.bars.sample(frac=1, random_state=1),
        events=busy.events.sample(frac=1, random_state=2),
        eps=busy.eps.sample(frac=1, random_state=3),
        delist=busy.delist.sample(frac=1, random_state=4),
        securities=busy.securities.sample(frac=1, random_state=5),
    )
    one, two = run(busy.inputs(), Settings(slots=5)), run(mixed.inputs(), Settings(slots=5))
    pd.testing.assert_frame_equal(one.trades, two.trades)
    pd.testing.assert_frame_equal(one.daily, two.daily)
