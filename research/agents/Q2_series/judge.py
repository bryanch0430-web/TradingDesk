"""Join my labels with the panel's verdict; precision and recall, weighted back, with bootstrap intervals.

Labels: S share split, reverse split, receipt ratio or stock given in a fixed ratio; O spin-off, special
dividend, rights
issue; N neither (news, market, false print).
usage: python judge.py
"""

import numpy as np
import pandas as pd

from q2 import OUT, SEED, W

HERE = W / 'research/agents/Q2_series'
pd.set_option('display.width', 250, 'display.max_columns', 40, 'display.max_rows', 500)


def rates(x: pd.DataFrame) -> dict[str, float]:
    """Weighted precision (label S), precision counting O as right, and recall of S."""
    det, w = x.stratum == 'detected', x.weight
    s, o = x.label == 'S', x.label == 'O'
    return {
        'precision': (w * (det & s)).sum() / (w * det).sum(),
        'precision_SO': (w * (det & (s | o))).sum() / (w * det).sum(),
        'recall': (w * (det & s)).sum() / (w * s).sum(),
        'missed_est': (w * (~det & s)).sum(),
        'false_est': (w * (det & ~s)).sum(),
    }


def interval(x: pd.DataFrame, n: int = 2000) -> pd.DataFrame:
    """Stratified bootstrap; strata without a single miss give a zero, see the rule-of-three line."""
    rng = np.random.default_rng(SEED)
    g = [
        np.flatnonzero(((x.stratum == a) & (x.dead == b)).to_numpy())
        for a, b in x[['stratum', 'dead']].drop_duplicates().to_numpy()
    ]
    b = pd.DataFrame([rates(x.iloc[np.concatenate([rng.choice(i, len(i)) for i in g])]) for _ in range(n)])
    return pd.DataFrame({'estimate': rates(x), 'low': b.quantile(0.025), 'high': b.quantile(0.975)})


def main() -> None:
    k = pd.read_parquet(OUT / 'sample150_key.parquet').merge(pd.read_csv(HERE / 'labels150.csv'), on='j')
    print(k.groupby(['stratum', 'dead', 'label']).size().unstack(fill_value=0))
    for name, x in (('all', k), ('dead', k[k.dead]), ('alive', k[~k.dead])):
        print(name, interval(x).round(3).to_string(), sep='\n')
    d = k[(k.stratum == 'detected') & (k.label == 'S')]
    print('detected true splits', len(d), 'right factor', int((np.log(d.f_p / d.factor).abs() < 0.01).sum()))
    cols = [
        'j',
        'ticker',
        'name',
        'd',
        'c0',
        'o',
        'c',
        'ratio',
        'f_p',
        'label',
        'factor',
        'dead',
        'stratum',
        'why',
    ]
    print(
        k[(k.stratum == 'detected') & (k.label != 'S') | (k.stratum != 'detected') & (k.label != 'N')][cols]
        .round(3)
        .to_string()
    )
    print(d[np.log(d.f_p / d.factor).abs() >= 0.01][cols].to_string())


if __name__ == '__main__':
    main()
