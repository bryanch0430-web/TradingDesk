"""Phase 4 wave 2: the BUY caps are ENFORCED through the real order path (T2 to T5).

Chain: fake IB ticker -> PaperExecutor.fetch_quote -> MarketDataService (synthetic daily bars) -> risk.evaluate_and_reserve
-> store.reserve_and_create_order (temporary SQLite) -> PaperExecutor.submit_order into a mock IB. Offline only.

Quote: bid 39.98 / ask 40.00, so a BUY's limit (= sizing price) is 40.10 and a SELL's is 39.88. NLV 100000.
"""

from __future__ import annotations

import copy
import datetime as dt
import random
import tomllib
from decimal import ROUND_DOWN, Decimal
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace

import pytest

from event_desk import agent, buy_caps, buy_caps_wiring, ibkr, risk, settings
from event_desk import store as store_mod
from event_desk.data import Bar
from event_desk.market_data import MarketDataService
from event_desk.tests import phase4_fixture

D = Decimal
UTC = dt.timezone.utc
NOW = dt.datetime(2026, 12, 7, 15, 0, tzinfo=UTC)  # Monday 10:00 New York (RTH)
FIFTY, STOP5 = D("50"), D(5)
PX = D("40.10")  # BUY sizing price (ask 40.00 + 25 bps, rounded up to the tick)
CCY = {"base_currency": "USD", "fx_base_per_usd": "1", "native_values": {}}
CAND = "LABU"


class MockIB:
    def __init__(self):
        self.placed: list = []
        self._next = 900

    @property
    def errorEvent(self):
        class _Hook:
            def __iadd__(self, fn):
                return self

        return _Hook()

    def connect(self, *_a, **_k):
        return None

    def managedAccounts(self):
        return ["DU1234567"]

    def openTrades(self):
        return []

    def trades(self):
        return []

    def fills(self):
        return []

    def qualifyContracts(self, *contracts):
        return list(contracts)

    def reqMktData(self, *_a, **_k):
        return SimpleNamespace(bid=39.98, ask=40.00, last=39.99, bidSize=100, askSize=100, marketDataType=1)

    def cancelMktData(self, *_a, **_k):
        return None

    def placeOrder(self, contract, order):
        self._next += 1
        order.orderId = self._next
        self.placed.append((contract.symbol, order))
        return SimpleNamespace(order=order, orderStatus=SimpleNamespace(status="Submitted"), log=[], fills=[])

    def sleep(self, _s):
        return None

    def disconnect(self):
        return None


def series(seed: int, n: int = 70) -> list[Decimal]:
    rng = random.Random(seed)
    return [D(str(round(rng.gauss(0, 0.02), 6))) for _ in range(n)]


def bars_from(rets: list[Decimal], start: Decimal = FIFTY) -> list[Bar]:
    days, d = [], dt.date(2026, 12, 4)  # last bar Friday 2026-12-04 (3 days before NOW)
    while len(days) < len(rets) + 1:
        if d.weekday() < 5:
            days.append(d)
        d -= dt.timedelta(days=1)
    days.reverse()
    out, c = [], start
    for i, day in enumerate(days):
        if i:
            c = c * (1 + rets[i - 1])
        out.append(Bar(day, c, c, c, c, D("100000")))
    return out


def universe_bars(cfg, overrides: dict | None = None) -> dict:
    out = {e.symbol: bars_from(series(i + 1)) for i, e in enumerate(cfg["etfs"])}
    out.update(overrides or {})
    return out


LIMITS = {
    "portfolio_limits": {
        "max_gross_x": 10,
        "max_group_gross_x": 10,
        "corr_threshold": 0.8,
        "corr_lookback_returns": 60,
        "corr_min_returns": 40,
        "unknown_leverage": 3,
        "groups": {},
        "opposite_pairs": {},
    },
    "risk_sizing": {"risk_budget_pct": 5, "min_stop_pct": 1.0},
    "cash_check": {"binding_tags": ["TotalCashValue"], "safety_buffer_pct": 0, "commission_per_share": 0, "commission_min_per_order": 0},
}


def make_cfg(*, real: bool = False, **sections) -> dict:
    cfg = phase4_fixture.REAL_SETTINGS_LOAD() if real else settings.load()
    cfg["execution"]["mode"] = "paper_submit"
    cfg["execution"]["paper_account"] = "DU1234567"
    cfg["execution"]["extended_hours_enabled"] = False
    cfg["llm"]["require_tool_before_trade"] = False
    cfg["llm"]["risk_review"] = {"enabled": False}
    if not real:
        for name, sec in LIMITS.items():
            cfg[name] = copy.deepcopy(sec)
        for name, over in sections.items():
            if over is None:
                cfg.pop(name, None)
            elif isinstance(over, dict) and isinstance(cfg.get(name), dict):
                cfg[name].update(over)
            else:
                cfg[name] = over
    return cfg


def make_snap(*, positions=(), values=None, ccy=CCY, taken: dt.datetime = NOW, open_orders=()) -> dict:
    snap = {
        "source": "ibkr_paper",
        "account": "DU****567",
        "account_exact": "DU1234567",
        "port": 4002,
        "taken_utc": taken.isoformat(timespec="seconds"),
        "connection_status": "CONNECTED",
        "readonly_only": False,
        "values": values if values is not None else {"NetLiquidation": "100000", "AvailableFunds": "50000", "TotalCashValue": "50000"},
        "positions": [{"symbol": s, "sec_type": "STK", "quantity": str(q), "avg_cost": str(a)} for s, q, a in positions],
        "open_orders": list(open_orders),
    }
    if ccy is not None:
        snap["currency_info"] = ccy
    return snap


def buy(sym: str = CAND, size: int = 10, stop: int | str = 5, **kw) -> dict:
    return {"symbol": sym, "action": "BUY", "size_pct": size, "holding_days": 5, "stop_pct": stop, **kw}


def sell(sym: str = "SOXL") -> dict:
    return {"symbol": sym, "action": "SELL", "size_pct": 100, "holding_days": 1, "stop_pct": 5}


def run(
    db: Path,
    proposals: list[dict],
    *,
    cfg: dict | None = None,
    snap: dict | None = None,
    bars: dict | None = None,
    research_id: str = "res_w2",
    submit: bool = True,
    before=None,
    event_type: str = "NEWS",
) -> dict:
    cfg = cfg if cfg is not None else make_cfg()
    snap = snap if snap is not None else make_snap()
    ib = MockIB()
    clock = lambda: NOW  # noqa: E731
    ex = ibkr.PaperExecutor(
        port=4002,
        expected_account="DU1234567",
        ib_factory=lambda: ib,
        clock=clock,
        kill_switch_path=db.parent / "STOP_ORDERS",
        baseline_path=db.parent / "baseline.json",
        cfg=cfg,
        lease_checker=lambda _now: None,
        wait_seconds=0,
    )
    with store_mod.DeskStore(db) as st:
        if before is not None:
            before(st)
        md = MarketDataService(store=st, quote_fetcher=ex.fetch_quote, daily_bars_override=bars if bars is not None else universe_bars(cfg))
        st.save_holdings_snapshot(snap)
        res = risk.evaluate_and_reserve(
            research_run={"research_id": research_id, "status": "OK", "started_utc": NOW.isoformat(timespec="seconds")},
            event={"event_id": f"ev_{research_id}", "event_type": event_type, "source": "cnbc_top", "payload": {}},
            proposals=proposals,
            holdings_snapshot=snap,
            market_data=md,
            store=st,
            cfg=cfg,
            now_utc=NOW,
            kill_switch_path=db.parent / "STOP_ORDERS",
            baseline_path=db.parent / "baseline.json",
        )
        submitted = {}
        if submit:
            for it in res["intents"]:
                submitted[it.action] = ex.submit_order(it, st)
        rows = {rk["action"]: rk for rk in res["risk_checks"]}
        out = {
            "res": res,
            "risk": rows,
            "orders": {a: st.get_order(f"desk:{research_id}:{rk['symbol']}:{a}") for a, rk in rows.items()},
            "records": {a: st.get_buy_caps_record(risk_id=rk["risk_id"]) for a, rk in rows.items()},
            "records_by_order": {a: st.get_buy_caps_record(order_ref=f"desk:{research_id}:{rk['symbol']}:{a}") for a, rk in rows.items()},
            "placed": [(s, o.action, int(o.totalQuantity), o.orderRef) for s, o in ib.placed],
            "submitted": submitted,
            "n_orders": len(st.list_orders(limit=1000)),
        }
    return out


def risk_usd(qty: int, held: int = 0, stop: Decimal = STOP5, px: Decimal = PX) -> str:
    return buy_caps.cent_up(Fraction(px) * Fraction(stop) / 100 * (held + qty))


def assert_bound(out: dict, qty: int, binding: str, *, held: int = 0, stop: Decimal = STOP5) -> None:
    rk, order, rec = out["risk"]["BUY"], out["orders"]["BUY"], out["records_by_order"]["BUY"]
    assert rk["approved"] is True and rk["planned_qty"] == qty, rk["reasons"]
    assert rec is not None and rec["binding_constraint"] == binding and rec["final_qty"] == qty
    assert rec["initial_risk_usd"] == risk_usd(qty, 0, stop) and rec["position_risk_usd"] == risk_usd(qty, held, stop)
    assert rec["record"]["qty"] == qty and rec["record"]["binding"] == binding
    notional = str((D(qty) * PX).quantize(D("0.01")))
    assert order["quantity"] == qty and order["remaining_qty"] == qty and order["reserved_notional"] == notional
    assert rk["reserved_notional"] == notional
    intent = out["res"]["intents"][0]
    assert intent.quantity == qty and intent.action == "BUY"
    assert out["placed"] == [(CAND, "BUY", qty, f"desk:res_w2:{CAND}:BUY")]


def assert_refused(out: dict, code: str) -> None:
    rk = out["risk"]["BUY"]
    assert rk["approved"] is False and rk["decision_status"] == "REJECTED" and rk["planned_qty"] == 0
    assert any(r.startswith(code) for r in rk["reasons"]), rk["reasons"]
    assert rk["reserved_notional"] == "0" and out["orders"]["BUY"] is None
    assert not any(it.action == "BUY" for it in out["res"]["intents"])
    assert not any(p[1] == "BUY" for p in out["placed"])


# ------------------------------------------------------------------------------------------------ T2: each cap binds


def held_close(bars: dict, sym: str) -> Fraction:
    return Fraction(bars[sym][-1].c)


def test_t2_unbound_buy_is_sized_as_before_and_binding_is_the_requested_size(tmp_path):
    out = run(tmp_path / "a.db", [buy()])
    assert_bound(out, int((D(10000) / PX).to_integral_value(ROUND_DOWN)), "REQUESTED_SIZE_PCT")  # 249


def test_t2_portfolio_gross_binds(tmp_path):
    cfg = make_cfg(portfolio_limits={"max_gross_x": 0.3})
    bars = universe_bars(cfg)
    held = Fraction(100) * held_close(bars, "UPRO") * 3
    exp = int((Fraction(30000) - held) // (Fraction(PX) * 3))
    assert 1 <= exp < 249
    out = run(tmp_path / "a.db", [buy()], cfg=cfg, bars=bars, snap=make_snap(positions=[("UPRO", 100, 50)]))
    assert_bound(out, exp, "PORTFOLIO_GROSS")
    assert out["records_by_order"]["BUY"]["record"]["detail.PORTFOLIO_GROSS.gross_now_usd"] == buy_caps.exact_str(held)


def test_t2_portfolio_group_static_binds(tmp_path):
    cfg = make_cfg(portfolio_limits={"max_group_gross_x": 0.2, "groups": {"g": ["LABU", "UPRO"]}})
    bars = universe_bars(cfg)
    held = Fraction(100) * held_close(bars, "UPRO") * 3
    exp = int((Fraction(20000) - held) // (Fraction(PX) * 3))
    out = run(tmp_path / "a.db", [buy()], cfg=cfg, bars=bars, snap=make_snap(positions=[("UPRO", 100, 50)]))
    assert_bound(out, exp, "PORTFOLIO_GROUP")
    assert out["records_by_order"]["BUY"]["record"]["detail.PORTFOLIO_GROUP.group_members"] == "LABU,UPRO"


def test_t2_portfolio_group_by_60_day_correlation_binds_and_an_uncorrelated_fund_does_not(tmp_path):
    cfg = make_cfg(portfolio_limits={"max_group_gross_x": 0.2})
    same = series(99)
    bars = universe_bars(cfg, {"LABU": bars_from(same, D("40")), "UPRO": bars_from(same, D("50"))})  # rho = 1
    held = Fraction(100) * held_close(bars, "UPRO") * 3
    exp = int((Fraction(20000) - held) // (Fraction(PX) * 3))
    out = run(tmp_path / "a.db", [buy()], cfg=cfg, bars=bars, snap=make_snap(positions=[("UPRO", 100, 50)]))
    assert_bound(out, exp, "PORTFOLIO_GROUP")
    assert out["records_by_order"]["BUY"]["record"]["detail.PORTFOLIO_GROUP.group_members"] == "LABU,UPRO"
    # control: independent series -> UPRO is not in LABU's group; the group cap is the candidate alone
    out2 = run(tmp_path / "b.db", [buy()], cfg=cfg, snap=make_snap(positions=[("UPRO", 100, 50)]))
    exp2 = int(Fraction(20000) // (Fraction(PX) * 3))
    assert_bound(out2, exp2, "PORTFOLIO_GROUP")
    assert out2["records_by_order"]["BUY"]["record"]["detail.PORTFOLIO_GROUP.group_members"] == "LABU"


def test_t2_opposite_direction_conflict_refuses_soxl_while_soxs_is_held(tmp_path):
    out = run(tmp_path / "a.db", [buy("SOXL")], snap=make_snap(positions=[("SOXS", 10, 20)]))
    assert_refused(out, "OPPOSITE_DIRECTION_CONFLICT")
    rec = out["records"]["BUY"]
    assert rec["binding_constraint"] == "OPPOSITE_DIRECTION_CONFLICT" and rec["final_qty"] == 0 and rec["initial_risk_usd"] == "0.00"
    assert out["records_by_order"]["BUY"] is None  # no order row was created


def test_t2_risk_budget_binds_on_the_whole_position(tmp_path):
    cfg = make_cfg(risk_sizing={"risk_budget_pct": 0.1})  # budget USD 100
    per = Fraction(PX) * 5 / 100  # 2.005
    exp = int((Fraction(100) - 20 * per) // per)
    out = run(tmp_path / "a.db", [buy()], cfg=cfg, snap=make_snap(positions=[(CAND, 20, 40)]))
    assert_bound(out, exp, "RISK_BUDGET", held=20)
    assert out["records_by_order"]["BUY"]["record"]["detail.RISK_BUDGET.held_qty"] == "20"


def test_t2_min_stop_floor_is_used_for_sizing(tmp_path):
    cfg = make_cfg(risk_sizing={"risk_budget_pct": 0.1, "min_stop_pct": 4})
    out = run(tmp_path / "a.db", [buy(stop="0.5")], cfg=cfg)
    per = Fraction(PX) * 4 / 100
    assert_bound(out, int(Fraction(100) // per), "RISK_BUDGET", stop=D(4))


def test_t2_cash_binds(tmp_path):
    cfg = make_cfg(cash_check={"safety_buffer_pct": 0.5, "commission_per_share": 0.005, "commission_min_per_order": 1.0})
    room = Fraction(3000) * Fraction("99.5") / 100
    exp = min(int(room // (Fraction(PX) + Fraction("0.005"))), int((room - 1) // Fraction(PX)))
    vals = {"NetLiquidation": "100000", "AvailableFunds": "50000", "TotalCashValue": "3000"}
    out = run(tmp_path / "a.db", [buy()], cfg=cfg, snap=make_snap(values=vals))
    assert_bound(out, exp, "CASH")


def test_t2_cash_counts_a_partially_filled_reservation(tmp_path):
    vals = {"NetLiquidation": "100000", "AvailableFunds": "50000", "TotalCashValue": "5000"}

    def seed(st):
        _insert_active_buy(st, "desk:old:UPRO:BUY", "UPRO", reserved="3000.00", qty=100, remaining=50)

    out = run(tmp_path / "a.db", [buy()], snap=make_snap(values=vals), before=seed)
    exp = int((Fraction(5000) - 1500) // Fraction(PX))
    assert_bound(out, exp, "CASH")
    assert out["records_by_order"]["BUY"]["record"]["reserved_buy_total"] == "1500.00"


def test_t2_corporate_action_pending_refuses_the_symbol(tmp_path):
    action = {"symbol": CAND, "effective_date": dt.date(2026, 12, 1), "new_shares": 1, "old_shares": 10, "kind": "REVERSE_SPLIT"}
    out = run(tmp_path / "a.db", [buy()], cfg=make_cfg(corporate_actions=[action]))
    assert_refused(out, "CORPORATE_ACTION_PENDING: LABU:2026-12-01")
    assert out["records"]["BUY"]["binding_constraint"] == "CORPORATE_ACTION_PENDING"
    # a future-dated action is not pending
    later = {**action, "effective_date": dt.date(2026, 12, 21)}
    assert_bound(run(tmp_path / "b.db", [buy()], cfg=make_cfg(corporate_actions=[later])), 249, "REQUESTED_SIZE_PCT")


def test_t2_existing_symbol_cap_still_binds_when_smallest(tmp_path):
    out = run(tmp_path / "a.db", [buy()], snap=make_snap(positions=[(CAND, 500, 40)]))
    exp = int(((D(25000) - 500 * PX) / PX).to_integral_value(ROUND_DOWN))  # 123
    assert_bound(out, exp, "SYMBOL_CAP", held=500)


def test_t2_proposed_qty_binds(tmp_path):
    assert_bound(run(tmp_path / "a.db", [buy(proposed_qty=7)]), 7, "PROPOSED_QTY")


# ------------------------------------------------------------------------------------------------ T3: concurrency


def _insert_active_buy(st, ref: str, sym: str, *, reserved: str, qty: int, remaining: int, status: str = "PARTIALLY_FILLED"):
    first = "2026-12-07T14:00:00+00:00" if remaining < qty else None
    st._conn.execute(
        "INSERT INTO orders (order_ref, intent_key, risk_id, research_id, event_id, account_masked, port, symbol, action,"
        " order_type, tif, quantity, limit_price, reserved_notional, status, filled_qty, remaining_qty, created_utc,"
        " first_fill_utc, source_mode) VALUES (?, ?, 'risk_x', 'res_x', 'ev_x', 'DU****567', 4002, ?, 'BUY', 'LMT', 'DAY',"
        " ?, '30.00', ?, ?, ?, ?, '2026-12-07T13:59:00+00:00', ?, 'live')",
        (ref, ref, sym, qty, reserved, status, qty - remaining, remaining, first),
    )


def test_t3_two_buys_in_one_run_cannot_together_exceed_the_gross_cap(tmp_path):
    cfg = make_cfg(portfolio_limits={"max_gross_x": 0.12})
    per = Fraction(PX) * 3
    q1 = int(Fraction(12000) // per)
    out = run(tmp_path / "a.db", [buy("LABU"), buy("UPRO")], cfg=cfg, submit=False)
    labu = next(r for r in out["res"]["risk_checks"] if r["symbol"] == "LABU")
    upro = next(r for r in out["res"]["risk_checks"] if r["symbol"] == "UPRO")
    assert labu["approved"] is True and labu["planned_qty"] == q1
    room = Fraction(12000) - Fraction(D(labu["reserved_notional"])) * 3
    assert int(room // per) == 0
    assert upro["approved"] is False and any(r.startswith("PORTFOLIO_GROSS_LIMIT") for r in upro["reasons"])


def test_t3_two_store_connections_see_each_others_reservation(tmp_path):
    cfg = make_cfg(portfolio_limits={"max_gross_x": 0.12})
    db = tmp_path / "shared.db"
    first = run(db, [buy("LABU")], cfg=cfg, research_id="res_one", submit=False)
    assert first["risk"]["BUY"]["approved"] is True
    with store_mod.DeskStore(db) as other_conn:  # a second connection is open while the second BUY reserves
        second = run(db, [buy("UPRO")], cfg=cfg, research_id="res_two", submit=False)
        assert other_conn.get_order("desk:res_one:LABU:BUY")["status"] == "PENDING_SEND"
    assert second["risk"]["BUY"]["approved"] is False
    assert any(r.startswith("PORTFOLIO_GROSS_LIMIT") for r in second["risk"]["BUY"]["reasons"])


def test_t3_partially_filled_reservations_with_non_terminating_ratios_do_not_wedge(tmp_path):
    a, b = D("1000") * (D(2) / D(3)), D("12345.67") * (D(1) / D(3))  # the store's 28-digit per-row amounts
    assert Fraction(a) + Fraction(b) != Fraction(a + b)  # the note's repro: a map of those would not sum to its total

    def seed(st):
        _insert_active_buy(st, "desk:old:UPRO:BUY", "UPRO", reserved="1000", qty=3, remaining=2)
        _insert_active_buy(st, "desk:old:TNA:BUY", "TNA", reserved="12345.67", qty=3, remaining=1)

    out = run(tmp_path / "a.db", [buy()], before=seed)
    rec = out["records_by_order"]["BUY"]["record"]
    assert rec["reserved_buy_total"] == "4781.90"  # 666.67 + 4115.23, each rounded up to the cent
    assert out["risk"]["BUY"]["approved"] is True and out["risk"]["BUY"]["planned_qty"] == 249


def test_t3_unmanaged_broker_buy_is_priced_at_its_own_close(tmp_path):
    cfg = make_cfg(cash_check={"binding_tags": ["TotalCashValue"]})
    bars = universe_bars(cfg)
    oo = [{"order_ref": "", "symbol": "TMF", "action": "BUY", "quantity": "100", "limit_price": None}]
    vals = {"NetLiquidation": "100000", "AvailableFunds": "50000", "TotalCashValue": "50000"}
    out = run(tmp_path / "a.db", [buy()], cfg=cfg, bars=bars, snap=make_snap(values=vals, open_orders=oo))
    own = buy_caps_wiring._cent_up(Fraction(100) * held_close(bars, "TMF"))
    assert out["records_by_order"]["BUY"]["record"]["reserved_buy_total"] == str(own)


# ------------------------------------------------------------------------------------------------ T4: fail closed


def _no_buy_reserved(out):
    assert out["n_orders"] == 0 and out["placed"] == [] and out["res"]["intents"] == []


@pytest.mark.parametrize(
    "section, value, code",
    [
        ("portfolio_limits", None, "PORTFOLIO_CONFIG_INVALID"),
        ("risk_sizing", None, "RISK_SIZING_CONFIG_INVALID"),
        ("cash_check", None, "CASH_CONFIG_INVALID"),
        ("portfolio_limits", {"max_gross_x": 0}, "PORTFOLIO_CONFIG_INVALID"),
        ("portfolio_limits", {"surprise": 1}, "PORTFOLIO_CONFIG_INVALID"),
        ("risk_sizing", {"risk_budget_pct": "0.5"}, "RISK_SIZING_CONFIG_INVALID"),
        ("risk_sizing", {"risk_budget_pct": 9}, "RISK_SIZING_CONFIG_INVALID"),
        ("cash_check", {"binding_tags": ["NetLiquidation"]}, "CASH_CONFIG_INVALID"),
        ("cash_check", {"safety_buffer_pct": -1}, "CASH_CONFIG_INVALID"),
        ("corporate_actions", [{"symbol": "LABU"}], "CORPORATE_ACTION_CONFIG_INVALID"),
    ],
)
def test_t4_missing_or_invalid_section_refuses_and_reserves_nothing(tmp_path, section, value, code):
    out = run(tmp_path / "a.db", [buy()], cfg=make_cfg(**{section: value}))
    assert_refused(out, code)
    _no_buy_reserved(out)


@pytest.mark.parametrize(
    "snap_kw, code",
    [
        ({"values": {"NetLiquidation": "100000", "AvailableFunds": "50000"}}, "CASH_INPUT_MISSING"),
        ({"ccy": None}, "CASH_CURRENCY_UNVERIFIED"),
        ({"ccy": {"base_currency": "HKD", "fx_base_per_usd": "7.8", "native_values": {}}}, "CASH_CURRENCY_UNVERIFIED"),
    ],
)
def test_t4_account_values_absent_or_unverified_refuse(tmp_path, snap_kw, code):
    out = run(tmp_path / "a.db", [buy()], snap=make_snap(**snap_kw))
    assert_refused(out, code)
    _no_buy_reserved(out)


def test_t4_converted_cash_tag_is_accepted(tmp_path):
    ccy = {"base_currency": "HKD", "fx_base_per_usd": "7.8", "native_values": {"TotalCashValue": "390000"}}
    assert_bound(run(tmp_path / "a.db", [buy()], snap=make_snap(ccy=ccy)), 249, "REQUESTED_SIZE_PCT")


def test_t4_settled_cash_configured_but_not_fetched_refuses(tmp_path):
    out = run(tmp_path / "a.db", [buy()], cfg=make_cfg(cash_check={"binding_tags": ["SettledCash"]}))
    assert_refused(out, "CASH_INPUT_MISSING: configured cash tag SettledCash is absent")
    assert "SettledCash" not in ibkr.SUMMARY_TAGS


@pytest.mark.parametrize("when", ["after", "same_second"])
def test_t4_fill_after_the_snapshot_makes_it_too_old(tmp_path, when):
    t = (NOW + dt.timedelta(seconds=30)) if when == "after" else NOW

    def seed(st):
        _insert_active_buy(st, "desk:old:UPRO:BUY", "UPRO", reserved="300.00", qty=10, remaining=5)
        st._conn.execute(
            "INSERT INTO order_fills (fill_id, order_ref, research_id, symbol, action, filled_qty, fill_price, fill_utc,"
            " cumulative_qty, remaining_qty) VALUES ('f1', 'desk:old:UPRO:BUY', 'res_x', 'UPRO', 'BUY', 5, '30', ?, 5, 5)",
            (t.isoformat(timespec="seconds"),),
        )

    out = run(tmp_path / "a.db", [buy()], before=seed)
    assert_refused(out, "BUY_SNAPSHOT_STALE")
    assert out["records"]["BUY"]["final_qty"] == 0 and out["records"]["BUY"]["binding_constraint"] is None


def test_t4_fill_before_the_snapshot_and_an_unfilled_order_end_after_it_pass(tmp_path):
    def seed(st):
        _insert_active_buy(st, "desk:old:UPRO:BUY", "UPRO", reserved="300.00", qty=10, remaining=10, status="SUBMITTED")
        later = (NOW + dt.timedelta(seconds=5)).isoformat(timespec="seconds")
        st._conn.execute("UPDATE orders SET status = 'BLOCKED', completed_utc = ? WHERE order_ref = 'desk:old:UPRO:BUY'", (later,))
        st._conn.execute(
            "INSERT INTO order_fills (fill_id, order_ref, research_id, symbol, action, filled_qty, fill_price, fill_utc,"
            " cumulative_qty, remaining_qty) VALUES ('f0', 'desk:older:TNA:BUY', 'res_x', 'TNA', 'BUY', 5, '30', ?, 5, 0)",
            ((NOW - dt.timedelta(seconds=1)).isoformat(timespec="seconds"),),
        )

    assert_bound(run(tmp_path / "a.db", [buy()], before=seed), 249, "REQUESTED_SIZE_PCT")


def test_t4_snapshot_without_taken_utc_refuses(tmp_path):
    snap = make_snap()
    snap.pop("taken_utc")
    out = run(tmp_path / "a.db", [buy()], snap=snap)
    assert_refused(out, "BUY_SNAPSHOT_STALE")


@pytest.mark.parametrize("n_bars", [0, 20])
def test_t4_candidate_bars_missing_for_correlation_refuses(tmp_path, n_bars):
    cfg = make_cfg()
    bars = universe_bars(cfg, {CAND: bars_from(series(5, n_bars))[:n_bars]})
    out = run(tmp_path / "a.db", [buy()], cfg=cfg, bars=bars)
    assert_refused(out, "PORTFOLIO_INPUT_INVALID")
    _no_buy_reserved(out)


def test_t4_held_symbol_without_bars_is_counted_not_refused(tmp_path):
    cfg = make_cfg(portfolio_limits={"max_gross_x": 0.3})
    bars = universe_bars(cfg)
    bars.pop("UPRO")
    out = run(tmp_path / "a.db", [buy()], cfg=cfg, bars=bars, snap=make_snap(positions=[("UPRO", 100, 50), ("QQQ", 5, 500)]))
    held = Fraction(100) * 50 * 3 + Fraction(5) * 500 * 3  # avg-cost pricing at max(leverage, unknown 3); QQQ never read
    exp = int((Fraction(30000) - held) // (Fraction(PX) * 3))
    assert_bound(out, exp, "PORTFOLIO_GROSS")
    assert "PRICED_FROM_AVG_COST" in out["records_by_order"]["BUY"]["record"]["detail.PORTFOLIO_GROSS.flags"]


def test_t4_shipped_desk_toml_sizes_the_buy_by_the_risk_budget_and_sends_the_sell(tmp_path):
    cfg = make_cfg(real=True)
    assert {"portfolio_limits", "risk_sizing", "cash_check"} <= set(cfg) and "corporate_actions" not in cfg
    snap = make_snap(positions=[("SOXL", 100, 40)])
    alone = run(tmp_path / "alone.db", [sell()], cfg=cfg, snap=snap)
    out = run(tmp_path / "a.db", [buy(size=25, stop=10), sell()], cfg=cfg, snap=snap)
    # risk budget 1.0 % of NLV 100000 = 1000 USD; per share 40.10 x 10 % = 4.01 USD; candidate LABU not held
    exp = int(Fraction(100000) * Fraction(1) / 100 // (Fraction(PX) * 10 / 100))
    assert exp == 249
    rk, rec = out["risk"]["BUY"], out["records_by_order"]["BUY"]
    assert rk["approved"] is True and rk["planned_qty"] == exp, rk["reasons"]
    assert rec["binding_constraint"] == "RISK_BUDGET" and rec["final_qty"] == exp
    assert rec["initial_risk_usd"] == risk_usd(exp, 0, D(10)) == "998.49"
    assert (CAND, "BUY", exp, f"desk:res_w2:{CAND}:BUY") in out["placed"]
    assert out["risk"]["SELL"]["approved"] is True and ("SOXL", "SELL", 100, "desk:res_w2:SOXL:SELL") in out["placed"]
    # the SELL is the same as alone; only the mock broker's order id differs because the BUY was placed too
    rk_m, order_m, placed_m, rec_m = _sell_view(out)
    rk_a, order_a, placed_a, rec_a = _sell_view(alone)
    drop = {"broker_order_id"}
    assert rk_m == rk_a and placed_m == placed_a and rec_m is rec_a is None
    assert {k: v for k, v in order_m.items() if k not in drop} == {k: v for k, v in order_a.items() if k not in drop}


def test_t4_shipped_desk_toml_with_the_sections_removed_refuses_every_buy_and_sends_the_sell(tmp_path):
    cfg = make_cfg(real=True)
    for name in ("portfolio_limits", "risk_sizing", "cash_check"):
        cfg.pop(name)
    out = run(tmp_path / "a.db", [buy(), sell()], cfg=cfg, snap=make_snap(positions=[("SOXL", 100, 40)]))
    reasons = out["risk"]["BUY"]["reasons"]
    assert [r.split(":")[0] for r in reasons] == ["PORTFOLIO_CONFIG_INVALID", "RISK_SIZING_CONFIG_INVALID", "CASH_CONFIG_INVALID"]
    assert out["orders"]["BUY"] is None
    assert out["risk"]["SELL"]["approved"] is True and out["placed"] == [("SOXL", "SELL", 100, "desk:res_w2:SOXL:SELL")]


@pytest.mark.parametrize("ccy", [None, {"base_currency": "HKD", "fx_base_per_usd": "7.8", "native_values": {}}])
def test_t4_shipped_desk_toml_unverified_currency_refuses_the_buy_and_sends_the_sell(tmp_path, ccy):
    cfg = make_cfg(real=True)
    out = run(tmp_path / "a.db", [buy(), sell()], cfg=cfg, snap=make_snap(positions=[("SOXL", 100, 40)], ccy=ccy))
    assert_refused(out, "CASH_CURRENCY_UNVERIFIED")
    assert out["risk"]["SELL"]["approved"] is True and out["placed"] == [("SOXL", "SELL", 100, "desk:res_w2:SOXL:SELL")]


def test_t2_opposite_conflict_is_not_also_reported_as_missing_portfolio_caps(tmp_path):
    out = run(tmp_path / "a.db", [buy("SOXL")], snap=make_snap(positions=[("SOXS", 10, 20)]))
    reasons = out["risk"]["BUY"]["reasons"]
    assert reasons[0].startswith("OPPOSITE_DIRECTION_CONFLICT: ")
    assert not any(r.startswith("BUY_CAPS_INPUT_INVALID") for r in reasons), reasons
    rec = out["records"]["BUY"]
    assert rec["binding_constraint"] == "OPPOSITE_DIRECTION_CONFLICT" and rec["final_qty"] == 0
    assert not any(str(v).startswith("BUY_CAPS_INPUT_INVALID") for v in rec["record"].values())


# ------------------------------------------------------------------------------------------------ T5: mixed batches


def _sell_view(out):
    rk = {k: v for k, v in out["risk"]["SELL"].items() if k != "risk_id"}
    order = {k: v for k, v in (out["orders"]["SELL"] or {}).items() if k not in ("risk_id", "auth_id")}
    return rk, order, [p for p in out["placed"] if p[1] == "SELL"], out["records"]["SELL"]


def _inject(monkeypatch, how: str):
    def boom(*_a, **_k):
        raise RuntimeError("injected")

    if how == "build_raises":
        monkeypatch.setattr(buy_caps_wiring, "build_hook", boom)
    elif how == "caps_fn_raises":
        real = buy_caps_wiring.build_hook

        def build(**kw):
            h = real(**kw)
            return buy_caps_wiring.BuyCapsHook(caps_fn=boom, prices=h.prices, max_price=h.max_price, snapshot_taken_utc=h.snapshot_taken_utc)

        monkeypatch.setattr(buy_caps_wiring, "build_hook", build)
    elif how == "evaluate_raises":
        monkeypatch.setattr(buy_caps, "evaluate", boom)
    elif how == "freshness_raises":
        monkeypatch.setattr(buy_caps_wiring, "_changed_since", boom)
    elif how == "build_returns_garbage":
        monkeypatch.setattr(buy_caps_wiring, "build_hook", lambda **_k: None)


@pytest.mark.parametrize("how", ["build_raises", "caps_fn_raises", "evaluate_raises", "freshness_raises", "build_returns_garbage"])
@pytest.mark.parametrize("order", ["buy_first", "sell_first"])
def test_t5_mixed_batch_buy_raises_sell_reserved_and_sent_unchanged(tmp_path, monkeypatch, how, order):
    snap = make_snap(positions=[("SOXL", 100, 40)])
    alone = run(tmp_path / "alone.db", [sell()], snap=snap)
    _inject(monkeypatch, how)
    batch = [buy(), sell()] if order == "buy_first" else [sell(), buy()]
    mixed = run(tmp_path / "mixed.db", batch, snap=snap)
    b = mixed["risk"]["BUY"]
    assert b["approved"] is False and b["reasons"][0].startswith("BUY_CAPS_ERROR") and mixed["orders"]["BUY"] is None
    assert _sell_view(mixed) == _sell_view(alone)
    assert mixed["risk"]["SELL"]["approved"] is True and mixed["risk"]["SELL"]["reserved_sell_qty"] == 100
    assert mixed["placed"] == [("SOXL", "SELL", 100, "desk:res_w2:SOXL:SELL")]
    assert [o["action"] for o in mixed["res"]["orders"]] == ["SELL"]
    assert mixed["records"]["SELL"] is None


def test_t5_sell_never_builds_a_hook_or_passes_the_kwarg(tmp_path, monkeypatch):
    calls: list = []
    real_build = buy_caps_wiring.build_hook
    monkeypatch.setattr(buy_caps_wiring, "build_hook", lambda **kw: calls.append(kw["symbol"]) or real_build(**kw))
    real_reserve = store_mod.DeskStore.reserve_and_create_order
    seen: list = []

    def spy(self, **kw):
        seen.append((kw["action"], "buy_caps_hook" in kw))
        return real_reserve(self, **kw)

    monkeypatch.setattr(store_mod.DeskStore, "reserve_and_create_order", spy)
    run(tmp_path / "a.db", [sell(), buy()], snap=make_snap(positions=[("SOXL", 100, 40)]))
    assert calls == [CAND] and seen == [("SELL", False), ("BUY", True)]


# ------------------------------------------------------------------------------------------------ config template, agent


def _desk_toml_text() -> str:
    return (Path(settings.__file__).parent / "config" / "desk.toml").read_text(encoding="utf-8")


def _example_corporate_actions_cfg() -> dict:
    text = _desk_toml_text()
    block = text.split("# BEGIN CORPORATE ACTIONS EXAMPLE (do not uncomment)\n", 1)[1].split("# END CORPORATE ACTIONS EXAMPLE", 1)[0]
    lines = block.splitlines()
    assert lines and all(ln.startswith("# ") for ln in lines)  # every example line is a comment
    return tomllib.loads("\n".join(ln[2:] for ln in lines))


def test_shipped_desk_toml_buy_caps_have_the_chosen_values():
    from event_desk import cash_check, portfolio_limits, risk_sizing

    real = phase4_fixture.REAL_SETTINGS_LOAD()
    p = portfolio_limits.load_config(real)
    assert isinstance(p, portfolio_limits.PortfolioConfig), p
    assert (p.max_gross_x, p.max_group_gross_x, p.corr_threshold) == (D("1.5"), D("1.0"), D("0.8"))
    assert (p.corr_lookback_returns, p.corr_min_returns, p.unknown_leverage) == (60, 40, 3)
    assert dict(p.groups) == {"us_equity_bull": frozenset({"UPRO", "SOXL", "TECL", "TNA"})}
    assert real["portfolio_limits"]["opposite_pairs"] == {}  # no EXTRA pair; derived same-theme pairs always apply
    r = risk_sizing.load_config(real)
    assert isinstance(r, risk_sizing.RiskSizingConfig) and (r.risk_budget_pct, r.min_stop_pct) == (D("1.0"), D("1.0"))
    c = cash_check.load_config(real)
    assert isinstance(c, cash_check.CashConfig) and c.binding_tags == ("TotalCashValue",)
    assert (c.safety_buffer_pct, c.commission_per_share, c.commission_min_per_order) == (D("0.5"), D("0.005"), D("1.0"))
    # the per-symbol cap the caps sit beside is unchanged
    assert real["llm"]["max_position_pct"] == 25


def test_shipped_desk_toml_has_no_active_corporate_action_and_the_examples_would_block():
    from event_desk import corporate_actions

    real = phase4_fixture.REAL_SETTINGS_LOAD()
    assert "corporate_actions" not in real
    assert corporate_actions.load_actions(real) == []  # no row is valid (no CORPORATE_ACTION_CONFIG_INVALID)
    text = _desk_toml_text()
    assert not any(ln.startswith("[[corporate_actions]]") for ln in text.splitlines())
    caps = text.split("# BEGIN PHASE4 BUY CAPS\n", 1)[1].split("# END PHASE4 BUY CAPS\n", 1)[0]
    assert "corporate_actions" not in caps  # the examples are not inside the active block
    assert text.index("# END PHASE4 BUY CAPS\n") < text.index("# BEGIN CORPORATE ACTIONS EXAMPLE")
    assert "uncommenting them would block every SOXS / TECS / TZA BUY" in text
    acts = corporate_actions.load_actions(_example_corporate_actions_cfg())
    assert [a.key for a in acts] == ["SOXS:2026-07-15", "TECS:2026-07-15", "TZA:2026-07-15"]
    syms = ["SOXS", "TECS", "TZA"]
    assert [a.key for a in corporate_actions.pending_actions(acts, syms, dt.date(2026, 12, 19), ())] == [a.key for a in acts]


def test_new_sections_are_not_in_the_config_hash():
    from event_desk import authz

    base = phase4_fixture.REAL_SETTINGS_LOAD()
    names = ("portfolio_limits", "risk_sizing", "cash_check", "corporate_actions")
    assert not set(names) & set(authz.DEFAULT_CONFIG_SECTIONS)
    assert {"portfolio_limits", "risk_sizing", "cash_check"} <= set(base)
    h = authz.compute_config_hash(base)
    stripped = {k: v for k, v in base.items() if k not in names}
    assert authz.compute_config_hash(stripped) == h
    changed = copy.deepcopy(base)
    changed["risk_sizing"]["risk_budget_pct"] = 3.0
    changed["portfolio_limits"]["max_gross_x"] = 9
    changed["cash_check"]["safety_buffer_pct"] = 10
    changed["corporate_actions"] = [{"symbol": "SOXS", "effective_date": "2026-07-15", "new_shares": 1, "old_shares": 10, "kind": "REVERSE_SPLIT"}]
    assert authz.compute_config_hash(changed) == h


def test_cot_summary_prints_na_not_none_percent():
    res = {"sector_rs": {"summary_zh": "rs"}, "cftc_cot": {"gold": {"percentile_52w": None}, "silver": {"percentile_52w": 85}}}
    assert agent._summarize_tool_result("get_sector_rs_and_cot", res) == "rs | COT Gold=n/a Silver=85%"


def test_research_records_the_answering_llm_node(tmp_path):
    from event_desk.tests.test_quote_nan import _sample_bars, _sample_holdings, _seed_news_event

    cfg = settings.load()
    now = dt.datetime(2026, 12, 8, 15, 0, tzinfo=UTC)
    final = '{"final": {"market_view": "flat", "outcome": "OK", "no_trade_reason": "none", "decisions": []}}'
    with store_mod.DeskStore(tmp_path / "desk.db") as st:
        ev = _seed_news_event(st, now)
        md = MarketDataService(store=st, daily_bars_override={"SOXL": _sample_bars()})
        res = agent.run_research(
            event=ev,
            store=st,
            market_data=md,
            holdings_snapshot=_sample_holdings(),
            cfg=cfg,
            caller=lambda _s, _u: {"text": final, "models": ["m"], "node": "qwen_api", "failover": [("deepseek_api", "AUTH")]},
            clock=lambda: now,
        )
        lat = st.get_research_detail(res["research_id"])["latency"]
    assert lat["llm_nodes"] == ["qwen_api"] and lat["llm_failover"] == ["deepseek_api:AUTH"]


# ------------------------------------------------------------------------------------------------ review fix round (F2-F4)


def test_f2_authorization_error_after_the_caps_leaves_a_record_with_final_qty_zero(tmp_path, monkeypatch):
    from event_desk import authz

    real_issue = authz.issue

    def issue(**kw):
        if kw.get("action") == "BUY":
            raise authz.AuthorizationError("AUTH_TEST", "injected")
        return real_issue(**kw)

    monkeypatch.setattr(authz, "issue", issue)
    out = run(tmp_path / "a.db", [buy(), sell()], snap=make_snap(positions=[("SOXL", 100, 40)]))
    rk, rec = out["risk"]["BUY"], out["records"]["BUY"]
    assert rk["approved"] is False and rk["reasons"] == ["AUTH_TEST: injected"] and out["orders"]["BUY"] is None
    assert rec["final_qty"] == 0 and rec["initial_risk_usd"] == "0.00" and rec["position_risk_usd"] is None
    assert rec["binding_constraint"] == "REQUESTED_SIZE_PCT" and rec["record"]["qty"] == 249  # what the caps computed
    assert rec["record"]["refused_after_caps"] == "AUTH_TEST: injected"
    assert out["placed"] == [("SOXL", "SELL", 100, "desk:res_w2:SOXL:SELL")]


def test_f2_replay_after_the_caps_also_zeroes_the_record(tmp_path):
    db = tmp_path / "a.db"
    with store_mod.DeskStore(db) as st:
        cfg = make_cfg()
        md = MarketDataService(store=st, quote_fetcher=None, daily_bars_override=universe_bars(cfg))
        hook = buy_caps_wiring.build_hook(cfg=cfg, holdings_snapshot=make_snap(), market_data=md, decision=buy(), symbol=CAND, now_utc=NOW)
        res = st.reserve_and_create_order(**_direct_kw("risk_replay", is_replay=True), buy_caps_hook=hook)
        rec = st.get_buy_caps_record(risk_id="risk_replay")
    assert res["approved"] is False and rec["final_qty"] == 0 and rec["record"]["qty"] == 249


def _direct_kw(risk_id: str, **over) -> dict:
    kw = dict(
        risk_row={
            "risk_id": risk_id,
            "research_id": f"res_{risk_id}",
            "event_id": f"ev_{risk_id}",
            "intent_key": f"k_{risk_id}",
            "symbol": CAND,
            "action": "BUY",
            "execution_policy": "INTRADAY_LMT",
            "checked_utc": NOW,
            "reasons": [],
        },
        intent_key=f"k_{risk_id}",
        order_ref=f"desk:{risk_id}:{CAND}:BUY",
        account_masked="DU****567",
        port=4002,
        symbol=CAND,
        action="BUY",
        order_type="LMT",
        tif="DAY",
        sizing_price=PX,
        decision_ref_price=D("40.00"),
        limit_price=PX,
        nlv=D("100000"),
        available_funds=D("50000"),
        held_qty=D(0),
        broker_open_orders=[],
        requested_size_pct=D(10),
        proposed_qty=None,
        max_symbol_pct=25,
        max_total_buy_pct=100,
        now_utc=NOW,
        cancel_after_utc=NOW + dt.timedelta(seconds=90),
        target_session_date=NOW.date().isoformat(),
    )
    kw.update(over)
    return kw


def test_f3_sqlite_error_that_aborted_the_transaction_is_raised_not_swallowed(tmp_path, monkeypatch):
    import sqlite3

    def abort_then_fail(*_a, **_k):
        conn = abort_then_fail.conn
        conn.execute("ROLLBACK")  # what SQLite does on e.g. SQLITE_FULL / IOERR
        raise sqlite3.OperationalError("database or disk is full")

    with store_mod.DeskStore(tmp_path / "a.db") as st:
        cfg = make_cfg()
        md = MarketDataService(store=st, quote_fetcher=None, daily_bars_override=universe_bars(cfg))
        hook = buy_caps_wiring.build_hook(cfg=cfg, holdings_snapshot=make_snap(), market_data=md, decision=buy(), symbol=CAND, now_utc=NOW)
        abort_then_fail.conn = st._conn
        monkeypatch.setattr(buy_caps, "evaluate", abort_then_fail)
        with pytest.raises(sqlite3.OperationalError):
            st.reserve_and_create_order(**_direct_kw("risk_f3"), buy_caps_hook=hook)
        assert not st._conn.in_transaction
        assert st._conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 0
        assert st._conn.execute("SELECT COUNT(*) FROM buy_cap_records").fetchone()[0] == 0
    # an error that leaves the transaction open is still a refusal (R2)
    monkeypatch.setattr(buy_caps, "evaluate", lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("x")))
    with store_mod.DeskStore(tmp_path / "b.db") as st:
        md = MarketDataService(store=st, quote_fetcher=None, daily_bars_override=universe_bars(cfg))
        hook = buy_caps_wiring.build_hook(cfg=cfg, holdings_snapshot=make_snap(), market_data=md, decision=buy(), symbol=CAND, now_utc=NOW)
        res = st.reserve_and_create_order(**_direct_kw("risk_f3b"), buy_caps_hook=hook)
    assert res["approved"] is False and res["risk"]["reasons"][0].startswith("BUY_CAPS_ERROR")


def test_f4_store_buy_without_a_hook_is_refused_and_a_sell_needs_none(tmp_path):
    with store_mod.DeskStore(tmp_path / "a.db") as st:
        res = st.reserve_and_create_order(**_direct_kw("risk_f4"))
        assert res["approved"] is False and res["risk"]["reasons"][0].startswith("BUY_CAPS_HOOK_MISSING")
        assert st._conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 0
        ok = st.reserve_and_create_order(**_direct_kw("risk_f4b"), _test_only_skip_buy_caps=True)
        assert ok["approved"] is True and ok["order"]["quantity"] == 249
        sell_kw = _direct_kw("risk_f4s", action="SELL", symbol="SOXL", order_ref="desk:risk_f4s:SOXL:SELL", held_qty=D(100))
        sell_kw["risk_row"] = {**sell_kw["risk_row"], "symbol": "SOXL", "action": "SELL", "intent_key": "k_risk_f4s"}
        s = st.reserve_and_create_order(**sell_kw)
        assert s["approved"] is True and s["order"]["quantity"] == 100
