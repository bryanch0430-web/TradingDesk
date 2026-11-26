"""patterns command line, step 5 commands (PATTERNS_SPEC.md v0.7 section 10).

Run from patterns/src:  ..\\.venv\\Scripts\\python.exe -m patterns_core.cli <command>

  backfill [--from DATE] [--to DATE] [--dry-run]
      Snapshots (reused when fresh: active 7 days, delisted 30 days), then grouped days OLDEST FIRST
      (the free plan's 2-year window drops one day per day), then splits, the identity table and the
      missing-bar log. Resumable: days already saved are skipped. HTTP 429 stops cleanly (exit 3).
      Defaults: from = first trading day on/after today minus 2 years (New York date), to = the latest
      closed trading day. --dry-run prints the planned requests and time without any request.
      Refuses (exit 2, no request) when --to is a day that has not closed yet, or --from is after --to.
  verify-raw
      Re-hash every file listed in the raw, snapshot and splits manifests.
  revision-check --date T
      Section 3.8 rule 2 for day T (re-fetch T-3 sessions and count revisions).
  verify-events
      Check the event log's hash chain, event ids and integrity records (section 8).
  run
      Forward processing from logs/patterns/go_live.json to the latest closed day (section 10); refuses
      without that file or with uncommitted changes under patterns/.
  replay --from DATE --to DATE
      Detection only from an empty state; lists in data/patterns/replay/<from>_<to>/ (section 10).
  report --date T
      Watchlist for trading day T from the event log: data/patterns/reports/watchlist_T.csv and .md.

Output never contains prices or symbols.
"""

from __future__ import annotations

import argparse
import datetime as dt
import sys
from collections.abc import Callable
from zoneinfo import ZoneInfo

from patterns_core import (
    daily,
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
from patterns_core.massive import SPACING_S, Client, MissingKey, RateLimited, RequestFailed
from patterns_core.state import rebuild
from patterns_core.universe import load_exclusion_list

NY = ZoneInfo("America/New_York")
ACTIVE_PAGES_ESTIMATE = 10  # step 1 probe: CS 6, ADRC 1, OS/NYRS/GDR 1 each
DELISTED_PAGES_ESTIMATE = 10  # at least one page per type; more if many delistings since the cutoff
SPLITS_PAGES_ESTIMATE = 3


def _utcnow() -> dt.datetime:
    return dt.datetime.now(dt.UTC).replace(microsecond=0)


def latest_closed(now_utc: dt.datetime) -> dt.date:
    return sessions.latest_closed(now_utc)


def default_first(now_utc: dt.datetime) -> dt.date:
    today = now_utc.astimezone(NY).date()
    try:
        two_years = today.replace(year=today.year - 2)
    except ValueError:  # 29 February
        two_years = today.replace(year=today.year - 2, day=28)
    return sessions.between(two_years, two_years + dt.timedelta(days=10))[0]


def plan(first: dt.date, last: dt.date, now_utc: dt.datetime) -> dict:
    days = sessions.between(first, last)
    saved = grouped.originals()
    todo = [d for d in days if d not in saved]
    active_fresh = snapshots.fresh(snapshots.latest("active"), now_utc, snapshots.ACTIVE_MAX_AGE_DAYS)
    delisted = snapshots.latest("delisted")
    delisted_fresh = (
        snapshots.fresh(delisted, now_utc, snapshots.DELISTED_MAX_AGE_DAYS)
        and dt.date.fromisoformat(delisted["cutoff"]) <= first
    )
    split_entry = splits_store.latest()
    splits_fresh = (
        split_entry is not None
        and snapshots.fresh(split_entry, now_utc, splits_store.MAX_AGE_DAYS)
        and dt.date.fromisoformat(split_entry["cutoff"]) <= first
    )
    requests_ = (
        len(todo)
        + (0 if active_fresh else ACTIVE_PAGES_ESTIMATE)
        + (0 if delisted_fresh else DELISTED_PAGES_ESTIMATE)
        + (0 if splits_fresh else SPLITS_PAGES_ESTIMATE)
    )
    return {
        "first": first.isoformat(),
        "last": last.isoformat(),
        "sessions_in_range": len(days),
        "already_saved": len(days) - len(todo),
        "grouped_requests": len(todo),
        "active_snapshot_requests": 0 if active_fresh else f"~{ACTIVE_PAGES_ESTIMATE}",
        "delisted_snapshot_requests": 0
        if delisted_fresh
        else f">={DELISTED_PAGES_ESTIMATE // 2}, ~{DELISTED_PAGES_ESTIMATE}",
        "splits_requests": 0 if splits_fresh else f"~{SPLITS_PAGES_ESTIMATE}",
        "estimated_requests": requests_,
        "estimated_minutes": (requests_ * SPACING_S + 59) // 60,
        "todo_days": todo,
    }


def backfill(
    client: Client,
    first: dt.date,
    last: dt.date,
    now: Callable[[], dt.datetime] = _utcnow,
    out: Callable[[str], None] = print,
) -> int:
    exclusion = load_exclusion_list()
    label = "start"
    try:
        stamp = now()
        active_entry = snapshots.latest("active")
        if not snapshots.fresh(active_entry, stamp, snapshots.ACTIVE_MAX_AGE_DAYS):
            label = "active snapshot"
            active_entry = snapshots.take_active(client, exclusion, stamp)
        out(f"active snapshot {active_entry['file']}: {active_entry['rows']} tickers")
        # spec 3.1: only delistings after the earliest local bar matter
        cutoff = min([first, *grouped.originals().keys()])
        delisted_entry = snapshots.latest("delisted")
        if not (
            snapshots.fresh(delisted_entry, stamp, snapshots.DELISTED_MAX_AGE_DAYS)
            and dt.date.fromisoformat(delisted_entry["cutoff"]) <= cutoff
        ):
            label = "delisted snapshot"
            delisted_entry = snapshots.take_delisted(client, exclusion, cutoff, now())
        out(f"delisted snapshot {delisted_entry['file']}: {delisted_entry['rows']} rows")
        active = snapshots.load(active_entry)["tickers"]
        saved = grouped.originals()
        for day in sessions.between(first, last):
            if day in saved:
                continue
            label = f"grouped {day.isoformat()}"
            res = grouped.fetch_day(client, day, active, active_entry["file"], exclusion, now)
            if res.saved:
                out(f"{day.isoformat()} saved rows_kept={res.rows_kept} api_status={res.api_status}")
            else:
                out(f"{day.isoformat()} DATA_NOT_READY {','.join(res.failures)}")
        split_entry = splits_store.latest()
        if not (
            split_entry is not None
            and snapshots.fresh(split_entry, stamp, splits_store.MAX_AGE_DAYS)
            and dt.date.fromisoformat(split_entry["cutoff"]) <= first
        ):
            label = "splits"
            delisted_tickers = {r["ticker"] for r in snapshots.load(delisted_entry)["rows"]}
            split_entry = splits_store.take(client, first, set(active) | delisted_tickers, exclusion, now())
        out(f"splits {split_entry['file']}: {split_entry['rows']} rows")
    except RateLimited as exc:
        out(f"stopped: HTTP 429 during {exc}; nothing was retried. Run backfill again later to resume.")
        return 3
    except RequestFailed as exc:
        out(f"stopped: request failed during {label}: {exc}")
        return 4
    dates = market.ticker_dates()
    taken = dt.datetime.fromisoformat(active_entry["taken_utc"]).astimezone(NY).date()
    ident = identity_store.update(dates, active, taken, snapshots.load(delisted_entry)["rows"], now())
    out(f"identity table: {ident}")
    by_key = missing.key_dates(dates, identity_store.load_table())
    total_missing = missing.write_log(by_key)
    saved = grouped.originals()
    if saved:
        out(f"saved trading days: {len(saved)} ({min(saved).isoformat()} .. {max(saved).isoformat()})")
        kept = [int(e["rows_kept"]) for e in saved.values()]
        out(f"rows kept per day: min={min(kept)} max={max(kept)}")
        out(f"missing bars logged: {total_missing}")
        out(f"missing-bar window stats: {missing.window_stats(by_key, max(saved))}")
    return 0


def verify_raw(out: Callable[[str], None] = print) -> int:
    checked = bad = 0
    sources = (
        (grouped.manifest_path(), lambda e: paths.data_path(*e["file"].split("/"))),
        (snapshots.manifest_path(), lambda e: paths.data_path("snapshots", e["file"])),
        (splits_store.manifest_path(), lambda e: paths.data_path("splits", e["file"])),
    )
    for manifest, locate in sources:
        for entry in jsonio.read_lines(manifest):
            checked += 1
            target = locate(entry)
            if not target.exists():
                bad += 1
                out(f"MISSING {entry['file']}")
            elif jsonio.sha256(paths.load_bytes(target)) != entry["sha256"]:
                bad += 1
                out(f"MISMATCH {entry['file']}")
    out(f"verify-raw: {checked} files checked, {bad} problems")
    return 1 if bad else 0


def verify_events(out: Callable[[str], None] = print) -> int:
    v = event_log.verify()
    out(
        f"verify-events: {v.lines} lines, ok={v.ok}, manifest entries={v.manifest_entries}, "
        f"unrecorded tail={v.unrecorded_tail}" + (f", problem: {v.problem}" if v.problem else "")
    )
    return 0 if v.ok else 1


def report_day(day: dt.date, out: Callable[[str], None] = print) -> int:
    if not sessions.is_session(day):
        out(f"{day.isoformat()} is not an XNYS trading day")
        return 2
    settings = ops.load()
    try:
        events = event_log.read_events()
    except BrokenLog as exc:
        out(f"event log does not verify: {exc}")
        return 5
    live = [c for c in rebuild(e for e in events if e.bar_date <= day).values() if not c.terminal]
    tickers = {c.symbol for c in live}
    data = (
        market.build_market(
            identity_store.load_table(), splits_store.load_rows(splits_store.latest()), tickers
        )
        if tickers
        else []
    )
    ctx = engine.Context(
        definitions.load(),
        settings.universe,
        start=day,
        exclusion=load_exclusion_list(),
        enabled_patterns=settings.enabled_patterns,
        ops_version=settings.version,
    )
    rep = report.build(day, events, data, ctx, settings.max_risk_pct, report.load_revisions())
    csv_path, md_path = report.write(rep)
    out(f"report {day.isoformat()}: {csv_path.name}, {md_path.name}")
    return 0


def main(
    argv: list[str] | None = None,
    client_factory: Callable[[], Client] = Client,
    now: Callable[[], dt.datetime] = _utcnow,
) -> int:
    ap = argparse.ArgumentParser(prog="patterns_core.cli")
    sub = ap.add_subparsers(dest="command", required=True)
    b = sub.add_parser("backfill")
    b.add_argument("--from", dest="first", type=dt.date.fromisoformat)
    b.add_argument("--to", dest="last", type=dt.date.fromisoformat)
    b.add_argument("--dry-run", action="store_true")
    sub.add_parser("verify-raw")
    r = sub.add_parser("revision-check")
    r.add_argument("--date", required=True, type=dt.date.fromisoformat)
    sub.add_parser("verify-events")
    sub.add_parser("run")
    rr = sub.add_parser("replay")
    rr.add_argument("--from", dest="first", required=True, type=dt.date.fromisoformat)
    rr.add_argument("--to", dest="last", required=True, type=dt.date.fromisoformat)
    rp = sub.add_parser("report")
    rp.add_argument("--date", required=True, type=dt.date.fromisoformat)
    args = ap.parse_args(argv)

    if args.command == "verify-raw":
        return verify_raw()
    if args.command == "verify-events":
        return verify_events()
    if args.command == "report":
        return report_day(args.date)
    if args.command == "replay":
        return daily.replay(args.first, args.last)
    if args.command == "run":
        try:
            return daily.run(client_factory)
        except MissingKey as exc:
            print(str(exc))
            return 2
    now_utc = now()
    try:
        if args.command == "backfill":
            first = args.first or default_first(now_utc)
            last = args.last or latest_closed(now_utc)
            closed = latest_closed(now_utc)
            if last > closed:  # the free plan answers 403 for a day that has not closed yet
                print(
                    f"backfill refused: {last.isoformat()} has not closed yet (latest closed trading day: "
                    f"{closed.isoformat()}); nothing was requested."
                )
                return 2
            if first > last:
                print(f"backfill refused: --from {first.isoformat()} is after --to {last.isoformat()}")
                return 2
            if args.dry_run:
                p = plan(first, last, now_utc)
                todo = p.pop("todo_days")
                for k, v in p.items():
                    print(f"{k}: {v}")
                print(f"first/last day to fetch: {todo[0] if todo else '-'} / {todo[-1] if todo else '-'}")
                return 0
            return backfill(client_factory(), first, last)
        if args.command == "revision-check":
            rec = revision.check(client_factory(), args.date, load_exclusion_list(), _utcnow)
            print(jsonio.dumps(rec))
            return 0
    except MissingKey as exc:
        print(str(exc))
        return 2
    except RateLimited as exc:
        print(f"stopped: HTTP 429 during {exc}; nothing was retried.")
        return 3
    except RequestFailed as exc:
        print(f"stopped: {exc}")
        return 4
    return 2


if __name__ == "__main__":
    sys.exit(main())
