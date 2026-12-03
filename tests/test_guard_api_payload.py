import pytest

from s3.guard import R2Violation, check_api_payload


def test_bool_flag_allowed_only_as_bool():
    assert check_api_payload({"post_event_returns_touched": False})
    with pytest.raises(R2Violation):
        check_api_payload({"post_event_returns_touched": 0.01})


def test_status_payload_passes():
    p = {"items": [{"date": "2026-11-10", "release_type": "CPI", "status": "OK"}], "count": 1}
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
    ],
)
def test_forbidden_keys_rejected(bad):
    with pytest.raises(R2Violation):
        check_api_payload(bad)
