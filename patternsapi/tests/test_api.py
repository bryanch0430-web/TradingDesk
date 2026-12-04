"""patternsapi tests against the real report and log files (read-only)."""

from __future__ import annotations

import sys

import pytest
from fastapi.testclient import TestClient

# patternsapi.app puts patterns/src on sys.path, so patterns_core constants come through it.
from patternsapi.app import (
    COLUMNS,
    EXCLUDED,
    REFERENCE_NOTE,
    RESULT_FIELDS,
    GateViolation,
    app,
    check_payload,
)

BASE = "http://127.0.0.1"
client = TestClient(app, base_url=BASE)

REQUIRED_EXCLUDED = {"QQQ", "QQQM", "TQQQ", "SQQQ", "QLD", "QID", "PSQ"}
SPEC_GROUPS = ["NEAR_PIVOT", "BREAKOUT", "SIGNAL", "TRACKING", "FORMING", "TIGHT_RANGE"]


def _keys(obj) -> set[str]:
    out: set[str] = set()
    if isinstance(obj, dict):
        for k, v in obj.items():
            out.add(k)
            out |= _keys(v)
    elif isinstance(obj, list):
        for v in obj:
            out |= _keys(v)
    return out


def _strings(obj) -> list[str]:
    if isinstance(obj, dict):
        return [s for k, v in obj.items() for s in [k, *_strings(v)]]
    if isinstance(obj, list):
        return [s for v in obj for s in _strings(v)]
    return [obj] if isinstance(obj, str) else []


def test_exclusion_list_covers_spec():
    assert REQUIRED_EXCLUDED <= EXCLUDED


def test_watchlist_latest():
    r = client.get("/api/patterns/watchlist")
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {
        "report_date",
        "available_dates",
        "source",
        "reference_note",
        "group_order",
        "groups",
    }
    assert body["report_date"] == body["available_dates"][0]
    assert body["available_dates"] == sorted(body["available_dates"], reverse=True)
    assert body["source"] == f"data/patterns/reports/watchlist_{body['report_date']}.csv"
    assert body["reference_note"] == REFERENCE_NOTE
    assert body["group_order"] == [g["group"] for g in body["groups"]]
    # groups keep spec order
    assert body["group_order"] == [g for g in SPEC_GROUPS if g in body["group_order"]]
    for g in body["groups"]:
        assert g["count"] == len(g["rows"])
        for row in g["rows"]:
            assert tuple(row) == COLUMNS
            assert row["group"] == g["group"]
            assert row["symbol"].upper() not in EXCLUDED
            for v in row.values():
                assert v is None or isinstance(v, (bool, str))
                assert v != ""
    check_payload(body)


def test_watchlist_each_available_date():
    dates = client.get("/api/patterns/watchlist").json()["available_dates"]
    for d in dates:
        r = client.get("/api/patterns/watchlist", params={"date": d})
        assert r.status_code == 200
        assert r.json()["report_date"] == d


def test_no_result_fields_or_excluded_tickers_anywhere():
    for url in ("/api/patterns/watchlist", "/api/patterns/status"):
        body = client.get(url).json()
        keys = {k.lower() for k in _keys(body)}
        assert not keys & RESULT_FIELDS
        for part in ("winrate", "win_rate", "expectancy", "realized", "exit_price"):
            assert not any(part in k for k in keys)
        tokens = {t.upper() for s in _strings(body) for t in s.replace("/", " ").replace("_", " ").split()}
        assert not tokens & REQUIRED_EXCLUDED


def test_unknown_date_404():
    r = client.get("/api/patterns/watchlist", params={"date": "1999-01-04"})
    assert r.status_code == 404
    assert "detail" in r.json()


def test_bad_date_rejected_without_echo():
    r = client.get("/api/patterns/watchlist", params={"date": "QQQ"})
    assert r.status_code == 422
    assert "QQQ" not in r.text


def test_status():
    r = client.get("/api/patterns/status")
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {"go_live", "runs", "event_log", "latest_report_date", "checked_utc"}
    assert body["go_live"]["go_live"]
    assert 0 < len(body["runs"]) <= 30
    dates = [x["date"] for x in body["runs"]]
    assert dates == sorted(dates, reverse=True)
    assert set(body["runs"][0]) >= {"date", "status", "events_appended", "code_version", "run_utc"}
    assert set(body["event_log"]) == {"updated_utc", "lines", "sha256"}
    assert body["latest_report_date"] == client.get("/api/patterns/watchlist").json()["report_date"]
    check_payload(body)


@pytest.mark.parametrize("field", sorted(RESULT_FIELDS))
def test_gate_blocks_result_field_key(field):
    with pytest.raises(GateViolation):
        check_payload({"groups": [{"rows": [{"symbol": "AAPL", field: "1.0"}]}]})


@pytest.mark.parametrize("key", ["win_rate", "WinRate", "expectancy_r", "realized_r", "exit_price"])
def test_gate_blocks_forbidden_metric_key(key):
    with pytest.raises(GateViolation):
        check_payload({"x": {key: 1}})


@pytest.mark.parametrize("value", ["QQQ", "tqqq", "list: SQQQ, AAPL", "data/QLD.csv", ["PSQ"]])
def test_gate_blocks_excluded_ticker_value(value):
    with pytest.raises(GateViolation):
        check_payload({"rows": [{"symbol": value}]})


def test_gate_allows_non_whole_token():
    check_payload({"symbol": "QQQX", "note": "PSQL", "reference_note": REFERENCE_NOTE})


def test_gate_violation_returns_500_without_echo():
    @app.get("/api/patterns/_leak_test")
    def _leak() -> dict:
        return check_payload({"symbol": "TQQQ"})

    try:
        r = TestClient(app, base_url=BASE, raise_server_exceptions=False).get("/api/patterns/_leak_test")
        assert r.status_code == 500
        assert "TQQQ" not in r.text
    finally:
        app.router.routes[:] = [
            rt for rt in app.router.routes if getattr(rt, "path", "") != "/api/patterns/_leak_test"
        ]


def test_excluded_rows_filtered(monkeypatch, tmp_path):
    import patternsapi.app as mod

    header = ",".join(COLUMNS)
    blank = "," * (len(COLUMNS) - 3)
    text = f"{header}\nSIGNAL,QQQ,POCKET_PIVOT{blank}\nSIGNAL,AAPL,POCKET_PIVOT{blank}\n"
    (tmp_path / "watchlist_2030-01-02.csv").write_text(text, encoding="utf-8")
    monkeypatch.setattr(mod, "_reports_dir", lambda: tmp_path)
    body = client.get("/api/patterns/watchlist").json()
    assert [r["symbol"] for g in body["groups"] for r in g["rows"]] == ["AAPL"]


def test_unknown_column_refused(monkeypatch, tmp_path):
    import patternsapi.app as mod

    header = ",".join((*COLUMNS, "exit_price"))
    (tmp_path / "watchlist_2030-01-02.csv").write_text(f"{header}\n", encoding="utf-8")
    monkeypatch.setattr(mod, "_reports_dir", lambda: tmp_path)
    r = TestClient(app, base_url=BASE, raise_server_exceptions=False).get("/api/patterns/watchlist")
    assert r.status_code == 500
    assert "exit_price" not in r.text


def test_older_report_missing_column_served_as_null(monkeypatch, tmp_path):
    import patternsapi.app as mod

    cols = [c for c in COLUMNS if c != "tight_range"]
    row = ["FORMING", "AAPL", "FLAT_BASE", "FORMING"] + [""] * (len(cols) - 4)
    text = ",".join(cols) + "\n" + ",".join(row) + "\n"
    (tmp_path / "watchlist_2030-01-02.csv").write_text(text, encoding="utf-8")
    monkeypatch.setattr(mod, "_reports_dir", lambda: tmp_path)
    body = client.get("/api/patterns/watchlist").json()
    row0 = body["groups"][0]["rows"][0]
    assert tuple(row0) == COLUMNS
    assert row0["tight_range"] is None


def test_s3_never_imported():
    assert not any(m == "s3" or m.startswith("s3.") for m in sys.modules)
