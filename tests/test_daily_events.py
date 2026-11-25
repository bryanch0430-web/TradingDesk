import datetime as dt

import numpy as np
import pandas as pd
import pytest

from s3 import daily, events, guard


def _synthetic_daily(n=300, seed=3):
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2012-01-02", periods=n, name="date")
    close = 100 * np.exp(np.cumsum(rng.normal(0, 0.01, n)))
    open_ = np.r_[100, close[:-1]] * np.exp(rng.normal(0, 0.004, n))
    high = np.maximum(open_, close) * 1.004
    low = np.minimum(open_, close) * 0.996
    df = pd.DataFrame(
        {
            "Open": open_,
            "High": high,
            "Low": low,
            "Close": close,
            "Volume": 1000,
            "Dividends": 0.0,
            "Stock Splits": 0.0,
        },
        index=idx,
    )
    return df


def test_rolling_sigma_strictly_before_and_valid_count():
    x = pd.Series(np.arange(10, dtype=float), index=pd.bdate_range("2020-01-01", periods=10))
    valid = pd.Series(True, index=x.index)
    valid.iloc[3] = False
    s = daily.rolling_sigma_before(x, valid, window=3)
    # at position 5: last 3 valid obs strictly before = idx 2, 4 (3 skipped) and 1 -> values 1,2,4
    assert s.iloc[5] == pytest.approx(np.std([1, 2, 4], ddof=1))
    assert np.isnan(s.iloc[2])  # only 2 valid before


def test_dividend_rule_known_vs_unknown():
    df = _synthetic_daily(10)
    t = df.index[5]
    df.loc[t, "Dividends"] = 0.5
    adj, st = daily.prev_close_adjusted(df, {t.date(): df.index[2].date()})
    assert st.loc[t] == "ADJUSTED" and adj.loc[t] == pytest.approx(df["Close"].iloc[4] - 0.5)
    adj2, st2 = daily.prev_close_adjusted(df, {t.date(): df.index[4].date()})  # declared on t-1 -> unknown
    assert st2.loc[t] == "DIV_UNKNOWN" and adj2.loc[t] == pytest.approx(df["Close"].iloc[4])
    adj3, st3 = daily.prev_close_adjusted(df, {})
    assert st3.loc[t] == "DIV_UNKNOWN"


def test_build_cleaned_redacts_and_flags():
    df = _synthetic_daily(300)
    ann = df.index[[260, 261, 280]]
    mask = guard.to_date_set(ann)
    df.iloc[100, df.columns.get_loc("Volume")] = 0
    red, summ = daily.build_cleaned(df, mask, {}, None)
    for d in ann:
        assert red.loc[d, ["High", "Low", "Close"]].isna().all()
    # day after 261 (262) is not an announcement -> g / prev_close nulled
    assert np.isnan(red["g"].iloc[262]) and np.isnan(red["prev_close_adj"].iloc[262])
    # 261 follows 260 (both announcements): g kept because the spec needs it for the event table
    assert np.isfinite(red["g"].iloc[261])
    assert summ["exclude_data_error"] == 1 and summ["consecutive_announcement_days_g_kept"] == 1
    assert red["exclude_data_error"].iloc[100]
    assert "oc" not in red.columns and not any(c.startswith("oc_") for c in red.columns)
    assert red["warmup_ok"].iloc[260] and not red["warmup_ok"].iloc[200]


def test_two_source_flag():
    idx = pd.bdate_range("2020-01-01", periods=4)
    a = pd.Series([100, 101, 102, 103.0], index=idx)
    b = pd.Series([100, 101, 103, 104.0], index=idx)
    f = daily.two_source_flag(a, b)
    assert f.tolist() == [False, False, True, False]


def _projected(red):
    d = red.reset_index()
    return d[events.ALLOWED_DAILY_COLUMNS]


def test_event_table_statuses_no_returns():
    df = _synthetic_daily(300)
    ann_dates = [df.index[i] for i in (10, 270, 280, 290)]
    mask = guard.to_date_set(ann_dates + [pd.Timestamp("2012-12-25")])
    red, _ = daily.build_cleaned(df, mask, {}, None)
    cal = pd.DataFrame(
        {
            "date": ann_dates + [pd.Timestamp("2012-12-25"), df.index[295]],
            "release_type": ["CPI", "EMPSIT", "CPI+EMPSIT", "CPI", "EMPSIT", "CPI"],
            "calendar_status": ["MATCHED"] * 5 + ["MISMATCH"],
        }
    )
    sess = {d.date() for d in df.index} - {dt.date(2012, 12, 25)}
    ev = events.build_event_table(
        cal, _projected(red), sess, set(), ("2000-01-01", "2012-06-30"), ("2012-07-01", "2013-12-31")
    )
    st = dict(zip(ev["trading_date"], ev["status"], strict=True))
    assert st[df.index[10].date()] == "WARMUP_INSUFFICIENT"
    assert st[dt.date(2012, 12, 25)] == "MARKET_CLOSED"
    assert st[df.index[295].date()] == "CALENDAR_MISMATCH_EXCLUDED"
    assert set(st.values()) <= set(events.FORWARD_STATUSES + events.DEV_EXTRA_STATUSES)
    for c in events.RETURN_COLUMNS:
        assert ev[c].isna().all()
    trig = ev[ev["status"].str.startswith("TRIGGERED")]
    assert (trig["standardized_z"].abs() >= 1).all()


def test_event_builder_rejects_forbidden_columns():
    d = pd.DataFrame({"date": [], "Close": []})
    with pytest.raises(guard.R2Violation):
        events.build_event_table(
            pd.DataFrame(columns=["date", "release_type", "calendar_status"]),
            d,
            set(),
            set(),
            ("2000-01-01", "2001-01-01"),
            ("2001-01-02", "2002-01-01"),
        )


def test_counts_report_conservation():
    ev = pd.DataFrame(
        {
            "trading_date": [dt.date(2013, 1, 4), dt.date(2013, 1, 15), dt.date(2013, 3, 8)],
            "sample_partition": "DEVELOPMENT_H0",
            "status": ["TRIGGERED_LONG", "NO_TRIGGER", "TRIGGERED_SHORT"],
            "release_type": ["EMPSIT", "CPI", "EMPSIT"],
            "div_status": "",
        }
    )
    raw = pd.DataFrame(
        {
            "date": pd.to_datetime(["2013-01-04", "2013-01-15", "2013-03-08"]),
            "release_type": ["EMPSIT", "CPI", "EMPSIT"],
        }
    )
    rep, n_m = events.counts_report(ev, raw, "DEVELOPMENT_H0", "2013-01-01", "2013-04-30")
    assert rep["N_triggered"] == 2 and rep["months_with_events"] == 2 and rep["months_total"] == 4
    assert rep["N_settled"] is None and n_m.sum() == 2


def test_forward_db_schema(tmp_path):
    p = tmp_path / "f.sqlite"
    events.create_forward_db(p)
    import sqlite3

    con = sqlite3.connect(p)
    assert con.execute("select count(*) from announcement_day_flow").fetchone()[0] == 0
    with pytest.raises(sqlite3.IntegrityError):
        con.execute(
            "insert into announcement_day_flow(date, release_type, status, decision_recorded_ts_et)"
            " values ('2027-01-13','CPI','BOGUS','x')"
        )
    con.close()
    with pytest.raises(FileExistsError):
        events.create_forward_db(p)
