"""Phase 4 wave 2, T6: every SELL outcome is identical to the baseline ref for a grid of SELL scenarios x BUY-caps config.

Doubles as the scenario runner: `python test_phase4_wave2_sell_diff.py <out.json>` with PYTHONPATH pointing at a tree
writes that tree's outcomes. The test runs it against a `git archive` of the baseline and against this tree.

Baseline: env DESK_DIFF_BASELINE if set, else `git merge-base HEAD main` (= the `main` this branch is built on). The
merge base is the default because `main` may have moved on (its desk.toml changes the config hash of every order,
which is not a wave-2 effect); set DESK_DIFF_BASELINE=main to compare with main's tip.

Compared per SELL (nothing is ignored): risk row (reasons, qty, prices, reservation, account_snapshot), order row
(incl. config_hash), the trade_authorizations row (incl. config_hash), intent, submit result, placed order, and the
outcome of a repeated evaluate (idempotency). The one key stripped is quote_snapshot["freshness"]: it is additive,
from wave 1b (c12ac3f, after the merge base), and test_phase4_buy_freshness.py covers it.
"""

from __future__ import annotations

import datetime as dt
import itertools
import json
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

from event_desk import ibkr, risk, settings
from event_desk import store as store_mod
from event_desk.data import Bar
from event_desk.market_data import MarketDataService

D = Decimal
UTC = dt.timezone.utc
SELL_SYM = "SOXL"
BUY_SYM = "LABU"
TREE = Path(__file__).resolve().parents[2]
TIMES = {"RTH": dt.datetime(2026, 12, 7, 15, 0, tzinfo=UTC), "POST": dt.datetime(2026, 12, 7, 22, 0, tzinfo=UTC)}

_LOOSE = {
    "portfolio_limits": {
        "max_gross_x": 10,
        "max_group_gross_x": 10,
        "corr_threshold": 1,
        "corr_lookback_returns": 252,
        "corr_min_returns": 10,
        "unknown_leverage": 1,
        "groups": {},
        "opposite_pairs": {},
    },
    "risk_sizing": {"risk_budget_pct": 5, "min_stop_pct": 0.01},
    "cash_check": {"binding_tags": ["TotalCashValue"], "safety_buffer_pct": 0, "commission_per_share": 0, "commission_min_per_order": 0},
}
_CA = [{"symbol": s, "effective_date": dt.date(2026, 12, 1), "new_shares": 1, "old_shares": 10, "kind": "REVERSE_SPLIT"} for s in (SELL_SYM, BUY_SYM)]
CONFIGS = {
    "absent": {},
    "loose": _LOOSE,
    "tight": {
        **_LOOSE,
        "portfolio_limits": {**_LOOSE["portfolio_limits"], "max_gross_x": 0.06},
        "risk_sizing": {"risk_budget_pct": 0.05, "min_stop_pct": 1},
    },
    "invalid": {
        "portfolio_limits": {"max_gross_x": "x"},
        "risk_sizing": {},
        "cash_check": {"binding_tags": []},
        "corporate_actions": [{"symbol": 1}],
    },
    "split_pending": {**_LOOSE, "corporate_actions": _CA},
}
BOOKS = ("held", "held_active_buy", "held_unmanaged_buy", "held_and_opposite")
BATCHES = ("sell", "buy_sell", "sell_buy")


class _MockIB:
    def __init__(self):
        self.placed: list = []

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
        # a fixed id per action: a BUY refused in front of the SELL must not shift the SELL's mock id (a counter artifact)
        order.orderId = 501 if order.action == "SELL" else 601
        self.placed.append((contract.symbol, order))
        return SimpleNamespace(order=order, orderStatus=SimpleNamespace(status="Submitted"), log=[], fills=[])

    def sleep(self, _s):
        return None

    def disconnect(self):
        return None


def _bars(seed: int, n: int = 70) -> list[Bar]:
    days, d = [], dt.date(2026, 12, 4)
    while len(days) < n:
        if d.weekday() < 5:
            days.append(d)
        d -= dt.timedelta(days=1)
    days.reverse()
    out, c = [], D("40")
    for i, day in enumerate(days):
        c = (c * (D(1) + D((i * 7 + seed * 13) % 9 - 4) / D(200))).quantize(D("0.0001"))
        out.append(Bar(day, c, c, c, c, D("100000")))
    return out


def _cfg(ext: bool, cname: str) -> dict:
    cfg = settings.load()
    for k in ("portfolio_limits", "risk_sizing", "cash_check", "corporate_actions"):  # in pytest the conftest adds loose ones
        cfg.pop(k, None)
    cfg["execution"]["mode"] = "paper_submit"
    cfg["execution"]["paper_account"] = "DU1234567"
    cfg["execution"]["extended_hours_enabled"] = ext
    cfg["llm"]["require_tool_before_trade"] = False
    cfg["llm"]["risk_review"] = {"enabled": False}
    cfg.update(json.loads(json.dumps(CONFIGS[cname], default=str)))
    if "corporate_actions" in CONFIGS[cname] and cname == "split_pending":
        cfg["corporate_actions"] = [dict(a) for a in _CA]
    return cfg


def _snap(now, book: str) -> dict:
    pos = [{"symbol": SELL_SYM, "sec_type": "STK", "quantity": "100", "avg_cost": "40"}]
    if book == "held_and_opposite":
        pos.append({"symbol": "SOXS", "sec_type": "STK", "quantity": "30", "avg_cost": "20"})
    oo = []
    if book == "held_unmanaged_buy":
        oo.append({"order_ref": "", "symbol": "TMF", "action": "BUY", "quantity": "50", "limit_price": None})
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
        "positions": pos,
        "open_orders": oo,
        "fx_rates": {},
    }


_ID = re.compile(r"\b([a-z]+)_(?:[0-9a-f]{12}|[0-9a-f]{32})\b")
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def _norm(obj):
    s = json.dumps(obj, default=str, sort_keys=True, ensure_ascii=False)
    return json.loads(_UUID.sub("<UUID>", _ID.sub(r"\1_<ID>", s)))


_RKEYS = ("symbol", "action", "execution_policy", "approved", "decision_status", "reasons", "planned_qty", "ref_price", "limit_price",
          "reserved_notional", "reserved_sell_qty", "expires_utc", "account_snapshot", "quote_snapshot")  # fmt: skip
_IKEYS = ("order_ref", "symbol", "action", "quantity", "order_type", "tif", "limit_price", "quote_id", "position_epoch", "expires_utc",
          "config_hash")  # fmt: skip


def _row(rk: dict) -> dict:
    row = {k: rk.get(k) for k in _RKEYS}
    qs = row.get("quote_snapshot")
    if isinstance(qs, dict):
        row["quote_snapshot"] = {k: v for k, v in qs.items() if k != "freshness"}
    return row


def run_one(tmp: Path, tname: str, ext: bool, trigger: str, cname: str, book: str, batch: str) -> dict:
    now = TIMES[tname]
    cfg = _cfg(ext, cname)
    ib = _MockIB()
    ex = ibkr.PaperExecutor(
        port=4002,
        expected_account="DU1234567",
        ib_factory=lambda: ib,
        clock=lambda: now,
        kill_switch_path=tmp / "STOP_ORDERS",
        baseline_path=tmp / "baseline.json",
        cfg=cfg,
        lease_checker=lambda _now: None,
        wait_seconds=0,
    )
    b = {"symbol": BUY_SYM, "action": "BUY", "size_pct": 5, "holding_days": 5, "stop_pct": 5}
    s = {"symbol": SELL_SYM, "action": "SELL", "size_pct": 100, "holding_days": 1, "stop_pct": 5}
    proposals = {"sell": [s], "buy_sell": [b, s], "sell_buy": [s, b]}[batch]
    out: dict = {}
    with store_mod.DeskStore(tmp / "desk.db") as st:
        if book == "held_active_buy":
            st._conn.execute(
                "INSERT INTO orders (order_ref, intent_key, risk_id, research_id, event_id, account_masked, port, symbol, action,"
                " order_type, tif, quantity, limit_price, reserved_notional, status, filled_qty, remaining_qty, created_utc,"
                " first_fill_utc, source_mode) VALUES ('desk:old:UPRO:BUY', 'kold', 'risk_old', 'res_old', 'ev_old', 'DU****567',"
                " 4002, 'UPRO', 'BUY', 'LMT', 'DAY', 3, '30.00', '1000', 'PARTIALLY_FILLED', 1, 2, '2026-12-01T14:00:00+00:00',"
                " '2026-12-01T14:00:01+00:00', 'live')"
            )
        md = MarketDataService(store=st, quote_fetcher=ex.fetch_quote, daily_bars_override={e.symbol: _bars(i) for i, e in enumerate(cfg["etfs"])})
        snap = _snap(now, book)
        st.save_holdings_snapshot(snap)
        kw = dict(
            research_run={
                "research_id": "res_w2d",
                "status": "OK",
                "started_utc": now.isoformat(timespec="seconds"),
                "completed_utc": now.isoformat(timespec="seconds"),
            },  # fmt: skip
            event={"event_id": "ev_w2d", "event_type": trigger, "source": "cnbc_top", "payload": {}},
            proposals=proposals,
            holdings_snapshot=snap,
            market_data=md,
            store=st,
            cfg=cfg,
            now_utc=now,
            kill_switch_path=tmp / "STOP_ORDERS",
            baseline_path=tmp / "baseline.json",
        )
        try:
            res = risk.evaluate_and_reserve(**kw)
            again = risk.evaluate_and_reserve(**kw)  # idempotency: the same research run evaluated twice
        except Exception as exc:  # noqa: BLE001 - recorded and compared
            return _norm({"exception": f"{type(exc).__name__}: {exc}"})
        out["risk"] = {rk.get("action"): _row(rk) for rk in res["risk_checks"]}
        out["again"] = {rk.get("action"): _row(rk) for rk in again["risk_checks"]}
        out["again_orders"] = sorted(o["action"] for o in again["orders"])
        out["orders"] = {o["action"]: o for o in res["orders"]}
        out["intents"] = {it.action: {k: str(getattr(it, k, None)) for k in _IKEYS} for it in res["intents"]}
        sub = {}
        for it in res["intents"]:
            try:
                sub[it.action] = {"result": ex.submit_order(it, st), "row": st.get_order(it.order_ref)}
            except Exception as exc:  # noqa: BLE001
                sub[it.action] = {"exception": f"{type(exc).__name__}: {exc}"}
        out["submit"] = sub
        st._conn.row_factory = __import__("sqlite3").Row
        auth = [dict(r) for r in st._conn.execute("SELECT * FROM trade_authorizations WHERE action = 'SELL'")]
        out["auth_sell"] = auth
        out["placed"] = [
            {
                "symbol": sy,
                "action": o.action,
                "qty": str(o.totalQuantity),
                "type": o.orderType,
                "tif": o.tif,
                "lmt": str(getattr(o, "lmtPrice", None)),
                "ref": o.orderRef,
                "outsideRth": getattr(o, "outsideRth", None),
            }  # fmt: skip
            for sy, o in ib.placed
        ]
    return _norm(out)


def grid():
    return list(itertools.product(TIMES, (False, True), ("NEWS", "POSITION_EXIT"), CONFIGS, BOOKS, BATCHES))


def run_grid() -> dict:
    out = {}
    for g in grid():
        with tempfile.TemporaryDirectory() as td:
            out["|".join(map(str, g))] = run_one(Path(td), *g)
    return out


def sell_view(r: dict) -> dict:
    if "exception" in r:
        return {"exception": r["exception"]}
    return {
        "risk": r["risk"].get("SELL"),
        "again": r["again"].get("SELL"),
        "again_sell_orders": [a for a in r["again_orders"] if a == "SELL"],
        "order": r["orders"].get("SELL"),
        "intent": r["intents"].get("SELL"),
        "submit": r["submit"].get("SELL"),
        "auth": r["auth_sell"],
        "placed": [p for p in r["placed"] if p["action"] == "SELL"],
    }


def _clean_env(pythonpath: Path) -> dict:
    env = {k: v for k, v in os.environ.items() if not k.endswith("_API_KEY") and k != "DESK_PAPER_ACCOUNT"}
    env["PYTHONPATH"] = str(pythonpath)
    return env


def _baseline_sha(git: str) -> str | None:
    ref = os.environ.get("DESK_DIFF_BASELINE")
    cmd = ["rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"] if ref else ["merge-base", "HEAD", "main"]
    p = subprocess.run([git, "-C", str(TREE), *cmd], capture_output=True, text=True)
    return p.stdout.strip() if p.returncode == 0 and p.stdout.strip() else None


def test_sell_outcomes_identical_to_baseline_for_every_buy_caps_config_state(tmp_path):
    git = shutil.which("git")
    if git is None:
        pytest.skip("git not available")
    base_sha = _baseline_sha(git)
    if base_sha is None:
        pytest.skip("baseline ref not resolvable in this clone")
    arch = subprocess.run([git, "-C", str(TREE), "archive", "--format=tar", base_sha, "event_desk"], capture_output=True)
    if arch.returncode != 0:
        pytest.skip(f"git archive of {base_sha} failed")
    base_root = tmp_path / "base"
    base_root.mkdir()
    with tarfile.open(fileobj=BytesIO(arch.stdout)) as tf:
        tf.extractall(base_root, filter="data")
    outs = {}
    for name, root in (("base", base_root), ("new", TREE)):
        out_json = tmp_path / f"{name}.json"
        cwd = tmp_path / f"cwd_{name}"
        cwd.mkdir()
        proc = subprocess.run([sys.executable, str(Path(__file__).resolve()), str(out_json)], cwd=cwd, env=_clean_env(root),
                              capture_output=True, text=True, timeout=900)  # fmt: skip
        assert proc.returncode == 0, proc.stderr[-2000:]
        data = json.loads(out_json.read_text(encoding="utf-8"))
        assert Path(data["event_desk_file"]).resolve().is_relative_to(root.resolve())
        outs[name] = data["results"]
    base, new = outs["base"], outs["new"]
    assert base.keys() == new.keys() and len(base) == len(grid()) == 480
    assert not any("exception" in r for r in [*base.values(), *new.values()])
    sell_diffs = [k for k in base if sell_view(base[k]) != sell_view(new[k])]
    assert sell_diffs == [], (base_sha, len(sell_diffs), sell_diffs[:5])
    # the grid really exercised SELLs: in RTH every SELL was approved, authorized and placed (both trees)
    rth = [k for k in new if k.startswith("RTH|")]
    assert all(new[k]["risk"]["SELL"]["approved"] and new[k]["auth_sell"] and sell_view(new[k])["placed"] for k in rth)
    # and the BUY side really differed where the config says it must: no section -> refused on the new tree
    for k, r in new.items():
        if "|absent|" in k and "buy" in k.split("|")[-1] and k.startswith("RTH|"):
            assert r["risk"]["BUY"]["approved"] is False and "BUY" not in r["submit"], k


if __name__ == "__main__":
    import event_desk

    Path(sys.argv[1]).write_text(
        json.dumps({"event_desk_file": event_desk.__file__, "results": run_grid()}, sort_keys=True, ensure_ascii=False), encoding="utf-8"
    )
