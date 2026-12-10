import datetime as dt
from decimal import Decimal
from types import SimpleNamespace

from event_desk import rebalance_flow as rf
from event_desk.settings import Etf

NOW = dt.datetime(2026, 12, 9, 19, 0, tzinfo=dt.timezone.utc)  # 14:00 NY (EST): 120 min to close


def fund(sym, L, aum, r, theme="semis"):
    return {"symbol": sym, "theme": theme, "leverage": L, "aum_usd": aum, "underlying_return": r}


def test_signs_and_multipliers():
    res = rf.estimate_flows([fund("SOXL", 3, 1e9, 0.02), fund("SOXS", -3, 5e8, 0.02)], NOW)
    t = res["themes"]["semis"]
    rows = {r["symbol"]: r for r in t["funds"]}
    assert rows["SOXL"]["multiplier"] == 6 and rows["SOXL"]["flow_usd_m"] == 120.0
    assert rows["SOXS"]["multiplier"] == 12 and rows["SOXS"]["flow_usd_m"] == 120.0
    assert t["total_flow_usd_m"] == 240.0 and t["direction"] == "BUY"
    assert res["estimate"] is True and res["minutes_to_close"] == 120
    assert len(rf.summarize(res)) <= 200


def test_down_day_sells_and_2x():
    res = rf.estimate_flows([fund("ERX", 2, 1e8, -0.03, "oil"), fund("ERY", -2, 1e8, -0.03, "oil")], NOW)
    t = res["themes"]["oil"]
    assert t["direction"] == "SELL" and t["total_flow_usd_m"] == -24.0  # 1e8*(2+6)*-0.03


def test_one_x_is_zero():
    res = rf.estimate_flows([fund("GLD", 1, 5e10, 0.01, "gold")], NOW)
    assert res["themes"]["gold"]["funds"][0]["flow_usd_m"] == 0.0


def test_missing_aum_listed_others_sum():
    res = rf.estimate_flows([fund("SOXL", 3, 1e9, 0.02), fund("SOXS", -3, None, 0.02)], NOW)
    t = res["themes"]["semis"]
    assert t["total_flow_usd_m"] == 120.0 and any("SOXS" in m for m in t["funds_missing"])


def test_after_close_has_no_minutes():
    late = dt.datetime(2026, 12, 9, 22, 0, tzinfo=dt.timezone.utc)
    assert rf.estimate_flows([fund("SOXL", 3, 1e9, 0.01)], late)["minutes_to_close"] is None


def test_dst_minutes():
    summer = dt.datetime(2026, 7, 8, 19, 0, tzinfo=dt.timezone.utc)  # 15:00 EDT
    assert rf.minutes_to_close(summer) == 60


class Fetcher:
    def __init__(self, shares=2e7):
        self.calls = []
        self.shares = shares

    def __call__(self, sym):
        self.calls.append(sym)
        return {"share_class_shares_outstanding": self.shares}


def test_override_beats_fetch_and_cache_reused(tmp_path):
    fe = Fetcher()
    pc = {"SOXL": 50.0, "SOXS": 10.0}
    got = rf.resolve_aum(["SOXL", "SOXS"], pc, NOW, override={"SOXL": 7e8}, fetcher=fe, cache_dir=tmp_path)
    assert got["SOXL"] == {"aum_usd": 7e8, "source": "override", "reason": ""}
    assert got["SOXS"]["aum_usd"] == 2e7 * 10.0 and fe.calls == ["SOXS"]
    again = rf.resolve_aum(["SOXL", "SOXS"], pc, NOW, override={"SOXL": 7e8}, fetcher=fe, cache_dir=tmp_path)
    assert fe.calls == ["SOXS"] and again["SOXS"]["aum_usd"] == 2e8
    assert list(tmp_path.glob("rebalance_aum_2026-12-09.json"))


def test_no_fetcher_means_no_network_and_missing(tmp_path):
    got = rf.resolve_aum(["SOXL"], {"SOXL": 50.0}, NOW, cache_dir=tmp_path)
    assert got["SOXL"]["aum_usd"] is None and got["SOXL"]["reason"]


def test_fetch_budget_and_failure_soft(tmp_path):
    fe = Fetcher()
    syms = ["A1", "A2", "A3"]
    got = rf.resolve_aum(syms, dict.fromkeys(syms, 10.0), NOW, fetcher=fe, cache_dir=tmp_path, max_fetch=2)
    assert fe.calls == ["A1", "A2"] and got["A3"]["aum_usd"] is None

    def boom(_s):
        raise RuntimeError("429")

    got = rf.resolve_aum(["B1", "B2"], {"B1": 1.0, "B2": 1.0}, NOW, fetcher=boom, cache_dir=tmp_path)
    assert got["B1"]["aum_usd"] is None and got["B2"]["aum_usd"] is None


def test_no_shares_field_marks_missing(tmp_path):
    got = rf.resolve_aum(["X"], {"X": 5.0}, NOW, fetcher=lambda s: {"market_cap": 1}, cache_dir=tmp_path)
    assert got["X"]["aum_usd"] is None and "shares" in got["X"]["reason"]


def test_funds_for_theme_and_symbol():
    etfs = [Etf("SOXL", 3, "bull", "semis"), Etf("SOXS", 3, "bear", "semis"), Etf("GLD", 1, "bull", "gold")]
    bars = {
        s: [SimpleNamespace(d=dt.date(2026, 12, 8), c=Decimal("100")), SimpleNamespace(d=dt.date(2026, 12, 9), c=Decimal("1"))]
        for s in ("SOXL", "SOXS", "GLD")
    }
    quotes = {"SOXL": {"mid": 106.0}, "SOXS": {"last": 94.0}, "GLD": None}
    fs = rf.funds_for("semis", etfs, quotes, bars, NOW, {"SOXL": {"aum_usd": 1e9}})
    by = {f["symbol"]: f for f in fs}
    assert abs(by["SOXL"]["underlying_return"] - 0.02) < 1e-9  # +6% / 3
    assert abs(by["SOXS"]["underlying_return"] - 0.02) < 1e-9  # -6% / -3
    assert by["SOXL"]["leverage"] == 3 and by["SOXS"]["leverage"] == -3 and by["SOXS"]["aum_usd"] is None
    assert [f["symbol"] for f in rf.funds_for("gld", etfs, quotes, bars, NOW)] == ["GLD"]
    assert rf.funds_for("gld", etfs, quotes, bars, NOW)[0]["underlying_return"] is None
    assert rf.estimate_flows([], NOW)["available"] is False
