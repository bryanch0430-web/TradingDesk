"""Offline tests for desk. Run: .venv\\Scripts\\python.exe -m pytest event_desk/tests -o addopts="" -q"""

from __future__ import annotations

import datetime as dt
import json
import re
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

from event_desk import agent, book, data, ibkr, kline, llm, news, report, settings
from event_desk.data import Bar

D = Decimal
PKG = Path(settings.__file__).resolve().parent


def flat_bars(n: int = 80, px: str = "100", vol: str = "1000") -> list[Bar]:
    """n weekday bars with a small fixed range around px (no alerts expected except NR-type ties)."""
    out, d = [], dt.date(2026, 1, 5)
    while len(out) < n:
        if d.weekday() < 5:
            p = D(px)
            out.append(Bar(d, p, p + 1, p - 1, p, D(vol)))
        d += dt.timedelta(days=1)
    return out


def next_day(b: Bar) -> dt.date:
    d = b.d + dt.timedelta(days=1)
    while d.weekday() >= 5:
        d += dt.timedelta(days=1)
    return d


def codes(bars) -> set[str]:
    return {a["code"] for a in kline.analyze(bars)["alerts"]}


def test_too_few_bars_gives_none():
    assert kline.analyze(flat_bars(59)) is None


def test_breakout_and_volume_surge():
    bars = flat_bars()
    bars.append(Bar(next_day(bars[-1]), D("100"), D("106"), D("100"), D("105"), D("5000")))
    c = codes(bars)
    assert "BREAKOUT_20D" in c and "VOLUME_SURGE" in c and "BREAKDOWN_20D" not in c


def test_gap_down_and_breakdown():
    bars = flat_bars()
    bars.append(Bar(next_day(bars[-1]), D("95"), D("95.5"), D("93"), D("93.5"), D("1000")))
    c = codes(bars)
    assert {"GAP_DOWN", "BREAKDOWN_20D"} <= c


def test_bull_engulfing_and_inside_bar():
    bars = flat_bars()
    bars.append(Bar(next_day(bars[-1]), D("100.5"), D("101"), D("99"), D("99.5"), D("1000")))  # down bar
    bars.append(Bar(next_day(bars[-1]), D("99.4"), D("101"), D("99.2"), D("100.8"), D("1000")))  # engulfs
    assert "BULL_ENGULFING" in codes(bars)
    bars.append(Bar(next_day(bars[-1]), D("100.5"), D("100.9"), D("99.5"), D("100.4"), D("1000")))
    assert "INSIDE_BAR" in codes(bars)


def test_point_in_time_later_bars_do_not_change_earlier_result():
    bars = flat_bars()
    bars.append(Bar(next_day(bars[-1]), D("100"), D("106"), D("100"), D("105"), D("5000")))
    before = kline.analyze(bars)
    more = bars + [Bar(next_day(bars[-1]), D("105"), D("120"), D("90"), D("92"), D("9000"))]
    assert kline.analyze(more[:-1]) == before


def test_rsi_bounds():
    up = [D(100 + i) for i in range(30)]
    assert kline.rsi(up) == D(100)
    r = kline.rsi([D(100), D(101)] * 15)
    assert D(0) < r < D(100)


def test_bar_date_handles_midnight_and_evening_timestamps():
    ny = settings.NY
    midnight = dt.datetime(2026, 12, 4, 0, 0, tzinfo=ny)
    evening = dt.datetime(2026, 12, 6, 21, 0, tzinfo=ny)  # Sunday 21:00: session of Monday 12-07
    assert data.bar_date(int(midnight.timestamp() * 1000)) == dt.date(2026, 12, 4)
    assert data.bar_date(int(evening.timestamp() * 1000)) == dt.date(2026, 12, 7)


def test_check_bars_flags_bad_rows():
    bars = flat_bars(5)
    bad = bars + [Bar(bars[-1].d, D("100"), D("99"), D("101"), D("100"), D("0"))]
    text = " | ".join(data.check_bars(bad))
    assert "duplicate" in text and "inconsistent" in text and "zero volume" in text
    assert data.check_bars(bars) == []


def test_latest_closed_session_skips_weekend():
    sunday = dt.datetime(2026, 12, 6, 12, 0, tzinfo=dt.timezone.utc)
    assert settings.latest_closed_session(sunday) == dt.date(2026, 12, 4)


def test_massive_client_scrubs_key_and_uses_header():
    seen = {}

    class Resp:
        status = 200

        def read(self, n):
            return b'{"results": [{"t": 1764824400000, "o": 1.5, "h": 2, "l": 1, "c": 1.75, "v": 10}]}'

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def opener(req, timeout):
        seen["url"], seen["auth"] = req.full_url, req.get_header("Authorization")
        return Resp()

    c = data.Massive("SECRETKEY", spacing=0, opener=opener)
    bars = data.parse_aggs(c.get("x", "/v2/aggs/ticker/ERX/range/1/day/a/b", {"adjusted": "true"}))
    assert "SECRETKEY" not in seen["url"] and seen["auth"] == "Bearer SECRETKEY"
    assert bars[0].c == D("1.75") and isinstance(bars[0].o, D)
    assert "SECRETKEY" not in c.scrub("boom SECRETKEY") and c.calls == [("x", 200)]


RSS = b"""<?xml version="1.0"?><rss><channel>
<item><title>Fed holds rates &amp; signals patience</title><link>https://example.org/a</link>
<pubDate>Fri, 04 Dec 2026 19:00:00 GMT</pubDate><description>&lt;p&gt;Body &lt;b&gt;text&lt;/b&gt;&lt;/p&gt;</description></item>
<item><title></title><link>https://example.org/b</link></item></channel></rss>"""


def test_parse_rss_strips_markup_and_normalises_time():
    items = news.parse_rss(RSS, "t")
    assert len(items) == 1
    it = items[0]
    assert it["title"] == "Fed holds rates & signals patience" and it["summary"] == "Body text"
    assert it["published_utc"] == "2026-12-04T19:00:00+00:00" and it["id"] == news.item_id("https://example.org/a", "")


def test_validate_keeps_good_and_rejects_bad():
    obj = {
        "market_view": "x",
        "decisions": [
            {
                "symbol": "erx",
                "action": "buy",
                "size_pct": 10,
                "holding_days": 3,
                "stop_pct": 8,
                "conviction": 0.4,
                "evidence": ["BREAKOUT_20D"],
                "rationale": "r",
            },
            {"symbol": "AAPL", "action": "BUY", "size_pct": 10},
            {"symbol": "SOXL", "action": "SELL"},
            {"symbol": "SOXL", "action": "BUY", "size_pct": 90},
            {"symbol": "SOXL", "action": "SHORT"},
        ],
    }
    clean, errors = llm.validate(obj, {"ERX", "SOXL"}, set(), 25)
    assert [d["symbol"] for d in clean["decisions"]] == ["ERX"] and len(errors) == 4


def test_validate_caps_total_buy_and_rejects_duplicates_and_nan():
    def buy(sym, size):
        return {"symbol": sym, "action": "BUY", "size_pct": size, "conviction": 0.5, "holding_days": 1, "stop_pct": 5}

    uni = {"ERX", "SOXL", "UPRO", "FAS", "TNA"}
    obj = {"decisions": [buy("ERX", 25), buy("SOXL", 25), buy("UPRO", 25), buy("FAS", 25), buy("TNA", 1), buy("ERX", 1)]}
    clean, errors = llm.validate(obj, uni, set(), 25)
    assert [d["symbol"] for d in clean["decisions"]] == ["ERX", "SOXL", "UPRO", "FAS"]
    assert sum(d["size_pct"] for d in clean["decisions"]) == 100
    assert len(errors) == 2
    clean, errors = llm.validate({"decisions": [buy("ERX", float("nan")), buy("SOXL", float("inf")), buy("UPRO", -1)]}, uni, set(), 25)
    assert clean["decisions"] == [] and len(errors) == 3


def test_extract_json_tolerates_code_fence():
    assert llm.extract_json('```json\n{"decisions": []}\n```') == {"decisions": []}
    with pytest.raises(ValueError):
        llm.extract_json("no json here")


# ---------------------------------------------------------------- agent


def _ctx(decision_id: str, max_steps: int = 3) -> dict:
    feats = {"close": "50.00", "chg_1d_pct": "1.00", "chg_5d_pct": "2.00", "chg_20d_pct": "3.00", "rsi14": "55", "trend": "up"}
    return {
        "decision_id": decision_id,
        "as_of": "2026-12-04",
        "created_utc": "2026-12-07T00:00:00+00:00",
        "provider": "fake",
        "max_steps": max_steps,
        "max_position_pct": 25,
        "execution": "LOG_ONLY",
        "execution_note": "test",
        "symbols": ["ERX", "ERY"],
        "held": [],
        "trigger_reasons": ["1 pattern alerts on the universe"],
        "holdings": {"source": "csv", "rows": [], "total_priced_value": "0", "unpriced": []},
        "universe": [
            {
                "symbol": "ERX",
                "leverage": 3,
                "side": "bull",
                "theme": "energy",
                "asof": "2026-12-04",
                "features": feats,
                "alerts": [{"code": "NR7", "bias": "NEUTRAL", "detail": "d"}],
            },
            {"symbol": "ERY", "leverage": 3, "side": "bear", "theme": "energy", "asof": "2026-12-04", "features": feats, "alerts": []},
        ],
    }


def _scripted(replies):
    it = iter(replies)
    seen = []

    def call(system, user):
        seen.append(user)
        return {"text": next(it), "models": ["fake-model"]}

    call.seen = seen
    return call


def test_agent_uses_tools_then_decides(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "DECISIONS", tmp_path)
    folder = agent.save_context(_ctx("a1"))
    final = {
        "final": {
            "market_view": "v",
            "decisions": [{"symbol": "ERX", "action": "BUY", "size_pct": 10, "holding_days": 2, "conviction": 0.4, "evidence": ["NR7"]}],
        }
    }
    call = _scripted(
        [
            '{"tool": "list_universe", "args": {}}',
            '{"tool": "get_symbol", "args": {"symbol": "AAPL"}}',
            "I think I will buy",  # not JSON: one parse error is tolerated
            json.dumps(final),
        ]
    )
    rec = agent.run_loop(folder, call, out=lambda *_: None)
    assert rec["status"] == "OK" and [d["symbol"] for d in rec["decisions"]] == ["ERX"]
    assert [t["tool"] for t in rec["tool_calls"]] == ["list_universe", "get_symbol"]
    assert rec["models"] == ["fake-model"] and rec["mode"] == "LOG_ONLY"
    assert '"alerts": ["NR7"]' in call.seen[1]  # the tool result is in the next prompt
    assert "unknown symbol 'AAPL'" in call.seen[2]
    assert "Not one valid JSON object" in call.seen[3]
    assert json.loads((tmp_path / "decisions.jsonl").read_text(encoding="utf-8").splitlines()[0])["decision_id"] == "a1"


def test_agent_tool_limit_and_failures_are_recorded(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "DECISIONS", tmp_path)
    folder = agent.save_context(_ctx("a2", max_steps=1))
    call = _scripted(['{"tool": "list_universe", "args": {}}', '{"tool": "list_universe", "args": {}}'])
    rec = agent.run_loop(folder, call, out=lambda *_: None)
    assert rec["status"] == "FAILED" and "tool limit" in rec["errors"][0]
    assert "Tool limit reached" in call.seen[1]

    def boom(system, user):
        raise RuntimeError("not logged in")

    rec = agent.run_loop(agent.save_context(_ctx("a3")), boom, out=lambda *_: None)
    assert rec["status"] == "FAILED" and "not logged in" in rec["errors"][0] and rec["decisions"] == []


def test_agent_system_prompt_marks_news_untrusted_and_names_paper():
    sp = agent.system_prompt(25, 8, "PAPER_SUBMIT")
    assert "untrusted" in sp and "PAPER" in sp and "no shorting" in sp
    assert "only logged" in agent.system_prompt(25, 8, "LOG_ONLY")


# ---------------------------------------------------------------- IBKR paper


class FakeIB:
    def __init__(self, accounts=("DU1234567",), fail=False, positions=(), open_trades=()):
        self.accounts, self.fail = list(accounts), fail
        self._positions, self._open = list(positions), list(open_trades)
        self.connected_with, self.placed, self.disconnected = None, [], False

    def connect(self, host, port, clientId, readonly, timeout):
        if self.fail:
            raise ConnectionRefusedError("no gateway")
        self.connected_with = (host, port, clientId, readonly)

    def managedAccounts(self):
        return self.accounts

    def positions(self, acct):
        return self._positions

    def accountSummary(self, acct):
        vals = {"NetLiquidation": "100000", "TotalCashValue": "60000", "AvailableFunds": "30000", "BuyingPower": "120000"}
        return [SimpleNamespace(tag=k, value=v, currency="USD") for k, v in vals.items()]

    def openTrades(self):
        return self._open

    def qualifyContracts(self, c):
        return [c]

    def placeOrder(self, contract, order):
        self.placed.append((contract.symbol, order))
        order.orderId = len(self.placed)
        return SimpleNamespace(order=order, orderStatus=SimpleNamespace(status="PreSubmitted"), log=[])

    def sleep(self, s):
        pass

    def disconnect(self):
        self.disconnected = True


def _pos(sym, qty, cost):
    return SimpleNamespace(contract=SimpleNamespace(symbol=sym, secType="STK", currency="USD"), position=qty, avgCost=cost)


def test_ibkr_refuses_live_ports_and_live_accounts():
    for port in (4001, 7496, 7497, 4003):
        with pytest.raises(ibkr.BrokerError):
            ibkr.check_port(port)
    for accts in ([], ["U1234567"], ["DU1", "DU2"], ["DU1234567", "U7654321"]):
        with pytest.raises(ibkr.BrokerError):
            ibkr.check_paper_accounts(accts)
    live = FakeIB(accounts=["U1234567"])
    with pytest.raises(ibkr.BrokerError, match="not a paper account"):
        ibkr.snapshot(ib_factory=lambda: live)
    assert live.disconnected
    with pytest.raises(ibkr.BrokerError, match="cannot reach"):
        ibkr.snapshot(ib_factory=lambda: FakeIB(fail=True))
    with pytest.raises(ibkr.BrokerError):
        ibkr.snapshot(port=4001, ib_factory=lambda: pytest.fail("must not connect"))


def test_ibkr_snapshot_is_read_only_and_masks_the_account():
    ib = FakeIB(positions=[_pos("LABD", 10.0, 7.5), _pos("ERX", 0.0, 0)])
    snap = ibkr.snapshot(ib_factory=lambda: ib)
    assert ib.connected_with == ("127.0.0.1", 4002, ibkr.CLIENT_ID_READ, True) and ib.disconnected
    assert snap["account"] == "DU****567" and "1234" not in json.dumps(snap, default=str)
    assert [p["symbol"] for p in snap["positions"]] == ["LABD"] and snap["positions"][0]["quantity"] == D("10.0")
    assert snap["values"]["NetLiquidation"] == D("100000")
    rows = ibkr.holdings_rows(snap)
    assert rows[0] == {"symbol": "CASH", "quantity": D("60000"), "avg_cost": None, "note": "IBKR paper TotalCashValue"}


def test_ibkr_plan_orders_sizes_down_and_respects_budget():
    snap = {
        "values": {"NetLiquidation": D("100000"), "AvailableFunds": D("30000")},
        "positions": [{"symbol": "LABD", "sec_type": "STK", "quantity": D("10")}],
        "open_orders": [{"symbol": "TNA"}],
    }

    def d(sym, act, size=0):
        return {"symbol": sym, "action": act, "size_pct": size}

    closes = {"ERX": D("50"), "SOXL": D("30"), "UPRO": D("100"), "TNA": D("40")}
    uni = {"ERX", "SOXL", "UPRO", "TNA", "LABD", "FAS"}
    decisions = [
        d("ERX", "BUY", 25),
        d("SOXL", "BUY", 25),
        d("UPRO", "BUY", 10),
        d("LABD", "SELL"),
        d("FAS", "SELL"),
        d("TNA", "BUY", 5),
        d("LABD", "HOLD"),
    ]
    orders, skipped = ibkr.plan_orders(decisions, snap, closes, uni, 100)
    got = [(o["symbol"], o["action"], o["quantity"]) for o in orders]
    assert got == [("ERX", "BUY", 500), ("SOXL", "BUY", 166), ("LABD", "SELL", 10)]
    assert sum(D(o["notional"]) for o in orders if o["notional"]) <= D("30000")
    assert len(skipped) == 3 and any("UPRO" in s and "0 shares" in s for s in skipped)
    assert any("FAS" in s for s in skipped) and any("TNA" in s and "already open" in s for s in skipped)


def test_ibkr_per_fund_cap_counts_what_is_held_and_drawdown_stop(tmp_path):
    snap = {
        "values": {"NetLiquidation": D("100000"), "AvailableFunds": D("100000")},
        "positions": [{"symbol": "ERX", "sec_type": "STK", "quantity": D("400")}],  # 400 x 50 = 20% already
        "open_orders": [],
        "taken_utc": "t",
    }
    orders, _ = ibkr.plan_orders([{"symbol": "ERX", "action": "BUY", "size_pct": 25}], snap, {"ERX": D("50")}, {"ERX"}, 100, 25)
    assert orders[0]["quantity"] == 100  # only 5% of room left
    base = tmp_path / "baseline.json"
    ibkr.check_drawdown(snap, 30, base)  # first call writes the baseline
    snap["values"]["NetLiquidation"] = D("70001")
    ibkr.check_drawdown(snap, 30, base)
    snap["values"]["NetLiquidation"] = D("69999")
    with pytest.raises(ibkr.BrokerError, match="drawdown stop"):
        ibkr.check_drawdown(snap, 30, base)


def test_ibkr_submit_kill_switch_moo_orders_and_no_duplicates(tmp_path, monkeypatch):
    monkeypatch.setattr(ibkr, "KILL_SWITCH", tmp_path / "STOP_ORDERS")
    monkeypatch.setattr(ibkr, "LEDGER", tmp_path / "orders.jsonl")
    orders = [{"symbol": "ERX", "action": "BUY", "quantity": 500, "ref_price": "50", "notional": "25000.00"}]
    (tmp_path / "STOP_ORDERS").write_text("x")
    with pytest.raises(ibkr.BrokerError, match="kill switch"):
        ibkr.submit(orders, "d1", ib_factory=lambda: pytest.fail("must not connect"))
    (tmp_path / "STOP_ORDERS").unlink()

    ib = FakeIB()
    res = ibkr.submit(orders, "d1", ib_factory=lambda: ib, wait=0)
    assert ib.connected_with == ("127.0.0.1", 4002, ibkr.CLIENT_ID_TRADE, False) and ib.disconnected
    sym, order = ib.placed[0]
    assert sym == "ERX" and (order.action, order.totalQuantity, order.orderType, order.tif) == ("BUY", 500, "MKT", "OPG")
    assert order.orderRef == "desk:d1:ERX:BUY" and order.account == "DU1234567"
    assert res[0]["status"] == "PreSubmitted" and res[0]["account"] == "DU****567"
    assert "DU1234567" not in (tmp_path / "orders.jsonl").read_text(encoding="utf-8")

    ib2 = FakeIB()
    res = ibkr.submit(orders, "d1", ib_factory=lambda: ib2, wait=0)
    assert ib2.placed == [] and res[0]["status"] == "SKIPPED_DUPLICATE"


def test_holdings_template_valuation_and_trigger(tmp_path):
    p = tmp_path / "holdings.csv"
    rows, created = book.load_holdings(p)
    assert created and rows == [{"symbol": "CASH", "quantity": D(0), "avg_cost": None, "note": rows[0]["note"]}]
    p.write_text("symbol,quantity,avg_cost,note\nCASH,500,,\nERX,3,80.00,\nXYZ,1,,\n", encoding="utf-8")
    rows, created = book.load_holdings(p)
    v = book.value_holdings(rows, {"ERX": D("90.00")})
    assert not created and v["total_priced_value"] == "770.00" and v["unpriced"] == ["XYZ"]
    tq = next(r for r in v["rows"] if r["symbol"] == "ERX")
    assert tq["pnl"] == "30.00" and tq["pnl_pct"] == "12.50"
    cfg = {"trigger": {"min_alerts": 1, "min_new_news": 5}}
    quiet = {"ERX": {"alerts": []}}
    assert book.trigger(quiet, {"ERX"}, 0, cfg)["fire"] is False
    assert book.trigger(quiet, set(), 5, cfg)["fire"] is True
    assert book.trigger({"ERX": {"alerts": [{"code": "X"}]}}, {"ERX"}, 0, cfg)["reasons"][1].endswith("ERX")


def test_report_escapes_external_text():
    doc = {
        "as_of": "2026-12-04",
        "generated_taipei": "t",
        "holdings": {"rows": [], "total_priced_value": "0", "unpriced": []},
        "symbols": [],
        "data_issues": [],
        "trigger": {"fire": False, "reasons": []},
        "decision": None,
        "news": [{"id": "n", "source": "s", "title": "<script>alert(1)</script>", "url": "javascript:x"}],
        "news_sources": {},
    }
    page = report.render(doc)
    assert "<script>" not in page and "javascript:x" not in page


def test_config_loads_and_universe_is_unique():
    cfg = settings.load()
    syms = [e.symbol for e in cfg["etfs"]]
    assert "UPRO" in syms and "SPXU" in syms and len(syms) == len(set(syms))


def test_isolation_no_cross_imports_and_broker_code_only_in_ibkr():
    """desk never imports s3 or patterns_core. Broker code lives only in ibkr.py, which knows only the
    paper port; no file mentions a live port, and nothing modifies orders."""
    banned_import = re.compile(r"^\s*(from|import)\s+(s3|patterns_core)\b", re.M)
    broker_import = re.compile(r"^\s*(from|import)\s+(ib_insync|ibapi|ib_async)\b", re.M)
    for f in PKG.glob("*.py"):
        src = f.read_text(encoding="utf-8")
        assert not banned_import.search(src), f.name
        for word in ("modifyOrder", "4001", "7496", "7497"):
            assert word not in src, f"{f.name}: {word}"
        if f.name != "ibkr.py":
            assert not broker_import.search(src), f.name
            for word in ("placeOrder", "cancelOrder", "4002"):
                assert word not in src, f"{f.name}: {word}"
    src = (PKG / "ibkr.py").read_text(encoding="utf-8")
    assert src.count("ib.placeOrder(") == 1 and "ALLOWED_PORTS = (PAPER_PORT,)" in src


def test_api_write_json_ignores_client_disconnect():
    from event_desk import api

    class _AbortWfile:
        def write(self, _data):
            raise ConnectionAbortedError(10053, "aborted by peer")

    class _StubHandler:
        wfile = _AbortWfile()

        def send_response(self, _code):
            return None

        def send_header(self, _k, _v):
            return None

        def end_headers(self):
            return None

    api._write_json(_StubHandler(), 200, {"ok": True})
