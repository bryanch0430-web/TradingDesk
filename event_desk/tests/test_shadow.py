"""No-AI shadow comparison (event_desk/shadow.py): rules, clock, pricing, pairing, read-only access."""

import datetime as dt
import hashlib
import json
import sqlite3
from decimal import Decimal

import pytest

from event_desk import settings, shadow, store
from event_desk.data import Bar

UTC = dt.timezone.utc
THEMES = {"UPRO": "S&P 500", "SPXU": "S&P 500", "TNA": "Small caps", "TZA": "Small caps"}


def at(day: int, hour: int, minute: int = 0) -> dt.datetime:
    return dt.datetime(2026, 12, day, hour, minute, tzinfo=UTC)


def make_db(path):
    s = store.DeskStore(path)
    close = getattr(s, "close", None)
    if close:
        close()
    return path


def add_bars(path, symbol, day, prices, *, start=(14, 30), tf="5m", minutes=5):
    """One bar per price; open = low = high = close = price, so a return is easy to compute by hand."""
    con = sqlite3.connect(path)
    t = at(day, *start)
    for p in prices:
        p = str(p)
        con.execute(
            "INSERT OR REPLACE INTO mtf_bars (symbol,timeframe,bar_utc,open,high,low,close,volume,source,delayed,updated_utc)"
            " VALUES (?,?,?,?,?,?,?,?,?,0,?)",
            (symbol, tf, t.isoformat(timespec="seconds"), p, p, p, p, "1000", "test", t.isoformat(timespec="seconds")),
        )
        t += dt.timedelta(minutes=minutes)
    con.commit()
    con.close()


def add_run(path, rid, when, trigger, payload, decisions, *, prompt="p1", status="OK", replay=0, published=None):
    con = sqlite3.connect(path)
    ts = when.isoformat(timespec="seconds")
    snap = {"event_type": trigger, "published_utc": (published or when).isoformat(timespec="seconds"), "payload": payload,
            "symbols": payload.get("mapped_etfs") or [payload.get("symbol")]}
    con.execute(
        "INSERT INTO research_runs (research_id,event_id,trigger_type,trigger_source,as_of_utc,started_utc,completed_utc,provider,"
        "model,prompt_version,status,decisions_json,trigger_snapshot_json,holdings_snapshot_json,is_replay)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (rid, "ev_" + rid, trigger, "test", ts, ts, ts, "t", "m", prompt, status, json.dumps(decisions), json.dumps(snap), "{}", replay),
    )
    con.commit()
    con.close()


def mtf(symbol, code="MTF_PULLBACK_LONG", state="PULLBACK_RECLAIM_LONG"):
    return {"symbol": symbol, "setup_code": code, "timeframes": {"5m": {"pullback_state": state}}}


def buy(symbol):
    return [{"symbol": symbol, "action": "BUY"}]


def hold(symbol):
    return [{"symbol": symbol, "action": "HOLD"}]


def report(path, **kw):
    kw.setdefault("themes", THEMES)
    kw.setdefault("costs", shadow.Costs(bps_per_side=0.0))
    kw.setdefault("daily_bars", lambda symbol: [])
    return shadow.build_report(path, **kw)


# ---- the no-AI rule -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("code", ["MTF_PULLBACK_LONG", "MTF_VWAP_CONFLUENCE", "ORB_30M_BREAKOUT", "MTF_VOL_SQUEEZE_BREAKOUT"])
def test_trend_setup_qualifies(code):
    assert shadow.rule_buys("MTF_SETUP", mtf("UPRO", code), None, at(15, 15), None) == ["UPRO"]


def test_counter_trend_rsi_setup_does_not_qualify():
    assert shadow.rule_buys("MTF_SETUP", mtf("UPRO", "MTF_RSI_BULL_DIV"), None, at(15, 15), None) == []


def test_overextended_trend_setup_does_not_qualify():
    assert shadow.rule_buys("MTF_SETUP", mtf("UPRO", state="OVEREXTENDED_UP"), None, at(15, 15), None) == []


@pytest.mark.parametrize(("condition", "expected"), [("RECLAIM_VWAP", ["TNA"]), ("BREAK_HIGH", ["TNA"]), ("CLOSE_BELOW", [])])
def test_only_an_upside_watch_qualifies(condition, expected):
    assert shadow.rule_buys("KLINE_WATCH", {"symbol": "TNA", "condition": condition}, None, at(15, 15), None) == expected


def chart_ok(good):
    return lambda symbol, when: symbol in good


def test_fresh_news_buys_only_the_side_the_chart_supports():
    p = {"mapped_etfs": ["UPRO", "SPXU"]}
    assert shadow.rule_buys("NEWS", p, at(15, 14, 45), at(15, 15), chart_ok({"SPXU"})) == ["SPXU"]


def test_news_older_than_thirty_minutes_does_not_qualify():
    p = {"mapped_etfs": ["UPRO", "SPXU"]}
    assert shadow.rule_buys("NEWS", p, at(15, 14, 29), at(15, 15), chart_ok({"SPXU"})) == []


def test_daily_alert_needs_a_bull_code_and_a_supporting_chart():
    bull = {"symbol": "UPRO", "alerts": [{"code": "THREE_UP", "bias": "BULL"}]}
    bear = {"symbol": "UPRO", "alerts": [{"code": "THREE_DOWN", "bias": "BEAR"}]}
    assert shadow.rule_buys("KLINE_ALERT", bull, None, at(15, 15), chart_ok({"UPRO"})) == ["UPRO"]
    assert shadow.rule_buys("KLINE_ALERT", bull, None, at(15, 15), chart_ok(set())) == []
    assert shadow.rule_buys("KLINE_ALERT", bear, None, at(15, 15), chart_ok({"UPRO"})) == []


def test_excluded_symbols_never_qualify():
    assert shadow.rule_buys("MTF_SETUP", mtf("TQQQ"), None, at(15, 15), None) == []


def test_exit_and_revalidate_triggers_never_qualify():
    assert shadow.rule_buys("POSITION_EXIT", mtf("UPRO"), None, at(15, 15), None) == []


def test_chart_check_ignores_bars_that_had_not_closed(tmp_path):
    db = make_db(tmp_path / "d.db")
    # 1H and 5m rise, then the 5m bar still open at the decision time collapses
    add_bars(db, "UPRO", 10, [100 + i for i in range(30)], start=(0, 0), tf="1h", minutes=60)
    add_bars(db, "UPRO", 15, [100 + i * 0.05 for i in range(30)] + [50] * 48)
    book = shadow.BarBook.load(db)
    when = at(15, 17, 2)  # bar 30 starts 17:00 and closes 17:05
    assert book.chart_supports("UPRO", when) is True
    assert book.chart_supports("UPRO", at(15, 17, 6)) is False


# ---- clock and pricing ----------------------------------------------------------------------------------------------


def test_trade_enters_at_next_bar_open_and_exits_at_same_day_close(tmp_path):
    db = make_db(tmp_path / "d.db")
    add_bars(db, "UPRO", 15, [100] * 10 + [200] * 67 + [220])
    t = shadow.BarBook.load(db).price("UPRO", at(15, 15, 18))  # next bar starts 15:20 = index 10
    assert (t.entry_utc, t.entry, t.exit) == (at(15, 15, 20), 200.0, 220.0)
    assert t.gross == pytest.approx(0.10)


@pytest.mark.parametrize("when", [at(15, 14, 0), at(15, 20, 31), at(15, 21, 30), at(19, 15, 0)])
def test_no_entry_before_open_in_last_half_hour_after_close_or_on_weekend(tmp_path, when):
    db = make_db(tmp_path / "d.db")
    add_bars(db, "UPRO", 15, [100] * 78)
    assert shadow.BarBook.load(db).price("UPRO", when) == shadow.OUTSIDE_WINDOW


def test_half_day_exits_at_the_early_close(tmp_path):
    db = make_db(tmp_path / "d.db")
    add_bars(db, "UPRO", 24, [100] * 41 + [103] + [999] * 12)  # 13:00 ET close: last bar starts 17:55 UTC
    assert shadow.BarBook.load(db).price("UPRO", at(24, 15)).exit == 103.0


def test_missing_closing_bar_is_reported_not_guessed(tmp_path):
    db = make_db(tmp_path / "d.db")
    add_bars(db, "UPRO", 15, [100] * 60)
    assert shadow.BarBook.load(db).price("UPRO", at(15, 15)) == shadow.NO_BARS


def test_costs_are_charged_on_both_sides():
    assert shadow.Costs(bps_per_side=10).net(0.01) == pytest.approx(0.008)


# ---- arms -----------------------------------------------------------------------------------------------------------


def two_fund_day(db, day, upro_end, tna_end):
    add_bars(db, "UPRO", day, [100] * 77 + [upro_end])
    add_bars(db, "TNA", day, [100] * 77 + [tna_end])


def test_arms_compare_ai_buys_rule_buys_and_the_average_fund(tmp_path):
    db = make_db(tmp_path / "d.db")
    two_fund_day(db, 15, 104, 98)
    add_run(db, "r1", at(15, 15), "MTF_SETUP", mtf("UPRO"), buy("UPRO"))
    add_run(db, "r2", at(15, 16), "MTF_SETUP", mtf("TNA"), hold("TNA"))
    arms = report(db)["arms"]
    assert arms["AI"]["trades"] == 1 and arms["AI"]["mean_pct"] == pytest.approx(4.0)
    assert arms["RULE"]["trades"] == 2 and arms["RULE"]["mean_pct"] == pytest.approx(1.0)
    assert arms["RANDOM"]["trades"] == 1 and arms["RANDOM"]["mean_pct"] == pytest.approx(1.0)


def test_one_position_per_underlying_per_day_keeps_the_first(tmp_path):
    db = make_db(tmp_path / "d.db")
    add_bars(db, "UPRO", 15, [100] * 77 + [104])
    add_bars(db, "SPXU", 15, [100] * 77 + [96])
    add_run(db, "r2", at(15, 16), "MTF_SETUP", mtf("SPXU"), buy("SPXU"))
    add_run(db, "r1", at(15, 15), "MTF_SETUP", mtf("UPRO"), buy("UPRO"))
    rep = report(db)
    assert [t["symbol"] for t in rep["trades"]["AI"]] == ["UPRO"]
    assert [t["symbol"] for t in rep["trades"]["RULE"]] == ["UPRO"]


def test_failed_and_replay_runs_are_ignored(tmp_path):
    db = make_db(tmp_path / "d.db")
    two_fund_day(db, 15, 104, 98)
    add_run(db, "r1", at(15, 15), "MTF_SETUP", mtf("UPRO"), buy("UPRO"), status="FAILED")
    add_run(db, "r2", at(15, 15), "MTF_SETUP", mtf("UPRO"), buy("UPRO"), replay=1)
    assert report(db)["runs"] == 0


def test_unpriced_buys_are_counted(tmp_path):
    db = make_db(tmp_path / "d.db")
    add_run(db, "r1", at(15, 15), "MTF_SETUP", mtf("UPRO"), buy("UPRO"))
    add_run(db, "r2", at(15, 13), "MTF_SETUP", mtf("TNA"), buy("TNA"))
    rep = report(db)
    assert rep["arms"]["AI"]["trades"] == 0
    assert rep["skipped"]["AI"] == {shadow.NO_BARS: 1, shadow.OUTSIDE_WINDOW: 1}


def test_paired_difference_uses_entry_days_and_cash_when_one_side_is_idle(tmp_path):
    db = make_db(tmp_path / "d.db")
    two_fund_day(db, 15, 104, 98)
    two_fund_day(db, 16, 102, 97)
    add_run(db, "r1", at(15, 15), "MTF_SETUP", mtf("UPRO"), buy("UPRO"))
    add_run(db, "r2", at(16, 15), "MTF_SETUP", mtf("TNA"), hold("TNA"))
    d = report(db)["ai_minus_rule"]
    # 15th: 4% - 4% = 0. 16th: AI idle (0%) - rule (-3%) = +3%
    assert d["days"] == 2 and d["mean_pct"] == pytest.approx(1.5)


def test_ai_minus_random_is_paired_with_the_same_trades(tmp_path):
    db = make_db(tmp_path / "d.db")
    two_fund_day(db, 15, 104, 98)
    add_run(db, "r1", at(15, 15), "MTF_SETUP", mtf("UPRO"), buy("UPRO"))
    d = report(db)["ai_minus_random"]
    assert d["days"] == 1 and d["mean_pct"] == pytest.approx(3.0) and d["t"] is None


def test_random_arm_prices_a_buy_decided_just_before_the_cutoff(tmp_path):
    db = make_db(tmp_path / "d.db")
    two_fund_day(db, 15, 104, 98)
    add_run(db, "r1", at(15, 20, 27), "MTF_SETUP", mtf("UPRO"), buy("UPRO"))  # enters on the 20:30 bar
    assert report(db)["arms"]["RANDOM"]["mean_pct"] == pytest.approx(1.0)


def test_since_and_until_are_new_york_dates_inclusive(tmp_path):
    db = make_db(tmp_path / "d.db")
    for day in (15, 16, 17):
        two_fund_day(db, day, 104, 98)
        add_run(db, f"r{day}", at(day, 15), "MTF_SETUP", mtf("UPRO"), buy("UPRO"), prompt=f"p{day}")
    rep = report(db, since=dt.date(2026, 12, 16), until=dt.date(2026, 12, 16))
    assert rep["runs"] == 1 and rep["prompt_versions"] == ["p16"]


# ---- IBS arm (information only) --------------------------------------------------------------------------------------


def daily(day, low, close, high):
    return Bar(dt.date(2026, 12, day), Decimal(close), Decimal(high), Decimal(low), Decimal(close), Decimal(1000))


def ibs_report(tmp_path, bars, *, day=15, ibs_funds=("UPRO",)):
    db = make_db(tmp_path / "d.db")
    two_fund_day(db, day, 104, 98)
    add_run(db, "r1", at(day, 16), "NEWS", {"mapped_etfs": []}, [])
    return report(db, daily_bars=lambda s: bars.get(s, []), ibs_funds=ibs_funds)


def test_ibs_buys_the_open_after_a_close_near_the_low(tmp_path):
    rep = ibs_report(tmp_path, {"UPRO": [daily(14, 100, 101, 110)]})  # IBS 0.1
    assert [(t["symbol"], t["entry_utc"]) for t in rep["trades"]["IBS"]] == [("UPRO", "2026-12-15T14:30+00:00")]
    assert rep["arms"]["IBS"]["mean_pct"] == pytest.approx(4.0)


@pytest.mark.parametrize("bar", [daily(14, 100, 102, 110), daily(14, 100, 100, 100)])
def test_ibs_does_not_buy_at_or_above_the_threshold_or_without_a_range(tmp_path, bar):
    assert ibs_report(tmp_path, {"UPRO": [bar]})["arms"]["IBS"]["trades"] == 0


def test_ibs_never_uses_the_trading_day_s_own_bar_or_an_older_one(tmp_path):
    rep = ibs_report(tmp_path, {"UPRO": [daily(11, 100, 101, 110), daily(15, 100, 101, 110)]})
    assert rep["arms"]["IBS"]["trades"] == 0
    assert rep["skipped"]["IBS"] == {shadow.NO_DAILY: 1}


def test_ibs_reads_friday_for_a_monday_entry(tmp_path):
    rep = ibs_report(tmp_path, {"UPRO": [daily(11, 100, 101, 110)]}, day=14)
    assert rep["arms"]["IBS"]["trades"] == 1


def test_ibs_funds_are_leveraged_long_equity_funds_only():
    funds = shadow.ibs_funds(settings.load()["etfs"])
    assert {"UPRO", "SOXL", "TECL", "FAS", "LABU", "TNA", "ERX"} == set(funds)


def test_ibs_result_cannot_change_the_status(tmp_path):
    with_ibs = ibs_report(tmp_path, {"UPRO": [daily(14, 100, 101, 110)]})
    (tmp_path / "other").mkdir()
    without = ibs_report(tmp_path / "other", {})
    assert with_ibs["status"] == without["status"]
    assert with_ibs["ai_minus_rule"] == without["ai_minus_rule"]


# ---- status ---------------------------------------------------------------------------------------------------------


def stats(days, mean, t):
    return {"days": days, "mean_pct": mean, "t": t}


def test_status_needs_enough_entry_days_first():
    assert shadow.status(stats(59, 1.0, 9.0), stats(59, 1.0, 9.0), stats(59, 1.0, 9.0)) == "NOT_ENOUGH_DATA"


def test_status_passes_only_when_profit_and_both_controls_agree():
    good = stats(60, 0.5, 2.1)
    assert shadow.status(good, good, good) == "PASS"
    assert shadow.status(stats(60, 0.5, 1.9), good, good) == "NOT_SHOWN"
    assert shadow.status(good, stats(60, -0.1, -1.0), good) == "NOT_SHOWN"
    assert shadow.status(good, good, stats(60, -0.1, -1.0)) == "NOT_SHOWN"


def test_report_text_names_mixed_prompt_versions_and_status(tmp_path):
    db = make_db(tmp_path / "d.db")
    two_fund_day(db, 15, 104, 98)
    add_run(db, "r1", at(15, 15), "MTF_SETUP", mtf("UPRO"), buy("UPRO"), prompt="v1")
    add_run(db, "r2", at(15, 16), "MTF_SETUP", mtf("TNA"), hold("TNA"), prompt="v2")
    text = shadow.format_report(report(db))
    assert "NOT_ENOUGH_DATA" in text and "WARNING" in text and "v1" in text and "v2" in text


# ---- safety ---------------------------------------------------------------------------------------------------------


def test_the_database_file_is_not_changed(tmp_path):
    db = make_db(tmp_path / "d.db")
    two_fund_day(db, 15, 104, 98)
    add_run(db, "r1", at(15, 15), "MTF_SETUP", mtf("UPRO"), buy("UPRO"))
    before = hashlib.sha256(db.read_bytes()).hexdigest()
    report(db)
    assert hashlib.sha256(db.read_bytes()).hexdigest() == before


def test_a_missing_database_is_an_error_and_is_not_created(tmp_path):
    missing = tmp_path / "none.db"
    with pytest.raises(FileNotFoundError):
        report(missing)
    assert not missing.exists()


def test_command_line_prints_the_report(tmp_path, capsys, monkeypatch):
    db = make_db(tmp_path / "d.db")
    monkeypatch.setattr(settings, "DB_PATH", db)
    assert shadow.main(["--since", "2026-12-15", "--trades"]) == 0
    assert "AI" in capsys.readouterr().out
