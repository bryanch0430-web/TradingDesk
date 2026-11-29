"""``run`` and ``replay`` over the saved data (PATTERNS_SPEC.md v0.8 sections 3.2, 3.8, 6.5, 8, 10; step 7).

run (forward):
  1. Refuses without logs/patterns/go_live.json, and when ``git status`` shows uncommitted changes under
     patterns/ (section 8). ``code_version`` is the full commit hash of HEAD.
  2. Pending days = trading days from go-live to the latest closed day not yet recorded as PROCESSED in
     logs/patterns/run_days.jsonl, oldest first.
  3. Network part: refresh stale snapshots and splits; download each pending day not saved yet, using the
     newest active snapshot whose New York date is on or before that day (section 3.2); a day that fails
     the readiness checks is recorded DATA_NOT_READY and stops the run there; section 3.8 rule 2
     revision check for every ready day. HTTP 429 or a request failure ends the network part; days
     already ready are still processed.
  4. Identity table and missing-bar log are refreshed; then each ready day is processed in order and its
     new events are appended to the event log (hash chain and integrity record, section 8); the day is
     recorded PROCESSED. Finally the watchlist of the last processed day is written.

replay (detection only, section 10): from an empty state on ``first``; the lists go to
data/patterns/replay/<first>_<last>/ with the survivorship note; the replay events are saved there for
inspection only and never enter the event log.

Pre-filter (both): a symbol that is never a universe member on any processed day and has no live item
cannot produce an event (creation and signals need membership; splits, tracking and identity endings
only touch live items), so only member tickers and tickers with live items are loaded. ``member_tickers``
uses ``universe.membership`` itself, so the filter is exact.
"""

from __future__ import annotations

import datetime as dt
import subprocess
from collections import deque
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from zoneinfo import ZoneInfo

from patterns_core import (
    definitions,
    engine,
    event_log,
    grouped,
    identity_store,
    jsonio,
    market,
    missing,
    ops,
    paths,
    report,
    revision,
    sessions,
    snapshots,
    splits_store,
)
from patterns_core.event_log import BrokenLog
from patterns_core.events import Event, EventType, Stage
from patterns_core.identity import retirements
from patterns_core.massive import Client, RateLimited, RequestFailed
from patterns_core.state import rebuild
from patterns_core.universe import ADV_BARS, UniversePreset, load_exclusion_list, membership

NY = ZoneInfo("America/New_York")
COUNTED_STAGES = (Stage.FORMING, Stage.NEAR_PIVOT, Stage.BREAKOUT, Stage.SIGNAL)


class Refused(RuntimeError):
    """run or replay will not start; nothing was written."""


# --- guards ----------------------------------------------------------------------------------------


def go_live_path():
    return paths.logs_path("go_live.json")


def run_log_path():
    return paths.logs_path("run_days.jsonl")


def load_go_live() -> dt.date:
    target = paths.check(go_live_path())
    if not target.exists():
        raise Refused("logs/patterns/go_live.json does not exist; run refuses (earlier days: replay only)")
    day = dt.date.fromisoformat(jsonio.loads(paths.load_bytes(target))["go_live"])
    if not sessions.is_session(day):
        raise Refused(f"go-live day {day.isoformat()} is not an XNYS trading day")
    return day


def create_go_live(day: dt.date, now: dt.datetime, preset: str = "v1", spec_version: str = "v1.0") -> dict:
    """Section 14 step 8d: write logs/patterns/go_live.json once (write-once file). Refuses a day that is
    not a trading day, an existing file, or definitions that are not frozen or no longer match."""
    if not sessions.is_session(day):
        raise Refused(f"{day.isoformat()} is not an XNYS trading day")
    if paths.check(go_live_path()).exists():
        raise Refused("logs/patterns/go_live.json already exists")
    record = definitions.frozen(preset)
    if record is None:
        raise Refused(f"definitions {preset} are not frozen")
    if record["sha256"] != definitions.file_sha256(preset):
        raise Refused(f"definitions/{preset}.yaml no longer matches its frozen hash")
    payload = {
        "go_live": day.isoformat(),
        "created_utc": now.astimezone(dt.UTC).isoformat(),
        "definition_version": preset,
        "definition_sha256": record["sha256"],
        "spec_version": spec_version,
    }
    paths.save_bytes_new(go_live_path(), (jsonio.dumps(payload) + "\n").encode("utf-8"))
    return payload


@dataclass(frozen=True)
class GitState:
    commit: str
    dirty: bool


def git_state() -> GitState:
    """HEAD commit and whether patterns/ has uncommitted changes (tracked or untracked, not ignored)."""
    root = str(paths.repo_root())
    try:
        head = subprocess.run(
            ["git", "-C", root, "rev-parse", "HEAD"], capture_output=True, text=True, check=True, timeout=60
        )
        status = subprocess.run(
            ["git", "-C", root, "status", "--porcelain", "--untracked-files=normal", "--", "patterns"],
            capture_output=True,
            text=True,
            check=True,
            timeout=60,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise Refused(f"cannot read the git state ({type(exc).__name__})") from None
    return GitState(head.stdout.strip(), bool(status.stdout.strip()))


# --- data selection --------------------------------------------------------------------------------


def member_tickers(
    days: Collection[dt.date], preset: UniversePreset, exclusion: Collection[str], index: Mapping
) -> set[str]:
    """Tickers that are universe members (section 4) on at least one of ``days``."""
    wanted, last = set(days), max(days)
    recent: dict[str, deque] = {}
    dates: dict[str, set[dt.date]] = {}
    out: set[str] = set()
    for day, rows in market.iter_days():
        if day > last:
            break
        for row in rows:
            ticker = row["T"]
            key = market.key_for(index, ticker, day)
            bar = market.row_bar(day, row)
            if key is None or bar is None:
                continue
            recent.setdefault(key, deque(maxlen=ADV_BARS)).append(bar)
            dates.setdefault(key, set()).add(day)
            if day in wanted and ticker not in out:
                if membership(ticker, list(recent[key]), dates[key], day, preset, exclusion).member:
                    out.add(ticker)
    return out


def snapshot_for(day: dt.date) -> dict | None:
    """Newest active snapshot whose New York date is on or before ``day`` (section 3.2)."""
    entries = [
        e
        for e in jsonio.read_lines(snapshots.manifest_path())
        if e.get("kind") == "active"
        and dt.datetime.fromisoformat(e["taken_utc"]).astimezone(NY).date() <= day
    ]
    return max(entries, key=lambda e: e["taken_utc"]) if entries else None


def _context(start: dt.date, settings: ops.Ops, code_version: str, now, table) -> engine.Context:
    return engine.Context(
        definitions.load(),
        settings.universe,
        start=start,
        exclusion=load_exclusion_list(),
        enabled_patterns=settings.enabled_patterns,
        ops_version=settings.version,
        code_version=code_version,
        clock=now,
        raw_sha256={d: e["sha256"] for d, e in grouped.originals().items()},
        retired=retirements(table.records),
    )


def _market_for(tickers: set[str], table) -> list[engine.SymbolData]:
    if not tickers:
        return []
    return market.build_market(table, splits_store.load_rows(splits_store.latest()), tickers)


def stage_counts(rows: Sequence[dict]) -> dict[str, int]:
    """Listed items per group (rule P5 allows candidate counts): the four stages outside the tight-range
    group, then the tight-range group (v0.9) on its own."""
    out = {str(s): sum(1 for r in rows if r["group"] == str(s)) for s in COUNTED_STAGES}
    out[report.TIGHT_GROUP] = sum(1 for r in rows if r["group"] == report.TIGHT_GROUP)
    return out


# --- forward processing ----------------------------------------------------------------------------


def continuity_gaps(first_pending: dt.date) -> list[dt.date] | None:
    """Section 10 (v0.11): every trading day from the earliest saved day up to the day before the first
    pending day must be saved. Returns the missing days, or None when nothing is saved at all."""
    saved = grouped.originals()
    if not saved:
        return None
    before = sessions.previous_session(first_pending)
    if before < min(saved):
        return []
    return [d for d in sessions.between(min(saved), before) if d not in saved]


def processed_days() -> set[dt.date]:
    return {
        dt.date.fromisoformat(r["date"])
        for r in jsonio.read_lines(run_log_path())
        if r["status"] == "PROCESSED"
    }


def apply_days(
    days: Sequence[dt.date],
    data: Sequence[engine.SymbolData],
    ctx: engine.Context,
    now: Callable[[], dt.datetime],
) -> list[dict]:
    """Process ``days`` in order from the event log; append each day's new events; record PROCESSED."""
    events: list[Event] = event_log.read_events()
    done = processed_days()
    out = []
    for t in days:
        if t in done:
            continue
        new = engine.run_day(t, data, events, ctx)
        rec = event_log.append(new, now(), note=f"run {t.isoformat()}")
        events.extend(new)
        entry = {
            "date": t.isoformat(),
            "status": "PROCESSED",
            "events_appended": rec["appended"],
            "code_version": ctx.code_version,
            "run_utc": now().isoformat(),
        }
        jsonio.append(run_log_path(), entry)
        out.append(entry)
    return out


def _download(client: Client, pending: Sequence[dt.date], exclusion, now, out) -> list[dt.date]:
    ready: list[dt.date] = []
    stamp = now()
    if not snapshots.fresh(snapshots.latest("active"), stamp, snapshots.ACTIVE_MAX_AGE_DAYS):
        snapshots.take_active(client, exclusion, stamp)
    saved = grouped.originals()
    cutoff = min(saved) if saved else pending[0]
    delisted = snapshots.latest("delisted")
    if not snapshots.fresh(delisted, stamp, snapshots.DELISTED_MAX_AGE_DAYS):
        snapshots.take_delisted(client, exclusion, cutoff, now())
    split_entry = splits_store.latest()
    if not (split_entry is not None and snapshots.fresh(split_entry, stamp, splits_store.MAX_AGE_DAYS)):
        tickers = set(snapshots.load(snapshots.latest("active"))["tickers"])
        tickers |= {r["ticker"] for r in snapshots.load(snapshots.latest("delisted"))["rows"]}
        splits_store.take(client, cutoff, tickers, exclusion, now())
    for t in pending:
        if t not in grouped.originals():
            snap = snapshot_for(t)
            if snap is None:
                jsonio.append(
                    run_log_path(),
                    {"date": t.isoformat(), "status": "NO_SNAPSHOT", "run_utc": now().isoformat()},
                )
                out(f"{t.isoformat()} NO_SNAPSHOT: no active snapshot dated on or before this day")
                break
            res = grouped.fetch_day(client, t, snapshots.load(snap)["tickers"], snap["file"], exclusion, now)
            if not res.saved:
                jsonio.append(
                    run_log_path(),
                    {"date": t.isoformat(), "status": "DATA_NOT_READY", "run_utc": now().isoformat()},
                )
                out(f"{t.isoformat()} DATA_NOT_READY {','.join(res.failures)}; run again later")
                break
        ready.append(t)
    for t in ready:
        rec = revision.check(client, t, exclusion, now)
        out(
            f"revision check for {t.isoformat()}: {rec.get('result')} "
            f"changed={rec.get('rows_with_any_change')}"
        )
    return ready


def run(
    client_factory: Callable[[], Client] = Client,
    now: Callable[[], dt.datetime] = lambda: dt.datetime.now(dt.UTC).replace(microsecond=0),
    out: Callable[[str], None] = print,
    git: Callable[[], GitState] = git_state,
    latest_closed: Callable[[dt.datetime], dt.date] = sessions.latest_closed,
) -> int:
    try:
        start = load_go_live()
        state = git()
        if state.dirty:
            raise Refused("patterns/ has uncommitted changes; commit them first (section 8)")
        event_log.verify_or_raise()
    except Refused as exc:
        out(f"run refused: {exc}")
        return 6
    except BrokenLog as exc:
        out(f"run refused: event log does not verify: {exc}")
        return 5
    last = latest_closed(now())
    done = processed_days()
    pending = [d for d in sessions.between(start, last) if d not in done] if last >= start else []
    if not pending:
        out("run: nothing to process")
        return 0
    gaps = continuity_gaps(pending[0])
    if gaps is None:
        out("run refused: no saved trading day; run backfill first")
        return 6
    if gaps:
        out(
            f"run refused: {len(gaps)} trading day(s) before {pending[0].isoformat()} are not saved: "
            + ", ".join(d.isoformat() for d in gaps)
            + ". Run backfill for them first."
        )
        return 6
    settings = ops.load()
    exclusion = load_exclusion_list()
    code = 0
    ready: list[dt.date] = []
    try:
        ready = _download(client_factory(), pending, exclusion, now, out)
    except RateLimited as exc:
        out(f"stopped: HTTP 429 during {exc}; nothing was retried.")
        code = 3
    except RequestFailed as exc:
        out(f"stopped: {exc}")
        code = 4
    ready = [d for d in ready if d in grouped.originals()]
    if not ready:
        return code or 0
    active_entry = snapshots.latest("active")
    taken = dt.datetime.fromisoformat(active_entry["taken_utc"]).astimezone(NY).date()
    delisted_rows = (
        snapshots.load(snapshots.latest("delisted"))["rows"] if snapshots.latest("delisted") else []
    )
    dates = market.ticker_dates()
    identity_store.update(dates, snapshots.load(active_entry)["tickers"], taken, delisted_rows, now())
    table = identity_store.load_table()
    missing.write_log(missing.key_dates(dates, table))
    live = {c.symbol for c in rebuild(event_log.read_events()).values() if not c.terminal}
    tickers = member_tickers(ready, settings.universe, exclusion, market.key_index(table)) | live
    data = _market_for(tickers, table)
    ctx = _context(start, settings, state.commit, now, table)
    for entry in apply_days(ready, data, ctx, now):
        out(f"{entry['date']} PROCESSED events_appended={entry['events_appended']}")
    rep = report.build(
        ready[-1], event_log.read_events(), data, ctx, settings.max_risk_pct, report.load_revisions()
    )
    csv_path, md_path = report.write(rep)
    out(f"report {ready[-1].isoformat()}: {csv_path.name}, {md_path.name}; {stage_counts(rep.rows)}")
    return code


# --- replay ----------------------------------------------------------------------------------------


def replay(
    first: dt.date,
    last: dt.date,
    now: Callable[[], dt.datetime] = lambda: dt.datetime.now(dt.UTC).replace(microsecond=0),
    out: Callable[[str], None] = print,
    git: Callable[[], GitState] = git_state,
) -> int:
    days = sessions.between(first, last)
    if not days or days[0] != first:
        out(f"replay refused: {first.isoformat()} is not an XNYS trading day")
        return 2
    saved = grouped.originals()
    absent = [d for d in days if d not in saved]
    if absent:
        out(f"replay refused: {len(absent)} of the days are not saved (first {absent[0].isoformat()})")
        return 2
    try:
        state = git()
    except Refused as exc:
        out(f"replay refused: {exc}")
        return 6
    settings = ops.load()
    exclusion = load_exclusion_list()
    table = identity_store.load_table()
    tickers = member_tickers(days, settings.universe, exclusion, market.key_index(table))
    data = _market_for(tickers, table)
    code_version = state.commit + ("-dirty" if state.dirty else "")
    ctx = _context(first, settings, code_version, now, table)
    events = engine.replay(data, ctx, first, last)
    summary = write_replay(first, last, events, data, ctx, settings, tickers_loaded=len(tickers))
    for d in summary["days"]:
        groups = (*map(str, COUNTED_STAGES), report.TIGHT_GROUP)
        out(f"{d['date']} " + " ".join(f"{g}={d[g]}" for g in groups))
    out(
        f"first day: {summary['first_day_flat_base_created']} Flat Base candidates created, "
        f"{summary['first_day_pocket_pivot_signals']} Pocket Pivot signals (all preexisting)"
    )
    out(f"replay files: data/patterns/{'/'.join(summary['folder'])}/")
    return 0


def write_replay(
    first: dt.date,
    last: dt.date,
    events: Sequence[Event],
    data: Sequence[engine.SymbolData],
    ctx: engine.Context,
    settings: ops.Ops,
    tickers_loaded: int | None = None,
) -> dict:
    folder = ("replay", f"{first.isoformat()}_{last.isoformat()}")
    revisions = report.load_revisions()
    per_day = []
    for d in sessions.between(first, last):
        rep = report.build(d, events, data, ctx, settings.max_risk_pct, revisions, replay=True)
        report.write(rep, folder)
        per_day.append({"date": d.isoformat(), **stage_counts(rep.rows)})
    on_first = [e for e in events if e.bar_date == first]
    summary = {
        "folder": list(folder),
        "first": first.isoformat(),
        "last": last.isoformat(),
        "definition_version": ctx.definitions.version,
        "universe_version": ctx.universe.name,
        "ops_version": ctx.ops_version,
        "code_version": ctx.code_version,
        "tickers_loaded": tickers_loaded,
        "events": len(events),
        "days": per_day,
        "first_day_flat_base_created": sum(
            1 for e in on_first if e.event_type == EventType.CREATED and e.preexisting
        ),
        "first_day_pocket_pivot_signals": sum(
            1 for e in on_first if e.event_type == EventType.SIGNAL and e.preexisting
        ),
        "note": report.REPLAY_NOTE,
    }
    paths.save_text(
        paths.data_path(*folder, "replay_events.jsonl"), "".join(event_log.line_of(e) + "\n" for e in events)
    )
    paths.save_text(paths.data_path(*folder, "summary.json"), jsonio.dumps(summary) + "\n")
    return summary
