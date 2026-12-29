"""Paths, inputs and the database handle of the exporter. Only this folder, its data folder and frozen/ are written."""

import hashlib
import json
import sys
from pathlib import Path

import duckdb

W = Path('C:/Users/Bryan/Documents/S3-event-research/.claude/worktrees/pead')
RES = W / 'data/research'
SEC = RES / 'sec'
HERE = W / 'research/agents/P5_export'
LOCK = HERE / 'inputs.json'


def panel_name() -> str:
    """Folder of the price table: --panel NAME (with --accept), else the recorded one."""
    if '--panel' in sys.argv:
        return sys.argv[sys.argv.index('--panel') + 1]
    return json.loads(LOCK.read_text()).get('panel', 'panel') if LOCK.exists() else 'panel'


PANEL = RES / panel_name()
P2 = RES / 'agents/P2_series'
VD = RES / 'agents/V_data'
OUT = RES / 'agents/P5_export'  # scratch and side tables
FROZEN = RES / 'frozen'  # the export; spread.csv, eps, factors, irx and spy in it belong to the lead
HAND = HERE / 'hand'
YEARS = range(2004, 2021)
END = '2020-12-31'
OLD_ITEMS_UNTIL = '2004-08-23'  # before this day results were Item 12, bankruptcy Item 3 and so on
TEST_FILERS = (350001, 1068124, 1068125, 1068126, 1068128, 1684017, 1684235)
BANNED = ('QQQ', 'QQQQ', 'TQQQ', 'SQQQ', 'QLD', 'QID', 'PSQ', 'QQQM', 'ONEQ')

INPUTS = {
    **{f'bars_{y}': PANEL / f'bars_{y}.parquet' for y in YEARS},
    'panel_chain': PANEL / 'symbol_chain.parquet',
    'panel_sessions': PANEL / 'sessions.parquet',
    **(
        {
            'cik_periods': PANEL / 'cik_periods.parquet',
            'series_changes': PANEL / 'series_changes.csv',
        }
        if PANEL.name != 'panel'
        else {}
    ),
    'chain_final': P2 / 'symbol_chain_final.parquet',
    'filings': SEC / 'filings.parquet',
    'companies': SEC / 'companies.parquet',
    'announcements': VD / 'zip_announcements.parquet',
    'events_joined': VD / 'events_joined.parquet',
    'submissions': SEC / 'submissions.zip',
    'master': RES / 'agents/A3_prices/vendor/shar_tickers_stocks.csv',
}


def db(memory: str = '1800MB', threads: int = 4) -> duckdb.DuckDBPyConnection:
    c = duckdb.connect()
    c.execute(f"set threads={threads}; set memory_limit='{memory}'; set TimeZone='UTC'")
    c.execute(f"set temp_directory='{(OUT / 'tmp').as_posix()}'")
    return c


def sha(path: Path) -> str:
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def input_sums() -> dict[str, str]:
    """SHA-256 of every input. The 1.5 GB SEC archive never changes: its size and date are compared instead."""
    out = {'panel': PANEL.name}
    for name, path in INPUTS.items():
        s = path.stat()
        out[name] = f'size {s.st_size} mtime {int(s.st_mtime)}' if name == 'submissions' else sha(path)
    return out


def lost_hand_lines(text: str) -> None:
    """A line of a hand list that matches nothing stops the build; with --loose it is only printed."""
    if '--loose' not in sys.argv:
        raise SystemExit(f'{text}\nRepair the hand list, or build with --loose to go on without these lines')
    print('LOST HAND LINES', text, flush=True)


def check_inputs() -> dict[str, str]:
    now, want = input_sums(), json.loads(LOCK.read_text())
    bad = [k for k in now if now[k] != want.get(k)]
    if bad:
        raise SystemExit(f'inputs changed since they were recorded: {bad}. Accept them with: build.py --accept')
    return now
