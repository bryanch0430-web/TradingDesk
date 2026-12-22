"""new_run.py: archive the desk database and start an empty one, optionally as a HK$10,000 practice account. Offline."""

from __future__ import annotations

import datetime as dt
import json
import sqlite3
from decimal import Decimal

import pytest

from event_desk import ibkr, new_run
from event_desk import store as store_mod
from event_desk.tests import test_phase2_broker_state as bs

UTC = dt.timezone.utc
NOW = dt.datetime(2026, 12, 7, 23, 0, tzinfo=UTC)
OLD = "desk:res_old:TECL:SELL"
STUCK = "desk:res_s:LABU:SELL"


def _snap(positions=(), base="HKD", fx="7.8"):
    return {
        "source": "ibkr_paper",
        "connection_status": "CONNECTED",
        "taken_utc": NOW.isoformat(),
        "currency_info": {"base_currency": base, "fx_base_per_usd": fx, "native_values": {}},
        "values": {"NetLiquidation": Decimal("128000")},
        "positions": [{"symbol": s, "quantity": Decimal(q), "avg_cost": Decimal(1)} for s, q in positions],
        "open_orders": [],
    }


@pytest.fixture
def desk(tmp_path):
    db = tmp_path / "desk.db"
    with store_mod.DeskStore(db) as st:
        bs._order(st, OLD, sym="TECL", action="SELL", qty=19, created=NOW - dt.timedelta(hours=9))
        st.record_fill(fill_id="f1", order_ref=OLD, filled_qty=19, fill_price="93.85", fill_utc=NOW - dt.timedelta(hours=8), commission="1")
        st.update_order_state(OLD, status="FILLED")
    (tmp_path / "paper_baseline.json").write_text('{"net_liquidation": "127758.48"}', encoding="utf-8")
    return tmp_path


def _go(desk, *argv, snap=None):
    lines: list[str] = []

    def fetch():
        if isinstance(snap, Exception):
            raise snap
        return snap or _snap()

    code = new_run.main(
        list(argv), db_path=desk / "desk.db", baseline_path=desk / "paper_baseline.json", snapshot_fn=fetch, now=lambda: NOW, out=lines.append
    )
    return code, "\n".join(map(str, lines))


def _tree(desk):
    return {str(p.relative_to(desk)): p.read_bytes() for p in desk.rglob("*") if p.is_file() and not p.name.endswith(("-wal", "-shm"))}


def test_the_preview_changes_nothing(desk):
    with store_mod.DeskStore(desk / "desk.db") as st:
        orders = st.list_orders(limit=10)
    code, text = _go(desk, "--practice-hkd=10000", "--size-multiplier=5")
    assert code == 0 and "--yes" in text and "1282.05" in text
    assert not (desk / "archive").exists()
    with store_mod.DeskStore(desk / "desk.db") as st:
        assert st.list_orders(limit=10) == orders and st.get_desk_run() is None
        assert st.current_worker_lease() is None or st.current_worker_lease()["released_utc"]


def test_apply_starts_an_empty_practice_database_and_keeps_the_old_one(desk):
    code, text = _go(desk, "--practice-hkd=10000", "--size-multiplier=5", "--yes")
    assert code == 0, text
    kept = list((desk / "archive").rglob("desk.db"))
    assert len(kept) == 1
    con = sqlite3.connect(kept[0])
    assert con.execute("SELECT order_ref FROM orders").fetchall() == [(OLD,)] and con.execute("SELECT COUNT(*) FROM order_fills").fetchone() == (1,)
    con.close()
    assert "127758.48" in (kept[0].parent / "paper_baseline.json").read_text()
    with store_mod.DeskStore(desk / "desk.db") as st:
        run = st.get_desk_run()
        assert run["practice"]["start_usd"] == "1282.05" and run["practice"]["size_multiplier"] == "5"
        assert run["prior_order_refs"] == [OLD]
        assert st.list_orders(limit=10) == [] and st.list_fills_raw() == [] and st.get_reconciliation_lock() is None
        assert st.migrate_legacy_files({}) == {"news": 0, "decisions": 0}
        assert st.acquire_worker_lease(worker_instance_id="w", ttl_seconds=90, now_utc=NOW)  # a worker can start at once
        snap = {**_snap(), "account": "DU", "port": 4002}
        snap["values"] = {k: Decimal("128000") for k in ("NetLiquidation", "TotalCashValue", "AvailableFunds")}
        st.save_holdings_snapshot(snap)
    # the 30% drawdown stop now measures from the practice start, not from 127,758
    assert json.loads((desk / "paper_baseline.json").read_text())["net_liquidation"] == "1282.05"
    assert ibkr.check_drawdown(snap, 30, path=desk / "paper_baseline.json")["stopped"] is False


def test_a_second_run_still_knows_the_orders_of_the_first(desk):
    assert _go(desk, "--practice-hkd=10000", "--yes")[0] == 0
    code = new_run.main(
        ["--practice-hkd=10000", "--yes"],
        db_path=desk / "desk.db", baseline_path=desk / "paper_baseline.json", snapshot_fn=_snap,
        now=lambda: NOW + dt.timedelta(hours=1), out=lambda _s: None,
    )
    assert code == 0 and len(list((desk / "archive").rglob("desk.db"))) == 2
    with store_mod.DeskStore(desk / "desk.db") as st:
        assert st.get_desk_run()["prior_order_refs"] == [OLD]


def test_a_clean_database_without_a_practice_account(desk):
    assert _go(desk, "--yes")[0] == 0
    with store_mod.DeskStore(desk / "desk.db") as st:
        assert st.get_desk_run()["practice"] is None
    assert not (desk / "paper_baseline.json").exists()  # written again from the first real snapshot


@pytest.mark.parametrize(
    "snap,word",
    [
        (_snap(positions=[("TECL", "19")]), "TECL"),
        (_snap(base="USD", fx="1"), "HKD"),
        (ibkr.BrokerError("gateway down"), "gateway down"),
    ],
)
def test_refuses_with_shares_held_no_fx_or_no_gateway(desk, snap, word):
    before = _tree(desk)
    code, text = _go(desk, "--practice-hkd=10000", "--yes", snap=snap)
    assert code != 0 and word in text
    assert _tree(desk).keys() == before.keys()


def test_refuses_while_a_worker_runs(desk):
    with store_mod.DeskStore(desk / "desk.db") as st:
        st.acquire_worker_lease(worker_instance_id="live", ttl_seconds=90, now_utc=NOW)
    code, text = _go(desk, "--practice-hkd=10000", "--yes")
    assert code != 0 and "90" in text and not (desk / "archive").exists()


def test_an_open_order_stops_it_until_it_is_named(desk):
    with store_mod.DeskStore(desk / "desk.db") as st:
        bs._order(st, STUCK, sym="LABU", action="SELL", qty=7, created=NOW - dt.timedelta(days=2), status="PRE_SUBMITTED")
    code, text = _go(desk, "--practice-hkd=10000", "--yes")
    assert code != 0 and STUCK in text and not (desk / "archive").exists()
    assert _go(desk, "--practice-hkd=10000", f"--gone-at-ibkr={STUCK}", "--yes")[0] == 0


def test_a_failed_move_puts_everything_back(desk, monkeypatch):
    real, calls = new_run.os.replace, []

    def flaky(a, b):
        calls.append(a)
        if len(calls) == 2:
            raise PermissionError("in use")
        return real(a, b)

    monkeypatch.setattr(new_run.os, "replace", flaky)
    code, text = _go(desk, "--practice-hkd=10000", "--yes")
    monkeypatch.undo()
    assert code != 0 and "in use" in text
    assert "127758.48" in (desk / "paper_baseline.json").read_text()
    with store_mod.DeskStore(desk / "desk.db") as st:
        assert [o["order_ref"] for o in st.list_orders(limit=10)] == [OLD] and st.get_desk_run() is None
        assert st.acquire_worker_lease(worker_instance_id="w", ttl_seconds=90, now_utc=NOW)


@pytest.mark.parametrize("arg", ["--practice-hkd=0", "--practice-hkd=abc", "--size-multiplier=50"])
def test_bad_numbers_are_refused(desk, arg):
    code, _ = _go(desk, "--practice-hkd=10000", arg, "--yes")
    assert code != 0 and not (desk / "archive").exists()


def test_refuses_while_the_api_still_has_the_database_open(desk):
    """A real open connection, as the Desk API window has: Windows refuses the move, and nothing may be left half done."""
    with store_mod.DeskStore(desk / "desk.db") as api_side:
        code, text = _go(desk, "--practice-hkd=10000", "--yes")
        assert code != 0 and "Desk API" in text
        assert [o["order_ref"] for o in api_side.list_orders(limit=10)] == [OLD] and api_side.get_desk_run() is None
    assert not (desk / "archive").exists() or not any((desk / "archive").iterdir())
    assert "127758.48" in (desk / "paper_baseline.json").read_text() and not list(desk.glob("desk.db.new*"))
    assert _go(desk, "--practice-hkd=10000", "--yes")[0] == 0  # works once the API is closed
