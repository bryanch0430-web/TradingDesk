import datetime as dt
import json
import random
from decimal import Decimal

from event_desk import portfolio_risk as pr
from event_desk.data import Bar
from event_desk.settings import Etf

ETFS = [
    Etf("SOXL", 3, "bull", "semis"),
    Etf("SOXS", 3, "bear", "semis"),
    Etf("TECL", 3, "bull", "tech"),
    Etf("UPRO", 3, "bull", "sp500"),
    Etf("GLD", 1, "bull", "gold"),
    Etf("FAS", 3, "bull", "fin"),
]
CFG = {"llm": {"max_position_pct": 25}, "profitability": {"target_daily_risk_pct": 0.75}, "execution": {"max_drawdown_pct": 30}}
N = 70


def _bars(rets, start=100.0):
    d0 = dt.date(2026, 1, 1)
    px = start
    p0 = Decimal(str(px))
    out = [Bar(d0, p0, p0, p0, p0, Decimal(1))]
    for i, r in enumerate(rets):
        px *= 1 + r
        c = Decimal(str(round(px, 4)))
        out.append(Bar(d0 + dt.timedelta(days=i + 1), c, c, c, c, Decimal(1)))
    return out


def _series(seed, n=N):
    rnd = random.Random(seed)
    return [rnd.gauss(0, 0.02) for _ in range(n)]


def _world():
    base = _series(1)
    rnd = random.Random(9)
    near = [b + rnd.gauss(0, 0.002) for b in base]
    return {
        "SOXL": _bars(base),
        "TECL": _bars(near),
        "UPRO": _bars([b + rnd.gauss(0, 0.002) for b in base]),
        "SOXS": _bars([-b for b in base]),
        "GLD": _bars(_series(77)),
        "FAS": _bars(_series(55)),
    }


def _snap(nav, pos):
    return {"values": {"NetLiquidation": str(nav)}, "positions": [{"symbol": s, "quantity": Decimal(q)} for s, q in pos]}


def _qty(bars, nav, pct):
    return str(int(nav * pct / 100 / float(bars[-1].c)))


def _book(bars, pcts, nav=100000):
    return _snap(nav, [(s, _qty(bars[s], nav, p)) for s, p in pcts.items()])


def test_three_correlated_form_one_cluster():
    bars = _world()
    r = pr.portfolio_risk(_book(bars, {"SOXL": 25, "TECL": 25, "UPRO": 25}), ETFS, bars, [], CFG)
    assert r["available"]
    cl = [c for c in r["clusters"] if len(c["members"]) == 3]
    assert len(cl) == 1 and set(cl[0]["members"]) == {"SOXL", "TECL", "UPRO"}
    assert 74 <= cl[0]["weight_pct"] <= 75.1 and cl[0]["min_corr"] >= 0.8


def test_bear_offsets_bull_and_stress_signs():
    bars = _world()
    r = pr.portfolio_risk(_book(bars, {"SOXL": 20, "SOXS": 10}), ETFS, bars, [], CFG)
    semis = [t for t in r["by_theme"] if t["theme"] == "semis"][0]
    assert abs(semis["net_eff_pct"] - 30.0) < 0.5  # 20*3 - 10*3
    assert abs(semis["gross_weight_pct"] - 30.0) < 0.5
    r2 = pr.portfolio_risk(_book(bars, {"SOXS": 10}), ETFS, bars, [], CFG)
    assert r2["stress"]["-3"] > 0 and r2["stress"]["+3"] < 0
    assert abs(r2["stress"]["-5"] - 10 * 3 * 5 / 100) < 0.1
    assert r2["positions"][0]["eff_pct"] < 0


def test_cap_room_never_negative_and_candidate_fields():
    bars = _world()
    r = pr.portfolio_risk(_book(bars, {"SOXL": 40}), ETFS, bars, ["SOXL", "GLD", "NOPE"], CFG)
    rooms = {c["symbol"]: c for c in r["candidate_room"]}
    assert set(rooms) == {"SOXL", "GLD"}
    assert rooms["SOXL"]["cap_room_pct"] == 0.0 and rooms["SOXL"]["vol_target_max_pct"] == 0.0
    assert rooms["GLD"]["cap_room_pct"] == 25.0
    assert rooms["GLD"]["vol_target_max_pct"] <= 25.0
    assert rooms["GLD"]["max_corr_to_book"]["symbol"] == "SOXL"
    assert rooms["GLD"]["stress_m3_if_added"] != r["stress"]["-3"]


def test_missing_bars_warn_not_raise():
    r = pr.portfolio_risk(_snap(100000, [("SOXL", "10")]), ETFS, {}, ["FAS"], CFG)
    assert r["available"] and r["positions"] == []
    assert any("SOXL" in w for w in r["data_warnings"])
    assert any("FAS" in w for w in r["data_warnings"])
    assert pr.portfolio_risk({}, ETFS, {}, [], CFG)["available"] is False


def test_extreme_return_warning_and_short_history():
    rets = _series(3)
    rets[30] = -0.387
    bars = {"SOXL": _bars(rets), "GLD": _bars(_series(4, 10))}
    r = pr.portfolio_risk(_snap(100000, [("SOXL", "100")]), ETFS, bars, ["GLD"], CFG)
    assert any("SOXL" in w and "extreme" in w for w in r["data_warnings"])
    assert any("GLD" in w and "returns" in w for w in r["data_warnings"])


def test_empty_book_and_drawdown():
    bars = _world()
    r = pr.portfolio_risk(_snap(90000, []), ETFS, bars, ["GLD"], CFG, baseline_nav=100000)
    assert r["positions"] == [] and r["clusters"] == [] and r["stress"]["-3"] == 0
    assert r["drawdown"] == {"dd_pct": 10.0, "room_to_stop_pct": 20.0, "max_drawdown_pct": 30.0}
    assert r["candidate_room"][0]["max_corr_to_book"] is None
    assert len(json.dumps(r)) < 1500
    assert "drawdown" not in pr.portfolio_risk(_snap(90000, []), ETFS, bars, [], CFG)


def test_spearman_robust_to_outlier():
    rnd = random.Random(5)
    a = {dt.date(2026, 1, 1) + dt.timedelta(days=i): rnd.gauss(0, 0.02) for i in range(60)}
    b = {d: -v for d, v in a.items()}  # perfectly anti-correlated
    d0 = dt.date(2026, 1, 10)
    a[d0], b[d0] = 0.9, 0.9  # one huge shared outlier day
    assert pr.spearman(a, b) < -0.9
    xs = [a[d] for d in sorted(a)]
    ys = [b[d] for d in sorted(a)]
    assert pr._pearson(xs, ys) > -0.5  # Pearson is dragged by the outlier, Spearman is not


def test_load_baseline_and_summarize(tmp_path):
    p = tmp_path / "b.json"
    assert pr.load_baseline_nav(p) is None
    p.write_text(json.dumps({"net_liquidation": "123456.5"}), encoding="utf-8")
    assert pr.load_baseline_nav(p) == 123456.5
    p.write_text("garbage", encoding="utf-8")
    assert pr.load_baseline_nav(p) is None
    bars = _world()
    r = pr.portfolio_risk(_book(bars, {"SOXL": 25, "TECL": 25}), ETFS, bars, [], CFG, baseline_nav=100000)
    s = pr.summarize(r)
    assert len(s) <= 200 and "cluster=" in s
    assert "unavailable" in pr.summarize({"available": False, "reason": "x"})
