"""US 23/5 trading: daily-bar `t` change from trade date 2026-12-07 (PATTERNS_SPEC.md 16.3).

Data layer only. Before 2026-12-07 the readiness rule is unchanged (New York date of `t` == requested day).
From 2026-12-07 a sentinel `t` must exactly equal one of the candidate instants for that trade date;
anything else fails closed. Offline, synthetic timestamps only (no prices).
"""

from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

import pytest

from patterns_core import grouped

NY = ZoneInfo("America/New_York")
UTC = dt.UTC


def ms(moment: dt.datetime) -> int:
    return int(moment.timestamp()) * 1000


def ny(y, mo, d, h=0, mi=0) -> int:
    return ms(dt.datetime(y, mo, d, h, mi, tzinfo=NY))


def body_with_sentinel_t(t: int) -> dict:
    rows = [{"T": f"F{i:04d}", "t": t} for i in range(5000)]
    rows += [{"T": s, "t": t} for s in grouped.SENTINELS]
    return {"status": "OK", "results": rows}


# --- unchanged rule before the cut-over ---------------------------------------------------------------


def test_old_rule_midnight_ny_passes_before_cutover():
    assert grouped.sentinel_t_ok(ny(2026, 12, 4), dt.date(2026, 12, 4))


def test_old_rule_any_time_on_the_ny_date_passes_before_cutover():
    assert grouped.sentinel_t_ok(ny(2026, 12, 4, 16), dt.date(2026, 12, 4))


def test_new_style_timestamp_is_not_accepted_before_cutover():
    # 21:00 ET on 12-03 belongs to New York date 12-03, not 12-04
    assert not grouped.sentinel_t_ok(ny(2026, 12, 3, 21), dt.date(2026, 12, 4))


# --- candidates from 2026-12-07 ------------------------------------------------------------------------

MON = dt.date(2026, 12, 7)  # first 23/5 trade date; it starts Sunday 2026-12-06 21:00 ET

CANDIDATES_MON = {
    "start_prev_21_et": ny(2026, 12, 6, 21),
    "midnight_ny": ny(2026, 12, 7),
    "midnight_utc": ms(dt.datetime(2026, 12, 7, tzinfo=UTC)),
    "overnight_end_04_et": ny(2026, 12, 7, 4),
    "open_0930_et": ny(2026, 12, 7, 9, 30),
    "close_16_et": ny(2026, 12, 7, 16),
}


@pytest.mark.parametrize("name", sorted(CANDIDATES_MON))
def test_each_candidate_passes_on_first_23_5_day(name):
    assert grouped.sentinel_t_ok(CANDIDATES_MON[name], MON)


def test_candidate_passes_as_string_and_decimal_text():
    t = CANDIDATES_MON["start_prev_21_et"]
    assert grouped.sentinel_t_ok(str(t), MON)
    assert grouped.sentinel_t_ok(f"{t}.0", MON)


@pytest.mark.parametrize(
    "t",
    [
        ny(2026, 12, 4),  # stale previous trade date (Friday), old convention
        ny(2026, 12, 4, 20),  # Friday end of trade date
        ny(2026, 12, 7, 20),  # end of trade date is not a candidate (DST collision with UTC midnight)
        ny(2026, 12, 3, 21),  # Friday start of trade date
        ny(2026, 12, 7, 12),  # an arbitrary time on the right day
        ny(2026, 12, 7) + 1,  # off by one millisecond
        ms(dt.datetime(2026, 12, 7, 12, tzinfo=UTC)),
        ny(2026, 12, 8),  # next day
    ],
)
def test_other_timestamps_fail_closed(t):
    assert not grouped.sentinel_t_ok(t, MON)


@pytest.mark.parametrize("bad", [None, "", "abc", "1.5e", object()])
def test_unparseable_timestamp_fails(bad):
    assert not grouped.sentinel_t_ok(bad, MON)
    assert not grouped.sentinel_t_ok(bad, dt.date(2026, 12, 4))


def test_no_candidate_of_a_day_equals_a_candidate_of_the_previous_day():
    d = MON
    for _ in range(400):  # well over a year of consecutive calendar days, both DST changes included
        prev = d - dt.timedelta(days=1)
        assert not (grouped.new_t_candidates(d) & grouped.new_t_candidates(prev)), d
        d += dt.timedelta(days=1)


@pytest.mark.parametrize(
    ("day", "start"),
    [
        (dt.date(2027, 3, 15), ny(2027, 3, 14, 21)),  # Monday after the spring DST change (2027-03-14)
        (dt.date(2027, 11, 8), ny(2027, 11, 7, 21)),  # Monday after the autumn DST change (2027-11-07)
        (dt.date(2027, 3, 14 + 1), ny(2027, 3, 15)),
    ],
)
def test_dst_weeks(day, start):
    assert grouped.sentinel_t_ok(start, day)


def test_dst_start_instant_is_21_new_york_local_time():
    # 2027-03-14 21:00 EDT = 2027-03-15 01:00 UTC (not 02:00, which would be EST arithmetic)
    assert ny(2027, 3, 14, 21) == ms(dt.datetime(2027, 3, 15, 1, tzinfo=UTC))
    assert ny(2027, 3, 14, 21) in grouped.new_t_candidates(dt.date(2027, 3, 15))


# --- readiness wiring ----------------------------------------------------------------------------------


def test_readiness_accepts_new_style_sentinels_on_23_5_day():
    body = body_with_sentinel_t(CANDIDATES_MON["start_prev_21_et"])
    assert grouped.readiness(200, body, MON, kept=5003, previous_kept=None) == []


def test_readiness_rejects_stale_sentinels_on_23_5_day_by_number_only():
    body = body_with_sentinel_t(ny(2026, 12, 4))
    failures = grouped.readiness(200, body, MON, kept=5003, previous_kept=None)
    assert failures == ["sentinel_1_wrong_date", "sentinel_2_wrong_date", "sentinel_3_wrong_date"]
    assert not any(s in " ".join(failures) for s in grouped.SENTINELS)


def test_readiness_old_rule_still_used_before_cutover():
    body = body_with_sentinel_t(ny(2026, 12, 4))
    assert grouped.readiness(200, body, dt.date(2026, 12, 4), kept=5003, previous_kept=None) == []
