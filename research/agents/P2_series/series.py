"""Module entry: build all tables, and read them.

build:  python series.py build            (all steps, one process at a time, about 3 threads and 4.5 GB)
read:   from series import load, chain, splits, decode
"""

import subprocess
import sys
import time

import pandas as pd
from clean import BITS
from common import BUCKETS, HF, OUT, PANEL, W, connect


def load(years: list[int], columns: list[str] | None = None, where: str = 'true') -> pd.DataFrame:
    """Panel rows of the given years. Price returns: px = close_ok * adj, then px / px.shift() - 1 within
    sid.
    """
    assert max(years) <= 2020
    f = [(PANEL / f'bars_{y}.parquet').as_posix() for y in years]
    return (
        connect()
        .execute(f"select {', '.join(columns or ['*'])} from read_parquet({f}) where {where} order by sid, d")
        .df()
    )


def chain() -> pd.DataFrame:
    """sid, symbol, first_d, last_d, link, kind and the company of each stretch."""
    return pd.read_parquet(PANEL / 'symbol_chain.parquet')


def splits() -> pd.DataFrame:
    """sid, d (ex-date), factor and the evidence of each accepted split."""
    return pd.read_parquet(PANEL / 'splits.parquet')


def decode(flags: int) -> list[str]:
    """Names of the bits set in `flags`."""
    return [k for k, v in BITS.items() if int(flags) & v]


def steps() -> list[list[str]]:
    b = [str(i) for i in range(BUCKETS)]
    y = [str(i) for i in range(2004, 2021)]
    return [
        ['yahoo.py', (W / 'data/research').as_posix(), OUT.as_posix()],
        ['spelling.py'],
        *[['runs.py', i] for i in b],
        ['runs.py', 'merge'],
        ['chain.py'],
        *[['clean.py', i] for i in b],
        ['splits.py'],
        ['finalize.py', 'cut'],
        ['unresolved.py'],
        *[['finalize.py', 'panel', i] for i in y],
        ['finalize.py', 'tables'],
        *[['excluded.py', i] for i in y],
        ['excluded.py', 'merge'],
    ]


def build() -> None:
    n = len(list(HF.glob('d_20??-??.parquet')))
    assert n == 204, f'{n} monthly files, 204 expected'
    for s in steps():
        t = time.time()
        r = subprocess.run(
            [sys.executable, *s], cwd=W / 'research/agents/P2_series', capture_output=True, text=True
        )
        print(f'[{time.time() - t:.0f}s]', ' '.join(s), '|', r.stdout.strip()[-600:], flush=True)
        if r.returncode:
            raise SystemExit(r.stderr[-3000:])


if __name__ == '__main__':
    if sys.argv[1:] == ['build']:
        build()
    else:
        raise SystemExit(__doc__)
