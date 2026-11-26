"""Step 6: event log file, hash chain, integrity record, operating settings and the watchlist report
(PATTERNS_SPEC.md v0.7 sections 7, 8, 9.3, 10 and 11). Hand-made bars only."""

from __future__ import annotations

import dataclasses
import datetime as dt
import shutil
from decimal import Decimal as D

import pytest

from helpers import REPO
from patterns_core import cli, engine, event_log, jsonio, ops, paths, report, sessions
from patterns_core.bars import Split
from patterns_core.event_log import BrokenLog
from patterns_core.events import EventType, Pattern, Stage
from patterns_core.state import rebuild
from step4_helpers import ctx, flat_base_tape, of_type, run_tape
from synthetic import Tape

NOW = dt.datetime(2030, 1, 2, tzinfo=dt.UTC)


def _scenario(splits_after_entry: bool = False):
    """Flat Base -> breakout -> entry -> both targets; optionally a 2-for-1 split after the entry."""
    t, first = flat_base_tape()
    t.add(99, 103, 98, 102)  # breakout
    t.add(102, 103, 101, 102)  # entry
    splits = ()
    if splits_after_entry:
        split_day = t.add("51", "52", "50.5", "51.5")
        splits = (Split(split_day, D(1), D(2)),)
    else:
        t.add(104, 126, 103, 125)  # both targets on one bar
    return t, first, splits


def _events(**kw):
    t, first, splits = _scenario(**kw)
    return run_tape(t, first, splits=splits), t, first, splits


def _lines() -> list[bytes]:
    data = paths.load_bytes(event_log.log_path())
    return data[:-1].split(b"\n")


def _rewrite(lines: list[bytes]) -> None:
    paths.save_text(event_log.log_path(), b"".join(x + b"\n" for x in lines).decode("utf-8"))


# ---------------------------------------------------------------- serialisation


@pytest.mark.parametrize("split", [False, True])
def test_every_event_round_trips_exactly(split):
    ev, *_ = _events(splits_after_entry=split)
    assert ev and len({e.event_type for e in ev}) >= 4
    for e in ev:
        rec = event_log.to_record(e)
        assert event_log.from_record(jsonio.loads(jsonio.dumps(rec))) == e
    if split:
        assert of_type(ev, EventType.SPLIT_RESCALE)


def test_decimals_and_times_are_stored_as_strings():
    ev, *_ = _events()
    rec = event_log.to_record(of_type(ev, EventType.ENTRY_REF_RECORDED)[0])
    assert rec["entry_ref"] == "102.0000" and rec["written_at"].endswith("+00:00")
    assert rec["bar_date"].count("-") == 2 and isinstance(rec["late"], bool)


def test_unknown_fields_are_refused():
    ev, *_ = _events()
    rec = event_log.to_record(ev[0]) | {"surprise": 1}
    with pytest.raises(ValueError):
        event_log.from_record(rec)


# ---------------------------------------------------------------- file and hash chain


def test_log_path_is_inside_data_patterns(_sandbox_root):
    assert event_log.log_path() == (_sandbox_root / "data" / "patterns" / "events" / "pattern_events.jsonl")
    assert event_log.manifest_path() == (_sandbox_root / "logs" / "patterns" / "event_log_manifest.jsonl")


def test_append_chains_every_line_and_records_integrity():
    ev, *_ = _events()
    rec = event_log.append(ev, NOW)
    lines = _lines()
    assert len(lines) == len(ev) == rec["lines"] == rec["appended"]
    prev = None
    for raw in lines:
        assert jsonio.loads(raw)["prev_hash"] == prev
        prev = event_log.line_hash(raw)
    assert rec["last_line_sha256"] == prev
    assert rec["sha256"] == jsonio.sha256(paths.load_bytes(event_log.log_path()))
    v = event_log.verify()
    assert (v.ok, v.lines, v.last_hash, v.manifest_entries, v.unrecorded_tail) == (True, len(ev), prev, 1, 0)
    stored = event_log.read_events()
    assert [e.event_id for e in stored] == [e.event_id for e in ev]
    assert [dataclasses.replace(e, prev_hash=None) for e in stored] == ev


def test_same_events_twice_leave_the_log_unchanged():
    ev, *_ = _events()
    event_log.append(ev, NOW)
    before = paths.load_bytes(event_log.log_path())
    rec = event_log.append(ev, NOW)
    assert paths.load_bytes(event_log.log_path()) == before
    assert (rec["appended"], rec["skipped_existing"]) == (0, len(ev))
    assert len(jsonio.read_lines(event_log.manifest_path())) == 2  # one integrity record per execution


def test_day_by_day_from_the_log_equals_one_pass_and_rerunning_a_day_changes_nothing():
    t, first, splits = _scenario()
    sd = engine.SymbolData("TEST|1", "TEST", tuple(t.bars), splits)
    c = ctx(first)
    for day in sessions.between(first, t.last_day):
        event_log.append(engine.run_day(day, [sd], event_log.read_events(), c), NOW, note=day.isoformat())
    stored = event_log.read_events()
    assert [e.event_id for e in stored] == [e.event_id for e in engine.run([sd], [], c, t.last_day)]
    before = paths.load_bytes(event_log.log_path())
    event_log.append(engine.run_day(t.last_day, [sd], stored, c), NOW)
    assert paths.load_bytes(event_log.log_path()) == before
    assert event_log.verify().ok


def _tamper_value(lines, i):
    rec = jsonio.loads(lines[i])
    rec["stop_loss"] = "1.0000"
    lines[i] = jsonio.dumps(rec).encode("utf-8")


@pytest.mark.parametrize(
    ("damage", "expect"),
    [
        (lambda ls: _tamper_value(ls, 1), "line 3: prev_hash"),
        (
            lambda ls: _tamper_value(ls, len(ls) - 1),
            "manifest line 1",
        ),  # last line: only the manifest sees it
        (lambda ls: ls.pop(1), "line 2: prev_hash"),
        (lambda ls: ls.insert(1, ls[1]), "line 3: prev_hash"),  # duplicated line 2
        (lambda ls: ls.__setitem__(slice(0, 2), [ls[1], ls[0]]), "line 1: prev_hash"),
        (lambda ls: ls.pop(), "manifest line 1: records"),
        (lambda ls: ls.__setitem__(0, ls[0].replace(b'"detail":""', b'"detail":"X"', 1)), "line 1: event_id"),
    ],
)
def test_damage_is_detected_and_append_refuses(damage, expect):
    ev, *_ = _events()
    event_log.append(ev, NOW)
    lines = _lines()
    damage(lines)
    _rewrite(lines)
    damaged = paths.load_bytes(event_log.log_path())
    v = event_log.verify()
    assert not v.ok and v.problem.startswith(expect), v.problem
    with pytest.raises(BrokenLog):
        event_log.append(ev, NOW)
    with pytest.raises(BrokenLog):
        event_log.read_events()
    assert paths.load_bytes(event_log.log_path()) == damaged
    assert cli.verify_events(out=lambda _: None) == 1


def test_non_canonical_line_is_an_error():
    ev, *_ = _events()
    event_log.append(ev[:1], NOW)
    raw = _lines()[0]
    _rewrite([raw.replace(b",", b", ", 1)])
    assert "canonical" in event_log.verify().problem


def test_incomplete_last_line_is_an_error():
    ev, *_ = _events()
    event_log.append(ev, NOW)
    data = paths.load_bytes(event_log.log_path())
    paths.save_text(event_log.log_path(), data[:-5].decode("utf-8"))
    v = event_log.verify()
    assert not v.ok and "newline" in v.problem


def test_lines_written_after_the_last_integrity_record_are_reported_not_rejected():
    ev, *_ = _events()
    event_log.append(ev[:-1], NOW)
    last = dataclasses.replace(ev[-1], prev_hash=event_log.verify().last_hash)
    paths.append_line(event_log.log_path(), event_log.line_of(last))  # stopped before the manifest line
    v = event_log.verify()
    assert v.ok and v.unrecorded_tail == 1
    rec = event_log.append(ev, NOW)
    assert rec["appended"] == 0 and event_log.verify().unrecorded_tail == 0


def test_integrity_record_has_no_symbols_or_prices():
    ev, *_ = _events()
    event_log.append(ev, NOW)
    text = paths.load_bytes(event_log.manifest_path()).decode("utf-8")
    assert (
        "TEST" not in text
        and "stop_loss" not in text
        and "102"
        not in text.replace(jsonio.loads(text.splitlines()[0])["sha256"], "").replace(
            jsonio.loads(text.splitlines()[0])["last_line_sha256"], ""
        )
    )


# ---------------------------------------------------------------- operating settings


def test_ops_file_parses_and_versions_by_content():
    text = (REPO / "patterns" / "config" / "patterns.yaml").read_text(encoding="utf-8")
    o = ops.parse(text)
    assert o.universe.name == "universe_v1_pilot" and o.max_risk_pct == D("0.08")
    assert o.enabled_patterns == {Pattern.FLAT_BASE, Pattern.POCKET_PIVOT}
    assert o.version.startswith("ops-") and len(o.version) == 16
    assert ops.parse(text + "\n").version != o.version


@pytest.mark.parametrize(
    "bad",
    [
        "universe_preset: universe_v2\nenabled_patterns: [FLAT_BASE]\nmax_risk_pct: 0.08\n",  # float
        "universe_preset: nope\nenabled_patterns: [FLAT_BASE]\nmax_risk_pct: '0.08'\n",
        "universe_preset: universe_v2\nenabled_patterns: [VCP]\nmax_risk_pct: '0.08'\n",
        "universe_preset: universe_v2\nenabled_patterns: []\nmax_risk_pct: '0.08'\n",
        "universe_preset: universe_v2\nenabled_patterns: [FLAT_BASE]\nmax_risk_pct: '0.08'\nextra: 1\n",
        "universe_preset: universe_v2\nenabled_patterns: [FLAT_BASE]\nmax_risk_pct: '1.5'\n",
    ],
)
def test_ops_file_refuses_bad_values(bad):
    with pytest.raises(ValueError):
        ops.parse(bad)


# ---------------------------------------------------------------- watchlist report


def _market(t, splits=()):
    return [engine.SymbolData("TEST|1", "TEST", tuple(t.bars), tuple(splits))]


def _report_on(day, ev, t, first, splits=(), max_risk=D("0.08"), **kw):
    return report.build(day, ev, _market(t, splits), ctx(first), max_risk, **kw)


def test_report_follows_the_candidate_through_its_stages_and_drops_it_when_terminated():
    ev, t, first, splits = _events()
    (cid,) = {e.candidate_id for e in ev}
    created = of_type(ev, EventType.CREATED)[0].bar_date
    breakout = of_type(ev, EventType.BREAKOUT)[0].bar_date
    entry = of_type(ev, EventType.ENTRY_REF_RECORDED)[0].bar_date
    assert sessions.previous_session(created) >= first or created == first
    seen = {}
    for day in sessions.between(created, t.last_day):
        rows = _report_on(day, ev, t, first).rows
        seen[day] = [r["stage"] for r in rows]
    assert seen[breakout] == ["BREAKOUT"]
    assert seen[entry] == ["TRACKING"]
    assert seen[created][0] in ("FORMING", "NEAR_PIVOT")
    terminal_days = [e.bar_date for e in ev if e.event_type == EventType.TERMINAL]
    for d in terminal_days:
        assert seen[d] == []
    assert rebuild(ev)[cid].terminal == bool(terminal_days)


def test_forming_row_uses_the_look_back_stop_of_the_report_day_and_planned_targets():
    ev, t, first, _ = _events()
    created = of_type(ev, EventType.CREATED)[0]
    (row,) = _report_on(created.bar_date, ev, t, first).rows
    pivot = row["pivot_price"]
    upto = [b for b in t.bars if b.date <= created.bar_date]
    stop = min(b.low for b in upto[-10:])
    assert row["stop_loss"] == stop.quantize(D("0.0001"))
    r = pivot - row["stop_loss"]
    assert (row["tp1_2r"], row["tp2_3r"]) == (pivot + 2 * r, pivot + 3 * r)
    assert row["stop_pct"] == (r / pivot).quantize(D("0.000001"))
    assert row["bar_on_date"] is True and row["distance_to_pivot_pct"] is not None


def test_tracking_row_uses_the_entry_risk():
    ev, t, first, _ = _events()
    entry = of_type(ev, EventType.ENTRY_REF_RECORDED)[0]
    (row,) = _report_on(entry.bar_date, ev, t, first).rows
    assert row["stop_pct"] == entry.risk_pct_actual
    assert (row["tp1_2r"], row["tp2_3r"]) == (entry.tp1, entry.tp2)


def test_split_after_entry_shows_rescaled_levels_and_unchanged_risk():
    ev, t, first, splits = _events(splits_after_entry=True)
    entry = of_type(ev, EventType.ENTRY_REF_RECORDED)[0]
    (rescale,) = of_type(ev, EventType.SPLIT_RESCALE)
    (row,) = _report_on(rescale.bar_date, ev, t, first, splits).rows
    assert (row["stop_loss"], row["tp1_2r"], row["tp2_3r"]) == (rescale.stop_loss, rescale.tp1, rescale.tp2)
    assert row["stop_pct"] == entry.risk_pct_actual


def test_risk_over_max_is_only_a_mark():
    ev, t, first, _ = _events()
    day = of_type(ev, EventType.BREAKOUT)[0].bar_date
    (low,) = _report_on(day, ev, t, first, max_risk=D("0.01")).rows
    (high,) = _report_on(day, ev, t, first, max_risk=D("0.5")).rows
    assert low["risk_over_max"] is True and high["risk_over_max"] is False
    assert {k: v for k, v in low.items() if k != "risk_over_max"} == {
        k: v for k, v in high.items() if k != "risk_over_max"
    }


def test_groups_are_in_spec_order_and_no_result_or_total_appears():
    ev, t, first, _ = _events()
    rep = _report_on(of_type(ev, EventType.BREAKOUT)[0].bar_date, ev, t, first)
    assert not (set(report.COLUMNS) & report.RESULT_FIELDS)
    header = rep.csv_text.splitlines()[0].split(",")
    assert tuple(header) == report.COLUMNS
    positions = [rep.md_text.index(f"## {s}") for s in report.GROUPS]
    assert report.GROUPS[-1] == report.TIGHT_GROUP
    assert positions == sorted(positions)
    assert report.REFERENCE_NOTE in rep.md_text and report.REPLAY_NOTE not in rep.md_text
    for word in ("total", "count", "realized", "exit_price", "sessions_held", "breadth"):
        assert word not in rep.md_text.lower() and word not in rep.csv_text.lower()


def test_pocket_pivot_signal_row_has_no_pivot_targets_or_stop_pct():
    t = Tape()
    t.uptrend()
    first = t.next_day
    for _ in range(10):
        t.add(100, 101, 99, 99.5, v=1_000_000)  # down days with volume 1M
    day = t.add(99.5, 103, 99.4, 102.5, v=3_000_000)
    ev = run_tape(t, first, patterns=frozenset({Pattern.POCKET_PIVOT}))
    signals = [e for e in of_type(ev, EventType.SIGNAL) if e.bar_date == day]
    if not signals:
        pytest.skip("hand-made tape did not produce a Pocket Pivot on the last day")
    rows = [
        r
        for r in report.build(
            day, ev, _market(t), ctx(first, frozenset({Pattern.POCKET_PIVOT})), D("0.08")
        ).rows
        if r["stage"] == "SIGNAL"
    ]
    assert rows and all(
        r["pivot_price"] is None and r["stop_pct"] is None and r["tp1_2r"] is None for r in rows
    )
    assert all(r["risk_over_max"] is None for r in rows)


def test_revision_warning_only_for_changed_rows_on_or_before_the_day():
    ev, t, first, _ = _events()
    day = of_type(ev, EventType.BREAKOUT)[0].bar_date
    later = sessions.next_session(day)
    recs = [
        {"result": "COMPARED", "run_date": "x1", "checked_date": day.isoformat(), "rows_with_any_change": 3},
        {"result": "COMPARED", "run_date": "x2", "checked_date": day.isoformat(), "rows_with_any_change": 0},
        {
            "result": "COMPARED",
            "run_date": "x3",
            "checked_date": later.isoformat(),
            "rows_with_any_change": 9,
        },
        {"result": "NO_ORIGINAL", "run_date": "x4", "checked_date": day.isoformat()},
    ]
    md = _report_on(day, ev, t, first, revisions=recs).md_text
    assert "x1" in md and "3 rows" in md and "x2" not in md and "x3" not in md and "x4" not in md
    assert "Warning" not in _report_on(day, ev, t, first).md_text


def test_replay_note_on_request():
    ev, t, first, _ = _events()
    md = _report_on(t.last_day, ev, t, first, replay=True).md_text
    assert report.REPLAY_NOTE in md


def test_missing_market_data_for_a_live_candidate_is_an_error():
    ev, t, first, _ = _events()
    day = of_type(ev, EventType.BREAKOUT)[0].bar_date
    with pytest.raises(ValueError):
        report.build(day, ev, [], ctx(first), D("0.08"))


def test_write_puts_both_files_in_data_patterns_reports(_sandbox_root):
    ev, t, first, _ = _events()
    rep = _report_on(of_type(ev, EventType.BREAKOUT)[0].bar_date, ev, t, first)
    csv_path, md_path = report.write(rep)
    base = _sandbox_root / "data" / "patterns" / "reports"
    assert csv_path.parent == base == md_path.parent
    assert csv_path.name == f"watchlist_{rep.day.isoformat()}.csv" and md_path.suffix == ".md"


# ---------------------------------------------------------------- command line


@pytest.fixture
def full_config(_sandbox_root):
    target = _sandbox_root / "patterns" / "config"
    shutil.copytree(REPO / "patterns" / "config", target)
    return _sandbox_root


def test_cli_report_with_an_empty_log_writes_empty_groups(full_config):
    out: list[str] = []
    day = dt.date(2026, 11, 25)
    assert cli.report_day(day, out=out.append) == 0
    md = paths.load_bytes(paths.data_path("reports", f"watchlist_{day.isoformat()}.md")).decode("utf-8")
    assert md.count("(none)") == len(report.GROUPS)
    assert out == [
        f"report {day.isoformat()}: watchlist_{day.isoformat()}.csv, watchlist_{day.isoformat()}.md"
    ]


def test_cli_report_refuses_non_trading_days_and_broken_logs(full_config):
    assert cli.report_day(dt.date(2026, 11, 26), out=lambda _: None) == 2  # Thanksgiving
    ev, *_ = _events()
    event_log.append(ev, NOW)
    lines = _lines()
    lines.pop(1)
    _rewrite(lines)
    assert cli.report_day(dt.date(2026, 11, 25), out=lambda _: None) == 5


def test_cli_verify_events_on_a_good_log():
    ev, *_ = _events()
    event_log.append(ev, NOW)
    out: list[str] = []
    assert cli.verify_events(out=out.append) == 0
    assert out[0].startswith(f"verify-events: {len(ev)} lines, ok=True")


def test_tight_range_flat_base_goes_to_the_last_group_only():
    t, first = flat_base_tape(low="97")  # depth (101 - 96) / 101 = 0.049505 < 0.05
    ev = run_tape(t, first)
    rep = report.build(t.last_day, ev, _market(t), ctx(first), D("0.08"))
    (row,) = rep.rows
    assert row["group"] == report.TIGHT_GROUP and row["stage"] == "NEAR_PIVOT" and row["tight_range"] is True
    tight_section = rep.md_text.split("## TIGHT_RANGE", 1)[1]
    near_section = rep.md_text.split("## NEAR_PIVOT", 1)[1].split("## BREAKOUT", 1)[0]
    assert "TEST" in tight_section and "TEST" not in near_section


def test_normal_flat_base_is_not_in_the_tight_group():
    t, first = flat_base_tape()  # depth 0.059406
    ev = run_tape(t, first)
    (row,) = report.build(t.last_day, ev, _market(t), ctx(first), D("0.08")).rows
    assert row["group"] == "NEAR_PIVOT" and row["tight_range"] is False


def test_stage_values_used_by_the_report_exist():
    assert set(report.GROUP_ORDER) <= set(Stage)
