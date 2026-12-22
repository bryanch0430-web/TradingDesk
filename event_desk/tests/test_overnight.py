"""Overnight lean (event_desk/overnight.py): a research fact for the AI's time-exit review, never an order or a rule."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest

from event_desk import agent, exits, overnight, settings
from event_desk import store as store_mod
from event_desk.data import Bar
from event_desk.market_data import MarketDataService

UTC = dt.timezone.utc
EOD = dt.datetime(2026, 12, 21, 20, 35, tzinfo=UTC)  # Monday 15:35 New York
MIDNIGHT = dt.datetime(2026, 12, 22, 5, 1, tzinfo=UTC)  # 00:01 New York, before the open
NEXT_RTH = dt.datetime(2026, 12, 22, 16, 0, tzinfo=UTC)
CFG = settings.load()
LEVELS = {"mark_price": "100.00", "stop_level": "94.00", "trailing_stop_level": None, "take_profit_level": "112.00"}


def bars(daily_pct: float, n: int = 260, last: dt.date = dt.date(2026, 12, 18)) -> list[Bar]:
    days, d = [], last
    while len(days) < n:
        if d.weekday() < 5:
            days.append(d)
        d -= dt.timedelta(days=1)
    out, px = [], 100.0
    for day in reversed(days):
        px *= 1 + daily_pct / 100
        c = Decimal(str(round(px, 6)))
        out.append(Bar(day, c, c, c, c, Decimal(1000)))
    return out


UP, DOWN = bars(0.3), bars(-0.3)


def lean(symbol="UPRO", reason="EOD_EXIT", now=EOD, fund_bars=UP, position=None, payload=None, cfg=CFG):
    asked = []

    def load(sym):
        asked.append(sym)
        return fund_bars

    note = overnight.lean_for(
        symbol=symbol,
        payload={"symbol": symbol, "reason_code": reason, **(payload or {})},
        position={**LEVELS, **(position or {})},
        cfg=cfg,
        now_utc=now,
        load_bars=load,
    )
    return note, asked


# ---- trend ----------------------------------------------------------------------------------------------------------


def test_trend_is_the_unlevered_index_against_its_200_day_mean():
    assert overnight.index_trend(UP, 3) == "UP"
    assert overnight.index_trend(DOWN, 3) == "DOWN"


def test_trend_removes_leverage_decay():
    # the index ends 2% above where it chopped, while the 3x fund itself ends far below its own 200-day mean
    seq = [4.0, -4.0 / 1.04] * 130  # index moves: flat after every pair
    px, idx, out = 100.0, 1.0, []
    for b, r in zip(bars(0.0), seq, strict=True):
        px *= 1 + 3 * r / 100
        idx *= 1 + r / 100
        out.append(Bar(b.d, *[Decimal(str(px))] * 4, Decimal(1)))
    last = Decimal(str(px * 1.09))  # index +3%
    out.append(Bar(dt.date(2026, 12, 21), last, last, last, last, Decimal(1)))
    closes = [float(b.c) for b in out[-200:]]
    assert closes[-1] < sum(closes) / 200
    assert overnight.index_trend(out, 3) == "UP"


@pytest.mark.parametrize("b", [[], UP[-199:], [*UP[:-1], Bar(UP[-1].d, *[Decimal(0)] * 4, Decimal(0))]])
def test_trend_is_unknown_without_200_good_bars(b):
    assert overnight.index_trend(b, 3) is None


# ---- lean -----------------------------------------------------------------------------------------------------------


def test_bull_fund_in_an_uptrend_leans_to_hold_to_the_next_open():
    note, _ = lean()
    assert note["lean"] == "HOLD_TO_NEXT_OPEN" and note["index_trend"] == "UP" and note["trend_asof"] == "2026-12-18"


def test_the_morning_after_leans_to_sell_at_the_open():
    note, _ = lean(reason="TIME_STOP", now=MIDNIGHT)
    assert note["lean"] == "SELL_AT_OPEN"


def test_inverse_fund_leans_to_sell_before_the_close_and_uses_its_bull_partner_trend():
    note, asked = lean(symbol="SPXU")
    assert note["lean"] == "SELL_BEFORE_CLOSE" and note["index_trend"] == "UP" and asked == ["UPRO"]


@pytest.mark.parametrize(
    "kw",
    [
        {"fund_bars": DOWN},  # no reliable effect below the 200-day mean
        {"symbol": "SPXU", "fund_bars": DOWN},
        {"fund_bars": UP[-150:]},  # trend unknown
        {"fund_bars": bars(0.3, last=dt.date(2026, 12, 8))},  # stale bars
        {"symbol": "UGL"},  # not tested for gold, silver and Treasury funds
        {"symbol": "TMF"},
        {"symbol": "ZZZZ"},
        {"reason": "STOP_LOSS"},
        {"reason": "TRAILING_STOP"},
        {"reason": "TAKE_PROFIT"},
        {"payload": {"reason_codes": ["EOD_EXIT", "STOP_LOSS"]}},
        {"payload": {"sell_review_retry": True}},
        {"reason": "TIME_STOP", "now": NEXT_RTH},  # the overnight return is already over
        {"now": MIDNIGHT},  # an EOD_EXIT handled late is no longer a before-the-close decision
        {"position": {"mark_price": "94.00"}},  # the stop is true at the same moment
        {"position": {"trailing_stop_level": "100.00"}},
        {"position": {"mark_price": "112.00"}},
        {"position": {"mark_price": None}},  # cannot tell whether a stop is true
        {"position": {"mark_price": "abc"}},
    ],
)
def test_no_lean(kw):
    assert lean(**kw)[0] is None


def test_an_active_stop_never_softens_an_inverse_fund_exit():
    assert lean(symbol="SPXU", position={"mark_price": "90"})[0] is None  # the ordinary stop rule decides


def test_switch_off_in_the_config():
    cfg = {**CFG, "profitability": {**CFG["profitability"], "overnight_lean": False}}
    assert lean(cfg=cfg)[0] is None
    assert CFG["profitability"]["overnight_lean"] is True


# ---- what the AI receives -------------------------------------------------------------------------------------------


def preload(tmp_path, monkeypatch, *, event_type="POSITION_EXIT", symbols=("UPRO",), plan=None):
    monkeypatch.setattr(exits, "position_plan", plan or (lambda **kw: {"symbol": kw["symbol"], **LEVELS}))
    with store_mod.DeskStore(tmp_path / "o.db") as store:
        md = MarketDataService(store=store, daily_bars_override={e.symbol: UP for e in CFG["etfs"]})
        pre = agent._build_preloaded_context(
            event={
                "event_id": "ev_o",
                "event_type": event_type,
                "symbols": list(symbols),
                "received_utc": EOD.isoformat(),
                "payload": {"symbol": symbols[0], "reason_code": "EOD_EXIT"},
            },
            as_of_utc=EOD,
            holdings_for_model={
                "source": "ibkr_paper",
                "values": {"NetLiquidation": "100000"},
                "positions": [{"symbol": s, "quantity": "5", "avg_cost": "99"} for s in ("UPRO", "TNA")],
            },
            market_data=md,
            store=store,
            cfg=CFG,
            is_replay=False,
        )
    return {p["symbol"]: p for p in pre["holdings"]["positions"]}


def test_the_reviewed_position_carries_the_lean_and_other_positions_do_not(tmp_path, monkeypatch):
    pos = preload(tmp_path, monkeypatch)
    assert pos["UPRO"]["overnight_lean"]["lean"] == "HOLD_TO_NEXT_OPEN"
    assert "overnight_lean" not in pos["TNA"]


def test_no_lean_outside_an_exit_review(tmp_path, monkeypatch):
    assert "overnight_lean" not in preload(tmp_path, monkeypatch, event_type="NEWS")["UPRO"]


def test_a_failure_in_the_lean_never_stops_the_exit_review(tmp_path, monkeypatch):
    def boom(**kw):
        raise RuntimeError("x")

    monkeypatch.setattr(overnight, "lean_for", boom)
    pos = preload(tmp_path, monkeypatch)
    assert pos["UPRO"]["stop_level"] == "94.00" and "overnight_lean" not in pos["UPRO"]


def test_after_a_hold_the_exit_monitor_asks_again_before_the_next_open(tmp_path, monkeypatch):
    """The real monitor: Friday's EOD_EXIT, a HOLD without a new plan, then TIME_STOP on Monday before the open."""
    friday = dt.datetime(2026, 12, 11, 20, 35, tzinfo=UTC)
    monday = dt.datetime(2026, 12, 14, 5, 1, tzinfo=UTC)
    entry = {
        "order_ref": "desk:r1:UPRO:BUY",
        "research_id": "r1",
        "entry_utc": "2026-12-11T15:41:06+00:00",
        "entry_price": "110.94",
        "stop_pct": 5.0,
        "holding_days": 1,
        "playbook": "NEWS_MOMENTUM",
    }
    monkeypatch.setattr(exits, "_latest_entry_for_symbol", lambda store, sym: dict(entry))
    trend = bars(0.3, last=dt.date(2026, 12, 11))
    flat = [*trend[:-1], Bar(trend[-1].d, *[Decimal("111")] * 4, Decimal(1))]
    leans = []
    with store_mod.DeskStore(tmp_path / "m.db") as store:
        md = MarketDataService(store=store, daily_bars_override={"UPRO": flat})
        for now in (friday, dt.datetime(2026, 12, 12, 15, 0, tzinfo=UTC), monday):
            snap = {
                "taken_utc": (now - dt.timedelta(seconds=5)).isoformat(),
                "connection_status": "CONNECTED",
                "positions": [{"symbol": "UPRO", "quantity": "34", "avg_cost": "110.94"}],
                "open_orders": [],
            }
            for ev in exits.check_position_exits(holdings_snapshot=snap, store=store, market_data=md, cfg=CFG, now_utc=now):
                payload = store.get_event(ev["event_id"])["payload"]
                note = overnight.lean_for(
                    symbol="UPRO", payload=payload, position=LEVELS, cfg=CFG, now_utc=now, load_bars=lambda s: trend
                )
                leans.append((ev["reason_code"], note["lean"]))
    assert leans == [("EOD_EXIT", "HOLD_TO_NEXT_OPEN"), ("TIME_STOP", "SELL_AT_OPEN")]


def test_prompt_explains_every_lean_and_its_limits():
    p = agent.event_system_prompt(25, 8, "PAPER_SUBMIT", 90)
    assert "OVERNIGHT LEAN" in p and "overnight_lean" in p
    for value in overnight.LEANS:
        assert value in p
    assert "Leave new_holding_days null" in p  # else TIME_STOP would come a day after the open it should sell at
    assert "not a reason to BUY" in p
    assert "Stops do not protect overnight" in p
    assert 'it replaces the "losing or stalled is a SELL" rule and the "5m below VWAP while 1H turns BEAR" rule' in " ".join(p.split())
    assert "high-impact release before the next open" in p
    assert "For a price exit (STOP_LOSS, TRAILING_STOP, TAKE_PROFIT) SELL the position unless" in p  # unchanged
