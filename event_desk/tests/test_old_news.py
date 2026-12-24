"""Old news skips the AI: a pending NEWS event published more than [news] max_ai_news_age_minutes ago is expired before
it is claimed, unless it names a held fund. User decision 2026-12-22 (about 71% of the news reviewed was over 30 minutes old).

Offline only: tmp SQLite, a fake clock, a fake executor and fake research (no network, no LLM, no gateway)."""

from __future__ import annotations

import datetime as dt
import json

import pytest

from event_desk import news, settings, worker
from event_desk import store as store_mod
from event_desk.market_data import MarketDataService
from event_desk.tests import test_phase1_lease_gate as lg

UTC = dt.timezone.utc
NOW = dt.datetime(2026, 12, 22, 15, 0, tzinfo=UTC)  # Tuesday 10:00 New York


class _Ex:
    """Executor double: only the holdings snapshot is read."""

    def __init__(self, positions, status="CONNECTED", clock=None):
        self.positions, self.status, self.clock, self.calls = positions, status, clock, 0

    def fetch_snapshot(self, probe_writable=False):
        self.calls += 1
        if isinstance(self.positions, Exception):
            raise self.positions
        return {
            "taken_utc": self.clock().isoformat(timespec="seconds"),
            "source": "ibkr_paper",
            "port": 4002,
            "connection_status": self.status,
            "readonly_only": True,
            "connection_note": "",
            "values": {},
            "positions": self.positions,
            "open_orders": [],
        }


def _pos(sym, qty="19"):
    return {"symbol": sym, "sec_type": "STK", "currency": "USD", "quantity": qty, "avg_cost": "98"}


@pytest.fixture
def desk(tmp_path):
    made = []

    def make(positions=(), status="CONNECTED", minutes=30):
        cfg = lg._cfg()
        cfg["news"] = {**cfg.get("news", {}), "max_ai_news_age_minutes": minutes}
        cfg["trigger_policy"] = {"enabled": False}  # the hourly review has its own tests (test_trigger_gate.py)
        if minutes is None:
            cfg["news"].pop("max_ai_news_age_minutes")
        clock = lg._Clock(NOW)
        st = store_mod.DeskStore(tmp_path / f"n{len(made)}.db")
        ex = _Ex(positions if isinstance(positions, Exception) else list(positions), status, clock)
        w = worker.DeskWorker(cfg=cfg, store=st, market_data=MarketDataService(store=st), executor=ex, llm_caller=lambda *a, **k: "{}", clock=clock)
        made.append(st)
        return w, st, ex

    yield make
    for st in made:
        st.close()


def _add(st, eid, *, age_min, symbols=("SOXL", "SOXS"), event_type="NEWS", payload=None, replay=0, published=True):
    t = (NOW - dt.timedelta(minutes=age_min)).isoformat(timespec="seconds")
    st._conn.execute(
        """INSERT INTO events (event_id, event_type, source, dedupe_key, published_utc, received_utc, market_session,
           symbols_json, headline, payload_json, status, deferred_until_utc, replay_mode, created_utc, updated_utc)
           VALUES (?, ?, 'finnhub:Yahoo', ?, ?, ?, 'RTH', ?, 'h', ?, 'PENDING', NULL, ?, ?, ?)""",
        (eid, event_type, eid, t if published else None, t, json.dumps(list(symbols)), json.dumps(payload or {}), replay, t, t),
    )


def _status(st, eid):
    return st.get_event(eid)["status"]


def test_old_news_is_skipped_and_fresh_news_is_kept(desk):
    w, st, _ = desk()
    _add(st, "old", age_min=31)
    _add(st, "edge", age_min=30)
    _add(st, "fresh", age_min=5)
    assert w.skip_old_news_once() == 1
    assert (_status(st, "old"), _status(st, "edge"), _status(st, "fresh")) == ("EXPIRED_BACKLOG", "PENDING", "PENDING")


def test_old_news_about_a_held_fund_is_kept(desk):
    w, st, _ = desk([_pos("TECL")])
    _add(st, "held", age_min=90, symbols=("TECL", "TECS"))
    _add(st, "other", age_min=90)
    assert w.skip_old_news_once() == 1
    assert (_status(st, "held"), _status(st, "other")) == ("PENDING", "EXPIRED_BACKLOG")


def test_a_closed_position_is_not_held_and_an_unreadable_quantity_is(desk):
    w, st, _ = desk([_pos("SOXL", "0.0"), _pos("ERX", "bad")])
    _add(st, "flat", age_min=90)
    _add(st, "unreadable", age_min=90, symbols=("ERX", "ERY"))
    assert w.skip_old_news_once() == 1
    assert (_status(st, "flat"), _status(st, "unreadable")) == ("EXPIRED_BACKLOG", "PENDING")


def test_a_position_only_the_desk_records_know_is_held(desk, monkeypatch):
    """A CONNECTED snapshot can list no positions when the broker's position sync timed out."""
    w, st, _ = desk([])
    monkeypatch.setattr(st, "list_position_epochs", lambda symbol=None: [
        {"symbol": "TECL", "closed_utc": None}, {"symbol": "SOXL", "closed_utc": "2026-12-18T16:00:00+00:00"},
    ])
    _add(st, "held", age_min=90, symbols=("TECL", "TECS"))
    _add(st, "closed", age_min=90)
    assert w.skip_old_news_once() == 1
    assert _status(st, "held") == "PENDING"


@pytest.mark.parametrize("positions,status", [([], "DISCONNECTED"), (RuntimeError("gateway"), "CONNECTED")])
def test_unknown_holdings_skip_nothing(desk, positions, status):
    w, st, _ = desk(positions, status)
    _add(st, "old", age_min=90)
    assert w.skip_old_news_once() == 0
    assert _status(st, "old") == "PENDING"


@pytest.mark.parametrize("minutes", [None, 0, -5, "abc", float("nan"), float("inf"), True])
def test_a_missing_or_unusable_setting_turns_the_filter_off(desk, minutes):
    w, st, _ = desk(minutes=minutes)
    _add(st, "old", age_min=90)
    assert w.skip_old_news_once() == 0
    assert _status(st, "old") == "PENDING"


def test_only_live_news_is_skipped_never_a_redo_the_user_asked_for(desk):
    w, st, _ = desk()
    for i, t in enumerate(("POSITION_EXIT", "KLINE_ALERT", "MTF_SETUP", "KLINE_WATCH", "REVALIDATE_RTH")):
        _add(st, f"e{i}", age_min=90, event_type=t)
    _add(st, "replay", age_min=90, replay=1)
    _add(st, "redo", age_min=90, payload={"redo_of_event_id": "ev_1"})
    assert w.skip_old_news_once() == 0


def test_without_a_publish_time_the_receive_time_counts(desk):
    w, st, _ = desk()
    _add(st, "old", age_min=90, published=False)
    _add(st, "new", age_min=5, published=False)
    assert w.skip_old_news_once() == 1
    assert _status(st, "new") == "PENDING"


def test_the_broker_is_not_read_when_no_old_news_waits(desk):
    w, st, ex = desk()
    _add(st, "fresh", age_min=5)
    assert w.skip_old_news_once() == 0
    assert ex.calls == 0


def test_the_worker_loop_skips_old_news_before_the_ai_sees_it(desk, monkeypatch):
    w, st, _ = desk([_pos("TECL")])
    _add(st, "old", age_min=90)
    _add(st, "held", age_min=90, symbols=("TECL", "TECS"))
    _add(st, "fresh", age_min=5)
    seen = []
    monkeypatch.setattr(w, "process_event", lambda ev, **kw: seen.append(ev["event_id"]) or {})
    for name in ("poll_news_once", "poll_sec_edgar_once", "poll_finnhub_once", "poll_macro_once", "refresh_daily_prices_once",
                 "scan_kline_alerts_once", "scan_mtf_setups_once", "scan_kline_watches_once", "check_exits_once", "reconcile_once"):
        monkeypatch.setattr(w, name, lambda *a, **k: {"new_items": 0, "events_created": [], "updated": [], "scanned": 0, "target": None})
    monkeypatch.setattr(news, "poll_rss", lambda *a, **k: ([], {}))
    w.run_forever(once=True, no_submit=True)
    assert sorted(seen) == ["fresh", "held"]
    assert _status(st, "old") == "EXPIRED_BACKLOG"


def test_a_failure_never_stops_the_loop(desk, monkeypatch):
    w, st, _ = desk()
    _add(st, "old", age_min=90)
    monkeypatch.setattr(st, "expire_old_news", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("db")), raising=False)
    assert w.skip_old_news_once() == 0


def test_the_live_setting_is_30_minutes():
    assert settings.load()["news"]["max_ai_news_age_minutes"] == 30
