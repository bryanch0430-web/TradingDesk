import datetime as dt
from decimal import Decimal as D

from event_desk import calendar
from event_desk.backfill_rules import find_triggers, initial_peak
from event_desk.backfill_types import Bar, PositionState, Trigger

UTC = dt.timezone.utc
CFG = {"profitability": {"default_trailing_stop_pct": 6.0, "default_take_profit_pct": 12.0, "inverse_max_holding_days": 3}}

NO_TP = {"profitability": {"default_trailing_stop_pct": 6.0, "default_take_profit_pct": 0}}


def _pos(sym="FAZ", cost="40.22266125", side="SHORT", hd=1, stop=2.5, peak="40.45", entry=None):
    return PositionState(
        symbol=sym, qty=D("10"), avg_cost=D(cost), side=side, entry_order_ref="o1", entry_research_id="r1",
        entry_utc=entry or dt.datetime(2026, 12, 15, 16, 43, 35, tzinfo=UTC),
        stop_pct=stop, holding_days=hd, peak=None if peak is None else D(peak),
    )


def _bars(start, end, o="40.2", h="40.3", low="39.9", c="40.1"):
    out = []
    t = start
    while t < end:
        out.append(Bar(t, D(o), D(h), D(low), D(c), "5m"))
        t += dt.timedelta(minutes=5)
    return out


def test_1215_faz_only_eod():
    pos = _pos()
    bars = _bars(dt.datetime(2026, 12, 15, 18, 10, tzinfo=UTC), dt.datetime(2026, 12, 15, 20, 55, tzinfo=UTC), low="39.75")
    trig = find_triggers(
        pos, bars,
        gap_start=dt.datetime(2026, 12, 15, 18, 10, 53, tzinfo=UTC),
        gap_end=dt.datetime(2026, 12, 16, 4, 54, 7, tzinfo=UTC),
        cfg=CFG, spent={}, peak=D("40.45"),
    )
    assert [(t.reason, t.trigger_utc, t.ny_date) for t in trig] == [
        ("EOD_EXIT", dt.datetime(2026, 12, 15, 20, 45, tzinfo=UTC), "2026-12-15")
    ]
    assert isinstance(trig[0], Trigger)
    assert trig[0].mark_price == D("40.1")
    assert trig[0].peak == D("40.45")


def _gap(a=dt.datetime(2026, 12, 15, 18, 0, tzinfo=UTC), b=dt.datetime(2026, 12, 15, 21, 0, tzinfo=UTC)):
    return {"gap_start": a, "gap_end": b}


def test_stop_triggers_at_bar_end():
    pos = _pos(hd=5, side="LONG", peak=None, cost="40", stop=2.5)
    bars = _bars(dt.datetime(2026, 12, 15, 18, 0, tzinfo=UTC), dt.datetime(2026, 12, 15, 19, 0, tzinfo=UTC), low="39.5")
    bars.append(Bar(dt.datetime(2026, 12, 15, 19, 0, tzinfo=UTC), D("39.9"), D("39.95"), D("38.9"), D("39"), "5m"))
    trig = find_triggers(pos, bars, **_gap(), cfg=CFG, spent={}, peak=D("40"))
    assert [(t.reason, t.trigger_utc, t.mark_price) for t in trig] == [
        ("STOP_LOSS", dt.datetime(2026, 12, 15, 19, 5, tzinfo=UTC), D("38.9"))
    ]


def test_trailing_uses_peak_before_bar():
    pos = _pos(hd=5, side="LONG", peak=None, cost="40", stop=2.5)
    t0 = dt.datetime(2026, 12, 15, 18, 0, tzinfo=UTC)
    # bar 1 raises the peak to 45 only after its own checks; low 40.1 would be a trail breach vs 45 but not vs 40.
    b1 = Bar(t0, D("40.5"), D("45"), D("40.1"), D("44"), "5m")
    assert find_triggers(pos, [b1], **_gap(), cfg=NO_TP, spent={}, peak=D("40")) == []
    # bar 2: peak is now 45 -> trail 43.875; low 43.5 triggers TRAILING_STOP (stop level 39 not touched)
    b2 = Bar(t0 + dt.timedelta(minutes=5), D("44"), D("44.2"), D("43.5"), D("43.6"), "5m")
    trig = find_triggers(pos, [b1, b2], **_gap(), cfg=NO_TP, spent={}, peak=D("40"))
    assert [(t.reason, t.trigger_utc, t.mark_price, t.peak) for t in trig] == [
        ("TRAILING_STOP", t0 + dt.timedelta(minutes=10), D("43.5"), D("45"))
    ]


def test_take_profit_and_one_per_reason_date():
    pos = _pos(hd=5, side="LONG", peak=None, cost="40", stop=2.5)
    t0 = dt.datetime(2026, 12, 15, 18, 0, tzinfo=UTC)
    bars = [Bar(t0 + dt.timedelta(minutes=5 * i), D("45"), D("45"), D("44.9"), D("45"), "5m") for i in range(3)]
    trig = find_triggers(pos, bars, **_gap(), cfg=CFG, spent={}, peak=D("40"))
    assert [t.reason for t in trig] == ["TAKE_PROFIT"]
    assert trig[0].trigger_utc == t0 + dt.timedelta(minutes=5)


def test_spent_reason_skipped_only_if_before_trigger():
    t0 = dt.datetime(2026, 12, 15, 19, 0, tzinfo=UTC)
    hit = [Bar(t0, D("40"), D("40"), D("38.9"), D("39"), "5m")]
    spxu = _pos(sym="SPXU", hd=5, side="SHORT", peak=None, cost="40", stop=2.5)
    trail_hit = [Bar(t0, D("43"), D("43"), D("41.5"), D("42"), "5m")]
    spent = {("SPXU", "TRAILING_STOP", "2026-12-15"): dt.datetime(2026, 12, 15, 18, 7, 43, tzinfo=UTC)}
    assert find_triggers(spxu, trail_hit, **_gap(), cfg=NO_TP, spent=spent, peak=D("43")) == []
    assert [t.reason for t in find_triggers(spxu, trail_hit, **_gap(), cfg=NO_TP, spent={}, peak=D("43"))] == ["TRAILING_STOP"]
    faz = _pos(sym="FAZ", hd=5, side="SHORT", peak=None, cost="40", stop=2.5)
    spent2 = {("FAZ", "STOP_LOSS", "2026-12-15"): dt.datetime(2026, 12, 16, 4, 38, tzinfo=UTC)}
    trig = find_triggers(faz, hit, **_gap(), cfg=CFG, spent=spent2, peak=D("40"))
    assert [t.reason for t in trig] == ["STOP_LOSS"]


def test_time_stop_skips_weekend():
    # Friday 2026-12-11 entry, holding_days 1 (LONG): elapsed 0 on Sat/Sun, 1 on Monday.
    pos = _pos(side="LONG", hd=1, peak=None, cost="40", entry=dt.datetime(2026, 12, 11, 16, 0, tzinfo=UTC))
    trig = find_triggers(
        pos, [], gap_start=dt.datetime(2026, 12, 11, 18, 0, tzinfo=UTC),
        gap_end=dt.datetime(2026, 12, 15, 15, 0, tzinfo=UTC), cfg={"profitability": {"eod_exit_minutes_before_close": 0}},
        spent={}, peak=D("40"),
    )
    ts = [t for t in trig if t.reason == "TIME_STOP"]
    assert [(t.trigger_utc, t.ny_date) for t in ts] == [
        (dt.datetime(2026, 12, 14, 5, 0, tzinfo=UTC), "2026-12-14"),
        (dt.datetime(2026, 12, 15, 5, 0, tzinfo=UTC), "2026-12-15"),
    ]


def test_time_stop_single_day_gap_has_one():
    pos = _pos(side="LONG", hd=1, peak=None, cost="40", entry=dt.datetime(2026, 12, 11, 16, 0, tzinfo=UTC))
    trig = find_triggers(
        pos, [], gap_start=dt.datetime(2026, 12, 11, 18, 0, tzinfo=UTC),
        gap_end=dt.datetime(2026, 12, 14, 15, 0, tzinfo=UTC), cfg={"profitability": {"eod_exit_minutes_before_close": 0}},
        spent={}, peak=D("40"),
    )
    assert [(t.reason, t.trigger_utc) for t in trig] == [("TIME_STOP", dt.datetime(2026, 12, 14, 5, 0, tzinfo=UTC))]


def test_eod_window_on_early_close():
    day = dt.date(2026, 11, 27)
    assert calendar.is_early_close(day)
    pos = _pos(side="LONG", hd=1, peak=None, cost="40", entry=dt.datetime(2026, 11, 27, 15, 0, tzinfo=UTC))
    trig = find_triggers(
        pos, [], gap_start=dt.datetime(2026, 11, 27, 15, 30, tzinfo=UTC),
        gap_end=dt.datetime(2026, 11, 28, 5, 0, tzinfo=UTC), cfg=CFG, spent={}, peak=D("40"),
    )
    assert [t.reason for t in trig] == ["EOD_EXIT"]
    ny = trig[0].trigger_utc.astimezone(calendar.NY)
    assert (ny.hour, ny.minute) == (12, 45)


def test_eod_off_when_lead_zero_and_entry_inside_window():
    cfg0 = {"profitability": {"eod_exit_minutes_before_close": 0}}
    pos = _pos(side="LONG", hd=1, peak=None, cost="40")
    g = dict(gap_start=dt.datetime(2026, 12, 15, 18, 0, tzinfo=UTC), gap_end=dt.datetime(2026, 12, 15, 22, 0, tzinfo=UTC))
    assert find_triggers(pos, [], **g, cfg=cfg0, spent={}, peak=D("40")) == []
    late = _pos(side="LONG", hd=1, peak=None, cost="40", entry=dt.datetime(2026, 12, 15, 20, 50, tzinfo=UTC))
    assert find_triggers(late, [], **g, cfg=CFG, spent={}, peak=D("40")) == []


def test_bars_outside_gap_or_rth_ignored():
    pos = _pos(side="LONG", hd=5, peak=None, cost="40", stop=2.5)
    pre = Bar(dt.datetime(2026, 12, 15, 17, 55, tzinfo=UTC), D("40"), D("40"), D("30"), D("31"), "5m")  # before gap
    ext = Bar(dt.datetime(2026, 12, 15, 13, 0, tzinfo=UTC), D("40"), D("40"), D("30"), D("31"), "5m")  # pre-market
    straddle = Bar(dt.datetime(2026, 12, 15, 20, 58, tzinfo=UTC), D("40"), D("40"), D("30"), D("31"), "5m")
    trig = find_triggers(pos, [pre, ext, straddle], **_gap(), cfg=CFG, spent={}, peak=D("40"))
    assert [t.reason for t in trig] == []


def test_initial_peak():
    assert initial_peak(_pos(peak="41"), []) == D("41")
    pos = _pos(peak=None, cost="40")
    t = pos.entry_utc
    bars = [Bar(t - dt.timedelta(minutes=10), D("1"), D("99"), D("1"), D("1"), "5m"),
            Bar(t + dt.timedelta(minutes=5), D("40"), D("42"), D("39"), D("41"), "5m")]
    assert initial_peak(pos, bars) == D("42")
    assert initial_peak(pos, []) == D("40")


def test_eod_and_time_stop_peak_is_point_in_time():
    pos = _pos(side="LONG", hd=1, peak=None, cost="40", entry=dt.datetime(2026, 12, 15, 15, 0, tzinfo=UTC))
    late = Bar(dt.datetime(2026, 12, 15, 20, 50, tzinfo=UTC), D("41"), D("60"), D("41"), D("41"), "5m")
    early = Bar(dt.datetime(2026, 12, 15, 19, 0, tzinfo=UTC), D("41"), D("42"), D("41"), D("41.5"), "5m")
    trig = find_triggers(
        pos, [early, late], gap_start=dt.datetime(2026, 12, 15, 18, 0, tzinfo=UTC),
        gap_end=dt.datetime(2026, 12, 16, 15, 0, tzinfo=UTC), cfg=NO_TP, spent={}, peak=D("40"),
    )
    by = {t.reason: t for t in trig}
    assert by["EOD_EXIT"].peak == D("42")
    assert by["EOD_EXIT"].mark_price == D("41.5")
    assert by["TIME_STOP"].peak == D("60")  # Tuesday midnight comes after the 60 high


def test_time_stop_monday_peak_excludes_tuesday_high():
    pos = _pos(side="LONG", hd=1, peak=None, cost="40", entry=dt.datetime(2026, 12, 11, 16, 0, tzinfo=UTC))
    tue = Bar(dt.datetime(2026, 12, 15, 15, 0, tzinfo=UTC), D("41"), D("70"), D("41"), D("41"), "5m")
    trig = find_triggers(
        pos, [tue], gap_start=dt.datetime(2026, 12, 11, 18, 0, tzinfo=UTC),
        gap_end=dt.datetime(2026, 12, 15, 21, 0, tzinfo=UTC),
        cfg={"profitability": {"eod_exit_minutes_before_close": 0}}, spent={}, peak=D("40"),
    )
    mon = [t for t in trig if t.ny_date == "2026-12-14"][0]
    assert mon.peak == D("40")


def test_non_rth_bars_ignored_for_mark_and_initial_peak():
    pos = _pos(side="LONG", hd=1, peak=None, cost="40", entry=dt.datetime(2026, 12, 15, 15, 0, tzinfo=UTC))
    ext = Bar(dt.datetime(2026, 12, 15, 20, 40, tzinfo=UTC), D("41"), D("41"), D("41"), D("41"), "5m")
    rth = Bar(dt.datetime(2026, 12, 15, 20, 35, tzinfo=UTC), D("40.5"), D("40.6"), D("40.4"), D("40.5"), "5m")
    after = Bar(dt.datetime(2026, 12, 15, 21, 30, tzinfo=UTC), D("99"), D("99"), D("99"), D("99"), "5m")  # after close
    trig = find_triggers(
        pos, [rth, ext, after], gap_start=dt.datetime(2026, 12, 15, 18, 0, tzinfo=UTC),
        gap_end=dt.datetime(2026, 12, 15, 23, 0, tzinfo=UTC), cfg=NO_TP, spent={}, peak=D("40"),
    )
    assert trig[0].mark_price == D("41")  # the 20:40 bar is RTH and ended by 20:45; the post-close print is ignored
    pre = Bar(dt.datetime(2026, 12, 15, 13, 0, tzinfo=UTC), D("1"), D("90"), D("1"), D("1"), "5m")
    assert initial_peak(pos, [pre, after]) == D("40")


def test_last_close_ignores_extended_hours():
    pos = _pos(side="LONG", hd=1, peak=None, cost="40", entry=dt.datetime(2026, 12, 15, 15, 0, tzinfo=UTC))
    rth = Bar(dt.datetime(2026, 12, 15, 20, 35, tzinfo=UTC), D("40.5"), D("40.6"), D("40.4"), D("40.5"), "5m")
    ext = Bar(dt.datetime(2026, 12, 15, 13, 0, tzinfo=UTC), D("7"), D("7"), D("7"), D("7"), "5m")
    trig = find_triggers(
        pos, [rth, ext], gap_start=dt.datetime(2026, 12, 15, 12, 0, tzinfo=UTC),
        gap_end=dt.datetime(2026, 12, 15, 23, 0, tzinfo=UTC), cfg=NO_TP, spent={}, peak=D("40"),
    )
    assert trig[0].reason == "EOD_EXIT" and trig[0].mark_price == D("40.5")


def test_eod_when_gap_starts_inside_window():
    pos = _pos(side="LONG", hd=1, peak=None, cost="40", entry=dt.datetime(2026, 12, 15, 15, 0, tzinfo=UTC))
    gs = dt.datetime(2026, 12, 15, 20, 46, tzinfo=UTC)  # 15:46 NY
    trig = find_triggers(pos, [], gap_start=gs, gap_end=dt.datetime(2026, 12, 16, 4, 0, tzinfo=UTC), cfg=CFG, spent={}, peak=D("40"))
    assert [(t.reason, t.trigger_utc) for t in trig] == [("EOD_EXIT", gs)]
    gs2 = dt.datetime(2026, 12, 15, 20, 58, tzinfo=UTC)  # past the window end (20:58)
    assert find_triggers(pos, [], gap_start=gs2, gap_end=dt.datetime(2026, 12, 16, 4, 0, tzinfo=UTC), cfg=CFG, spent={}, peak=D("40")) == []


def test_spent_at_exact_trigger_time_is_skipped():
    pos = _pos(side="LONG", hd=5, peak=None, cost="40", stop=2.5)
    t0 = dt.datetime(2026, 12, 15, 19, 0, tzinfo=UTC)
    hit = [Bar(t0, D("40"), D("40"), D("38.9"), D("39"), "5m")]
    key = ("FAZ", "STOP_LOSS", "2026-12-15")
    t_end = t0 + dt.timedelta(minutes=5)
    assert find_triggers(pos, hit, **_gap(), cfg=CFG, spent={key: t_end}, peak=D("40")) == []
    one_later = find_triggers(pos, hit, **_gap(), cfg=CFG, spent={key: t_end + dt.timedelta(seconds=1)}, peak=D("40"))
    assert [t.reason for t in one_later] == ["STOP_LOSS"]


def test_no_entry_record_skips_time_based_exits_only():
    base = _pos(side="LONG", hd=1, peak=None, cost="40", entry=dt.datetime(2026, 12, 15, 18, 0, tzinfo=UTC))
    pos = PositionState(**{**base.__dict__, "entry_order_ref": ""})
    bar = Bar(dt.datetime(2026, 12, 15, 19, 0, tzinfo=UTC), D("40"), D("40"), D("38.9"), D("39"), "5m")
    trig = find_triggers(pos, [bar], **_gap(b=dt.datetime(2026, 12, 16, 15, 0, tzinfo=UTC)), cfg=CFG, spent={}, peak=D("40"))
    assert [t.reason for t in trig] == ["STOP_LOSS"]


def test_same_bar_order_stop_before_take_profit():
    pos = _pos(side="LONG", hd=5, peak=None, cost="40", stop=2.5)
    wild = Bar(dt.datetime(2026, 12, 15, 19, 0, tzinfo=UTC), D("40"), D("50"), D("38"), D("45"), "5m")
    trig = find_triggers(pos, [wild], **_gap(), cfg=CFG, spent={}, peak=D("40"))
    assert [t.reason for t in trig] == ["STOP_LOSS", "TAKE_PROFIT"]


def test_same_timestamp_price_trigger_before_eod():
    pos = _pos(side="LONG", hd=1, peak=None, cost="40", stop=2.5, entry=dt.datetime(2026, 12, 15, 15, 0, tzinfo=UTC))
    bar = Bar(dt.datetime(2026, 12, 15, 20, 40, tzinfo=UTC), D("40"), D("40"), D("38.9"), D("39"), "5m")  # ends 20:45
    trig = find_triggers(pos, [bar], **_gap(), cfg=CFG, spent={}, peak=D("40"))
    assert [t.reason for t in trig] == ["STOP_LOSS", "EOD_EXIT"]
    assert trig[0].trigger_utc == trig[1].trigger_utc
