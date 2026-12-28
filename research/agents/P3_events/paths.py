"""Absolute paths and one duckdb helper. No file from 2021 on is ever opened."""

import pathlib

import duckdb

W = pathlib.Path('C:/Users/Bryan/Documents/S3-event-research/.claude/worktrees/pead')
RES = W / 'data/research'
HF = RES / 'hf'
SEC = RES / 'sec'
VD = RES / 'agents/V_data'
OUT = RES / 'agents/P3_events'
P2 = RES / 'agents/P2_series'
FIRST_DAY, LAST_DAY = '2004-08-23', '2020-12-31'
TEST_FILERS = (350001, 1068124, 1068125, 1068126, 1068128, 1684017, 1684235)


def db(memory: str = '4GB', threads: int = 4) -> duckdb.DuckDBPyConnection:
    c = duckdb.connect()
    c.execute(f"set threads={threads}; set memory_limit='{memory}'; set TimeZone='UTC'")
    c.execute(f"set temp_directory='{(OUT / 'tmp').as_posix()}'")
    return c


def hf_files(first: str = '2004-01', last: str = '2020-12') -> list[str]:
    """Monthly price files whose month lies in [first, last]; the name decides, so 2021 can never match."""
    assert last <= '2020-12'
    return [f.as_posix() for f in sorted(HF.glob('d_20??-??.parquet')) if first <= f.stem[2:] <= last]
