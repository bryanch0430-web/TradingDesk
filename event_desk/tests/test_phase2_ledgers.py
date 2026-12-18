"""Phase 2 ledgers in the API, read-only reconciliation state, and the RECONCILIATION_REQUIRED lock at risk evaluation.

Offline: tmp SQLite with real order / fill / downtime_exits rows (synthetic values), fake quotes and bars; no broker.

Worked example (fills on Monday 2026-12-14, API clock Tuesday 2026-12-15 15:00Z; estimate model 0.005/share, min 1.00):
  SOXL  live   BUY 100 @ 40 (REPORTED 1.00), SELL 100 @ 42 (REPORTED 1.00; execution corrected once: revision 1 @ 41
               is superseded by revision 2 @ 42)                 -> gross 200, observed 198, estimated 198
  FAZ   live   BUY 10 @ 30 (commission UNKNOWN), SELL 10 @ 31 (REPORTED 0.35)
               -> gross 10, observed None (UNAVAILABLE), estimated 10 - 0.35 - max(10*0.005, 1.00) = 8.65 (ESTIMATED)
  LABU  live   BUY 20 @ 10 (REPORTED 1.00), still held -> OPEN, gross (realized part) 0, observed -1.00, estimated -1.00
  LABU  simulated downtime exit SELL 20 @ 11 (COUNTERFACTUAL only, commission UNAVAILABLE)
               -> CLOSED, gross 20, observed None, estimated 20 - 1.00 - 1.00 = 18
  TNA   manual-source order (not the desk's live strategy): BUY 5 @ 50, SELL 5 @ 52 (REPORTED 1.00 each)
               -> BROKER_PAPER_LEDGER only: gross 10, observed 8, estimated 8
Totals:
  OBSERVED        gross 210, observed None, estimated 198 + 8.65 - 1.00         = 205.65
  BROKER          gross 220, observed None, estimated 205.65 + 8                  = 213.65
  COUNTERFACTUAL  gross 230, observed None, estimated 198 + 8.65 + 18             = 224.65
"""

from __future__ import annotations

import datetime as dt
import json
import re
from decimal import Decimal
from pathlib import Path

import pytest

from event_desk import api, ledger, settings
from event_desk import store as store_mod
from event_desk.market_data import MarketDataService
from event_desk.tests import test_phase1_revalidation as rv

D = Decimal
UTC = dt.timezone.utc
NOW = dt.datetime(2026, 12, 15, 15, 0, tzinfo=UTC)
MON = dt.datetime(2026, 12, 14, 15, 0, tzinfo=UTC)
EVENT_DESK = Path(__file__).resolve().parents[1]


def _cfg() -> dict:
    cfg = settings.load()
    prof = dict(cfg.get("profitability") or {})
    prof.update(commission_estimate_per_share=0.005, commission_estimate_per_order_min=1.00)
    return {**cfg, "profitability": prof}


def _order(store, ref, sym, action, qty, created, *, source_mode="live", status="SUBMITTED"):
    made = store.reserve_and_create_order(
        _test_only_skip_buy_caps=True,  # a direct store call: the Phase 4 caps are tested elsewhere
        risk_row={
            "risk_id": f"rk_{ref}",
            "research_id": f"res_{ref}",
            "event_id": f"ev_{ref}",
            "intent_key": f"ik_{ref}",
            "symbol": sym,
            "action": action,
            "execution_policy": "INTRADAY_LMT",
            "checked_utc": created,
            "reasons": [],
        },
        intent_key=f"ik_{ref}",
        order_ref=ref,
        account_masked="DU****567",
        port=4002,
        symbol=sym,
        action=action,
        order_type="LMT",
        tif="DAY",
        sizing_price=D("40"),
        decision_ref_price=D("40"),
        limit_price=D("40.10"),
        nlv=D("1000000"),
        available_funds=D("500000"),
        held_qty=D(qty) if action == "SELL" else D("0"),
        broker_open_orders=[],
        requested_size_pct=D("100"),
        proposed_qty=qty,
        max_symbol_pct=25,
        max_total_buy_pct=100,
        now_utc=created,
        cancel_after_utc=None,
        target_session_date=None,
        source_mode=source_mode,
    )
    assert made["approved"], made
    if status != "PENDING_SEND":
        assert store.update_order_state(ref, status=status, broker_order_id=7, sent_utc=created)
    return ref


def _fill(store, ref, fid, qty, price, when, commission=None, *, base=None, rev=0):
    status = "REPORTED" if commission is not None else "UNAVAILABLE"
    res = store.record_fill_ex(
        fill_id=fid,
        order_ref=ref,
        filled_qty=qty,
        fill_price=str(price),
        fill_utc=when,
        commission=commission,
        commission_status=status,
        broker_exec_id=base,
        exec_revision=rev,
    )
    assert res["anomaly"] is None, res


def _world(tmp_path, *, with_qqq=False) -> store_mod.DeskStore:
    st = store_mod.DeskStore(tmp_path / "desk.db")
    t = MON
    m = dt.timedelta(minutes=1)
    _order(st, "desk:r1:SOXL:BUY", "SOXL", "BUY", 100, t)
    _fill(st, "desk:r1:SOXL:BUY", "s-b", 100, "40", t + m, "1.00")
    _order(st, "desk:r2:SOXL:SELL", "SOXL", "SELL", 100, t + 10 * m)
    _fill(st, "desk:r2:SOXL:SELL", "0000aaaa.0000bbbb.01.01", 100, "41", t + 11 * m, "1.00", base="0000aaaa.0000bbbb", rev=1)
    _fill(st, "desk:r2:SOXL:SELL", "0000aaaa.0000bbbb.01.02", 100, "42", t + 11 * m, "1.00", base="0000aaaa.0000bbbb", rev=2)
    _order(st, "desk:r3:FAZ:BUY", "FAZ", "BUY", 10, t)
    _fill(st, "desk:r3:FAZ:BUY", "f-b", 10, "30", t + m, None)
    _order(st, "desk:r4:FAZ:SELL", "FAZ", "SELL", 10, t + 20 * m)
    _fill(st, "desk:r4:FAZ:SELL", "f-s", 10, "31", t + 21 * m, "0.35")
    _order(st, "desk:r5:LABU:BUY", "LABU", "BUY", 20, t)
    _fill(st, "desk:r5:LABU:BUY", "l-b", 20, "10", t + m, "1.00")
    _order(st, "manual:r6:TNA:BUY", "TNA", "BUY", 5, t, source_mode="manual")
    _fill(st, "manual:r6:TNA:BUY", "t-b", 5, "50", t + m, "1.00")
    _order(st, "manual:r7:TNA:SELL", "TNA", "SELL", 5, t + 30 * m, source_mode="manual")
    _fill(st, "manual:r7:TNA:SELL", "t-s", 5, "52", t + 31 * m, "1.00")
    if with_qqq:
        _order(st, "desk:r8:QQQ:BUY", "QQQ", "BUY", 3, t)
        _fill(st, "desk:r8:QQQ:BUY", "q-b", 3, "500", t + m, "1.00")
        _order(st, "desk:r9:QQQ:SELL", "QQQ", "SELL", 3, t + 40 * m)
        _fill(st, "desk:r9:QQQ:SELL", "q-s", 3, "510", t + 41 * m, "1.00")
    st.upsert_outage({"outage_id": "o1", "gap_start_utc": (t + 60 * m).isoformat(), "gap_end_utc": (t + 300 * m).isoformat(), "status": "DONE"})
    st.insert_downtime_exit(
        {
            "outage_id": "o1",
            "symbol": "LABU",
            "reason_code": "STOP",
            "ny_date": "2026-12-14",
            "quantity": 20,
            "status": "APPLIED",
            "decision_utc": (t + 100 * m).isoformat(),
            "fill_utc": (t + 120 * m).isoformat(),
            "fill_price": "11",
            "fill_basis": "5m_bar_low",
            "research_id": "rs",
        }
    )
    return st


def _get(st, path, query=None, *, clock=NOW, method="GET"):
    md = MarketDataService(store=st, daily_bars_override={})
    return api.handle_request(
        method=method,
        path=path,
        query=query or {},
        body=None,
        store=st,
        cfg=_cfg(),
        market_data=md,
        clock=lambda: clock,
        kill_switch_path=Path(st.db_path).parent / "STOP_ORDERS",
        baseline_path=Path(st.db_path).parent / "baseline.json",
    )


def _trades(st, ledger_name=None):
    code, p = _get(st, "/api/desk/trades", {"ledger": [ledger_name]} if ledger_name else None)
    assert code == 200, p
    return p


def _by_symbol(p) -> dict:
    return {t["symbol"]: t for t in p["items"]}


# ---------------------------------------------------------------- L1: worked example per ledger


def test_default_is_observed_and_matches_explicit_observed(tmp_path):
    st = _world(tmp_path)
    p = _trades(st)
    assert p["ledger"] == ledger.OBSERVED_STRATEGY_LEDGER and p["ledger_default"] is True
    assert p["summary"]["ledger"] == p["ledger_totals"]["ledger"] == ledger.OBSERVED_STRATEGY_LEDGER
    assert all(t["ledger"] == ledger.OBSERVED_STRATEGY_LEDGER for t in p["items"])
    assert all(d["ledger"] == ledger.OBSERVED_STRATEGY_LEDGER for d in p["days"])
    q = _trades(st, "observed_strategy_ledger")  # case-insensitive
    assert q["ledger_totals"] == p["ledger_totals"]


def test_observed_ledger_worked_example(tmp_path):
    p = _trades(_world(tmp_path))
    items = _by_symbol(p)
    assert set(items) == {"SOXL", "FAZ", "LABU"}  # TNA (manual source) is not the strategy's
    soxl, labu = items["SOXL"], items["LABU"]
    assert items["FAZ"]["gross_trading_pnl"] == "10.00"
    assert (soxl["gross_trading_pnl"], soxl["observed_net_trading_pnl"], soxl["estimated_net_trading_pnl"]) == ("200.00", "198.00", "198.00")
    assert soxl["commission_status"] == "REPORTED" and soxl["pnl_usd"] == "200.00"  # old gross field keeps its meaning
    assert labu["status"] == "OPEN" and labu["gross_basis"] == "realized_only"
    assert (labu["gross_trading_pnl"], labu["observed_net_trading_pnl"], labu["estimated_net_trading_pnl"]) == ("0.00", "-1.00", "-1.00")
    tot = p["ledger_totals"]
    assert tot["gross_trading_pnl"] == "210.00"
    assert tot["observed_net_trading_pnl"] is None and tot["commission_status"] == "UNAVAILABLE"
    assert tot["estimated_net_trading_pnl"] == "205.65" and tot["estimated_commission_status"] == "ESTIMATED"
    assert tot["reported_commission"] == "3.35" and tot["estimated_commission"] == "1.00"
    assert tot["complete"] is True and tot["scope"] == "LEDGER" and p["release_guard"]["hidden_trade_count"] == 0
    assert p["summary"]["realized_usd"] == "210.00" and p["summary"]["gross_of_commission"] is True
    assert p["summary"]["includes_backfill"] is False


def test_corrected_execution_counted_once_latest_revision(tmp_path):
    soxl = _by_symbol(_trades(_world(tmp_path)))["SOXL"]
    assert soxl["sold_qty"] == 100 and soxl["avg_exit"] == "42.0000"  # revision 2 only, never 200 shares


def test_unknown_commission_gives_observed_none_and_unavailable(tmp_path):
    faz = _by_symbol(_trades(_world(tmp_path)))["FAZ"]
    assert faz["gross_trading_pnl"] == "10.00"
    assert faz["observed_net_trading_pnl"] is None and faz["commission_status"] == "UNAVAILABLE"
    assert faz["estimated_net_trading_pnl"] == "8.65" and faz["estimated_commission_status"] == "ESTIMATED"
    assert faz["unavailable_fill_count"] == 1


def test_estimate_unset_keeps_estimated_none(tmp_path):
    st = _world(tmp_path)
    cfg = settings.load()
    cfg = {**cfg, "profitability": {k: v for k, v in (cfg.get("profitability") or {}).items() if not k.startswith("commission_estimate")}}
    code, p = api.handle_request(
        method="GET",
        path="/api/desk/trades",
        query={},
        body=None,
        store=st,
        cfg=cfg,
        market_data=MarketDataService(store=st, daily_bars_override={}),
        clock=lambda: NOW,
    )
    assert code == 200
    faz = _by_symbol(p)["FAZ"]
    assert faz["estimated_net_trading_pnl"] is None and faz["estimated_commission_status"] == "UNAVAILABLE"
    assert p["ledger_totals"]["estimated_net_trading_pnl"] is None


def test_broker_ledger_worked_example(tmp_path):
    p = _trades(_world(tmp_path), ledger.BROKER_PAPER_LEDGER)
    assert p["ledger"] == ledger.BROKER_PAPER_LEDGER and p["ledger_default"] is False
    items = _by_symbol(p)
    assert set(items) == {"SOXL", "FAZ", "LABU", "TNA"}
    assert (items["TNA"]["gross_trading_pnl"], items["TNA"]["observed_net_trading_pnl"]) == ("10.00", "8.00")
    tot = p["ledger_totals"]
    assert (tot["gross_trading_pnl"], tot["observed_net_trading_pnl"], tot["estimated_net_trading_pnl"]) == ("220.00", None, "213.65")
    assert all(not t["simulated"] for t in p["items"])


def test_counterfactual_ledger_worked_example_and_labels(tmp_path):
    p = _trades(_world(tmp_path), ledger.COUNTERFACTUAL_LEDGER)
    assert p["ledger"] == ledger.COUNTERFACTUAL_LEDGER and p["counterfactual"] is True and p["ledger_default"] is False
    labu = _by_symbol(p)["LABU"]
    assert labu["status"] == "CLOSED" and labu["simulated"] is True and labu["simulated_label"] == ledger.SIMULATED_LABEL
    sim = [f for f in labu["fills"] if f["simulated"]]
    assert len(sim) == 1 and sim[0]["label"] == ledger.SIMULATED_LABEL and sim[0]["commission_status"] == "UNAVAILABLE"
    assert any(leg.get("simulated") for leg in labu["legs"])
    assert (labu["gross_trading_pnl"], labu["observed_net_trading_pnl"], labu["estimated_net_trading_pnl"]) == ("20.00", None, "18.00")
    tot = p["ledger_totals"]
    assert (tot["gross_trading_pnl"], tot["observed_net_trading_pnl"], tot["estimated_net_trading_pnl"]) == ("230.00", None, "224.65")
    assert p["summary"]["includes_backfill"] is True


def test_simulated_exits_appear_only_in_counterfactual(tmp_path):
    st = _world(tmp_path)
    for name in (None, ledger.OBSERVED_STRATEGY_LEDGER, ledger.BROKER_PAPER_LEDGER):
        p = _trades(st, name)
        raw = json.dumps(p, ensure_ascii=False, default=str)
        assert ledger.SIMULATED_LABEL not in raw and "bf:" not in raw and "backfill:" not in raw
        assert _by_symbol(p)["LABU"]["status"] == "OPEN"
    code, detail = _get(st, "/api/desk/trades/" + _by_symbol(_trades(st))["LABU"]["trade_id"])
    assert code == 200 and detail["ledger"] == ledger.OBSERVED_STRATEGY_LEDGER
    assert not any(m.get("simulated") for m in detail["markers"])
    code, cf = _get(st, "/api/desk/trades/" + detail["trade"]["trade_id"], {"ledger": [ledger.COUNTERFACTUAL_LEDGER]})
    assert code == 200 and cf["ledger"] == ledger.COUNTERFACTUAL_LEDGER and any(m.get("simulated") for m in cf["markers"])


@pytest.mark.parametrize("path", ["/api/desk/trades", "/api/desk/trades/SOXL-20261214T150100Z"])
@pytest.mark.parametrize("bad", ["SIMULATED", "counterfactual", "BROKER", "x;drop"])
def test_unknown_ledger_rejected(tmp_path, path, bad):
    code, p = _get(_world(tmp_path), path, {"ledger": [bad]})
    assert code == 422 and "ledger must be one of" in p["detail"]


# ---------------------------------------------------------------- L2: release_guard after the ledger, stated


@pytest.mark.parametrize("name", [ledger.OBSERVED_STRATEGY_LEDGER, ledger.BROKER_PAPER_LEDGER, ledger.COUNTERFACTUAL_LEDGER])
def test_release_guard_hidden_rows_are_stated_not_silent(tmp_path, name):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    plain = _trades(_world(tmp_path / "a"), name)
    st = _world(tmp_path / "b", with_qqq=True)
    p = _trades(st, name)
    assert "QQQ" not in json.dumps(p, ensure_ascii=False, default=str)
    assert p["release_guard"]["hidden_trade_count"] == 1 and p["release_guard"]["hidden_fill_count"] == 2
    assert p["release_guard"]["note"]
    tot = p["ledger_totals"]
    assert tot["complete"] is False and tot["scope"] == "VISIBLE_ROWS_ONLY" and tot["release_guard_hidden_trade_count"] == 1
    assert p["summary"]["scope"] == "VISIBLE_ROWS_ONLY" and p["summary"]["release_guard_hidden_trade_count"] == 1
    # the shown totals are the visible rows only (the hidden QQQ trade's +30 gross is not folded in)
    assert tot["gross_trading_pnl"] == plain["ledger_totals"]["gross_trading_pnl"]


def test_ledger_reads_unfiltered_store_rows(tmp_path, monkeypatch):
    """The ledger is built from list_fills_raw (every revision, no release_guard), never from list_fills."""
    st = _world(tmp_path)
    monkeypatch.setattr(st, "list_fills", lambda symbol=None: (_ for _ in ()).throw(AssertionError("filtered reader used")))
    assert _trades(st)["ledger_totals"]["gross_trading_pnl"] == "210.00"


_DETERMINISTIC = (
    "risk.py",
    "ibkr.py",
    "store.py",
    "exits.py",
    "worker.py",
    "portfolio_risk.py",
    "risk_review.py",
    "authz.py",
    "lease.py",
    "backfill_state.py",
    "agent.py",
    "llm.py",
)


@pytest.mark.parametrize("name", _DETERMINISTIC)
def test_deterministic_and_llm_code_never_reads_counterfactual_or_display_figures(name):
    src = (EVENT_DESK / name).read_text(encoding="utf-8")
    for token in ("apply_backfill", "build_counterfactual_ledger", "COUNTERFACTUAL_LEDGER", "_trades_context", "build_observed_ledger"):
        assert token not in src, f"{name} references {token}"
    assert not re.search(r"\bfrom event_desk import[^\n]*\bapi\b|\bimport event_desk\.api\b", src)


# ---------------------------------------------------------------- L3: read-only order state and reconciliation


def test_reconciliation_state_and_cancel_requested_exposed_read_only(tmp_path):
    st = _world(tmp_path)
    ref = _order(st, "desk:r10:SOXL:BUY", "SOXL", "BUY", 10, NOW - dt.timedelta(minutes=5))
    assert st.update_order_state(ref, status="CANCEL_REQUESTED", cancel_requested_utc=NOW.isoformat(), cancel_reason="EXPIRED_LMT")
    st.record_reconcile_run(
        {
            "run_id": "rec_1",
            "started_utc": NOW,
            "completed_utc": NOW,
            "lease_generation": 3,
            "open_orders_ok": True,
            "executions_ok": True,
            "positions_ok": False,
            "execution_watermark_utc": NOW,
            "result": "MISMATCH",
            "details": {"mismatches": [{"kind": "POSITION_MISMATCH", "symbol": "SOXL"}, {"kind": "UNKNOWN_DESK_ORDER", "order_ref": "desk:x"}]},
        }
    )
    st.set_reconciliation_lock(reasons=["POSITION_MISMATCH", "UNKNOWN_DESK_ORDER"], run_id="rec_1", now_utc=NOW)
    code, rec = _get(st, "/api/desk/reconciliation")
    assert code == 200 and rec["reconciliation_required"] is True
    assert rec["lock"]["reasons"] == ["POSITION_MISMATCH", "UNKNOWN_DESK_ORDER"] and rec["lock"]["run_id"] == "rec_1"
    run = rec["latest_run"]
    assert run["result"] == "MISMATCH" and run["coverage"] == {"open_orders": True, "executions": True, "positions": False, "full": False}
    assert run["execution_watermark_utc"] and run["mismatch_kinds"] == {"POSITION_MISMATCH": 1, "UNKNOWN_DESK_ORDER": 1}
    code, ov = _get(st, "/api/desk/overview")
    assert code == 200 and ov["reconciliation"]["reconciliation_required"] is True
    pend = {o["order_ref"]: o for o in ov["pending_orders"]}
    assert pend[ref]["status"] == "CANCEL_REQUESTED" and pend[ref]["cancel_requested_utc"]
    assert "terminal_confirmed_utc" in pend[ref]
    # no write endpoint: POST is not routed, and the lock is unchanged
    code, _ = _get(st, "/api/desk/reconciliation", method="POST")
    assert code == 404 and st.reconciliation_required()


def test_reconciliation_view_when_never_run(tmp_path):
    code, rec = _get(store_mod.DeskStore(tmp_path / "d.db"), "/api/desk/reconciliation")
    assert code == 200 and rec["reconciliation_required"] is False and rec["latest_run"] is None and rec["lock"] == {"active": False}


# ---------------------------------------------------------------- L4: the lock at risk evaluation


def _risk_store(tmp_path, desk_qty: int | None):
    st = store_mod.DeskStore(tmp_path / "risk.db")
    if desk_qty:
        _order(st, "desk:h1:SOXL:BUY", "SOXL", "BUY", desk_qty, MON)
        _fill(st, "desk:h1:SOXL:BUY", "h-b", desk_qty, "40", MON + dt.timedelta(minutes=1), "1.00")
    return st


def _evaluate(tmp_path, st, action, positions=()):
    cfg = rv._cfg()
    now = NOW  # Tuesday 10:00 ET, regular session
    ev = rv._news_event(f"ev_{action}_{len(positions)}", now - dt.timedelta(minutes=1), now)
    return rv._evaluate(st, cfg, rv._Clock(), now, ev, action=action, positions=positions, tmp_path=tmp_path)


def test_lock_rejects_buy_at_risk(tmp_path):
    st = _risk_store(tmp_path, None)
    st.set_reconciliation_lock(reasons=["POSITION_MISMATCH"], run_id=None, now_utc=NOW)
    res = _evaluate(tmp_path, st, "BUY")
    rk = res["risk_checks"][-1]
    assert res["orders"] == [] and res["intents"] == [] and rk["decision_status"] == "REJECTED"
    assert "RECONCILIATION_REQUIRED" in " ".join(rk["reasons"])


def test_unreadable_lock_rejects_buy_fail_closed(tmp_path, monkeypatch):
    st = _risk_store(tmp_path, None)
    monkeypatch.setattr(st, "get_reconciliation_lock", lambda: (_ for _ in ()).throw(RuntimeError("db")))
    res = _evaluate(tmp_path, st, "BUY")
    assert res["orders"] == [] and "RECONCILIATION_REQUIRED" in " ".join(res["risk_checks"][-1]["reasons"])


def test_no_lock_buy_still_approved(tmp_path):
    res = _evaluate(tmp_path, _risk_store(tmp_path, None), "BUY")
    assert len(res["orders"]) == 1 and res["orders"][0]["action"] == "BUY"


def test_lock_sell_cap_is_the_broker_position_when_broker_holds_more_than_the_desk_recorded(tmp_path):
    # implied 60, broker 100: the 40 shares the desk never recorded are still the account's, so 100 is sellable
    st = _risk_store(tmp_path, 60)
    st.set_reconciliation_lock(reasons=["POSITION_MISMATCH"], run_id=None, now_utc=NOW)
    res = _evaluate(tmp_path, st, "SELL", positions=(("SOXL", 100),))
    assert len(res["orders"]) == 1 and res["orders"][0]["action"] == "SELL" and res["orders"][0]["quantity"] == 100
    assert "RECONCILIATION_REQUIRED" in " ".join(res["risk_checks"][-1]["reasons"])


def test_lock_sell_capped_at_broker_position_when_desk_records_100_broker_60(tmp_path):
    st = _risk_store(tmp_path, 100)
    st.set_reconciliation_lock(reasons=["POSITION_MISMATCH"], run_id=None, now_utc=NOW)
    res = _evaluate(tmp_path, st, "SELL", positions=(("SOXL", 60),))
    assert len(res["orders"]) == 1 and res["orders"][0]["quantity"] == 60


def test_lock_sell_cap_subtracts_other_active_sells(tmp_path):
    st = _risk_store(tmp_path, 100)
    _order(st, "desk:other:SOXL:SELL", "SOXL", "SELL", 30, NOW - dt.timedelta(minutes=2))
    st.set_reconciliation_lock(reasons=["POSITION_MISMATCH"], run_id=None, now_utc=NOW)
    res = _evaluate(tmp_path, st, "SELL", positions=(("SOXL", 100),))
    assert len(res["orders"]) == 1 and res["orders"][0]["quantity"] == 70


def test_lock_sell_short_or_flat_broker_position_has_nothing_to_sell(tmp_path):
    for i, broker in enumerate((0, -20)):
        sub = tmp_path / str(i)
        sub.mkdir()
        st = _risk_store(sub, 100)
        st.set_reconciliation_lock(reasons=["POSITION_MISMATCH"], run_id=None, now_utc=NOW)
        res = _evaluate(sub, st, "SELL", positions=(("SOXL", broker),))
        assert res["orders"] == [] and res["risk_checks"][-1]["decision_status"] == "REJECTED"


def test_lock_position_exit_stop_loss_sells_broker_shares_the_desk_never_recorded(tmp_path):
    # implied 0, broker 100: a POSITION_EXIT stop-loss for the 100 shares the account holds is approved
    st = _risk_store(tmp_path, None)
    st.set_reconciliation_lock(reasons=["POSITION_MISMATCH"], run_id=None, now_utc=NOW)
    ev = rv._signal_event("ev_stop", "POSITION_EXIT", NOW - dt.timedelta(minutes=1))
    res = rv._evaluate(st, rv._cfg(), rv._Clock(), NOW, ev, action="SELL", positions=(("SOXL", 100),), tmp_path=tmp_path)
    assert len(res["orders"]) == 1 and res["orders"][0]["action"] == "SELL" and res["orders"][0]["quantity"] == 100
    assert res["risk_checks"][-1]["decision_status"] == "APPROVED"


def test_lock_caps_sell_at_broker_position_when_desk_records_more(tmp_path):
    st = _risk_store(tmp_path, 100)
    st.set_reconciliation_lock(reasons=["POSITION_MISMATCH"], run_id=None, now_utc=NOW)
    res = _evaluate(tmp_path, st, "SELL", positions=(("SOXL", 40),))
    assert len(res["orders"]) == 1 and res["orders"][0]["quantity"] == 40


def test_lock_sell_without_desk_position_uses_the_broker_position(tmp_path):
    st = _risk_store(tmp_path, None)
    st.set_reconciliation_lock(reasons=["POSITION_MISMATCH"], run_id=None, now_utc=NOW)
    res = _evaluate(tmp_path, st, "SELL", positions=(("SOXL", 100),))
    assert len(res["orders"]) == 1 and res["orders"][0]["quantity"] == 100


def test_no_lock_sell_unchanged_uses_broker_position(tmp_path):
    st = _risk_store(tmp_path, 60)
    res = _evaluate(tmp_path, st, "SELL", positions=(("SOXL", 100),))
    assert len(res["orders"]) == 1 and res["orders"][0]["quantity"] == 100
    assert not any("RECONCILIATION" in r for r in res["risk_checks"][-1]["reasons"])


def test_lock_rejects_offhours_buy_instead_of_deferring(tmp_path):
    st = _risk_store(tmp_path, None)
    st.set_reconciliation_lock(reasons=["POSITION_MISMATCH"], run_id=None, now_utc=NOW)
    pre = dt.datetime(2026, 12, 15, 12, 0, tzinfo=UTC)  # 07:00 ET, before the open
    ev = rv._news_event("ev_pre", pre - dt.timedelta(minutes=1), pre)
    res = rv._evaluate(st, rv._cfg(), rv._Clock(), pre, ev, action="BUY", tmp_path=tmp_path)
    rk = res["risk_checks"][-1]
    assert res["deferred"] is False and rk["decision_status"] == "REJECTED" and "RECONCILIATION_REQUIRED" in " ".join(rk["reasons"])
    assert st.list_events_by_type("REVALIDATE_RTH") == []


def test_lock_sell_still_approved_when_desk_position_unreadable(tmp_path, monkeypatch):
    st = _risk_store(tmp_path, 60)
    st.set_reconciliation_lock(reasons=["POSITION_MISMATCH"], run_id=None, now_utc=NOW)
    monkeypatch.setattr(st, "list_fills_raw", lambda symbol=None: (_ for _ in ()).throw(RuntimeError("db")))
    res = _evaluate(tmp_path, st, "SELL", positions=(("SOXL", 100),))
    assert len(res["orders"]) == 1 and res["orders"][0]["quantity"] == 100


def test_summary_and_days_carry_ledger_figures(tmp_path):
    p = _trades(_world(tmp_path))
    s, tot = p["summary"], p["ledger_totals"]
    for k in ("gross_trading_pnl", "observed_net_trading_pnl", "estimated_net_trading_pnl", "commission_status", "estimated_commission_status"):
        assert s[k] == tot[k]
    assert p["days"] and all(d["gross_of_commission"] is True and d["ledger"] == p["ledger"] for d in p["days"])
