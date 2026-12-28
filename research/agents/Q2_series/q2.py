"""Shared helpers of the check of P2_series. Reads raw files and the panel; writes only to Q2 folders.

Own code: nothing is imported from the builder's folder, and his intermediate files are not read.
"""

import json
import pathlib

import duckdb
import numpy as np
import pandas as pd

W = pathlib.Path('C:/Users/Bryan/Documents/S3-event-research/.claude/worktrees/pead')
HF = W / 'data/research/hf'
SEC = W / 'data/research/sec'
PANEL = W / 'data/research/panel'
OUT = W / 'data/research/agents/Q2_series'
SEED = 20261228
END = '2021-01-01'
YEARS = range(2004, 2021)
USUAL = np.array(
    [1.25, 4 / 3, 1.5, 2, 2.5, 3, 4, 5, 6, 7, 8, 10, 20, 50]
    + [
        1 / k
        for k in (
            1.5,
            2,
            2.5,
            3,
            4,
            5,
            6,
            7,
            8,
            9,
            10,
            12,
            15,
            20,
            25,
            30,
            35,
            40,
            50,
            60,
            75,
            80,
            100,
            150,
            200,
        )
    ]
)
FLAG = {
    'OPEN_LATE': 1,
    'OPEN_VWAP': 2,
    'OPEN_BAD': 4,
    'HALF_DAY': 128,
    'EXDATE': 4096,
    'EX_LOWCONF': 8192,
    'LINK_DAY': 16384,
    'FIRST': 65536,
    'UNRESOLVED': 131072,
}


def connect(threads: int = 4, mem: str = '5GB') -> duckdb.DuckDBPyConnection:
    """DuckDB session with the limits of the shared PC and a scratch folder of its own."""
    (OUT / 'tmp').mkdir(parents=True, exist_ok=True)
    c = duckdb.connect()
    c.execute(
        f"set threads={threads}; set memory_limit='{mem}'; set temp_directory='{(OUT / 'tmp').as_posix()}'"
    )
    return c


def raw_files(years=YEARS) -> list[str]:
    """Monthly raw files; the names stop at 2020-12."""
    f = [HF / f'd_{y}-{m:02d}.parquet' for y in years for m in range(1, 13)]
    assert max(years) <= 2020 and all(x.exists() for x in f)
    return [x.as_posix() for x in f]


def panel(years=YEARS) -> str:
    """SQL source of the panel rows of the given years."""
    assert max(years) <= 2020
    return 'read_parquet([' + ','.join(f"'{(PANEL / f'bars_{y}.parquet').as_posix()}'" for y in years) + '])'


def nearest(ratio: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Usual factor nearest to ratio (old price / new price) in logs, and the signed log miss."""
    r = np.log(np.asarray(ratio, dtype=float))[:, None]
    miss = r - np.log(USUAL)[None, :]
    i = np.abs(miss).argmin(1)
    return USUAL[i], miss[np.arange(len(r)), i]


def yahoo(folder: str) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Bars (with prices put back to the level of the day), split events and dividends of one Yahoo folder."""
    bars, spl, div = [], [], []
    for f in sorted((W / 'data/research' / folder / 'raw').glob('*.json')):
        if f.stem.startswith('_'):
            continue
        r = json.loads(f.read_text())['chart']['result'][0]
        off = int(r['meta'].get('gmtoffset') or -18000)
        b = pd.DataFrame(r['indicators']['quote'][0]).assign(ts=r['timestamp'], y=f.stem, src=folder)
        b['d'] = pd.to_datetime(b.ts + off, unit='s').dt.normalize()
        assert b.d.max() < pd.Timestamp(END), f
        ev = r.get('events') or {}
        s = pd.DataFrame(
            list((ev.get('splits') or {}).values()), columns=['date', 'numerator', 'denominator']
        )
        s = s.assign(
            d=pd.to_datetime(s.date.astype('int64') + off, unit='s').dt.normalize(),
            y=f.stem,
            factor=s.numerator.astype(float) / s.denominator.astype(float),
        )
        v = pd.DataFrame(list((ev.get('dividends') or {}).values()), columns=['date', 'amount'])
        v = v.assign(d=pd.to_datetime(v.date.astype('int64') + off, unit='s').dt.normalize(), y=f.stem)
        s, v = s[s.d < END], v[v.d < END]
        bars.append(unadjust(b.dropna(subset=['close']).drop_duplicates('d'), s))
        spl.append(s[['y', 'd', 'factor']])
        div.append(v[['y', 'd', 'amount']])
    return tuple(pd.concat(x, ignore_index=True) for x in (bars, spl, div))


def unadjust(b: pd.DataFrame, s: pd.DataFrame) -> pd.DataFrame:
    """Multiply Yahoo's prices by the factors of all later splits, which gives the price level of the day."""
    k = np.ones(len(b))
    for d, f in zip(s.d, s.factor, strict=True):
        k *= np.where(b.d < d, f, 1.0)
    out = b[['y', 'src', 'd', 'volume']].copy()
    for c in ('open', 'high', 'low', 'close'):
        out[c] = b[c].to_numpy() * k
    return out
