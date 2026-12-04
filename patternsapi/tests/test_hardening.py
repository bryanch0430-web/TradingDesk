"""Review-fix tests: status allowlists, strict models, docs off, host check, CSV header, fixed messages."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

import patternsapi.app as mod
from patternsapi.app import COLUMNS, app

BASE = "http://127.0.0.1"
client = TestClient(app, base_url=BASE)
quiet = TestClient(app, base_url=BASE, raise_server_exceptions=False)


def _point_logs(monkeypatch, tmp_path, go_live, runs, manifest):
    (tmp_path / "go_live.json").write_text(json.dumps(go_live), encoding="utf-8")
    (tmp_path / "run_days.jsonl").write_text("\n".join(json.dumps(r) for r in runs), encoding="utf-8")
    (tmp_path / "event_log_manifest.jsonl").write_text(json.dumps(manifest), encoding="utf-8")
    monkeypatch.setattr(mod.paths, "logs_path", lambda name: tmp_path / name)


def test_status_drops_unknown_fields(monkeypatch, tmp_path):
    _point_logs(
        monkeypatch,
        tmp_path,
        {
            "go_live": "2030-01-01",
            "definition_version": "v1",
            "spec_version": "1.0",
            "created_utc": "x",
            "secret_note": "n1",
        },
        [
            {
                "date": "2030-01-02",
                "status": "ok",
                "events_appended": 3,
                "code_version": "abc",
                "run_utc": "t",
                "warning_text": "n2",
                "outcome_counts": {"a": 1},
            }
        ],
        {"updated_utc": "u", "lines": 5, "sha256": "h", "extra": "n3"},
    )
    body = client.get("/api/patterns/status").json()
    assert set(body) == {"go_live", "runs", "event_log", "latest_report_date", "checked_utc"}
    assert set(body["go_live"]) == {"go_live", "definition_version", "spec_version", "created_utc"}
    assert set(body["runs"][0]) == {"date", "status", "events_appended", "code_version", "run_utc"}
    assert set(body["event_log"]) == {"updated_utc", "lines", "sha256"}
    for leaked in ("n1", "n2", "n3", "outcome_counts"):
        assert leaked not in json.dumps(body)


def test_pick_allowlist():
    assert mod._pick({"a": 1, "b": 2}, ("a", "z")) == {"a": 1}
    assert mod._pick("not a mapping", ("a",)) is None


def test_status_models_forbid_extra():
    for model in (mod.GoLive, mod.RunRecord, mod.EventLog):
        with pytest.raises(ValidationError):
            model(x=1)


def test_watchlist_row_model_matches_columns():
    assert tuple(mod.WatchRow.model_fields) == COLUMNS
    assert len(COLUMNS) == 19
    with pytest.raises(ValidationError):
        mod.WatchRow(unknown_col="1")


@pytest.mark.parametrize(
    "path",
    [
        "/api/patterns/docs",
        "/api/patterns/redoc",
        "/api/patterns/openapi.json",
        "/docs",
        "/redoc",
        "/openapi.json",
    ],
)
def test_docs_disabled(path):
    assert client.get(path).status_code == 404


def test_untrusted_host_rejected():
    r = TestClient(app, base_url="http://evil.example").get("/api/patterns/status")
    assert r.status_code == 400


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "127.0.0.1:8002", "localhost:5173"])
def test_trusted_hosts_accepted(host):
    assert TestClient(app, base_url=f"http://{host}").get("/api/patterns/status").status_code == 200


@pytest.mark.parametrize("drop", ["group", "symbol", "pattern", "stage"])
def test_missing_required_column_refused(monkeypatch, tmp_path, drop):
    cols = [c for c in COLUMNS if c != drop]
    (tmp_path / "watchlist_2030-01-02.csv").write_text(",".join(cols) + "\nA,B\n", encoding="utf-8")
    monkeypatch.setattr(mod, "_reports_dir", lambda: tmp_path)
    r = quiet.get("/api/patterns/watchlist")
    assert r.status_code == 500
    assert r.json() == {"detail": mod.COLUMNS_MISMATCH_DETAIL}


def test_404_fixed_text_no_echo():
    r = client.get("/api/patterns/watchlist", params={"date": "1999-01-04"})
    assert r.status_code == 404
    assert r.json() == {"detail": mod.NOT_FOUND_DETAIL}
    assert "1999" not in r.text


def test_422_fixed_messages():
    r = client.get("/api/patterns/watchlist", params={"date": "2030-13-45"})
    assert r.status_code == 422
    assert r.json() == {"detail": "date must be a valid YYYY-MM-DD"}
    r = client.get("/api/patterns/watchlist", params={"date": "abc"})
    assert r.json() == {"detail": "date must be YYYY-MM-DD"}
