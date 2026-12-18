"""Phase 4 item 5: a BUY needs a LIVE-tagged quote; SELL is unchanged against the baseline ref (default `main`).

Chain under test: fake IB ticker -> PaperExecutor.fetch_quote -> MarketDataService -> risk.evaluate_and_reserve ->
PaperExecutor.submit_order into a mock IB. Offline only: mock IB, temporary SQLite, no network, no ports.

This file doubles as the differential scenario runner: `python test_phase4_buy_freshness.py <out.json> [full]` with
PYTHONPATH pointing at a tree writes that tree's outcomes; the differential test runs it against a `git archive` of
the baseline ref (`main`, or env DESK_DIFF_BASELINE) and against this tree, then compares every SELL outcome.
"""

from __future__ import annotations

import datetime as dt
import itertools
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import pytest

from event_desk import alpaca, ibkr, llm, risk, settings
from event_desk import store as store_mod
from event_desk.data import Bar
from event_desk.market_data import MarketDataService, Quote

try:
    from event_desk import data_freshness
except ImportError:  # runner mode on a baseline tree that predates phase 4 (e.g. `main`); the tests need it
    data_freshness = None

D = Decimal
UTC = dt.timezone.utc
SELL_SYM = "SOXL"
BASELINE_REF = os.environ.get("DESK_DIFF_BASELINE") or "main"
TREE = Path(__file__).resolve().parents[2]

TIMES = {
    "RTH": dt.datetime(2026, 12, 7, 15, 0, tzinfo=UTC),  # Mon 10:00 ET
    "POST": dt.datetime(2026, 12, 7, 22, 0, tzinfo=UTC),  # Mon 17:00 ET
    "PRE": dt.datetime(2026, 12, 8, 12, 0, tzinfo=UTC),  # Tue 07:00 ET
    "WEEKEND": dt.datetime(2026, 12, 5, 15, 0, tzinfo=UTC),  # Sat
}
_MISSING = "<missing>"
QUOTES = {
    "mdt1": {"mdt": 1},
    "mdt2": {"mdt": 2},
    "mdt3": {"mdt": 3},
    "mdt4": {"mdt": 4},
    "mdt_missing": {"mdt": _MISSING},
    "mdt_none": {"mdt": None},
    "mdt_garbage": {"mdt": "1"},
    "unavailable_mdt1": {"mdt": 1, "bid": None},
    "primary_error_fallback_untagged": {"primary_error": True, "fallback": "ok"},
    "primary_unavailable_fallback_untagged": {"mdt": 1, "bid": None, "fallback": "ok"},
    "primary_error_fallback_alpaca": {"primary_error": True, "fallback": "alpaca"},
    "primary_unavailable_fallback_alpaca": {"mdt": 1, "bid": None, "fallback": "alpaca"},
}
_NAN_NAV = {"etfNavLast": math.nan, "etfNavBid": math.nan, "etfNavAsk": math.nan, "etfNavClose": math.nan, "etfNavPriorClose": math.nan}


class _Clock:
    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now


class _MockIB:
    def __init__(self, ticker_kw: dict):
        self.ticker_kw = ticker_kw
        self.placed: list = []
        self._handlers: list = []

    @property
    def errorEvent(self):
        handlers = self._handlers

        class _Hook:
            def __iadd__(self, fn):
                handlers.append(fn)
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
        return SimpleNamespace(**self.ticker_kw)

    def cancelMktData(self, *_a, **_k):
        return None

    def placeOrder(self, contract, order):
        self.placed.append((contract.symbol, order))
        order.orderId = 901 if order.action == "SELL" else 902  # per side: independent of how many orders were placed
        return SimpleNamespace(order=order, orderStatus=SimpleNamespace(status="Submitted"), log=[], fills=[])

    def sleep(self, _s):
        return None

    def disconnect(self):
        return None


def _bars(n=45, px="40.00"):
    out, d = [], dt.date(2026, 10, 1)
    while len(out) < n:
        if d.weekday() < 5:
            p = D(px)
            out.append(Bar(d, p, p + D("0.50"), p - D("0.50"), p, D("200000")))
        d += dt.timedelta(days=1)
    return out


def _cfg(ext: bool):
    cfg = settings.load()
    cfg["execution"]["mode"] = "paper_submit"
    cfg["execution"]["paper_account"] = "DU1234567"
    cfg["execution"]["extended_hours_enabled"] = ext
    cfg["llm"]["require_tool_before_trade"] = False
    cfg["llm"]["risk_review"] = {"enabled": False}
    try:  # script mode has no conftest: add the shared loose BUY caps sections (absent on a baseline tree such as main)
        from event_desk.tests.phase4_fixture import add_loose_buy_caps
    except ImportError:
        return cfg
    return add_loose_buy_caps(cfg)


def _snap(now):
    return {
        "source": "ibkr_paper",
        "account": "DU****567",
        "account_exact": "DU1234567",
        "port": 4002,
        "taken_utc": now.isoformat(timespec="seconds"),
        "connection_status": "CONNECTED",
        "readonly_only": False,
        "values": {"NetLiquidation": "100000", "AvailableFunds": "50000", "TotalCashValue": "50000"},
        "currency_info": {"base_currency": "USD", "fx_base_per_usd": "1", "native_values": {}},
        "positions": [{"symbol": SELL_SYM, "sec_type": "STK", "quantity": "100", "avg_cost": "40"}],
        "open_orders": [],
        "fx_rates": {},
    }


_ID = re.compile(r"\b([a-z]+)_(?:[0-9a-f]{12}|[0-9a-f]{32})\b")
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def _norm(obj):
    s = json.dumps(obj, default=str, sort_keys=True, ensure_ascii=False)
    return json.loads(_UUID.sub("<UUID>", _ID.sub(r"\1_<ID>", s)))


class _Resp:
    def __init__(self, body: dict):
        self._b = json.dumps(body).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self, _n=-1):
        return self._b


def _alpaca_quote(sym: str, ts: dt.datetime, bp=39.98, ap=40.00) -> Quote:
    """The real alpaca.fetch_quote on a canned IEX snapshot (no network)."""
    body = {"latestQuote": {"bp": bp, "ap": ap, "t": ts.isoformat()}, "latestTrade": {"p": 39.99, "t": ts.isoformat()}}
    return alpaca.fetch_quote(sym, key_id="k", secret_key="s", opener=lambda req, timeout=8: _Resp(body))


def _buy_sym(cfg) -> str:
    return next(e.symbol for e in cfg["etfs"] if e.symbol != SELL_SYM)


def run_one(tmp: Path, tname: str, ext: bool, trigger: str, qname: str, with_buy: bool) -> dict:
    """One scenario: optional BUY (first) plus a SELL of the held position in the same decision batch."""
    now = TIMES[tname]
    clock = _Clock(now)
    cfg = _cfg(ext)
    qv = QUOTES[qname]
    tk = {"bid": 39.98, "ask": 40.00, "last": 39.99, "bidSize": 100, "askSize": 100}
    if "bid" in qv:
        tk["bid"] = qv["bid"]
    if qv.get("mdt", _MISSING) != _MISSING:
        tk["marketDataType"] = qv["mdt"]
    ib = _MockIB(tk)
    ex = ibkr.PaperExecutor(
        port=4002,
        expected_account="DU1234567",
        ib_factory=lambda: ib,
        clock=clock,
        kill_switch_path=tmp / "STOP_ORDERS",
        baseline_path=tmp / "baseline.json",
        cfg=cfg,
        lease_checker=lambda _now: None,
        wait_seconds=0,
    )

    def _boom(_s):
        raise RuntimeError("primary down")

    fb = None
    if qv.get("fallback") == "ok":
        fb = lambda s: Quote(s, D("39.98"), D("40.00"), D("39.99"), clock(), "synthetic_feed", False, True)  # noqa: E731
    elif qv.get("fallback") == "alpaca":
        fb = lambda s: _alpaca_quote(s, clock() - dt.timedelta(seconds=2))  # noqa: E731
    proposals = []
    if with_buy:
        proposals.append({"symbol": _buy_sym(cfg), "action": "BUY", "size_pct": 5, "holding_days": 5, "stop_pct": 5})
    proposals.append({"symbol": SELL_SYM, "action": "SELL", "size_pct": 100, "holding_days": 1, "stop_pct": 5})
    out: dict = {}
    with store_mod.DeskStore(tmp / "desk.db") as st:
        md = MarketDataService(
            store=st,
            quote_fetcher=_boom if qv.get("primary_error") else ex.fetch_quote,
            fallback_quote_fetcher=fb,
            daily_bars_override={e.symbol: _bars() for e in cfg["etfs"]},
        )
        snap = _snap(now)
        st.save_holdings_snapshot(snap)
        try:
            res = risk.evaluate_and_reserve(
                research_run={
                    "research_id": "res_diff",
                    "status": "OK",
                    "started_utc": now.isoformat(timespec="seconds"),
                    "completed_utc": now.isoformat(timespec="seconds"),
                },
                event={"event_id": "ev_diff", "event_type": trigger, "source": "cnbc_top", "payload": {}},
                proposals=proposals,
                holdings_snapshot=snap,
                market_data=md,
                store=st,
                cfg=cfg,
                now_utc=now,
                kill_switch_path=tmp / "STOP_ORDERS",
                baseline_path=tmp / "baseline.json",
            )
        except Exception as exc:  # noqa: BLE001 - recorded and compared
            return _norm({"exception": f"{type(exc).__name__}: {exc}"})
        rows: dict = {}
        keys = (
            "symbol",
            "action",
            "execution_policy",
            "approved",
            "decision_status",
            "reasons",
            "planned_qty",
            "ref_price",
            "limit_price",
            "reserved_notional",
            "reserved_sell_qty",
            "expires_utc",
            "account_snapshot",
        )
        for rk in res["risk_checks"]:
            row = {k: rk.get(k) for k in keys}
            qs = rk.get("quote_snapshot")
            row["quote_snapshot"] = {k: v for k, v in qs.items() if k != "freshness"} if isinstance(qs, dict) else qs
            row["freshness"] = qs.get("freshness") if isinstance(qs, dict) else None
            rows.setdefault(rk.get("action"), []).append(row)
        out["risk"] = rows
        out["orders"] = {o["action"]: o for o in res["orders"]}
        ikeys = ("order_ref", "symbol", "action", "quantity", "order_type", "tif", "limit_price", "quote_id", "position_epoch", "expires_utc")
        out["intents"] = {it.action: {k: str(getattr(it, k, None)) for k in ikeys} for it in res["intents"]}
        sub = {}
        for it in res["intents"]:  # submit in risk order (BUY first when present)
            try:
                sub[it.action] = {"result": ex.submit_order(it, st), "row": st.get_order(it.order_ref)}
            except Exception as exc:  # noqa: BLE001
                sub[it.action] = {"exception": f"{type(exc).__name__}: {exc}"}
        out["submit"] = sub
        out["placed"] = [
            {
                "symbol": s,
                "action": o.action,
                "qty": str(o.totalQuantity),
                "type": o.orderType,
                "tif": o.tif,
                "lmt": str(getattr(o, "lmtPrice", None)),
                "ref": o.orderRef,
                "outsideRth": getattr(o, "outsideRth", None),
            }
            for s, o in ib.placed
        ]
    return _norm(out)


def grid(full: bool):
    times = list(TIMES) if full else ["RTH", "POST"]
    exts = (False, True)
    return list(itertools.product(times, exts, ("NEWS", "POSITION_EXIT"), list(QUOTES), (False, True)))


def run_grid(full: bool) -> dict:
    out = {}
    for tname, ext, trigger, qname, with_buy in grid(full):
        with tempfile.TemporaryDirectory() as td:
            out[f"{tname}|ext={ext}|{trigger}|{qname}|buy={with_buy}"] = run_one(Path(td), tname, ext, trigger, qname, with_buy)
    return out


def sell_view(r: dict) -> dict:
    if "exception" in r:
        return {"exception": r["exception"]}
    risk_rows = [{k: v for k, v in x.items() if k != "freshness"} for x in r["risk"].get("SELL", [])]
    return {
        "risk": risk_rows,
        "order": r["orders"].get("SELL"),
        "intent": r["intents"].get("SELL"),
        "submit": r["submit"].get("SELL"),
        "placed": [p for p in r["placed"] if p["action"] == "SELL"],
    }


# --------------------------------------------------------------------------------------------- (a) IB type -> BUY gate


def _buy_rth(tmp_path, ticker_extra: dict, *, tname="RTH", ext=False):
    now = TIMES[tname]
    clock = _Clock(now)
    cfg = _cfg(ext)
    ib = _MockIB({"bid": 39.98, "ask": 40.00, "last": 39.99, **ticker_extra})
    ex = ibkr.PaperExecutor(
        port=4002,
        expected_account="DU1234567",
        ib_factory=lambda: ib,
        clock=clock,
        kill_switch_path=tmp_path / "STOP_ORDERS",
        baseline_path=tmp_path / "baseline.json",
        cfg=cfg,
        lease_checker=lambda _now: None,
        wait_seconds=0,
    )
    with store_mod.DeskStore(tmp_path / "a.db") as st:
        md = MarketDataService(store=st, quote_fetcher=ex.fetch_quote, daily_bars_override={e.symbol: _bars() for e in cfg["etfs"]})
        snap = _snap(now)
        st.save_holdings_snapshot(snap)
        res = risk.evaluate_and_reserve(
            research_run={"research_id": "res_a", "status": "OK", "started_utc": now.isoformat(timespec="seconds")},
            event={"event_id": "ev_a", "event_type": "NEWS", "source": "cnbc_top", "payload": {}},
            proposals=[{"symbol": _buy_sym(cfg), "action": "BUY", "size_pct": 5, "holding_days": 5, "stop_pct": 5}],
            holdings_snapshot=snap,
            market_data=md,
            store=st,
            cfg=cfg,
            now_utc=now,
            kill_switch_path=tmp_path / "STOP_ORDERS",
            baseline_path=tmp_path / "baseline.json",
        )
        rk = res["risk_checks"][0]
        orders = st.get_order(f"desk:res_a:{_buy_sym(cfg)}:BUY")
    return rk, res, orders


def test_ib_type_1_buy_allowed_as_before(tmp_path):
    rk, res, row = _buy_rth(tmp_path, {"marketDataType": 1})
    assert rk["approved"] is True and len(res["intents"]) == 1
    assert row is not None and row["status"] == "PENDING_SEND"
    assert rk["quote_snapshot"]["freshness"] == "LIVE"


@pytest.mark.parametrize(
    "extra, fresh",
    [
        ({"marketDataType": 2}, "FROZEN"),
        ({}, "UNKNOWN"),  # attribute missing
        ({"marketDataType": None}, "UNKNOWN"),
        ({"marketDataType": "1"}, "UNKNOWN"),
        ({"marketDataType": 1.0}, "UNKNOWN"),
        ({"marketDataType": True}, "UNKNOWN"),
        ({"marketDataType": 0}, "UNKNOWN"),
        ({"marketDataType": 5}, "UNKNOWN"),
    ],
)
@pytest.mark.parametrize("tname, ext", [("RTH", False), ("POST", True)])  # INTRADAY_LMT and EXTENDED_LMT
def test_non_live_ib_type_refuses_the_buy_with_quote_not_live_and_reserves_nothing(tmp_path, extra, fresh, tname, ext):
    rk, res, row = _buy_rth(tmp_path, extra, tname=tname, ext=ext)
    assert rk["approved"] is False and rk["decision_status"] == "REJECTED"
    assert rk["reasons"] == [f"QUOTE_NOT_LIVE: BUY 需要 LIVE 即時報價，ibkr_paper 報價為 {fresh}，拒絕（不以延遲/凍結報價代替）"]
    assert rk["execution_policy"] == ("INTRADAY_LMT" if tname == "RTH" else "EXTENDED_LMT")
    assert rk["reserved_notional"] == "0" and rk["planned_qty"] == 0
    assert res["intents"] == [] and res["orders"] == [] and row is None
    assert rk["quote_snapshot"]["freshness"] == fresh


@pytest.mark.parametrize("mdt", [3, 4])
def test_delayed_ib_type_is_still_refused_by_the_existing_delayed_check(tmp_path, mdt):
    """Types 3/4 already set is_delayed (unchanged); that earlier check fires first, so its reason is kept."""
    rk, res, row = _buy_rth(tmp_path, {"marketDataType": mdt})
    assert rk["approved"] is False and rk["decision_status"] == "REJECTED"
    assert rk["reasons"] == ["僅有延遲報價，不允許用於盤中自動送單"]
    assert rk["quote_snapshot"]["freshness"] == "DELAYED"
    assert res["intents"] == [] and row is None


@pytest.mark.parametrize(
    "extra, avail, delayed, fresh",
    [
        ({"marketDataType": 1}, True, False, "LIVE"),
        ({"marketDataType": 2}, True, False, "FROZEN"),  # HEAD: type 2 is not delayed; unchanged
        ({"marketDataType": 3}, False, True, "DELAYED"),
        ({"marketDataType": 4}, False, True, "DELAYED"),
        ({}, True, False, "UNKNOWN"),  # HEAD reads a missing type as 1; is_delayed/available unchanged
        ({"marketDataType": None}, True, False, "UNKNOWN"),
    ],
)
def test_fetch_quote_keeps_is_delayed_and_available_and_adds_freshness(extra, avail, delayed, fresh):
    ib = _MockIB({"bid": 39.98, "ask": 40.00, "last": 39.99, **extra})
    ex = ibkr.PaperExecutor(port=4002, expected_account="DU1234567", ib_factory=lambda: ib, clock=lambda: TIMES["RTH"], wait_seconds=0)
    q = ex.fetch_quote("SOXL")
    assert (q.available, q.is_delayed, q.freshness.value) == (avail, delayed, fresh)
    assert q.to_dict()["freshness"] == fresh


@pytest.mark.parametrize(
    "extra, delayed, fresh", [({"marketDataType": 2}, False, "FROZEN"), ({}, False, "UNKNOWN"), ({"marketDataType": 3}, True, "DELAYED")]
)
def test_etf_nav_dict_gains_freshness_and_keeps_is_delayed(extra, delayed, fresh):
    ib = _MockIB({"bid": 25.10, "ask": 25.12, **{**_NAN_NAV, "etfNavLast": 25.0}, **extra})
    ex = ibkr.PaperExecutor(port=4002, expected_account="DU1234567", ib_factory=lambda: ib, clock=lambda: TIMES["RTH"], wait_seconds=0)
    out = ex.fetch_etf_nav("SOXL", wait_seconds=0)
    assert out["is_delayed"] is delayed and out["freshness"] == fresh


# ---------------------------------------------------------------------------------- (b) untagged / fallback producers


def test_quote_default_and_odd_values_are_unknown():
    t = TIMES["RTH"]
    assert Quote("SOXL", D("1"), D("1.01"), None, t, "x", False, True).freshness is data_freshness.Freshness.UNKNOWN
    assert Quote("SOXL", D("1"), D("1.01"), None, t, "x", False, True, freshness="LIVE").freshness is data_freshness.Freshness.UNKNOWN
    assert Quote("SOXL", D("1"), D("1.01"), None, t, "x", False, True, freshness=None).to_dict()["freshness"] == "UNKNOWN"
    live = Quote("SOXL", D("1"), D("1.01"), None, t, "x", False, True, freshness=data_freshness.Freshness.LIVE)
    assert live.to_dict()["freshness"] == "LIVE" and json.loads(json.dumps(live.to_dict()))["freshness"] == "LIVE"


@pytest.mark.parametrize("qname", ["primary_error_fallback_untagged", "primary_unavailable_fallback_untagged"])
def test_untagged_fallback_quote_refuses_the_buy_and_the_sell_is_unchanged(tmp_path, qname):
    r = run_one(tmp_path, "RTH", False, "NEWS", qname, True)
    buy = r["risk"]["BUY"][0]
    assert buy["approved"] is False and buy["reasons"][0].startswith("QUOTE_NOT_LIVE:") and "synthetic_feed" in buy["reasons"][0]
    assert "UNKNOWN" in buy["reasons"][0] and buy["reserved_notional"] == "0"
    assert not any(p["action"] == "BUY" for p in r["placed"])
    sell = r["risk"]["SELL"][0]
    assert sell["approved"] is True and [p["action"] for p in r["placed"]] == ["SELL"]


# --------------------------------------------------------------------------------- (d) mixed batch: BUY refused + SELL


@pytest.mark.parametrize("qname", ["mdt2", "mdt_missing", "mdt_none", "mdt_garbage"])
@pytest.mark.parametrize("tname, ext, trigger", [("RTH", False, "NEWS"), ("RTH", False, "POSITION_EXIT"), ("POST", True, "NEWS")])
def test_mixed_batch_buy_refused_for_freshness_sell_reserved_and_sent_as_with_a_live_quote(tmp_path, qname, tname, ext, trigger):
    (tmp_path / "x").mkdir()
    (tmp_path / "y").mkdir()
    mixed = run_one(tmp_path / "x", tname, ext, trigger, qname, True)
    alone = run_one(tmp_path / "y", tname, ext, trigger, qname, False)
    buy = mixed["risk"]["BUY"][0]
    assert buy["approved"] is False and buy["reasons"][0].startswith("QUOTE_NOT_LIVE:") and buy["reserved_notional"] == "0"
    sell = mixed["risk"]["SELL"][0]
    assert sell["approved"] is True and sell["reserved_sell_qty"] == 100
    assert sell_view(mixed) == sell_view(alone)
    placed = mixed["placed"]
    assert len(placed) == 1 and placed[0]["action"] == "SELL" and placed[0]["qty"] == "100"
    assert (placed[0]["type"], placed[0]["tif"]) == ("LMT", "DAY") and placed[0]["ref"] == "desk:res_diff:SOXL:SELL"
    assert mixed["submit"]["SELL"]["row"]["status"] not in ("PENDING_SEND", "BLOCKED", "REJECTED")


# ------------------------------------------------------------------------- (c) differential against the baseline ref


def _clean_env(pythonpath: Path) -> dict:
    env = {k: v for k, v in os.environ.items() if not k.endswith("_API_KEY") and k != "DESK_PAPER_ACCOUNT"}
    env["PYTHONPATH"] = str(pythonpath)
    return env


def test_sell_outcomes_identical_to_baseline_ref_for_the_scenario_grid(tmp_path):
    """Baseline = `main` (override: env DESK_DIFF_BASELINE). The ONLY difference ignored is the additive
    `quote_snapshot["freshness"]` key (stripped in run_one, kept separately as row["freshness"] and dropped by sell_view);
    every other SELL field (risk row, order, intent, submit result, placed order) must be identical."""
    git = shutil.which("git")
    if git is None:
        pytest.skip("git not available")
    rev = subprocess.run([git, "-C", str(TREE), "rev-parse", "--verify", "--quiet", f"{BASELINE_REF}^{{commit}}"],
                         capture_output=True, text=True)
    if rev.returncode != 0 or not rev.stdout.strip():
        pytest.skip(f"baseline ref {BASELINE_REF!r} not resolvable in this clone")
    base_sha = rev.stdout.strip()
    arch = subprocess.run([git, "-C", str(TREE), "archive", "--format=tar", base_sha, "event_desk"], capture_output=True)
    if arch.returncode != 0:
        pytest.skip(f"git archive of {base_sha} failed")
    head_root = tmp_path / "head"
    head_root.mkdir()
    with tarfile.open(fileobj=BytesIO(arch.stdout)) as tf:
        tf.extractall(head_root, filter="data")
    outs = {}
    for name, root in (("head", head_root), ("new", TREE)):
        out_json = tmp_path / f"{name}.json"
        cwd = tmp_path / f"cwd_{name}"
        cwd.mkdir()
        # run this very file as a script: PYTHONPATH picks the tree, cwd has no event_desk package
        proc = subprocess.run(
            [sys.executable, str(Path(__file__).resolve()), str(out_json)],
            cwd=cwd,
            env=_clean_env(root),
            capture_output=True,
            text=True,
            timeout=600,
        )
        assert proc.returncode == 0, proc.stderr[-2000:]
        data = json.loads(out_json.read_text(encoding="utf-8"))
        assert Path(data["event_desk_file"]).resolve().is_relative_to(root.resolve())
        outs[name] = data["results"]
    head, new = outs["head"], outs["new"]
    assert head.keys() == new.keys() and len(head) == len(grid(False))
    sell_diffs = [k for k in head if sell_view(head[k]) != sell_view(new[k])]
    assert sell_diffs == [], (base_sha, sell_diffs[:5])
    assert not any("exception" in r for r in [*head.values(), *new.values()])
    # every SELL quote snapshot gains only the additive key
    assert all(x["freshness"] is not None for r in new.values() for x in r["risk"].get("SELL", []) if x["quote_snapshot"] is not None)
    # BUY: only stricter. Any difference is HEAD-approved -> QUOTE_NOT_LIVE, nothing reserved, nothing placed.
    n_buy_diff = 0
    for k in head:
        if "buy=True" not in k:
            continue
        hb = {kk: v for kk, v in head[k]["risk"]["BUY"][0].items() if kk not in ("freshness", "quote_snapshot")}
        nb = {kk: v for kk, v in new[k]["risk"]["BUY"][0].items() if kk not in ("freshness", "quote_snapshot")}
        if hb != nb:
            n_buy_diff += 1
            assert hb["approved"] is True and nb["approved"] is False, k
            assert k.split("|")[3] in ("mdt2", "mdt_missing", "mdt_none", "mdt_garbage", "primary_error_fallback_untagged",
                                        "primary_unavailable_fallback_untagged"), k
            assert nb["reasons"][0].startswith("QUOTE_NOT_LIVE:") and nb["reserved_notional"] == "0", k
            assert not any(p["action"] == "BUY" for p in new[k]["placed"]), k
        if new[k]["risk"]["BUY"][0]["approved"]:
            assert k.split("|")[3] in ("mdt1", "primary_error_fallback_alpaca", "primary_unavailable_fallback_alpaca"), k
        if "alpaca" in k:  # an Alpaca-success BUY is identical to HEAD
            assert hb == nb, k
    # a baseline that already contains the freshness gate (e.g. main after this branch is merged) has no BUY difference
    if not (head_root / "event_desk" / "data_freshness.py").exists():
        assert n_buy_diff > 0


if __name__ == "__main__":
    import event_desk

    full = len(sys.argv) > 2 and sys.argv[2] == "full"
    Path(sys.argv[1]).write_text(
        json.dumps({"event_desk_file": event_desk.__file__, "results": run_grid(full)}, sort_keys=True, ensure_ascii=False),
        encoding="utf-8",
    )


# ------------------------------------------------------------------------------ ruling D: Alpaca success is LIVE; llm ids


def test_alpaca_success_is_live_and_every_other_return_is_unknown():
    t = TIMES["RTH"]
    ok = _alpaca_quote("SOXL", t)
    assert ok.available is True and ok.freshness is data_freshness.Freshness.LIVE
    one_sided = _alpaca_quote("SOXL", t, bp=0)
    assert one_sided.available is False and one_sided.freshness is data_freshness.Freshness.UNKNOWN
    no_key = alpaca.fetch_quote("SOXL", key_id="", secret_key="")
    assert no_key.available is False and no_key.freshness is data_freshness.Freshness.UNKNOWN

    def _raise(req, timeout=8):
        raise OSError("down")

    err = alpaca.fetch_quote("SOXL", key_id="k", secret_key="s", opener=_raise)
    assert err.available is False and err.freshness is data_freshness.Freshness.UNKNOWN


def test_get_quote_merge_of_unavailable_primary_and_fallback_stays_unknown():
    t = TIMES["RTH"]
    primary = Quote("SOXL", None, None, None, None, "ibkr_paper", True, False, "no data", freshness=data_freshness.Freshness.LIVE)
    md = MarketDataService(store=None, quote_fetcher=lambda s: primary, fallback_quote_fetcher=lambda s: _alpaca_quote(s, t, bp=0))
    q = md.get_quote("SOXL", t)
    assert q.available is False and q.freshness is data_freshness.Freshness.UNKNOWN


def test_alpaca_success_fallback_buy_is_approved_as_on_head(tmp_path):
    r = run_one(tmp_path, "RTH", False, "NEWS", "primary_error_fallback_alpaca", True)
    assert r["risk"]["BUY"][0]["approved"] is True and r["risk"]["BUY"][0]["freshness"] == "LIVE"
    assert sorted(p["action"] for p in r["placed"]) == ["BUY", "SELL"]


@pytest.mark.parametrize("word", ["FROZEN", "HISTORICAL", "LIVE", "DELAYED", "UNKNOWN"])
def test_known_ids_does_not_collect_freshness_words(word):
    assert llm.known_ids([json.dumps({"freshness": word})], set()) == set()
