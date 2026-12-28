"""Step 6: price breaks that are no usual split but look like corporate actions: large special dividends,
spin-offs, odd exchange ratios. They are listed and flagged, never repaired.

Rule, with data up to the close of the day: the price opens at least 7% lower (or 40% higher), the day's VWAP
and close stay there, the move is large for the stock, the market is quiet, and dollar volume is ordinary
(less than e^LD times the 20-day median) - news of that size brings heavy trading.
usage: python unresolved.py
"""

import numpy as np
import pandas as pd
from common import OUT
from splits import PLAIN

DROP, RISE, LD, HOLD, WIDE = np.log(1 / 0.93), np.log(1.4), 0.7, 0.35, 0.03


def select(x: pd.DataFrame) -> pd.DataFrame:
    """Rows of the candidate table that meet the rule; `tier` 1 = liquid and above 5 dollars."""
    r = x.r
    held = ((x.rv - r).abs() <= HOLD * r.abs()) & ((x.rc - r).abs() <= HOLD * r.abs())
    size = (r >= DROP) | (r <= -RISE)
    y = x[~x.split & x.kind.isin(PLAIN) & size & held & (x.ld <= LD) & (x.nprev >= 5) & (x.gap == 1)].copy()
    y = y[(y.r.abs() >= 6 * y.mad.fillna(0.02) + 0.02 / y.pc) & (y.breadth <= WIDE)]
    y['tier'] = np.where((y.mdv >= 1e6) & (y.pc >= 5) & (y.mn >= 30), 1, 2)
    return y


def main() -> None:
    x = pd.read_parquet(OUT / 'split_candidates.parquet').rename(columns={'sid': 'sid0'})
    ch = pd.read_parquet(OUT / 'symbol_chain_final.parquet')
    y = select(x).merge(ch[['sid', 'sid0', 'sa', 'sz', 'name', 'category']], on='sid0')
    y = y[(y.si >= y.sa) & (y.si <= y.sz)]
    y['ratio'] = np.exp(y.r)
    cols = [
        'sid',
        'sid0',
        'si',
        'symbol',
        'name',
        'category',
        'd',
        'pc',
        'p0',
        'close_ok',
        'ratio',
        'ld',
        'mdv',
        'mad',
        'tier',
    ]
    y = y[cols].sort_values(['d', 'sid'])
    y.to_parquet(OUT / 'unresolved.parquet')
    print('unresolved', len(y), y.tier.value_counts().to_dict())
    print(y.groupby([pd.to_datetime(y.d).dt.year, 'tier']).size().unstack(fill_value=0).to_string())


if __name__ == '__main__':
    main()
