"""SELL re-review marker (exit_incident.SELL_REVIEW_KEY): an AI SELL that was not executed for a retryable reason keeps
its exit incident eligible for one fresh AI review after the trigger clears (the LABU STOP_LOSS of 2026-12-18 whose
spread-rejected SELL was dropped 43 s later as CONDITION_CLEARED).

Offline only: tmp SQLite, a fake clock, fake quotes, fake research and a fake IB gateway (no network, no LLM)."""

from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal
from types import SimpleNamespace

import pytest

from event_desk import calendar, exits, ibkr, llm, risk, worker
from event_desk import exit_incident as xi
from event_desk import store as store_mod
from event_desk.data_freshness import Freshness
from event_desk.market_data import MarketDataService, Quote
from event_desk.tests import test_phase1_lease_gate as lg

UTC = dt.timezone.utc
D = Decimal
SYM = "LABU"
T0 = dt.datetime(2026, 12, 18, 16, 35, 28, tzinfo=UTC)  # Friday 11:35:28 New York: the LABU STOP_LOSS
CLOSE_T0 = dt.datetime(2026, 12, 18, 21, 0, tzinfo=UTC)
GOOD = {"kill_switch": False, "drawdown_halt": False, "lease_held": True}
WIDE = (D("93.73"), D("94.28"))  # 58.51 bps: the spread gate (50 bps) refuses; bid 93.73 <= stop 95
TIGHT = (D("93.99"), D("94.01"))  # 2.13 bps: a SELL passes
RECOVERED = (D("96.00"), D("96.02"))  # bid above the stop: no exit reason is true
KEY = xi.SELL_REVIEW_KEY


def _entry(day: dt.date) -> dict:
    return {
        "order_ref": f"desk:e1:{SYM}:BUY",
        "research_id": "e1",
        "entry_utc": dt.datetime.combine(day, dt.time(14, 35), UTC).isoformat(),
        "entry_price": "100",
        "stop_pct": 5.0,
        "holding_days": 20,
        "playbook": None,
    }


class Desk:
    """A worker with a paper executor double, an exit monitor on LABU (cost 100, stop 5 %) and scripted research."""

    def __init__(self, tmp_path, monkeypatch, *, start=T0, **incident):
        self.cfg = lg._cfg()
        self.cfg["profitability"]["eod_exit_minutes_before_close"] = 0
        self.cfg["profitability"]["default_take_profit_pct"] = 12.0
        self.cfg["exit_incidents"] = dict(incident)
        # fix C raised the SELL spread cap to 150 bps; these tests replay the 12-18 LABU rejection (58.51 bps) under
        # the cap it met then
        self.cfg.setdefault("intraday", {})["sell_max_spread_bps"] = 50
        self.clock = lg._Clock(start)
        self.bidask = WIDE
        self.qty: str | None = "10"
        self.tmp = tmp_path
        self.path = tmp_path / "sr.db"
        self.st = store_mod.DeskStore(self.path)
        self.md = MarketDataService(
            store=self.st, quote_fetcher=self._quote, daily_bars_override={e.symbol: lg._bars(px="96.00") for e in self.cfg["etfs"]}
        )
        self.ib = lg._MockIB()
        desk = self

        class _Ex(ibkr.PaperExecutor):
            def fetch_snapshot(self, probe_writable=False):
                return desk.snap()

        self.ex = _Ex(
            port=4002,
            expected_account="DU1234567",
            ib_factory=lambda: self.ib,
            clock=self.clock,
            kill_switch_path=tmp_path / "STOP_ORDERS",
            baseline_path=tmp_path / "baseline.json",
            cfg=self.cfg,
            wait_seconds=0,
        )
        self.w = worker.DeskWorker(
            cfg=self.cfg,
            store=self.st,
            market_data=self.md,
            executor=self.ex,
            llm_caller=lambda *_a, **_k: {"text": "{}", "models": ["m"]},
            clock=self.clock,
            kill_switch_path=tmp_path / "STOP_ORDERS",
            baseline_path=tmp_path / "baseline.json",
            lease_ttl_seconds=10**7,
        )
        self.w.acquire_lease()
        entry = _entry(start.date())
        monkeypatch.setattr(exits, "_latest_entry_for_symbol", lambda store, sym: dict(entry) if sym == SYM else None)
        self.decision = "SELL"
        self.status = "OK"
        self._n = 0
        monkeypatch.setattr(worker.agent, "run_research", lambda **k: self._research(k["event"]))

    def _quote(self, s):
        bid, ask = self.bidask
        return Quote(s, bid, ask, (bid + ask) / 2, self.clock(), "alpaca_iex", False, True, freshness=Freshness.LIVE)

    def _research(self, event: dict) -> dict:
        self._n += 1
        rid = f"res_{self._n}"
        now = self.clock()
        self.st.create_research_run(
            research_id=rid,
            event_id=event["event_id"],
            trigger_type=event["event_type"],
            trigger_source=str(event.get("source") or ""),
            as_of_utc=now,
            started_utc=now,
            provider="fake",
            model="fake",
            prompt_version="t",
            target_symbols=[SYM],
            trigger_snapshot={},
            holdings_snapshot={},
        )
        decisions = [] if self.decision is None else [{"symbol": SYM, "action": self.decision, "rationale": "test"}]
        iso = now.isoformat(timespec="seconds")
        return {"research_id": rid, "status": self.status, "started_utc": iso, "completed_utc": iso, "decisions": decisions, "tool_calls": []}

    def snap(self) -> dict:
        s = lg._snap(self.clock())
        s["positions"] = [{"symbol": SYM, "quantity": self.qty, "avg_cost": "100", "sec_type": "STK"}] if self.qty else []
        return s

    def at(self, t: dt.datetime) -> Desk:
        self.clock.now = t
        return self

    def poll(self, guards: dict | None = None, store=None) -> list[dict]:
        snap = self.snap()
        self.st.save_holdings_snapshot(snap)
        self.w.sync_exit_incidents(snap)
        return exits.check_position_exits(
            holdings_snapshot=snap, store=store or self.st, market_data=self.md, cfg=self.cfg, now_utc=self.clock(), guards=guards or GOOD
        )

    def process(self) -> dict:
        ev = self.st.claim_next_pending_event(
            self.clock(), worker_instance_id=self.w.worker_instance_id, lease_generation=self.w.current_lease_generation()
        )
        assert ev is not None, "no pending event"
        return self.w.process_event(ev)

    def inc(self) -> dict:
        incs = self.st.list_exit_incidents(symbol=SYM)
        assert incs, "no incident"
        return incs[0]

    def marker(self) -> dict | None:
        return self.inc().get(KEY)

    def spread_rejected_sell(self) -> None:
        """The LABU sequence at T0: STOP_LOSS drive, AI SELL, risk rejects it on the spread gate."""
        self.bidask = WIDE
        out = self.at(T0).poll()
        assert [e["reason_code"] for e in out] == ["STOP_LOSS"]
        res = self.process()
        assert res["orders"] == [] and not self.ib.placed
        (rk,) = [r for r in res["risk"]["risk_checks"] if r["action"] == "SELL"]
        assert rk["reject_code"] == risk.REJECT_SPREAD_TOO_WIDE


@pytest.fixture
def desk(tmp_path, monkeypatch):
    d = Desk(tmp_path, monkeypatch)
    yield d
    d.st.close()


def _redrives(out):
    return [e for e in out if e.get("redrive")]


# ---------------------------------------------------------------- (1)-(5) the LABU replay


def test_labu_replay_spread_rejected_sell_keeps_the_incident_open_after_the_price_recovers(desk):
    desk.spread_rejected_sell()
    inc = desk.inc()
    m = inc[KEY]
    assert inc["state"] == xi.TRIGGERED and inc["attempts"] == 1
    assert m["sell_review_session"] == "2026-12-18" and m["previous_exit_reason"] == "STOP_LOSS"
    assert m["execution_failure"] == xi.SR_SPREAD_TOO_WIDE and m["execution_detail"] == "spread 58.51 bps > 50 bps"
    assert m["previous_research_id"] == "res_1" and m["epoch_id"] == inc["epoch_id"]
    desk.bidask = RECOVERED
    assert desk.at(T0 + dt.timedelta(seconds=43)).poll() == []  # 43 s later: no longer CONDITION_CLEARED
    inc = desk.inc()
    assert inc["state"] == xi.TRIGGERED and inc["resolution"] is None and inc[KEY] == m


def test_no_redrive_at_599s_and_exactly_one_at_600s_carrying_the_previous_reason(desk):
    desk.spread_rejected_sell()
    desk.bidask = RECOVERED
    assert desk.at(T0 + dt.timedelta(seconds=599)).poll() == []
    before = desk.inc()
    out = desk.at(T0 + dt.timedelta(seconds=600)).poll()
    assert len(out) == 1 and out[0]["redrive"] is True and out[0]["sell_review_retry"] is True
    ev = desk.st.get_event(out[0]["event_id"])
    pl = ev["payload"]
    assert pl["reason_code"] == "STOP_LOSS" and pl["reason_codes"] == ["STOP_LOSS"] and llm.exit_reason_of(ev) == "STOP_LOSS"
    assert pl["sell_review_retry"] is True and pl[KEY]["execution_failure"] == xi.SR_SPREAD_TOO_WIDE
    assert ev["headline"].startswith("[出場重審 STOP_LOSS 原觸發已解除 #")  # not shown as a firing exit
    assert pl["redrive"] is True and pl["quantity"] == "10" and pl["mark_price"] == "96.00"
    assert pl["detail"] == (
        "EXIT RE-REVIEW — previous SELL not executed. Original trigger: STOP_LOSS. Previous AI decision: SELL at "
        "2026-12-18T16:35:28+00:00. Execution result: no order: risk rejected: spread 58.51 bps > 50 bps. The original "
        "trigger has cleared; the position is still open. The previous SELL is historical context, not an order "
        "authorization; decide SELL or HOLD on current information."
    )
    inc = desk.inc()
    # the re-drive records no reason: the per-date dedupe is exactly as before it
    assert inc["reasons_by_date"] == before["reasons_by_date"] == {"2026-12-18": ["STOP_LOSS"]}
    assert inc["drives_by_date"] == {"2026-12-18": 2} and inc["redrives_by_date"] == {"2026-12-18": 1}
    assert desk.at(T0 + dt.timedelta(seconds=601)).poll() == []  # the event is pending: no second one
    assert desk.at(T0 + dt.timedelta(seconds=1300)).poll() == []


def test_ai_hold_on_the_re_review_clears_the_marker_then_condition_cleared_as_today(desk):
    desk.spread_rejected_sell()
    desk.bidask = RECOVERED
    desk.at(T0 + dt.timedelta(seconds=600)).poll()
    desk.decision = "HOLD"
    t = T0 + dt.timedelta(seconds=620)
    desk.at(t).process()
    inc = desk.inc()
    assert inc["state"] == xi.HOLD_REASSESS and KEY not in inc
    raw = desk.st._conn.execute("SELECT drives_json FROM position_exit_incidents").fetchone()[0]
    assert KEY not in json.loads(raw)  # a cleared marker leaves the row as it was written before
    assert desk.at(t + dt.timedelta(seconds=1799)).poll() == []
    assert desk.inc()["state"] == xi.HOLD_REASSESS
    assert desk.at(t + dt.timedelta(seconds=1800)).poll() == []
    inc = desk.inc()
    assert inc["state"] == xi.RESOLVED and inc["resolution"] == xi.CONDITION_CLEARED


def test_ai_sell_on_the_re_review_takes_the_normal_risk_path(desk):
    desk.spread_rejected_sell()
    desk.bidask = RECOVERED
    desk.at(T0 + dt.timedelta(seconds=600)).poll()
    desk.bidask = TIGHT
    res = desk.at(T0 + dt.timedelta(seconds=620)).process()
    (order,) = res["orders"]
    assert order["action"] == "SELL" and order["order_type"] == "LMT" and order["tif"] == "DAY"
    (rk,) = [r for r in res["risk"]["risk_checks"] if r["action"] == "SELL"]
    assert rk["approved"] and rk["execution_policy"] == "INTRADAY_LMT"
    assert desk.ib.placed and desk.ib.placed[0][1].action == "SELL"
    inc = desk.inc()
    assert inc["state"] == xi.ORDER_WORKING and KEY not in inc and inc["last_order_ref"] == order["order_ref"]


# ---------------------------------------------------------------- (6)-(8)


def test_second_spread_rejection_keeps_the_marker_and_the_interval_and_cap_still_apply(tmp_path, monkeypatch):
    desk = Desk(tmp_path, monkeypatch, max_research_runs_per_day=3)
    desk.spread_rejected_sell()
    desk.bidask = RECOVERED
    t1 = T0 + dt.timedelta(seconds=600)
    assert len(desk.at(t1).poll()) == 1
    desk.bidask = WIDE
    desk.at(t1 + dt.timedelta(seconds=30)).process()
    inc = desk.inc()
    assert inc["state"] == xi.TRIGGERED and inc["attempts"] == 2
    assert inc[KEY]["execution_failure"] == xi.SR_SPREAD_TOO_WIDE and inc[KEY]["previous_research_id"] == "res_2"
    assert inc[KEY]["sell_review_requested_utc"] == (t1 + dt.timedelta(seconds=30)).isoformat()
    desk.bidask = RECOVERED
    assert desk.at(t1 + dt.timedelta(seconds=599)).poll() == []
    t2 = t1 + dt.timedelta(seconds=600)
    assert len(desk.at(t2).poll()) == 1  # third drive of the day (cap 3)
    desk.bidask = WIDE
    desk.at(t2 + dt.timedelta(seconds=30)).process()
    desk.bidask = RECOVERED
    assert desk.at(t2 + dt.timedelta(seconds=3600)).poll() == []  # daily cap reached: WAIT, never resolved
    inc = desk.inc()
    assert inc["state"] in (xi.TRIGGERED, xi.ESCALATED) and inc[KEY] and inc["resolution"] is None
    desk.st.close()


def test_a_reason_still_true_gives_one_ordinary_redrive_not_two(desk):
    desk.spread_rejected_sell()  # the price stays at the stop
    assert desk.at(T0 + dt.timedelta(seconds=599)).poll() == []
    out = desk.at(T0 + dt.timedelta(seconds=600)).poll()
    assert len(out) == 1 and out[0]["reason_code"] == "STOP_LOSS" and "sell_review_retry" not in out[0]
    pl = desk.st.get_event(out[0]["event_id"])["payload"]
    assert "sell_review_retry" not in pl and KEY not in pl and pl["detail"].startswith("現價 93.73")
    assert desk.st.get_event(out[0]["event_id"])["headline"].startswith("[風控出場 STOP_LOSS 重試 #")


def test_trigger_clears_with_no_prior_sell_resolves_condition_cleared_as_today(desk):
    desk.status = "FAILED"
    desk.decision = None
    desk.at(T0).poll()
    desk.process()
    inc = desk.inc()
    assert inc["state"] == xi.TRIGGERED and KEY not in inc
    desk.bidask = RECOVERED
    assert desk.at(T0 + dt.timedelta(seconds=43)).poll() == []
    inc = desk.inc()
    assert inc["state"] == xi.RESOLVED and inc["resolution"] == xi.CONDITION_CLEARED


# ---------------------------------------------------------------- (9)-(11), (22) orders that end


def _working_sell(desk) -> str:
    desk.bidask = TIGHT
    desk.at(T0).poll()
    res = desk.process()
    (order,) = res["orders"]
    assert desk.inc()["state"] == xi.ORDER_WORKING
    return order["order_ref"]


def _end(desk, ref, *, status, cancel_reason, filled, at):
    desk.st._conn.execute(
        "UPDATE orders SET status = ?, cancel_reason = ?, filled_qty = ?, completed_utc = ? WHERE order_ref = ?",
        (status, cancel_reason, filled, at.isoformat(), ref),
    )


@pytest.mark.parametrize(
    "status, cancel_reason, filled, held, marker",
    [
        ("CANCELLED", ibkr.CANCEL_REASON_EXPIRED, 0, "10", True),  # (9) the desk's own TTL cancel, nothing filled
        ("EXPIRED", ibkr.CANCEL_REASON_EXPIRED, 0, "10", True),
        ("CANCELLED", ibkr.CANCEL_REASON_EXPIRED, 4, "6", False),  # (10) partly filled, then the TTL cancel
        ("RECONCILE_NOT_FOUND", ibkr.CANCEL_REASON_EXPIRED, 0, "10", False),  # (11) an end that is not a confirmed cancel
        ("CANCELLED", None, 0, "10", False),  # (22) a manual / broker cancel
        ("REJECTED", ibkr.CANCEL_REASON_EXPIRED, 0, "10", False),
        ("BLOCKED", None, 0, "10", False),
    ],
)
def test_order_end_sets_the_marker_only_for_a_desk_ttl_cancel_with_nothing_filled(desk, status, cancel_reason, filled, held, marker):
    ref = _working_sell(desk)
    _end(desk, ref, status=status, cancel_reason=cancel_reason, filled=filled, at=T0 + dt.timedelta(seconds=95))
    desk.qty = held
    desk.bidask = RECOVERED
    out = desk.at(T0 + dt.timedelta(seconds=100)).poll()
    inc = desk.inc()
    assert out == []
    if marker:
        m = inc[KEY]
        assert inc["state"] == xi.TRIGGERED and inc["attempts"] == 1
        assert m["execution_failure"] == xi.SR_ORDER_EXPIRED_UNFILLED and m["previous_exit_reason"] == "STOP_LOSS"
        assert m["previous_research_id"] == "res_1" and m["sell_review_session"] == "2026-12-18"
        assert m["sell_review_requested_utc"] == (T0 + dt.timedelta(seconds=95)).isoformat()
        out = desk.at(T0 + dt.timedelta(seconds=600)).poll()
        assert len(out) == 1 and out[0]["sell_review_retry"] is True
        assert "Execution result: order expired unfilled." in out[0]["detail"]
    else:
        assert inc["state"] == xi.RESOLVED and inc["resolution"] == xi.CONDITION_CLEARED and KEY not in inc


def test_an_unconfirmed_cancel_sets_no_marker_and_drives_no_new_sell(desk):
    ref = _working_sell(desk)
    desk.st._conn.execute("UPDATE orders SET status = 'CANCEL_REQUESTED', cancel_reason = ? WHERE order_ref = ?", (ibkr.CANCEL_REASON_EXPIRED, ref))
    desk.bidask = RECOVERED
    for s in (100, 700, 1400):
        assert desk.at(T0 + dt.timedelta(seconds=s)).poll() == []
    inc = desk.inc()
    assert inc["state"] == xi.ORDER_WORKING and KEY not in inc


def test_an_order_end_delivered_on_a_later_day_carries_the_day_it_ended(desk):
    ref = _working_sell(desk)
    _end(desk, ref, status="CANCELLED", cancel_reason=ibkr.CANCEL_REASON_EXPIRED, filled=0, at=T0 + dt.timedelta(seconds=95))
    desk.bidask = RECOVERED
    mon = dt.datetime(2026, 12, 21, 15, 0, tzinfo=UTC)  # the worker was down; the end is delivered on Monday
    desk.at(mon).poll()
    inc = desk.inc()
    assert inc["state"] == xi.RESOLVED and inc["resolution"] == xi.CONDITION_CLEARED and KEY not in inc


# ---------------------------------------------------------------- (12)-(14) gates are not bypassed


@pytest.mark.parametrize("guard", ["kill_switch", "drawdown_halt", "lease_held"])
def test_kill_switch_drawdown_halt_and_no_lease_wait_without_resolving(desk, guard):
    desk.spread_rejected_sell()
    desk.bidask = RECOVERED
    bad = {**GOOD, guard: guard != "lease_held"}
    for s in (600, 1200):
        assert desk.at(T0 + dt.timedelta(seconds=s)).poll(guards=bad) == []
    inc = desk.inc()
    assert inc["state"] == xi.TRIGGERED and inc[KEY] and inc["drive_seq"] == 1
    assert len(desk.at(T0 + dt.timedelta(seconds=1300)).poll()) == 1


def test_daily_cap_reached_waits(tmp_path, monkeypatch):
    desk = Desk(tmp_path, monkeypatch, max_research_runs_per_day=1)
    desk.spread_rejected_sell()
    desk.bidask = RECOVERED
    for s in (600, 3600, 4 * 3600):
        assert desk.at(T0 + dt.timedelta(seconds=s)).poll() == []
    inc = desk.inc()
    assert inc["state"] == xi.TRIGGERED and inc[KEY] and inc["drive_seq"] == 1
    desk.st.close()


def test_escalation_after_three_attempts_is_kept_and_uses_the_slow_cadence(desk):
    desk.spread_rejected_sell()
    t = T0
    for _ in range(2):
        desk.bidask = RECOVERED
        t += dt.timedelta(seconds=600)
        assert len(desk.at(t).poll()) == 1
        desk.bidask = WIDE
        desk.at(t + dt.timedelta(seconds=10)).process()
    inc = desk.inc()
    assert inc["attempts"] == 3 and inc["state"] == xi.ESCALATED and inc[KEY]
    desk.bidask = RECOVERED
    assert desk.at(t + dt.timedelta(seconds=600)).poll() == []
    assert desk.at(t + dt.timedelta(seconds=3599)).poll() == []
    out = desk.at(t + dt.timedelta(seconds=3600)).poll()
    assert len(out) == 1 and out[0]["sell_review_retry"] is True and desk.inc()["state"] == xi.ESCALATED


# ---------------------------------------------------------------- (15)-(17) binding and persistence


def test_position_closed_resolves_and_clears_the_marker(desk):
    desk.spread_rejected_sell()
    res = desk.st.apply_exit_incident_event(
        desk.inc()["incident_id"],
        xi.IncidentEvent(xi.EV_POSITION_CLOSED, snapshot_connected=True, snapshot_age_seconds=1, broker_qty=0),
        T0 + dt.timedelta(seconds=60),
    )
    assert res.legal
    inc = desk.inc()
    assert inc["state"] == xi.RESOLVED and inc["resolution"] == xi.POSITION_CLOSED and KEY not in inc


def _marked(epoch="ep:LABU:1", **kw) -> dict:
    inc = xi.new_incident(incident_id="xi1", symbol=SYM, epoch_id=epoch, now_utc=T0)
    inc["reasons_by_date"] = {"2026-12-18": ["STOP_LOSS"]}
    inc["drives_by_date"] = {"2026-12-18": 1}
    inc["drive_seq"] = 1
    inc["last_drive_utc"] = T0.isoformat()
    res = xi.apply_event(
        inc,
        xi.IncidentEvent(
            xi.EV_ATTEMPT_FAILED,
            cause=xi.CAUSE_RISK_REJECTED,
            sell_review={
                "previous_exit_reason": "STOP_LOSS",
                "execution_failure": xi.SR_SPREAD_TOO_WIDE,
                "execution_detail": "spread 58.51 bps > 50 bps",
                "failed_utc": T0 + dt.timedelta(seconds=30),
            },
        ),
        T0 + dt.timedelta(seconds=30),
    )
    assert res.legal and res.incident[KEY]
    return {**res.incident, **kw}


def _facts(now, **kw) -> dict:
    return {
        "ny_date": now.astimezone(dt.timezone(dt.timedelta(hours=-5))).date().isoformat(),
        "reasons_true_now": [],
        "reasons_evaluated": True,
        "broker_qty": 10,
        "snapshot_connected": True,
        "snapshot_age_seconds": 5,
        "active_desk_sell": False,
        "broker_open_sell": False,
        "pending_exit_event": False,
        "kill_switch": False,
        "drawdown_halt": False,
        "lease_held": True,
        "rth": True,
        "session_id": "RTH:x",
        "session_close_utc": CLOSE_T0.isoformat(),
        **kw,
    }


def test_a_new_epoch_never_inherits_or_follows_the_marker(desk):
    t = T0 + dt.timedelta(seconds=700)
    assert xi.drive_decision(_marked(), _facts(t), t).action == xi.REDRIVE
    # the same marker on an incident relabelled to another epoch (adopted) drives nothing
    d = xi.drive_decision(_marked(epoch_id="ep:LABU:2"), _facts(t), t)
    assert d.action == xi.RESOLVE_CONDITION_CLEARED and "epoch" in d.reason
    # a RESOLVED predecessor still carrying one (never written so, but whatever): the successor inherits only reasons
    old = {**_marked(), "state": xi.RESOLVED}
    d = xi.drive_decision(old, _facts(t, reasons_true_now=["TAKE_PROFIT"]), t)
    assert d.action == xi.ENQUEUE_NEW_REASON and d.open_new_incident and KEY not in json.dumps(d.inherit_reasons_by_date)
    new = xi.new_incident(incident_id="xi2", symbol=SYM, epoch_id="ep:LABU:2", now_utc=t, inherit_reasons_by_date=d.inherit_reasons_by_date)
    assert KEY not in new
    # in the store: the exit monitor reads only the incident of the current epoch
    desk.spread_rejected_sell()
    inc = desk.inc()
    assert inc[KEY] and desk.st.latest_exit_incident(SYM, "ep:LABU:other") is None
    assert xi.drive_decision(None, _facts(t), t).action == xi.WAIT


def test_the_marker_survives_a_restart_and_drives_once(desk):
    desk.spread_rejected_sell()
    m = desk.marker()
    raw = json.loads(desk.st._conn.execute("SELECT drives_json FROM position_exit_incidents").fetchone()[0])
    assert raw[KEY] == m
    with store_mod.DeskStore(desk.path) as st2:  # a restarted worker reads the same row
        inc2 = st2.list_exit_incidents(symbol=SYM)[0]
        assert inc2[KEY] == m and inc2["state"] == xi.TRIGGERED
        desk.bidask = RECOVERED
        out = desk.at(T0 + dt.timedelta(seconds=600)).poll(store=st2)
        assert len(out) == 1 and out[0]["sell_review_retry"] is True
        assert desk.at(T0 + dt.timedelta(seconds=620)).poll(store=st2) == []
        assert len(st2.list_events_by_type("POSITION_EXIT")) == 2


# ---------------------------------------------------------------- (18)-(21) session bounds, research failure


def test_a_re_review_decision_consumed_after_the_close_never_becomes_an_order(desk):
    desk.spread_rejected_sell()
    desk.bidask = RECOVERED
    desk.at(T0 + dt.timedelta(seconds=600)).poll()
    desk.bidask = TIGHT
    res = desk.at(CLOSE_T0 + dt.timedelta(seconds=30)).process()  # the review ran past the close
    assert res["orders"] == [] and not desk.ib.placed
    (rk,) = [r for r in res["risk"]["risk_checks"] if r["action"] == "SELL"]
    assert not rk["approved"] and rk["decision_status"] == "EXPIRED" and rk["reject_code"] == risk.REJECT_SELL_REVIEW_SESSION_CLOSED
    assert rk["execution_policy"] == "NEXT_SESSION_MOO"  # what the event would have been routed to; refused
    assert "不送單" in rk["reasons"][0]
    assert desk.st.list_orders(symbol=SYM) == []
    inc = desk.inc()
    assert KEY not in inc and inc["attempts"] == 2


def test_an_ordinary_exit_after_the_close_keeps_its_next_session_moo_routing(desk):
    now = CLOSE_T0 + dt.timedelta(seconds=30)
    desk.at(now)
    snap = desk.snap()
    base = {"event_id": "ev_x", "event_type": "POSITION_EXIT", "source": "exit_monitor", "market_session": "AFTER_HOURS"}
    research = {"research_id": "res_x", "status": "OK", "started_utc": now.isoformat(), "tool_calls": []}
    out = risk.evaluate_and_reserve(
        research_run=research,
        event={**base, "payload": {"symbol": SYM, "reason_code": "STOP_LOSS"}},
        proposals=[{"symbol": SYM, "action": "SELL"}],
        holdings_snapshot=snap,
        market_data=desk.md,
        store=desk.st,
        cfg=desk.cfg,
        now_utc=now,
        kill_switch_path=desk.tmp / "STOP_ORDERS",
        baseline_path=desk.tmp / "baseline.json",
    )
    (order,) = out["orders"]
    assert order["tif"] == "OPG" and out["risk_checks"][0]["execution_policy"] == "NEXT_SESSION_MOO"
    assert "reject_code" not in out["risk_checks"][0]


def test_session_refusal_only_for_a_marker_event_outside_its_own_rth():
    ev = {"payload": {"sell_review_retry": True, KEY: {"sell_review_session": "2026-12-18"}}}
    rth = dt.datetime(2026, 12, 18, 18, 0, tzinfo=UTC)
    assert risk.sell_review_session_refusal(ev, "RTH", rth) is None
    assert risk.sell_review_session_refusal(ev, "AFTER_HOURS", rth + dt.timedelta(hours=3)) is not None
    assert risk.sell_review_session_refusal(ev, "RTH", dt.datetime(2026, 12, 21, 15, 0, tzinfo=UTC)) is not None  # next day
    assert risk.sell_review_session_refusal({"payload": {"reason_code": "STOP_LOSS"}}, "AFTER_HOURS", rth) is None


def test_next_ny_session_ignores_the_marker(desk):
    desk.spread_rejected_sell()
    desk.bidask = RECOVERED
    assert desk.at(CLOSE_T0 - dt.timedelta(seconds=1)).poll() != []  # still valid at 15:59:59 (re-drive)
    desk.st._conn.execute("UPDATE events SET status = 'DONE' WHERE status = 'PENDING'")
    desk.decision = None
    mon = dt.datetime(2026, 12, 21, 15, 0, tzinfo=UTC)
    assert desk.at(mon).poll() == []
    inc = desk.inc()
    assert inc["state"] == xi.RESOLVED and inc["resolution"] == xi.CONDITION_CLEARED and KEY not in inc


def _early_close_day() -> dt.date:
    d = dt.date(2026, 11, 1)
    while not (calendar.is_trading_day(d) and calendar.is_early_close(d)):
        d += dt.timedelta(days=1)
    assert d < dt.date(2027, 1, 1)
    return d


def test_the_marker_expires_at_an_early_close(tmp_path, monkeypatch):
    day = _early_close_day()
    _, close = calendar.session_bounds_utc(day)
    assert close.astimezone(dt.timezone(dt.timedelta(hours=-5))).hour < 16
    start = close - dt.timedelta(minutes=60)
    desk = Desk(tmp_path, monkeypatch, start=start)
    desk.bidask = WIDE
    assert [e["reason_code"] for e in desk.poll()] == ["STOP_LOSS"]
    desk.process()
    assert desk.marker()["sell_review_session"] == day.isoformat()
    desk.bidask = RECOVERED
    assert len(desk.at(close - dt.timedelta(minutes=5)).poll()) == 1  # before the early close: re-driven
    desk.st._conn.execute("UPDATE events SET status = 'DONE' WHERE status = 'PENDING'")
    desk.at(close + dt.timedelta(seconds=30)).poll()  # after it (hours before a regular close): resolved
    inc = desk.inc()
    assert inc["state"] == xi.RESOLVED and inc["resolution"] == xi.CONDITION_CLEARED and KEY not in inc
    # and in drive_decision directly: one second after the early close the marker no longer counts
    f = _facts(close, ny_date=day.isoformat(), session_close_utc=close.isoformat())
    assert xi.sell_review_status({**_marked(), KEY: {**_marked()[KEY], "sell_review_session": day.isoformat()}}, f, close)[0] is None
    desk.st.close()


def test_research_failure_on_a_marker_review_keeps_the_marker_and_counts_the_attempt(desk):
    desk.spread_rejected_sell()
    desk.bidask = RECOVERED
    desk.at(T0 + dt.timedelta(seconds=600)).poll()
    desk.status = "FAILED"
    res = desk.at(T0 + dt.timedelta(seconds=620)).process()
    assert res["orders"] == []
    inc = desk.inc()
    assert inc["state"] == xi.TRIGGERED and inc["attempts"] == 2 and inc[KEY]["previous_research_id"] == "res_1"
    assert len(desk.at(T0 + dt.timedelta(seconds=1200)).poll()) == 1


# ---------------------------------------------------------------- (23) failures that never set a marker


@pytest.mark.parametrize("case", ["zero_tool", "kill_switch", "no_holdings"])
def test_non_retryable_sell_failures_set_no_marker_and_drop_an_existing_one(desk, case):
    def arm():
        if case == "zero_tool":
            desk.cfg["llm"]["require_tool_before_trade"] = True
        elif case == "kill_switch":
            (desk.tmp / "STOP_ORDERS").write_text("x", encoding="utf-8")
        else:
            desk.qty = None

    def disarm():
        desk.cfg["llm"]["require_tool_before_trade"] = False
        (desk.tmp / "STOP_ORDERS").unlink(missing_ok=True)
        desk.qty = "10"

    # first failure: no marker, CONDITION_CLEARED once the price recovers (as today)
    desk.bidask = TIGHT
    desk.at(T0).poll()
    arm()
    res = desk.process()
    disarm()
    assert res["orders"] == [] and KEY not in desk.inc()
    assert all("reject_code" not in r for r in res["risk"]["risk_checks"])
    desk.bidask = RECOVERED
    desk.at(T0 + dt.timedelta(seconds=43)).poll()
    assert desk.inc()["resolution"] == xi.CONDITION_CLEARED


@pytest.mark.parametrize("case", ["zero_tool", "kill_switch", "no_holdings"])
def test_a_non_retryable_failure_on_a_marker_review_drops_the_marker(desk, case):
    desk.spread_rejected_sell()
    desk.bidask = RECOVERED
    desk.at(T0 + dt.timedelta(seconds=600)).poll()
    if case == "zero_tool":
        desk.cfg["llm"]["require_tool_before_trade"] = True
    elif case == "kill_switch":
        (desk.tmp / "STOP_ORDERS").write_text("x", encoding="utf-8")
    else:
        desk.qty = None
    desk.bidask = TIGHT
    res = desk.at(T0 + dt.timedelta(seconds=620)).process()
    assert res["orders"] == [] and KEY not in desk.inc()


# ---------------------------------------------------------------- (24) structured risk codes, unchanged text


def _risk(tmp_path, st, *, quote, started_s=0, cfg=None):
    if cfg is None:
        cfg = lg._cfg()
        cfg.setdefault("intraday", {})["sell_max_spread_bps"] = 50  # the pre-fix-C SELL cap (the 12-18 LABU rejection)
    now = dt.datetime(2026, 12, 18, 18, 0, tzinfo=UTC)
    snap = lg._snap(now)
    snap["positions"] = [{"symbol": SYM, "quantity": "10", "avg_cost": "100", "sec_type": "STK"}]
    md = SimpleNamespace(get_quote=lambda *_a, **_k: quote(now), get_daily_bars=lambda *_a, **_k: lg._bars(px="96.00"))
    return risk.evaluate_and_reserve(
        research_run={"research_id": "res_r", "status": "OK", "started_utc": (now - dt.timedelta(seconds=started_s)).isoformat(), "tool_calls": []},
        event={"event_id": "ev_r", "event_type": "POSITION_EXIT", "source": "exit_monitor", "payload": {"symbol": SYM, "reason_code": "STOP_LOSS"}},
        proposals=[{"symbol": SYM, "action": "SELL"}],
        holdings_snapshot=snap,
        market_data=md,
        store=st,
        cfg=cfg,
        now_utc=now,
        kill_switch_path=tmp_path / "STOP_ORDERS",
        baseline_path=tmp_path / "baseline.json",
    )


def _q(bid, ask, *, age=0, available=True, reason=""):
    return lambda now: Quote(SYM, bid, ask, None, now - dt.timedelta(seconds=age), "alpaca_iex", False, available, unavailable_reason=reason)


@pytest.mark.parametrize(
    "quote, started_s, code, text",
    [
        (_q(*WIDE), 0, risk.REJECT_SPREAD_TOO_WIDE, "買賣價差過大 (58.51 bps > 50 bps)"),
        (_q(*TIGHT, age=30), 0, risk.REJECT_QUOTE_STALE, "報價已過期 (30.0s > 15s)，禁止送單"),
        (_q(None, None, available=False, reason="無報價 (測試)"), 0, risk.REJECT_QUOTE_UNAVAILABLE, "無報價 (測試)"),
        (_q(*TIGHT), 120, risk.REJECT_PROPOSAL_EXPIRED, "盤中提案已過期 (120s > 60s)"),
    ],
)
def test_structured_reject_codes_with_the_chinese_reason_text_unchanged(tmp_path, quote, started_s, code, text):
    with store_mod.DeskStore(tmp_path / "rk.db") as st:
        out = _risk(tmp_path, st, quote=quote, started_s=started_s)
        (rk,) = out["risk_checks"]
        assert rk["reasons"] == [text] and rk["reject_code"] == code and rk["reject_detail"]
        assert code in worker.SELL_REVIEW_RISK_CODES
        stored = st.get_risk_check(rk["risk_id"])
        assert stored["reasons"] == [text] and "reject_code" not in stored and "reject_detail" not in stored


def test_uncoded_rejections_carry_no_code(tmp_path):
    cfg = lg._cfg()
    cfg["llm"]["require_tool_before_trade"] = True
    with store_mod.DeskStore(tmp_path / "rk.db") as st:
        (rk,) = _risk(tmp_path, st, quote=_q(*TIGHT), cfg=cfg)["risk_checks"]
        assert not rk["approved"] and "reject_code" not in rk and rk["reasons"][0].startswith("防幻覺保護")


# ---------------------------------------------------------------- pure engine rules


def test_engine_marker_rules():
    t = T0 + dt.timedelta(seconds=700)
    inc = _marked()
    # valid marker, RTH unknown / off: WAIT (never an off-hours re-drive from the marker)
    for rth in (None, False):
        assert xi.drive_decision(inc, _facts(t, rth=rth), t).action == xi.WAIT
    # reasons not evaluated: WAIT as before
    assert xi.drive_decision(inc, _facts(t, reasons_evaluated=False), t).action == xi.WAIT
    # session close unknown / passed, or another day: the marker does not count
    assert xi.drive_decision(inc, _facts(t, session_close_utc=None), t).action == xi.RESOLVE_CONDITION_CLEARED
    assert xi.drive_decision(inc, _facts(CLOSE_T0), CLOSE_T0).action == xi.RESOLVE_CONDITION_CLEARED
    nxt = dt.datetime(2026, 12, 21, 15, 0, tzinfo=UTC)
    assert xi.drive_decision(inc, _facts(nxt, session_close_utc="2026-12-21T21:00:00+00:00"), nxt).action == xi.RESOLVE_CONDITION_CLEARED
    # a reason true now: the ordinary re-drive, without the marker
    d = xi.drive_decision(inc, _facts(t, reasons_true_now=["STOP_LOSS"]), t)
    assert d.action == xi.REDRIVE and d.sell_review is None
    # no marker: unchanged text
    plain = {k: v for k, v in inc.items() if k != KEY}
    d = xi.drive_decision(plain, _facts(t), t)
    assert d.action == xi.RESOLVE_CONDITION_CLEARED and d.reason == "due for a re-drive but no exit reason is true now"
    # gates
    for kw in ({"kill_switch": True}, {"drawdown_halt": True}, {"lease_held": False}, {"drives_today": 6}, {"active_desk_sell": True}):
        assert xi.drive_decision(inc, _facts(t, **kw), t).action == xi.WAIT, kw
    assert xi.drive_decision(inc, _facts(T0 + dt.timedelta(seconds=599)), T0 + dt.timedelta(seconds=599)).action == xi.WAIT
    d = xi.drive_decision(inc, _facts(T0 + dt.timedelta(seconds=600)), T0 + dt.timedelta(seconds=600))
    assert d.action == xi.REDRIVE and d.sell_review == inc[KEY]


def test_engine_set_and_clear_events():
    now = T0 + dt.timedelta(seconds=60)
    inc = _marked()
    for ev in (
        xi.IncidentEvent(xi.EV_RESEARCH_HOLD),
        xi.IncidentEvent(xi.EV_SELL_ORDER_CREATED),
        xi.IncidentEvent(xi.EV_ATTEMPT_FAILED, cause=xi.CAUSE_RISK_REJECTED, clear_sell_review=True),
        xi.IncidentEvent(xi.EV_ATTEMPT_FAILED, cause=xi.CAUSE_KILL_SWITCH, clear_sell_review=True),
        xi.IncidentEvent(xi.EV_CONDITION_CLEARED, snapshot_connected=True, snapshot_age_seconds=1, sell_active=False, reasons_evaluated=True),
        xi.IncidentEvent(xi.EV_POSITION_CLOSED, snapshot_connected=True, snapshot_age_seconds=1, broker_qty=0),
    ):
        res = xi.apply_event(inc, ev, now)
        assert res.legal and KEY not in res.incident, ev.kind
    for ev in (
        xi.IncidentEvent(xi.EV_ATTEMPT_FAILED, cause=xi.CAUSE_RESEARCH_FAILED),
        xi.IncidentEvent(xi.EV_DRIVE_RECORDED, redrive=True, rth=True, ny_date="2026-12-18"),
        xi.IncidentEvent(xi.EV_CLAIMED),
        xi.IncidentEvent(xi.EV_ORPHAN_RECOVERED),
    ):
        res = xi.apply_event(inc, ev, now)
        assert res.legal and res.incident[KEY] == inc[KEY], ev.kind
    # a SELL failure of a non-allowlisted kind, or a cause other than RISK_REJECTED, sets nothing
    fresh = {k: v for k, v in inc.items() if k != KEY}
    bad = {"previous_exit_reason": "STOP_LOSS", "execution_failure": "NO_HOLDINGS", "failed_utc": now}
    assert KEY not in xi.apply_event(fresh, xi.IncidentEvent(xi.EV_ATTEMPT_FAILED, cause=xi.CAUSE_RISK_REJECTED, sell_review=bad), now).incident
    good = {**bad, "execution_failure": xi.SR_SPREAD_TOO_WIDE}
    assert KEY not in xi.apply_event(fresh, xi.IncidentEvent(xi.EV_ATTEMPT_FAILED, cause=xi.CAUSE_KILL_SWITCH, sell_review=good), now).incident
    assert (
        KEY
        not in xi.apply_event(
            fresh, xi.IncidentEvent(xi.EV_ATTEMPT_FAILED, cause=xi.CAUSE_RISK_REJECTED, sell_review={**good, "previous_exit_reason": "X"}), now
        ).incident
    )
    # an order-expiry failure is not accepted as a risk rejection, nor a risk failure as an order end
    ord_f = {**good, "execution_failure": xi.SR_ORDER_EXPIRED_UNFILLED}
    assert KEY not in xi.apply_event(fresh, xi.IncidentEvent(xi.EV_ATTEMPT_FAILED, cause=xi.CAUSE_RISK_REJECTED, sell_review=ord_f), now).incident
    working = {**fresh, "state": xi.ORDER_WORKING}
    for status, cause, facts, expect in (
        ("CANCELLED", xi.CAUSE_ORDER_ENDED, ord_f, True),
        ("EXPIRED", xi.CAUSE_ORDER_ENDED, ord_f, True),
        ("CANCELLED", xi.CAUSE_ORDER_ENDED, good, False),
        ("REJECTED", xi.CAUSE_ORDER_ENDED, ord_f, False),
        ("CANCELLED", xi.CAUSE_KILL_SWITCH, ord_f, False),
        ("CANCELLED", xi.CAUSE_ORDER_ENDED, {**ord_f, "failed_utc": None}, False),
    ):
        ev = xi.IncidentEvent(xi.EV_ORDER_ENDED, order_status=status, shares_held=10, cause=cause, sell_review=facts)
        res = xi.apply_event(working, ev, now)
        assert res.legal and (KEY in res.incident) is expect, (status, cause)
