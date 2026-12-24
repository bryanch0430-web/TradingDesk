"""Shared set-up for the real-AI replays: scratch copies only, no broker, no orders. Import it before anything else from
event_desk. Run from a scratch worktree: it has no key file, so no fallback model can answer."""

import json
import os
import pathlib
import sqlite3
from decimal import Decimal

for name in [n for n in os.environ if n.startswith(("CLAUDE", "ANTHROPIC"))]:
    del os.environ[name]  # use the normal CLI login, like the desk

import watch_score  # noqa: E402

from event_desk import agent, backfill, llm, settings  # noqa: E402
from event_desk import store as store_mod  # noqa: E402
from event_desk.backfill_types import BackfillContext, Bar  # noqa: E402
from event_desk.market_data import MarketDataService  # noqa: E402

assert (settings.ROOT / ".git").is_file(), "run from a scratch worktree, not from the main checkout"
real_tool, real_costs = agent._run_event_tool, agent.practice.trading_costs


def tool(**kw):  # a replay refuses to set watches; in a scratch copy they are allowed
    if kw["name"] in ("set_kline_watch", "cancel_kline_watch"):
        kw["is_replay"] = False
    return real_tool(**kw)


def copy_db(src, dst, clear=()):
    pathlib.Path(dst).parent.mkdir(parents=True, exist_ok=True)
    a, b = sqlite3.connect(f"file:{src}?mode=ro", uri=True), sqlite3.connect(dst)
    a.backup(b)
    for table in clear:
        b.execute(f"delete from {table}")
    b.commit()
    a.close()
    b.close()


class Desk:
    """A flat practice account (USD 1,276.57) on a scratch database. live_db is only read, for the cost table: a replay
    would otherwise show costs without the practice multiplier (x5)."""

    def __init__(self, db, bars_db, prices, live_db):
        settings.PRICES = pathlib.Path(prices)
        self.cfg, self.store, self.bars = settings.load(), store_mod.DeskStore(db), watch_score.load(bars_db)
        live = sqlite3.connect(f"file:{live_db}?mode=ro", uri=True)
        run = json.loads(live.execute("select value_json from desk_control where key='DESK_RUN'").fetchone()[0])
        live.close()
        agent._run_event_tool = tool
        agent.practice.trading_costs = lambda nlv, _run, c, most: real_costs(nlv, run, c, most)
        self.costs = agent.practice.trading_costs("1276.57", None, self.cfg, 25)

    def quote_at(self, when):
        def quote(sym):
            seq = [
                Bar(t, *(Decimal(str(x[k])) for k in ("open", "high", "low", "close")), "5m")
                for t, x in self.bars.get((sym.upper(), "5m"), [])
            ]
            return backfill.bar_quote(sym, seq, when)

        return quote

    def ask(self, event_id, trigger, when):
        cash = {"NetLiquidation": "1276.57", "AvailableFunds": "1276.57", "TotalCashValue": "1276.57"}
        snap = {
            "source": "ibkr_paper",
            "connection_status": "CONNECTED",
            "taken_utc": when.isoformat(),
            "positions": [],
            "open_orders": [],
            "values": cash,
        }
        model = llm.select_model(self.cfg, trigger_type=trigger, market_session="RTH")
        return agent.run_research(
            event={**self.store.get_event(event_id), "replay_mode": 1},
            store=self.store,
            market_data=MarketDataService(store=self.store),
            holdings_snapshot=snap,
            cfg=self.cfg,
            is_replay=True,
            backfill=BackfillContext(exit_plans={}, quote_fn=self.quote_at(when)),
            caller=llm.make_caller(self.cfg, model_override=model),
        )


def summary(r):
    out = {k: r.get(k) for k in ("model", "status", "errors", "no_trade_reason")}
    keep = ("symbol", "action", "size_pct", "holding_days", "stop_pct", "playbook", "rationale")
    out["decisions"] = [{k: d.get(k) for k in keep} for d in r.get("decisions") or []]
    out["tools"] = [
        (c.get("tool_name"), c.get("status"), c.get("args"), str(c.get("result_summary"))[:200])
        for c in r.get("tool_calls") or []
    ]
    return out
