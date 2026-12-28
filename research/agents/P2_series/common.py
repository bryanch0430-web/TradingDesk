"""Paths, limits and small helpers shared by the P2 scripts."""

import os
import pathlib
import re

import duckdb

W = pathlib.Path('C:/Users/Bryan/Documents/S3-event-research/.claude/worktrees/pead')
HF = W / 'data/research/hf'
SEC = W / 'data/research/sec'
OUT = W / 'data/research/agents/P2_series' / os.environ.get('P2_SUB', '')
FIXED = {  # corrected copies written by spelling.py
    f'd_{m}': OUT / f'd_{m}_fixed.parquet' for m in ('2017-10', '2017-11', '2020-04', '2020-12')
}
PANEL = W / 'data/research/panel'
MASTER = W / 'data/research/agents/A3_prices/vendor/shar_tickers_stocks.csv'
ZIP = W / 'data/research/agents/V_data/zip_announcements.parquet'
EVENTS = W / 'data/research/agents/V_data/events_joined.parquet'
CUT = '2021-01-01'
BUCKETS = 8
BAN = set(
    'QQQ QQQQ TQQQ SQQQ QLD QID PSQ QQQM ONEQ NDX QQQE QQEW QTEC QQXT QQQX QYLD QQQA QQQJ QQQN NUSI'.split()
)


def connect(threads: int = 3, mem: str = '4500MB') -> duckdb.DuckDBPyConnection:
    """DuckDB session within the shared-PC limits."""
    c = duckdb.connect()
    tmp = (OUT / 'tmp').as_posix()
    c.execute(f"set threads={threads}; set memory_limit='{mem}'; set temp_directory='{tmp}'")
    c.execute('set preserve_insertion_order=false')
    return c


def month_files() -> list[str]:
    """Finished monthly files, 2020-12 at the latest and in the corrected copy."""
    top = os.environ.get('P2_MAX', '2020-12')  # shorter span while developing
    low = os.environ.get('P2_MIN', '2004-01')
    f = sorted(x for x in HF.glob('d_20??-??.parquet') if low <= x.stem[2:] <= top)
    assert all(x.stem[2:] < CUT for x in f)
    return [FIXED.get(x.stem, x).as_posix() for x in f]


def norm(sym: str) -> str:
    """Any vendor's spelling of a symbol, written as in the minute set.

    BRK-B, BRK.B -> BRK.B; BAC-PB -> BAC.PRB; CMCSA -> CMCS.A; LEHMQ -> LEHM.Q; CB1 -> CB; XYZ.OB -> XYZ.
    """
    s = re.sub(r'\d+$', '', sym.strip().upper())
    s = re.sub(r'\.(OB|PK|QB|QX|BB)$', '', s)
    m = re.fullmatch(r'([A-Z]+)-P([A-Z]?)', s)
    if m:
        return f'{m[1]}.PR{m[2]}'
    s = s.replace('-', '.')
    if (
        re.fullmatch(r'[A-Z]{5}', s) and s != 'GOOGL'
    ):  # the only common stock the set writes with five letters
        s = f'{s[:4]}.{s[4]}'
    return s


# a Wheeler REIT preferred and Gladstone Capital notes, no status forms: they trade beside the stock
NOT_STATUS = ('WHLR.D', 'GLAD.D')


def split_flag(sym: str) -> tuple[str, str]:
    """Root and Nasdaq fifth-letter status flag: D new issue, E late filer, Q bankrupt. 'ARBA.D' ->
    ('ARBA','D').
    """
    m = re.fullmatch(r'([A-Z]{4})\.([DEQ])', sym)
    return (m[1], m[2]) if m and sym not in NOT_STATUS else (sym, '')


def kind(sym: str) -> str:
    """Line type read from the symbol alone. `letter` is any other single letter: Nasdaq notes, preferreds,
    GOOG.L.
    """
    if sym in NOT_STATUS:
        return 'other'
    suf = sym.partition('.')[2]
    if suf in ('', 'D', 'E', 'Q'):
        return 'plain'
    if suf.startswith('PR') or suf == 'P':
        return 'preferred'
    if suf in ('WI', 'WD', 'V', 'BWI', 'AWI'):
        return 'when-issued'
    if suf.startswith('W'):
        return 'warrant'
    if suf in ('U', 'UN'):
        return 'unit'
    if suf.startswith('R'):
        return 'right'
    if len(suf) == 1:
        return 'class' if suf in 'ABCFJKSY' else 'letter'
    return 'other'


ROOT_SQL = (
    "(case when regexp_matches(ticker, '^[A-Z]{4}\\.[DEQ]$') and ticker not in "
    f'{NOT_STATUS} then ticker[1:4] else ticker end)'
)
# exchange test symbols, and the rows marked by spelling.py
TEST = (
    r'^(OTC:.*|DUP:.*|[A-Z]?TEST([.].*)?|.*[.]TEST|Z[A-Z]ZZ[.]?[TC]'
    r'|(ZVV|ZVVV|ZZZZ|ZTST|ZTES[.]T|ZEXIT|ZIEXT|ZXIET|ZBZX|ZXYZ|CBO|CBX|IGZ)([.].*)?)$'
)
