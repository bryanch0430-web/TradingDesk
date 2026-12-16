import datetime as dt

from event_desk.backfill_rules import backfill_enabled
from event_desk.store import DeskStore

UTC = dt.timezone.utc


def _cfg(**over):
    cfg = {"downtime_backfill": {"enabled": True}, "execution": {"mode": "paper_submit", "port": 4002}}
    for k, v in over.items():
        cfg[k] = v
    return cfg


def test_backfill_enabled_requires_flag_paper_and_port():
    assert backfill_enabled(_cfg()) is True
    assert backfill_enabled(_cfg(execution={"mode": "log_only", "port": 4002})) is True
    assert backfill_enabled(_cfg(downtime_backfill={"enabled": False})) is False
    assert backfill_enabled(_cfg(execution={"mode": "paper_submit", "port": 4001})) is False
    assert backfill_enabled(_cfg(execution={"mode": "live", "port": 4002})) is False
    assert backfill_enabled({"execution": {"mode": "paper_submit", "port": 4002}}) is False


def test_heartbeat_roundtrip(tmp_path):
    with DeskStore(tmp_path / "desk.db") as st:
        assert st.get_heartbeat() is None
        st.set_heartbeat(dt.datetime(2026, 12, 15, 18, 10, tzinfo=UTC))
        st.set_heartbeat(dt.datetime(2026, 12, 16, 4, 54, tzinfo=UTC))
        assert st.get_heartbeat() == dt.datetime(2026, 12, 16, 4, 54, tzinfo=UTC)


def _exit_row(**over):
    row = {
        "outage_id": "out_1", "symbol": "SOXL", "reason_code": "TRAILING_STOP", "ny_date": "2026-12-15",
        "status": "PENDING",
    }
    row.update(over)
    return row


def test_insert_downtime_exit_is_idempotent(tmp_path):
    with DeskStore(tmp_path / "desk.db") as st:
        first = st.insert_downtime_exit(_exit_row())
        assert isinstance(first, int)
        assert st.insert_downtime_exit(_exit_row()) is None
        other = st.insert_downtime_exit(_exit_row(symbol="TQQQ", status="APPLIED"))
        assert other is not None
        assert [r["symbol"] for r in st.list_downtime_exits(("APPLIED",))] == ["TQQQ"]
        assert len(st.list_downtime_exits()) == 2
        st.update_downtime_exit(first, status="APPLIED")
        assert len(st.list_downtime_exits(("APPLIED",))) == 2


def _snap(taken, status):
    return {
        "taken_utc": taken, "source": "ibkr_paper", "account": "DU***", "port": 4002,
        "connection_status": status, "values": {}, "positions": [], "open_orders": [],
    }


def test_last_connected_snapshot_at_or_before(tmp_path):
    with DeskStore(tmp_path / "desk.db") as st:
        st.save_holdings_snapshot(_snap(dt.datetime(2026, 12, 15, 18, 10, tzinfo=UTC), "CONNECTED"))
        st.save_holdings_snapshot(_snap(dt.datetime(2026, 12, 16, 4, 38, tzinfo=UTC), "DISCONNECTED"))
        st.save_holdings_snapshot(_snap(dt.datetime(2026, 12, 16, 4, 54, tzinfo=UTC), "CONNECTED"))
        got = st.last_connected_snapshot_at_or_before(dt.datetime(2026, 12, 16, 4, 40, tzinfo=UTC))
        assert got is not None and got["taken_utc"].startswith("2026-12-15T18:10")
        assert st.last_connected_snapshot_at_or_before(dt.datetime(2026, 12, 15, 1, 0, tzinfo=UTC)) is None


def test_upsert_outage_updates_status(tmp_path):
    with DeskStore(tmp_path / "desk.db") as st:
        base = {
            "outage_id": "out_1", "gap_start_utc": dt.datetime(2026, 12, 15, 18, 10, tzinfo=UTC),
            "gap_end_utc": dt.datetime(2026, 12, 16, 4, 54, tzinfo=UTC), "status": "DETECTED",
        }
        st.upsert_outage(base)
        st.upsert_outage({**base, "status": "DONE"})
        rows = st._conn.execute("SELECT status FROM downtime_outages").fetchall()
        assert [r["status"] for r in rows] == ["DONE"]
