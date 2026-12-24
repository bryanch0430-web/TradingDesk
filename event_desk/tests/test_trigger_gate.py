"""Trigger policy v5: the gate, the hourly review, queue order and the BUY commission limit.

Offline only: tmp SQLite, a fake clock, a fake executor and fake research (no network, no LLM, no gateway)."""

from __future__ import annotations

import datetime as dt
import inspect
import json
from decimal import Decimal

import pytest

from event_desk import agent, practice, risk, settings, shadow, trigger_gate, worker
from event_desk import store as store_mod
from event_desk.market_data import MarketDataService
from event_desk.tests import test_kline_watches as kw
from event_desk.tests import test_phase1_lease_gate as lg
from event_desk.tests import test_phase4_wave2_caps as caps
from event_desk.tests import test_practice as pr
from event_desk.tests.test_old_news import _Ex, _pos

UTC = dt.timezone.utc
NOW = dt.datetime(2026, 12, 22, 15, 5, tzinfo=UTC)  # Tuesday 10:05 New York


@pytest.fixture
def desk(tmp_path):
    made = []

    def make(positions=(), status="CONNECTED", now=NOW, **pol):
        cfg = lg._cfg()
        cfg["trigger_policy"] = {**cfg["trigger_policy"], **pol}
        clock = lg._Clock(now)
        st = store_mod.DeskStore(tmp_path / f"g{len(made)}.db")
        ex = _Ex(positions if isinstance(positions, Exception) else list(positions), status, clock)
        w = worker.DeskWorker(cfg=cfg, store=st, market_data=MarketDataService(store=st), executor=ex, llm_caller=lambda *a, **k: "{}", clock=clock)
        made.append(st)
        return w, st, clock

    yield make
    for st in made:
        st.close()


def _add(st, eid, kind="NEWS", *, source="finnhub:Yahoo", symbols=("SOXL", "SOXS"), payload=None, replay=0, age_min=5, now=NOW):
    t = (now - dt.timedelta(minutes=age_min)).isoformat(timespec="seconds")
    st._conn.execute(
        """INSERT INTO events (event_id, event_type, source, dedupe_key, published_utc, received_utc, market_session,
           symbols_json, headline, payload_json, status, deferred_until_utc, replay_mode, created_utc, updated_utc)
           VALUES (?, ?, ?, ?, ?, ?, 'RTH', ?, ?, ?, 'PENDING', NULL, ?, ?, ?)""",
        (eid, kind, source, eid, t, t, json.dumps(list(symbols)), f"headline {eid}", json.dumps(payload or {}), replay, t, t),
    )


def _state(st, eid):
    ev = st.get_event(eid)
    return ev["status"], ev.get("error")


# ---- the gate -------------------------------------------------------------------------------------------------------


def test_weak_triggers_wait_and_say_why(desk):
    w, st, _ = desk()
    _add(st, "media")
    _add(st, "candle", "KLINE_ALERT", source="kline")
    _add(st, "bounce", "MTF_SETUP", payload={"setup_code": "MTF_RSI_BULL_DIV"})
    assert w.gate_weak_triggers_once() == 3
    assert _state(st, "media") == ("EXPIRED_BACKLOG", "gate:media_news")
    assert _state(st, "candle") == ("EXPIRED_BACKLOG", "gate:candle_alert")
    assert _state(st, "bounce") == ("EXPIRED_BACKLOG", "gate:counter_trend_setup")


@pytest.mark.parametrize(
    ("kind", "kw"),
    [
        ("NEWS", {"source": "fed_press"}),
        ("NEWS", {"payload": {"transport": "push"}}),
        ("NEWS", {"payload": {"redo_of_event_id": "x"}}),
        ("NEWS", {"replay": 1}),
        ("MTF_SETUP", {"payload": {"setup_code": "MTF_PULLBACK_LONG"}}),
        ("KLINE_WATCH", {}),
        ("POSITION_EXIT", {}),
        ("REVALIDATE_RTH", {}),
    ],
)
def test_strong_triggers_go_straight_to_the_ai(desk, kind, kw):
    w, st, _ = desk()
    _add(st, "e", kind, **kw)
    assert w.gate_weak_triggers_once() == 0
    assert _state(st, "e")[0] == "PENDING"


@pytest.mark.parametrize("kind", ["NEWS", "KLINE_ALERT", "MTF_SETUP"])
def test_anything_about_a_held_fund_goes_straight_to_the_ai(desk, kind):
    w, st, _ = desk(positions=[_pos("SOXL")])
    _add(st, "e", kind)
    assert w.gate_weak_triggers_once() == 0


@pytest.mark.parametrize(("positions", "status"), [((), "DISCONNECTED"), (RuntimeError("gateway"), "CONNECTED")])
def test_unknown_holdings_hold_nothing_back(desk, positions, status):
    w, st, _ = desk(positions=positions, status=status)
    _add(st, "e")
    assert w.gate_weak_triggers_once() == 0
    assert _state(st, "e")[0] == "PENDING"


@pytest.mark.parametrize("pol", [{"enabled": False}, {"review_times_et": []}, {"review_times_et": ["25:00"]}, {"digest_max_items": 0}])
def test_without_a_review_to_come_nothing_is_held_back(desk, pol):
    w, st, _ = desk(**pol)
    _add(st, "e")
    assert w.gate_weak_triggers_once() == 0
    assert w.scan_scheduled_review_once() is None


def test_a_claimed_event_is_left_alone(desk):
    w, st, clock = desk()
    _add(st, "e")
    st.claim_next_pending_event(clock())
    assert st.gate_events({"e": "media_news"}, clock()) == 0
    assert _state(st, "e")[0] == "PROCESSING"


# ---- the hourly review ----------------------------------------------------------------------------------------------


def test_the_review_carries_what_was_held_back_and_runs_once_per_slot(desk):
    w, st, _ = desk()
    _add(st, "a", symbols=["FAS", "FAZ"], payload={"news_id": "n1abc", "title": "Bank news"})
    _add(st, "b", symbols=["FAS"], payload={"news_id": "n2abc", "title": "bank NEWS"})  # same story, other feed
    w.gate_weak_triggers_once()
    ev = st.get_event(w.scan_scheduled_review_once())
    assert ev["event_type"] == "SCHEDULED_REVIEW" and ev["payload"]["slot_et"] == "2026-12-22 10:00"
    items = ev["payload"]["digest"]["items"]
    assert len(items) == 1 and items[0]["id"] in ("n1abc", "n2abc") and items[0]["age_minutes"] == 5
    assert ev["symbols"][0] == "FAS" and len(ev["symbols"]) == 22  # most named first, then every fund
    assert w.scan_scheduled_review_once() is None


def test_the_next_review_only_shows_what_is_new(desk):
    w, st, clock = desk()
    _add(st, "a", payload={"title": "first"})
    w.gate_weak_triggers_once()
    assert w.scan_scheduled_review_once()
    clock.now = NOW + dt.timedelta(hours=1)
    assert w.scan_scheduled_review_once() is None  # nothing new and nothing held: no AI call
    _add(st, "b", payload={"title": "second"}, now=clock())
    w.gate_weak_triggers_once()
    items = st.get_event(w.scan_scheduled_review_once())["payload"]["digest"]["items"]
    assert [i["text"] for i in items] == ["second"]


def test_a_friday_evening_candle_alert_reaches_mondays_review_but_old_headlines_do_not(desk):
    friday = dt.datetime(2026, 12, 18, 21, 30, tzinfo=UTC)
    w, st, clock = desk(now=friday)
    _add(st, "alert", "KLINE_ALERT", payload={"title": "SMA50 cross"}, now=friday)
    _add(st, "news", payload={"title": "stale"}, now=friday)
    w.gate_weak_triggers_once()
    clock.now = dt.datetime(2026, 12, 21, 15, 1, tzinfo=UTC)
    _add(st, "fresh", payload={"title": "fresh"}, now=clock.now)
    w.gate_weak_triggers_once()
    items = st.get_event(w.scan_scheduled_review_once())["payload"]["digest"]["items"]
    assert [i["text"] for i in items] == ["SMA50 cross", "fresh"]


def test_the_review_runs_through_the_agent_and_sets_a_watch(desk):
    """The whole path with a scripted AI: 22 funds in, a watch and two decisions out."""
    w, st, clock = desk()
    _add(st, "a", symbols=["FAS", "FAZ"], payload={"news_id": "n1abc", "title": "Bank news"})
    w.gate_weak_triggers_once()
    ev = st.get_event(w.scan_scheduled_review_once())
    md = MarketDataService(store=st, daily_bars_override={e.symbol: kw._daily_bars(e.symbol) for e in w.cfg["etfs"]})
    snap = {"source": "ibkr_paper", "account": "DU****567", "account_exact": "DU1234567", "port": 4002, "readonly_only": False,
            "positions": [], "taken_utc": clock().isoformat(timespec="seconds"), "values": {"NetLiquidation": "100000", "AvailableFunds": "50000"}}
    hold = {"action": "HOLD", "size_pct": 0, "holding_days": 1, "stop_pct": 0, "conviction": 0.4,
            "evidence": ["watch"], "rationale": "wait"}
    watch = {"symbol": "FAS", "timeframe": "5m", "condition": "BREAK_HIGH", "target_price": "120.5", "ttl_hours": 4, "note": "uptrend"}
    final = {"outcome": "HOLD", "market_view": "Quiet.", "decisions": [{"symbol": "FAS", **hold}, {"symbol": "UPRO", **hold}],
             "no_trade_reason": "waiting"}
    replies, prompts = iter([{"tool": "set_kline_watch", "args": watch, "why": "x"}, {"final": final}]), []

    def ai(_system, user):
        prompts.append(user)
        return {"text": json.dumps(next(replies)), "models": ["claude-sonnet-5-5"]}

    res = agent.run_research(event=ev, store=st, market_data=md, holdings_snapshot=snap, cfg=w.cfg, caller=ai, clock=clock)
    assert res["status"] == "OK", res.get("errors")
    assert "Bank news" in prompts[0]
    active = st.list_kline_watches(status="ACTIVE")
    assert [(a["symbol"], a["source_research_id"]) for a in active] == [("FAS", res["research_id"])]
    assert {d["symbol"]: d["action"] for d in res["decisions"]}["FAS"] == "HOLD"
    assert not any(d["action"] != "HOLD" for d in res["decisions"])


def test_a_buy_from_a_review_is_a_limit_order_in_the_session(tmp_path):
    out = caps.run(tmp_path / "a.db", [caps.buy()], event_type="SCHEDULED_REVIEW")
    assert out["risk"]["BUY"]["execution_policy"] == "INTRADAY_LMT" and len(out["placed"]) == 1


def test_a_held_fund_is_reviewed_even_without_news_and_comes_first(desk):
    w, st, _ = desk(positions=[_pos("TMV")])
    ev = st.get_event(w.scan_scheduled_review_once())
    assert ev["payload"]["held"] == ["TMV"] and ev["symbols"][0] == "TMV"


@pytest.mark.parametrize(
    ("utc", "slot"),
    [
        ("2026-12-22T14:59", None),  # 09:59
        ("2026-12-22T15:00", "2026-12-22 10:00"),
        ("2026-12-22T15:20", "2026-12-22 10:00"),
        ("2026-12-22T15:21", None),  # the desk came back too late: skipped, not caught up
        ("2026-12-22T20:10", "2026-12-22 15:00"),
        ("2026-12-24T17:00", "2026-12-24 12:00"),  # half day, closes 13:00
        ("2026-12-24T18:00", None),
        ("2026-12-25T15:00", None),  # holiday
        ("2026-12-26T15:00", None),  # Saturday
        ("2026-07-01T14:00", "2026-07-01 10:00"),  # summer time
    ],
)
def test_review_times_are_new_york_times_on_open_days(utc, slot):
    pol = trigger_gate.policy(settings.load())
    assert trigger_gate.due_slot(pol, dt.datetime.fromisoformat(utc).replace(tzinfo=UTC), 30) == slot


def test_excluded_symbols_never_reach_the_review():
    ev = {"event_type": "NEWS", "symbols": ["TQQQ"], "received_utc": NOW.isoformat(), "payload": {"title": "x"}}
    assert trigger_gate.digest([ev], NOW, 5)["items"] == []
    assert "TQQQ" not in trigger_gate.review_symbols(["TQQQ"], {"TQQQ": 3}, ["TQQQ", "UPRO"])


def test_the_prompt_explains_the_review():
    text = agent.event_system_prompt(25, 8, "PAPER_SUBMIT", 120)
    for needle in ("SCHEDULED_REVIEW trigger", "payload.digest", "set_kline_watch", "buy_refused_above_pct"):
        assert needle in text


# ---- queue order ----------------------------------------------------------------------------------------------------


def test_exits_then_watches_are_claimed_before_everything_else(desk):
    _, st, clock = desk()
    order = ["POSITION_EXIT", "KLINE_WATCH", "MTF_SETUP", "SCHEDULED_REVIEW", "KLINE_ALERT", "REVALIDATE_RTH", "NEWS"]
    for i, kind in enumerate(reversed(order)):  # the last in line arrived first
        _add(st, kind, kind, age_min=30 - i)
    assert [st.claim_next_pending_event(clock())["event_type"] for _ in order] == order


# ---- the BUY commission limit ---------------------------------------------------------------------------------------

CFG = {
    "trigger_policy": {"max_round_trip_commission_pct": 1.0},
    "profitability": {"commission_estimate_per_share": 0.005, "commission_estimate_per_order_min": 1.0},
}


@pytest.mark.parametrize(
    ("qty", "price", "refused"),
    [(2, "44.88", True), (4, "50", False), (3, "66.6", True), (1000, "0.5", True), (1000, "1.0", False)],
)
def test_a_buy_too_small_for_its_commission_is_refused(qty, price, refused):
    msg = practice.cost_refusal(None, CFG, qty, Decimal(price))
    assert (msg or "").startswith("BUY_COST_TOO_HIGH") is refused


def test_no_limit_means_no_check_and_a_bad_limit_refuses():
    assert practice.cost_refusal(None, {**CFG, "trigger_policy": {}}, 1, Decimal("1")) is None
    for bad in (0, -1, "x", True):
        cfg = {**CFG, "trigger_policy": {"max_round_trip_commission_pct": bad}}
        assert practice.cost_refusal(None, cfg, 100, Decimal("100")).startswith("BUY_COST_UNKNOWN")
    assert practice.cost_refusal({"practice": {}}, CFG, 100, Decimal("100")).startswith("BUY_COST_UNKNOWN")


def test_the_ai_is_told_the_limit():
    assert practice.trading_costs("1276.57", None, CFG, 25)["buy_refused_above_pct"] == "1.0"
    assert "buy_refused_above_pct" not in practice.trading_costs("1276.57", None, {**CFG, "trigger_policy": {}}, 25)


def _practice_order(path, proposals, limit=1.0, **kw):
    cfg = caps.make_cfg()
    cfg["trigger_policy"] = {**cfg.get("trigger_policy", {}), "max_round_trip_commission_pct": limit}
    return caps.run(path, proposals, cfg=cfg, before=lambda st: st.put_desk_run(pr._run_row()), **kw)


def test_the_limit_is_off_until_the_user_sets_it():
    assert practice.max_cost_pct(settings.load()) is None


def test_a_broken_cost_check_stops_only_the_buy(tmp_path, monkeypatch):
    monkeypatch.setattr(practice, "_fee_model", lambda *a: (_ for _ in ()).throw(RuntimeError("bug")))
    out = _practice_order(tmp_path / "a.db", [caps.buy(size=20), caps.sell()], snap=caps.make_snap(positions=[("SOXL", 1, 40)]))
    assert [p[:2] for p in out["placed"]] == [("SOXL", "SELL")]
    assert any("BUY_COST_UNKNOWN" in r for r in out["risk"]["BUY"]["reasons"])


def test_a_dear_order_is_not_sent_and_a_large_enough_one_is(tmp_path):
    """USD 1282 account at the 40.10 limit: 10% = 3 shares (1.66% commission), 20% = 6 shares (0.83%)."""
    small = _practice_order(tmp_path / "a.db", [caps.buy(size=10)], snap=pr._broker_snap())
    caps.assert_refused(small, "BUY_COST_TOO_HIGH")
    enough = _practice_order(tmp_path / "b.db", [caps.buy(size=20)], snap=pr._broker_snap())
    assert enough["placed"] == [("LABU", "BUY", 6, "desk:res_w2:LABU:BUY")]


def test_a_sell_is_never_refused_for_its_commission(tmp_path):
    out = _practice_order(tmp_path / "a.db", [caps.sell()], snap=caps.make_snap(positions=[("SOXL", 1, 40)]))
    assert out["placed"] == [("SOXL", "SELL", 1, "desk:res_w2:SOXL:SELL")]


def test_an_off_hours_sell_from_a_review_waits_for_the_open_like_other_entries():
    assert inspect.getsource(risk.evaluate_and_reserve).count('"KLINE_WATCH", "SCHEDULED_REVIEW")') == 2


# ---- the no-AI comparison -------------------------------------------------------------------------------------------


def test_the_rule_arm_still_sees_a_trigger_that_was_held_back(desk, tmp_path):
    w, st, _ = desk()
    _add(st, "e", payload={"mapped_etfs": ["SOXL"]})
    w.gate_weak_triggers_once()
    found = shadow._gated(tmp_path / "g0.db", None, None)
    assert [(g["trigger"], g["payload"]["mapped_etfs"], g["buys"]) for g in found] == [("NEWS", ["SOXL"], [])]
