"""practice.py: the desk trades as if the account held HK$10,000 (NLV, cash and size from its own fills). Offline."""

from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal

import pytest

from event_desk import agent, api, practice
from event_desk import store as store_mod
from event_desk.market_data import MarketDataService
from event_desk.tests import test_phase2_broker_state as bs
from event_desk.tests import test_phase4_wave2_caps as caps
from event_desk.tests.test_quote_nan import _sample_bars, _seed_news_event

D = Decimal
UTC = dt.timezone.utc
START = dt.datetime(2026, 12, 7, 13, 0, tzinfo=UTC)
T1 = dt.datetime(2026, 12, 7, 15, 0, tzinfo=UTC)
FX = D("7.8")
START_USD = D("1282.05")  # 10000 / 7.8


def _run_row(**kw):
    base = dict(
        started_utc=START,
        archived_db="archive/x/desk.db",
        prior_order_refs=["desk:res_old:TECL:SELL"],
        start_hkd=D("10000"),
        fx_hkd_per_usd=FX,
        size_multiplier=D("5"),
        fee_per_share=D("0.005"),
        fee_per_order_min=D("1"),
    )
    return practice.new_run(**{**base, **kw})


def _broker_snap(positions=(), gross="0", taken=T1):
    return {
        "source": "ibkr_paper",
        "account": "DU****567",
        "port": 4002,
        "taken_utc": taken.isoformat(timespec="seconds"),
        "connection_status": "CONNECTED",
        "readonly_only": False,
        "currency_info": {"base_currency": "HKD", "fx_base_per_usd": "7.8", "native_values": {"NetLiquidation": "1000000"}},
        "values": {
            "NetLiquidation": D("128205.13"),
            "TotalCashValue": D("128205.13"),
            "AvailableFunds": D("128205.13"),
            "BuyingPower": D("850000"),
            "GrossPositionValue": D(gross),
        },
        "positions": [{"symbol": s, "sec_type": "STK", "currency": "USD", "quantity": D(q), "avg_cost": D(a)} for s, q, a in positions],
        "open_orders": [],
    }


@pytest.fixture
def store(tmp_path):
    with store_mod.DeskStore(tmp_path / "desk.db") as s:
        yield s


def _buy(store, ref="desk:res_a:FAZ:BUY", sym="FAZ", qty=5, px="36.00", fee="1.00"):
    bs._order(store, ref, sym=sym, qty=qty, created=T1)
    store.record_fill(fill_id=f"f{ref}", order_ref=ref, filled_qty=qty, fill_price=px, fill_utc=T1, commission=fee)


def _sell(store, ref="desk:res_b:FAZ:SELL", sym="FAZ", qty=5, px="38.00", fee="1.00"):
    bs._order(store, ref, sym=sym, action="SELL", qty=qty, created=T1)
    store.record_fill(fill_id=f"f{ref}", order_ref=ref, filled_qty=qty, fill_price=px, fill_utc=T1, commission=fee)


def test_without_a_practice_run_the_broker_values_are_saved_unchanged(store):
    snap = _broker_snap()
    store.save_holdings_snapshot(snap)
    got = store.latest_holdings_snapshot()
    assert D(got["values"]["NetLiquidation"]) == D("128205.13") and got["practice"] is None
    assert snap["values"]["NetLiquidation"] == D("128205.13")


def test_a_new_practice_run_shows_hk10000_everywhere(store):
    store.put_desk_run(_run_row())
    snap = _broker_snap()
    store.save_holdings_snapshot(snap)
    for s in (snap, store.latest_holdings_snapshot()):  # the caller's own dict too: the worker keeps using it
        for tag in ("NetLiquidation", "TotalCashValue", "AvailableFunds", "BuyingPower"):
            assert D(str(s["values"][tag])) == START_USD, tag
        assert D(s["currency_info"]["native_values"]["NetLiquidation"]).quantize(D("1")) == 10000
        assert s["currency_info"]["base_currency"] == "HKD"
        assert D(str(s["practice"]["broker_values"]["NetLiquidation"])) == D("128205.13")
    assert D(store.list_daily_pnl(limit=5)[0]["nlv_usd"]) == START_USD


def test_nlv_follows_the_desks_own_fills_marks_and_fees(store):
    store.put_desk_run(_run_row())
    _buy(store)  # 5 x 36 = 180 + 1 fee
    snap = _broker_snap(positions=[("FAZ", "5", "36.2")], gross="185")
    store.save_holdings_snapshot(snap)
    assert snap["values"]["TotalCashValue"] == START_USD - 181
    assert snap["values"]["NetLiquidation"] == START_USD - 181 + 185
    _sell(store)  # 5 x 38 = 190 - 1 fee
    flat = _broker_snap()
    store.save_holdings_snapshot(flat)
    assert flat["values"]["NetLiquidation"] == START_USD + 8
    assert D(str(flat["practice"]["fees_usd"])) == 2


def test_an_unreported_fee_is_estimated_never_free(store):
    store.put_desk_run(_run_row())
    _buy(store, fee=None)
    snap = _broker_snap(positions=[("FAZ", "5", "36")], gross="180")
    store.save_holdings_snapshot(snap)
    assert snap["values"]["NetLiquidation"] == START_USD - 1
    assert snap["practice"]["fees_estimated"] is True


@pytest.mark.parametrize("positions,gross", [([], "0"), ([("FAZ", "5", "36"), ("TMF", "100", "30")], "3180")])
def test_a_late_broker_read_or_a_foreign_position_does_not_move_nlv(store, positions, gross):
    """Fill recorded but not yet in the broker's positions, or shares the desk never bought: NLV follows the desk's fills."""
    store.put_desk_run(_run_row())
    _buy(store)
    snap = _broker_snap(positions=positions, gross=gross)
    store.save_holdings_snapshot(snap)
    assert snap["values"]["NetLiquidation"] == START_USD - 1


def test_a_missing_gross_value_uses_the_last_fill_price(store):
    store.put_desk_run(_run_row())
    _buy(store)
    snap = _broker_snap(positions=[("FAZ", "5", "36")])
    del snap["values"]["GrossPositionValue"]
    store.save_holdings_snapshot(snap)
    assert snap["values"]["NetLiquidation"] == START_USD - 1


def test_available_cash_is_never_above_the_brokers_and_never_negative(store):
    store.put_desk_run(_run_row())
    snap = _broker_snap()
    snap["values"]["AvailableFunds"] = D("50")
    store.save_holdings_snapshot(snap)
    assert snap["values"]["AvailableFunds"] == 50
    _buy(store, qty=40)  # 1440 > 1282
    over = _broker_snap(positions=[("FAZ", "40", "36")], gross="1440")
    store.save_holdings_snapshot(over)
    assert over["values"]["AvailableFunds"] == 0 and over["values"]["TotalCashValue"] < 0


def test_a_disconnected_snapshot_stays_without_values(store):
    store.put_desk_run(_run_row())
    snap = {"source": "unavailable", "connection_status": "DISCONNECTED", "taken_utc": T1, "values": {}, "positions": []}
    store.save_holdings_snapshot(snap)
    assert store.latest_holdings_snapshot()["values"] == {}


def test_saving_the_same_snapshot_twice_gives_the_same_numbers(store):
    store.put_desk_run(_run_row())
    _buy(store)
    snap = _broker_snap(positions=[("FAZ", "5", "36")], gross="180")
    store.save_holdings_snapshot(snap)
    first = dict(snap["values"])
    store.save_holdings_snapshot(snap)
    assert snap["values"] == first


def test_an_unreadable_run_record_removes_the_values_so_nothing_is_sized_on_the_big_account(store):
    store.put_desk_run(_run_row())
    store._conn.execute("UPDATE desk_control SET value_json = '{broken' WHERE key = ?", (practice.RUN_KEY,))
    snap = _broker_snap()
    store.save_holdings_snapshot(snap)
    assert snap["values"] == {}


@pytest.mark.parametrize(
    "bad", [{"start_hkd": D("0")}, {"fx_hkd_per_usd": D("0")}, {"size_multiplier": D("0")}, {"size_multiplier": D("11")}, {"start_hkd": D("NaN")}]
)
def test_unusable_run_settings_are_refused(bad):
    with pytest.raises(ValueError):
        _run_row(**bad)


# ---- size


def _decisions(*rows):
    return {"decisions": [dict(r) for r in rows], "market_view": "x"}


def test_buy_sizes_are_multiplied_and_capped_sells_and_holds_are_not():
    clean = _decisions(
        {"symbol": "FAZ", "action": "BUY", "size_pct": 3.0},
        {"symbol": "TNA", "action": "BUY", "size_pct": 8},
        {"symbol": "UPRO", "action": "SELL", "size_pct": 0},
        {"symbol": "ERY", "action": "HOLD", "size_pct": 2},
    )
    out = practice.scale_buys(clean, _run_row(), 25)["decisions"]
    assert [(d["size_pct"], d.get("ai_size_pct")) for d in out] == [(15.0, 3.0), (25.0, 8), (0, None), (2, None)]
    assert clean["decisions"][0]["size_pct"] == 3.0  # the input is not changed
    assert practice.scale_buys(clean, None, 25) is clean


def test_the_ai_run_stores_the_scaled_size_and_the_reviewer_sees_it(tmp_path, monkeypatch):
    now = dt.datetime(2026, 12, 8, 15, 0, tzinfo=UTC)
    seen = {}

    def review(clean, **kw):
        seen["size"], seen["sizing"] = clean["decisions"][0]["size_pct"], kw["context"]["sizing"]
        return clean, [], {}

    monkeypatch.setattr(agent, "_risk_review_step", review)
    monkeypatch.setattr(agent.llm, "ground_buy_evidence", lambda clean, **_k: (clean, []))
    decision = {**caps.buy("SOXL", size=3), "conviction": 0.6, "thesis": "t", "risks": "r", "evidence": ["quote"]}
    final = json.dumps({"final": {"market_view": "v", "outcome": "OK", "no_trade_reason": "", "decisions": [decision]}})
    with store_mod.DeskStore(tmp_path / "d.db") as st:
        st.put_desk_run(_run_row())
        snap = {**_broker_snap(), "taken_utc": now.isoformat()}
        st.save_holdings_snapshot(snap)
        res = agent.run_research(
            event=_seed_news_event(st, now),
            store=st,
            market_data=MarketDataService(store=st, daily_bars_override={"SOXL": _sample_bars()}),
            holdings_snapshot=snap,
            cfg=caps.make_cfg(),
            caller=lambda _s, _u: {"text": final, "models": ["m"]},
            clock=lambda: now,
        )
    assert seen["size"] == 15.0, res
    assert seen["sizing"]["owner_size_multiplier"] == "5" and "15" in seen["sizing"]["round_trip_commission_pct_by_size_pct"]
    given = json.dumps(res["holdings_snapshot"], default=str)
    assert "1282.05" in given and "128205" not in given  # the AI never sees the broker's big account
    assert res["decisions"][0]["size_pct"] == 15.0 and res["decisions"][0]["ai_size_pct"] == 3


@pytest.mark.parametrize("nlv", [None, "", "x", "0", "-5", "NaN", [], {}])
def test_an_unusable_account_value_never_breaks_a_run(nlv):
    run = json.loads(_run_row()) if isinstance(_run_row(), str) else _run_row()
    assert practice.review_sizing(nlv, run, caps.make_cfg()) is None
    assert practice.review_sizing("1282.05", {"practice": "damaged"}, {}) is None
    assert practice.review_sizing("1e-40", run, caps.make_cfg())["round_trip_commission_pct_by_size_pct"]["25"] == "2.00"


def test_the_ai_sees_its_own_past_sizes_so_they_are_not_multiplied_twice(tmp_path):
    now = dt.datetime(2026, 12, 8, 15, 0, tzinfo=UTC)
    row = {**caps.buy("SOXL", size=3)}
    scaled = practice.scale_buys({"decisions": [row]}, _run_row(), 25)["decisions"][0]
    reduced = {**scaled, "size_pct": 10.0, "risk_review": {"verdict": "REDUCE", "reason": "thin", "original_size_pct": 15.0}}
    with store_mod.DeskStore(tmp_path / "d.db") as st:
        st.create_research_run(
            research_id="r1", event_id="e1", trigger_type="NEWS", trigger_source="t", as_of_utc=now, started_utc=now, provider="p", model="m",
            prompt_version="v", target_symbols=["SOXL"], trigger_snapshot={}, holdings_snapshot={}, is_replay=False, latency={},
        )
        st.complete_research_run(
            research_id="r1", completed_utc=now, status="OK", model="m", market_view="", no_trade_reason="",
            decisions=[reduced], errors=[], latency={},
        )
        past = st.get_past_research_pit(before_utc=now + dt.timedelta(hours=1), limit=5)
        stored = st.get_research_detail("r1")["decisions"][0]
    seen = past[0]["decisions"][0]
    assert seen["size_pct"] == 3 and "15" not in json.dumps(seen["risk_review"]) and "ai_size_pct" not in seen
    assert (stored["size_pct"], stored["ai_size_pct"]) == (10.0, 3)  # the record itself keeps both


def test_a_damaged_run_record_does_not_stop_an_exit_review():
    clean = _decisions({"symbol": "FAZ", "action": "SELL", "size_pct": 0})
    assert practice.scale_buys(clean, "<unreadable>", 25) is clean


# ---- the real order path


def test_an_order_is_sized_on_the_practice_account(tmp_path):
    """15% of USD 1282.05 at the 40.10 limit = 4 shares; the broker's 128,205 would have given 479."""
    out = caps.run(tmp_path / "a.db", [caps.buy(size=15)], snap=_broker_snap(), before=lambda st: st.put_desk_run(_run_row()))
    assert out["placed"] == [("LABU", "BUY", 4, "desk:res_w2:LABU:BUY")]


def test_a_buy_is_refused_and_a_sell_still_works_when_the_snapshot_was_not_converted(tmp_path, monkeypatch):
    monkeypatch.setattr(practice, "apply", lambda *_a, **_k: None)
    out = caps.run(
        tmp_path / "a.db",
        [caps.buy(size=15), caps.sell()],
        snap=caps.make_snap(positions=[("SOXL", 100, 40)]),
        before=lambda st: st.put_desk_run(_run_row()),
    )
    assert out["placed"] == [("SOXL", "SELL", 100, "desk:res_w2:SOXL:SELL")]
    assert out["risk"]["BUY"]["reasons"] == [practice.UNCONVERTED_REASON]


# ---- broker orders of the archived run


@pytest.mark.parametrize(
    "ref,when,locked",
    [
        ("desk:res_old:TECL:SELL", START - dt.timedelta(minutes=30), False),  # the archived run's own sale
        ("desk:res_old:TECL:SELL", START + dt.timedelta(minutes=30), True),  # an old order filling NOW
        ("desk:res_other:TECL:SELL", START - dt.timedelta(minutes=30), True),  # nobody's order
    ],
)
def test_only_finished_trades_of_the_archived_run_are_ignored(tmp_path, ref, when, locked):
    with store_mod.DeskStore(tmp_path / "d.db") as st:
        st.put_desk_run(_run_row())
        ib = bs._RecIB(executions=[bs._fill(ref, "e1", 19.0, sym="TECL", price=93.85, side="SLD", time=when)])
        ex = bs._rec_ex(ib, tmp_path, clock=lambda: START + dt.timedelta(hours=1))
        ex.reconcile_orders(st)
        assert bool(st.get_reconciliation_lock()) is locked


# ---- screen


def test_overview_shows_the_practice_account(tmp_path):
    cfg = caps.make_cfg()
    with store_mod.DeskStore(tmp_path / "d.db") as st:
        st.put_desk_run(_run_row())
        _buy(st)
        st.save_holdings_snapshot(_broker_snap(positions=[("FAZ", "5", "36")], gross="195"))
        md = MarketDataService(store=st, daily_bars_override=caps.universe_bars(cfg))
        out = api._build_overview(st, cfg, md, T1, tmp_path / "S", tmp_path / "b.json")
    p = out["practice"]
    assert (p["start_hkd"], p["size_multiplier"]) == ("10000", "5")
    assert D(p["pnl_hkd"]).quantize(D("1")) == (D(14) * FX).quantize(D("1"))
    assert D(p["fees_usd"]) == 1 and D(p["broker_nlv_usd"]) == D("128205.13")
