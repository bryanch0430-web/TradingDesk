"""Paths, a small duckdb connection and views shared by the checks of T2. Reads only; refuses 2021 and later."""
import pathlib

import duckdb

W = pathlib.Path(__file__).resolve().parents[3]
OLD, NEW = W / 'data/research/panel', W / 'data/research/panel2'
RAW, P2 = W / 'data/research/hf', W / 'data/research/agents/P2_series'
OUT = W / 'data/research/agents/T2_panel'
YEARS = range(2004, 2021)
BAN = ('QQQ QQQQ TQQQ SQQQ QLD QID PSQ QQQM ONEQ NDX QQQE QQEW QTEC QQXT QQQX QYLD QQQA QQQJ QQQN NUSI').split()
FIXED = ['2017-10', '2017-11', '2020-04', '2020-12']


def con(mem='2.5GB', threads=4):
    c = duckdb.connect()
    c.execute(f"set threads={threads}; set memory_limit='{mem}'; set preserve_insertion_order=false")
    c.execute(f"set temp_directory='{(OUT / 'tmp').as_posix()}'")
    return c


def raw_files(y):
    """Monthly raw files of a year; the four respelled months come from P2's corrected copies."""
    r = []
    for m in range(1, 13):
        k = f'{y}-{m:02d}'
        r.append((P2 / f'd_{k}_fixed.parquet' if k in FIXED else RAW / f'd_{k}.parquet').as_posix())
    return r


def raw(y):
    return f"(select * from read_parquet({raw_files(y)}) where d < date '2021-01-01' and ticker not in {tuple(BAN)})"


def bars(where, y):
    return f"read_parquet('{(where / f'bars_{y}.parquet').as_posix()}')"


def show(df, n=200, w=60):
    print(df.to_string(max_rows=n, max_colwidth=w), flush=True)
