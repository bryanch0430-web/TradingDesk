import json

import pytest
from fastapi.testclient import TestClient

import s3api.app as appmod
from s3.guard import API_FORBIDDEN_KEYS, R2Violation, check_api_payload
from s3api.app import app

# The app only trusts Host 127.0.0.1 / localhost, so the test client uses that base URL
# (no test-only host is added to the allowlist).
client = TestClient(app, base_url="http://127.0.0.1")

CHECKLIST_KEYS = {"id", "title", "status", "date", "evidence", "note"}


def _keys(obj, out=None):
    out = set() if out is None else out
    if isinstance(obj, dict):
        for k, v in obj.items():
            out.add(str(k).lower())
            _keys(v, out)
    elif isinstance(obj, list):
        for v in obj:
            _keys(v, out)
    return out


@pytest.mark.parametrize(
    "url", ["/api/s3/calendar?limit=5", "/api/s3/checklist", "/api/s3/audit?limit=20", "/api/s3/paper"]
)
def test_endpoints_ok_and_clean(url):
    r = client.get(url)
    assert r.status_code == 200
    body = r.json()
    assert check_api_payload(body) is body  # passes the guard again on the client side
    assert not (_keys(body) & API_FORBIDDEN_KEYS)


def test_calendar_shape():
    b = client.get("/api/s3/calendar?limit=3").json()
    assert set(b) == {"as_of_max_date", "forward_loaded", "count", "items"}
    assert b["forward_loaded"] is False and b["count"] >= 3 and len(b["items"]) == 3
    assert set(b["items"][0]) == {"date", "release_type", "calendar_status"}
    assert b["items"][0]["date"] >= b["items"][1]["date"]


# --- checklist (H1) -------------------------------------------------------------------------


def test_checklist_shape_and_pinned_source():
    b = client.get("/api/s3/checklist").json()
    assert set(b) == {"source", "updated", "items"}
    assert b["source"] == "reports/stage1_checklist.json"
    assert "markdown" not in b
    assert b["items"] and all(set(i) == CHECKLIST_KEYS for i in b["items"])
    assert {i["status"] for i in b["items"]} <= {"DONE", "WAITING", "BLOCKED", "LOCKED"}


def test_real_checklist_file_validates_and_evidence_exists():
    cl = appmod.load_checklist(appmod.CHECKLIST_FILE.read_text(encoding="utf-8"))
    ids = [i.id for i in cl.items]
    assert len(ids) == len(set(ids))
    for i in cl.items:
        if i.evidence:
            assert (appmod.ROOT / i.evidence).is_file(), i.id


def _synthetic(**item_overrides):
    item = {
        "id": "1.2",
        "title": "公佈日曆(BLS + ALFRED)",
        "status": "DONE",
        "date": "2026-11-14",
        "evidence": "reports/stage1_progress_2026-11-14.md",
        "note": "R2 遮罩;見 C2 與 1.3,日期 2026-11-14。",
    }
    item.update(item_overrides)
    return {"schema": 1, "updated": "2026-12-04", "items": [item]}


def _serve(monkeypatch, doc):
    text = doc if isinstance(doc, str) else json.dumps(doc, ensure_ascii=False)
    monkeypatch.setattr(appmod, "_read_checklist_text", lambda: text)
    return client.get("/api/s3/checklist")


def test_synthetic_clean_item_passes(monkeypatch):
    r = _serve(monkeypatch, _synthetic())
    assert r.status_code == 200
    assert r.json()["items"][0]["id"] == "1.2"


SECRET = "ZZLEAKZZ"


@pytest.mark.parametrize(
    "doc",
    [
        _synthetic(note=f"{SECRET} 0.5%"),
        _synthetic(note=f"{SECRET} 12.3"),
        _synthetic(title=f"{SECRET} 12.3"),
        _synthetic(note=f"{SECRET} 0.5"),
        _synthetic(note=f"{SECRET} 7 bps"),
        _synthetic(note=f"{SECRET} 7bps"),
        _synthetic(note=f"{SECRET} 差異 bp"),
        _synthetic(note=f"{SECRET} 146 筆"),
        _synthetic(note=f"{SECRET} C2.5"),
        _synthetic(note=f"{SECRET} ５"),  # full-width digit
        _synthetic(extra_field=SECRET),
        _synthetic(status=SECRET),
        _synthetic(status="done"),
        _synthetic(date="2026-13-40"),
        _synthetic(date=f"{SECRET}"),
        _synthetic(evidence=f"../{SECRET}.md"),
        _synthetic(evidence=f"C:/{SECRET}.md"),
        _synthetic(evidence=f"/{SECRET}.md"),
        _synthetic(evidence=f"reports\\{SECRET}.md"),
        _synthetic(title=SECRET * 20),
        {"schema": 2, "updated": "2026-12-04", "items": [_synthetic()["items"][0]]},
        {**_synthetic(), "markdown": SECRET},
        {"schema": 1, "updated": "2026-12-04", "items": []},
        f"not json {SECRET}",
    ],
)
def test_synthetic_bad_checklist_rejected_without_echo(monkeypatch, doc):
    r = _serve(monkeypatch, doc)
    assert r.status_code == 500
    assert r.json() == {"detail": "checklist file failed validation"}
    assert SECRET not in r.text


# --- audit / paper ----------------------------------------------------------------------------


def test_audit_has_no_results_field():
    b = client.get("/api/s3/audit?limit=200").json()
    assert set(b) == {"total", "items"}
    assert b["items"] and all(
        set(i) == {"started_utc", "script", "purpose", "status", "post_event_returns_touched"}
        for i in b["items"]
    )
    assert all(i["post_event_returns_touched"] in (True, False, None) for i in b["items"])


def _fake_records(monkeypatch, recs):
    monkeypatch.setattr(appmod, "_audit_records", lambda: recs)


def test_audit_missing_flag_is_null(monkeypatch):
    _fake_records(
        monkeypatch, [{"started_utc": "2026-12-04T00:00:00+00:00", "script": "x.py", "status": "OK"}]
    )
    b = client.get("/api/s3/audit").json()
    assert b["items"][0]["post_event_returns_touched"] is None


@pytest.mark.parametrize("bad", [0, 1, 0.01, "no"])
def test_audit_non_bool_flag_refused(monkeypatch, bad):
    _fake_records(monkeypatch, [{"script": "x.py", "status": "OK", "post_event_returns_touched": bad}])
    r = client.get("/api/s3/audit")
    assert r.status_code == 500
    assert r.json() == {"detail": "response failed validation"}


def test_paper_shape():
    b = client.get("/api/s3/paper").json()
    assert set(b) == {"checked_utc", "gateway_port_4002_listening", "tws_port_7497_listening", "tests"}
    assert isinstance(b["gateway_port_4002_listening"], bool)
    for t in b["tests"]:
        assert set(t) == {"started_utc", "phase", "mode", "run_status", "orders", "aborted"}
        for o in t["orders"]:
            assert set(o) == {"label", "status", "accepted"}


def test_paper_lists_every_order(monkeypatch):
    rec = {
        "script": "scripts/paper_auction_order_test.py",
        "purpose": "phase=both SUBMIT",
        "status": "OK",
        "results": {
            "MOO_BUY_1_status": "Filled",
            "MOO_BUY_1_accepted": True,
            "MOC_SELL_1_status": "PendingSubmit",
            "MOC_SELL_1_accepted": True,
            "MOC_SELL_1_avgFillPrice": 1.0,  # never served: not in the allowlist
        },
    }
    _fake_records(monkeypatch, [rec])
    b = client.get("/api/s3/paper").json()
    orders = b["tests"][0]["orders"]
    assert [o["label"] for o in orders] == ["MOO_BUY_1", "MOC_SELL_1"]
    assert "avgfillprice" not in json.dumps(b).lower()


# --- hardening (LOW items) --------------------------------------------------------------------


def test_guard_blocks_leak():
    with pytest.raises(R2Violation):
        check_api_payload({"tests": [{"avgFillPrice": 1.0}]})


@pytest.mark.parametrize("url", ["/docs", "/redoc", "/openapi.json", "/api/s3/docs", "/api/s3/openapi.json"])
def test_docs_disabled(url):
    assert client.get(url).status_code == 404


def test_untrusted_host_rejected():
    r = client.get("/api/s3/checklist", headers={"host": "evil.example"})
    assert r.status_code == 400


@pytest.mark.parametrize("host", ["127.0.0.1:8001", "localhost:5173", "localhost"])
def test_trusted_hosts_accepted(host):
    assert client.get("/api/s3/checklist", headers={"host": host}).status_code == 200


def test_validation_error_does_not_echo():
    r = client.get("/api/s3/audit?limit=ZZECHOZZ")
    assert r.status_code == 422
    assert r.json() == {"detail": "invalid request"}
    assert "ZZECHOZZ" not in r.text
