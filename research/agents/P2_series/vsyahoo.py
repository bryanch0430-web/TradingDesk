"""Compare securities, splits, opens and closes with Yahoo files of large survivors and funds.

A Yahoo file belongs to a security only if both move together day by day; the level is never compared, because
Yahoo divides by later splits. usage: python vsyahoo.py map|splits
"""

import sys

import numpy as np
import pandas as pd
from common import OUT, connect, norm

USUAL_LIST = '1.2 1.25 1.33333333 1.5 2 2.5 3 4 5 6 7 8 10 12 15 20 25 30 35 40 50 60 75 80 100 150 200'
USUAL = np.log(np.array([float(x) for x in USUAL_LIST.split()]))


def is_usual(f: pd.Series) -> pd.Series:
    """Factor is one of the usual ones, either way, within 1%."""
    return pd.Series(
        np.abs(np.abs(np.log(f.to_numpy()))[:, None] - USUAL[None, :]).min(1) < 0.01, index=f.index
    )


def build_map() -> pd.DataFrame:
    """Yahoo symbol -> security, judged by daily agreement on the days both have."""
    c = connect()
    ch = pd.read_parquet(OUT / 'symbol_chain.parquet')
    yb = pd.read_parquet(OUT / 'yahoo_bars.parquet', columns=['y', 'd', 'open', 'close', 'src'])
    ys = pd.read_parquet(OUT / 'yahoo_splits.parquet')
    yb['t'] = yb.y.map(norm)
    pairs = (
        yb[['y', 't']]
        .drop_duplicates()
        .merge(ch[['sid', 'symbol']].drop_duplicates(), left_on='t', right_on='symbol')[['y', 'sid']]
    )
    yb = yb.sort_values(['y', 'd']).reset_index(drop=True)
    e = ys.assign(d=ys.ex, l=np.log(ys.factor)).groupby(['y', 'd']).l.sum()
    yb['l'] = pd.Series(list(zip(yb.y, yb.d, strict=True))).map(e.to_dict()).fillna(0.0).to_numpy()
    yb['fy'] = np.exp(yb.groupby('y').l.cumsum())
    c.register('pairs', pairs)
    c.register('yb', yb)
    src = (OUT / 'clean_?.parquet').as_posix()
    d = c.execute(f"""select p.y, h.sid, h.symbol, h.d::timestamp d, h.si, h.open_ok, h.close_ok, h.o, h.v5,
        h.lc, h.c16, h.flags, h.mdv, h.pc, b.open yo, b.close yc, b.fy, b.src, h.close_ok * b.fy / b.close rho
        from read_parquet('{src}') h join pairs p on p.sid = h.sid join yb b on b.y = p.y and b.d::date = h.d
        order by 1, 2, 4""").df()
    d['dl'] = np.log(d.rho).groupby([d.y, d.sid]).diff()
    g = (
        d.groupby(['y', 'sid'])
        .agg(
            n=('d', 'size'),
            good=('dl', lambda s: (s.abs() < 0.006).mean()),
            first=('d', 'min'),
            last=('d', 'max'),
        )
        .reset_index()
    )
    g['same'] = (g.good >= 0.80) & (g.n >= 20)
    d = d.merge(g[g.same][['y', 'sid']], on=['y', 'sid'])
    d.to_parquet(OUT / 'yahoo_joined.parquet')
    g.to_csv(OUT / 'yahoo_map.csv', index=False)
    print(
        'yahoo files',
        yb.y.nunique(),
        'matched',
        g[g.same].y.nunique(),
        'pairs',
        int(g.same.sum()),
        'other company',
        int((~g.same).sum()),
        'days',
        len(d),
    )
    return g


def compare_splits(s: pd.DataFrame, tol_days: int = 3) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Yahoo's usual splits with the detection near them, and detections with no Yahoo event near them."""
    j = pd.read_parquet(OUT / 'yahoo_joined.parquet', columns=['y', 'sid', 'd', 'si', 'pc'])
    ys = pd.read_parquet(OUT / 'yahoo_splits.parquet')
    ys['usual'] = is_usual(ys.factor)
    t = ys.merge(j, left_on=['y', 'ex'], right_on=['y', 'd'])
    t = t[t.pc.notna()].merge(
        s[['sid', 'si', 'factor', 'lowconf']].rename(
            columns={'si': 'si_s', 'factor': 'found', 'lowconf': 'low'}
        ),
        on='sid',
        how='left',
    )
    t['near'] = (t.si - t.si_s).abs() <= tol_days
    t = t.sort_values('near', ascending=False).drop_duplicates(['y', 'ex'])
    t['hit'] = t.near
    t['right'] = t.near & ((t.found / t.factor - 1).abs() < 0.03)
    f = s.merge(j[['y', 'sid', 'si']], on=['sid', 'si'])
    ok = set()
    for r in t.itertuples():
        if r.hit:
            ok.add((r.sid, r.si_s))
    f['true'] = [k in ok for k in zip(f.sid, f.si, strict=True)]
    return t, f


def table(t: pd.DataFrame, f: pd.DataFrame, key_t, key_f) -> pd.DataFrame:
    u = t[t.usual]
    a = u.groupby(key_t(u)).agg(yahoo=('hit', 'size'), found=('hit', 'sum'), right_factor=('right', 'sum'))
    b = f.groupby(key_f(f)).agg(detected=('true', 'size'), confirmed=('true', 'sum'))
    x = a.join(b, how='outer').fillna(0).astype(int)
    x['recall'] = (x.found / x.yahoo).round(3)
    x['precision'] = (x.confirmed / x.detected).round(3)
    return x


def main(what: str) -> None:
    if what == 'map':
        build_map()
        return
    s = pd.read_parquet(OUT / 'splits_raw.parquet')
    t, f = compare_splits(s)
    t.to_csv(OUT / 'val_yahoo_events.csv', index=False)
    f.to_csv(OUT / 'val_detected.csv', index=False)
    print(table(t, f, lambda x: x.ex.dt.year, lambda x: pd.to_datetime(x.d).dt.year).to_string())
    print(table(t, f, lambda x: x.factor.round(3), lambda x: x.factor.round(3)).to_string())
    print(
        table(
            t, f, lambda x: pd.cut(x.pc, [0, 5, 10, 1e9]), lambda x: pd.cut(x.pc, [0, 5, 10, 1e9])
        ).to_string()
    )
    print('missed'), print(t[t.usual & ~t.right][['y', 'ex', 'factor', 'found', 'pc', 'src']].to_string())
    (
        print('no Yahoo event'),
        print(
            f[~f.true][['y', 'symbol', 'd', 'factor', 'pc', 'p0', 'close_ok', 'ld', 'mad', 'e']]
            .round(3)
            .to_string()
        ),
    )
    print('unusual Yahoo factors', int((~t.usual).sum()), 'of which detected', int(t[~t.usual].hit.sum()))


if __name__ == '__main__':
    main(sys.argv[1])
