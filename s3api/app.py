"""Read-only S3 status API for the local frontend.

Run from the repo root (binds to localhost only):
    s3api\\.venv\\Scripts\\python.exe -m uvicorn s3api.app:app --host 127.0.0.1 --port 8001

Rules (CLAUDE.md section 5):
  * process status only: calendar dates, stage-1 checklist, audit-log metadata, paper-test status;
  * every response passes through s3.guard.check_api_payload (no price / return / P&L keys);
  * nothing is written, no order is sent, IBKR is never contacted (ports are checked with netstat).
All times are UTC ISO strings; the frontend converts them for display.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pandas as pd  # noqa: E402
from fastapi import FastAPI, Query  # noqa: E402

from s3 import paths  # noqa: E402
from s3.guard import check_api_payload  # noqa: E402

CHECKLIST_FILE = paths.REPORTS / "stage1_progress_2026-11-14.md"
PAPER_SCRIPT = "paper_auction_order_test.py"
AUDIT_FIELDS = ("started_utc", "script", "purpose", "status", "post_event_returns_touched")

app = FastAPI(title="S3 status API (read-only)", docs_url="/api/s3/docs", openapi_url="/api/s3/openapi.json")


def _utc_now() -> str:
    return dt.datetime.now(dt.UTC).isoformat(timespec="seconds")


def _mtime_utc(p: Path) -> str:
    return dt.datetime.fromtimestamp(p.stat().st_mtime, dt.UTC).isoformat(timespec="seconds")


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


@app.get("/api/s3/calendar")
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
    return check_api_payload(
        {"as_of_max_date": paths.STAGE1_DATE_MAX, "forward_loaded": False, "count": total, "items": items}
    )


@app.get("/api/s3/checklist")
def checklist():
    return check_api_payload(
        {
            "source": CHECKLIST_FILE.relative_to(ROOT).as_posix(),
            "modified_utc": _mtime_utc(CHECKLIST_FILE),
            "markdown": CHECKLIST_FILE.read_text(encoding="utf-8"),
        }
    )


@app.get("/api/s3/audit")
def audit(limit: int = Query(default=50, ge=1, le=1000)):
    recs = _audit_records()
    recs.sort(key=lambda r: str(r.get("started_utc", "")), reverse=True)
    items = []
    for r in recs[:limit]:
        item = {k: r.get(k) for k in AUDIT_FIELDS}
        item["script"] = _script_name(item["script"])
        item["post_event_returns_touched"] = bool(item["post_event_returns_touched"])
        items.append(item)
    return check_api_payload({"total": len(recs), "items": items})


def _paper_test(r: dict) -> dict:
    purpose = str(r.get("purpose", ""))
    phase = re.search(r"phase=(\w+)", purpose)
    res = r.get("results") or {}
    label = next((k[: -len("_status")] for k in res if k.endswith("_status")), None)
    return {
        "started_utc": r.get("started_utc"),
        "phase": phase.group(1) if phase else None,
        "mode": "SUBMIT" if "SUBMIT" in purpose else "DRY_RUN",
        "run_status": r.get("status"),
        "order_label": label,
        "order_status": res.get(f"{label}_status") if label else None,
        "accepted": res.get(f"{label}_accepted") if label else None,
        "aborted": res.get("aborted") or r.get("error"),
    }


@app.get("/api/s3/paper")
def paper():
    recs = [r for r in _audit_records() if _script_name(r.get("script")) == PAPER_SCRIPT]
    recs.sort(key=lambda r: str(r.get("started_utc", "")), reverse=True)
    ports = _listening_ports()
    return check_api_payload(
        {
            "checked_utc": _utc_now(),
            "gateway_port_4002_listening": 4002 in ports,
            "tws_port_7497_listening": 7497 in ports,
            "tests": [_paper_test(r) for r in recs],
        }
    )
