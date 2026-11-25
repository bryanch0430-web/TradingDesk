"""Item 2: no-return event tables, counts and the forward flow-table schema.

Column projection (Appendix C 2.1): the event builder may only load the columns in
ALLOWED_DAILY_COLUMNS; announcement-day High / Low / Close are never loaded.
Return-related columns are created as all-NULL.

Statuses: Appendix A announcement_day_flow_table list, plus two development-only statuses for
the missing_data_rule / calendar-mismatch exclusions that the forward list does not cover:
  CALENDAR_MISMATCH_EXCLUDED, EXCLUDED_DATA_ERROR.
Precedence (first match wins): CALENDAR_MISMATCH_EXCLUDED > MARKET_CLOSED > EARLY_CLOSE_EXCLUDED >
  EXCLUDED_DATA_ERROR > WARMUP_INSUFFICIENT > TRIGGERED_LONG / TRIGGERED_SHORT / NO_TRIGGER.
CANCELED does not arise in the archive (actual release dates only). NON_0830_EXCLUDED is not
assigned: the development calendar is labelled "BLS archive primary, release time not verified
per release" (spec). SSR_POLICY_ZERO is NOT applied (user answer 4); ssr flag is descriptive.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import numpy as np
import pandas as pd

from s3 import guard, monthly

ALLOWED_DAILY_COLUMNS = [
    "date",
    "Open",
    "prev_close_adj",
    "div_status",
    "g",
    "sigma_g",
    "sigma_oc",
    "warmup_ok",
    "exclude_data_error",
    "ssr_prev_day_flag",
]
FORBIDDEN_DAILY_COLUMNS = ["High", "Low", "Close", "Adj Close"]
RETURN_COLUMNS = [
    "exit_ref_price",
    "G_gross",
    "C_cost",
    "R_single_cost_net",
    "X_double_cost_net",
    "settlement_status",
]

FORWARD_STATUSES = [
    "MARKET_CLOSED",
    "EARLY_CLOSE_EXCLUDED",
    "CANCELED",
    "NON_0830_EXCLUDED",
    "WARMUP_INSUFFICIENT",
    "SIGNAL_UNAVAILABLE",
    "NO_TRIGGER",
    "TRIGGERED_LONG",
    "TRIGGERED_SHORT",
    "SSR_POLICY_ZERO",
]
DEV_EXTRA_STATUSES = ["CALENDAR_MISMATCH_EXCLUDED", "EXCLUDED_DATA_ERROR"]


def partition(d: pd.Timestamp, amex: tuple[str, str], dev: tuple[str, str]) -> str | None:
    if pd.Timestamp(amex[0]) <= d <= pd.Timestamp(amex[1]):
        return "AMEX_DESCRIPTIVE_H1"
    if pd.Timestamp(dev[0]) <= d <= pd.Timestamp(dev[1]):
        return "DEVELOPMENT_H0"
    return None


def build_event_table(
    calendar: pd.DataFrame,
    daily: pd.DataFrame,
    sessions: set,
    early: set,
    amex: tuple[str, str],
    dev: tuple[str, str],
) -> pd.DataFrame:
    """calendar: one row per announcement date with columns date, release_type (CPI / EMPSIT /
    CPI+EMPSIT), calendar_status ("MATCHED" or "MISMATCH"). daily: projected columns only."""
    guard.forbid_columns(daily.columns, FORBIDDEN_DAILY_COLUMNS)
    extra = set(daily.columns) - set(ALLOWED_DAILY_COLUMNS)
    if extra:
        raise guard.R2Violation(f"unexpected daily columns: {sorted(extra)}")
    dly = daily.set_index(pd.DatetimeIndex(daily["date"]))
    rows = []
    for _, ev in calendar.sort_values("date").iterrows():
        d = pd.Timestamp(ev["date"]).normalize()
        part = partition(d, amex, dev)
        if part is None:
            continue
        r = {
            "event_id": f"S3-{d.date():%Y%m%d}",
            "trading_date": d.date(),
            "release_type": ev["release_type"],
            "sample_partition": part,
            "calendar_label": "BLS archive primary, ALFRED secondary; release time not verified per release",
            "g_proxy": np.nan,
            "sigma_g": np.nan,
            "standardized_z": np.nan,
            "signal_direction": 0,
            "div_status": "",
            "ssr_flag_descriptive": None,
            "signal_label": "PROXY (daily Open, not official opening cross)",
        }
        if ev["calendar_status"] != "MATCHED":
            r["status"] = "CALENDAR_MISMATCH_EXCLUDED"
        elif d.date() not in sessions:
            r["status"] = "MARKET_CLOSED"
        elif d.date() in early:
            r["status"] = "EARLY_CLOSE_EXCLUDED"
        elif d not in dly.index or bool(dly.loc[d, "exclude_data_error"]) or pd.isna(dly.loc[d, "g"]):
            r["status"] = "EXCLUDED_DATA_ERROR"
        elif not bool(dly.loc[d, "warmup_ok"]):
            r["status"] = "WARMUP_INSUFFICIENT"
        else:
            g, sg = float(dly.loc[d, "g"]), float(dly.loc[d, "sigma_g"])
            r.update(g_proxy=g, sigma_g=sg, standardized_z=g / sg, div_status=dly.loc[d, "div_status"])
            if abs(g) >= sg:
                r["signal_direction"] = int(np.sign(g))
                r["status"] = "TRIGGERED_LONG" if g > 0 else "TRIGGERED_SHORT"
            else:
                r["status"] = "NO_TRIGGER"
        if d in dly.index:
            r["ssr_flag_descriptive"] = str(dly.loc[d, "ssr_prev_day_flag"])
        rows.append(r)
    out = pd.DataFrame(rows)
    for c in RETURN_COLUMNS:
        out[c] = None  # stage 1: always NULL
    return out


def counts_report(events: pd.DataFrame, raw_calendar: pd.DataFrame, part: str, start: str, end: str) -> dict:
    """raw_calendar: one row per (date, release_type) BEFORE same-day dedup."""
    e = events[events["sample_partition"] == part]
    rc = raw_calendar[(raw_calendar["date"] >= start) & (raw_calendar["date"] <= end)]
    trig = e[e["status"].isin(["TRIGGERED_LONG", "TRIGGERED_SHORT"])]
    months = monthly.month_index(start[:7], end[:7])
    n_m = monthly.monthly_counts(pd.Series(pd.to_datetime(trig["trading_date"])), months)
    monthly.check_conservation(pd.DataFrame({"n_m": n_m, "S_m": 0.0}), N=len(trig), sum_X=None, months=months)
    status_counts = e["status"].value_counts().to_dict()
    return {
        "label": "proxy_event_count (daily-Open gap proxy; no returns)",
        "partition": part,
        "date_range": [start, end],
        "raw_release_rows": int(len(rc)),
        "raw_release_rows_by_type": rc["release_type"].value_counts().to_dict(),
        "announcement_days_after_same_day_dedup": int(len(e)),
        "same_day_cpi_and_empsit": int((e["release_type"] == "CPI+EMPSIT").sum()),
        "status_counts": {k: int(v) for k, v in status_counts.items()},
        "excluded_total": int(
            e["status"]
            .isin(
                [
                    "CALENDAR_MISMATCH_EXCLUDED",
                    "MARKET_CLOSED",
                    "EARLY_CLOSE_EXCLUDED",
                    "EXCLUDED_DATA_ERROR",
                    "WARMUP_INSUFFICIENT",
                ]
            )
            .sum()
        ),
        "N_triggered": int(len(trig)),
        "N_triggered_long": int((trig["status"] == "TRIGGERED_LONG").sum()),
        "N_triggered_short": int((trig["status"] == "TRIGGERED_SHORT").sum()),
        "N_settled": None,  # stage 1 never settles; filled only in stage 2
        "months_total": int(len(months)),
        "months_with_events": int((n_m > 0).sum()),
        "months_zero_events": int((n_m == 0).sum()),
        "div_unknown_among_triggered": int((trig["div_status"] == "DIV_UNKNOWN").sum()),
    }, n_m


FLOW_TABLE_SQL = f"""
CREATE TABLE IF NOT EXISTS announcement_day_flow (
  date TEXT PRIMARY KEY NOT NULL,
  release_type TEXT NOT NULL CHECK (release_type IN ('CPI','EMPSIT','CPI+EMPSIT')),
  status TEXT NOT NULL CHECK (status IN ({", ".join(repr(s) for s in FORWARD_STATUSES)})),
  p0925_source TEXT,
  p0925_branch TEXT,
  p0925_request_ts_local TEXT,
  p0925_exchange_ts TEXT,
  p0925_received_ts_local TEXT,
  ntp_offset_ms REAL,
  g REAL,
  sigma_g REAL,
  shadow_settlement_status TEXT CHECK (shadow_settlement_status IN ('SETTLED','SETTLEMENT_UNKNOWN')),
  paper_status TEXT,
  manual_log TEXT,
  anomaly_id TEXT,
  decision_recorded_ts_et TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS shadow_x_sealed (
  date TEXT PRIMARY KEY NOT NULL REFERENCES announcement_day_flow(date),
  ciphertext BLOB NOT NULL,
  sealed_ts_utc TEXT NOT NULL
);
"""


def create_forward_db(path: Path) -> None:
    if path.exists():
        raise FileExistsError(f"{path} already exists; refusing to overwrite")
    con = sqlite3.connect(path)
    try:
        con.executescript(FLOW_TABLE_SQL)
        con.commit()
    finally:
        con.close()
