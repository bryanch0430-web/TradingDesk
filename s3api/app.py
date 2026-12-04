"""Read-only S3 status API for the local frontend.

Run from the repo root (binds to localhost only):
    s3api\\.venv\\Scripts\\python.exe -m uvicorn s3api.app:app --host 127.0.0.1 --port 8001

Rules (CLAUDE.md section 5):
  * process status only: calendar dates, stage-1 checklist, audit-log metadata, paper-test status;
  * two output gates on every response:
      1. a pydantic response model per endpoint (allowlist of keys and value types; extra fields
         forbidden), and
      2. s3.guard.check_api_payload (key denylist: price / return / P&L / OHLC / gap / fill words);
    a response that fails either gate becomes HTTP 500 with a fixed message (nothing echoed);
  * /api/s3/checklist serves only the pinned, hand-maintained reports/stage1_checklist.json
    (structured items; title/note text may hold digits only inside ISO dates or ids such as
    "1.2" / "C2"); it never serves a progress-report markdown;
  * nothing is written, no order is sent, IBKR is never contacted (ports are checked with netstat);
  * no interactive docs / OpenAPI pages (they would load scripts from a public CDN); Host header
    must be 127.0.0.1 or localhost (DNS-rebinding guard); request-validation errors return a fixed
    message without echoing the input.
All times are UTC ISO strings; the frontend converts them for display.

S3 rule R3 exemption (user decision 2026-12-04): this read-only status API does not write a
per-run audit record to logs/trial_and_data_access_log.jsonl. It only reads S3 outputs, computes
nothing new and writes nothing, so it is exempt from the per-run audit requirement of R3.

Port detection: _listening_ports parses `netstat -an -p TCP` and matches the literal state word
"LISTENING". Verified on this machine (Windows 11 Pro, English netstat output, 2026-12-04). If a
localised Windows build prints another word, both badges would show "not listening"; do not
replace this with a socket connect, which would touch IB Gateway / TWS.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Annotated, Literal

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pandas as pd  # noqa: E402
from fastapi import FastAPI, HTTPException, Query, Request  # noqa: E402
from fastapi.exceptions import RequestValidationError  # noqa: E402
from fastapi.responses import JSONResponse  # noqa: E402
from pydantic import (  # noqa: E402
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    StrictStr,
    ValidationError,
)
from starlette.middleware.trustedhost import TrustedHostMiddleware  # noqa: E402

from s3 import paths  # noqa: E402
from s3.guard import R2Violation, check_api_payload  # noqa: E402

CHECKLIST_REL = "reports/stage1_checklist.json"
CHECKLIST_FILE = ROOT / CHECKLIST_REL
PAPER_SCRIPT = "paper_auction_order_test.py"
AUDIT_FIELDS = ("started_utc", "script", "purpose", "status", "post_event_returns_touched")
ALLOWED_HOSTS = ["127.0.0.1", "localhost"]

MSG_CHECKLIST_INVALID = "checklist file failed validation"
MSG_RESPONSE_INVALID = "response failed validation"
MSG_GUARD_BLOCKED = "response blocked by output guard"
MSG_BAD_REQUEST = "invalid request"

app = FastAPI(title="S3 status API (read-only)", docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=ALLOWED_HOSTS)


@app.exception_handler(RequestValidationError)
async def _request_validation_handler(_request: Request, _exc: RequestValidationError):
    return JSONResponse(status_code=422, content={"detail": MSG_BAD_REQUEST})


@app.exception_handler(R2Violation)
async def _guard_handler(_request: Request, _exc: R2Violation):
    return JSONResponse(status_code=500, content={"detail": MSG_GUARD_BLOCKED})


# ---------------------------------------------------------------------------------------------
# Response models: the allowlist of keys and value types (first output gate).


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


ISO_DATE = r"^\d{4}-\d{2}-\d{2}$"
IsoDate = Annotated[StrictStr, Field(pattern=ISO_DATE)]
ShortText = Annotated[StrictStr, Field(max_length=200)]


class CalendarItem(_Strict):
    date: IsoDate
    release_type: Annotated[StrictStr, Field(max_length=40)]
    calendar_status: Annotated[StrictStr, Field(max_length=40)]


class CalendarResponse(_Strict):
    as_of_max_date: IsoDate
    forward_loaded: StrictBool
    count: StrictInt
    items: list[CalendarItem]


# Checklist text gate: digits are allowed only inside an ISO date (2026-11-14), a section id
# such as "1.2" (single digits) or a letter+digit id such as "C2" / "R3". Percent signs,
# "bp"/"bps" and every other digit (counts, decimals, prices) are refused.
_TXT_ISO_DATE = re.compile(r"(?<!\d)\d{4}-\d{2}-\d{2}(?!\d)")
_TXT_SECTION_ID = re.compile(r"(?<![A-Za-z0-9.])[1-9]\.[1-9](?![A-Za-z0-9.])")
_TXT_LETTER_ID = re.compile(r"(?<![A-Za-z0-9])[A-Z]\d(?![A-Za-z0-9.])")
_TXT_FORBIDDEN = re.compile(r"[%％‰]|(?<![A-Za-z])bps?(?![A-Za-z])", re.IGNORECASE)


def _text_gate(s: str) -> str:
    if _TXT_FORBIDDEN.search(s):
        raise ValueError("forbidden token")
    rest = _TXT_LETTER_ID.sub("", _TXT_SECTION_ID.sub("", _TXT_ISO_DATE.sub("", s)))
    if re.search(r"\d", rest):
        raise ValueError("digits outside a date or id")
    return s


def _valid_iso_date(s: str | None) -> str | None:
    if s is not None:
        dt.date.fromisoformat(s)
    return s


_REL_PATH = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_\-./]*$")


def _relative_path(s: str | None) -> str | None:
    if s is None:
        return s
    if not _REL_PATH.match(s) or ".." in s.split("/") or "//" in s:
        raise ValueError("evidence must be a repo-relative path")
    return s


GatedTitle = Annotated[StrictStr, Field(min_length=1, max_length=80), AfterValidator(_text_gate)]
GatedNote = Annotated[StrictStr, Field(min_length=1, max_length=200), AfterValidator(_text_gate)]
CheckedDate = Annotated[IsoDate, AfterValidator(_valid_iso_date)]


class ChecklistItem(_Strict):
    id: Annotated[StrictStr, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9.\-]{0,31}$")]
    title: GatedTitle
    status: Literal["DONE", "WAITING", "BLOCKED", "LOCKED"]
    date: CheckedDate | None
    evidence: Annotated[StrictStr, Field(max_length=160), AfterValidator(_relative_path)] | None
    note: GatedNote | None


class ChecklistFile(_Strict):
    schema_: Literal[1] = Field(alias="schema")
    updated: CheckedDate
    items: Annotated[list[ChecklistItem], Field(min_length=1, max_length=100)]


class ChecklistResponse(_Strict):
    source: Literal["reports/stage1_checklist.json"]
    updated: CheckedDate
    items: list[ChecklistItem]


class AuditItem(_Strict):
    started_utc: ShortText | None
    script: ShortText
    purpose: Annotated[StrictStr, Field(max_length=2000)] | None
    status: ShortText | None
    post_event_returns_touched: StrictBool | None


class AuditResponse(_Strict):
    total: StrictInt
    items: list[AuditItem]


class PaperOrder(_Strict):
    label: Annotated[StrictStr, Field(max_length=40)]
    status: ShortText | None
    accepted: StrictBool | None


class PaperTest(_Strict):
    started_utc: ShortText | None
    phase: ShortText | None
    mode: Literal["SUBMIT", "DRY_RUN"]
    run_status: ShortText | None
    orders: list[PaperOrder]
    aborted: Annotated[StrictStr, Field(max_length=1000)] | StrictBool | None


class PaperResponse(_Strict):
    checked_utc: ShortText
    gateway_port_4002_listening: StrictBool
    tws_port_7497_listening: StrictBool
    tests: list[PaperTest]


def _gate(model: type[BaseModel], payload: dict) -> dict:
    """Both output gates: response model (allowlist), then the key denylist."""
    try:
        validated = model.model_validate(payload)
    except ValidationError:
        raise HTTPException(status_code=500, detail=MSG_RESPONSE_INVALID) from None
    return check_api_payload(validated.model_dump(mode="json"))


# ---------------------------------------------------------------------------------------------


def _utc_now() -> str:
    return dt.datetime.now(dt.UTC).isoformat(timespec="seconds")


def _script_name(s: object) -> str:
    s = str(s or "")
    m = re.search(r"([\w\-.]+\.py)", s)
    return m.group(1) if m else s[:80]


def _audit_records() -> list[dict]:
    if not paths.RUN_LOG.exists():
        return []
    out = []
    with open(paths.RUN_LOG, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    return out


def _listening_ports() -> set[int]:
    try:
        txt = subprocess.run(
            ["netstat", "-an", "-p", "TCP"], capture_output=True, text=True, timeout=10, check=False
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return set()
    ports = set()
    for line in txt.splitlines():
        parts = line.split()
        if len(parts) >= 4 and parts[-1].upper() == "LISTENING":
            local = parts[1]
            if local.rsplit(":", 1)[-1].isdigit():
                ports.add(int(local.rsplit(":", 1)[-1]))
    return ports


@app.get("/api/s3/calendar", response_model=CalendarResponse)
def calendar(limit: int | None = Query(default=None, ge=1, le=5000)):
    df = pd.read_parquet(
        paths.CLEANED / "announcement_days.parquet", columns=["date", "release_type", "calendar_status"]
    )
    df = df.sort_values("date", ascending=False)
    total = int(len(df))
    if limit:
        df = df.head(limit)
    items = [
        {"date": d.date().isoformat(), "release_type": str(t), "calendar_status": str(s)}
        for d, t, s in zip(df["date"], df["release_type"], df["calendar_status"], strict=True)
    ]
    return _gate(
        CalendarResponse,
        {"as_of_max_date": paths.STAGE1_DATE_MAX, "forward_loaded": False, "count": total, "items": items},
    )


def _read_checklist_text() -> str:
    """The only file this endpoint reads. Serving any other report needs a code change."""
    return CHECKLIST_FILE.read_text(encoding="utf-8")


def load_checklist(text: str) -> ChecklistFile:
    """Parse and strictly validate the checklist file; any problem -> fixed HTTP 500."""
    try:
        return ChecklistFile.model_validate(json.loads(text))
    except (ValueError, ValidationError):  # JSONDecodeError is a ValueError
        raise HTTPException(status_code=500, detail=MSG_CHECKLIST_INVALID) from None


@app.get("/api/s3/checklist", response_model=ChecklistResponse)
def checklist():
    try:
        text = _read_checklist_text()
    except OSError:
        raise HTTPException(status_code=500, detail=MSG_CHECKLIST_INVALID) from None
    cl = load_checklist(text)
    return _gate(
        ChecklistResponse,
        {
            "source": CHECKLIST_REL,
            "updated": cl.updated,
            "items": [i.model_dump(mode="json") for i in cl.items],
        },
    )


@app.get("/api/s3/audit", response_model=AuditResponse)
def audit(limit: int = Query(default=50, ge=1, le=1000)):
    recs = _audit_records()
    recs.sort(key=lambda r: str(r.get("started_utc", "")), reverse=True)
    items = []
    for r in recs[:limit]:
        item = {k: r.get(k) for k in AUDIT_FIELDS}
        item["script"] = _script_name(item["script"])
        # Absent flag -> None (unknown), not False. A non-bool value fails AuditItem (HTTP 500).
        items.append(item)
    return _gate(AuditResponse, {"total": len(recs), "items": items})


def _paper_test(r: dict) -> dict:
    purpose = str(r.get("purpose", ""))
    phase = re.search(r"phase=(\w+)", purpose)
    res = r.get("results") or {}
    labels = [k[: -len("_status")] for k in res if k.endswith("_status")]
    return {
        "started_utc": r.get("started_utc"),
        "phase": phase.group(1) if phase else None,
        "mode": "SUBMIT" if "SUBMIT" in purpose else "DRY_RUN",
        "run_status": r.get("status"),
        "orders": [
            {"label": lb, "status": res.get(f"{lb}_status"), "accepted": res.get(f"{lb}_accepted")}
            for lb in labels
        ],
        "aborted": res.get("aborted") or r.get("error"),
    }


@app.get("/api/s3/paper", response_model=PaperResponse)
def paper():
    recs = [r for r in _audit_records() if _script_name(r.get("script")) == PAPER_SCRIPT]
    recs.sort(key=lambda r: str(r.get("started_utc", "")), reverse=True)
    ports = _listening_ports()
    return _gate(
        PaperResponse,
        {
            "checked_utc": _utc_now(),
            "gateway_port_4002_listening": 4002 in ports,
            "tws_port_7497_listening": 7497 in ports,
            "tests": [_paper_test(r) for r in recs],
        },
    )
