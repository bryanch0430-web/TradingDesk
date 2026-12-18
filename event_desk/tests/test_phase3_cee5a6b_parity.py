"""Phase 3 revert round: the lock-time SELL cap inputs and the exit entry parameters are those of cee5a6b again.

1. ibkr._lock_refusal_final counts another active desk SELL at the desk's remaining quantity and skips the broker copy
   of it (same orderRef) before reading its quantity, exactly as at cee5a6b.
2. exits._latest_entry_for_symbol / backfill_state.entry_as_of: the cee5a6b rule only, None included; the effective
   stop, the watermark key and the backfill entry time equal the cee5a6b expressions. Lots are never used for them.

Offline only: tmp SQLite and the fake IB gateways of the Phase 2 tests.
"""

from __future__ import annotations

import datetime as dt
import random
from decimal import Decimal
from types import SimpleNamespace

import pytest

from event_desk import backfill_state, exits, order_state, positions, settings
from event_desk import store as store_mod
from event_desk.tests import test_phase1_lease_gate as lg
from event_desk.tests import test_phase2_broker_state as bs
from event_desk.tests import test_phase3_exit_engine as xe

SYM = "SOXL"
MON = xe.MON


# ---------------------------------------------------------------- reference: the cee5a6b entry rules, copied verbatim


def _ref_live(store, symbol):
    """cee5a6b exits._latest_entry_for_symbol."""
    sym = symbol.upper()
    orders = store.list_orders(symbol=sym, limit=20)
    for o in orders:
        if o["action"] != "BUY" or o["status"] not in order_state.ENTRY_SOURCE_STATUSES:
            continue
        detail = store.get_research_detail(o["research_id"])
        stop_pct = None
        holding_days = None
        playbook = None
        if detail:
            for dec in detail.get("decisions") or []:
                if str(dec.get("symbol") or "").upper() == sym and dec.get("action") == "BUY":
                    stop_pct = float(dec.get("stop_pct") or 0)
                    holding_days = int(dec.get("holding_days") or 0)
                    playbook = dec.get("playbook")
                    break
        entry_ts = o.get("first_fill_utc") or o.get("sent_utc") or o.get("created_utc")
        return {
            "order_ref": o["order_ref"],
            "research_id": o["research_id"],
            "entry_utc": entry_ts,
            "entry_price": o.get("avg_fill_price") or o.get("decision_ref_price"),
            "stop_pct": stop_pct,
            "holding_days": holding_days,
            "playbook": playbook,
        }
    return None


def _ref_as_of(store, symbol, as_of_utc):
    """cee5a6b backfill_state.entry_as_of."""
    sym = symbol.upper()
    for o in store.list_orders(symbol=sym, limit=50):
        if o["action"] != "BUY" or o["status"] not in order_state.ENTRY_SOURCE_STATUSES:
            continue
        first_fill = o.get("first_fill_utc")
        if not first_fill or settings.parse_utc(first_fill) > as_of_utc:
            continue
        stop_pct = None
        holding_days = None
        playbook = None
        detail = store.get_research_detail(o["research_id"])
        if detail:
            for dec in detail.get("decisions") or []:
                if str(dec.get("symbol") or "").upper() == sym and dec.get("action") == "BUY":
                    stop_pct = float(dec.get("stop_pct") or 0)
                    holding_days = int(dec.get("holding_days") or 0)
                    playbook = dec.get("playbook")
                    break
        return {
            "order_ref": o["order_ref"],
            "research_id": o["research_id"],
            "entry_utc": first_fill,
            "entry_price": o.get("avg_fill_price") or o.get("decision_ref_price"),
            "stop_pct": stop_pct,
            "holding_days": holding_days,
            "playbook": playbook,
        }
    return None


def _decisions(monkeypatch, st, stop=5, days=2):
    monkeypatch.setattr(
        st,
        "get_research_detail",
        lambda rid: {"decisions": [{"symbol": SYM, "action": "BUY", "stop_pct": stop, "holding_days": days, "playbook": rid}]},
    )


def _set_status(st, ref, status):
    st._conn.execute("UPDATE orders SET status = ? WHERE order_ref = ?", (status, ref))


# ---------------------------------------------------------------- 1. lock-time SELL cap: cee5a6b inputs


def test_lock_cap_review_scenario_partly_filled_desk_sell_counts_its_desk_remaining(tmp_path):
    # lock set; desk SELL X of 30 with 20 filled recorded (desk remaining 10); the broker copy of X reads remaining 30;
    # broker position 90; the exit SELL 80 = 90 - 10 passes (cee5a6b: X counted at 10 and its broker copy skipped)
    cfg, clock = lg._cfg(), lg._Clock(bs.NOW)
    x = "desk:x:SOXL:SELL"
    with bs._db(tmp_path) as st:
        bs._order(st, x, action="SELL", qty=30, status="SUBMITTED")
        assert st.record_fill(fill_id="x1", order_ref=x, filled_qty=20, fill_price="41", fill_utc=bs.NOW - dt.timedelta(minutes=1))
        row = st.get_order(x)
        assert row["status"] in order_state.ACTIVE_STATUSES and int(row["remaining_qty"]) == 10
        intent = bs._sell_intent(st, cfg, clock, tmp_path, held=90, desk_qty=110)
        assert intent.quantity == 80
        st.set_reconciliation_lock(reasons=["POSITION_MISMATCH"], run_id=None, now_utc=bs.NOW)
        ib = bs._OpenIB(90, [bs._ext(x, qty=30)])  # remaining 30 as the broker reports it
        res = bs._gate(st, cfg, clock, tmp_path, ib)(intent, st)
        assert [int(o.totalQuantity) for _c, o in ib.placed] == [80] and res["status"] != "BLOCKED"


def test_lock_cap_broker_copy_of_a_desk_sell_with_unreadable_quantity_never_refuses(tmp_path):
    # the broker copy of another desk SELL (same orderRef) has no readable quantity: skipped before it is read, so the
    # exit SELL still passes (cee5a6b); a copy that were read would raise and refuse the SELL
    ref = "desk:other:SOXL:SELL"
    t = bs._ext(ref, qty=30)
    t.order.totalQuantity = None
    t.orderStatus.remaining = None
    ib = bs._OpenIB(100, [t])
    intent, res, _row = bs._lock_sell(tmp_path, held=100, ib=ib, desk_other=(ref, 30))
    assert intent.quantity == 70 and [int(o.totalQuantity) for _c, o in ib.placed] == [70] and res["status"] != "BLOCKED"


# ---------------------------------------------------------------- 2. entry parameters: the cee5a6b rule only


def _held_lot_a(st, t0):
    xe._buy_row(st, "desk:a:SOXL:BUY", created=t0)
    xe._fill(st, "desk:a:SOXL:BUY", "fa", 10, "40", t0 + dt.timedelta(minutes=1))


def test_a_partly_filled_then_cancelled_add_on_is_not_the_entry(tmp_path, monkeypatch):
    t0 = MON - dt.timedelta(days=2)
    with store_mod.DeskStore(tmp_path / "a.db") as st:
        _decisions(monkeypatch, st)
        _held_lot_a(st, t0)
        b = "desk:b:SOXL:BUY"
        xe._buy_row(st, b, created=t0 + dt.timedelta(hours=1))
        xe._fill(st, b, "fb", 4, "41", t0 + dt.timedelta(hours=1, minutes=1))
        assert st.update_order_state(b, status="CANCEL_REQUESTED", cancel_requested_utc=t0 + dt.timedelta(hours=1, minutes=2))
        assert st.update_order_state(b, status="CANCELLED", completed_utc=t0 + dt.timedelta(hours=1, minutes=3))
        live = exits._latest_entry_for_symbol(st, SYM)
        assert live == _ref_live(st, SYM) and live["order_ref"] == "desk:a:SOXL:BUY"
        back = backfill_state.entry_as_of(st, SYM, MON)
        assert back == _ref_as_of(st, SYM, MON) and back["order_ref"] == "desk:a:SOXL:BUY"


def test_b_a_still_working_unfilled_add_on_is_the_entry(tmp_path, monkeypatch):
    t0 = MON - dt.timedelta(days=2)
    with store_mod.DeskStore(tmp_path / "b.db") as st:
        _decisions(monkeypatch, st)
        _held_lot_a(st, t0)
        xe._buy_row(st, "desk:b:SOXL:BUY", created=t0 + dt.timedelta(hours=1))  # SUBMITTED, zero fills
        live = exits._latest_entry_for_symbol(st, SYM)
        assert live == _ref_live(st, SYM) and live["order_ref"] == "desk:b:SOXL:BUY"
        back = backfill_state.entry_as_of(st, SYM, MON)  # the as-of rule needs a first fill, as at cee5a6b
        assert back == _ref_as_of(st, SYM, MON) and back["order_ref"] == "desk:a:SOXL:BUY"


def test_c_lots_used_up_and_a_manual_top_up_keep_the_cee5a6b_entry_live_and_as_of(tmp_path, monkeypatch):
    t0 = MON - dt.timedelta(days=5)
    with store_mod.DeskStore(tmp_path / "c.db") as st:
        _decisions(monkeypatch, st, stop=5, days=1)
        xe._buy_row(st, "desk:b1:SOXL:BUY", created=t0)
        xe._fill(st, "desk:b1:SOXL:BUY", "fb1", 10, "100", t0 + dt.timedelta(minutes=1))
        xe._sell_row(st, "desk:s1:SOXL:SELL", created=t0 + dt.timedelta(hours=1))
        st.update_order_state("desk:s1:SOXL:SELL", status="SUBMITTED")
        xe._fill(st, "desk:s1:SOXL:SELL", "fs1", 10, "101", t0 + dt.timedelta(hours=1, minutes=1))
        assert positions.newest_open_lot(st.position_lots(), SYM) is None  # every desk lot used up (display view)
        live = exits._latest_entry_for_symbol(st, SYM)
        assert live == _ref_live(st, SYM) and live["order_ref"] == "desk:b1:SOXL:BUY"
        back = backfill_state.entry_as_of(st, SYM, MON)
        assert back == _ref_as_of(st, SYM, MON) and back["order_ref"] == "desk:b1:SOXL:BUY" and back["holding_days"] == 1


# ---------------------------------------------------------------- where the cee5a6b rule finds nothing: no entry, as before

GAP_START = MON
GAP_END = MON + dt.timedelta(hours=2)
BACKFILL_CFG = {
    "etfs": [SimpleNamespace(symbol=SYM, side="LONG")],
    "profitability": {
        "default_trailing_stop_pct": 6.0,
        "default_take_profit_pct": 0,
        "inverse_max_holding_days": 3,
        "eod_exit_minutes_before_close": 0,
    },
}


def _assert_no_entry_defaults(st, entry):
    """cee5a6b with no entry: default stop, "cost:{avg_cost}" watermark key, and in the backfill capture no entry ref,
    entry time = gap start, no holding-day limit for a LONG fund, the peak stored under the cost key."""
    assert entry is None
    assert exits._effective_stop_pct(entry, 6.0) == 6.0 and exits._stop_source(entry, 6.0) == "default"
    assert exits._watermark_key(entry, Decimal("40")) == "cost:40"
    st.update_position_watermark(SYM, "cost:40", Decimal("50"), Decimal("40"), GAP_START - dt.timedelta(days=1), mark_source="daily_close")
    st.save_holdings_snapshot(xe._snap(GAP_START - dt.timedelta(minutes=1), qty="4", avg="40", age_s=0))
    state = backfill_state.capture_outage_state(st, BACKFILL_CFG, gap_start=GAP_START, gap_end=GAP_END, basis="heartbeat")
    assert len(state.positions) == 1
    pos = state.positions[0]
    assert pos.entry_order_ref == "" and pos.entry_research_id == "" and pos.entry_utc == GAP_START
    assert pos.stop_pct == 6.0 and pos.holding_days == exits._max_holding_days(None, "LONG", 3) == 0
    assert pos.peak == Decimal("50")


@pytest.mark.parametrize(("hidden", "as_of"), [(21, None), (51, MON)])
def test_d_more_newer_rows_than_the_window_give_no_entry(tmp_path, monkeypatch, hidden, as_of):
    t0 = MON - dt.timedelta(days=2)
    with store_mod.DeskStore(tmp_path / "d.db") as st:
        _decisions(monkeypatch, st, stop=9, days=4)
        _held_lot_a(st, t0)
        for k in range(hidden):  # newer BUY rows that never reached the broker: not an entry status
            ref = f"desk:n{k}:SOXL:BUY"
            lg._create_pending(st, ref, created=t0 + dt.timedelta(hours=1, minutes=k))
            _set_status(st, ref, order_state.BLOCKED)
        ref_entry = _ref_live(st, SYM) if as_of is None else _ref_as_of(st, SYM, as_of)
        assert ref_entry is None  # the cee5a6b rule finds nothing inside its window
        assert positions.newest_open_lot(st.position_lots(), SYM) is not None  # the lot view still shows the lot
        e = exits._latest_entry_for_symbol(st, SYM) if as_of is None else backfill_state.entry_as_of(st, SYM, as_of)
        if as_of is None:
            assert e is None and exits._effective_stop_pct(e, 6.0) == 6.0 and exits._watermark_key(e, Decimal("40")) == "cost:40"
        else:
            _assert_no_entry_defaults(st, e)


def test_own_buy_partly_filled_then_cancelled_gives_no_entry(tmp_path, monkeypatch):
    # the only desk BUY was partly filled then CANCELLED: not an entry status, the cee5a6b rule finds nothing
    t0 = MON - dt.timedelta(days=2)
    with store_mod.DeskStore(tmp_path / "e.db") as st:
        _decisions(monkeypatch, st)
        a = "desk:a:SOXL:BUY"
        xe._buy_row(st, a, created=t0)
        xe._fill(st, a, "fa", 4, "40", t0 + dt.timedelta(minutes=1))
        assert st.update_order_state(a, status="CANCEL_REQUESTED", cancel_requested_utc=t0 + dt.timedelta(minutes=2))
        assert st.update_order_state(a, status="CANCELLED", completed_utc=t0 + dt.timedelta(minutes=3))
        assert _ref_live(st, SYM) is None and _ref_as_of(st, SYM, MON) is None
        assert exits._latest_entry_for_symbol(st, SYM) is None
        plan = exits.position_plan(symbol=SYM, avg_cost="40", store=st, cfg=xe._cfg(), now_utc=MON)
        assert plan["stop_source"] == "default"
        _assert_no_entry_defaults(st, backfill_state.entry_as_of(st, SYM, GAP_START))


def test_unreadable_lots_never_matter_for_the_entry(tmp_path, monkeypatch):
    t0 = MON - dt.timedelta(days=2)
    with store_mod.DeskStore(tmp_path / "u.db") as st:
        _decisions(monkeypatch, st)
        _held_lot_a(st, t0)

        def boom(*_a, **_k):
            raise RuntimeError("fills table locked")

        monkeypatch.setattr(st, "position_lots", boom)
        assert exits._latest_entry_for_symbol(st, SYM) == _ref_live(st, SYM) is not None
        assert backfill_state.entry_as_of(st, SYM, MON) == _ref_as_of(st, SYM, MON) is not None


def test_cee5a6b_stop_and_key_helpers():
    e = {"order_ref": "desk:x:SOXL:BUY", "stop_pct": 20.0}
    assert exits._effective_stop_pct(e, 6.0) == 20.0 and exits._watermark_key(e, Decimal("40")) == "desk:x:SOXL:BUY"
    assert exits._stop_source(e, 6.0) == "decision"
    assert exits._effective_stop_pct({"order_ref": "r", "stop_pct": -5.0}, 6.0) == -5.0  # cee5a6b: a negative stop is off
    assert exits._effective_stop_pct({"order_ref": "r", "stop_pct": 0.0}, 6.0) == 6.0
    assert exits._effective_stop_pct(None, 6.0) == 6.0 and exits._watermark_key(None, Decimal("40")) == "cost:40"
    assert exits._watermark_key({"order_ref": "", "stop_pct": 5.0}, Decimal("40")) == "cost:40"


# ---------------------------------------------------------------- parity over random order / fill histories

_STATUSES = sorted(order_state.ALL_STATUSES)


def _random_history(st, rnd: random.Random, t0: dt.datetime) -> list[dt.datetime]:
    n = rnd.choice([1, 3, 8, 15, 19, 20, 21, 25, 40, 49, 50, 51, 60])
    times = []
    for i in range(n):
        created = t0 + dt.timedelta(minutes=7 * i)
        ref = f"desk:r{i}:{SYM}:{'BUY' if rnd.random() < 0.7 else 'SELL'}"
        if ref.endswith("SELL"):
            xe._sell_row(st, ref, created=created)
            st.update_order_state(ref, status="SUBMITTED")
        else:
            xe._buy_row(st, ref, created=created)
        if rnd.random() < 0.6:
            for j in range(rnd.choice([1, 1, 2])):
                at = created + dt.timedelta(minutes=1 + j)
                st.record_fill(
                    fill_id=f"f{i}_{j}", order_ref=ref, filled_qty=rnd.randint(1, 8), fill_price=str(rnd.choice([39, 40, 41])), fill_utc=at
                )
                times.append(at)
        _set_status(st, ref, rnd.choice(_STATUSES))
        times.append(created)
    return times


def _ref_stop(entry, default_stop):
    """cee5a6b exits._effective_stop_pct, verbatim."""
    return entry["stop_pct"] if (entry and entry.get("stop_pct")) else default_stop


def _ref_key(entry, avg_cost):
    """cee5a6b inline watermark key (check_position_exits / position_plan / capture_outage_state), verbatim."""
    return str(entry["order_ref"]) if (entry and entry.get("order_ref")) else f"cost:{avg_cost}"


def _ref_entry_utc(entry, gap_start):
    """cee5a6b backfill_state.capture_outage_state entry time, verbatim."""
    return settings.parse_utc(entry["entry_utc"]) if entry and entry.get("entry_utc") else gap_start


@pytest.mark.parametrize("seed", range(60))
def test_parity_with_the_cee5a6b_rule_for_every_history(tmp_path, monkeypatch, seed):
    rnd = random.Random(seed)
    t0 = MON - dt.timedelta(days=4)
    cost = Decimal("40.25")
    with store_mod.DeskStore(tmp_path / f"p{seed}.db") as st:
        monkeypatch.setattr(
            st,
            "get_research_detail",
            lambda rid: (
                None
                if rid.endswith("7:SOXL:BUY")
                else {"decisions": [{"symbol": SYM, "action": "BUY", "stop_pct": len(rid) % 7, "holding_days": len(rid) % 3, "playbook": rid}]}
            ),
        )
        times = _random_history(st, rnd, t0)
        ref = _ref_live(st, SYM)
        new = exits._latest_entry_for_symbol(st, SYM)
        assert new == ref  # dict equal, or both None
        assert new == exits.entry_params(st, SYM)
        for default in (2.0, 6.0):
            assert exits._effective_stop_pct(new, default) == _ref_stop(ref, default)
        assert exits._watermark_key(new, cost) == _ref_key(ref, cost)
        for as_of in [MON, *rnd.sample(times, min(4, len(times)))]:
            ref_b = _ref_as_of(st, SYM, as_of)
            new_b = backfill_state.entry_as_of(st, SYM, as_of)
            assert new_b == ref_b  # dict equal, or both None
            for default in (2.0, 6.0):
                assert exits._effective_stop_pct(new_b, default) == _ref_stop(ref_b, default)
            assert exits._watermark_key(new_b, cost) == _ref_key(ref_b, cost)
            assert backfill_state._entry_utc(new_b, as_of) == _ref_entry_utc(ref_b, as_of)
