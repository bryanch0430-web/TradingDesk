"""Runs ONE period of the independent recomputation and writes trades, daily table and summary.

  made-up data : python -m replica.run --input DIR --period discovery --out DIR
                 DIR must hold a file called MADE_UP (written by replica.fake).
  real data    : started by the lead only, after the data freeze:
                 python -m replica.run --bars DIR --events F --delist F --eps F --irx F --spread F
                     --companies F [--securities F] [--spy-dividends F] [--factors F]
                     --freeze SHA256SUMS --period discovery --out DIR
                 Every input file must be in SHA256SUMS ("<sha256>  <path or file name>") with the same hash.
  validation   : also needs --verdict-commit, the commit that holds the Discovery verdict (PASS).

2021 and later cannot be run at all.
"""
import argparse
import hashlib
import json
import pathlib
import subprocess
import time

import numpy as np

from .adapter import Inputs, load, read_factors, read_spy_dividends
from .config import PERIODS
from .study import study

NAMES = ('bars', 'events', 'delist', 'eps', 'irx', 'spread', 'companies', 'securities', 'spy_dividends',
         'factors')
HERE = pathlib.Path(__file__).resolve().parent


def sha256(path: pathlib.Path) -> str:
    with open(path, 'rb') as h:
        return hashlib.file_digest(h, 'sha256').hexdigest()


def check_freeze(inputs: Inputs, sums: pathlib.Path) -> dict[str, str]:
    known: dict[str, set[str]] = {}
    for line in sums.read_text(encoding='utf-8').splitlines():
        if line.strip():
            digest, name = line.split(maxsplit=1)
            known.setdefault(pathlib.Path(name.strip().lstrip('*')).name, set()).add(digest.lower())
    found = {}
    for f in inputs.files():
        found[f.as_posix()] = sha256(f)
        if found[f.as_posix()] not in known.get(f.name, set()):
            raise SystemExit(f'not in the data freeze, or changed since: {f}')
    return found


def made_up(folder: pathlib.Path) -> Inputs:
    if not (folder / 'MADE_UP').exists():
        raise SystemExit('this folder is not marked as made-up data; real data needs --freeze')
    p = {k: folder / v for k, v in {
        'bars': 'panel', 'events': 'events.parquet', 'delist': 'delist.parquet', 'eps': 'eps.parquet',
        'irx': 'irx.json', 'spread': 'spread.csv', 'companies': 'companies.parquet',
        'securities': 'securities.parquet', 'spy_dividends': 'spy_dividends.csv',
        'factors': 'factors.csv'}.items()}
    return Inputs(**{k: v if v.exists() else None for k, v in p.items()})


def main(argv: list[str] | None = None) -> dict:
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument('--input', type=pathlib.Path)
    for n in NAMES:
        a.add_argument('--' + n.replace('_', '-'), type=pathlib.Path)
    a.add_argument('--freeze', type=pathlib.Path)
    a.add_argument('--verdict-commit')
    a.add_argument('--period', required=True, choices=sorted(PERIODS))
    a.add_argument('--out', type=pathlib.Path, required=True)
    a.add_argument('--core', action='store_true', help='main rule, neighbours and gate only')
    o = a.parse_args(argv)
    if o.period == 'validation':
        if not o.verdict_commit:
            raise SystemExit('validation needs --verdict-commit: commit the Discovery verdict first')
        if o.input is None and subprocess.run(['git', 'cat-file', '-e', o.verdict_commit + '^{commit}'],
                                              cwd=HERE, check=False).returncode:
            raise SystemExit('no such commit')
    if o.input is not None:
        inputs, frozen = made_up(o.input), {}
    else:
        if o.freeze is None:
            raise SystemExit('real data needs --freeze')
        inputs = Inputs(**{n: getattr(o, n) for n in NAMES})
        frozen = check_freeze(inputs, o.freeze)
        if inputs.securities is None:
            raise SystemExit('real data needs --securities: the basket holds all common stocks')
    p = PERIODS[o.period]
    began = time.time()
    x = load(inputs, int(str(p.first_base)[:4]) - 1, p.last_exit)
    loaded = time.time()
    div = read_spy_dividends(inputs.spy_dividends, x.market.sess) if inputs.spy_dividends else None
    fac = read_factors(inputs.factors, x.market.sess) if inputs.factors else None
    r = study(x, p, div, fac, extra=not o.core)
    o.out.mkdir(parents=True, exist_ok=True)
    for name, (trades, daily) in r['tables'].items():
        trades.to_csv(o.out / f'trades_{name}.csv', index=False)
        daily.to_csv(o.out / f'daily_{name}.csv', index=False)
    s = r['summary'] | {
        'input sha256': frozen, 'made up': o.input is not None, 'verdict commit': o.verdict_commit,
        'program sha256': {f.name: sha256(f) for f in sorted(HERE.glob('*.py'))},
        'seconds': {'load': round(loaded - began, 1), 'study': round(time.time() - loaded, 1)}}
    (o.out / 'summary.json').write_text(json.dumps(s, indent=1, default=_plain), encoding='utf-8')
    return s


def _plain(v: object) -> object:
    if isinstance(v, np.generic):
        return v.item()
    return str(v)


if __name__ == '__main__':
    res = main()
    print(json.dumps({'gate': res['gate'], 'seconds': res['seconds']}, default=_plain))
