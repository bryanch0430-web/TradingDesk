"""Preloaded PIT context covers every allowed event symbol up to a configurable cap and names the rest.

Root cause of the 12-08/09 "missing PIT data" HOLDs: only event["symbols"][:N] were preloaded, so theme ETFs
listed after UPRO/SPXU (or after excluded Nasdaq-100 tickers) got no stats/MTF. Offline: replay mode, synthetic bars.
"""

from __future__ import annotations

import copy
import datetime as dt
from decimal import Decimal

from event_desk import agent, settings
from event_desk import store as store_mod
from event_desk.data import Bar
from event_desk.market_data import MarketDataService

UTC = dt.timezone.utc
SYMS = ["TQQQ", "UPRO", "SPXU", "TMF", "TMV", "FAS", "FAZ"]
ALLOWED = ["UPRO", "SPXU", "TMF", "TMV", "FAS", "FAZ"]


def _bars(n: int = 80) -> list[Bar]:
    out: list[Bar] = []
    d = dt.date(2026, 8, 3)
    p = Decimal("50.00")
    while len(out) < n:
        if d.weekday() < 5:
            out.append(Bar(d, p, p + Decimal("1.00"), p - Decimal("1.00"), p, Decimal("100000")))
        d += dt.timedelta(days=1)
    return out


def _preload(tmp_path, cfg):
    now = dt.datetime(2026, 12, 8, 15, 0, tzinfo=UTC)
    store = store_mod.DeskStore(tmp_path / "preload_cov.db")
    md = MarketDataService(store=store, daily_bars_override={e.symbol: _bars() for e in cfg["etfs"]})
    ev = {"event_id": "ev_cov", "event_type": "NEWS", "symbols": SYMS + ["UPRO"], "received_utc": now.isoformat(), "payload": {}}
    try:
        return agent._build_preloaded_context(
            event=ev,
            as_of_utc=now,
            holdings_for_model={"source": "ibkr_paper", "values": {"NetLiquidation": "100000"}, "positions": []},
            market_data=md,
            store=store,
            cfg=cfg,
            is_replay=True,
        )
    finally:
        store.close()


def test_all_allowed_event_symbols_are_preloaded_and_excluded_ones_dropped(tmp_path):
    pre = _preload(tmp_path, settings.load())
    stat_syms = [r["symbol"] for r in pre["target_stats"]["etfs"]]
    mtf_syms = [r["symbol"] for r in pre["target_mtf"]]
    assert set(stat_syms) == set(ALLOWED)
    assert set(mtf_syms) == set(ALLOWED)
    assert pre["not_preloaded"] == []
    assert "TQQQ" not in str(pre)


def test_symbols_beyond_cap_are_listed_as_not_preloaded(tmp_path):
    cfg = copy.deepcopy(settings.load())
    cfg.setdefault("llm", {})["preload_max_symbols"] = 4
    pre = _preload(tmp_path, cfg)
    assert {r["symbol"] for r in pre["target_mtf"]} == {"UPRO", "SPXU", "TMF", "TMV"}
    assert pre["not_preloaded"] == ["FAS", "FAZ"]


def test_prompt_tells_model_to_fetch_not_preloaded_symbols():
    prompt = agent.event_system_prompt(max_pct=10, max_steps=6, execution="PAPER_SUBMIT", timeout_s=300)
    assert "not_preloaded" in prompt
