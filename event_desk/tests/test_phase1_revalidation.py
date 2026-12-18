"""REVALIDATE_RTH freshness gate: origin type and origin time survive re-deferral; age + scheduled-day checks fail closed.
Origin KLINE_ALERT only: no age limit, valid only on its first scheduled RTH day, never deferred a second time.

Offline only: tmp SQLite, synthetic bars, quote fetcher stamped at the evaluation time. December 2026 = EST (UTC-5),
RTH 14:30Z-21:00Z. 2026-12-07 is a Monday.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest

from event_desk import calendar, risk, settings
from event_desk import store as store_mod
from event_desk.data import Bar
from event_desk.data_freshness import Freshness
from event_desk.market_data import MarketDataService, Quote

D = Decimal
UTC = dt.timezone.utc


def _cfg(*, extended_hours=False, max_age_h=None):
    cfg = settings.load()
    cfg["execution"]["mode"] = "paper_submit"
    cfg["execution"]["paper_account"] = "DU1234567"
    cfg["execution"]["extended_hours_enabled"] = extended_hours
    cfg["llm"]["require_tool_before_trade"] = False
    cfg["llm"]["risk_review"] = {"enabled": False}
    if max_age_h is not None:
        cfg["intraday"]["pre_post_max_news_age_hours"] = max_age_h
    return cfg


def _bars(n=45, px="40.00"):
    out = []
    d = dt.date(2026, 10, 1)
    while len(out) < n:
        if d.weekday() < 5:
            p = D(px)
            out.append(Bar(d, p, p + D("0.50"), p - D("0.50"), p, D("200000")))
        d += dt.timedelta(days=1)
    return out


def _snap(now: dt.datetime, positions=()):
    return {
        "source": "ibkr_paper",
        "account": "DU****567",
        "account_exact": "DU1234567",
        "port": 4002,
        "taken_utc": now.isoformat(timespec="seconds"),
        "connection_status": "CONNECTED",
        "readonly_only": False,
        "values": {"NetLiquidation": "100000", "AvailableFunds": "50000", "TotalCashValue": "50000"},
        "currency_info": {"base_currency": "USD", "fx_base_per_usd": "1", "native_values": {}},
        "positions": [{"symbol": s, "sec_type": "STK", "quantity": str(q), "avg_cost": "40.00"} for s, q in positions],
        "open_orders": [],
    }


class _Clock:
    def __init__(self):
        self.now = dt.datetime(2026, 12, 7, tzinfo=UTC)


def _md(store, cfg, clock: _Clock):
    return MarketDataService(
        store=store,
        quote_fetcher=lambda s: Quote(s, D("39.98"), D("40.00"), D("39.99"), clock.now, "ibkr_paper", False, True, freshness=Freshness.LIVE),
        daily_bars_override={e.symbol: _bars() for e in cfg["etfs"]},
    )


def _evaluate(store, cfg, clock, now, event, *, action="BUY", symbol="SOXL", positions=(), tmp_path=None):
    clock.now = now
    return risk.evaluate_and_reserve(
        research_run={"research_id": f"res_{event['event_id']}_{now:%H%M%d}", "status": "OK", "started_utc": now.isoformat(timespec="seconds")},
        event=event,
        proposals=[{"symbol": symbol, "action": action, "size_pct": 5, "holding_days": 5, "stop_pct": 5}],
        holdings_snapshot=_snap(now, positions),
        market_data=_md(store, cfg, clock),
        store=store,
        cfg=cfg,
        now_utc=now,
        kill_switch_path=tmp_path / "STOP_ORDERS",
        baseline_path=tmp_path / "baseline.json",
    )


def _defer(store, cfg, clock, now, event, tmp_path, **kw) -> dict:
    """Evaluate off-hours, assert DEFERRED, and return the REVALIDATE_RTH row the real store wrote."""
    res = _evaluate(store, cfg, clock, now, event, tmp_path=tmp_path, **kw)
    assert res["deferred"] is True and res["orders"] == []
    assert res["risk_checks"][-1]["decision_status"] == "DEFERRED"
    created = [e for e in store.list_events_by_type("REVALIDATE_RTH") if settings.parse_utc(e["created_utc"]) == now]
    assert len(created) == 1
    return created[0]


def _news_event(eid, published: dt.datetime, received: dt.datetime) -> dict:
    pub_s, recv_s = published.isoformat(timespec="seconds"), received.isoformat(timespec="seconds")
    return {
        "event_id": eid,
        "event_type": "NEWS",
        "source": "cnbc_top",
        "published_utc": pub_s,
        "received_utc": recv_s,
        "symbols": ["SOXL"],
        "payload": {"news_id": eid, "source": "cnbc_top", "published_utc": pub_s, "received_utc": recv_s, "title": "t"},
    }


def _signal_event(eid, trigger_type, ts: dt.datetime, bar_date: str | None = None) -> dict:
    s = ts.isoformat(timespec="seconds")
    # Non-news payloads carry no published_utc / received_utc keys (same as store.py ingest_* for these types).
    payload = {"symbol": "SOXL", "bar_utc": s}
    if trigger_type == "KLINE_ALERT":
        # store.ingest_kline_alert_event always writes bar_date (the alert's daily bar): default = last closed session.
        payload["bar_date"] = bar_date or calendar.latest_closed_session(ts, grace_minutes=0).isoformat()
    return {
        "event_id": eid,
        "event_type": trigger_type,
        "source": "kline",
        "published_utc": s,
        "received_utc": s,
        "symbols": ["SOXL"],
        "payload": payload,
    }


def _expired_reason(res) -> str:
    rk = res["risk_checks"][-1]
    assert rk["decision_status"] == "EXPIRED", rk
    assert res["orders"] == [] and res["intents"] == []
    return " ".join(rk["reasons"])


def _approved(res):
    assert len(res["orders"]) == 1 and len(res["intents"]) == 1, res["risk_checks"]
    o = res["orders"][0]
    assert (o["order_type"], o["tif"]) == ("LMT", "DAY")


# ---------------------------------------------------------------- news


def test_news_deferred_once_within_age_limit_is_accepted(tmp_path):
    cfg, clock = _cfg(), _Clock()
    pub = dt.datetime(2026, 12, 8, 12, 0, tzinfo=UTC)  # 07:00 ET
    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        reval = _defer(store, cfg, clock, pub + dt.timedelta(minutes=5), _news_event("n1", pub, pub), tmp_path)
        assert reval["payload"]["original_event_type"] == "NEWS"
        res = _evaluate(store, cfg, clock, dt.datetime(2026, 12, 8, 14, 31, tzinfo=UTC), reval, tmp_path=tmp_path)
        _approved(res)


def test_news_deferred_once_beyond_age_limit_is_expired(tmp_path):
    cfg, clock = _cfg(), _Clock()
    pub = dt.datetime(2026, 12, 7, 20, 0, tzinfo=UTC)  # 15:00 ET Mon, researched after the close
    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        reval = _defer(store, cfg, clock, dt.datetime(2026, 12, 7, 21, 30, tzinfo=UTC), _news_event("n2", pub, pub), tmp_path)
        res = _evaluate(store, cfg, clock, dt.datetime(2026, 12, 8, 14, 31, tzinfo=UTC), reval, tmp_path=tmp_path)
        assert "新聞距開盤已逾 18.5 小時" in _expired_reason(res)


@pytest.mark.parametrize("max_age_h", [16, 1000])
def test_news_deferred_twice_keeps_origin_and_expires(tmp_path, max_age_h):
    """B1: a REVALIDATE_RTH handled after the close is deferred again; origin NEWS and the news time must survive."""
    cfg, clock = _cfg(max_age_h=max_age_h), _Clock()
    pub = dt.datetime(2026, 12, 7, 22, 0, tzinfo=UTC)  # 17:00 ET Mon
    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        reval1 = _defer(store, cfg, clock, dt.datetime(2026, 12, 7, 22, 5, tzinfo=UTC), _news_event("n3", pub, pub), tmp_path)
        # The worker only reaches it after Tuesday's close -> deferred again to Wednesday.
        reval2 = _defer(store, cfg, clock, dt.datetime(2026, 12, 8, 21, 30, tzinfo=UTC), reval1, tmp_path)
        assert reval2["event_id"] != reval1["event_id"]
        assert reval2["payload"]["original_event_type"] == "NEWS"
        assert reval2["published_utc"] == pub.isoformat(timespec="seconds")
        assert reval2["payload"]["original_published_utc"] == pub.isoformat(timespec="seconds")
        assert reval2["payload"]["first_scheduled_rth_utc"] == reval1["payload"]["scheduled_rth_utc"]
        res = _evaluate(store, cfg, clock, dt.datetime(2026, 12, 9, 14, 31, tzinfo=UTC), reval2, tmp_path=tmp_path)
        reason = _expired_reason(res)
        if max_age_h == 16:
            assert "新聞距開盤已逾 40.5 小時" in reason
        else:  # age limit lifted: the first scheduled day (Tue) still expires it on Wed
            assert "跨過目標交易日" in reason


def test_news_sell_revalidation_beyond_age_limit_is_expired(tmp_path):
    cfg, clock = _cfg(), _Clock()
    pub = dt.datetime(2026, 12, 7, 20, 0, tzinfo=UTC)
    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        ev = _news_event("n4", pub, pub)
        ev["symbols"] = ["UPRO"]
        reval = _defer(
            store, cfg, clock, dt.datetime(2026, 12, 7, 21, 30, tzinfo=UTC), ev, tmp_path, action="SELL", symbol="UPRO", positions=[("UPRO", 30)]
        )
        res = _evaluate(
            store,
            cfg,
            clock,
            dt.datetime(2026, 12, 8, 14, 31, tzinfo=UTC),
            reval,
            action="SELL",
            symbol="UPRO",
            positions=[("UPRO", 30)],
            tmp_path=tmp_path,
        )
        assert "新聞距開盤已逾" in _expired_reason(res)


# ---------------------------------------------------------------- non-news origins

NON_NEWS = ["KLINE_ALERT", "MTF_SETUP", "KLINE_WATCH"]
AGE_LIMITED_NON_NEWS = ["MTF_SETUP", "KLINE_WATCH"]  # KLINE_ALERT has no age limit (see the KLINE_ALERT section)


@pytest.mark.parametrize("trigger_type", NON_NEWS)
def test_non_news_within_limit_same_day_is_accepted(tmp_path, trigger_type):
    cfg, clock = _cfg(), _Clock()
    ts = dt.datetime(2026, 12, 8, 13, 0, tzinfo=UTC)  # 08:00 ET pre-market
    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        reval = _defer(store, cfg, clock, ts, _signal_event(f"s1_{trigger_type}", trigger_type, ts), tmp_path)
        assert reval["payload"]["original_event_type"] == trigger_type
        res = _evaluate(store, cfg, clock, dt.datetime(2026, 12, 8, 14, 31, tzinfo=UTC), reval, tmp_path=tmp_path)
        _approved(res)


@pytest.mark.parametrize("trigger_type", AGE_LIMITED_NON_NEWS)
def test_non_news_beyond_age_limit_is_expired(tmp_path, trigger_type):
    """HEAD rule: age from the REVALIDATE row's received_utc (= deferral time) > 16h -> expired."""
    cfg, clock = _cfg(), _Clock()
    ts = dt.datetime(2026, 12, 7, 21, 30, tzinfo=UTC)  # 16:30 ET Mon
    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        reval = _defer(store, cfg, clock, ts, _signal_event(f"s2_{trigger_type}", trigger_type, ts), tmp_path)
        res = _evaluate(store, cfg, clock, dt.datetime(2026, 12, 8, 14, 31, tzinfo=UTC), reval, tmp_path=tmp_path)
        assert f"{trigger_type} 訊號距開盤已逾 17.0 小時" in _expired_reason(res)


@pytest.mark.parametrize("trigger_type", AGE_LIMITED_NON_NEWS)
def test_non_news_origin_time_survives_redeferral(tmp_path, trigger_type):
    """The deferral time resets on every re-queue; the stored origin time does not."""
    cfg, clock = _cfg(max_age_h=20), _Clock()
    ts = dt.datetime(2026, 12, 7, 23, 0, tzinfo=UTC)  # 18:00 ET Mon
    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        reval1 = _defer(store, cfg, clock, ts, _signal_event(f"s3_{trigger_type}", trigger_type, ts), tmp_path)
        reval2 = _defer(store, cfg, clock, dt.datetime(2026, 12, 8, 21, 30, tzinfo=UTC), reval1, tmp_path)
        assert reval2["payload"]["original_event_type"] == trigger_type
        assert reval2["payload"]["original_received_utc"] == ts.isoformat(timespec="seconds")
        reason = risk.revalidation_expiry_reason(reval2, dt.datetime(2026, 12, 8, 21, 31, tzinfo=UTC), 20)
        assert reason is not None and "訊號距開盤已逾 22.5 小時" in reason


@pytest.mark.parametrize("trigger_type", NON_NEWS)
def test_non_news_past_scheduled_day_is_expired(tmp_path, trigger_type):
    cfg, clock = _cfg(max_age_h=100), _Clock()
    ts = dt.datetime(2026, 12, 8, 13, 0, tzinfo=UTC)
    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        reval = _defer(store, cfg, clock, ts, _signal_event(f"s4_{trigger_type}", trigger_type, ts), tmp_path)
        res = _evaluate(store, cfg, clock, dt.datetime(2026, 12, 9, 14, 31, tzinfo=UTC), reval, tmp_path=tmp_path)
        assert "跨過目標交易日" in _expired_reason(res)


# ---------------------------------------------------------------- missing / unparseable timestamps -> fail closed


def _mutations():
    def no_head(ev):
        ev["published_utc"] = None
        ev["received_utc"] = None

    def no_sched(ev):
        ev["payload"].pop("scheduled_rth_utc", None)
        ev["payload"].pop("first_scheduled_rth_utc", None)

    def bad_sched(ev):
        ev["payload"]["scheduled_rth_utc"] = "not-a-time"

    def bad_time(ev):
        ev["published_utc"] = "garbage"

    def news_without_origin_time(ev):
        for k in risk.REVALIDATION_ORIGIN_TIME_KEYS:
            ev["payload"].pop(k, None)

    return {
        "no_head": (no_head, "缺少 published_utc"),
        "no_sched": (no_sched, "缺少 scheduled_rth_utc"),
        "bad_sched": (bad_sched, "scheduled_rth_utc 無法解析"),
        "bad_time": (bad_time, "無法解析"),
        "news_without_origin_time": (news_without_origin_time, "缺少原始新聞時間"),
    }


@pytest.mark.parametrize("trigger_type", ["NEWS", *NON_NEWS])
@pytest.mark.parametrize("case", list(_mutations()))
def test_missing_or_bad_timestamps_fail_closed(tmp_path, trigger_type, case):
    if case == "news_without_origin_time" and trigger_type != "NEWS":
        pytest.skip("origin-time requirement is NEWS-only; non-news falls back to the HEAD anchor")
    mutate, needle = _mutations()[case]
    cfg, clock = _cfg(), _Clock()
    ts = dt.datetime(2026, 12, 8, 13, 0, tzinfo=UTC)
    ev = _news_event(f"m_{case}", ts, ts) if trigger_type == "NEWS" else _signal_event(f"m_{case}_{trigger_type}", trigger_type, ts)
    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        reval = _defer(store, cfg, clock, ts, ev, tmp_path)
        # Sanity: unmodified it would be accepted at 14:31Z.
        assert risk.revalidation_expiry_reason(reval, dt.datetime(2026, 12, 8, 14, 31, tzinfo=UTC), 16) is None
        mutate(reval)
        res = _evaluate(store, cfg, clock, dt.datetime(2026, 12, 8, 14, 31, tzinfo=UTC), reval, tmp_path=tmp_path)
        assert needle in _expired_reason(res)


def test_legacy_revalidation_without_origin_type_gets_both_rules(tmp_path):
    """Rows enqueued before this change have no original_event_type and no news_id: unknown origin, both rules apply."""
    now = dt.datetime(2026, 12, 9, 14, 31, tzinfo=UTC)
    legacy = {
        "event_id": "ev_reval_legacy",
        "event_type": "REVALIDATE_RTH",
        "published_utc": None,
        "received_utc": "2026-12-08T13:00:00+00:00",
        "payload": {"scheduled_rth_utc": "2026-12-08T14:31:00+00:00"},
    }
    assert "跨過目標交易日" in risk.revalidation_expiry_reason(legacy, now, 1000)
    assert "距開盤已逾" in risk.revalidation_expiry_reason(legacy, now, 16)


# ---------------------------------------------------------------- off-hours BUY never MKT/OPG


@pytest.mark.parametrize("extended_hours", [False, True])
@pytest.mark.parametrize("trigger_type", ["NEWS", "KLINE_ALERT", "MTF_SETUP", "KLINE_WATCH", "POSITION_EXIT", "REVALIDATE_RTH"])
@pytest.mark.parametrize(
    "now",
    [
        dt.datetime(2026, 12, 8, 12, 0, tzinfo=UTC),  # PRE_MARKET
        dt.datetime(2026, 12, 8, 22, 0, tzinfo=UTC),  # AFTER_HOURS
        dt.datetime(2026, 12, 12, 15, 0, tzinfo=UTC),  # Saturday, CLOSED
    ],
)
def test_offhours_buy_never_mkt_opg(tmp_path, trigger_type, extended_hours, now):
    cfg, clock = _cfg(extended_hours=extended_hours), _Clock()
    s = (now - dt.timedelta(minutes=10)).isoformat(timespec="seconds")
    ev = {
        "event_id": f"ev_tbl_{trigger_type}",
        "event_type": trigger_type,
        "source": "test",
        "published_utc": s,
        "received_utc": s,
        "symbols": ["SOXL"],
        "payload": {"news_id": "x", "published_utc": s, "received_utc": s, "scheduled_rth_utc": s}
        if trigger_type in ("NEWS", "REVALIDATE_RTH")
        else {},
    }
    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        res = _evaluate(store, cfg, clock, now, ev, tmp_path=tmp_path)
        for o in res["orders"]:
            assert o["order_type"] != "MKT" and o["tif"] != "OPG"
        for i in res["intents"]:
            assert i.order_type != "MKT" and i.tif != "OPG"
        for rk in res["risk_checks"]:
            assert rk["execution_policy"] != "NEXT_SESSION_MOO"


# ---------------------------------------------------------------- KLINE_ALERT origin: no age limit, first scheduled day only


def _kline_reval(store, cfg, clock, defer_at: dt.datetime, eid: str, tmp_path, trigger_type="KLINE_ALERT") -> dict:
    reval = _defer(store, cfg, clock, defer_at, _signal_event(eid, trigger_type, defer_at), tmp_path)
    assert reval["payload"]["original_event_type"] == trigger_type
    return reval


def _no_new_revalidation(store, now: dt.datetime) -> None:
    assert [e for e in store.list_events_by_type("REVALIDATE_RTH") if settings.parse_utc(e["created_utc"]) == now] == []


def test_kline_alert_next_open_accepted_at_16_5h_with_fresh_quote(tmp_path):
    """Post-close daily alert (22:01Z) revalidated at 14:31Z next day = 16.5 h > 16 h: accepted, LMT from the live quote."""
    cfg, clock = _cfg(), _Clock()
    defer_at = dt.datetime(2026, 12, 7, 22, 1, tzinfo=UTC)
    now = dt.datetime(2026, 12, 8, 14, 31, tzinfo=UTC)
    assert (now - defer_at).total_seconds() / 3600 == 16.5 > cfg["intraday"]["pre_post_max_news_age_hours"]
    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        reval = _kline_reval(store, cfg, clock, defer_at, "k1", tmp_path)
        res = _evaluate(store, cfg, clock, now, reval, tmp_path=tmp_path)
        _approved(res)
        o, rk = res["orders"][0], res["risk_checks"][-1]
        assert rk["execution_policy"] == "INTRADAY_LMT"
        assert D(o["limit_price"]) == risk._limit_price("BUY", D("39.98"), D("40.00"), cfg["intraday"]["limit_slippage_bps"])
        assert rk["quote_snapshot"]["source"] == "ibkr_paper"
        assert res["intents"][0].quote_id.startswith("qt:SOXL:ibkr_paper:")


@pytest.mark.parametrize("trigger_type", AGE_LIMITED_NON_NEWS)
def test_other_signals_still_expire_at_16_5h(tmp_path, trigger_type):
    cfg, clock = _cfg(), _Clock()
    defer_at = dt.datetime(2026, 12, 7, 22, 1, tzinfo=UTC)
    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        reval = _kline_reval(store, cfg, clock, defer_at, f"o1_{trigger_type}", tmp_path, trigger_type=trigger_type)
        res = _evaluate(store, cfg, clock, dt.datetime(2026, 12, 8, 14, 31, tzinfo=UTC), reval, tmp_path=tmp_path)
        assert f"{trigger_type} 訊號距開盤已逾 16.5 小時" in _expired_reason(res)


def test_news_still_expires_at_16_5h(tmp_path):
    cfg, clock = _cfg(), _Clock()
    pub = dt.datetime(2026, 12, 7, 22, 1, tzinfo=UTC)
    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        reval = _defer(store, cfg, clock, pub, _news_event("n16", pub, pub), tmp_path)
        res = _evaluate(store, cfg, clock, dt.datetime(2026, 12, 8, 14, 31, tzinfo=UTC), reval, tmp_path=tmp_path)
        assert "新聞距開盤已逾 16.5 小時" in _expired_reason(res)


def _rth_open(d: dt.date) -> dt.datetime:
    return calendar.session_bounds_utc(d)[0]


@pytest.mark.parametrize("day", ["monday", "tuesday"])
def test_kline_alert_friday_evening_valid_monday_only(tmp_path, day):
    fri = dt.date(2026, 12, 11)
    assert fri.weekday() == 4 and calendar.is_trading_day(fri)
    mon = calendar.next_trading_day(fri)
    tue = calendar.next_trading_day(mon)
    assert (mon, tue) == (dt.date(2026, 12, 14), dt.date(2026, 12, 15))
    cfg, clock = _cfg(), _Clock()
    defer_at = dt.datetime(2026, 12, 11, 22, 0, tzinfo=UTC)
    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        reval = _kline_reval(store, cfg, clock, defer_at, f"kf_{day}", tmp_path)
        assert settings.parse_utc(reval["payload"]["scheduled_rth_utc"]).astimezone(settings.NY).date() == mon
        now = _rth_open(mon if day == "monday" else tue) + dt.timedelta(minutes=2)
        res = _evaluate(store, cfg, clock, now, reval, tmp_path=tmp_path)
        if day == "monday":  # ~64.5 h after the alert: no age limit for KLINE_ALERT
            _approved(res)
        else:
            assert "跨過目標交易日" in _expired_reason(res)


@pytest.mark.parametrize("which", ["first_day", "day_after"])
def test_kline_alert_pre_holiday_half_day(tmp_path, which):
    """Alert after the 12-24 early close; 12-25 is a holiday -> valid only on the next trading day (12-28)."""
    half = dt.date(2026, 12, 24)
    assert calendar.is_early_close(half) and not calendar.is_trading_day(dt.date(2026, 12, 25))
    first = calendar.next_trading_day(half)
    assert first == dt.date(2026, 12, 28)
    cfg, clock = _cfg(), _Clock()
    defer_at = calendar.session_bounds_utc(half)[1] + dt.timedelta(minutes=30)
    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        reval = _kline_reval(store, cfg, clock, defer_at, f"kh_{which}", tmp_path)
        assert settings.parse_utc(reval["payload"]["scheduled_rth_utc"]).astimezone(settings.NY).date() == first
        day = first if which == "first_day" else calendar.next_trading_day(first)
        res = _evaluate(store, cfg, clock, _rth_open(day) + dt.timedelta(minutes=2), reval, tmp_path=tmp_path)
        if which == "first_day":
            _approved(res)
        else:
            assert "跨過目標交易日" in _expired_reason(res)


@pytest.mark.parametrize("when", ["in_rth", "after_early_close"])
def test_kline_alert_revalidated_on_half_day(tmp_path, when):
    """Alert after the 12-23 close is scheduled for the 12-24 half day: valid in its RTH, EXPIRED after the early close."""
    half = dt.date(2026, 12, 24)
    assert calendar.is_early_close(half)
    cfg, clock = _cfg(), _Clock()
    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        reval = _kline_reval(store, cfg, clock, dt.datetime(2026, 12, 23, 21, 30, tzinfo=UTC), f"kd_{when}", tmp_path)
        assert settings.parse_utc(reval["payload"]["scheduled_rth_utc"]).astimezone(settings.NY).date() == half
        open_utc, close_utc = calendar.session_bounds_utc(half)
        now = open_utc + dt.timedelta(minutes=2) if when == "in_rth" else close_utc + dt.timedelta(minutes=30)
        res = _evaluate(store, cfg, clock, now, reval, tmp_path=tmp_path)
        if when == "in_rth":
            _approved(res)
        else:
            assert res["deferred"] is False
            assert "不得再次延後" in _expired_reason(res)
            _no_new_revalidation(store, now)


@pytest.mark.parametrize("extended_hours", [False, True])
@pytest.mark.parametrize("action", ["BUY", "SELL"])
@pytest.mark.parametrize(
    "now",
    [
        dt.datetime(2026, 12, 8, 13, 0, tzinfo=UTC),  # pre-market of the scheduled day (early)
        dt.datetime(2026, 12, 8, 21, 30, tzinfo=UTC),  # after the scheduled day's close
        dt.datetime(2026, 12, 12, 15, 0, tzinfo=UTC),  # Saturday
    ],
)
def test_kline_alert_second_deferral_rejected(tmp_path, extended_hours, action, now):
    """Handled outside RTH: EXPIRED, not re-queued, and never an extended-hours order."""
    cfg, clock = _cfg(extended_hours=extended_hours), _Clock()
    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        reval = _kline_reval(store, cfg, clock, dt.datetime(2026, 12, 7, 22, 0, tzinfo=UTC), "k2", tmp_path)
        res = _evaluate(store, cfg, clock, now, reval, action=action, symbol="UPRO", positions=[("UPRO", 30)], tmp_path=tmp_path)
        assert res["deferred"] is False
        assert "不得再次延後" in _expired_reason(res)
        _no_new_revalidation(store, now)


def test_kline_alert_early_in_rth_before_schedule_rejected(tmp_path):
    """Processed in RTH but before scheduled_rth_utc (open + revalidate_delay_seconds): no order."""
    cfg, clock = _cfg(), _Clock()
    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        reval = _kline_reval(store, cfg, clock, dt.datetime(2026, 12, 7, 22, 0, tzinfo=UTC), "k3", tmp_path)
        sched = settings.parse_utc(reval["payload"]["scheduled_rth_utc"])
        assert sched == dt.datetime(2026, 12, 8, 14, 31, tzinfo=UTC)
        res = _evaluate(store, cfg, clock, sched - dt.timedelta(seconds=30), reval, tmp_path=tmp_path)
        assert "早於排程時間" in _expired_reason(res)
        assert risk.revalidation_expiry_reason(reval, sched, 16) is None


@pytest.mark.parametrize("case", ["no_sched", "bad_sched", "bad_first_sched"])
def test_kline_alert_missing_or_bad_schedule_rejected(tmp_path, case):
    cfg, clock = _cfg(), _Clock()
    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        reval = _kline_reval(store, cfg, clock, dt.datetime(2026, 12, 7, 22, 0, tzinfo=UTC), f"k4_{case}", tmp_path)
        if case == "no_sched":
            reval["payload"].pop("scheduled_rth_utc", None)
            reval["payload"].pop("first_scheduled_rth_utc", None)
        elif case == "bad_sched":
            reval["payload"]["scheduled_rth_utc"] = "not-a-time"
        else:
            reval["payload"]["first_scheduled_rth_utc"] = "not-a-time"
        res = _evaluate(store, cfg, clock, dt.datetime(2026, 12, 8, 14, 32, tzinfo=UTC), reval, tmp_path=tmp_path)
        assert "scheduled_rth_utc" in _expired_reason(res)


# ---------------------------------------------------------------- KLINE_ALERT bar_date: first session after the bar only


def _kline_event(eid: str, bar_date, ts: dt.datetime) -> dict:
    ev = _signal_event(eid, "KLINE_ALERT", ts)
    if bar_date is None:
        ev["payload"].pop("bar_date", None)
    else:
        ev["payload"]["bar_date"] = bar_date
    return ev


def _no_order_and_not_deferred(store, res, now: dt.datetime) -> str:
    assert res["deferred"] is False
    reason = _expired_reason(res)
    _no_new_revalidation(store, now)
    assert store.list_orders() == []
    return reason


def test_kline_alert_friday_bar_first_evaluated_tuesday_premarket_expired(tmp_path):
    """A Friday-bar alert that sat PENDING (worker down / retried / redo) and is first evaluated Tuesday pre-market:
    the next open (Tue) is past the only valid session (Mon) -> EXPIRED, never deferred, no order."""
    cfg, clock = _cfg(), _Clock()
    now = dt.datetime(2026, 12, 15, 12, 0, tzinfo=UTC)  # Tue 07:00 ET
    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        res = _evaluate(store, cfg, clock, now, _kline_event("kb_tue", "2026-12-11", now), tmp_path=tmp_path)
        reason = _no_order_and_not_deferred(store, res, now)
        assert "2026-12-14" in reason and "不延後" in reason


def test_kline_alert_friday_bar_first_evaluated_monday_premarket_deferred_and_accepted(tmp_path):
    cfg, clock = _cfg(), _Clock()
    now = dt.datetime(2026, 12, 14, 12, 0, tzinfo=UTC)  # Mon 07:00 ET
    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        reval = _defer(store, cfg, clock, now, _kline_event("kb_mon", "2026-12-11", now), tmp_path)
        assert reval["payload"]["bar_date"] == "2026-12-11"
        _approved(_evaluate(store, cfg, clock, _rth_open(dt.date(2026, 12, 14)) + dt.timedelta(minutes=2), reval, tmp_path=tmp_path))


@pytest.mark.parametrize("day", ["monday", "tuesday"])
def test_kline_alert_friday_bar_deferred_friday_evening(tmp_path, day):
    cfg, clock = _cfg(), _Clock()
    defer_at = dt.datetime(2026, 12, 11, 22, 0, tzinfo=UTC)  # Fri 17:00 ET
    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        reval = _defer(store, cfg, clock, defer_at, _kline_event(f"kbf_{day}", "2026-12-11", defer_at), tmp_path)
        d = dt.date(2026, 12, 14) if day == "monday" else dt.date(2026, 12, 15)
        res = _evaluate(store, cfg, clock, _rth_open(d) + dt.timedelta(minutes=2), reval, tmp_path=tmp_path)
        if day == "monday":
            _approved(res)
        else:
            _expired_reason(res)


def test_kline_alert_revalidation_scheduled_past_bar_session_expired(tmp_path):
    """A REVALIDATE_RTH row scheduled for Tuesday (deferred before this rule existed) of a Friday-bar alert: the
    scheduled-day checks pass on Tuesday, the bar_date rule alone expires it."""
    cfg, clock = _cfg(), _Clock()
    defer_at = dt.datetime(2026, 12, 14, 22, 0, tzinfo=UTC)  # Mon 17:00 ET: Monday-bar alert -> Tuesday
    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        reval = _defer(store, cfg, clock, defer_at, _kline_event("kb_legacy", "2026-12-14", defer_at), tmp_path)
        now = _rth_open(dt.date(2026, 12, 15)) + dt.timedelta(minutes=2)
        assert risk.revalidation_expiry_reason(reval, now, 16) is None
        reval["payload"]["bar_date"] = "2026-12-11"  # the alert really came from Friday's bar
        reason = _expired_reason(_evaluate(store, cfg, clock, now, reval, tmp_path=tmp_path))
        assert "2026-12-11" in reason and "2026-12-14" in reason


@pytest.mark.parametrize("bad", [None, "", "not-a-date", "2026/12/11", 20261211, "2026-12-16"])
def test_kline_alert_missing_bad_or_future_bar_date_expired_at_deferral(tmp_path, bad):
    cfg, clock = _cfg(), _Clock()
    now = dt.datetime(2026, 12, 11, 22, 0, tzinfo=UTC)  # Fri 17:00 ET
    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        res = _evaluate(store, cfg, clock, now, _kline_event(f"kb_bad_{bad}", bad, now), tmp_path=tmp_path)
        assert "bar_date" in _no_order_and_not_deferred(store, res, now)


@pytest.mark.parametrize("bad", [None, "not-a-date", "2026-12-16"])
def test_kline_alert_missing_bad_or_future_bar_date_expired_at_revalidation(tmp_path, bad):
    cfg, clock = _cfg(), _Clock()
    defer_at = dt.datetime(2026, 12, 14, 22, 0, tzinfo=UTC)
    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        reval = _defer(store, cfg, clock, defer_at, _kline_event(f"kbr_{bad}", "2026-12-14", defer_at), tmp_path)
        if bad is None:
            reval["payload"].pop("bar_date")
        else:
            reval["payload"]["bar_date"] = bad
        res = _evaluate(store, cfg, clock, _rth_open(dt.date(2026, 12, 15)) + dt.timedelta(minutes=2), reval, tmp_path=tmp_path)
        assert "bar_date" in _expired_reason(res)


@pytest.mark.parametrize(
    "first_eval, expect",
    [
        (dt.datetime(2026, 11, 25, 22, 0, tzinfo=UTC), "deferred"),  # Wed 17:00 ET, bar day
        (dt.datetime(2026, 11, 26, 15, 0, tzinfo=UTC), "deferred"),  # Thanksgiving (closed)
        (dt.datetime(2026, 11, 28, 15, 0, tzinfo=UTC), "expired"),  # Saturday: next open Mon 11-30 > half day 11-27
    ],
)
def test_kline_alert_holiday_then_half_day(tmp_path, first_eval, expect):
    """Bar 11-25, 11-26 holiday: the only valid session is the 11-27 half day (exchange calendar)."""
    half = dt.date(2026, 11, 27)
    assert not calendar.is_trading_day(dt.date(2026, 11, 26)) and calendar.is_early_close(half)
    cfg, clock = _cfg(), _Clock()
    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        ev = _kline_event(f"kh_{first_eval:%d%H}", "2026-11-25", first_eval)
        if expect == "expired":
            res = _evaluate(store, cfg, clock, first_eval, ev, tmp_path=tmp_path)
            assert "2026-11-27" in _no_order_and_not_deferred(store, res, first_eval)
            return
        reval = _defer(store, cfg, clock, first_eval, ev, tmp_path)
        assert settings.parse_utc(reval["payload"]["scheduled_rth_utc"]).astimezone(settings.NY).date() == half
        _approved(_evaluate(store, cfg, clock, _rth_open(half) + dt.timedelta(minutes=2), reval, tmp_path=tmp_path))
        # the same row on the next session (Mon 11-30) is EXPIRED
        later = _rth_open(dt.date(2026, 11, 30)) + dt.timedelta(minutes=2)
        assert risk.revalidation_expiry_reason(reval, later, 16) is not None


def test_kline_alert_bar_date_survives_requeue_and_redo(tmp_path):
    cfg, clock = _cfg(), _Clock()
    defer_at = dt.datetime(2026, 12, 11, 22, 0, tzinfo=UTC)
    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        ev = _kline_event("kb_keep", "2026-12-11", defer_at)
        reval = _defer(store, cfg, clock, defer_at, ev, tmp_path)
        assert reval["payload"]["bar_date"] == "2026-12-11"
        for orig in (ev, reval):
            orig = {**orig, "headline": "h", "source": orig.get("source") or "kline"}
            ok, redo_id = store.enqueue_redo_event(
                original_event=orig,
                research_id=f"res_redo_{orig['event_id']}",
                blocked_reason="test",
                now_utc=dt.datetime(2026, 12, 15, 12, 0, tzinfo=UTC),
                market_session="PRE_MARKET",
            )
            assert ok
            redo = store.find_event_by_dedupe(store.redo_dedupe_key(f"res_redo_{orig['event_id']}"))
            assert redo["event_id"] == redo_id and redo["payload"]["bar_date"] == "2026-12-11"
            # the Tuesday redo is rejected by the bar_date rule (never deferred, never traded)
            now = dt.datetime(2026, 12, 15, 12, 5, tzinfo=UTC)
            res = _evaluate(store, cfg, clock, now, redo, tmp_path=tmp_path)
            assert res["orders"] == [] and res["deferred"] is False
            assert res["risk_checks"][-1]["decision_status"] == "EXPIRED"


# ---------------------------------------------------------------- KLINE_ALERT first evaluated during RTH: bar_date rule


def _rth(d: dt.date, minutes: int = 5) -> dt.datetime:
    return _rth_open(d) + dt.timedelta(minutes=minutes)


def _rth_kline(tmp_path, bar_date, now: dt.datetime, tag: str, action="BUY", positions=()):
    cfg, clock = _cfg(), _Clock()
    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        ev = _kline_event(f"krth_{tag}", bar_date, now)
        res = _evaluate(store, cfg, clock, now, ev, action=action, positions=positions, tmp_path=tmp_path)
        assert calendar.session_info(now)["session"] == "RTH"
        return res


def test_rth_kline_alert_next_session_after_bar_accepted(tmp_path):
    """Monday-bar alert evaluated Tuesday RTH = the first session after the bar: LMT/DAY order."""
    res = _rth_kline(tmp_path, "2026-12-14", _rth(dt.date(2026, 12, 15)), "ok")
    _approved(res)


def test_rth_kline_alert_stale_bar_expired(tmp_path):
    """A Friday-bar alert that sat PENDING and is first evaluated Tuesday RTH (valid session was Monday)."""
    res = _rth_kline(tmp_path, "2026-12-11", _rth(dt.date(2026, 12, 15)), "stale")
    assert res["deferred"] is False
    reason = _expired_reason(res)
    assert "2026-12-14" in reason and "2026-12-15" in reason


def test_rth_kline_alert_same_day_bar_expired(tmp_path):
    """bar_date == today's NY date cannot come from the scanner in RTH (bars only up to a session closed >= 1 h ago)."""
    res = _rth_kline(tmp_path, "2026-12-15", _rth(dt.date(2026, 12, 15)), "today")
    assert "2026-12-16" in _expired_reason(res)


@pytest.mark.parametrize("bad", [None, "", "not-a-date", "2026/12/14", 20261214, "2026-12-16"])
def test_rth_kline_alert_missing_bad_or_future_bar_date_expired(tmp_path, bad):
    res = _rth_kline(tmp_path, bad, _rth(dt.date(2026, 12, 15)), f"bad_{bad}")
    assert "bar_date" in _expired_reason(res)


def test_rth_kline_alert_stale_bar_sell_unchanged(tmp_path):
    """SELL handling is not touched: a held fund can still be sold on a stale-bar alert in RTH."""
    res = _rth_kline(tmp_path, "2026-12-11", _rth(dt.date(2026, 12, 15)), "sell", action="SELL", positions=(("SOXL", 100),))
    assert len(res["orders"]) == 1 and res["orders"][0]["action"] == "SELL"


def test_rth_kline_alert_half_day_session_after_holiday(tmp_path):
    """Bar 11-25, 11-26 holiday: the 11-27 half day (closes 13:00 ET) is the first session after the bar."""
    half = dt.date(2026, 11, 27)
    assert not calendar.is_trading_day(dt.date(2026, 11, 26)) and calendar.is_early_close(half)
    _approved(_rth_kline(tmp_path, "2026-11-25", _rth(half), "half_ok"))
    # the holiday-adjacent bar is too old on the following Monday
    (tmp_path / "m").mkdir()
    res = _rth_kline(tmp_path / "m", "2026-11-25", _rth(dt.date(2026, 11, 30)), "half_mon")
    assert "2026-11-27" in _expired_reason(res)


def test_rth_kline_alert_post_holiday_and_weekend_sessions(tmp_path):
    """Friday 12-11 bar -> Monday 12-14 only (weekend skipped); the same alert on Tuesday is EXPIRED."""
    _approved(_rth_kline(tmp_path, "2026-12-11", _rth(dt.date(2026, 12, 14)), "mon_ok"))
    (tmp_path / "t").mkdir()
    res = _rth_kline(tmp_path / "t", "2026-12-11", _rth(dt.date(2026, 12, 15)), "mon_tue")
    assert "2026-12-14" in _expired_reason(res)
