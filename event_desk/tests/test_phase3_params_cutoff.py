"""Phase 3: new-position cutoff calendar helper and BUY parameter validation (fail closed)."""

import datetime as dt
from zoneinfo import ZoneInfo

import pytest

from event_desk import calendar as cal
from event_desk import llm

NY = ZoneInfo("America/New_York")


def _ny(y, m, d, hh, mm, ss=0):
    return dt.datetime(y, m, d, hh, mm, ss, tzinfo=NY).astimezone(dt.timezone.utc)


@pytest.mark.parametrize(
    "args,expected",
    [
        ((2026, 12, 15, 15, 29, 59), False),
        ((2026, 12, 15, 15, 30, 0), True),
        ((2026, 12, 15, 15, 59, 59), True),
        ((2026, 12, 15, 16, 0, 0), False),
        ((2026, 12, 24, 12, 29, 59), False),
        ((2026, 12, 24, 12, 30, 0), True),
        ((2026, 12, 24, 13, 0, 0), False),
        ((2026, 11, 27, 12, 29, 59), False),
        ((2026, 11, 27, 12, 30, 0), True),
        ((2026, 11, 27, 13, 0, 0), False),
    ],
)
def test_cutoff_boundaries(args, expected):
    r = cal.new_position_cutoff(_ny(*args), 30)
    assert r.in_cutoff is expected
    assert r.close_utc is not None


def test_cutoff_weekend_and_holiday_are_not_sessions():
    for day in ((2026, 12, 19, 15, 45), (2026, 12, 25, 15, 45)):  # Saturday, Christmas
        r = cal.new_position_cutoff(_ny(*day), 30)
        assert r.in_cutoff is False and r.close_utc is None


def test_cutoff_out_of_range_year_fails_closed():
    r = cal.new_position_cutoff(dt.datetime(2300, 1, 5, 20, 0, tzinfo=dt.timezone.utc), 30)
    assert r.in_cutoff is True and r.reason == "calendar unavailable"


def test_cutoff_zero_minutes_never_in_cutoff():
    assert cal.new_position_cutoff(_ny(2026, 12, 15, 15, 59, 59), 0).in_cutoff is False


@pytest.mark.parametrize("bad", [-1, float("nan"), float("inf"), "30", None])
def test_cutoff_bad_minutes_raise(bad):
    with pytest.raises(ValueError):
        cal.new_position_cutoff(_ny(2026, 12, 15, 15, 45), bad)


def _buy(**over):
    d = {"symbol": "AAA", "action": "BUY", "size_pct": 2, "holding_days": 2, "stop_pct": 5, "conviction": 0.6}
    d.update(over)
    return d


def _run(*decisions):
    return llm.validate({"decisions": list(decisions)}, {"AAA", "BBB"}, {"AAA"}, 10)


def test_good_buy_passes():
    clean, errs = _run(_buy())
    assert [x["symbol"] for x in clean["decisions"]] == ["AAA"] and not errs


@pytest.mark.parametrize("field", ["size_pct", "holding_days", "stop_pct"])
@pytest.mark.parametrize("bad", ["MISSING", None, 0, -1, "abc", float("nan"), float("inf")])
def test_buy_with_bad_param_is_dropped(field, bad):
    d = _buy()
    if bad == "MISSING":
        del d[field]
    else:
        d[field] = bad
    clean, errs = _run(d)
    assert clean["decisions"] == []
    assert any("decision 0 (AAA)" in e for e in errs)


def test_buy_missing_params_reason_names_the_field():
    d = _buy()
    del d["stop_pct"]
    _, errs = _run(d)
    assert any("stop_pct" in e for e in errs)


def test_sell_and_hold_with_zeros_still_pass():
    sell = {"symbol": "AAA", "action": "SELL", "size_pct": 0, "holding_days": 0, "stop_pct": 0}
    hold = {"symbol": "BBB", "action": "HOLD"}
    clean, _ = _run(sell, hold)
    assert {x["action"] for x in clean["decisions"]} == {"SELL", "HOLD"}


def test_buy_size_via_target_exposure_counts():
    d = _buy()
    del d["size_pct"]
    d["target_exposure_pct"] = 3
    clean, _ = _run(d)
    assert clean["decisions"] and clean["decisions"][0]["size_pct"] == 3.0
