"""Event log file, hash chain and integrity record (PATTERNS_SPEC.md v0.7 section 8; step 6).

* ``data/patterns/events/pattern_events.jsonl``: append-only, one canonical JSON object per line
  (sorted keys, compact, Decimals and dates as strings so every value round-trips exactly).
* Hash chain: each line carries ``prev_hash`` = SHA-256 of the previous line's UTF-8 bytes (without the
  newline). INTERPRETATION: the first line has ``prev_hash`` null.
* Integrity record: every call to ``append`` (also one that adds nothing) writes one line to
  ``logs/patterns/event_log_manifest.jsonl`` with the file's SHA-256, its line count and the hash of its
  last line.
* ``verify`` checks the chain, recomputes every ``event_id``, rejects duplicate ids, and checks that the
  file still starts with exactly what each manifest line recorded (catches truncation and rewrites).
  A file that only has extra valid lines after the last manifest line (a run stopped between writing
  events and writing the manifest) is reported as ``unrecorded_tail`` but is not an error.
* ``append`` refuses to write when ``verify`` finds an error, and skips events whose ``event_id`` is
  already in the log, so processing the same day twice leaves the log unchanged.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from decimal import Decimal

from patterns_core import jsonio, paths
from patterns_core.events import Event, EventType, Pattern, Stage, TerminalReason, make_event_id

DATE_FIELDS = frozenset({"bar_date", "window_start"})
DATETIME_FIELDS = frozenset({"written_at"})
DECIMAL_FIELDS = frozenset(
    {
        "pivot_price",
        "base_high",
        "base_low",
        "stop_loss",
        "r1",
        "risk_pct_planned",
        "entry_ref",
        "risk_pct_actual",
        "tp1",
        "tp2",
        "ema10",
        "ema21",
        "exit_price",
        "realized_r",
        "split_from",
        "split_to",
    }
)
ENUM_FIELDS = {
    "pattern": Pattern,
    "event_type": EventType,
    "stage": Stage,
    "terminal_reason": TerminalReason,
}
DECIMAL_FEATURES = frozenset(
    {"base_depth_pct", "distance_to_pivot_pct", "vol_ratio", "vol_dryup", "atr14", "atr_pct", "adv50_usd"}
)
EVENT_FIELDS = tuple(f.name for f in dataclasses.fields(Event))


class BrokenLog(RuntimeError):
    """The event log does not verify; nothing was written."""


def log_path():
    return paths.data_path("events", "pattern_events.jsonl")


def manifest_path():
    return paths.logs_path("event_log_manifest.jsonl")


# --- serialisation ---------------------------------------------------------------------------------


def _out(value):
    if value is None or isinstance(value, bool | int | str):
        return value if not isinstance(value, Pattern | EventType | Stage | TerminalReason) else str(value)
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, dt.datetime):
        if value.tzinfo is None:
            raise ValueError("written_at must be timezone-aware")
        return value.astimezone(dt.UTC).isoformat()
    if isinstance(value, dt.date):
        return value.isoformat()
    raise TypeError(f"cannot store {type(value).__name__} in the event log")


def to_record(e: Event) -> dict:
    rec = {name: _out(getattr(e, name)) for name in EVENT_FIELDS if name != "raw_features"}
    rec["raw_features"] = {k: _out(v) for k, v in e.raw_features.items()}
    return rec


def _in(name: str, value):
    if value is None:
        return None
    if name in DATE_FIELDS:
        return dt.date.fromisoformat(value)
    if name in DATETIME_FIELDS:
        return dt.datetime.fromisoformat(value)
    if name in DECIMAL_FIELDS:
        return Decimal(value)
    if name in ENUM_FIELDS:
        return ENUM_FIELDS[name](value)
    return value


def from_record(rec: dict) -> Event:
    unknown = set(rec) - set(EVENT_FIELDS)
    if unknown:
        raise ValueError(f"unknown event fields: {sorted(unknown)}")
    values = {name: _in(name, rec.get(name)) for name in EVENT_FIELDS if name != "raw_features"}
    values["raw_features"] = {
        k: (Decimal(v) if k in DECIMAL_FEATURES and v is not None else v)
        for k, v in (rec.get("raw_features") or {}).items()
    }
    return Event(**values)


def line_of(e: Event) -> str:
    return jsonio.dumps(to_record(e))


def line_hash(line: str | bytes) -> str:
    return jsonio.sha256(line.encode("utf-8") if isinstance(line, str) else line)


# --- verification ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Verification:
    ok: bool
    lines: int
    last_hash: str | None
    problem: str | None = None  # first error, with its 1-based line number
    manifest_entries: int = 0
    unrecorded_tail: int = 0  # valid lines written after the last manifest line


def _file_bytes() -> bytes:
    target = paths.check(log_path())
    return paths.load_bytes(target) if target.exists() else b""


def _split(data: bytes) -> tuple[list[bytes], str | None]:
    if not data:
        return [], None
    if not data.endswith(b"\n"):
        return [], "last line has no newline (incomplete write)"
    return data[:-1].split(b"\n"), None


def verify() -> Verification:
    data = _file_bytes()
    lines, problem = _split(data)
    if problem:
        return Verification(False, 0, None, problem)
    prev: str | None = None
    seen: set[str] = set()
    ends: list[int] = []  # byte offset after each line (incl. newline)
    offset = 0
    for i, raw in enumerate(lines, start=1):
        offset += len(raw) + 1
        ends.append(offset)
        try:
            rec = jsonio.loads(raw)
            e = from_record(rec)
        except (ValueError, TypeError, KeyError) as exc:
            return Verification(False, i - 1, prev, f"line {i}: not a valid event ({type(exc).__name__})")
        if raw.decode("utf-8") != line_of(e):
            return Verification(False, i - 1, prev, f"line {i}: not in canonical form")
        if rec.get("prev_hash") != prev:
            return Verification(False, i - 1, prev, f"line {i}: prev_hash does not match line {i - 1}")
        if e.event_id != make_event_id(e.candidate_id, e.event_type, e.bar_date, e.detail):
            return Verification(False, i - 1, prev, f"line {i}: event_id does not match its fields")
        if e.event_id in seen:
            return Verification(False, i - 1, prev, f"line {i}: duplicate event_id")
        seen.add(e.event_id)
        prev = line_hash(raw)
    manifest = jsonio.read_lines(manifest_path())
    recorded = 0
    for n, entry in enumerate(manifest, start=1):
        count = int(entry["lines"])
        if count > len(lines):
            return Verification(
                False, len(lines), prev, f"manifest line {n}: records {count} lines, file has {len(lines)}"
            )
        prefix = data[: ends[count - 1]] if count else b""
        if jsonio.sha256(prefix) != entry["sha256"]:
            return Verification(
                False, len(lines), prev, f"manifest line {n}: file no longer starts with the recorded lines"
            )
        recorded = count
    return Verification(True, len(lines), prev, None, len(manifest), len(lines) - recorded)


def verify_or_raise() -> Verification:
    v = verify()
    if not v.ok:
        raise BrokenLog(v.problem)
    return v


def read_events() -> list[Event]:
    """Every event in file order, after a successful ``verify``."""
    v = verify()
    if not v.ok:
        raise BrokenLog(v.problem)
    lines, _ = _split(_file_bytes())
    return [from_record(jsonio.loads(raw)) for raw in lines]


# --- writing ---------------------------------------------------------------------------------------


def append(events: Iterable[Event], now: dt.datetime, note: str = "run") -> dict:
    """Append the events not yet in the log, chained; then write the integrity record. Returns it."""
    v = verify()
    if not v.ok:
        raise BrokenLog(v.problem)
    known = {jsonio.loads(raw)["event_id"] for raw in _split(_file_bytes())[0]}
    prev = v.last_hash
    appended = skipped = 0
    for e in events:
        if e.event_id in known:
            skipped += 1
            continue
        line = line_of(dataclasses.replace(e, prev_hash=prev))
        paths.append_line(log_path(), line)
        known.add(e.event_id)
        prev = line_hash(line)
        appended += 1
    data = _file_bytes()
    record = {
        "updated_utc": now.astimezone(dt.UTC).isoformat(),
        "note": note,
        "sha256": jsonio.sha256(data),
        "lines": data.count(b"\n"),
        "last_line_sha256": prev,
        "appended": appended,
        "skipped_existing": skipped,
    }
    jsonio.append(manifest_path(), record)
    return record


def events_through(events: Sequence[Event], day: dt.date) -> list[Event]:
    return [e for e in events if e.bar_date <= day]
