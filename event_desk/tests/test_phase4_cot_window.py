"""Phase 4 item 7: CFTC COT look-back is a 365-calendar-day window selected by report date (offline, fetch mocked)."""

from __future__ import annotations

import datetime as dt
import json
import random

from event_desk import market_intel as mi

GOLD = "088691"
SILVER = "084691"


def _row(d: dt.date | str, net: int, code: str = GOLD, oi: int = 100000) -> dict:
    ds = d if isinstance(d, str) else d.isoformat() + "T00:00:00.000"
    return {
        "report_date_as_yyyy_mm_dd": ds,
        "cftc_contract_market_code": code,
        "m_money_positions_long_all": str(100000 + net),
        "m_money_positions_short_all": "100000",
        "open_interest_all": str(oi),
    }


def _weekly(latest: dt.date, nets: list[int]) -> list[dict]:
    """nets[0] is the oldest; one row per 7 days ending on `latest`."""
    n = len(nets)
    return [_row(latest - dt.timedelta(days=7 * (n - 1 - i)), v) for i, v in enumerate(nets)]


LATEST = dt.date(2026, 12, 16)  # a Wednesday


def _old_pct(rows: list[dict]) -> float:
    """Reference copy of the pre-fix computation: newest 52 rows, share <= latest."""
    nets = [
        int(r["m_money_positions_long_all"]) - int(r["m_money_positions_short_all"])
        for r in sorted(rows, key=lambda r: r["report_date_as_yyyy_mm_dd"], reverse=True)
    ]
    w = nets[:52]
    return round(sum(1 for v in w if v <= nets[0]) / len(w) * 100.0, 1)


# 1. window boundary ----------------------------------------------------------------------------------------------------


def test_window_inclusive_at_365_excluded_at_366():
    rows = [_row(LATEST - dt.timedelta(days=k), k) for k in range(0, 368)]  # daily, k=0 is latest
    asc, _ = mi._dedupe_cot_rows(mi._parse_cot_rows(rows))
    win = mi._select_cot_window(asc)
    dates = [x["report_date"] for x in win]
    assert (LATEST - dt.timedelta(days=365)).isoformat() in dates
    assert (LATEST - dt.timedelta(days=366)).isoformat() not in dates
    assert len(win) == 366
    assert dates[-1] == LATEST.isoformat()
    out = mi._summarize_cot_metal(rows, "G")
    assert out["rows_in_window"] == 366 and out["window_days"] == 365


def test_window_empty_input():
    assert mi._select_cot_window([]) == []


# 2. dedupe / ordering / malformed ----------------------------------------------------------------------------------------


def test_duplicates_identical_and_conflicting_are_deduped_deterministically():
    base = _weekly(LATEST, [10] * 40)
    dup_same = dict(base[-1])
    dup_conflict = _row(LATEST, 999, oi=50000)  # same date, lower open interest -> loses
    for order in (base + [dup_same, dup_conflict], list(reversed(base + [dup_same, dup_conflict]))):
        out = mi._summarize_cot_metal(order, "G")
        assert out["duplicates_dropped"] == 2
        assert out["rows_in_window"] == 40
        assert out["mm_net_long"] == 10  # winner = highest open interest, independent of input order
        assert out["wow_change"] == 0 and out["wow_base_date"] == (LATEST - dt.timedelta(days=7)).isoformat()


def test_duplicate_does_not_zero_wow_or_double_count():
    nets = list(range(40))
    rows = _weekly(LATEST, nets)
    rows.append(dict(rows[-1]))
    out = mi._summarize_cot_metal(rows, "G")
    assert out["wow_change"] == 1
    assert out["duplicates_dropped"] == 1


def test_out_of_order_equals_sorted():
    rows = _weekly(LATEST, [(i * 37) % 11 for i in range(55)])
    shuffled = list(rows)
    random.Random(7).shuffle(shuffled)
    assert mi._summarize_cot_metal(shuffled, "G") == mi._summarize_cot_metal(rows, "G")


def test_malformed_dates_and_numbers_dropped_by_real_parsing():
    good = _weekly(LATEST, [5] * 30)
    bad = [
        _row("abcdefghij", 1),  # length 10, not a date
        _row("2026-13-45T00:00:00.000", 1),  # length ok, impossible date
        _row("2026-02-30", 1),
        {"report_date_as_yyyy_mm_dd": None, "m_money_positions_long_all": "1"},
        {**_row(LATEST - dt.timedelta(days=3), 1), "m_money_positions_long_all": "n/a"},
    ]
    parsed = mi._parse_cot_rows(good + bad)
    assert len(parsed) == 30
    out = mi._summarize_cot_metal(good + bad, "G")
    assert out["rows_in_window"] == 30 and out["duplicates_dropped"] == 0
    assert mi._summarize_cot_metal(bad, "G") is None


# 3. minimum sample / span ----------------------------------------------------------------------------------------------


def test_percentile_unavailable_below_26_dates_available_at_26():
    # 25 weekly dates span 168 days (<330) -> unavailable; build span-satisfying sets with a 14-day step instead.
    def biweekly(n: int) -> list[dict]:
        return [_row(LATEST - dt.timedelta(days=14 * (n - 1 - i)), i) for i in range(n)]

    r25 = mi._summarize_cot_metal(biweekly(25), "G")  # span 336 days, 25 dates
    assert r25["percentile_52w"] is None and r25["crowding_state"] == "UNAVAILABLE"
    assert r25["rows_in_window"] == 25 and r25["mm_net_long"] == 24 and r25["report_date"] == LATEST.isoformat()
    r26 = mi._summarize_cot_metal(biweekly(26), "G")  # span 350 days, 26 dates
    assert r26["percentile_52w"] == 100.0 and r26["crowding_state"] == "CROWDED_LONG"


def test_percentile_unavailable_when_span_under_330_even_with_many_rows():
    rows = [_row(LATEST - dt.timedelta(days=k), k) for k in range(0, 300)]  # 300 daily rows, span 299
    out = mi._summarize_cot_metal(rows, "G")
    assert out["rows_in_window"] == 300
    assert out["percentile_52w"] is None and out["crowding_state"] == "UNAVAILABLE"
    # span exactly 330 with 26+ rows: available
    rows = [_row(LATEST - dt.timedelta(days=k), k) for k in range(0, 331)]
    assert mi._summarize_cot_metal(rows, "G")["percentile_52w"] is not None
    rows = [_row(LATEST - dt.timedelta(days=k), k) for k in range(0, 330)]  # span 329
    assert mi._summarize_cot_metal(rows, "G")["percentile_52w"] is None


def test_single_row_has_no_percentile():
    out = mi._summarize_cot_metal([_row(LATEST, 5)], "G")
    assert out["percentile_52w"] is None and out["crowding_state"] == "UNAVAILABLE"
    assert out["wow_change"] is None and out["wow_base_date"] is None and out["rows_in_window"] == 1
    assert out["mm_net_long"] == 5


def test_classify_none_is_unavailable_and_thresholds_unchanged():
    assert mi._classify_cot_crowding(None) == "UNAVAILABLE"
    assert [mi._classify_cot_crowding(x) for x in (85.0, 70.0, 50.0, 30.0, 15.0)] == [
        "CROWDED_LONG",
        "ELEVATED_LONG",
        "NEUTRAL",
        "LIGHT_LONG",
        "WASHED_OUT",
    ]


def test_percentile_definition_ties_count_in_favour_of_latest():
    """percentile = share of window dates with net <= latest net (latest itself and ties included)."""
    # 40 weekly dates (span 273) is too short, so use 28 fortnightly dates (span 378 -> window keeps 27 of them).
    nets = [0] * 27 + [10]
    rows = [_row(LATEST - dt.timedelta(days=14 * (27 - i)), v) for i, v in enumerate(nets)]
    out = mi._summarize_cot_metal(rows, "G")
    assert out["rows_in_window"] == 27  # 14*27 = 378 > 365: oldest dropped
    assert out["percentile_52w"] == 100.0
    # latest equals many earlier values: 13 values equal the latest (+ latest itself = 14) and 13 are higher out of 27
    nets = [7] * 13 + [100] * 13 + [7]
    rows = [_row(LATEST - dt.timedelta(days=14 * (26 - i)), v) for i, v in enumerate(nets)]
    out = mi._summarize_cot_metal(rows, "G")
    assert out["rows_in_window"] == 27
    assert out["percentile_52w"] == round(14 / 27 * 100.0, 1)
    # latest strictly lowest: minimum possible value is 100/n
    nets = [50] * 26 + [1]
    rows = [_row(LATEST - dt.timedelta(days=14 * (26 - i)), v) for i, v in enumerate(nets)]
    assert mi._summarize_cot_metal(rows, "G")["percentile_52w"] == round(100 / 27, 1)


# 4. week-over-week by date ----------------------------------------------------------------------------------------------


def _wow(rows: list[dict]):
    out = mi._summarize_cot_metal(rows, "G")
    return out["wow_base_date"], out["wow_change"]


def test_wow_weekly_cadence_uses_previous_week():
    rows = [_row(dt.date(2026, 12, 8), 30), _row(dt.date(2026, 12, 1), 20), _row(dt.date(2026, 11, 24), 5)]
    assert _wow(rows) == ("2026-12-01", 10)


def test_wow_twice_weekly_uses_nearest_report_at_least_7_days_back():
    rows = [
        _row(dt.date(2026, 12, 16), 100),  # Wed
        _row(dt.date(2026, 12, 14), 80),  # Mon (adjacent row must NOT be used)
        _row(dt.date(2026, 12, 9), 60),  # Wed -> exactly 7 days before latest
        _row(dt.date(2026, 12, 7), 40),
    ]
    assert _wow(rows) == ("2026-12-09", 40)


def test_wow_mixed_cadence_transition_week():
    # weekly Tuesdays up to 12-08, then twice weekly from Mon 12-14
    rows = [_row(dt.date(2026, 11, 24), 1), _row(dt.date(2026, 12, 1), 2), _row(dt.date(2026, 12, 8), 3), _row(dt.date(2026, 12, 14), 9)]
    # latest Mon 12-14: target 12-07; Tue 12-08 is only 6 days back (not eligible) -> base 12-01 (13 days)
    assert _wow(rows) == ("2026-12-01", 7)
    rows.append(_row(dt.date(2026, 12, 16), 20))
    # latest Wed 12-16: nearest at least 7 days back is Tue 12-08 (8 days)
    assert _wow(rows) == ("2026-12-08", 17)


def test_wow_gap_and_boundary_days():
    assert _wow([_row(dt.date(2026, 12, 16), 5), _row(dt.date(2026, 11, 26), 1)]) == (None, None)  # 20 days back
    assert _wow([_row(dt.date(2026, 12, 16), 5), _row(dt.date(2026, 12, 2), 1)]) == ("2026-12-02", 4)  # exactly 14
    assert _wow([_row(dt.date(2026, 12, 16), 5), _row(dt.date(2026, 12, 1), 1)]) == (None, None)  # 15
    assert _wow([_row(dt.date(2026, 12, 16), 5), _row(dt.date(2026, 12, 10), 1)]) == (None, None)  # only 6 days back


def test_gap_mid_window_reduces_rows_but_keeps_percentile():
    rows = _weekly(LATEST, list(range(53)))
    rows = [r for r in rows if not ("2026-06-01" <= r["report_date_as_yyyy_mm_dd"][:10] <= "2026-06-25")]
    out = mi._summarize_cot_metal(rows, "G")
    assert out["rows_in_window"] == 53 - 4
    assert out["percentile_52w"] == 100.0


# 5. cadence handling ----------------------------------------------------------------------------------------------------


def test_twice_weekly_window_is_by_date_not_52_rows():
    rows = []
    d = LATEST
    i = 0
    while d >= LATEST - dt.timedelta(days=400):  # alternating Wed/Mon: gaps of 2 and 5 days
        rows.append(_row(d, 1000 + i))  # nets rise towards the past: latest is the LOWEST net
        d -= dt.timedelta(days=2 if i % 2 == 0 else 5)
        i += 1
    out = mi._summarize_cot_metal(rows, "G")
    assert out["rows_in_window"] > 52
    n = out["weeks_sampled"]
    assert 52 <= n <= 54 and out["rows_in_window"] > n
    assert out["percentile_52w"] == round(100.0 / n, 1)  # latest is the strict minimum of the weekly observations


def test_mixed_cadence_counts_every_row_once():
    weekly = [_row(dt.date(2026, 12, 8) - dt.timedelta(days=7 * k), 500 - k) for k in range(60)]
    twice = [_row(dt.date(2026, 12, 14), 600), _row(dt.date(2026, 12, 16), 610)]
    out = mi._summarize_cot_metal(weekly + twice, "G")
    floor = dt.date(2026, 12, 16) - dt.timedelta(days=365)
    expected = sum(1 for r in weekly + twice if dt.date.fromisoformat(r["report_date_as_yyyy_mm_dd"][:10]) >= floor)
    assert out["rows_in_window"] == expected
    assert out["percentile_52w"] == 100.0 and out["duplicates_dropped"] == 0


# 7. regression: clean weekly series is unchanged ---------------------------------------------------------------------


def test_weekly_52_row_series_matches_old_code():
    nets = [(i * 53) % 97 for i in range(52)]
    rows = _weekly(dt.date(2026, 12, 8), nets)
    out = mi._summarize_cot_metal(rows, "G")
    assert out["rows_in_window"] == 52  # span 357 days, all inside the 365-day window
    assert out["percentile_52w"] == _old_pct(rows)
    assert out["weeks_sampled"] == 52


def test_weekly_60_row_series_differs_only_by_the_53rd_row():
    """With more than 52 weekly rows the old code dropped the row 52 weeks back (364 days, inside the 365-day window);
    the new window keeps it, so the result can differ by at most that one observation."""
    nets = [(i * 53) % 97 for i in range(60)]
    rows = _weekly(dt.date(2026, 12, 8), nets)
    out = mi._summarize_cot_metal(rows, "G")
    assert out["rows_in_window"] == 53
    newest = list(reversed(nets))
    expected = round(sum(1 for v in newest[:53] if v <= newest[0]) / 53 * 100.0, 1)
    assert out["percentile_52w"] == expected
    assert abs(out["percentile_52w"] - _old_pct(rows)) <= 100.0 / 52 + 0.1


# 6. output keys ---------------------------------------------------------------------------------------------------------


def test_output_keys_kept_and_added():
    out = mi._summarize_cot_metal(_weekly(LATEST, list(range(55))), "G")
    old_keys = {
        "commodity": str,
        "report_date": str,
        "mm_long": int,
        "mm_short": int,
        "mm_net_long": int,
        "wow_change": int,
        "open_interest": int,
        "net_pct_oi": float,
        "percentile_52w": float,
        "weeks_sampled": int,
        "crowding_state": str,
    }
    for k, t in old_keys.items():
        assert isinstance(out[k], t), k
    assert out["window_days"] == 365 and isinstance(out["rows_in_window"], int)
    assert isinstance(out["wow_base_date"], str) and out["duplicates_dropped"] == 0


# 5 (fetch). request parameters ---------------------------------------------------------------------------------------


class _Resp:
    def __init__(self, data: bytes):
        self._b = data

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self, _n=-1):
        return self._b


def _fetch(rows: list[dict], **kw):
    urls: list[str] = []

    def opener(req, timeout=15):
        urls.append(req.full_url)
        return _Resp(json.dumps(rows).encode("utf-8"))

    return mi.fetch_cftc_cot(opener=opener, **kw), urls


def test_fetch_uses_one_query_per_commodity_with_ample_limit():
    out, urls = _fetch([])
    assert out["available"] is False
    assert len(urls) == 2
    assert sum(GOLD in u for u in urls) == 1 and sum(SILVER in u for u in urls) == 1
    for u in urls:
        assert ("%20=%20'" + (GOLD if GOLD in u else SILVER) + "'") in u  # single code per query
        limit = int(u.split("$limit=")[1].split("&")[0])
        assert limit >= 110
        assert "report_date_as_yyyy_mm_dd%20DESC" in u
    assert mi.COT_FETCH_LIMIT_PER_COMMODITY >= 110


def test_fetch_each_commodity_only_sees_its_own_rows_and_padded_percentile_flows_through():
    gold = _weekly(dt.date(2026, 12, 8), [(i * 7) % 50 for i in range(50)] + [999])
    silver = [dict(r, cftc_contract_market_code=SILVER) for r in _weekly(dt.date(2026, 12, 8), [100 - i for i in range(51)])]
    future = _row(dt.date(2026, 12, 15), 1)  # after as_of: excluded in non-replay
    out, _ = _fetch(gold + silver + [future], as_of_date=dt.date(2026, 12, 10), is_replay=False)
    assert out["gold"]["report_date"] == "2026-12-08" and out["gold"]["duplicates_dropped"] == 0
    assert out["gold"]["rows_in_window"] == 51 and out["gold"]["percentile_52w"] == 100.0
    assert out["gold"]["crowding_state"] == "CROWDED_LONG"
    assert out["silver"]["rows_in_window"] == 51 and out["silver"]["percentile_52w"] == round(1 / 51 * 100.0, 1)


def test_fetch_replay_lag_unchanged_and_future_row_excluded():
    rows = [_row("2026-12-01T00:00:00.000", 3), _row("2026-11-24T00:00:00.000", 2)]
    out, _ = _fetch(rows, as_of_date=dt.date(2026, 12, 3), is_replay=True)
    assert out["gold"]["report_date"] == "2026-11-24"
    assert out["gold"]["percentile_52w"] is None
    assert out["silver"] is None


# fix round 1 --------------------------------------------------------------------------------------------------------


def test_non_finite_and_overflow_values_dropped():
    good = _weekly(LATEST, [5] * 30)
    bad = [{**_row(LATEST - dt.timedelta(days=3 + i), 1), "m_money_positions_long_all": v} for i, v in enumerate(["inf", "-inf", "nan", "1e400"])]
    assert len(mi._parse_cot_rows(good + bad)) == 30
    out, _ = _fetch(good + bad)
    assert out["gold"]["rows_in_window"] == 30


def test_one_failing_commodity_does_not_lose_the_other():
    gold = _weekly(LATEST, [3] * 30)
    silver = [dict(r, cftc_contract_market_code=SILVER) for r in gold]

    def make(fail_code: str):
        def opener(req, timeout=15):
            if fail_code in req.full_url:
                raise OSError("boom")
            return _Resp(json.dumps(gold + silver).encode("utf-8"))

        return opener

    out = mi.fetch_cftc_cot(opener=make(SILVER))
    assert out["available"] is True and out["silver"] is None and out["gold"]["rows_in_window"] == 30
    out = mi.fetch_cftc_cot(opener=make(GOLD))
    assert out["available"] is True and out["gold"] is None and out["silver"]["rows_in_window"] == 30
    both = mi.fetch_cftc_cot(opener=lambda req, timeout=15: (_ for _ in ()).throw(OSError("x")))
    assert both["available"] is False and both["gold"] is None and both["silver"] is None


def test_bad_payload_yields_none_not_exception(monkeypatch):
    def boom(rows, label):
        raise RuntimeError("bad")

    monkeypatch.setattr(mi, "_summarize_cot_metal", boom)
    out, _ = _fetch(_weekly(LATEST, [1] * 30))
    assert out["available"] is False and out["gold"] is None and out["silver"] is None
    out, _ = _fetch([{"cftc_contract_market_code": GOLD}, "not-a-dict"])  # malformed payload members
    assert out["gold"] is None


def test_twice_weekly_tail_gives_same_percentile_as_weekly_series():
    """46 weekly Tuesdays then 6 weeks of Tue+Fri rows: one observation per ISO week, so no over-weighting of recent months."""
    start = dt.date(2026, 12, 15) - dt.timedelta(days=7 * 51)  # Tuesdays
    weekly_nets = [(i * 29) % 41 for i in range(46)] + [60 + i for i in range(6)]
    weekly_rows = [_row(start + dt.timedelta(days=7 * i), v) for i, v in enumerate(weekly_nets)]
    twice = list(weekly_rows)
    for i in range(46, 52):  # add a Friday report each week, with the same net as that week's Tuesday? no: higher, as the latest in week
        twice.append(_row(start + dt.timedelta(days=7 * i + 3), weekly_nets[i]))
    a = mi._summarize_cot_metal(weekly_rows, "G")
    b = mi._summarize_cot_metal(twice, "G")
    assert a["percentile_52w"] is not None
    assert b["percentile_52w"] == a["percentile_52w"]
    assert b["weeks_sampled"] == a["weeks_sampled"] == 52
    assert b["rows_in_window"] == 58 and a["rows_in_window"] == 52


def test_min_iso_weeks_rule_not_row_count():
    # 20 weeks of Mon+Tue rows plus one old row 340 days back: 41 rows, span ok, but only 21 ISO weeks -> unavailable
    rows = []
    for i in range(20):
        tue = dt.date(2026, 12, 15) - dt.timedelta(days=7 * i)
        rows.append(_row(tue, i))
        rows.append(_row(tue - dt.timedelta(days=1), i))
    rows.append(_row(dt.date(2026, 12, 15) - dt.timedelta(days=340), 1))
    out = mi._summarize_cot_metal(rows, "G")
    assert out["rows_in_window"] == 41 and out["weeks_sampled"] == 21
    assert out["percentile_52w"] is None and out["crowding_state"] == "UNAVAILABLE"


# small round: partial results and shared deadline -------------------------------------------------------------------


def test_partial_result_not_cached_and_carries_errors(monkeypatch):
    rows = _weekly(LATEST, [3] * 30)
    calls: list[str] = []
    fail = {"silver": True}

    def fake(req, timeout=15):
        calls.append(req.full_url)
        if SILVER in req.full_url and fail["silver"]:
            raise OSError("boom")
        return _Resp(json.dumps(rows + [dict(r, cftc_contract_market_code=SILVER) for r in rows]).encode("utf-8"))

    monkeypatch.setattr(mi.urllib.request, "urlopen", fake)
    monkeypatch.setattr(mi, "_COT_CACHE", {})
    out = mi.fetch_cftc_cot(opener=fake)
    assert out["available"] is True and out["silver"] is None
    assert out["errors"] == {"gold": None, "silver": "OSError"}
    mi.fetch_cftc_cot(opener=fake)
    assert len(calls) == 4  # second call fetched again (no cache for a partial result)
    fail["silver"] = False
    ok = mi.fetch_cftc_cot(opener=fake)
    assert ok["errors"] == {"gold": None, "silver": None} and len(calls) == 6
    mi.fetch_cftc_cot(opener=fake)
    assert len(calls) == 6  # complete result cached as before


def test_requests_share_one_deadline(monkeypatch):
    now = {"t": 100.0}
    monkeypatch.setattr(mi, "_COT_CLOCK", lambda: now["t"])
    seen: list[float] = []

    def fake(req, timeout=15):
        seen.append(timeout)
        now["t"] += 14.5  # first request eats almost the whole budget
        raise OSError("slow")

    out = mi.fetch_cftc_cot(opener=fake)
    assert out["available"] is False
    assert seen[0] == mi.COT_TOTAL_TIMEOUT_S == 15.0
    assert seen[1] == 1.0  # remaining 0.5 s is floored at 1 s
    now["t"] = 100.0
    seen.clear()

    def fake2(req, timeout=15):
        seen.append(timeout)
        now["t"] += 4.0
        raise OSError("x")

    mi.fetch_cftc_cot(opener=fake2)
    assert seen == [15.0, 11.0]
