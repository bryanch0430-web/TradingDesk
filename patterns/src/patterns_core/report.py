"""Watchlist report for one trading day (PATTERNS_SPEC.md v0.7 sections 7 and 10; step 6).

Input: the event log up to and including the report date, the market data of the live candidates, and
the operating settings. Output: data/patterns/reports/watchlist_<date>.csv and .md.

* Only live (not terminated) items, grouped NEAR_PIVOT, BREAKOUT, SIGNAL, TRACKING, FORMING; a Flat Base
  item whose tight_range label is true on the report day goes to a last group TIGHT_RANGE instead
  (v0.9). Inside a group sorted by symbol, then candidate_id.
* Columns: symbol, pattern, stage, pivot, stop and its percentage, the two targets, distance to the
  pivot, the labels, and whether the risk exceeds max_risk_pct. No result field ever appears.
* INTERPRETATIONS:
  - Values come from the same rules as the event fields (``engine.view``): before the breakout the stop
    is the look-back low as of the report date, so it can differ from the last event's stop.
  - Stop percentage: ``risk_pct_actual`` once an entry reference exists, otherwise ``risk_pct_planned``
    (Flat Base only); a Pocket Pivot waiting for its entry has neither and the cell stays empty.
  - Labels: vol_confirmed, vol_dryup, tt, nr7, squeeze_on, early_close of the report date.
  - "Exceeds" means strictly greater than max_risk_pct.
  - No row counts or other totals are printed (rule P5 caution).
* Replay lists (``replay=True``, section 10): an item past its BREAKOUT / SIGNAL is listed only on that
  day, and the survivorship-bias note is shown.
* A revision warning is shown when logs/patterns/revision_check.jsonl has a comparison with changed
  rows for a day on or before the report date (section 11). Counts and dates only.
"""

from __future__ import annotations

import csv
import datetime as dt
import io
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal

from patterns_core import engine, jsonio, paths, revision
from patterns_core.engine import Context, SymbolData
from patterns_core.events import Event, EventType, Pattern, Stage
from patterns_core.numeric import in_context, q_ratio
from patterns_core.state import Candidate, rebuild

GROUP_ORDER = (Stage.NEAR_PIVOT, Stage.BREAKOUT, Stage.SIGNAL, Stage.TRACKING, Stage.FORMING)
TIGHT_GROUP = "TIGHT_RANGE"
GROUPS = (*(str(s) for s in GROUP_ORDER), TIGHT_GROUP)
GROUP_TITLES = {TIGHT_GROUP: "TIGHT_RANGE (very narrow range: base depth below 5%)"}
LABELS = ("vol_confirmed", "vol_dryup", "tt", "nr7", "squeeze_on", "early_close", "tight_range")
COLUMNS = (
    "group",
    "symbol",
    "pattern",
    "stage",
    "pivot_price",
    "stop_loss",
    "stop_pct",
    "tp1_2r",
    "tp2_3r",
    "distance_to_pivot_pct",
    *LABELS,
    "bar_on_date",
    "risk_over_max",
)
# Section 8 result fields: none of them may appear in a report.
RESULT_FIELDS = frozenset(
    {
        "tp_level",
        "tp1_reached",
        "tp2_reached",
        "bars_to_tp1",
        "bars_to_tp2",
        "exit_price",
        "realized_r",
        "sessions_held",
        "same_bar_ambiguous",
        "terminal_reason",
    }
)
REFERENCE_NOTE = (
    "The 2R / 3R targets and max_risk_pct are arithmetic references only; they have no empirical basis."
)
REPLAY_NOTE = (
    "Replay: security types and the universe were judged with today's snapshots, and delisted securities "
    "are not stored, so this list has survivorship bias."
)


@dataclass(frozen=True)
class Report:
    day: dt.date
    rows: list[dict]
    csv_text: str
    md_text: str


def _cell(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _entry_risk(events: Sequence[Event]) -> dict[str, Decimal | None]:
    """candidate_id -> risk_pct_actual of its ENTRY_REF_RECORDED event (a ratio, unchanged by splits)."""
    return {e.candidate_id: e.risk_pct_actual for e in events if e.event_type == EventType.ENTRY_REF_RECORDED}


@in_context
def _row(c: Candidate, v: engine.View, entry_risk: Decimal | None, max_risk: Decimal) -> dict:
    p, f = v.prices, v.features
    if c.entry_ref is not None:
        stop_pct = entry_risk
        if stop_pct is None and c.r1 is not None:
            stop_pct = q_ratio(c.r1 / c.entry_ref)
    else:
        stop_pct = p.get("risk_pct_planned") if c.pattern == Pattern.FLAT_BASE else None
    row = {
        "group": TIGHT_GROUP
        if c.pattern == Pattern.FLAT_BASE and f.get("tight_range") is True
        else str(c.stage),
        "symbol": c.symbol,
        "pattern": str(c.pattern),
        "stage": str(c.stage),
        "pivot_price": p.get("pivot_price"),
        "stop_loss": p.get("stop_loss"),
        "stop_pct": stop_pct,
        "tp1_2r": p.get("tp1"),
        "tp2_3r": p.get("tp2"),
        "distance_to_pivot_pct": f.get("distance_to_pivot_pct"),
        **{k: f.get(k) for k in LABELS},
        "bar_on_date": v.bar_on_day,
        "risk_over_max": None if stop_pct is None else stop_pct > max_risk,
    }
    row["_sort"] = (GROUPS.index(row["group"]), c.symbol, c.candidate_id)
    return row


def revision_warnings(day: dt.date, records: Sequence[Mapping]) -> list[str]:
    out = []
    for r in records:
        if r.get("result") != "COMPARED" or dt.date.fromisoformat(r["checked_date"]) > day:
            continue
        changed = int(r.get("rows_with_any_change") or 0)
        if changed > 0:
            out.append(f"Revision check on {r['run_date']}: {changed} rows of {r['checked_date']} changed.")
    return out


def build(
    day: dt.date,
    events: Sequence[Event],
    market: Sequence[SymbolData],
    ctx: Context,
    max_risk_pct: Decimal,
    revisions: Sequence[Mapping] = (),
    replay: bool = False,
) -> Report:
    upto = [e for e in events if e.bar_date <= day]
    live = [c for c in rebuild(upto).values() if not c.terminal]
    if replay:  # section 10: replay lists show a triggered item only on its trigger day
        live = [c for c in live if c.trigger_date is None or c.trigger_date == day]
    by_key = {sd.symbol_key: sd for sd in market}
    entry_risk = _entry_risk(upto)
    rows = []
    for c in live:
        sd = by_key.get(c.symbol_key)
        if sd is None:
            raise ValueError(f"no market data for a live candidate ({c.candidate_id})")
        rows.append(_row(c, engine.view(sd, day, ctx, c), entry_risk.get(c.candidate_id), max_risk_pct))
    rows.sort(key=lambda r: r["_sort"])
    for r in rows:
        del r["_sort"]
    warnings = revision_warnings(day, revisions)
    return Report(day, rows, _csv(rows), _md(day, rows, ctx, max_risk_pct, warnings, replay))


def _csv(rows: Sequence[dict]) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(COLUMNS)
    for r in rows:
        w.writerow([_cell(r[c]) for c in COLUMNS])
    return buf.getvalue()


def _md(
    day: dt.date,
    rows: Sequence[dict],
    ctx: Context,
    max_risk: Decimal,
    warnings: Sequence[str],
    replay: bool,
) -> str:
    lines = [
        f"# patterns watchlist {day.isoformat()}",
        "",
        f"definition_version `{ctx.definitions.version}` · universe_version `{ctx.universe.name}` · "
        f"ops_version `{ctx.ops_version}` · max_risk_pct `{max_risk}`",
        "",
        f"> {REFERENCE_NOTE}",
    ]
    if replay:
        lines += ["", f"> {REPLAY_NOTE}"]
    for w in warnings:
        lines += ["", f"> **Warning:** {w}"]
    cols = COLUMNS[1:]
    for group in GROUPS:
        lines += ["", f"## {GROUP_TITLES.get(group, group)}", ""]
        mine = [r for r in rows if r["group"] == group]
        if not mine:
            lines.append("(none)")
            continue
        lines.append("| " + " | ".join(cols) + " |")
        lines.append("|" + "---|" * len(cols))
        lines += ["| " + " | ".join(_cell(r[c]) for c in cols) + " |" for r in mine]
    return "\n".join(lines) + "\n"


def write(rep: Report, subdir: tuple[str, ...] = ("reports",)) -> tuple:
    """Save the two files under data/patterns/<subdir>/ (overwritten when the same day is re-run)."""
    base = f"watchlist_{rep.day.isoformat()}"
    csv_path = paths.save_text(paths.data_path(*subdir, f"{base}.csv"), rep.csv_text)
    md_path = paths.save_text(paths.data_path(*subdir, f"{base}.md"), rep.md_text)
    return csv_path, md_path


def load_revisions() -> list[dict]:
    return jsonio.read_lines(revision.log_path())
