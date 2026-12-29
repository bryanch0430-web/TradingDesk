"""Runs ONE period of the independent recomputation on a frozen folder and writes its results.

  python -m replica.run --input data/research/frozen --out DIR --real          Discovery
  python -m replica.run --input data/research/frozen --out DIR --real --period validation --verdict FILE

The folder must have the files of research/datasets/FROZEN_FORMAT.md, and every file that is read must have
the SHA-256 given in checksums.txt. Price files of other years are never opened, not even for that. A folder
without a file called MADE_UP holds real data: it is only opened with --real, and only the lead gives that
word. FILE holds the number of the commit with the Discovery verdict (40 characters) and the word PASS; the
commit must be in the history of this branch. 2021 and later cannot be run.

Written into DIR: trades_<setting>.csv and daily_<setting>.csv for the main rule, neighbours and tests,
series_without_end_row.csv, summary.json (first key: WARNINGS). If an event above the cut-off has no row in
eps.parquet, only not_read.csv is written, no result, and the exit code is not 0. If DIR already holds a
result the run is refused, so an old result never stands beside the list of a run that stopped.
"""
import argparse
import ctypes
import hashlib
import json
import pathlib
import re
import subprocess
import sys
import time

import numpy as np

from .adapter import bar_files, load
from .config import PERIODS
from .events import NotReadError
from .study import study

HERE = pathlib.Path(__file__).resolve().parent
NAMES = ('events.parquet', 'securities.parquet', 'delist.parquet', 'eps.parquet', 'spread.csv',
         'companies.parquet', 'factors.parquet', 'irx.json', 'spy.json')


def sha256(path: pathlib.Path) -> str:
    with open(path, 'rb') as h:
        return hashlib.file_digest(h, 'sha256').hexdigest()


def check_freeze(folder: pathlib.Path, bars: list[pathlib.Path]) -> tuple[dict[str, str], list[str]]:
    """SHA-256 of the files that this run reads: the price files `bars` and the tables. Each must have its
    line '<sha256>  <file>' in checksums.txt. Of all other files only the names are compared, and the second
    result says what does not fit; they are not opened (section 12a, reading 34)."""
    known: dict[str, str] = {}
    text = (folder / 'checksums.txt').read_text(encoding='utf-8-sig')       # Windows may put a mark in front
    for i, line in enumerate(text.splitlines(), 1):
        if not line:
            continue
        hit = re.fullmatch(r'([0-9a-fA-F]{64})  (\S+)', line)
        if hit is None:
            raise SystemExit(f'checksums.txt, line {i}: it must be a SHA-256, two spaces and a file name')
        if hit[2] in known:
            raise SystemExit(f'checksums.txt has two lines for {hit[2]}')
        known[hit[2]] = hit[1].lower()
    found = {}
    for f in [*bars, *(folder / n for n in NAMES)]:
        if not f.exists():
            raise SystemExit(f'not in the frozen folder: {f.name}')
        found[f.name] = sha256(f)
        if found[f.name] != known.get(f.name):
            raise SystemExit(f'not in checksums.txt, or changed since: {f.name}')
    here = {f.name for f in folder.iterdir()} - {'checksums.txt', 'MADE_UP'}
    loud = [f'{what}, not opened: {sorted(names)}' for what, names in (
        ('files without a line in checksums.txt', here - known.keys()),
        ('files of checksums.txt that are not in the folder', known.keys() - here)) if names]
    return found, loud


def check_verdict(file: pathlib.Path | None) -> str:
    if file is None:
        raise SystemExit('validation needs --verdict: a file with the commit of the Discovery verdict')
    text = file.read_text(encoding='utf-8')
    commit = re.search(r'\b[0-9a-f]{40}\b', text)
    if commit is None or not re.search(r'\bPASS\b', text) or re.search(r'\bFAIL\b', text):
        raise SystemExit('the verdict file must hold a commit number of 40 characters and PASS, not FAIL')
    if subprocess.run(['git', 'merge-base', '--is-ancestor', commit[0], 'HEAD'], cwd=HERE, check=False,
                      capture_output=True).returncode:
        raise SystemExit(f'the verdict commit is not in the history of this branch: {commit[0]}')
    return commit[0]


def peak_memory_mb() -> float:
    """Largest working set of this process so far."""
    if sys.platform != 'win32':
        import resource
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024

    class Counters(ctypes.Structure):
        _fields_ = [('cb', ctypes.c_ulong), ('faults', ctypes.c_ulong)] + [
            (n, ctypes.c_size_t) for n in ('peak', 'now', 'a', 'b', 'c', 'd', 'pagefile', 'peak_pagefile')]

    c = Counters()
    c.cb = ctypes.sizeof(c)
    kernel = ctypes.windll.kernel32
    kernel.GetCurrentProcess.restype = ctypes.c_void_p
    call = ctypes.windll.psapi.GetProcessMemoryInfo
    call.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong]
    call(kernel.GetCurrentProcess(), ctypes.byref(c), c.cb)
    return c.peak / 2**20


def main(argv: list[str] | None = None) -> dict:
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument('--input', type=pathlib.Path, required=True)
    a.add_argument('--out', type=pathlib.Path, required=True)
    a.add_argument('--period', default='discovery', choices=sorted(PERIODS))
    a.add_argument('--verdict', type=pathlib.Path)
    a.add_argument('--real', action='store_true', help='the lead starts the run on real data')
    a.add_argument('--core', action='store_true', help='main rule, neighbours and gate only')
    o = a.parse_args(argv)
    made_up = (o.input / 'MADE_UP').exists()
    if not made_up and not o.real:
        raise SystemExit('this folder is not marked as made-up data; only the lead runs real data (--real)')
    commit = check_verdict(o.verdict) if o.period == 'validation' else None
    if (o.out / 'summary.json').exists():
        raise SystemExit(f'{o.out} already holds a result; choose another folder')
    (o.out / 'not_read.csv').unlink(missing_ok=True)
    began = time.time()
    p = PERIODS[o.period]
    first, last = int(str(p.first_base)[:4]) - 1, int(str(p.last_exit)[:4])
    frozen, loud = check_freeze(o.input, bar_files(o.input, first, last))
    hashed = time.time()
    x = load(o.input, first, p.last_exit)
    loaded, load_mb = time.time(), peak_memory_mb()
    o.out.mkdir(parents=True, exist_ok=True)
    try:
        r = study(x, p, extra=not o.core)
    except NotReadError as err:
        err.rows.to_csv(o.out / 'not_read.csv', index=False)
        raise SystemExit(f'STOPPED before any result. {err}\nList: {o.out / "not_read.csv"}') from err
    for name, (trades, daily) in r['tables'].items():
        trades.to_csv(o.out / f'trades_{name}.csv', index=False)
        daily.to_csv(o.out / f'daily_{name}.csv', index=False)
    r['silent'].to_csv(o.out / 'series_without_end_row.csv', index=False)
    s = r['summary'] | {
        'WARNINGS': loud + r['summary']['WARNINGS'],
        'made up': made_up, 'verdict commit': commit, 'input sha256': frozen,
        'program sha256': {f.name: sha256(f) for f in sorted(HERE.glob('*.py'))},
        'seconds': {'hashes': round(hashed - began, 1), 'load': round(loaded - hashed, 1),
                    'study': round(time.time() - loaded, 1)},
        'peak memory MB': {'after loading': round(load_mb), 'whole run': round(peak_memory_mb())}}
    (o.out / 'summary.json').write_text(json.dumps(s, indent=1, default=_plain), encoding='utf-8')
    if len(r['silent']):
        print('SERIES THAT STOP WITHOUT A ROW IN delist.parquet')
        print(r['silent'].to_string(index=False, max_rows=200))
    for w in s['WARNINGS']:
        print('WARNING:', w)
    return s


def _plain(v: object) -> object:
    if isinstance(v, np.generic):
        return v.item()
    return str(v)


if __name__ == '__main__':
    res = main()
    print(json.dumps({k: res[k] for k in ('gate', 'seconds', 'peak memory MB')}, default=_plain))
