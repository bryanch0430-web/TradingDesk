"""Phase 4 wave 2, T1: schema v5 (`buy_cap_records`) migration. Temporary SQLite only."""

from __future__ import annotations

import sqlite3

import pytest

from event_desk import store as store_mod


def _v4_db_with_rows(tmp_path):
    """A version-4 database: today's schema minus the v5 table, user_version 4, with an order and a risk check."""
    path = tmp_path / "desk.db"
    with store_mod.DeskStore(path):
        pass
    conn = sqlite3.connect(path)
    conn.execute("DROP TABLE buy_cap_records")
    conn.execute(
        "INSERT INTO orders (order_ref, intent_key, risk_id, research_id, event_id, account_masked, port, symbol, action,"
        " order_type, tif, quantity, reserved_notional, status, filled_qty, remaining_qty, created_utc)"
        " VALUES ('desk:old:SOXL:BUY', 'k1', 'risk_old', 'res_old', 'ev_old', 'DU****567', 4002, 'SOXL', 'BUY', 'LMT', 'DAY',"
        " 10, '401.00', 'FILLED', 10, 0, '2026-12-01T15:00:00+00:00')"
    )
    conn.execute(
        "INSERT INTO orders (order_ref, intent_key, risk_id, research_id, event_id, account_masked, port, symbol, action,"
        " order_type, tif, quantity, reserved_notional, status, filled_qty, remaining_qty, created_utc)"
        " VALUES ('desk:old:SOXL:SELL', 'k2', 'risk_old2', 'res_old2', 'ev_old2', 'DU****567', 4002, 'SOXL', 'SELL', 'MKT', 'OPG',"
        " 10, '0', 'FILLED', 10, 0, '2026-12-02T15:00:00+00:00')"
    )
    conn.execute("PRAGMA user_version = 4")
    conn.commit()
    conn.close()
    return path


def _uv(st) -> int:
    return int(st._conn.execute("PRAGMA user_version").fetchone()[0])


def test_v4_database_with_rows_migrates_to_v5_after_a_backup_and_old_rows_are_not_recorded(tmp_path):
    path = _v4_db_with_rows(tmp_path)
    before = sqlite3.connect(path).execute("SELECT * FROM orders ORDER BY order_ref").fetchall()
    with store_mod.DeskStore(path) as st:
        assert store_mod.SCHEMA_VERSION == 5 and _uv(st) == 5
        assert st.pre_migration_backup is not None and "v4-to-v5" in st.pre_migration_backup.parent.name
        cols = [r["name"] for r in st._conn.execute("PRAGMA table_info(buy_cap_records)")]
        assert cols == [
            "risk_id",
            "order_ref",
            "symbol",
            "binding_constraint",
            "initial_risk_usd",
            "position_risk_usd",
            "final_qty",
            "record_json",
            "created_utc",
        ]
        assert st._conn.execute("SELECT COUNT(*) FROM buy_cap_records").fetchone()[0] == 0  # no row is created
        for ref in ("desk:old:SOXL:BUY", "desk:old:SOXL:SELL"):
            assert st.get_buy_caps_record(order_ref=ref) is None  # "not recorded", never a zero
        assert st.get_buy_caps_record(risk_id="risk_old") is None
        assert "binding_constraint" not in st.get_order("desk:old:SOXL:BUY")  # the orders table is unchanged
    after = sqlite3.connect(path).execute("SELECT * FROM orders ORDER BY order_ref").fetchall()
    assert after == before  # no existing value rewritten


def test_reopen_is_idempotent_and_takes_no_second_backup(tmp_path):
    path = _v4_db_with_rows(tmp_path)
    with store_mod.DeskStore(path) as st:
        first = st.pre_migration_backup
    with store_mod.DeskStore(path) as st:
        assert _uv(st) == 5 and st.pre_migration_backup is None
        assert st._conn.execute("SELECT COUNT(*) FROM buy_cap_records").fetchone()[0] == 0
    assert first is not None and len(list((tmp_path / "backups").iterdir())) == 1


def test_half_applied_v5_table_with_version_4_completes(tmp_path):
    path = _v4_db_with_rows(tmp_path)
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE buy_cap_records (risk_id TEXT PRIMARY KEY, order_ref TEXT NOT NULL, symbol TEXT NOT NULL,"
        " binding_constraint TEXT, initial_risk_usd TEXT, position_risk_usd TEXT, final_qty INTEGER NOT NULL,"
        " record_json TEXT NOT NULL, created_utc TEXT NOT NULL)"
    )
    conn.commit()
    conn.close()
    with store_mod.DeskStore(path) as st:
        assert _uv(st) == 5


def test_v6_database_is_refused(tmp_path):
    path = _v4_db_with_rows(tmp_path)
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA user_version = 6")
    conn.commit()
    conn.close()
    with pytest.raises(RuntimeError, match="user_version 6 is newer than supported 5"):
        store_mod.DeskStore(path)
    assert not (tmp_path / "backups").exists()


def test_fresh_database_is_created_at_v5(tmp_path):
    with store_mod.DeskStore(tmp_path / "new.db") as st:
        assert _uv(st) == 5 and st.pre_migration_backup is None
