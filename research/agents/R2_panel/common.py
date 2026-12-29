"""Paths, limits and small helpers of the repair of the daily price table (panel -> panel2)."""

import os
import pathlib

import duckdb
import pandas as pd

W = pathlib.Path('C:/Users/Bryan/Documents/S3-event-research/.claude/worktrees/pead')
RES = W / 'data/research'
HF = RES / 'hf'
SEC = RES / 'sec'
P2 = RES / 'agents/P2_series'
Q2 = RES / 'agents/Q2_series'
LABELS = W / 'research/agents/Q2_series/census_labels.csv'
OLD = RES / 'panel'
NEW = RES / 'panel2'
HERE = W / 'research/agents/R2_panel'
HAND = HERE / 'hand'
OUT = RES / 'agents/R2_panel'
STAGE = OUT / 'stage'
MASTER = RES / 'agents/A3_prices/vendor/shar_tickers_stocks.csv'
YEARS = range(2004, 2021)
CUT = '2021-01-01'
FIXED = {m: P2 / f'd_{m}_fixed.parquet' for m in ('2017-10', '2017-11', '2020-04', '2020-12')}
BAN = set('QQQ QQQQ TQQQ SQQQ QLD QID PSQ QQQM ONEQ NDX QQQE QQEW QTEC QQXT QQQX QYLD QQQA QQQJ QQQN NUSI'.split())
PARTS = 12
FLAG = {
    'OPEN_LATE': 1,
    'OPEN_VWAP': 2,
    'OPEN_BAD': 4,
    'OPEN_THIN': 8,
    'CLOSE_LAST': 16,
    'CLOSE_NO16': 32,
    'CLOSE_ONLY16': 64,
    'HALF_DAY': 128,
    'HI_BAD': 256,
    'LO_BAD': 512,
    'THIN': 1024,
    'GAP': 2048,
    'EXDATE': 4096,
    'EX_LOWCONF': 8192,
    'LINK_DAY': 16384,
    'JUMP': 32768,
    'FIRST': 65536,
    'UNRESOLVED': 131072,
    'CLOSE_SUSPECT': 262144,
    'CLOSE_VWAP': 524288,
    'CLOSE_FIXED': 1048576,  # new: the close was a misprint and was replaced
    'CLOSE_CARRIED': 2097152,  # new: no sound price that day, previous close carried
}


def connect(threads: int = 3, mem: str = '1500MB') -> duckdb.DuckDBPyConnection:
    """DuckDB session within the limits given by the lead (4 threads, 3 GB for everything)."""
    c = duckdb.connect()
    tmp = OUT / 'tmp' / str(os.getpid())
    tmp.mkdir(parents=True, exist_ok=True)
    c.execute(f"set threads={threads}; set memory_limit='{mem}'; set temp_directory='{tmp.as_posix()}'")
    c.execute('set preserve_insertion_order=false')
    return c


def raw_files(y: int) -> list[str]:
    """Twelve monthly raw files of a year, P2's respelled copy where there is one."""
    assert y in YEARS
    f = [FIXED.get(m := f'{y}-{k:02d}', HF / f'd_{m}.parquet') for k in range(1, 13)]
    assert all(x.exists() for x in f)
    return [x.as_posix() for x in f]


def base(cols: str = '*', where: str = 'true') -> str:
    """SQL source: the raw and the old values of every panel row."""
    return f"(select {cols} from read_parquet('{OUT.as_posix()}/base_????.parquet') where {where})"


def bars(folder: pathlib.Path, years=YEARS) -> str:
    """SQL source: yearly bar files of `panel` or `panel2`."""
    assert max(years) <= 2020
    return 'read_parquet([' + ','.join(f"'{(folder / f'bars_{y}.parquet').as_posix()}'" for y in years) + '])'


def sessions() -> pd.DataFrame:
    s = pd.read_parquet(OLD / 'sessions.parquet')
    s['d'] = pd.to_datetime(s.d).astype('datetime64[ns]')
    return s


def ns(x) -> pd.Series:
    return pd.to_datetime(x).astype('datetime64[ns]')
