"""Tests for Fix B: release-day rule compliance excluding QQQ-linked tickers across event_desk/ and frontend/src/."""

from __future__ import annotations

import datetime as dt
import json
import os
import re
from decimal import Decimal
from pathlib import Path

import pytest

from event_desk import alpaca, analytics, api, data, ibkr, macro, market_intel, mtf, news, release_guard, risk, settings, taxonomy
from event_desk import store as store_mod
from event_desk.data import Bar
from event_desk.market_data import MarketDataService

UTC = dt.timezone.utc
DESK_DIR = Path(__file__).resolve().parent.parent


def _resolve_repo_root() -> Path:
    if (DESK_DIR.parent / "frontend" / "src").exists() and (DESK_DIR.parent / "patterns" / "config" / "exclusion_list.yaml").exists():
        return DESK_DIR.parent
    env_root = Path(os.environ.get("DESK_REPO_ROOT", str(DESK_DIR.parent)))
    return env_root


def _sample_bars(n: int = 70) -> list[Bar]:
    bars: list[Bar] = []
    d = dt.date(2026, 8, 3)
    while len(bars) < n:
        if d.weekday() < 5:
            p = Decimal("40.00")
            bars.append(Bar(d, p, p + Decimal("1.00"), p - Decimal("1.00"), p, Decimal("100000")))
        d += dt.timedelta(days=1)
    return bars


def test_config_has_no_excluded_symbols():
    cfg = settings.load()
    for e in cfg["etfs"]:
        assert not release_guard.is_excluded(e.symbol), e.symbol
    for s in cfg.get("macro", {}).get("symbols", []):
        assert not release_guard.is_excluded(s), s
    for s in cfg.get("news", {}).get("massive_tickers", []):
        assert not release_guard.is_excluded(s), s
    for s in cfg.get("news", {}).get("finnhub", {}).get("company_tickers", []):
        assert not release_guard.is_excluded(s), s
    for rule in cfg.get("taxonomy") or []:
        for s in rule.get("tickers") or []:
            assert not release_guard.is_excluded(s), s


def test_settings_load_rejects_excluded_in_etf_or_macro(tmp_path):
    base_txt = settings.CONFIG.read_text(encoding="utf-8")

    cfg_etf = tmp_path / "bad_etf.toml"
    cfg_etf.write_text(
        base_txt + '\n[[etf]]\nsymbol = "TQQQ"\nleverage = 3\nside = "LONG"\ntheme = "Semiconductors"\n',
        encoding="utf-8",
    )
    with pytest.raises(ValueError):
        settings.load(cfg_etf)

    cfg_macro = tmp_path / "bad_macro.toml"
    cfg_macro.write_text(
        base_txt.replace('"SPY",', '"SPY", "QQQ",', 1),
        encoding="utf-8",
    )
    with pytest.raises(ValueError):
        settings.load(cfg_macro)

    cfg_news = tmp_path / "bad_news.toml"
    cfg_news.write_text(
        base_txt.replace('massive_tickers = [', 'massive_tickers = ["SQQQ", ', 1),
        encoding="utf-8",
    )
    with pytest.raises(ValueError):
        settings.load(cfg_news)


def test_fetch_boundaries_refuse_excluded_before_network(monkeypatch):
    cfg = settings.load()
    now = dt.datetime(2026, 12, 8, 15, 0, tzinfo=UTC)

    def _fail(*_args, **_kwargs):
        pytest.fail("external network/provider was called for an excluded symbol")

    with pytest.raises(ValueError):
        data.load("TQQQ")
    with pytest.raises(ValueError):
        data.save("SQQQ", [], now)

    fake_massive = type("FakeMassive", (), {"get": _fail})()
    with pytest.raises(ValueError):
        data.update(fake_massive, ["TQQQ"], now, 30)
    with pytest.raises(ValueError):
        data.update_yfinance(["QQQ"], now, 30, fetcher=_fail)

    ex = ibkr.PaperExecutor(expected_account="DU1234567", ib_factory=_fail)
    with pytest.raises(ValueError):
        ex.fetch_quote("TQQQ")
    with pytest.raises(ValueError):
        ex.fetch_intraday_bars("SQQQ")
    with pytest.raises(ValueError):
        ex.fetch_timeframe_bars("QQQ", "5m")

    with pytest.raises(ValueError):
        alpaca.fetch_quote("TQQQ", key_id="k", secret_key="s", opener=_fail)
    with pytest.raises(ValueError):
        alpaca.fetch_bars("SQQQ", "5m", key_id="k", secret_key="s", opener=_fail)

    with pytest.raises(ValueError):
        macro.fetch_macro_snapshot({"macro": {"symbols": ["SPY", "QQQ"], "fred_enabled": False}}, now_utc=now, fetcher=_fail)

    monkeypatch.setattr(ibkr, "connect", _fail)
    with pytest.raises(ValueError):
        mtf.fetch_yf_bars("TQQQ", "5m")

    with pytest.raises(ValueError):
        market_intel.fetch_extended_session_move("TQQQ", cfg=cfg, as_of_utc=now, fetcher=_fail)
    with pytest.raises(ValueError):
        market_intel.fetch_options_sentiment("SQQQ", cfg=cfg, as_of_utc=now, chain_fetcher=_fail)

    with pytest.raises(ValueError):
        news.poll_massive({"news": {"massive_tickers": ["QQQ"]}}, fake_massive, now)
    with pytest.raises(ValueError):
        news.poll_finnhub(
            {"news": {"finnhub": {"enabled": True, "company_tickers": ["QQQ"]}}},
            now,
            api_key="k",
            opener=_fail,
        )


def test_regime_scrubs_qqq_from_stored_macro_snapshot(tmp_path):
    cfg = settings.load()
    cfg["macro"]["enabled"] = False
    now = dt.datetime(2026, 12, 8, 15, 0, tzinfo=UTC)
    store = store_mod.DeskStore(tmp_path / "desk.db")
    store.save_macro_snapshot(
        {
            "taken_utc": "2026-12-08T14:55:00+00:00",
            "source": "yfinance_macro",
            "regime": "NORMAL",
            "vix": "18.5",
            "benchmarks": {
                "SPY": {"close": "600.00", "chg_1d_pct": "0.5"},
                "QQQ": {"close": "520.00", "chg_1d_pct": "1.2"},
            },
        }
    )
    md = MarketDataService(store=store, daily_bars_override={e.symbol: _sample_bars() for e in cfg["etfs"]})
    code, payload = api.handle_request(
        method="GET",
        path="/api/desk/regime",
        query={},
        body=None,
        store=store,
        cfg=cfg,
        market_data=md,
        clock=lambda: now,
    )
    assert code == 200
    dumped = json.dumps(payload, ensure_ascii=False)
    assert "QQQ" not in dumped
    assert "SPY" in payload["macro"]["benchmarks"]

    cache_file = tmp_path / "signal_stats_cache.json"
    diag_md = MarketDataService(store=store, daily_bars_override={e.symbol: _sample_bars() for e in cfg["etfs"]})
    first = analytics.universe_diagnostics(diag_md, cfg, as_of_date=dt.date(2026, 11, 10), cache_path=cache_file)
    assert not any(release_guard.is_excluded(e["symbol"]) for e in first["etfs"])

    # Pre-existing cached signal_stats_cache.json entries holding excluded tickers must never be surfaced.
    cache_key = analytics._cache_key(diag_md, cfg, dt.date(2026, 11, 10))
    analytics.clear_cache()
    raw_cache = json.loads(cache_file.read_text(encoding="utf-8"))
    raw_cache["entries"][cache_key]["etfs"].append({"symbol": "SQQQ", "theme": "Nasdaq-100", "leverage": 3, "side": "SHORT"})
    cache_file.write_text(json.dumps(raw_cache), encoding="utf-8")
    from_disk = analytics.universe_diagnostics(diag_md, cfg, as_of_date=dt.date(2026, 11, 10), cache_path=cache_file)
    assert not any(release_guard.is_excluded(e["symbol"]) for e in from_disk["etfs"])

    # Risk gate rejects excluded symbol BUY proposals cleanly.
    rk_holdings = {
        "source": "ibkr_paper",
        "account": "DU***567",
        "account_exact": "DU1234567",
        "port": 4002,
        "readonly_only": False,
        "values": {"NetLiquidation": "100000", "AvailableFunds": "50000"},
        "positions": [],
        "open_orders": [],
    }
    rk = risk.evaluate_and_reserve(
        research_run={"research_id": "res_excl", "status": "OK", "started_utc": now.isoformat(timespec="seconds"), "tool_calls": []},
        event={"event_id": "ev_excl", "event_type": "NEWS", "symbols": ["TQQQ"], "payload": {}},
        proposals=[{"symbol": "TQQQ", "action": "BUY", "size_pct": 10}],
        holdings_snapshot=rk_holdings,
        market_data=md,
        store=store,
        cfg=cfg,
        now_utc=now,
        kill_switch_path=tmp_path / "STOP_ORDERS",
        baseline_path=tmp_path / "baseline.json",
    )
    assert rk["orders"] == [] and rk["risk_checks"][0]["decision_status"] == "REJECTED"

    mapped, _ = taxonomy.match_news(
        {"title": "TQQQ and SOXL rally as QQQ jumps", "summary": "Nasdaq moves", "tickers": ["QQQ", "TQQQ", "SOXL"]},
        cfg,
    )
    assert all(not release_guard.is_excluded(s) for s in mapped)
    store.close()


def test_api_chart_mtf_intel_return_404_for_excluded(tmp_path):
    cfg = settings.load()
    now = dt.datetime(2026, 12, 8, 15, 0, tzinfo=UTC)
    store = store_mod.DeskStore(tmp_path / "desk.db")
    md = MarketDataService(store=store, daily_bars_override={e.symbol: _sample_bars() for e in cfg["etfs"]})

    for endpoint in ("/api/desk/chart", "/api/desk/mtf", "/api/desk/intel"):
        for sym in ("TQQQ", "SQQQ", "QQQ"):
            code, _ = api.handle_request(
                method="GET",
                path=endpoint,
                query={"symbol": [sym]},
                body=None,
                store=store,
                cfg=cfg,
                market_data=md,
                clock=lambda: now,
            )
            assert code == 404, f"{endpoint}?symbol={sym} returned {code}"
    store.close()


def test_static_scan_no_excluded_literals():
    tokens = sorted(release_guard.EXCLUDED_SYMBOLS, key=len, reverse=True)
    pat = re.compile(
        r"(?<![A-Za-z0-9_])(?:" + "|".join(re.escape(t) for t in tokens) + r")(?![A-Za-z0-9_])",
        re.IGNORECASE,
    )

    offenses: list[str] = []
    for py_file in sorted(DESK_DIR.glob("*.py")):
        if py_file.name == "release_guard.py":
            continue
        text = py_file.read_text(encoding="utf-8")
        for m in pat.finditer(text):
            offenses.append(f"{py_file.name}:{text.count(chr(10), 0, m.start()) + 1}:{m.group(0)}")

    repo_root = _resolve_repo_root()
    frontend_src = repo_root / "frontend" / "src"
    assert frontend_src.exists(), f"frontend/src not found at {frontend_src}"
    fe_files = list(frontend_src.rglob("*.js")) + list(frontend_src.rglob("*.jsx"))
    assert fe_files, "expected JS/JSX files under frontend/src"
    for fe_file in sorted(fe_files):
        text = fe_file.read_text(encoding="utf-8")
        for m in pat.finditer(text):
            rel = fe_file.relative_to(frontend_src)
            offenses.append(f"frontend/src/{rel}:{text.count(chr(10), 0, m.start()) + 1}:{m.group(0)}")

    assert not offenses, "Found excluded symbol literals:\n" + "\n".join(offenses)


def test_desk_exclusion_list_is_superset_of_patterns():
    repo_root = _resolve_repo_root()
    yaml_path = repo_root / "patterns" / "config" / "exclusion_list.yaml"
    assert yaml_path.exists(), f"exclusion_list.yaml not found at {yaml_path}"
    syms: set[str] = set()
    for line in yaml_path.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if s.startswith("- "):
            tok = s[2:].split("#", 1)[0].strip().strip('"').strip("'").upper()
            if tok:
                syms.add(tok)
    assert syms, "parsed empty symbols list from exclusion_list.yaml"
    assert syms <= release_guard.EXCLUDED_SYMBOLS
