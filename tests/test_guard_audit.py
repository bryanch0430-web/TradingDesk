import datetime as dt

import numpy as np
import pandas as pd
import pytest

from s3 import audit, guard


def _daily():
    idx = pd.bdate_range("2024-01-01", periods=6)
    return pd.DataFrame(
        {
            "Open": np.arange(6) + 100.0,
            "High": 110.0,
            "Low": 90.0,
            "Close": 101.0,
            "Volume": 1,
            "prev_close": np.nan,
            "g": 0.01,
            "oc_ret": 0.0,
        },
        index=idx,
    )


def test_redact_daily_nulls_announcement_and_next_day():
    df = _daily()
    ann = guard.to_date_set(["2024-01-03"])
    out = guard.redact_daily(df, ann, next_day_cols=["prev_close", "g"])
    d = pd.Timestamp("2024-01-03")
    assert out.loc[d, ["High", "Low", "Close", "oc_ret"]].isna().all()
    assert out.loc[d, "Open"] == df.loc[d, "Open"]  # open is allowed
    assert np.isnan(out.loc[pd.Timestamp("2024-01-04"), "g"])
    assert out.loc[pd.Timestamp("2024-01-05"), "g"] == 0.01
    guard.assert_daily_redacted(out, ann, next_day_cols=["prev_close", "g"])
    with pytest.raises(guard.R2Violation):
        guard.assert_daily_redacted(df, ann, next_day_cols=["g"])


def test_drop_post_open_minutes():
    ts = pd.DatetimeIndex(["2024-01-03 09:24", "2024-01-03 09:30", "2024-01-04 10:00"]).tz_localize(
        "America/New_York"
    )
    bars = pd.DataFrame({"ts_et": ts, "c": [1.0, 2.0, 3.0]})
    ann = guard.to_date_set([dt.date(2024, 1, 3)])
    out = guard.drop_post_open_minutes(bars, ann)
    assert list(out["c"]) == [1.0, 3.0]
    guard.assert_minutes_redacted(out, ann)
    with pytest.raises(guard.R2Violation):
        guard.assert_minutes_redacted(bars, ann)


def test_redact_removes_secrets():
    s = "https://x/y?series_id=A&api_key=abcdef123&apiKey=zzz"
    r = audit.redact(s)
    assert "abcdef123" not in r and "zzz" not in r and "series_id=A" in r


def test_run_refuses_post_event_touch(tmp_path):
    with pytest.raises(RuntimeError):
        with audit.run(__file__, "x", None, [], post_event_returns_touched=True):
            pass
