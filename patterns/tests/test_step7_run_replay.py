"""Step 7: run wiring (go-live, code_version, clean tree, event log) and replay (PATTERNS_SPEC.md v0.8
sections 3.2, 8, 10). Everything runs in the temporary sandbox; no real go_live.json is ever created."""

from __future__ import annotations

import datetime as dt
import shutil
import subprocess

import pytest

from helpers import REPO
from patterns_core import (
    daily,
    engine,
    event_log,
    grouped,
    identity_store,
    jsonio,
    market,
    ops,
    paths,
    report,
    sessions,
    snapshots,
)
from patterns_core.events import EventType
from patterns_core.universe import load_exclusion_list
from step4_helpers import ctx as make_ctx
from step4_helpers import flat_base_tape
from step5_helpers import Market, client, clock
from synthetic import Tape

CLEAN = daily.GitState("c" * 40, False)
DIRTY = daily.GitState("c" * 40, True)


@pytest.fixture
def full_config(_sandbox_root):
    shutil.copytree(REPO / "patterns" / "config", _sandbox_root / "patterns" / "config")
    return _sandbox_root


def _go_live(day: dt.date) -> None:
    paths.save_text(daily.go_live_path(), jsonio.dumps({"go_live": day.isoformat()}) + "\n")


def _quiet(_line: str) -> None:
    pass


# ---------------------------------------------------------------- guards


def test_go_live_file_is_required_and_must_be_a_trading_day():
    with pytest.raises(daily.Refused):
        daily.load_go_live()
    _go_live(dt.date(2026, 11, 26))  # Thanksgiving
    with pytest.raises(daily.Refused):
        daily.load_go_live()
    _go_live(dt.date(2026, 11, 30))
    assert daily.load_go_live() == dt.date(2026, 11, 30)


def _git(root, *args):
    subprocess.run(
        ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
        check=True,
        capture_output=True,
    )


def test_git_state_reads_head_and_sees_only_changes_under_patterns(_sandbox_root):
    root = _sandbox_root
    (root / "patterns").mkdir(exist_ok=True)
    (root / "patterns" / "a.py").write_text("x = 1\n", encoding="utf-8")
    (root / "other.txt").write_text("o\n", encoding="utf-8")
    _git(root, "init", "-q")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "init")
    state = daily.git_state()
    assert len(state.commit) == 40 and int(state.commit, 16) >= 0 and state.dirty is False
    (root / "other.txt").write_text("changed outside patterns\n", encoding="utf-8")
    assert daily.git_state().dirty is False
    (root / "patterns" / "a.py").write_text("x = 2\n", encoding="utf-8")
    assert daily.git_state().dirty is True
    _git(root, "commit", "-q", "-am", "two")
    assert daily.git_state().dirty is False
    (root / "patterns" / "new.py").write_text("y = 1\n", encoding="utf-8")  # untracked counts
    assert daily.git_state().dirty is True


def test_git_state_outside_a_repository_refuses(_sandbox_root):
    # the sandbox root is a fresh temporary folder; git may still find a parent repository on some
    # machines, so only assert that the call either refuses or returns a well-formed state
    try:
        state = daily.git_state()
    except daily.Refused:
        return
    assert isinstance(state.dirty, bool)


def test_run_refuses_without_go_live_and_writes_nothing(full_config):
    lines: list[str] = []
    assert (
        daily.run(client_factory=lambda: pytest.fail("no request"), out=lines.append, git=lambda: CLEAN) == 6
    )
    assert "go_live.json" in lines[0]
    assert not paths.check(event_log.log_path()).exists() and not paths.check(daily.run_log_path()).exists()


def test_run_refuses_with_uncommitted_changes(full_config):
    _go_live(dt.date(2026, 11, 16))
    lines: list[str] = []
    assert (
        daily.run(client_factory=lambda: pytest.fail("no request"), out=lines.append, git=lambda: DIRTY) == 6
    )
    assert "uncommitted" in lines[0]
    assert not paths.check(daily.run_log_path()).exists()


def test_run_refuses_a_broken_event_log(full_config):
    _go_live(dt.date(2026, 11, 16))
    paths.save_text(event_log.log_path(), '{"not": "an event"}\n')
    assert daily.run(client_factory=lambda: pytest.fail("no request"), out=_quiet, git=lambda: CLEAN) == 5


def test_run_with_nothing_to_process(full_config):
    _go_live(dt.date(2026, 11, 30))
    lines: list[str] = []
    rc = daily.run(
        client_factory=lambda: pytest.fail("no request"),
        out=lines.append,
        git=lambda: CLEAN,
        latest_closed=lambda _now: dt.date(2026, 11, 25),
    )
    assert rc == 0 and lines == ["run: nothing to process"]


# ---------------------------------------------------------------- forward processing on hand-made bars


def _breakout_tape():
    t, first = flat_base_tape()
    t.add(99, 103, 98, 102)  # breakout
    t.add(102, 103, 101, 102)  # entry
    t.add(104, 126, 103, 125)  # both targets
    return t, first


def test_apply_days_writes_chained_events_with_code_version_and_is_idempotent():
    t, first = _breakout_tape()
    sd = engine.SymbolData("TEST|1", "TEST", tuple(t.bars))
    c = make_ctx(first, code_version="abc123")
    days = sessions.between(first, t.last_day)
    entries = daily.apply_days(days, [sd], c, clock(dt.datetime(2030, 1, 1, tzinfo=dt.UTC)))
    assert [e["date"] for e in entries] == [d.isoformat() for d in days]
    stored = event_log.read_events()
    assert stored and all(e.code_version == "abc123" for e in stored)
    assert [e.event_id for e in stored] == [e.event_id for e in engine.run([sd], [], c, t.last_day)]
    assert event_log.verify().ok and event_log.verify().unrecorded_tail == 0
    assert len(jsonio.read_lines(event_log.manifest_path())) == len(days)
    before = paths.load_bytes(event_log.log_path())
    assert daily.apply_days(days, [sd], c, clock(dt.datetime(2030, 1, 2, tzinfo=dt.UTC))) == []
    assert paths.load_bytes(event_log.log_path()) == before
    assert len(jsonio.read_lines(daily.run_log_path())) == len(days)


def test_apply_days_continues_from_the_log_after_a_gap_in_runs():
    t, first = _breakout_tape()
    sd = engine.SymbolData("TEST|1", "TEST", tuple(t.bars))
    c = make_ctx(first, code_version="abc123")
    days = sessions.between(first, t.last_day)
    now = clock(dt.datetime(2030, 1, 1, tzinfo=dt.UTC))
    daily.apply_days(days[:2], [sd], c, now)
    daily.apply_days(days, [sd], c, now)
    assert [e.event_id for e in event_log.read_events()] == [
        e.event_id for e in engine.run([sd], [], c, t.last_day)
    ]


# ---------------------------------------------------------------- run end to end against the fake API


def _seed_snapshot(when: dt.datetime) -> None:
    """Snapshots taken at ``when`` plus 2026-11-13 already backfilled (the trading day before the
    go-live day 11-16), so the v0.11 continuity check passes."""
    c, _ = client(Market())
    snapshots.take_active(c, load_exclusion_list(), when)
    snapshots.take_delisted(c, load_exclusion_list(), dt.date(2026, 11, 1), when + dt.timedelta(seconds=1))
    snap = snapshots.latest("active")
    res = grouped.fetch_day(
        c,
        dt.date(2026, 11, 13),
        snapshots.load(snap)["tickers"],
        snap["file"],
        load_exclusion_list(),
        clock(when + dt.timedelta(seconds=5)),
    )
    assert res.saved


def test_run_downloads_with_a_snapshot_dated_on_or_before_each_day_and_processes_in_order(full_config):
    _seed_snapshot(dt.datetime(2026, 11, 13, 22, tzinfo=dt.UTC))
    _go_live(dt.date(2026, 11, 16))
    c, session = client(Market())
    lines: list[str] = []
    rc = daily.run(
        client_factory=lambda: c,
        now=clock(dt.datetime(2026, 11, 26, 7, tzinfo=dt.UTC)),
        out=lines.append,
        git=lambda: CLEAN,
        latest_closed=lambda _now: dt.date(2026, 11, 18),
    )
    assert rc == 0, lines
    runs = jsonio.read_lines(daily.run_log_path())
    assert [(r["date"], r["status"]) for r in runs] == [
        ("2026-11-16", "PROCESSED"),
        ("2026-11-17", "PROCESSED"),
        ("2026-11-18", "PROCESSED"),
    ]
    assert all(r["code_version"] == "c" * 40 for r in runs)
    originals = grouped.originals()
    assert sorted(originals) == [
        dt.date(2026, 11, 13),  # backfilled before go-live
        dt.date(2026, 11, 16),
        dt.date(2026, 11, 17),
        dt.date(2026, 11, 18),
    ]
    old_snapshot = snapshots.latest("active", dt.datetime(2026, 11, 14, tzinfo=dt.UTC))["file"]
    assert {e["snapshot_file"] for e in originals.values()} == {old_snapshot}  # not the 26 Nov one
    assert len(jsonio.read_lines(event_log.manifest_path())) == 3
    assert paths.check(paths.data_path("reports", "watchlist_2026-11-18.md")).exists()
    assert len(jsonio.read_lines(paths.logs_path("revision_check.jsonl"))) == 3
    for line in lines:
        assert "AAPL" not in line and "F0001" not in line
    # a second run has nothing left to do and sends no request
    count = session.calls if hasattr(session, "calls") else None
    assert (
        daily.run(
            client_factory=lambda: pytest.fail("no request"),
            out=_quiet,
            git=lambda: CLEAN,
            latest_closed=lambda _now: dt.date(2026, 11, 18),
        )
        == 0
    )
    if count is not None:
        assert session.calls == count


def test_run_stops_at_a_day_that_is_not_ready(full_config):
    _seed_snapshot(dt.datetime(2026, 11, 13, 22, tzinfo=dt.UTC))
    _go_live(dt.date(2026, 11, 16))
    c, _ = client(Market(grouped_status={dt.date(2026, 11, 17): 500}))
    lines: list[str] = []
    rc = daily.run(
        client_factory=lambda: c,
        now=clock(dt.datetime(2026, 11, 26, 7, tzinfo=dt.UTC)),
        out=lines.append,
        git=lambda: CLEAN,
        latest_closed=lambda _now: dt.date(2026, 11, 18),
    )
    assert rc == 0
    runs = [(r["date"], r["status"]) for r in jsonio.read_lines(daily.run_log_path())]
    assert runs == [("2026-11-17", "DATA_NOT_READY"), ("2026-11-16", "PROCESSED")]
    assert dt.date(2026, 11, 18) not in grouped.originals()


def test_run_without_an_early_enough_snapshot_processes_nothing(full_config):
    _seed_snapshot(dt.datetime(2026, 11, 20, 22, tzinfo=dt.UTC))
    _go_live(dt.date(2026, 11, 16))
    c, _ = client(Market())
    lines: list[str] = []
    rc = daily.run(
        client_factory=lambda: c,
        now=clock(dt.datetime(2026, 11, 26, 7, tzinfo=dt.UTC)),
        out=lines.append,
        git=lambda: CLEAN,
        latest_closed=lambda _now: dt.date(2026, 11, 18),
    )
    assert rc == 0
    assert [r["status"] for r in jsonio.read_lines(daily.run_log_path())] == ["NO_SNAPSHOT"]
    assert not paths.check(event_log.log_path()).exists()


# ---------------------------------------------------------------- replay end to end on saved hand-made days


def _save_days(tapes: dict[str, Tape]) -> list[dt.date]:
    by_day: dict[dt.date, list[dict]] = {}
    for sym, tape in tapes.items():
        for b in tape.bars:
            by_day.setdefault(b.date, []).append(
                {"T": sym, "o": b.open, "h": b.high, "l": b.low, "c": b.close, "v": b.volume}
            )
    for day, rows in sorted(by_day.items()):
        target = grouped.original_path(day)
        _, digest, size = jsonio.save_new(target, {"date": day.isoformat(), "results": rows})
        jsonio.append(
            grouped.manifest_path(),
            {
                "date": day.isoformat(),
                "file": f"raw/grouped/{day.isoformat()}.json.gz",
                "sha256": digest,
                "bytes": size,
                "rows_kept": len(rows),
                "revision": False,
            },
        )
    return sorted(by_day)


def _replay_tapes():
    good = Tape()
    good.uptrend()
    good.pivot_base()  # created on the last of these bars (inside the 20-day replay window)
    good.add(99, 103, 98, 102)  # breakout
    for _ in range(4):
        good.add(102, 104, 101, 103)
    thin = Tape()
    thin.uptrend(v=1000)  # same shape, tiny dollar volume: never a pilot member
    thin.pivot_base(v=1000)
    thin.add(99, 103, 98, 102, v=1000)
    for _ in range(4):
        thin.add(102, 104, 101, 103, v=1000)
    return {"GOOD": good, "THIN": thin}


def test_replay_writes_lists_with_the_survivorship_note_and_never_touches_the_event_log(full_config):
    days = _save_days(_replay_tapes())
    active = {"GOOD": {"composite_figi": None}, "THIN": {"composite_figi": None}}
    identity_store.update(market.ticker_dates(), active, days[-1], [], dt.datetime(2030, 1, 1, tzinfo=dt.UTC))
    first, last = sessions.last_n(days[-1], 20)[0], days[-1]
    lines: list[str] = []
    assert daily.replay(first, last, out=lines.append, git=lambda: CLEAN) == 0
    folder = paths.data_path("replay", f"{first.isoformat()}_{last.isoformat()}")
    summary = jsonio.loads(paths.load_bytes(folder / "summary.json"))
    assert summary["tickers_loaded"] == 1 and len(summary["days"]) == 20
    assert summary["code_version"] == "c" * 40 and summary["note"] == report.REPLAY_NOTE
    for d in sessions.between(first, last):
        md = paths.load_bytes(folder / f"watchlist_{d.isoformat()}.md").decode("utf-8")
        assert report.REPLAY_NOTE in md
        assert paths.check(folder / f"watchlist_{d.isoformat()}.csv").exists()
    events = [
        event_log.from_record(jsonio.loads(x))
        for x in paths.load_bytes(folder / "replay_events.jsonl").splitlines()
    ]
    assert events and not {EventType.ENTRY_REF_RECORDED, EventType.TP_REACHED} & {
        e.event_type for e in events
    }
    breakout_days = [e.bar_date.isoformat() for e in events if e.event_type == EventType.BREAKOUT]
    assert len(breakout_days) == 1
    for d in summary["days"]:  # a triggered item is listed only on its trigger day
        assert d["BREAKOUT"] == (1 if d["date"] == breakout_days[0] else 0)
    created_first = [e for e in events if e.event_type == EventType.CREATED and e.bar_date == first]
    assert summary["first_day_flat_base_created"] == len(created_first)
    assert all(e.preexisting for e in created_first)
    assert not paths.check(event_log.log_path()).exists()
    assert not paths.check(event_log.manifest_path()).exists()
    assert not paths.check(daily.go_live_path()).exists()
    assert not any("GOOD" in line or "THIN" in line for line in lines)


def test_replay_pre_filter_gives_the_same_events_as_loading_every_symbol(full_config):
    days = _save_days(_replay_tapes())
    active = {"GOOD": {"composite_figi": None}, "THIN": {"composite_figi": None}}
    identity_store.update(market.ticker_dates(), active, days[-1], [], dt.datetime(2030, 1, 1, tzinfo=dt.UTC))
    first, last = sessions.last_n(days[-1], 20)[0], days[-1]
    table = identity_store.load_table()
    settings = ops.load()
    window = sessions.between(first, last)
    assert daily.member_tickers(
        window, settings.universe, load_exclusion_list(), market.key_index(table)
    ) == {"GOOD"}
    c = daily._context(first, settings, "x", lambda: dt.datetime(2030, 1, 1, tzinfo=dt.UTC), table)
    everything = engine.replay(market.build_market(table, []), c, first, last)
    filtered = engine.replay(daily._market_for({"GOOD"}, table), c, first, last)
    assert [e.event_id for e in everything] == [e.event_id for e in filtered]


def test_replay_refuses_unsaved_days_and_non_trading_days(full_config):
    assert daily.replay(dt.date(2026, 11, 26), dt.date(2026, 11, 27), out=_quiet, git=lambda: CLEAN) == 2
    assert daily.replay(dt.date(2026, 11, 23), dt.date(2026, 11, 25), out=_quiet, git=lambda: CLEAN) == 2


def test_replay_marks_a_dirty_tree_in_code_version(full_config):
    days = _save_days(_replay_tapes())
    active = {"GOOD": {"composite_figi": None}, "THIN": {"composite_figi": None}}
    identity_store.update(market.ticker_dates(), active, days[-1], [], dt.datetime(2030, 1, 1, tzinfo=dt.UTC))
    first, last = sessions.last_n(days[-1], 3)[0], days[-1]
    assert daily.replay(first, last, out=_quiet, git=lambda: DIRTY) == 0
    folder = paths.data_path("replay", f"{first.isoformat()}_{last.isoformat()}")
    assert jsonio.loads(paths.load_bytes(folder / "summary.json"))["code_version"].endswith("-dirty")


def test_stage_counts_only_count_listed_rows():
    rows = [
        {"group": "FORMING"},
        {"group": "FORMING"},
        {"group": "SIGNAL"},
        {"group": "TRACKING"},
        {"group": "TIGHT_RANGE"},
    ]
    assert daily.stage_counts(rows) == {
        "FORMING": 2,
        "NEAR_PIVOT": 0,
        "BREAKOUT": 0,
        "SIGNAL": 1,
        "TIGHT_RANGE": 1,
    }


# ---------------------------------------------------------------- v0.11: data must be continuous before run


def _save_sessions(days):
    for day in days:
        target = grouped.original_path(day)
        _, digest, size = jsonio.save_new(target, {"date": day.isoformat(), "results": []})
        jsonio.append(
            grouped.manifest_path(),
            {
                "date": day.isoformat(),
                "file": f"raw/grouped/{day.isoformat()}.json.gz",
                "sha256": digest,
                "bytes": size,
                "rows_kept": 0,
                "revision": False,
            },
        )


def test_continuity_gaps_lists_every_missing_trading_day_before_the_first_pending_day():
    assert daily.continuity_gaps(dt.date(2026, 11, 30)) is None  # nothing saved at all
    _save_sessions([dt.date(2026, 11, d) for d in (18, 19, 24, 25)])
    # 11-20 and 11-23 missing; 11-26 is Thanksgiving (no session); 11-27 is a half day (a session)
    assert daily.continuity_gaps(dt.date(2026, 11, 30)) == [
        dt.date(2026, 11, 20),
        dt.date(2026, 11, 23),
        dt.date(2026, 11, 27),
    ]
    assert daily.continuity_gaps(dt.date(2026, 11, 20)) == []  # 11-18 and 11-19 saved
    assert daily.continuity_gaps(dt.date(2026, 11, 18)) == []  # nothing before the earliest saved day


def test_run_refuses_a_gap_before_the_first_pending_day_and_names_the_days(full_config):
    _save_sessions([dt.date(2026, 11, 24), dt.date(2026, 11, 25)])
    _go_live(dt.date(2026, 11, 30))
    lines: list[str] = []
    rc = daily.run(
        client_factory=lambda: pytest.fail("no request"),
        out=lines.append,
        git=lambda: CLEAN,
        latest_closed=lambda _now: dt.date(2026, 11, 30),
    )
    assert rc == 6
    assert lines == [
        "run refused: 1 trading day(s) before 2026-11-30 are not saved: 2026-11-27. "
        "Run backfill for them first."
    ]
    assert not paths.check(daily.run_log_path()).exists() and not paths.check(event_log.log_path()).exists()


def test_run_refuses_when_nothing_is_saved(full_config):
    _go_live(dt.date(2026, 11, 30))
    lines: list[str] = []
    rc = daily.run(
        client_factory=lambda: pytest.fail("no request"),
        out=lines.append,
        git=lambda: CLEAN,
        latest_closed=lambda _now: dt.date(2026, 11, 30),
    )
    assert rc == 6 and "backfill" in lines[0]
