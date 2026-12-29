"""t against the basket on many MADE-UP markets without an edge, before and after costs.

  python checks/zero_edge.py [NUMBER_OF_MARKETS]
"""
import pathlib
import sys
import tempfile

import numpy as np

HERE = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(HERE), str(HERE / 'tests')]

from test_full import main_run, make  # noqa: E402


def main(markets: int) -> None:
    t = []
    for seed in range(100, 100 + markets):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            x = make(pathlib.Path(d), seed, 0.0)
            t.append([main_run(x, mult)['alpha_ew']['t'] for mult in (0.0, 1.0)])
    before, after = np.array(t).T
    print(f'{markets} markets. Before costs: mean {before.mean():.2f}, deviation {before.std():.2f}, '
          f'|t| > 2 in {np.sum(np.abs(before) > 2)}. After costs: mean {after.mean():.2f}, '
          f't >= 2 in {np.sum(after >= 2)}')


if __name__ == '__main__':
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 72)
