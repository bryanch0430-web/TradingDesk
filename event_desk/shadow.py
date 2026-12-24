"""No-AI shadow comparison: do the AI's BUY decisions beat simple rules on the same triggers?

    python -m event_desk.shadow [--since YYYY-MM-DD] [--until YYYY-MM-DD] [--cost-bps-side 7.5] [--trades]

Read-only and offline: opens desk.db with mode=ro, reads finished research runs and stored bars, prints a report.
It never calls a model, the broker, the network or the desk API, writes nothing, and the worker does not import it.

Arms (same triggers, same clock, same costs, same exit):
  AI      every BUY the AI decided, whether or not the order was later filled
  RULE    every trigger that meets the entry playbook mechanically (rule_buys), no AI judgement; a trigger the gate
          held back for the hourly review (trigger_gate.py) counts too, priced from the moment it was held back
  RANDOM  the average universe fund at each AI entry = the expected result of picking a fund at random
  IBS     information only: a leveraged long equity fund that closed in the lowest 20% of its day's range, bought at
          the next open. IBS = (close - low) / (high - low). It ignores the desk's triggers, covers every trading day of
          the period and never enters the status. On 2009-2026 daily bars it earned +0.17% a trade after 7.5 bps a side
          (t 1.6) and nothing after 15, so it is logged to be tested forward, not traded.
  cash    zero

Clock: entry = open of the first 5m bar at or after the moment the AI's decision was ready; exit = the same session's
last 5m close. No stop is simulated. Each arm keeps its first position per underlying and New York day.
These are simulated prices, not fills.
"""

from __future__ import annotations

import argparse
import bisect
import datetime as dt
import functools
import json
import math
import sqlite3
import statistics
import sys
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from decimal import Decimal
from pathlib import Path

from event_desk import calendar, data, mtf, release_guard, settings, trigger_gate

TREND_SETUPS = trigger_gate.TREND_SETUPS
UPSIDE_WATCHES = frozenset({"RECLAIM_VWAP", "RECLAIM_SMA20", "BREAK_HIGH", "CLOSE_ABOVE", "SQUEEZE_BREAKOUT"})
NEWS_MAX_AGE = dt.timedelta(minutes=30)  # NEWS_MOMENTUM playbook: "published within about 30 min of as_of"
BAR = dt.timedelta(minutes=5)
MAX_ENTRY_WAIT = dt.timedelta(minutes=10)
ENTRY_CUTOFF = dt.timedelta(minutes=30)  # the desk opens nothing in the last 30 minutes ([execution])
CHART_BARS = 80  # bars per timeframe the desk's own MTF check reads

IBS_BUY_BELOW = Decimal("0.2")  # textbook value, fixed before the 2009-2026 test; do not tune
IBS_THEMES = frozenset({"S&P 500", "Semiconductors", "Technology", "Financials", "Biotech", "Small caps", "Energy"})

MIN_ENTRY_DAYS = 60
PASS_T = 2.0
STRESS_BPS_PER_SIDE = 10.0

OUTSIDE_WINDOW = "outside entry window"
NO_BARS = "bars missing"
NO_DAILY = "previous daily bar missing"

ChartCheck = Callable[[str, dt.datetime], bool]


@dataclass(frozen=True)
class Costs:
    """Default 7.5 bps a side = about 5 bps half-spread plus USD 1 commission on a USD 4,000 position."""

    bps_per_side: float = 7.5

    def net(self, gross: float) -> float:
        return gross - 2 * self.bps_per_side / 1e4


@dataclass(frozen=True)
class Trade:
    symbol: str
    decided_utc: dt.datetime
    entry_utc: dt.datetime
    entry: float
    exit: float
    research_id: str = ""
    trigger: str = ""

    @property
    def gross(self) -> float:
        return self.exit / self.entry - 1

    @property
    def day(self) -> dt.date:
        return self.entry_utc.astimezone(settings.NY).date()


@functools.lru_cache(maxsize=512)
def _session(day: dt.date) -> tuple[dt.datetime, dt.datetime] | None:
    return calendar.session_bounds_utc(day) if calendar.is_trading_day(day) else None


def _connect(db_path: Path) -> sqlite3.Connection:
    path = Path(db_path)
    if not path.is_file():
        raise FileNotFoundError(f"desk database not found: {path}")
    con = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    return con


class BarBook:
    """Stored 5m and 1h bars, in time order."""

    def __init__(self, bars: dict[tuple[str, str], tuple[list[dt.datetime], list[dict]]]):
        self._bars = bars

    @classmethod
    def load(cls, db_path: Path) -> BarBook:
        bars: dict = defaultdict(lambda: ([], []))
        con = _connect(db_path)
        try:
            for r in con.execute(
                "SELECT symbol, timeframe, bar_utc, open, high, low, close, volume FROM mtf_bars"
                " WHERE timeframe IN ('5m', '1h') ORDER BY symbol, timeframe, bar_utc"
            ):
                if release_guard.is_excluded(r["symbol"]):
                    continue
                times, rows = bars[(r["symbol"], r["timeframe"])]
                times.append(settings.parse_utc(r["bar_utc"]))
                rows.append(dict(r))
        finally:
            con.close()
        return cls(dict(bars))

    def _closed(self, symbol: str, timeframe: str, span: dt.timedelta, when: dt.datetime) -> list[dict]:
        times, rows = self._bars.get((symbol, timeframe), ([], []))
        end = bisect.bisect_right(times, when - span)
        return rows[max(0, end - CHART_BARS) : end]

    def chart_supports(self, symbol: str, when: dt.datetime) -> bool:
        """1H and 5m bias BULL, 5m at or above VWAP and not overextended, using only bars closed by `when`."""
        m5 = mtf.analyze_timeframe(self._closed(symbol, "5m", BAR, when), "5m")
        if m5["bias"] != "BULL" or m5["pullback_state"] == "OVEREXTENDED_UP" or not m5.get("above_vwap"):
            return False
        return mtf.analyze_timeframe(self._closed(symbol, "1h", dt.timedelta(hours=1), when), "1h")["bias"] == "BULL"

    def price(self, symbol: str, when: dt.datetime) -> Trade | str:
        """The same-day trade from `when`, or the reason there is none."""
        bounds = _session(when.astimezone(settings.NY).date())
        if bounds is None or not bounds[0] <= when < bounds[1] - ENTRY_CUTOFF:
            return OUTSIDE_WINDOW
        times, rows = self._bars.get((symbol, "5m"), ([], []))
        i = bisect.bisect_left(times, when)
        j = bisect.bisect_left(times, bounds[1] - BAR)
        if i >= len(times) or times[i] - when > MAX_ENTRY_WAIT or j >= len(times) or times[j] != bounds[1] - BAR:
            return NO_BARS
        return Trade(symbol, when, times[i], float(rows[i]["open"]), float(rows[j]["close"]))


def rule_buys(
    trigger: str, payload: dict, published: dt.datetime | None, as_of: dt.datetime, chart_supports: ChartCheck | None
) -> list[str]:
    """Funds a mechanical reading of the entry playbooks buys on this trigger.

    News has no machine-readable direction, so the rule buys the side of the pair whose chart agrees."""
    symbol = str(payload.get("symbol") or "")
    if trigger == "MTF_SETUP":
        m5 = (payload.get("timeframes") or {}).get("5m") or {}
        ok = payload.get("setup_code") in TREND_SETUPS and m5.get("pullback_state") != "OVEREXTENDED_UP"
        found = [symbol] if ok else []
    elif trigger == "KLINE_WATCH":
        found = [symbol] if payload.get("condition") in UPSIDE_WATCHES else []
    elif trigger == "KLINE_ALERT":
        bull = any(a.get("bias") == "BULL" for a in payload.get("alerts") or [])
        found = [symbol] if bull and chart_supports(symbol, as_of) else []
    elif trigger == "NEWS":
        fresh = published is not None and as_of - published <= NEWS_MAX_AGE
        found = [s for s in payload.get("mapped_etfs") or [] if chart_supports(s, as_of)] if fresh else []
    else:
        found = []
    return release_guard.filter_allowed(s for s in found if s)


def ibs_funds(etfs: Iterable[settings.Etf]) -> list[str]:
    return [e.symbol for e in etfs if e.theme in IBS_THEMES and e.leverage > 1 and settings.side_sign(e.side) > 0]


def _ibs_trades(
    book: BarBook, funds: Iterable[str], daily_bars: Callable[[str], list[data.Bar]], first: dt.date, last: dt.date
) -> tuple[list[Trade], Counter]:
    trades: list[Trade] = []
    skipped: Counter = Counter()
    for symbol in release_guard.filter_allowed(funds):
        by_day = {b.d: b for b in daily_bars(symbol)}
        day = calendar.next_trading_day(first, inclusive=True)
        while day <= last:
            bar = by_day.get(calendar.prev_trading_day(day))
            if bar is None:
                skipped[NO_DAILY] += 1
            elif bar.h > bar.lo and (bar.c - bar.lo) / (bar.h - bar.lo) < IBS_BUY_BELOW:
                t = book.price(symbol, _session(day)[0])
                if isinstance(t, str):
                    skipped[t] += 1
                else:
                    trades.append(replace(t, trigger="IBS"))
            day = calendar.next_trading_day(day)
    return sorted(trades, key=lambda t: (t.entry_utc, t.symbol)), skipped


def _keep_first(trades: Iterable[Trade], themes: dict[str, str]) -> list[Trade]:
    kept: dict = {}
    for t in sorted(trades, key=lambda t: (t.entry_utc, t.research_id, t.symbol)):
        kept.setdefault((t.day, themes.get(t.symbol, t.symbol)), t)
    return list(kept.values())


def _day_means(pairs: Iterable[tuple[dt.date, float]]) -> dict[dt.date, float]:
    by_day = defaultdict(list)
    for day, value in pairs:
        by_day[day].append(value)
    return {d: statistics.fmean(v) for d, v in by_day.items()}


def _day_stats(days: dict[dt.date, float]) -> dict:
    values = list(days.values())
    t = None
    if len(values) > 1 and (sd := statistics.stdev(values)) > 0:
        t = statistics.fmean(values) / (sd / math.sqrt(len(values)))
    return {"days": len(values), "mean_pct": 100 * statistics.fmean(values) if values else None, "t": t}


def _arm(returns: list[tuple[dt.date, float]]) -> dict:
    values = [r for _, r in returns]
    return {
        "trades": len(values),
        "mean_pct": 100 * statistics.fmean(values) if values else None,
        "win_pct": 100 * sum(v > 0 for v in values) / len(values) if values else None,
        "by_day": _day_stats(_day_means(returns)),
    }


def status(ai_stressed: dict, minus_rule: dict, minus_random: dict) -> str:
    """PASS = enough entry days, profit with t >= 2 after the extra cost, and ahead of both controls."""
    if ai_stressed["days"] < MIN_ENTRY_DAYS:
        return "NOT_ENOUGH_DATA"
    ahead = minus_rule["mean_pct"] > 0 and minus_random["mean_pct"] > 0
    profitable = ai_stressed["mean_pct"] > 0 and (ai_stressed["t"] or 0) >= PASS_T
    return "PASS" if ahead and profitable else "NOT_SHOWN"


def _runs(db_path: Path, since: dt.date | None, until: dt.date | None) -> list[dict]:
    con = _connect(db_path)
    try:
        rows = con.execute(
            "SELECT research_id, trigger_type, as_of_utc, completed_utc, prompt_version, decisions_json, trigger_snapshot_json"
            " FROM research_runs WHERE is_replay = 0 AND status = 'OK' AND completed_utc IS NOT NULL ORDER BY completed_utc"
        ).fetchall()
    finally:
        con.close()
    out = []
    for r in rows:
        done = settings.parse_utc(r["completed_utc"])
        day = done.astimezone(settings.NY).date()
        if (since and day < since) or (until and day > until):
            continue
        snap = json.loads(r["trigger_snapshot_json"] or "{}")
        out.append(
            {
                "id": r["research_id"],
                "trigger": r["trigger_type"],
                "prompt": r["prompt_version"],
                "as_of": settings.parse_utc(r["as_of_utc"]),
                "done": done,
                "published": settings.parse_utc(snap["published_utc"]) if snap.get("published_utc") else None,
                "payload": snap.get("payload") or {},
                "buys": [d["symbol"] for d in json.loads(r["decisions_json"] or "[]") if d.get("action") == "BUY"],
            }
        )
    return out


def _gated(db_path: Path, since: dt.date | None, until: dt.date | None) -> list[dict]:
    """Triggers the gate held back, in the shape of _runs. Without them the RULE arm would lose those trades and the AI
    would be compared with a weaker control than before."""
    con = _connect(db_path)
    try:
        rows = con.execute(
            "SELECT event_id, event_type, published_utc, updated_utc, payload_json FROM events"
            " WHERE replay_mode = 0 AND status = 'EXPIRED_BACKLOG' AND error LIKE ? ORDER BY updated_utc",
            (trigger_gate.ERROR_PREFIX + "%",),
        ).fetchall()
    finally:
        con.close()
    out = []
    for r in rows:
        when = settings.parse_utc(r["updated_utc"])
        day = when.astimezone(settings.NY).date()
        if (since and day < since) or (until and day > until):
            continue
        out.append(
            {
                "id": r["event_id"],
                "trigger": r["event_type"],
                "as_of": when,
                "done": when,
                "published": settings.parse_utc(r["published_utc"]) if r["published_utc"] else None,
                "payload": json.loads(r["payload_json"] or "{}"),
                "buys": [],
            }
        )
    return out


def build_report(
    db_path: Path,
    *,
    themes: dict[str, str],
    costs: Costs | None = None,
    since: dt.date | None = None,
    until: dt.date | None = None,
    ibs_funds: Iterable[str] = (),
    daily_bars: Callable[[str], list[data.Bar]] = data.load,
) -> dict:
    costs = costs or Costs()
    book = BarBook.load(db_path)
    runs = _runs(db_path, since, until)
    gated = _gated(db_path, since, until)
    picked: dict[str, list[Trade]] = {"AI": [], "RULE": []}
    skipped = {arm: Counter() for arm in picked}
    for r in [*runs, *gated]:
        choices = {
            "AI": release_guard.filter_allowed(r["buys"]),
            "RULE": rule_buys(r["trigger"], r["payload"], r["published"], r["as_of"], book.chart_supports),
        }
        for arm, symbols in choices.items():
            for symbol in symbols:
                t = book.price(symbol, r["done"])
                if isinstance(t, str):
                    skipped[arm][t] += 1
                else:
                    picked[arm].append(replace(t, research_id=r["id"], trigger=r["trigger"]))
    trades = {arm: _keep_first(ts, themes) for arm, ts in picked.items()}
    if runs:
        first = since or runs[0]["done"].astimezone(settings.NY).date()
        last = until or runs[-1]["done"].astimezone(settings.NY).date()
        trades["IBS"], skipped["IBS"] = _ibs_trades(book, ibs_funds, daily_bars, first, last)
    else:
        trades["IBS"], skipped["IBS"] = [], Counter()
    ibs = [(t.day, costs.net(t.gross)) for t in trades["IBS"]]
    ai = [(t.day, costs.net(t.gross)) for t in trades["AI"]]
    rule = [(t.day, costs.net(t.gross)) for t in trades["RULE"]]
    random_pick = []
    for t in trades["AI"]:
        # the AI's own fund is always in the pool (it is priced), also when it has since left the universe
        pool = [book.price(s, t.decided_utc) for s in {*themes, t.symbol}]
        random_pick.append((t.day, costs.net(statistics.fmean(p.gross for p in pool if isinstance(p, Trade)))))
    ai_days, rule_days, random_days = _day_means(ai), _day_means(rule), _day_means(random_pick)
    # a day without a position earned nothing: cash
    minus_rule = _day_stats({d: ai_days.get(d, 0.0) - rule_days.get(d, 0.0) for d in ai_days.keys() | rule_days.keys()})
    minus_random = _day_stats({d: ai_days[d] - random_days[d] for d in ai_days})
    stressed = _day_stats({d: v - 2 * STRESS_BPS_PER_SIDE / 1e4 for d, v in ai_days.items()})
    return {
        "runs": len(runs),
        "gated": len(gated),
        "first_day": min((r["done"] for r in runs), default=None),
        "last_day": max((r["done"] for r in runs), default=None),
        "prompt_versions": sorted({r["prompt"] for r in runs}),
        "cost_bps_per_side": costs.bps_per_side,
        "arms": {"AI": _arm(ai), "RULE": _arm(rule), "RANDOM": _arm(random_pick), "IBS": _arm(ibs)},
        "ai_stressed": stressed,
        "ai_minus_rule": minus_rule,
        "ai_minus_random": minus_random,
        "skipped": {arm: dict(c) for arm, c in skipped.items()},
        "status": status(stressed, minus_rule, minus_random),
        "trades": {
            arm: [
                {
                    "entry_utc": t.entry_utc.isoformat(timespec="minutes"),
                    "symbol": t.symbol,
                    "trigger": t.trigger,
                    "net_pct": 100 * costs.net(t.gross),
                    "research_id": t.research_id,
                }
                for t in ts
            ]
            for arm, ts in trades.items()
        },
    }


def _pct(value: float | None) -> str:
    return "      -" if value is None else f"{value:+6.2f}%"


def _t(value: float | None) -> str:
    return "    -" if value is None else f"{value:+5.1f}"


def format_report(rep: dict, *, show_trades: bool = False) -> str:
    def ny(ts):
        return ts.astimezone(settings.NY).date().isoformat() if ts else "-"

    lines = [
        "AI versus no-AI rules (simulated same-day trades, not fills)",
        f"New York days {ny(rep['first_day'])} to {ny(rep['last_day'])} | {rep['runs']} research runs"
        f" | {rep['gated']} triggers held back | cost {rep['cost_bps_per_side']:g} bps a side",
        "",
        f"{'arm':<8}{'trades':>7}{'days':>6}{'per trade':>11}{'wins':>7}{'per day':>10}{'t':>7}",
    ]
    for arm, a in rep["arms"].items():
        win = "-" if a["win_pct"] is None else f"{a['win_pct']:.0f}%"
        d = a["by_day"]
        lines.append(f"{arm:<8}{a['trades']:>7}{d['days']:>6}{_pct(a['mean_pct']):>11}{win:>7}{_pct(d['mean_pct']):>10}{_t(d['t']):>7}")
    lines += ["(IBS ignores the desk's triggers and never changes the status)", ""]
    for label, key in (
        ("AI minus RULE", "ai_minus_rule"),
        ("AI minus RANDOM", "ai_minus_random"),
        (f"AI after {STRESS_BPS_PER_SIDE:g} bps a side extra", "ai_stressed"),
    ):
        d = rep[key]
        lines.append(f"{label:<32}{_pct(d['mean_pct'])} per day, t {_t(d['t']).strip()}, {d['days']} days")
    for arm, reasons in rep["skipped"].items():
        if reasons:
            lines.append(f"{arm} buys not priced: " + ", ".join(f"{k} {v}" for k, v in sorted(reasons.items())))
    lines += ["", f"STATUS {rep['status']} ({rep['ai_stressed']['days']} of {MIN_ENTRY_DAYS} entry days)"]
    if len(rep["prompt_versions"]) > 1:
        lines.append(f"WARNING {len(rep['prompt_versions'])} prompt versions mixed ({', '.join(rep['prompt_versions'])}); use --since")
    if show_trades:
        for arm, ts in rep["trades"].items():
            lines += ["", f"{arm} trades"]
            lines += [f"  {t['entry_utc']}  {t['symbol']:<5} {t['trigger']:<12} {_pct(t['net_pct'])}  {t['research_id']}" for t in ts]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m event_desk.shadow", description="Compare AI buys with no-AI rules (read-only).")
    p.add_argument("--since", type=dt.date.fromisoformat, help="first New York date, e.g. the day the strategy was frozen")
    p.add_argument("--until", type=dt.date.fromisoformat, help="last New York date")
    p.add_argument("--cost-bps-side", type=float, default=Costs().bps_per_side)
    p.add_argument("--trades", action="store_true", help="list every trade")
    a = p.parse_args(argv)
    etfs = settings.load()["etfs"]
    rep = build_report(
        settings.DB_PATH,
        themes={e.symbol: e.theme for e in etfs},
        costs=Costs(a.cost_bps_side),
        since=a.since,
        until=a.until,
        ibs_funds=ibs_funds(etfs),
    )
    print(format_report(rep, show_trades=a.trades))
    return 0


if __name__ == "__main__":
    sys.exit(main())
