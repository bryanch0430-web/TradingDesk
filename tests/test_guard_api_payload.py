import pytest

from s3.guard import R2Violation, check_api_payload


def test_bool_flag_allowed_only_as_bool_or_null():
    assert check_api_payload({"post_event_returns_touched": False})
    assert check_api_payload({"post_event_returns_touched": None})
    with pytest.raises(R2Violation):
        check_api_payload({"post_event_returns_touched": 0.01})
    with pytest.raises(R2Violation):
        check_api_payload({"post_event_returns_touched": 0})
    with pytest.raises(R2Violation):
        check_api_payload({"post_event_returns_touched": "no"})


def test_status_payload_passes():
    p = {"items": [{"date": "2026-11-10", "release_type": "CPI", "status": "OK"}], "count": 1}
    assert check_api_payload(p) is p


# Every key the s3api endpoints emit today (value-free status keys) must still pass.
STATUS_KEYS = [
    "as_of_max_date", "forward_loaded", "count", "items", "date", "release_type",
    "calendar_status", "source", "updated", "id", "title", "status", "evidence", "note",
    "total", "started_utc", "script", "purpose", "checked_utc", "gateway_port_4002_listening",
    "tws_port_7497_listening", "tests", "phase", "mode", "run_status", "orders", "label",
    "accepted", "aborted",
]  # fmt: skip


@pytest.mark.parametrize("key", STATUS_KEYS)
def test_value_free_status_keys_pass(key):
    p = {key: "x"}
    assert check_api_payload(p) is p


@pytest.mark.parametrize(
    "bad",
    [
        {"Close": 1.0},
        {"rows": [{"date": "x", "High": 2}]},
        {"ret_oc": 0.1},
        {"avgFillPrice": 670.0},
        {"daily_pnl": 0},
        {"results": {}},
        {"nested": {"deep": [{"cc_return": 1}]}},
        {"qqq_close": 1},
        {"prev_close": 1},
        {"gap": 0.01},
        {"items": [{"gap_pct": 1}]},
        {"fill_px": 1},
        {"avg_fill": 1},
        {"vwap": 1},
        {"day_high": 1},
        {"intraday_low": 1},
        {"open_auction": 1},
        {"Adj Close": 1},
    ],
)
def test_forbidden_keys_rejected(bad):
    with pytest.raises(R2Violation):
        check_api_payload(bad)
