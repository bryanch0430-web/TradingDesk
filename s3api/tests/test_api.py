import pytest
from fastapi.testclient import TestClient

from s3.guard import API_FORBIDDEN_KEYS, R2Violation, check_api_payload
from s3api.app import app

client = TestClient(app)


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
    assert b["forward_loaded"] is False and b["count"] >= 3 and len(b["items"]) == 3
    assert set(b["items"][0]) == {"date", "release_type", "calendar_status"}
    assert b["items"][0]["date"] >= b["items"][1]["date"]


def test_audit_has_no_results_field():
    b = client.get("/api/s3/audit?limit=200").json()
    assert b["items"] and all(
        set(i) == {"started_utc", "script", "purpose", "status", "post_event_returns_touched"}
        for i in b["items"]
    )


def test_paper_only_status_fields():
    b = client.get("/api/s3/paper").json()
    assert isinstance(b["gateway_port_4002_listening"], bool)
    for t in b["tests"]:
        assert set(t) == {
            "started_utc",
            "phase",
            "mode",
            "run_status",
            "order_label",
            "order_status",
            "accepted",
            "aborted",
        }


def test_guard_blocks_leak():
    with pytest.raises(R2Violation):
        check_api_payload({"tests": [{"avgFillPrice": 1.0}]})
