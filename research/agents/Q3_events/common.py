"""Paths, database handle and session table of the checker of module P3. Nothing here comes from P3's code."""

import sys
from pathlib import Path

import duckdb
import exchange_calendars
import pandas as pd

sys.dont_write_bytecode = True
ROOT = Path("C:/Users/Bryan/Documents/S3-event-research/.claude/worktrees/pead")
DATA = ROOT / "data/research"
OUT = DATA / "agents/Q3_events"
P3 = DATA / "agents/P3_events"
FILINGS = (DATA / "sec/filings.parquet").as_posix()
COMPANIES = (DATA / "sec/companies.parquet").as_posix()
ZIPLIME = (DATA / "agents/V_data/zip_announcements.parquet").as_posix()
EVENTS = (P3 / "events.parquet").as_posix()
OWN = (OUT / "own_events.parquet").as_posix()


def connect() -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    con.execute("set threads=4; set memory_limit='4GB'; set timezone='UTC'")
    con.execute("set preserve_insertion_order=false")
    return con


def session_table(first: str = "1970-01-02", last: str = "2021-12-31") -> pd.DataFrame:
    """One row per NYSE session: number, day, opening and closing moment in naive UTC, half day or not."""
    cal = exchange_calendars.get_calendar("XNYS", start=first, end=last)
    sched = cal.schedule
    opens = sched["open"].dt.tz_convert("UTC").dt.tz_localize(None)
    closes = sched["close"].dt.tz_convert("UTC").dt.tz_localize(None)
    local = sched["close"].dt.tz_convert("America/New_York")
    out = pd.DataFrame({"day": sched.index, "open_utc": opens.to_numpy(), "close_utc": closes.to_numpy()})
    out["half"] = (local.dt.hour < 16).to_numpy()
    out.insert(0, "n", range(len(out)))
    return out
