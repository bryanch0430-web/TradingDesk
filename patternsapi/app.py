"""Read-only patterns watchlist API for the local frontend.

Run from the repo root (binds to localhost only):
    patternsapi\\.venv\\Scripts\\python.exe -m uvicorn patternsapi.app:app --host 127.0.0.1 --port 8002

Rules (CLAUDE.md sections 5 and 6, PATTERNS_SPEC.md P3 / P5 / section 11 item 4):
  * only the daily watchlist reports and the run records are served; nothing is computed from prices
    (values pass through as the report wrote them), nothing is written, nothing hits the network;
  * no result field, win rate, expectancy or realized value ever leaves the service;
  * symbols on patterns/config/exclusion_list.yaml are dropped before the payload is built, and the
    output gate ``check_payload`` refuses any response that still mentions one;
  * the 2R / 3R targets and max_risk_pct are labelled as arithmetic references (REFERENCE_NOTE);
  * never imports the ``s3`` package.
Times are UTC ISO strings; the frontend converts them for display.
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import json
import re
import sys
from collections.abc import Mapping
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PATTERNS_SRC = ROOT / "patterns" / "src"
if str(PATTERNS_SRC) not in sys.path:
    sys.path.insert(0, str(PATTERNS_SRC))
# Importing patterns_core must not leave anything behind under patterns/ (no __pycache__ writes).
sys.dont_write_bytecode = True

from typing import Any  # noqa: E402

from fastapi import FastAPI, HTTPException, Request  # noqa: E402
from fastapi.responses import JSONResponse  # noqa: E402
from patterns_core import paths  # noqa: E402  (read-only use: path resolution and config reads)
from patterns_core.report import COLUMNS, REFERENCE_NOTE, RESULT_FIELDS  # noqa: E402
from patterns_core.universe import load_exclusion_list  # noqa: E402
from pydantic import BaseModel, ConfigDict, create_model  # noqa: E402
from starlette.middleware.trustedhost import TrustedHostMiddleware  # noqa: E402

EXCLUDED = frozenset(s.upper() for s in load_exclusion_list())
FORBIDDEN_KEY_PARTS = ("winrate", "win_rate", "expectancy", "realized", "exit_price")
REPORT_RE = re.compile(r"^watchlist_(\d{4}-\d{2}-\d{2})\.csv$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
TOKEN_SPLIT = re.compile(r"[^A-Za-z0-9]+")
RUNS_SHOWN = 30
EVENT_LOG_FIELDS = ("updated_utc", "lines", "sha256")
GO_LIVE_FIELDS = ("go_live", "definition_version", "spec_version", "created_utc")
RUN_FIELDS = ("date", "status", "events_appended", "code_version", "run_utc")
REQUIRED_COLUMNS = ("group", "symbol", "pattern", "stage")
ALLOWED_HOSTS = ["127.0.0.1", "localhost"]
NOT_FOUND_DETAIL = "no watchlist report for the requested date"
COLUMNS_MISMATCH_DETAIL = "report columns do not match patterns_core.report.COLUMNS"

# Docs / OpenAPI pages are off: they load scripts from a public CDN.
app = FastAPI(
    title="patterns watchlist API (read-only)",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=ALLOWED_HOSTS)


# ---------------------------------------------------------------- response models (extra="forbid")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# one field per known CSV column (values are passed through as the report wrote them)
WatchRow = create_model(
    "WatchRow", __base__=_Strict, **{c: (bool | str | None, None) for c in COLUMNS}
)


class WatchGroup(_Strict):
    group: str
    count: int
    rows: list[WatchRow]  # type: ignore[valid-type]


class WatchlistResponse(_Strict):
    report_date: str
    available_dates: list[str]
    source: str
    reference_note: str
    group_order: list[str]
    groups: list[WatchGroup]


class GoLive(_Strict):
    go_live: Any = None
    definition_version: Any = None
    spec_version: Any = None
    created_utc: Any = None


class RunRecord(_Strict):
    date: Any = None
    status: Any = None
    events_appended: Any = None
    code_version: Any = None
    run_utc: Any = None


class EventLog(_Strict):
    updated_utc: Any = None
    lines: Any = None
    sha256: Any = None


class StatusResponse(_Strict):
    go_live: GoLive | None
    runs: list[RunRecord]
    event_log: EventLog | None
    latest_report_date: str | None
    checked_utc: str


# ---------------------------------------------------------------- output gate


class GateViolation(RuntimeError):
    """A response would expose a result field or an excluded symbol."""


def _check_string(s: str) -> None:
    for token in TOKEN_SPLIT.split(s):
        if token and token.upper() in EXCLUDED:
            raise GateViolation("excluded symbol in payload")


def check_payload(obj: object) -> object:
    """Raise GateViolation if any key at any depth is a result field / forbidden metric, or any string
    (key or value) contains an excluded ticker as a whole token. Returns obj unchanged otherwise.
    The messages never echo the offending key or value."""
    if isinstance(obj, Mapping):
        for k, v in obj.items():
            key = str(k)
            low = key.lower()
            if low in RESULT_FIELDS or any(part in low for part in FORBIDDEN_KEY_PARTS):
                raise GateViolation("result field in payload")
            _check_string(key)
            check_payload(v)
    elif isinstance(obj, (list, tuple, set, frozenset)):
        for item in obj:
            check_payload(item)
    elif isinstance(obj, str):
        _check_string(obj)
    return obj


@app.exception_handler(GateViolation)
async def _gate_violation(_request: Request, _exc: GateViolation) -> JSONResponse:
    return JSONResponse(status_code=500, content={"detail": "response blocked by the output gate"})


# ---------------------------------------------------------------- readers (read-only)


def _utc_now() -> str:
    return dt.datetime.now(dt.UTC).isoformat(timespec="seconds")


def _reports_dir() -> Path:
    return paths.data_path("reports")


def _available_dates() -> list[str]:
    d = _reports_dir()
    if not d.is_dir():
        return []
    dates = [m.group(1) for p in d.iterdir() if p.is_file() and (m := REPORT_RE.match(p.name))]
    return sorted(dates, reverse=True)


def _cell(value: str | None) -> bool | str | None:
    if value is None or value == "":
        return None
    if value == "true":
        return True
    if value == "false":
        return False
    return value


def _read_jsonl(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            out.append(json.loads(line))
    return out


def _watchlist(report_date: str) -> dict:
    path = _reports_dir() / f"watchlist_{report_date}.csv"
    reader = csv.DictReader(io.StringIO(path.read_text(encoding="utf-8"), newline=""))
    # Reports written before a column existed (e.g. tight_range, spec v0.9) are served with that column
    # null; a column that patterns_core.report.COLUMNS does not know is refused.
    header = tuple(reader.fieldnames or ())
    if (
        not header
        or tuple(c for c in COLUMNS if c in header) != header
        or not all(c in header for c in REQUIRED_COLUMNS)
    ):
        raise HTTPException(status_code=500, detail=COLUMNS_MISMATCH_DETAIL)
    groups: dict[str, list[dict]] = {}
    for raw in reader:
        if (raw.get("symbol") or "").strip().upper() in EXCLUDED:  # defence in depth
            continue
        row = {c: _cell(raw.get(c)) for c in COLUMNS}
        groups.setdefault(str(raw["group"]), []).append(row)
    order = list(groups)  # first appearance in the CSV (the report writes spec order)
    return {
        "report_date": report_date,
        "available_dates": _available_dates(),
        "source": f"data/patterns/reports/{path.name}",
        "reference_note": REFERENCE_NOTE,
        "group_order": order,
        "groups": [{"group": g, "count": len(groups[g]), "rows": groups[g]} for g in order],
    }


# ---------------------------------------------------------------- endpoints


@app.get("/api/patterns/watchlist", response_model=WatchlistResponse)
def watchlist(date: str | None = None) -> dict:
    available = _available_dates()
    if date is None:
        if not available:
            raise HTTPException(status_code=404, detail="no watchlist report exists yet")
        date = available[0]
    else:
        if not DATE_RE.match(date):
            raise HTTPException(status_code=422, detail="date must be YYYY-MM-DD")
        try:
            dt.date.fromisoformat(date)
        except ValueError:
            raise HTTPException(status_code=422, detail="date must be a valid YYYY-MM-DD") from None
        if date not in available:
            raise HTTPException(status_code=404, detail=NOT_FOUND_DETAIL)
    return check_payload(_watchlist(date))


def _pick(record: object, fields: tuple[str, ...]) -> dict | None:
    """Allowlist: keep only the named fields; anything else (known or future) is dropped."""
    if not isinstance(record, Mapping):
        return None
    return {k: record.get(k) for k in fields if k in record}


@app.get("/api/patterns/status", response_model=StatusResponse)
def status() -> dict:
    go_live_path = paths.logs_path("go_live.json")
    go_live = (
        _pick(json.loads(go_live_path.read_text(encoding="utf-8")), GO_LIVE_FIELDS)
        if go_live_path.is_file()
        else None
    )

    runs = _read_jsonl(paths.logs_path("run_days.jsonl"))
    runs = [r for r in runs if isinstance(r, Mapping)]
    runs.sort(key=lambda r: (str(r.get("date", "")), str(r.get("run_utc", ""))), reverse=True)

    manifest = _read_jsonl(paths.logs_path("event_log_manifest.jsonl"))
    event_log = _pick(manifest[-1], EVENT_LOG_FIELDS) if manifest else None

    available = _available_dates()
    return check_payload(
        {
            "go_live": go_live,
            "runs": [_pick(r, RUN_FIELDS) for r in runs[:RUNS_SHOWN]],
            "event_log": event_log,
            "latest_report_date": available[0] if available else None,
            "checked_utc": _utc_now(),
        }
    )
