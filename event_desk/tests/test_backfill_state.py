import datetime as dt
import json
from decimal import Decimal
from types import SimpleNamespace

from event_desk import release_guard
from event_desk.backfill_state import capture_outage_state, entry_as_of
from event_desk.store import DeskStore

UTC = dt.timezone.utc
GAP_START = dt.datetime(2026, 12, 15, 18, 10, 53, tzinfo=UTC)
GAP_END = dt.datetime(2026, 12, 16, 4, 54, tzinfo=UTC)

CFG = {
    "etfs": [
        SimpleNamespace(symbol="FAZ", side="SHORT"),
        SimpleNamespace(symbol="ERY", side="SHORT"),
        SimpleNamespace(symbol="TZA", side="SHORT"),
        SimpleNamespace(symbol="SPXU", side="SHORT"),
        SimpleNamespace(symbol="SOXL", side="LONG"),
    ],
    "profitability": {"default_trailing_stop_pct": 6.0, "inverse_max_holding_days": 3},
}


def _pos(sym, qty, cost, sec="STK"):
    return {"symbol": sym, "quantity": str(qty), "avg_cost": str(cost), "sec_type": sec}


def _snap(taken, positions=(), status="CONNECTED", open_orders=()):
    return {
        "taken_utc": taken, "source": "ibkr_paper" if status == "CONNECTED" else "unavailable",
        "account": "DU***", "port": 4002, "connection_status": status, "values": {},
        "positions": list(positions), "open_orders": list(open_orders),
    }


def _research(st, rid, sym, stop_pct, days):
    with st._lock:
        st._conn.execute(
            "INSERT INTO research_runs (research_id, event_id, trigger_type, trigger_source, as_of_utc, "
            "started_utc, provider, model, prompt_version, status, decisions_json, trigger_snapshot_json, "
            "holdings_snapshot_json) VALUES (?,'e','NEWS','x','2026-12-15T16:00:00+00:00',"
            "'2026-12-15T16:00:00+00:00','p','m','v','DONE',?, '{}', '{}')",
            (rid, json.dumps([{"symbol": sym, "action": "BUY", "stop_pct": stop_pct, "holding_days": days}])),
        )


def _order(st, ref, sym, action="BUY", status="FILLED", created="2026-12-15T16:40:00+00:00",
           first_fill="2026-12-15T16:43:00+00:00", research="r1", qty=79, remaining=0):
    with st._lock:
        st._conn.execute(
            "INSERT INTO orders (order_ref, intent_key, risk_id, research_id, event_id, account_masked, port, "
            "symbol, action, order_type, tif, quantity, status, filled_qty, remaining_qty, avg_fill_price, "
            "created_utc, first_fill_utc) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (ref, "ik_" + ref, "rk", research, "e", "DU***", 4002, sym, action, "MKT", "DAY", qty, status,
             qty - remaining, remaining, "40.2", created, first_fill),
        )


def _fill(st, fill_id, order_ref, sym, action, utc, qty=10):
    with st._lock:
        st._conn.execute(
            "INSERT INTO order_fills (fill_id, order_ref, research_id, symbol, action, filled_qty, fill_price, "
            "fill_utc, cumulative_qty, remaining_qty) VALUES (?,?,?,?,?,?,?,?,?,0)",
            (fill_id, order_ref, "r1", sym, action, qty, "40.0", utc, qty),
        )


def _capture(st, gap_end=GAP_END):
    return capture_outage_state(st, CFG, gap_start=GAP_START, gap_end=gap_end, basis="heartbeat")


def _faz_setup(st, snapshot_taken="2026-12-15T18:10:53+00:00"):
    st.save_holdings_snapshot(_snap(snapshot_taken, [_pos("FAZ", 79, "40.22266125")]))
    _research(st, "r1", "FAZ", 2.5, 1)
    _order(st, "ord_faz", "FAZ")


def test_capture_uses_snapshot_before_gap(tmp_path):
    with DeskStore(tmp_path / "desk.db") as st:
        _faz_setup(st)
        st.save_holdings_snapshot(_snap("2026-12-15T22:00:00+00:00", [], status="DISCONNECTED"))
        st.save_holdings_snapshot(_snap("2026-12-16T01:00:00+00:00", [], status="DISCONNECTED"))
        state = _capture(st)
        assert len(state.positions) == 1
        p = state.positions[0]
        assert p.symbol == "FAZ" and p.qty == Decimal("79") and p.avg_cost == Decimal("40.22266125")
        assert p.side == "SHORT" and p.entry_order_ref == "ord_faz" and p.entry_research_id == "r1"
        assert p.stop_pct == 2.5 and p.holding_days == 1
        assert state.gap_start == GAP_START and state.gap_end == GAP_END and state.basis == "heartbeat"


def test_entry_as_of_ignores_later_orders(tmp_path):
    with DeskStore(tmp_path / "desk.db") as st:
        _research(st, "r1", "FAZ", 2.5, 1)
        _research(st, "r2", "FAZ", 9.0, 5)
        _order(st, "early", "FAZ", research="r1", created="2026-12-15T16:40:00+00:00",
               first_fill="2026-12-15T16:43:00+00:00")
        _order(st, "late", "FAZ", research="r2", created="2026-12-15T19:59:00+00:00",
               first_fill="2026-12-15T20:00:00+00:00")
        e = entry_as_of(st, "FAZ", dt.datetime(2026, 12, 15, 18, 10, tzinfo=UTC))
        assert e["order_ref"] == "early" and e["research_id"] == "r1"
        assert e["stop_pct"] == 2.5 and e["holding_days"] == 1
        assert entry_as_of(st, "FAZ", dt.datetime(2026, 12, 15, 12, 0, tzinfo=UTC)) is None


def test_peak_none_when_watermark_updated_after_gap(tmp_path):
    with DeskStore(tmp_path / "desk.db") as st:
        _faz_setup(st)
        st.update_position_watermark("FAZ", "ord_faz", Decimal("40.45"), Decimal("40.2"),
                                     dt.datetime(2026, 12, 16, 4, 38, tzinfo=UTC))
        assert _capture(st).positions[0].peak is None
        st.update_position_watermark("FAZ", "ord_faz", Decimal("40.45"), Decimal("40.2"),
                                     dt.datetime(2026, 12, 15, 18, 9, tzinfo=UTC))
        assert _capture(st).positions[0].peak == Decimal("40.45")


def test_spent_records_received_time(tmp_path):
    with DeskStore(tmp_path / "desk.db") as st:
        st.save_holdings_snapshot(_snap("2026-12-15T18:10:53+00:00", [_pos("SPXU", 50, "10")]))
        recv = dt.datetime(2026, 12, 15, 18, 7, 43, tzinfo=UTC)
        ins, ev_id = st.ingest_exit_event(
            symbol="SPXU", reason_code="TRAILING_STOP", detail="d",
            payload={"symbol": "SPXU", "reason_code": "TRAILING_STOP"}, now_utc=recv, market_session="RTH",
        )
        assert ins and ev_id == "ev_exit_SPXU_TRAILING_STOP_2026-12-15"
        state = _capture(st)
        assert state.spent[("SPXU", "TRAILING_STOP", "2026-12-15")] == recv


def test_excluded_symbols_skipped(tmp_path):
    sym = sorted(release_guard.EXCLUDED_SYMBOLS)[0]
    with DeskStore(tmp_path / "desk.db") as st:
        cfg = {**CFG, "etfs": [*CFG["etfs"], SimpleNamespace(symbol=sym, side="LONG")]}
        st.save_holdings_snapshot(_snap("2026-12-15T18:10:53+00:00", [_pos(sym, 5, "1"), _pos("FAZ", 79, "40")]))
        state = capture_outage_state(st, cfg, gap_start=GAP_START, gap_end=GAP_END, basis="heartbeat")
        assert [p.symbol for p in state.positions] == ["FAZ"]


def test_non_stk_and_unlisted_skipped(tmp_path):
    with DeskStore(tmp_path / "desk.db") as st:
        st.save_holdings_snapshot(_snap("2026-12-15T18:10:53+00:00", [
            _pos("FAZ", 79, "40", sec="OPT"), _pos("ZZZ", 5, "1"), _pos("ERY", 0, "3"), _pos("TZA", 4, "5"),
        ]))
        assert [p.symbol for p in _capture(st).positions] == ["TZA"]


def test_working_sell_at_gap_start_skips_symbol(tmp_path):
    with DeskStore(tmp_path / "desk.db") as st:
        _faz_setup(st)
        _order(st, "sell1", "FAZ", action="SELL", status="PRE_SUBMITTED", created="2026-12-15T18:00:00+00:00",
               first_fill=None, qty=79, remaining=79)
        state = _capture(st)
        assert state.skipped["FAZ"] == "REAL_SELL_WORKING" and state.positions == ()


def test_partial_working_sell_reduces_qty(tmp_path):
    with DeskStore(tmp_path / "desk.db") as st:
        st.save_holdings_snapshot(_snap(
            "2026-12-15T18:10:53+00:00", [_pos("ERY", 100, "3")],
            open_orders=[{"symbol": "ERY", "action": "SELL", "quantity": "40", "order_ref": "brk1"}],
        ))
        state = _capture(st)
        assert state.positions[0].qty == Decimal("60") and "ERY" not in state.skipped


def test_sell_created_after_gap_start_ignored(tmp_path):
    with DeskStore(tmp_path / "desk.db") as st:
        _faz_setup(st)
        _order(st, "sell2", "FAZ", action="SELL", status="SUBMITTED", created="2026-12-15T18:30:00+00:00",
               first_fill=None, qty=79, remaining=79)
        assert _capture(st).positions[0].qty == Decimal("79")


def test_real_fill_inside_gap_sets_stop_at(tmp_path):
    with DeskStore(tmp_path / "desk.db") as st:
        st.save_holdings_snapshot(_snap("2026-12-15T18:10:53+00:00", [_pos("ERY", 30, "3")]))
        _order(st, "sell_ery", "ERY", action="SELL", status="FILLED", created="2026-12-16T14:29:00+00:00",
               first_fill="2026-12-16T14:30:00+00:00", qty=30)
        _fill(st, "f1", "sell_ery", "ERY", "SELL", "2026-12-16T14:30:00+00:00")
        _fill(st, "f0", "sell_ery", "ERY", "SELL", "2026-12-15T10:00:00+00:00")  # before the gap: ignored
        state = _capture(st, gap_end=dt.datetime(2026, 12, 16, 15, 0, tzinfo=UTC))
        assert state.stop_at["ERY"] == dt.datetime(2026, 12, 16, 14, 30, tzinfo=UTC)
        assert "ERY" not in state.skipped


def test_position_changed_without_fill_record_skips(tmp_path):
    with DeskStore(tmp_path / "desk.db") as st:
        st.save_holdings_snapshot(_snap("2026-12-15T18:10:53+00:00", [_pos("TZA", 69, "5")]))
        st.save_holdings_snapshot(_snap("2026-12-16T05:00:00+00:00", []))
        state = _capture(st)
        assert state.skipped["TZA"] == "REAL_POSITION_CHANGED" and state.positions == ()


def test_position_change_explained_by_fill_is_not_skipped(tmp_path):
    with DeskStore(tmp_path / "desk.db") as st:
        st.save_holdings_snapshot(_snap("2026-12-15T18:10:53+00:00", [_pos("TZA", 69, "5")]))
        st.save_holdings_snapshot(_snap("2026-12-16T05:00:00+00:00", []))
        _order(st, "s", "TZA", action="SELL", status="FILLED", first_fill="2026-12-16T14:30:00+00:00")
        _fill(st, "f", "s", "TZA", "SELL", "2026-12-16T03:00:00+00:00")
        state = _capture(st)
        assert "TZA" not in state.skipped and "TZA" in state.stop_at


def test_store_new_reads(tmp_path):
    with DeskStore(tmp_path / "desk.db") as st:
        st.update_position_watermark("FAZ", "k", Decimal("41"), Decimal("40"),
                                     dt.datetime(2026, 12, 15, 18, 9, tzinfo=UTC))
        assert st.get_position_watermark_row("FAZ", "k") == (Decimal("41"), dt.datetime(2026, 12, 15, 18, 9, tzinfo=UTC))
        assert st.get_position_watermark_row("FAZ", "nope") is None
        st.save_holdings_snapshot(_snap("2026-12-15T10:00:00+00:00", [], status="DISCONNECTED"))
        st.save_holdings_snapshot(_snap("2026-12-16T05:00:00+00:00", [_pos("FAZ", 1, "1")]))
        snap = st.first_connected_snapshot_at_or_after(GAP_END)
        assert snap["taken_utc"].startswith("2026-12-16T05:00:00")
        assert st.first_connected_snapshot_at_or_after(dt.datetime(2026, 12, 17, tzinfo=UTC)) is None
        assert st.list_events_by_type("POSITION_EXIT") == []
