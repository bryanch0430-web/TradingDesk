"""Costs of trades on MADE-UP data once more, in plain Python, without importing the program.

  python checks/recost.py INPUT_FOLDER RESULT_FOLDER
"""
import collections
import csv
import itertools
import math
import pathlib
import random
import sys

COLUMNS = ('adv_usd', 'base_bps', 'surcharge_open_bps', 'surcharge_auction_bps')


def half_spread(rows: list[list[float]], dv: float, price: float, auction: bool) -> float:
    if dv <= rows[0][0]:
        v = rows[0]
    elif dv >= rows[-1][0]:
        v = rows[-1]
    else:
        a, b = next((a, b) for a, b in itertools.pairwise(rows) if a[0] <= dv <= b[0])
        w = math.log(dv / a[0]) / math.log(b[0] / a[0])
        v = [x ** (1 - w) * y ** w for x, y in zip(a, b, strict=True)]
    return max(v[1], 50 / price) + v[3 if auction else 2]


def fee(n: float, p: float, sale: bool, plan: str, auction: bool) -> float:
    v = n * p
    if plan == 'fixed':
        f = min(max(.005 * n, 1), .01 * v)
    else:
        c = min(max(.0035 * n, .35), .01 * v)
        f = c + c * .000175 + c * .000563 + n * (.0016 if auction else .003) + min(.0002 * n, .005 * v)
    return f + .000003 * n + (v * 20.6 / 1e6 + min(.000195 * n, 9.79) if sale else 0)


def main(source: pathlib.Path, result: pathlib.Path) -> None:
    if not (source / 'MADE_UP').exists():
        raise SystemExit('made-up data only')
    grid = collections.defaultdict(list)
    with open(source / 'spread.csv') as h:
        for r in csv.DictReader(h):
            grid[r['model'], r['year']].append([float(r[k]) for k in COLUMNS])
    random.seed(1)
    for name, plan, close, mult in (('main', 'fixed', False, 1), ('N4_close_to_close', 'fixed', True, 1),
                                    ('tiered', 'tiered', False, 1), ('cost_2x', 'fixed', False, 2)):
        with open(result / f'trades_{name}.csv') as h:
            trades = list(csv.DictReader(h))
        some = random.sample(trades, min(1500, len(trades))) + [t for t in trades if t['exit_kind'] != 'sold']
        worst = 0.0
        for t in some:
            n, p, n1, p1, dv = (float(t[k]) for k in ('shares', 'entry_price', 'shares_out', 'exit_price',
                                                      'dv60'))
            out = t['exit_kind'] == 'period_end' or (close and t['exit_kind'] == 'sold')
            c = fee(n, p, False, plan, close) + fee(n1, p1, True, plan, out)
            c += n * p * half_spread(grid['main', t['entry_date'][:4]], dv, p, close) / 1e4
            c += n1 * p1 * half_spread(grid['main', t['exit_date'][:4]], dv, p1, out) / 1e4
            worst = max(worst, abs(mult * c - float(t['cost'])))
        print(f'{name}: {len(some)} trades, largest difference in cost {worst:.1e} USD')


if __name__ == '__main__':
    main(*(pathlib.Path(a) for a in sys.argv[1:3]))
