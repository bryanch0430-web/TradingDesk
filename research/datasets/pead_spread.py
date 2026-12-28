"""Write spread.csv of the frozen input from agent P4's cost module.

usage: python pead_spread.py <out.csv>
"""
import pathlib
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / 'agents/P4_costs'))
import costs  # noqa: E402

GRID = np.geomspace(1e5, 1e11, 601)
HUGE = 1e9  # a price so high that the half-cent floor does not bind


def main(out):
    rows = []
    for word, model in (('main', 'in_period'), ('second', 'dearest')):
        for year in range(2004, 2021):
            base, op, au = (costs.half_spread_bps(HUGE, f'{year}-06-15', GRID, fill, model)
                            for fill in ('day', 'open', 'auction'))
            rows.append(pd.DataFrame({'model': word, 'year': year, 'adv_usd': GRID, 'base_bps': base,
                                      'surcharge_open_bps': op - base, 'surcharge_auction_bps': au - base}))
    d = pd.concat(rows, ignore_index=True)
    d.to_csv(out, index=False, float_format='%.10g')
    rng, worst = np.random.default_rng(20261228), 0.0
    for (word, year), g in d.groupby(['model', 'year']):
        v, p = np.exp(rng.uniform(np.log(1e7), np.log(5e10), 500)), rng.uniform(5, 300, 500)
        x = np.log(g.adv_usd)
        base, op = (np.exp(np.interp(np.log(v), x, np.log(g[k]))) for k in ('base_bps', 'surcharge_open_bps'))
        mine = np.maximum(base, 0.005 / p * 1e4) + op
        model = 'in_period' if word == 'main' else 'dearest'
        true = costs.half_spread_bps(p, f'{year}-06-15', v, 'open', model)
        worst = max(worst, float(np.max(np.abs(mine - true))))
    print('rows', len(d), 'largest gap to the module in basis points', round(worst, 5))


if __name__ == '__main__':
    main(sys.argv[1])
