"""2026-12-18: the four crypto funds (IBIT, BITU, SBIT, ETHA) left the universe.

Offline only: the real config file is loaded with settings.load; history checks use a tmp SQLite with synthetic
orders / fills (no broker, no network). Stored rows of removed funds are never deleted, so the history views must still
list them, and a held removed fund must show up as an unmonitored position.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from pathlib import Path

import pytest

from event_desk import agent, api, exits, ibkr, ledger, llm, market_intel, settings
from event_desk import store as store_mod
from event_desk.market_data import MarketDataService
from event_desk.tests import test_phase1_revalidation as rv
from event_desk.tests import test_phase2_ledgers as lg

D = Decimal
REMOVED = {"IBIT", "BITU", "SBIT", "ETHA"}
NEWS_ONLY_REMOVED = {"IBIT", "ETHA", "COIN", "MSTR"}
MON = lg.MON
NOW = lg.NOW


# ---------------------------------------------------------------- config


def test_universe_is_22_funds_without_the_crypto_funds():
    cfg = settings.load()
    syms = [e.symbol for e in cfg["etfs"]]
    assert len(syms) == 22 and not REMOVED & set(syms)


def test_every_fund_theme_has_a_taxonomy_rule_and_every_rule_a_fund():
    cfg = settings.load()
    fund_themes = {e.theme for e in cfg["etfs"]}
    rule_themes = [str(r.get("theme") or "") for r in cfg.get("taxonomy") or []]
    assert len(rule_themes) == len(set(rule_themes))
    # before 2026-12-18 there was no news-only taxonomy theme either, so the two sets must be equal
    assert set(rule_themes) == fund_themes
    assert not {"Bitcoin", "Ethereum"} & (fund_themes | set(rule_themes))
    # resolve_underlying needs a benchmark for every fund theme (else it falls back to the leveraged fund itself)
    assert fund_themes <= set(market_intel.THEME_BENCHMARK)


def test_no_news_list_or_taxonomy_rule_names_a_removed_fund():
    cfg = settings.load()
    news = cfg["news"]
    assert not NEWS_ONLY_REMOVED & set(news["massive_tickers"])
    assert not NEWS_ONLY_REMOVED & set(news["finnhub"]["company_tickers"])
    assert not NEWS_ONLY_REMOVED & set(news["finnhub"]["ticker_aliases"])
    # every alias belongs to a queried company ticker
    assert set(news["finnhub"]["ticker_aliases"]) <= set(news["finnhub"]["company_tickers"])
    for rule in cfg["taxonomy"]:
        assert not (REMOVED | {"COIN", "MSTR"}) & set(rule.get("tickers") or []), rule["theme"]
    # [macro] symbols stay: market context only, never traded
    assert {"IBIT", "ETHA"} <= set(cfg["macro"]["symbols"])


def test_prompt_no_longer_names_the_crypto_funds_as_tradable():
    text = agent.event_system_prompt(25, 8, "paper", 60) + agent.system_prompt(25, 8, "paper")
    for word in (*REMOVED, "Crypto", "crypto"):
        assert word not in text, word
    assert "nothing about direction" in text


# ---------------------------------------------------------------- history with the symbols OUT of the universe


def _history(tmp_path) -> store_mod.DeskStore:
    st = store_mod.DeskStore(tmp_path / "desk.db")
    m = dt.timedelta(minutes=1)
    lg._order(st, "desk:c1:SBIT:BUY", "SBIT", "BUY", 10, MON)
    lg._fill(st, "desk:c1:SBIT:BUY", "sb-b", 10, "20", MON + m, "1.00")
    lg._order(st, "desk:c2:SBIT:SELL", "SBIT", "SELL", 10, MON + 10 * m)
    lg._fill(st, "desk:c2:SBIT:SELL", "sb-s", 10, "22", MON + 11 * m, "1.00")
    lg._order(st, "desk:c3:IBIT:BUY", "IBIT", "BUY", 5, MON)
    lg._fill(st, "desk:c3:IBIT:BUY", "ib-b", 5, "50", MON + m, "1.00")
    return st


def _trades(st, ledger_name, bars):
    md = MarketDataService(store=st, daily_bars_override=bars)
    code, p = api.handle_request(
        method="GET",
        path="/api/desk/trades",
        query={"ledger": [ledger_name]},
        body=None,
        store=st,
        cfg=lg._cfg(),
        market_data=md,
        clock=lambda: NOW,
        kill_switch_path=Path(st.db_path).parent / "STOP_ORDERS",
        baseline_path=Path(st.db_path).parent / "baseline.json",
    )
    assert code == 200, p
    return p


@pytest.mark.parametrize("ledger_name", [ledger.OBSERVED_STRATEGY_LEDGER, ledger.BROKER_PAPER_LEDGER, ledger.COUNTERFACTUAL_LEDGER])
@pytest.mark.parametrize("with_mark", [False, True])
def test_trades_and_ledgers_still_list_removed_funds(tmp_path, ledger_name, with_mark):
    cfg = settings.load()
    assert not {"SBIT", "IBIT"} & {e.symbol for e in cfg["etfs"]}
    st = _history(tmp_path)
    bars = {"IBIT": rv._bars(px="55.00")} if with_mark else {}
    p = _trades(st, ledger_name, bars)
    items = {t["symbol"]: t for t in p["items"]}
    assert set(items) == {"SBIT", "IBIT"}
    sbit, ibit = items["SBIT"], items["IBIT"]
    assert sbit["status"] == "CLOSED" and sbit["gross_trading_pnl"] == "20.00"
    assert sbit["observed_net_trading_pnl"] == "18.00"
    assert ibit["status"] == "OPEN" and ibit["gross_trading_pnl"] == "0.00"
    tot = p["ledger_totals"]
    assert tot["ledger"] == ledger_name and tot["gross_trading_pnl"] == "20.00"
    assert tot["observed_net_trading_pnl"] == "17.00"  # 20 - 3 reported commissions
    assert p["release_guard"]["hidden_trade_count"] == 0


def test_held_removed_fund_is_reported_unmonitored(tmp_path):
    cfg = settings.load()
    st = _history(tmp_path)
    snap = rv._snap(NOW, positions=(("IBIT", 5), ("SOXL", 100)))
    st.save_holdings_snapshot(snap)
    view = exits.incident_view(st, cfg, snap)
    assert view["unmonitored_positions"] == [{"symbol": "IBIT", "quantity": "5"}]
    code, api_view = api.handle_request(
        method="GET",
        path="/api/desk/exit-incidents",
        query={},
        body=None,
        store=st,
        cfg=cfg,
        market_data=MarketDataService(store=st, daily_bars_override={}),
        clock=lambda: NOW,
        kill_switch_path=tmp_path / "STOP_ORDERS",
        baseline_path=tmp_path / "baseline.json",
    )
    assert code == 200 and api_view["unmonitored_positions"] == [{"symbol": "IBIT", "quantity": "5"}]


# ---------------------------------------------------------------- BUY of a removed fund is refused at every layer


def _buy(sym):
    return {"decisions": [{"symbol": sym, "action": "BUY", "size_pct": 5, "conviction": 0.7, "holding_days": 3, "stop_pct": 5}]}


@pytest.mark.parametrize("sym", sorted(REMOVED))
def test_llm_validate_refuses_buy_of_removed_fund(sym):
    universe = {e.symbol for e in settings.load()["etfs"]}
    clean, errors = llm.validate(_buy(sym), universe, set(), 25)
    assert clean["decisions"] == [] and any("outside the universe" in e for e in errors)


def test_risk_evaluate_refuses_buy_of_removed_fund(tmp_path):
    st = store_mod.DeskStore(tmp_path / "risk.db")
    cfg = rv._cfg()
    ev = rv._news_event("ev_ibit", NOW - dt.timedelta(minutes=1), NOW)
    res = rv._evaluate(st, cfg, rv._Clock(), NOW, ev, action="BUY", symbol="IBIT", tmp_path=tmp_path)
    rk = res["risk_checks"][-1]
    assert res["orders"] == [] and rk["decision_status"] == "REJECTED"
    assert any("不在核准的 ETF 觀察池清單內" in r for r in rk["reasons"]), rk["reasons"]


def test_plan_orders_skips_buy_of_removed_fund():
    universe = {e.symbol for e in settings.load()["etfs"]}
    snap = {"values": {"NetLiquidation": D("100000"), "AvailableFunds": D("50000")}, "positions": [], "open_orders": []}
    orders, skipped = ibkr.plan_orders([{"symbol": "IBIT", "action": "BUY", "size_pct": 5}], snap, {"IBIT": D("50")}, universe, 100)
    assert orders == [] and skipped == ["BUY IBIT: outside the universe"]
